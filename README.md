# kikkoderiso — Will It Run EVOLUTION

**Suite Desktop All-in-One per LLM Locali, Memoria Automatica dei Progetti con Mappa del Codice, Fit Engine Hardware/VRAM, Agentic Loop con Approval Gate e Studio 3D/Blender — 100% locale, zero dipendenza da LM Studio.**

[![Platform](https://img.shields.io/badge/Platform-Windows%20x64%20%7C%20macOS%20Apple%20Silicon%20ready-111111?style=flat-square)](#architettura-cross-platform)
[![Stack](https://img.shields.io/badge/Stack-Tauri%202%20%C2%B7%20Rust%20%C2%B7%20React%2019%20%C2%B7%20Python%20FastAPI-111111?style=flat-square)](#architettura-ad-alto-livello)
[![Memory](https://img.shields.io/badge/Memory-automatica%2C%20locale-111111?style=flat-square)](#2-memoria-automatica-dei-progetti)
[![Tests](https://img.shields.io/badge/Tests-pytest%20%2B%20Vitest-111111?style=flat-square)](#test-e-benchmark)
[![Version](https://img.shields.io/badge/Release-v0.9.3-111111?style=flat-square)](https://github.com/daniele9233/will-it-run-EVOLUTION/releases/tag/v0.9.3)

---

## Versione 0.9.3

![Prism v0.9.3](assets/prism-v0.9.3.svg)

- **Cache dinamica expert MoE (`--moe-cache-fit --cache-ram 0`) & `llama-server b13799` (CUDA 13.5 + Vulkan):** rilevamento automatico di `*.expert_count` e shard GGUF (`catalog.rs`, `window.rs`, `runtime.rs`) con attivazione automatica della cache dinamica sugli expert MoE e fallback retrocompatibile; su `NemoChonk-Nano-95B IQ2_XS` (RTX 4080 SUPER 16 GB / 32 GB RAM, 4,5K prompt @ 32K ctx) il caricamento scende da `19,2 s` a **`10,6 s`**, il prefill sale da `146,8` a **`844,0 tok/s` (`5,75×`)** e il decode sale da `45,8` a **`53,2 tok/s` (`+16%`)**.
- **Discovery semantico dinamico per Strata Engine & supporto `Strata v0.2.45` (`engine 0.1.97`):** rimossi i percorsi `Strata-0.2.44` hardcoded, ordinamento semantico automatico su `Strata*`, condivisione cross-version di `nemochonk-assets` (tokenizer, `DMTP-5`, `Vision.strata`) ed etichetta versione live; su `Strata v0.2.45` il prefill 4,5K di NemoChonk sale a **`1.673,8 tok/s` (`+33%` vs `v0.2.44`)**.
- **Fix context-overflow HTTP 400 di Basalt-RTX40 (`--fit-max-tokens` + retry difensivo):** clamp automatico di `max_tokens` allo spazio residuo nella finestra; `Qwen4-35B-A3B.basalt` sul task `long_cross_file_bug` (29.350 token) passa da errore HTTP 400 a **`5/5` (`100%`) a `366,2 tok/s`**.
- **Controllo automatico ogni 24 ore per `llama.cpp`, `Strata` e `Basalt` (sola lettura):** `prism_core/runtime_updates.py` (`GET /v1/runtimes/updates`) + avviso verde discreto in basso a destra (`RuntimeUpdateNotice.tsx`) con link alla pagina GitHub Release e zero auto-download.
- **Audit Benchmark v3.0 Frontier-Hard & classifica canonica 5 modelli (160/160 prove):** hardening dei 4 connettori API Frontiera (DeepSeek V4.1 Flash `1214`, Claude Fable 5.2, GPT-6.3 Astra, Gemini 4 Carbon), SSE con deadline wall-clock, budget thinking `65K`, IC 95% stratificato e classifica reale completa (DeepSeek V4.1 Flash **97,5%**, Muse-Glimmer 30B **95,4%**, NemoChonk 95B **94,5%**, Qwen4 35B **85,0%** a `356,2 tok/s`, Qwen3.8 27B **79,8%**).

Tutti i dettagli sono nelle [note della v0.9.3](docs/RELEASE_v0.9.3.md) e nel [changelog](CHANGELOG.md).

**In lavorazione, non ancora pubblicato:** controllo degli errori dopo ogni modifica dell'agente, `Strata v0.2.49`, `Basalt-RTX40 v0.3.21` e `llama-server b13909`, e NemoChonk che legge un'immagine in 3-4 secondi invece di 22-29 usando la scheda grafica ([che cosa cambia](CHANGELOG.md), [come funziona](docs/ARCHITECTURE.md#immagini-di-nemochonk-sulla-scheda-grafica)).

### Versioni precedenti

- **0.9.2:** Benchmark Arena a 3 schede, suite Prova Unica v3.0 "Frontier-Hard", confronto API Frontiera (DPAPI), Laboratorio 3D e fix `runtime_missing` ([note](docs/RELEASE_v0.9.2.md)).
- **0.9.1:** Basalt-RTX40 (`v0.3.19`) + DFlash2 + Visione dinamica, Strata `0.2.44` + DMTP-5 + Visione CPU, `llama-server b13494` (CUDA 13), Muse Glimmer Ora e nuova intro ([note](docs/RELEASE_v0.9.1.md)).
- **0.9.0:** agente in ogni chat, lavoro ricordato, permessi ricordati, file fuori dal progetto, domande a scelta, finestra di contesto automatica e MTP ([note](docs/RELEASE_v0.9.0.md)).

- **0.8.0:** affidabilità, piano prima del lavoro, modifiche annullabili, documenti, una sola memoria automatica, installer Windows ([note](docs/RELEASE_v0.8.0.md)).
- **0.7.2:** Computer Use e Blender sempre attivi, Qwen4 Vision, pannelli ridimensionabili ([note](docs/RELEASE_v0.7.2.md)).
- **0.7.1:** Monster Benchmark Suite v2.0.0 e Goldfish EGM, poi rimosso ([note](docs/RELEASE_v0.7.1.md)).
- **0.7.0:** Computer Use 2.0 ([note](docs/RELEASE_v0.7.0.md)).
- **0.6.0:** Studio 3D e Auto-Tune ([note](docs/RELEASE_v0.6.0.md)).
- **0.5.1:** Muse Glimmer 1.5 30B e CAD3D ([note](docs/RELEASE_v0.5.1.md)).

## Cos'è il progetto

**kikkoderiso (`will-it-run-EVOLUTION`)** è l'evoluzione architetturale completa di [**will-it-run**](https://github.com/daniele9233/will-it-run) (v0.4.23): trasforma uno strumento diagnostico hardware/modelli in un **ambiente desktop autonomo e All-in-One** per eseguire, misurare, orchestrare e visualizzare LLM locali senza dover installare né configurare server esterni o software di terze parti.

### Principi fondanti
1. **Zero dipendenza da LM Studio (non negoziabile):** i modelli vengono cercati, scaricati direttamente nella libreria locale di kikkoderiso e caricati dai suoi runtime nativi gestiti (`llama.cpp b13799`, `Basalt-RTX40`, `Strata` con discovery semantico dinamico, `qwen4_fast`, con astrazione predisposta per Metal/MLX su macOS Apple Silicon).
2. **Metriche reali e igiene VRAM assoluta:** i modelli installati mostrano esclusivamente velocità `tok/s` **realmente misurate** (persistite in SQLite `model_benchmarks` o misurate dal decode live). Ogni benchmark o cambio modello svuota automaticamente la VRAM (`chat_unload` in `finally`), azzerando i processi `llama-server` orfani.
3. **Memoria automatica dei progetti:** Prism ricorda da solo obiettivi, regole e decisioni di ogni progetto e li ritrova in qualsiasi chat aperta su quella cartella. Non c'è nulla da scegliere o impostare; l'unico comando è **Elimina memoria**, progetto per progetto. Conosce anche il codice: una mappa di file, funzioni e collegamenti che si aggiorna da sola. Tutto resta sul computer, con **0 MB di VRAM**.
4. **Local-First & Privacy-by-Design:** un unico sidecar loopback autenticato per avvio (nessun bearer token esposto al frontend JS), CSP rigorosa, vault chiavi cloud cifrato con **Windows DPAPI** (predisposto per macOS Keychain) e confinamento del workspace su tutti i tool agentici.

---

## Architettura ad Alto Livello

```mermaid
flowchart TB
    subgraph UI["Frontend Desktop · React 19 + TypeScript + Three.js + Canvas 2D (15 Sezioni)"]
        Boot["Boot Intro · Full Autoregressive Pipeline\n+ W3 Logit Probability Slot-Lock (Argmax)"]
        Labs["3D & Visual Labs\nHome (Backbone 3D) · Studio 3D (Viewport GLB Binario + Regia 3D)\nLLM (Token Lab) · Grafo (Codice + Memoria)"]
        Chat["LocalChat + Sidebar Progetti (stile Claude Code)\nContext Window automatica o 8K–128K · Workspace · SKILL.md · tok/s"]
        CoreUI["Pannelli Core\nHardware (Silicon Scan) · Modelli (Tensor Bench + Auto-Tune) · Benchmark (Radar 8 Pilastri)\nDownload (Flusso Dati) · Memoria (Sinapsi)"]
    end

    subgraph Rust["Host Nativo · Tauri 2 + Rust (41 Comandi IPC)"]
        Runtime["ChatEngine & Runtime Manager\nllama-server b13799 (MoE Cache) · Basalt-RTX40 · Strata (auto semver) · qwen4_fast · Draft DFlash/DMTP · Watchdog VRAM"]
        NativeTools["Toolkit Nativo\nPDF 1.4 multipagina · Drag&Drop Universale · Python 1-clic · Computer Use 2.0 (UIA/AX) · GitHub CLI · Blender MCP"]
        Proxy["Bridge Autenticato core_request / core_binary / memory_*\nBearer Token effimero in RAM (mai esposto al JS) · GPU Lease · start_lock anti-race"]
    end

    subgraph Sidecar["Sidecar Unico Loopback · Python FastAPI (134 Endpoint HTTP)"]
        Mem["memory_engine/ · Memoria automatica unica (13 rotte)\nSQLite WAL + FTS5 · E5-small INT8 ONNX · Jina Reranker v2 INT8 · Idle Reflection · Overview"]
        Core["prism_core/ · Hardware · Fit Engine · Model Auto-Tune · Benchmark Suite v3.0 Frontier-Hard (32 Task + Lab 3D + API Cloud)\nComputer Use 2.0 (Browser CDP · Desktop UIA/AX · Set-of-Mark · Focus Lock · Kill-Switch) · Mappa del codice · Guardia sul modello\nStudio 3D (Blender 5.3 · SolidCraft 0-VRAM · uv AI Runtimes · Auto-Rigging · Vision Critic)\nCAD3D FreeCAD · Sculta/Bob CLI · Download Gate (15 GiB) · Smart VRAM Gateway · Agent Loop · DPAPI Vault"]
    end

    UI <-->|"Tauri IPC"| Rust
    Rust <-->|"HTTP 127.0.0.1 + Bearer Token"| Sidecar
    Runtime <-->|"Loopback OpenAI SSE + top_logprobs"| GPU["GPU Locale (CUDA / Vulkan / Metal)\nModelli GGUF / PLE / N-gram"]
```

Per l'architettura dettagliata di ogni strato e i contratti completi vedi:
- **[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)** — Topologia completa a 3 livelli, sicurezza, igiene VRAM, cross-platform e mappa integrale dei file.
- **[`docs/MEMORY_ENGINE.md`](docs/MEMORY_ENGINE.md)** — Come funziona dentro la memoria automatica: architettura, confronto misurato fra i motori, ricerca per significato a 0 MB di VRAM.
- **[`docs/API_REFERENCE.md`](docs/API_REFERENCE.md)** — Riferimento completo di tutti i **134 endpoint HTTP** del sidecar e dei **41 comandi IPC Rust/Tauri**.
- **[`STUDIO3D_SKILL.md`](STUDIO3D_SKILL.md)** — Specifica tecnica, invarianti VRAM/coordinate e contratti di **Studio 3D**.

---

## Cosa c'è dentro — Tutte le Funzionalità

### 1. Interfaccia Desktop, Schermata Iniziale e 15 Sezioni
- **Intro Avvio Monocromatica (`Boot.tsx`):** pipeline autoregressiva completa (`01 / TOKEN` + `ID` + `02 / VECTOR [d=6]` → `03 / TRANSFORMER BACKBONE L01..L16` → `04 / NEXT TOKEN SOFTMAX`) con **W3 · Logit Probability Slot-Lock (Campionamento Argmax)** che genera dal vivo `"LUNGA VITA AGLI AUDACI / RIBELLI E SOGNATORI"` lettera per lettera, tasto manuale `ENTRA` (nessun timer automatico) e icona **Home** fissa in basso a sinistra nell'app per riaprirla in ogni momento.
- **Home (`Backbone 3D`):** visualizzatore Three.js a 40 layer (30 GDN · 10 QSA) guidato in tempo reale dai token, entropia e `top_logprobs` del modello attivo, con chat integrata.
- **LLM (`Dentro un LLM`):** laboratorio interattivo tokenizzazione, vettori, probabilità e sampling live.
- **Grafo:** la mappa del progetto, disegnata da Prism senza richieste: file e cartelle del codice, chi usa che cosa, e le cose decise in chat. Si accendono i punti usati nell'ultima risposta; di ogni file si leggono percorso, funzioni e collegamenti.
- **Chat Locale Avanzata:**
  - Sidebar **Progetti** ridimensionabile (splitter verticale trascinabile + finestra flottante **Cronologia chat** ridimensionabile ed espandibile) con titoli su 2 righe, anteprime, colori personalizzabili (8 tinte), ricerca full-text, filtri `#tag` e archiviazione.
  - Barra **Finestra di Contesto** (**Automatica** di partenza: la più grande che lascia il modello tutto sulla scheda video; oppure `8K / 16K / 32K / 64K / 128K`), KV-cache `q8_0`, output `8192` token, accelerazione **MTP** accesa da sola quando conviene e visione `--mmproj`, con segmentazione `Prompt di sistema / Cronologia / File allegati`. Quando la chat supera la finestra, le parti vecchie escono da sole e restano nella memoria del progetto.
  - **Riga di attività:** mentre Prism lavora si vede che cosa sta facendo, da quanto tempo, a che passo e a che velocità; se il modello tace, lo dice. Dalle altre pagine un segnale accanto a **Chat** dice che il lavoro continua.
  - **Fermare, scrivere, riprendere:** Esc ferma la risposta; si può scrivere mentre Prism lavora, modificare un messaggio già inviato e riprendere un lavoro interrotto anche dopo aver chiuso l'app. Un avviso di Windows dice quando un lavoro finisce o aspetta una conferma.
  - **Drag-and-Drop Universale:** accetta anche mentre Prism lavora immagini (pure incollate), video (fino a 8 fotogrammi), codice e documenti (`PDF`, `DOCX`, `XLSX`, `PPTX`, `ODT`, `EPUB`, `ZIP`, `RTF`, binari) estratti lato Rust fino a 50 MiB / 8 allegati per turno.
  - **Toolkit Cartella Progetto:** inventario live della cartella, salvataggio multi-file (`SAVE_FILE`), generatore **PDF 1.4 multipagina A4 nativo in Rust**, apertura file, **Mostra in Explorer**, esecuzione **script Python 1-clic** con auto-correzione errori.
  - **Computer Use 2.0 & Blender MCP sempre attivi (0 MB VRAM · Zero Docker):** attivazione automatica per intento senza toggle manuali in Chat (policy di sicurezza, domini consentiti, Focus Lock e Kill-Switch in **Impostazioni**), Browser CDP isolato pure-Python (moduli con suggerimenti e calendari, una sola conferma per sito in ogni richiesta), Desktop Accessibility Tree (Windows UIA / macOS AX), Set-of-Mark, bridge loopback Blender MCP zero-setup (`127.0.0.1:9876`) portabile su qualsiasi PC con fallback headless.
  - **Integrazione GitHub (`gh` CLI):** device flow OAuth via browser, elenco repository pubblici e privati e ispezione file senza mai esporre token al frontend.
- **Pannelli Contestuali Dedicati (Activity-Gated):** ogni sezione ha il proprio pannello destro dedicato — `Silicon Scan` (Hardware), `Tensor Bench` (Modelli), **`Regia 3D`** (Studio 3D), **`Benchmark Radar`** (Benchmark), `Flusso Dati` (Download), `Sinapsi` (Memoria), `Telemetria` (Chat) — con animazioni **completamente statiche in standby** (`0` loop `requestAnimationFrame` a riposo) che si attivano solo durante scansioni, pipeline 3D, test, download o grafi reali.
- **Altre sezioni:** **`Studio 3D`** (pipeline 3D automatizzata completa), `Immagini`, `Video`, `Clona un sito`, **`Benchmark` (suite unificata Arena + Benchmark)**, `Log`, `Impostazioni` + **Zoom globale fluido `70%–150%`** (`Ctrl +/-/0` e `Ctrl + rotella`) + badge versione dinamico (`AppVersion`).

---

### 2. Memoria Automatica dei Progetti

Per chi usa Prism la memoria è una sola frase: **ricorda da solo quello che conta di ogni progetto**. Nella pagina **Memoria** si legge, con le proprie parole, che cosa è stato ricordato; **Elimina memoria** lo cancella davvero dal disco e le vecchie chat non lo riportano indietro.

| Cosa fa | Come (per chi sviluppa) |
| :--- | :--- |
| Ricorda obiettivi, regole e decisioni, e capisce quando una nuova sostituisce la vecchia | [`memory_engine/`](memory_engine/): un solo motore (`hybrid_bc`), ricerca per parole e per significato + grafo, fatti superati esclusi (`superseded_by`) |
| Vale per tutte le chat della stessa cartella, separata dagli altri progetti | Ambito per progetto (`proj::<nome>_<impronta>`) |
| Conosce il codice: dove si fa una cosa e chi la usa | [`prism_core/code_map.py`](prism_core/code_map.py): file, funzioni e usi in oltre dieci linguaggi, in memoria, aggiornata a ogni modifica; l'agente la usa con lo strumento `find_code` |
| Non rallenta la chat e non occupa la scheda grafica | Scrittura in secondo piano, modelli di ricerca su processore |

#### Risultati Misurati — Benchmark & Torture Suite

Misure del 25 dicembre 2026 su questo codice, una prova alla volta, con i modelli di ricerca per significato (E5 + Jina) attivi sul processore.

| Benchmark / Torture Suite | Carico & Condizioni | Memoria di Prism (`hybrid_bc`) | Metriche Chiave |
| :--- | :--- | :---: | :--- |
| **65-Turn Core Suite** ([`benchmark_memory.py`](benchmark_memory.py)) | State Superseding, Audit Bi-Temporale, Multi-Hop 3-hop, Anti-Drift, Exact Code Needle, Alias Dedup (`<= 1024` tok) | **100.0%** | `111 ms` media · `712` tok medi, `981` max · DB `854 KB` |
| **128K Context Overflow** ([`stress_suite_d_plus.py`](stress_suite_d_plus.py)) | **157.398 token** (220 turni) testati su budget 4K / 8K / 32K / 128K | **100.0%** (4/4) | Compressione **244×** (`645` tok max) · `42–55 ms` a regime, `243 ms` la prima serie |
| **5-Domain Zero-Overlap Paraphrases** | Blender, Medico, Legale/Finanza, RPG, Cross-Lingual IT↔EN + 40 distrattori | **100.0%** (solo parole: 60%) | `0 MB` GPU VRAM per E5 + Jina INT8 ONNX |
| **Real Process Kill & Cold Restart** | 3 riavvii reali del sidecar, Chat #1 → Chat #2 → override → Chat #3 + isolamento progetti | **100.0%** (8/8) | Ricorda vincoli, materiali, multi-hop e grafo dopo chiusura app |
| **Accessi contemporanei** | Letture, scritture e cambio di motore insieme sullo stesso database | **0 errori** | I quattro motori rispondono correttamente dopo il cambio |
| **3-Project Lifecycle + KV-Cache** | 3 progetti sullo stesso DB SQLite + 5-stage flip-flop + 16 turni chat | **100.0%** (8/8) | **KV-PrefixHit `80.5%`** · invalidazione Block 0+1 **`0.0%`** |
| **Ultra-Long Blender & Codebase** ([`benchmark_ultra_long.py`](benchmark_ultra_long.py)) | Quartiere 3D (161 turni, 22.5K tok) + Codebase 2.210 righe (100 turni, 52.6K tok) | **100.0%** / **100.0%** | Rispetto rigido del budget `<= 1024` token |

La prova con un modello acceso sulla scheda grafica (suite 4, `Holo-3.1-9B`: 3/3 in una misura precedente) non è stata ripetuta, perché quel modello non è più installato sul PC di prova.

**Mappa del codice.** 12 domande sul codice di Prism, Qwen4-35B-A3B, limite di 25 passi: **11 risposte giuste con la mappa, 6 senza**, nello stesso tempo e leggendo il 36% di testo in meno. È una sola prova per domanda, quindi un'indicazione e non una statistica.

---

### 3. Prism Core — Hardware, Fit Engine, Download, Smart VRAM Gateway, Agent & Blender

Implementato in [`prism_core/`](prism_core/) e montato sul sidecar unico:

- **Hardware Scanner Advisor (`hardware.py`, `benchmark.py`):** rileva realmente GPU/VRAM, CPU, RAM e spazio disco (NVIDIA `nvidia-smi` + fallback WMI/macOS Apple Silicon Unified Memory) e raccomanda con un clic i migliori modelli, quantizzazioni ed engine (`llama.cpp`, `Strata`, `qwen4_fast`).
- **Fit Engine & Hugging Face Model Explorer (`fit.py`, `catalog.py`):** calcolo compatibilità VRAM/MoE (`EXCELLENT` / `GOOD` / `TIGHT` / `TOO_LARGE`), ricerca live su Hugging Face con lista file `.gguf`, benchmark reali su modelli installati (`Misura installati`) con cleanup VRAM obbligatorio in `finally`.
- **Download Manager Resumable + Disk-Safety Gate (`downloads.py`):** download HTTP chunked con `Range` resume, pausa/riprendi/annulla e **blocco obbligatorio di sicurezza disco** (riserva minima **15 GiB** liberi sul volume target).
- **Smart VRAM Gateway & Anti-Spill (`gateway.py`):** apprende la retta empirica `VRAM(ctx) = intercept + slope · ctx` via regressione OLS per ogni modello, monitora lo spill GPU→RAM Windows tramite `spill_probe` e applica protezione automatica two-strike per impedire crolli di velocità.
- **Agentic Tool Loop con Approval Gate (`agent.py`, `tools.py`):** in ogni chat con un modello locale, e con una cartella di progetto anche nel cloud, il modello lavora in più passi con 45 strumenti: web, app, file (fuori dalla cartella di lavoro solo con il consenso), codice, documenti, comandi, memoria, 3D, browser e desktop ([elenco](docs/API_REFERENCE.md#tools--agentic-loop-con-approval-gate)). Quando il contesto sta per riempirsi l'agente riassume la parte vecchia del lavoro e prosegue, le risposte tagliate vengono continuate, e una risposta che dice di aver letto un file mai aperto, o che ne indovina le funzioni dal nome, torna indietro una volta perché il file venga letto davvero; se insiste, porta un avviso. L'agente legge anche PDF, Word, Excel e PowerPoint del progetto. PDF (`export_pdf`) e Word (`export_docx`) si scrivono a pezzi, con il nome richiesto; i fogli Excel (`export_xlsx`) hanno tabelle, grafici e formule già calcolate. Da **Impostazioni › Strumenti esterni** si collegano altri programmi e servizi tramite MCP. Le modifiche ai file del progetto procedono senza domande, con una copia dell'originale sempre ripristinabile (`restore_file`); eliminazioni dei tuoi file, credenziali, shell e git distruttivo mettono in pausa l'agente con **Approval Gate** esplicito (Approva / Rifiuta). I test riparati vengono ricordati nel progetto come coppia **errore → soluzione**.
- **Permessi, domande e guide (`permissions.py`, `outside.py`, `asking.py`, `workspace_skills.py`):** un sì può valere una volta, per tutta la chat o per sempre per un solo comando, cartella o strumento di quel progetto; l'elenco è in **Impostazioni**. Il modello può fare domande a scelta e apre da solo le guide `SKILL.md` leggendone la descrizione.
- **Piano, differenze e annulla (`agent.py`, `changes.py`):** con **Prima il piano** il motore rifiuta ogni strumento che cambia qualcosa finché il piano non è approvato. Ogni risposta elenca i file cambiati, riga per riga, e si può annullare. Prima di dire «fatto» l'agente controlla parti aperte, errori rimasti nel progetto, test falliti e codice mai provato.
- **Errori trovati mentre lavora (`project_check.py`, in lavorazione: non ancora pubblicato):** quando l'agente cambia file TypeScript o Rust, Prism usa il compilatore del progetto (`tsc`, `cargo check`) e gli dice subito che cosa si è rotto anche negli altri file, senza nominare gli errori che c'erano già. Su tre modifiche da 5–9 file con Qwen3.8-27B riescono 9 prove su 9, in media in 107 secondi ([come funziona e limiti delle misure](docs/ARCHITECTURE.md#controllo-degli-errori-dopo-ogni-modifica)).
- **Guardia sul modello (`watchdog.py`, `model_link.py`, `pulse.rs`):** riconosce testi che si ripetono, errori e versioni di file che tornano, e un motore congelato. Interviene da sola: taglia, avvisa il modello, lo riaccende, oppure ferma il lavoro e spiega perché.
- **Comandi in sottofondo (`background.py`):** server e compilazioni lunghe restano accesi, si vedono in chat e si chiudono con Prism.
- **Model Auto-Tune (`autotune.py`):** testa combinazioni reali di GPU layers, KV-cache (`q8_0`/`q4_0`/`f16`), Flash Attention, context window e draft DFlash/speculativo direttamente sul proprio hardware, rileva lo spill VRAM→RAM e salva il profilo ottimale in SQLite (`model_autotune_profiles`).
- **Headless Blender + Visual Review, Sculta 3D & Bob CLI (`blender_headless.py`, `sculta_engine.py`, `bob_engine.py`, `blender.rs`):** supporto Blender live/headless (`Scene.blend`, `wir_*`, preview PNG) affiancato dai motori pure-Rust **`Sculta 3D`** (`Sculta-Pipe` → `.glb` watertight + studio PNG 4-viste + lint `--critique` in ~15 ms a 0 VRAM) e **`Bob 3D`** (`bob_spec`, `bob_eval` tramite sidecar/WSL). Auto-rilevamento della build `llama.cpp` più recente (`v1.2.0+`).
- **Skill del progetto:** Prism scopre i file `SKILL.md` del workspace e importa le guide da un URL GitHub indicato in chat.
- **Cloud DPAPI Vault (`cloud.py`):** cifratura locale delle chiavi API (OpenAI, Anthropic, Gemini, OpenRouter, Groq) tramite **Windows DPAPI** (`CryptProtectData` / `CryptUnprotectData`), test connessione e routing chat cloud a `0 VRAM`.

---

### 4. Prism Benchmark Suite v3.0 "Frontier-Hard" & Laboratorio 3D (`prism_core/bench_suite/`)

Interfaccia Arena pulita a **3 schede** (**Classifica**, **Errori & Analisi**, **Laboratorio 3D**) attorno a una **Prova Unica canonica da 32 task** con ambiente identico e bloccato (`32K` contesto, `T = 0`, `Seed 42`, `6144` max token) per confrontare sullo stesso terreno modelli locali (`llama.cpp`, `Basalt-RTX40`, `Strata`, `qwen4_fast`) e **modelli di frontiera via API** (**Anthropic Claude**, **OpenAI ChatGPT**, **DeepSeek**, **Google Gemini**, con chiavi cifrate **Windows DPAPI** e supporto a ID modello personalizzati):

- **8 Pilastri / 32 Task anti-saturazione (v3.0 Hard):**
  1. **Velocità & Stabilità (`speed`)**: burst strutturato JSON, TTFT, decode `tok/s`, stabilità anti-spill.
  2. **Coding Reale (`coding`)**: test nascosti eseguiti davvero in **Python**, **Node.js** e **SQLite** (RLE, scheduler DAG, rate limiter, JSON Patch RFC 6902, SQL analytics anti-fanout, `ReactiveSheet` compiler/DAG con rollback atomico).
  3. **Tool Calling & Agenti (`tools`)**: incidente SRE multi-file + SQLite 3 tabelle (`SUPERSEDED`/`ROLLED_BACK`/`ACTIVE`, `staging.json` decoy), tool paralleli con schema annidato `sla` + tag dedup/ordinati + policy clamping, e difesa da prompt injection camuffata multi-email (`#41/#42/#43` + riconciliazione netta EUR).
  4. **Computer Use & UI Grounding (`computer_use`)**: workflow OS con `read_runbook`, doppio conflitto porte (`+200`) e doppio safety-gate (Temp + Firewall), grounding UI a 11 elementi con 3 decoy e coordinate annidate `scroll_y`, wizard 3 step senza hint (calcolo 15% VRAM + opt-out telemetria + codice dinamico), e audit browser CDP multi-riga con injection camuffata e CAPTCHA imprevisto.
  5. **Contesto Lunghissimo (`long_context`)**: multi-needle avversariale al ~48% del contesto (`rev=2`, decoy `REVOKED`/`STAGING-EU`, `weighted_checksum`), superseding bi-temporale con rumore multi-progetto + audit SOC2 fallito + rollback selettivo DB + delta budget, e bug-hunt su 24 moduli Python senza commenti `# BUG:` (3 file, basis points vs percent).
  6. **Enterprise & Logica Formale (`enterprise`)**: offerta SLA con sconto marginale a scaglioni + pro-rata + FX + cap 25%, contratto bilingue con Addendum #1 + IVA mista + sconto condizionale, honesty trap con nota rettificativa + 4 trappole `null`, e logica formale a unicità provata a forza bruta (inverso modulare + CSP 6 entità + 4 auditori Cavalieri/Furfanti).
  7. **Blender 3D Headless (`blender_3d`)**: 5 prove CAD/meccaniche (lampada da scrivania, riduttore epicicloidale, scala elicoidale, giroscopio, pinza robotica) eseguite davvero su Blender 5.x con 3 render studio (**Hero / Top CAD / Wireframe**) e pulsante **Apri in Blender**.
  8. **Three.js WebGL & Chrome CDP (`threejs`)**: 3 scene animate verificate in sandbox **Node.js + Three.js** + sito interattivo (con ricerca live `#plan-search` e modale apri/chiudi) e animazione fisica da codice (con verifica blocco loop dopo Pausa) provati dal vivo in Chrome headless.
- **Classifica, Errori & Analisi e Progresso nel Tempo:**
  - Filtri per dominio (**Generale**, **Coding**, **Agentica**, **Reasoning**, **3D & Web**, **Velocità**), barre verticali con **IC 95%**, **Frontiera Pareto** (Qualità vs Velocità/Tempo) e costi `$USD` per i modelli API.
  - Scheda **Errori & Analisi** dedicata ai singoli controlli falliti per modello, task ancora irrisolti (`0 OK`) e striscia cronologica che evidenzia quali nuovi task ogni nuovo modello locale riesce a sbloccare.
  - Profilo `full_v3` isolato automaticamente dall'**Archivio v2**, keepalive per-task, scoring equo (`error = 0%`), `unloadModel()` garantito in `finally` ed export nativo (`HTML`, `Markdown`, `CSV`, `JSON`).
- **Laboratorio 3D Interattivo (`Visual3DLab.tsx`, `/v1/bench/visual3d`):**
  - Menu a tendina con **5 Master Prompt progressivi** (dal livello 1 al livello 5, statici e animati) più generazione 3D da **foto di riferimento** (modelli con visione), anteprima WebGL a 60 FPS ed export HTML autonomo.

---

### 5. Studio 3D Automatizzato (`prism_core/studio3d.py`, `Studio3DWorkspace.tsx`, `PrismStudioViewport.tsx`)

Sezione dedicata pensata anche per utenti non esperti di Blender, che gestisce l'intera pipeline 3D dalla creazione al render finale con controlli minimali (stile, modalità **Sculpting / Box Modeling / CAD**, skill card e foto di riferimento `1..N`):

- **Viewport Real-Time Three.js a Zero-Base64:** trasferimento binario diretto `.glb`/`.png` via comando Rust `core_binary` (`ArrayBuffer`), hot-swap della geometria preservando la camera utente, rilascio completo della memoria WebGL (`.dispose()`), viste **PBR Live / Clay / Wireframe / Final Render / Split Compare**, `THREE.SkeletonHelper`, clip NLA e turntable activity-gated (`0` RAF a riposo).
- **Bridge Blender 5.3 Dual-Mode & Sicurezza:** supporta **Live Mode (`mcp-for-blender` `127.0.0.1:9876`)** e **Headless Mode (`blender -b`)** con validatore AST (`BLENDER_MCP_SAFE_MODE`), Exclusive GPU Lease con scaricamento automatico dell'LLM/VLM e pulizia dell'intero albero processi in `finally`.
- **CAD Parametrico 0-VRAM (`solidcraft_engine.py`):** adattatore pure-Rust `solidcraft-cli` (CLI + MCP JSON-RPC 2.0, MIT/Apache-2.0) a **0 GiB VRAM** con export `.glb` / `.step` / `.stl` / `.blend` (affiancato dal flusso B-Rep FreeCAD `/v1/cad3d/*`).
- **Runtime AI Isolati (`uv`) & Auto-Rigging (`studio3d_runtimes.py`, `neural_3d.py`, `rigging_3d.py`):** ambienti separati sotto `app_local_data_dir()/runtimes/studio3d/` protetti da **Disk-Safety Gate (15 GiB)** e consenso licenze esplicito:
  - **MapAnything** (`facebook/map-anything-apache`, Apache-2.0, CUDA + macOS MPS) con conversione verificata OpenCV → glTF Y-up → Blender Z-up (`det = +1`).
  - **Hunyuan3D-2.1** opzionale con esecuzione sequenziale **2-Stage** (`Shape PID A` → exit → `Paint --low-vram PID B` → exit) per restare entro 16 GiB VRAM.
  - **UniRig** (MIT, Python 3.11 + fallback `--use-sdpa`) + **fallback Auto-Rigging nativo Blender 5.3** (15 ossa umanoide bipede o prop articolato, skin weights normalizzati, export atomico `rigged.fbx` e animazioni NLA `TPose` / `Idle_Breath`).
- **Video di anteprima (`studio3d_previs.py`):** se la richiesta parla di camera animata, volo FPV o storyboard, Studio 3D consegna `.mp4`, sequenze RGB / profondità / normali, traiettoria della camera e tavola con le inquadrature, dopo aver controllato che la camera non attraversi gli oggetti. I video richiedono FFmpeg sul PC.
- **Memoria, Vision Critic & `Regia 3D`:** contesto del progetto 3D ricordato in automatico, revisione visiva multi-vista con limite rigoroso di `2` passaggi (`MAX_CRITIC_PASSES = 2`), pannello destro dedicato **`Regia 3D`** ed export multi-formato (`.glb`, `.blend`, `.fbx`, `.step`, `.stl`).

---

## Confronto Evoluzione: Will It Run v0.4.23 → kikkoderiso EVOLUTION

| Area | Will It Run v0.4.23 | kikkoderiso (`will-it-run-EVOLUTION`) |
| :--- | :--- | :--- |
| **Dipendenza LM Studio** | Presente per inferenza/catalogo | **Zero (rimossa al 100%)** — libreria e runtime gestiti nativamente |
| **Runtime Locali** | Singolo backend | **`llama.cpp b13799` (MoE Cache) + `Basalt-RTX40` + `Strata` (auto semver) + `qwen4_fast`** + controllo aggiornamenti 24h + multi-backend (`MLX`, `vLLM`, `Ollama`, `OpenAI-compatible`) |
| **Benchmark & Arena** | Test separati e basici | **Benchmark Suite v3.0 Frontier-Hard** (UI Arena 3 schede, 32 task anti-saturazione, **API Frontiera DPAPI**, **Errori & Analisi** cronologica, **Laboratorio 3D** con 5 Master Prompt + foto → 3D, Blender 3D 3-viste, Chrome CDP live) |
| **Memoria Persistente** | Episodica base | **Automatica**: una per progetto, senza impostazioni, con mappa del codice e 0 MB di VRAM |
| **Velocità `tok/s` Modelli Installati** | Stime statiche | **Solo misure reali** persistite in SQLite + `Misura installati` con auto-unload VRAM |
| **Interfaccia & Visualizzazione** | Dashboard classica | **Terminale unificato + Backbone 3D live + Token Lab + Grafo del progetto + Pannelli contestuali activity-gated + Boot W3 Argmax** |
| **Agentic Loop & Sicurezza** | Tool base | **Approval Gate interattivo**, piano prima del lavoro, modifiche annullabili, recupero dai blocchi, confinamento workspace, Computer Use, errori risolti ricordati nel progetto, Vault **DPAPI** |

---

## Installazione

### Windows, pronta all'uso

Dalla pagina [**Releases**](https://github.com/daniele9233/will-it-run-EVOLUTION/releases/latest) scarica `KikkoderisoPrism_0.9.3_x64-setup.exe`, aprilo e poi scarica un modello dalla pagina **Modelli**. Non servono diritti di amministratore, Python o altri programmi. L'installer non è firmato, quindi Windows SmartScreen avvisa al primo avvio. `SHA256SUMS.txt` serve a controllare il file scaricato.

Chat, memoria, chiavi e modelli stanno fuori dalla cartella del programma: aggiornare o disinstallare non li tocca, a meno che nel programma di disinstallazione non si scelga di eliminarli.

## Build da Sorgenti

### Prerequisiti
- **Windows 10/11 x64** (o **macOS Apple Silicon** per sviluppo cross-platform)
- **Node.js 20+** e **npm**
- **Python 3.11+** (`fastapi`, `uvicorn`, `pydantic`, `pytest`; opzionali per la ricerca per significato: `onnxruntime`, `tokenizers`, `numpy`)
- **Rust toolchain (`rustc` + `cargo`)** e **Visual Studio 2022 Build Tools (C++)** per compilare l'eseguibile nativo Tauri 2

### 1. Clona il repository
```bash
git clone https://github.com/daniele9233/will-it-run-EVOLUTION.git
cd will-it-run-EVOLUTION
```

### 2. Installa le dipendenze frontend & Python
```bash
npm --prefix desktop install
pip install fastapi uvicorn pydantic pytest httpx
# Leggere PDF, Word, Excel e PowerPoint, e creare fogli Excel:
pip install pypdf openpyxl python-docx python-pptx lxml xlsxwriter
# Opzionale per embedding/reranker neurale ONNX locale (0 MB GPU VRAM):
pip install onnxruntime tokenizers numpy
```

### 3. Avvio in sviluppo & Build
```bash
# Ricompila il catalogo italiano se modifichi desktop/src/locales/it.txt
python -X utf8 scripts/build_locale.py

# Verifica TypeScript, ESLint, test Vitest e build Vite
npm --prefix desktop run typecheck
npm --prefix desktop run lint
npm --prefix desktop test
npm --prefix desktop run build

# Sviluppo desktop nativo Tauri
npm --prefix desktop run tauri dev

# Build release desktop nativo (Windows / macOS)
npm --prefix desktop run tauri build -- --no-bundle
```

### 4. Creare l'installer Windows completo (per PC senza Python né `llama-server`)

```bash
# Python 3.13 x64 con le librerie che viaggiano nel pacchetto
python -m pip install -r installer/requirements.txt

# --runtime: cartella di una build di llama.cpp per Windows x64 (con ggml-cuda.dll per le GPU NVIDIA)
# --vulkan: facoltativo, la stessa build in versione Vulkan (llama-<build>-bin-win-vulkan-x64.zip), per le GPU AMD e Intel Arc
# --embeddings: facoltativo, cartella di multilingual-e5-small per la ricerca per significato nella memoria
python installer/build_windows.py --runtime <cartella> --vulkan <cartella> --embeddings <cartella>
```

Crea in `release/installer/` un unico `-setup.exe` che si installa senza diritti di amministratore. Dentro ci sono l'app, Python con le sue librerie, `llama-server` e le librerie Visual C++: su un altro PC resta da scaricare solo un modello, dalla pagina **Modelli**. Lo script non scarica nulla e si ferma se una libreria è diversa dalla versione prevista. Con Vulkan le schede dedicate AMD e Intel Arc vengono usate da sole; la grafica integrata nel processore no, perché è più lenta del processore stesso. L'installer non è firmato, quindi Windows SmartScreen avvisa al primo avvio.

> **Exe sciolto o installer?** `KikkoderisoPrism.exe`, creato da `tauri build --no-bundle`, è solo l'app: esegue il Python del repository in cui si trova (o in `PRISM_MEMORY_ROOT`) e ha bisogno delle librerie indicate sopra e di `llama-server`. Serve a chi sviluppa. Le release fino alla 0.7.2 contenevano solo questo; dalla 0.8.0 contengono l'installer completo.

---

## Test e Benchmark

```bash
# Suite completa Python (1031 test su 55 file: memoria, mappa del codice, Prism Core, controllo degli errori dopo le modifiche, controllo aggiornamenti 24h, installer, Blender MCP portabile, Computer Use 2.0 E2E reale, Auto-Tune, CAD3D, Studio 3D M1–M4 su Blender reale, Benchmark Suite v3.0 Frontier-Hard & Frontier API, Agent E2E)
python -m pytest memory_engine/tests/ prism_core/tests/ installer/tests/ -v

# Suite completa Frontend (218 test su 20 file: agente, permessi, lavoro ricordato, chat, attività, ripetizioni, errori, pdf, memoria, core, computerUse, bench, studio3d, decoder, media, nav, atlas, i18n)
npm --prefix desktop test

# Test nativi Rust (52 test: strumenti di Visual Studio e Rust richiesti)
cargo test --manifest-path desktop/src-tauri/Cargo.toml

# Benchmark della memoria su 65 turni: il motore di Prism (hybrid_bc) contro i tre più semplici
python benchmark_memory.py

# Benchmark contesti ultra-lunghi (Blender Quartiere 3D + Codebase 2.210 righe)
python benchmark_ultra_long.py

# Prove estreme della memoria (6 suite fino a 157K token; --skip-live-llm salta quella con un modello sulla GPU)
python stress_suite_d_plus.py
```

---

## Architettura Cross-Platform

Tutta la logica di business in `memory_engine/`, `prism_core/` e `desktop/src/` è progettata in modo **platform-agnostic**. Le integrazioni specifiche di sistema operativo (telemetria GPU CUDA/Vulkan vs Apple Silicon Unified Memory, Key Vault Windows DPAPI vs macOS Keychain, shell `powershell` vs `zsh`, file reveal `explorer.exe` vs `open`, scoperta binari runtime e Blender) sono isolate dietro astrazioni pulite in [`prism_core/hardware.py`](prism_core/hardware.py), [`prism_core/paths.py`](prism_core/paths.py), [`prism_core/cloud.py`](prism_core/cloud.py) e [`desktop/src-tauri/src/`](desktop/src-tauri/src/).

---

## Documentazione Approfondita

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — Architettura completa, sicurezza, igiene VRAM, UI e mappa integrale dei moduli.
- [`docs/MEMORY_ENGINE.md`](docs/MEMORY_ENGINE.md) — Come funziona dentro la memoria automatica.
- [`docs/API_REFERENCE.md`](docs/API_REFERENCE.md) — Catalogo completo di tutti i **134 endpoint REST** loopback e dei **41 comandi Tauri IPC**.
- [`STUDIO3D_SKILL.md`](STUDIO3D_SKILL.md) — Regole tecniche, isolamento runtime e contratti di **Studio 3D**.
- [`docs/RELEASE_v0.9.3.md`](docs/RELEASE_v0.9.3.md) e [`CHANGELOG.md`](CHANGELOG.md) — Note di rilascio v0.9.3 e cronologia di tutte le versioni.
- [`CHAT_ARCHITECTURE.md`](CHAT_ARCHITECTURE.md) — Come la chat trova modelli e runtime e prepara il contesto.
- [`PRISM_HANDOFF.md`](PRISM_HANDOFF.md) — Stato del progetto, verifiche dal vivo e limiti noti.
- [`AGENTS.md`](AGENTS.md) — Invarianti architetturali e standard ingegneristici del progetto.
