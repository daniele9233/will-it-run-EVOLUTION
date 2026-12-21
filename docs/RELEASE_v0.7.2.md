# Kikkoderiso Prism v0.7.2

![Prism v0.7.2](../assets/prism-v0.7.2.svg)

Questa release rende **Computer Use** e **Blender MCP** sempre attivi e portabili su qualsiasi PC (zero setup manuale e zero percorsi hardcoded), ripristina il supporto completo a **Qwen4 Vision** con proiettore `mmproj` on-demand, migliora l'usabilità con **pannelli e cronologia chat ridimensionabili**, garantisce la **sincronizzazione immediata Chat → Memoria (`Sistema D+`)** e risolve i troncamenti JSON nei documenti tecnici lunghi con verifica dal vivo su tutti i modelli locali.

## Novità principali

- **Computer Use & Blender MCP sempre attivi e portabili su qualsiasi PC (`ChatProject.tsx`, `chat.ts`, `blender_headless.py`, `blender.rs`, `computer.rs`):**
  - Rimossi i toggle manuali ON/OFF dalla Chat: Computer Use 2.0 e Blender MCP si attivano automaticamente in base all'intento del messaggio (`wantsComputerUseTools`, `wantsBlenderTools`). Le policy di sicurezza (modalità `read_only` / `assisted` / `trusted_session`, allowlist domini, Focus Lock e Kill-Switch) restano accessibili in **Impostazioni**.
  - **Blender MCP zero-setup cross-platform:** discovery universale (Windows Registry / Program Files / Scoop / Steam / LocalAppData, macOS `/Applications` / Homebrew, Linux, `PATH`, `PRISM_BLENDER`), bridge loopback MCP nativo (`127.0.0.1:9876`, main-thread `bpy.app.timers`) iniettato automaticamente all'apertura di Blender e fallback trasparente in modalità headless.
- **Qwen4 Vision & Fallback Portabile `qwen4_fast` (`catalog.rs`, `runtime.rs`, `CorePanels.tsx`):**
  - Supporto completo per `Qwen4-35B-A3B-GSQ-RCO` con `--mmproj` caricato on-demand sui turni con immagini (mantenendo i turni testuali ad alta velocità e senza spill VRAM su GPU 16 GiB).
  - Fallback automatico sul Python gestito di Prism con `PYTHONPATH` ai `site-packages` di `qwen4_fast` quando il `.venv` locale punta a un profilo utente non accessibile su un altro account o PC.
- **Cronologia Chat leggibile & Pannelli Ridimensionabili (`Terminal.tsx`, `Lab.tsx`, `ChatSidebar.tsx`, `LocalChat.tsx`):**
  - Splitter verticali trascinabili (con persistenza in `localStorage` e doppio clic per ripristinare) per la barra laterale **Progetti / Cronologia** (`195px–580px`) e il pannello **Telemetria** (`220px–560px`).
  - Titoli su 2 righe con anteprima ultimo messaggio nella sidebar e drawer **Cronologia chat** trasformato in finestra flottante ampia ridimensionabile (angolo in basso a destra + pulsante espandi/ripristina).
- **Persistenza Immediata Chat → Memoria (`GET /v1/memory/overview`, `storage.py`, `server.py`, `extractor.py`, `WorkspaceBody.tsx`):**
  - Nuovo endpoint autenticato `GET /v1/memory/overview` che esegue il flush dei write-queue pendenti e restituisce `sessions`, `recent_turns`, `memories`, `task_states` e `latest_graph` cross-sessione.
  - Ogni messaggio utente viene persistito immediatamente in SQLite prima della risposta LLM (mai perso su errore, stop o cambio modello), con estrazione estesa per termini DevOps/infra (`rancher`, `rke2`, `ubuntu`, `letsencrypt`, `cert-manager`, `helm`, FQDN) e frasi conversazionali italiane.
  - La tab **Memoria** apre direttamente su **Note** con tutti i turni utente e i fatti estratti, `ACTIVE_TASK_STATE` cross-sessione e form rapido **Salva nota**.
- **Parser JSON Tool-Call Resiliente & Output Enterprise 8K (`extractor.py`, `agent.py`, `tools.py`):**
  - Risolto il troncamento in `repair_and_parse_json` su payload `write_file` lunghi con virgolette escapate (`\"\"\"`) o newline grezzi; alzati `max_tokens` a `8192` e timeout HTTP locale a `300s`; aggiunto `-B` (`PYTHONDONTWRITEBYTECODE`) a `run_tests` per eliminare cache `.pyc` stale nei cicli rapidi di auto-correzione.

## Verifiche dal vivo su GPU (RTX 4080 SUPER · 16 GiB VRAM)

Test completo su tutti e 4 i modelli locali installati con il prompt enterprise Rancher RKE2 (3 nodi Ubuntu 26.04, certificato Let's Encrypt per `kikkoderiso.rancher.com`, cluster custom 2 ingress / 3 control plane / 4 worker) e scaricamento VRAM garantito dopo ogni modello (`0` processi `llama-server` residui):

| Modello | Runtime | Esito | Velocità misurata | Tempo | Output |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **Qwen4-35B-A3B-GSQ-RCO-Q3_K_XXS (Vision)** | `llama.cpp` | **PASS** | `120.6 tok/s` | `34.8s` | `rancher-rke2-console-enterprise.md` (10.694 car.) |
| **Qwen4-35B-A3B-ngram-IQ4_NL** | `qwen4_fast` | **PASS** | `~99.2 tok/s` | `33.8s` | Documento Markdown completo (10.714 car.) |
| **Qwen3.8-27B-GSQ-RCO-IQ3_S-MTP** | `llama.cpp` + MTP | **PASS** | `91.6 tok/s` | `103.8s` | `docs/rancher-rke2-3nodi-ubuntu2604.md` (23.164 car.) |
| **Muse-Glimmer-1.5-30B-Uncensored-IQ3_S** | `llama.cpp` | **PASS** | `46.3 tok/s` | `186.5s` | `RANCHER_RKE2_ENTERPRISE.md` (22.997 car.) |
| **Qwen4 Vision (`mmproj-BF16`)** | `llama.cpp` | **PASS** | `119.0 tok/s` | `3.6s` | Descrizione reale immagine in italiano |

Vedi [`CHANGELOG.md`](../CHANGELOG.md), [`docs/ARCHITECTURE.md`](ARCHITECTURE.md), [`docs/MEMORY_ENGINE.md`](MEMORY_ENGINE.md) e [`docs/API_REFERENCE.md`](API_REFERENCE.md).
