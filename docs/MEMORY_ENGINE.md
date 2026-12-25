# La memoria automatica di Prism (`memory_engine/`)

**In breve.** Chi usa Prism non sceglie nulla: c'è una memoria per progetto, si riempie da sola e si può eliminare dalla pagina **Memoria**. L'app usa sempre `hybrid_bc` (sotto chiamato `Sistema D+`); gli altri sistemi restano nel codice come sue parti e come termine di confronto nei benchmark.

**Perché proprio questo.** Stesse 16 frasi in italiano, 14 domande, 25 dicembre 2026: `system_a` 9/14, `system_c` da solo 4/14, `system_b` 14/14 con 491 token, `hybrid_bc` 14/14 con 360 token e in più il grafo.

Il sottosistema `memory_engine/` implementa un'architettura neuro-simbolica locale progettata specificamente per **LLM locali quantizzati (7B–35B)** con vincoli di VRAM, context window finita e sensibilità alla KV-Cache.

---

## 1. I 4 Vincoli Architetturali Non Negoziabili

1. **KV-Cache Prefix Stability (2 Tier Termici):**
   `PromptAssembler` ([`memory_engine/token_budget.py`](../memory_engine/token_budget.py)) assembla il prompt in ordine fisso per massimizzare il riutilizzo della KV-Cache su `llama.cpp` / `Strata`:
   ```text
   [Block 0: Static System Prompt]
     -> [Block 1: Core Memory / ACTIVE_TASK_STATE (ancorato per state_epoch)]
       -> [Block 2: Rolling Conversation Window (Chunked Watermark Eviction)]
         -> [Block 3: Retrieved Memory (volatile, in coda prima della query)]
           -> [USER_QUERY]
   ```
   Nessun timestamp dinamico o blocco volatile viene inserito prima di Block 0–2. Inoltre la **Window-Echo Deduplication** rimuove da Block 3 i turni già presenti in Block 2, portando il KV-Cache Prefix Hit Rate all'**80.5%** (25 dicembre 2026, suite 6) con **0.0%** invalidazione di Block 0+1.

2. **Task State Anchor (`ACTIVE_TASK_STATE`) — Anti-Deriva:**
   Gestito in [`memory_engine/task_state.py`](../memory_engine/task_state.py), mantiene un blocco compatto e canonico che sopravvive a decine di turni di digressione:
   - `current_goal` (Obiettivo Corrente)
   - `active_constraints` (Vincoli Attivi)
   - `decisions` (Decisioni Prese — con controllo conflitti)
   - `modified_entities` (File / Entità Modificate)
   - `remaining_steps` (Passi Rimanenti)
   - `state_epoch` (incrementa solo su variazioni reali per preservare la KV-Cache)

3. **Gestione Bi-Temporale e State Superseding (`superseded_by`):**
   Ogni fatto e arco del grafo conserva `created_at`, `valid_from`, `invalidated_at` e `superseded_by`. Se al turno 5 si decide *"usiamo SQLite"* e al turno 40 *"passiamo a PostgreSQL"*:
   - Le query sullo stato corrente ricevono **solo** PostgreSQL (`0%` leak di verità obsolete, anche su frasi miste grazie allo **Surgical Stale Sentence Stripping**).
   - Le query con intento storico/audit (*"cosa usavamo prima?"*, rilevate da `detect_temporal_intent` IT/EN) possono ispezionare la catena storica completa.
   - Il cambio può essere detto con parole proprie (*"meglio MySQL invece di PostgreSQL"*, *"porta aggiornata a 8443"*). Domande, ipotesi e negazioni non cambiano nulla.
   - Decide solo la persona: una frase del modello non sostituisce mai una scelta già presa (`TaskStateManager.keep_settled`).
   - Per date, importi e altro testo libero il modello riceve entrambe le frasi con il loro ordine nel tempo e l'indicazione che vale la più recente.
   - Una regola che nominava la scelta vecchia resta valida e viene aggiornata (`ActiveTaskState.up_to_date`).

4. **Separazione Write-Path / Read-Path + Persistenza Immediata dei Turni Utente:**
   Ogni messaggio utente viene persistito immediatamente in SQLite prima della risposta del modello (così nulla scritto in Chat va perso in caso di errore, stop o cambio modello), mentre estrazione semantica della risposta, indicizzazione e consolidamento girano su coda asincrona in background senza impattare la latenza percepita. L'endpoint `GET /v1/memory/overview` esegue il flush dei write-queue attivi e fornisce alla tab `Memoria` la vista unificata cross-sessione (`sessions`, `recent_turns`, `memories`, `task_states`, `latest_graph`).

---

## 2. Interfaccia Unificata & Strategy Pattern

Tutte le architetture implementano `BaseMemorySystem` ([`memory_engine/base.py`](../memory_engine/base.py)) e sono orchestrate a caldo da `MemoryEngine` ([`memory_engine/factory.py`](../memory_engine/factory.py)):

- `ingest(turn_id, role, content, metadata) -> IngestReport`
- `retrieve(query, active_task_state, token_budget) -> MemoryContextBundle` (testo pronto per il prompt + ID recuperati, score, token usati, latenza in ms, payload Graphify)
- `consolidate() -> ConsolidationReport` (deduplicazione, compressione, risoluzione conflitti, WAL checkpoint)
- `inspect_state() -> dict` (telemetria completa per UI `Memoria` e debug)
- `hot_swap(target_system)` (usato all'avvio per portare a `hybrid_bc` i database salvati con un altro motore, e dai benchmark; non è esposto all'utente)
- `forget()` (elimina un progetto; le scritture ancora in coda vengono scartate)

---

## 3. I 4 motori (in uso c'è solo `hybrid_bc`)

### Sistema A — Virtual Context Manager (`system_a_vcm.py`)
Architettura a 3 tier ispirata a OS/MemGPT:
- **Tier 1 (Core Memory):** blocchi strutturati editabili a budget fisso (`user_profile`, `project_context`, `active_task_state`).
- **Tier 2 (Recall Buffer):** finestra scorrevole + riassunto ricorsivo con ancore `turn_id` che puntano ai messaggi grezzi su SQLite.
- **Tier 3 (Archival Storage):** archivio persistente ricercabile.
- **Resilient Command Parser:** interpreta tool-call di memoria (`memory_replace`, `memory_append`, `archival_search`, `fetch_raw_turn`) con riparazione JSON/XML e fallback deterministico per modelli 7B–32B.

### Sistema B — Memoria Episodica-Semantica Ibrida (`system_b_hybrid.py`)
- **Hybrid Retrieval (RRF):** fonde ricerca lessicale SQLite **FTS5 `BM25F`** (boost `2.5×` sulla colonna `identifiers` per non perdere mai codici errore, nomi di funzioni e percorsi) + similarità vettoriale densa tramite **Reciprocal Rank Fusion** (`rrf_k = 20`).
- **Scoring Cognitivo (Ebbinghaus / ACT-R):**
  $$\text{Score} = \alpha \cdot \text{Relevance} + \beta \cdot \text{RecencyDecay} + \gamma \cdot \text{Importance} + \delta \cdot \text{AccessReinforcement}$$
- **Protezione Anti-Snowball:** il rinforzo d'accesso (`reinforce_items`) è differito solo ai ricordi ad alta confidenza effettivamente sopravvissuti al reranking.
- **Consolidamento Episodico → Semantico:** estrae fatti atomici dai log episodici e applica `superseded_by` sulle contraddizioni.

### Sistema C — Active Graph Memory (`system_c_graph.py`)
Trasforma **Graphify** da visualizzatore passivo a motore di ragionamento relazionale attivo:
- **Estrazione Strutturata:** triple tipizzate `(Source_Entity, Relation_Type, Target_Entity)` con `timestamp`, `confidence`, `status (active/deprecated)` e `source_turn_id`.
- **Entity Resolution & Deduplicazione:** unifica alias come `"il DB"`, `"database locale"`, `"SQLite DB"` in un unico nodo canonico con alias tracciati.
- **Retrieval Multi-Hop:** seleziona nodi ancora da query + `ACTIVE_TASK_STATE`, esegue **Weighted Degree-Normalized Personalized PageRank (PPR) + Anchor-Bridge Shortest Paths** (`k = 2..3` hop) e serializza il sottografo in formato compatto entro il `token_budget`.
- **Sincronizzazione Bidirezionale UI:** emette `GraphActivationEvent` a ogni turno evidenziando nodi e archi `anchor`, `retrieved`, `active` e `superseded` nella pagina `Grafo` e nel pannello `Sinapsi`. I nodi superati non vengono disegnati.

### Sistema D+ — Ibrido Adattivo B+C + 3 Pilastri Avanzati (`system_d_hybrid_bc.py`) — *Default*

```mermaid
flowchart LR
    Chat1["Chat #1 · Progetto X"] --> Scope["Cross-Session Scope\nproj::slug_hash"]
    Chat2["Chat #2 dopo Riavvio"] --> Scope
    Scope --> Store["SQLite WAL + FTS5\n+ Bi-Temporal Graph"]
    Store --> SysB["Sistema B\nBM25F + E5-small INT8 ONNX\nContiguous Matrix Cache"]
    Store --> SysC["Sistema C\nActive Graphify PPR\n+ Multi-Hop Bridges"]
    SysB --> Rerank["Jina Reranker v2 INT8 ONNX\nCPU 12-thread · 0 MB GPU VRAM"]
    SysC --> Fusion["Adaptive Query Router\nConfidence Gate + Stale Stripper\n+ Window-Echo Dedup"]
    Rerank --> Fusion
    Fusion --> Prompt["KV-Cache Prompt Assembler\nB0 Static -> B1 Task -> B2 Window -> B3 Retrieved"]
    Prompt --> GPU["LLM Locale (VRAM)\nIdle Reflection in pausa"]
    GPU -.->|"Idle Async Write-Path"| Store
```

I 3 pilastri esclusivi di **Sistema D+**:
1. **Cross-Session Project Scope (`storage.py`, `base.py`, `memory.rs`, `studio3d.py`):** tutte le chat aperte nella stessa cartella o repository condividono decisioni, vincoli, fatti e grafo Graphify tramite `scope_id = proj::<slug>_<sha1>` (e i progetti 3D tramite scope dedicato di **Studio 3D**), mantenendo isolata la cronologia conversazionale per chat (`origin_session_id`) e garantendo **0% contaminazione** tra progetti diversi.
2. **Neural Embeddings & Cross-Encoder Reranker a 0 MB GPU VRAM (`neural.py`):**
   - `multilingual-e5-small` INT8 ONNX (384-dim, 100 lingue IT/EN, prefissi asimmetrici `query:`/`passage:`, calibrazione anisotropia + Contiguous Matrix Cache `O(1)`).
   - `jina-reranker-v2-multilingual` INT8 ONNX (eseguito su CPU multi-thread con LRU cache 2048 e fast-path per identificatori esatti).
   - Fallback automatico e trasparente a `HybridLocalEmbedder` se i pesi ONNX non sono presenti.
3. **Async Idle LLM Reflection (`reflection.py`):** nei momenti di inattività del modello già caricato in VRAM (`llm_busy == False`), estrae decisioni implicite, switch tecnologici colloquiali e relazioni tra componenti (con stripping `<think>...</think>`, riparazione JSON e guardie anti-allucinazione).

---

## 4. Quanto costa e quanto è precisa

Misure del 25 dicembre 2026, 65 turni, massimo 1024 token (`benchmark_memory.py`), sullo stesso PC:

| | `system_a` | `system_b` | `system_c` | `hybrid_bc` |
| :--- | :---: | :---: | :---: | :---: |
| Risposte corrette | 100% | 100% | 90% | **100%** |
| Contesti lunghi, scena 3D (`benchmark_ultra_long.py`) | 91,2% | 100% | 75% | **100%** |
| Contesti lunghi, codice (`benchmark_ultra_long.py`) | 81,2% | 87,5% | 81,2% | **100%** |
| Tempo medio di ricerca | 3,8 ms | 2,0 ms | 7,2 ms | 111 ms |
| Token aggiunti in media | 848 | 935 | 502 | 712 |

`hybrid_bc` è l'unico sempre corretto e costa circa un decimo di secondo per messaggio: è il tempo dei due modelli di ricerca per significato sul processore. Senza quei modelli la ricerca scende a 2–3 ms, ma le domande fatte con parole diverse da quelle dette trovano risposta nel 60% dei casi invece che nel 100%. La v0.7.2, rimisurata lo stesso giorno, impiegava 130 ms: i valori più bassi scritti in passato non sono confrontabili.

---

## 5. Riprodurre Benchmark e Torture Suite

```bash
# Test unitari & integrazione memoria (125 test su 6 file)
python -m pytest memory_engine/tests/ -v

# Benchmark comparativo 65 turni (4 motori)
python benchmark_memory.py

# Benchmark contesti ultra-lunghi (Blender 3D 22.5K tok + Codebase 52.6K tok)
python benchmark_ultra_long.py

# 6 prove estreme (157K overflow, 5-domain paraphrases, cold kill/restart, concurrency, 3-project KV-Cache, modello sulla GPU)
# --skip-live-llm salta la suite 4, che richiede llama-server e un modello GGUF
python stress_suite_d_plus.py
```
