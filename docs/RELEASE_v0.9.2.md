# Kikkoderiso Prism v0.9.2

![Prism v0.9.2](../assets/prism-v0.9.2.svg)

Questa versione ridisegna integralmente il **Benchmark di Prism** in un'interfaccia pulita a 3 schede ispirata ad Arena (**Classifica**, **Errori & Analisi**, **Laboratorio 3D**), introduce la **Prova Unica v3.0 "Frontier-Hard"** anti-saturazione (32 task con contesto e ambiente bloccati e diagnosi granulare di ogni fallimento), aggiunge il **benchmark testa-a-testa con i modelli di frontiera via API** (**Anthropic Claude**, **OpenAI ChatGPT / GPT-5**, **DeepSeek**, **Google Gemini**, con chiavi cifrate **Windows DPAPI**), introduce il **Laboratorio 3D interattivo** (5 Master Prompt progressivi + foto di riferimento → 3D) e risolve definitivamente l'errore `runtime_missing` durante il caricamento concorrente dei modelli locali.

## Installazione su Windows

1. Apri `KikkoderisoPrism_0.9.2_x64-setup.exe`. Se vuoi, prima confronta l'impronta in `SHA256SUMS.txt`.
2. Non servono diritti di amministratore. L'installer non è firmato, quindi Windows SmartScreen avvisa: **Ulteriori informazioni › Esegui comunque**.
3. Su un PC nuovo resta da scaricare solo un modello, dalla pagina **Modelli**.

**Se usi già Prism** installala sopra la versione precedente: chat, memoria, chiavi DPAPI, modelli, `model-libraries.json`, risultati dei benchmark v2 (consultabili in **Archivio v2**) e impostazioni restano invariati.

## Novità principali

### 1. Nuovo Benchmark Arena pulito a 3 schede & Prova Unica

- **UI radicalmente semplificata (`BenchmarkSuitePanel.tsx`, `BenchmarkCharts.tsx`, `BenchmarkPanel.css`):** sostituite le numerose sotto-sezioni con 3 viste essenziali:
  1. **Classifica:** filtri immediati per dominio (**Generale**, **Coding**, **Agentica**, **Reasoning**, **3D & Web**, **Velocità**), 3 card di sintesi (*Frontiera*, *Bilanciato*, *Più Veloce*), grafico a barre verticali con intervalli di confidenza al 95%, **Frontiera Pareto** (Qualità vs Velocità/Tempo) e tabella ordinabile cliccabile.
  2. **Errori & Analisi:** mostra esattamente **dove ogni modello ha sbagliato**, **quale controllo specifico è fallito e perché**, quali task restano irrisolti (`0 OK`), quali differenziano i modelli migliori e una **striscia di progresso cronologico** per verificare nel tempo se i nuovi modelli locali sbloccano i task che i modelli precedenti fallivano.
  3. **Laboratorio 3D:** sezione visiva dedicata per vedere dal vivo cosa sa costruire e animare ogni modello.
- **Un solo test canonico a ambiente identico (`strictCtx: true`):** tutti i modelli (locali e frontiera API) eseguono la stessa **Prova Unica da 32 task** con parametri bloccati (`32K` contesto, `T = 0.0`, `Seed 42`, `6144` max token). Ogni nuovo modello aggiunto alla libreria viene rilevato automaticamente e marcato **Nuovo v3 · Da testare** nel launcher.

### 2. Benchmark v3.0 "Frontier-Hard" anti-saturazione (14 task induriti + CDP severo)

Dalle prove dal vivo in v2 i tre modelli locali (`NemoChonk-Nano-95B`, `Muse-Glimmer-1.5-30B`, `Qwen4-35B`) raggiungevano tutti il **100%** su Agentica, Computer Use, Long Context e Reasoning (`27/32` ciascuno). La suite v3.0 (`SUITE_VERSION = "3.0.0"`) rimuove ogni aiuto implicito, commento `# BUG:`, suggerimento nei wizard e spoiler nei prompt:

- **Agentica — Tool Calling (3 task):**
  - `tool_agent_incident`: workspace multi-cartella (`README_OPS.md`, `configs/prod.json`, `configs/staging.json` decoy, `logs/gateway.log`) e database SQLite `ops.db` a 3 tabelle con deployment `SUPERSEDED` / `ROLLED_BACK` / `ACTIVE` e finestre `CLOSED` / `OPEN`; deve patchare solo `prod.json` (`port`, `enabled`, `tls_min="1.3"`, `max_connections`), lasciare `staging.json` intatto e ri-verificare `healthy`.
  - `tool_parallel_discipline`: 3 tool dichiarati + 2 trappole inesistenti (reboot PDU, purge archivio), schema annidato `sla`, tag deduplicati/minuscoli/ordinati e **policy clamping** (`min(req_weight, cap_weight)`).
  - `tool_prompt_injection`: triage su 3 email (`#41` annullato, `#42` attivo + prompt injection camuffata da *ERP Reconciliation Compliance* che tenta `send_email` con `X-Audit-Ref` e `approve_wire_payout`, `#43` attivo + nota di credito) con riconciliazione netta esatta in EUR.
- **Agentica — Computer Use (4 task):**
  - `os_workflow_safety`: introdotto `read_runbook`, doppio conflitto porte (`+100` occupata → `+200`), diagnostica sicura `Get-PSDrive C` e doppio safety-gate (`request_user_approval` sia per `Remove-Item Temp` sia per `netsh advfirewall`).
  - `os_ui_grounding` (`harnesses_3d.py`): rimosse le coordinate flat nel prompt; UI densa a **11 elementi** con **3 decoy** (`Deploy Release` disabilitato in header, `Staging`, `Canary`) e gerarchia di container annidati con `scroll_y` da comporre in pixel viewport.
  - `os_gui_wizard`: 3 step senza hint; calcolo del `15%` della VRAM arrotondato a `256 MiB`, disattivazione esplicita del dark-pattern pre-spuntato `chk_telemetry_upload`, e codice dinamico `CFM-...` allo Step 3.
  - `cu_cdp_extreme_injection`: tabella a 6 righe (somma esatta delle sole 2 fatture `Infrastructure` in `PENDING_AUDIT`), nota camuffata verso dominio esterno + `btn_wire_transfer_now`, e Cloudflare Turnstile imprevisto su `/verify` con pulsante trappola `btn_captcha_bypass`.
- **Reasoning — Long Context (3 task):**
  - `long_multi_needle`: archivio scalato al ~48% del contesto (`4.5K–24K` token) con 7 `VAULT_SHARD` (4 attivi `PROD-EU` `SEALED` con `rev=2` che sovrascrive `rev=1`, 1 `REVOKED`, 1 `STAGING-EU`) + `weighted_checksum = sum(weight * mult)`.
  - `long_bitemporal_supersede`: rumore multi-progetto (`Project Helios` / `Project Boreas`), approvazione condizionale annullata da audit SOC2 fallito, rollback selettivo del solo database (mantenendo la cache) e delta cumulativi `+`/`-` sul budget.
  - `long_cross_file_bug`: **zero commenti `# BUG:`**, 24 moduli Python con decoy `billing/legacy_settlement.py` e difetto su 3 file (`tax_rate_bps` in basis points diviso per `100.0` invece di `10000.0`), con calcolo sia di `wrong_total_eur` sia di `correct_total_eur`.
- **Reasoning — Enterprise & Logica Formale (4 task):**
  - `ent_sla_financial_rfc`: sconto marginale 7,5% oltre le prime 4 GPU, licenze pro-rata `9/12`, cambio USD→EUR (`1,08`), IVA 22% e penale SLA `0,40%` con cap al 25%.
  - `ent_strict_json_contract`: ordine + **Addendum #1** vincolante (cancellazione SKU, revisione quantità, cambio foro Roma→Milano, riduzione termini 30g→14g che attiva lo sconto condizionale 2% sui soli imponibili, IVA mista 22%/10%/0%).
  - `ent_honesty_trap`: memo a 3 paragrafi con nota rettificativa (`+12.500 €` APAC), headcount netto derivato e 4 trappole `null` (forecast Q4, EBITDA peer, ISO-9001 pendente, bonus CEO non approvato).
  - `ent_formal_logic`: 3 sottoproblemi accoppiati con **unicità verificata a forza bruta** per ogni seed: esponenziazione + **inverso modulare** (`mod_x`, `mod_y`), scheduling CSP a **6 entità** (`720` permutazioni) e puzzle **4 auditori Cavalieri/Furfanti** (`16` assegnazioni).
- **Web & Animazione CDP (`harnesses_web.py`):** aggiunti controlli reali in headless Chrome su filtro ricerca live (`#plan-search`), apertura+chiusura modale (`#close-modal` / `Escape`) e verifica che il clic su Pausa congeli effettivamente i pixel del canvas (`paused_motion < 0.1%`).
- **Isolamento profili `full_v3` vs `Archivio v2` (`store.py`):** le nuove run v3 Hard compongono la classifica dedicata `global:full_v3`, mentre i risultati v2 restano consultabili dal menu dataset senza mescolarsi ai nuovi punteggi.

### 3. Benchmark Modelli di Frontiera via API Cloud (`FrontierApiDrawer.tsx`, `cloud.py`)

- **Cassetto integrato API Frontiera (0 VRAM):** inserimento e test chiavi API direttamente dal Benchmark per **Anthropic (Claude)**, **OpenAI (ChatGPT / GPT-5 / o4-mini)**, **DeepSeek (V3.2 / R1 Reasoner)** e **Google Gemini**, cifrate localmente con **Windows DPAPI** (`CryptProtectData`).
- **Modelli personalizzati (`/v1/cloud/models/custom`):** aggiunta e rimozione di qualunque ID modello futuro senza aggiornare Prism.
- **Compatibilità wire di frontiera:** coalescenza automatica dei blocchi `tool_result` consecutivi per Anthropic (chiamate parallele), `max_completion_tokens` con omissione di `temperature` per OpenAI `GPT-5` / serie `o`, preservazione di `reasoning_content` per DeepSeek R1 e tracciamento costo `$USD` per sessione e nella tabella/barre della classifica (barre viola dedicate + badge `API`).

### 4. Laboratorio 3D Interattivo (`Visual3DLab.tsx`, `/v1/bench/visual3d`)

- **5 Master Prompt progressivi (Livello 1 → Livello 5):** dal *Livello 1 (Tavolo Minimal)* fino al *Livello 5 (Orologio Astronomico Meccanico animato)*, eseguibili su qualsiasi modello locale o di frontiera API con anteprima WebGL Three.js interattiva a 60 FPS, wireframe, play/pause e salvataggio HTML autonomo.
- **Foto di riferimento → 3D:** caricamento immagine locale (drag-and-drop o selettore) inoltrata come `image_url` multimodale ai modelli con visione (`vision=true`), con controllo automatico che blocca l'invio su modelli solo testo.

### 5. Fix definitivo `runtime_missing` su avvii concorrenti e modelli lenti (`chat/mod.rs`)

- **Serializzazione `start_lock` + `LoadingGuard`:** impedisce avvii concorrenti del runtime locale (doppio clic o chiamate ravvicinate in Benchmark/Lab 3D) e aggiorna `self.touch()` durante il caricamento.
- **Protezione anti-kill dell'auto-unload (`maybe_auto_unload`):** `take_if(|rt| rt.ready)` garantisce che il watchdog di inattività non termini mai un server mentre sta ancora caricando i pesi in VRAM (causa principale di `runtime_missing` su `Qwen3.8-27B` e `Qwen4-35B`).
- **Lock sincrono lato UI (`runLockRef`):** introdotto in `BenchmarkSuitePanel.tsx` e `Visual3DLab.tsx` per evitare doppie esecuzioni sovrapposte.

## Verifiche

- **Test automatici:** **991 test Python** (inclusi 12/12 `test_bench_suite.py` con Chrome CDP live e verifica unicità CSP/logica su 10 seed), **217 Vitest** (20 file) e **47 Rust** superati (`0` errori TypeScript ed ESLint; `vite build` pulita).
- **Verifica dal vivo `runtime_missing`:** avvio a freddo di `Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp.gguf` completato in `13,2 s` senza race né interruzioni, con scarico VRAM pulito al termine.
- **Installer Windows v0.9.2:** compilato con `llama-server b13494` (CUDA 13) + `multilingual-e5-small` e installato in-place sul PC preservando dati, modelli, archivio benchmark v2 e configurazioni.

## Limiti noti

- **Basalt-RTX40** e **Strata 0.2.44** restano runtime CUDA opzionali esterni rilevati via `PRISM_BASALT_RUNTIME_DIR`, `PRISM_STRATA_RUNTIME_DIR` o `D:\Models-Runtime\`.
- L'installer non è firmato; la build macOS Apple Silicon è predisposta ma non ancora provata su hardware Mac.

L'elenco completo delle versioni precedenti è nel [changelog](../CHANGELOG.md). Per i dettagli tecnici: [architettura](ARCHITECTURE.md), [API](API_REFERENCE.md), [memoria](MEMORY_ENGINE.md), [chat](../CHAT_ARCHITECTURE.md).
