# Changelog

## In lavorazione (dopo la v0.9.3, non ancora pubblicato)

Il numero di versione è ancora 0.9.3. Tutto ciò che segue è in un installer di prova locale del 2 gennaio 2027 (`release/installer/dopo-v0.9.3-motori/`, fuori dal repository); la release su GitHub non lo contiene.

- **Motori aggiornati e provati contro i precedenti:** `Strata v0.2.49` (engine `0.1.101`), `Basalt-RTX40 v0.3.21`, `llama-server b13909`. Strata e Basalt stanno in `D:\Models-Runtime` e Prism usa da solo la versione più alta, anche quello già installato; `llama-server` invece viaggia dentro l'installer, quindi chi usa la v0.9.3 pubblicata ha ancora la `b13799`. `Strata-0.2.44` non va cancellata: contiene `nemochonk-assets`, usata anche dalle versioni nuove.
- **NemoChonk legge le immagini sulla scheda grafica (`chat/runtime.rs`).** Dall'engine `0.1.99` Strata prende in prestito la memoria video per un'immagine e la restituisce; se non basta passa da solo al processore. Prism chiede `nemochonk_vision_device: "gpu"` a questi motori e lascia `"cpu"` a quelli più vecchi o che non dichiarano la versione (`vision_borrows_the_card()`, da `engine-component.json`).
  - Misura (RTX 4080 SUPER 16 GB, 32 GB RAM, `NemoChonk-Nano-95B IQ2_XS`, finestra 32K): l'attesa della risposta a un'immagine passa da **22-29 secondi a 3-4**, anche con 4,6 GB di memoria video già occupati da altro. Quattro immagini difficili (24 numeri piccoli, 12 figure, un errore nel codice, un tavolo con tre gambe): risposte tutte giuste nei due modi, in **31 secondi invece di 154**. Con le immagini sulla scheda la velocità sul testo non cambia.
- **Velocità degli altri motori:** `Basalt-RTX40 v0.3.21` legge circa il 19% più in fretta della `v0.3.19` (`Qwen4-35B-A3B Q3_K_XXS`, 8.023 token) e scrive alla pari; `llama-server b13909` è alla pari con la `b13799` su `Qwen3.8-27B` e `Muse-Glimmer` avviati come fa Prism (Muse nel modo usato con le immagini). Tabella completa in [`PRISM_HANDOFF.md`](PRISM_HANDOFF.md).
- **Chiamate agli strumenti vincolate alla grammatica: nessun profilo aggiunto.** Basalt le vincola già di serie. Strata le offre solo con un componente a parte (`llguidance`), e il suo engine per NemoChonk non le supporta (`constrained_decoding: false` in `/v1/status`, anche nella `0.1.101`).
- **L'avviso aggiornamenti aspetta i file (`prism_core/runtime_updates.py`).** `llama.cpp` pubblica una build prima di caricarne i file: la `b13909` è comparsa con 5 file, nessuno dei quali era il motore per Windows. Ora una build viene proposta solo quando ci sono i file per il sistema in uso (`_llama_files_ready`).
- **Errori trovati subito dopo ogni modifica dell'agente (`prism_core/project_check.py`, `agent.py`).** Prima della prima modifica a un file TypeScript o Rust, Prism controlla il progetto con il suo stesso compilatore (`tsc --noEmit`, `cargo check --offline`) e ricorda gli errori che ci sono già. Quando il modello ha finito le modifiche di un giro, gli dice solo quelli **in più**, anche negli altri file. Spiega ogni errore una volta sola, poi ricorda soltanto dove sono quelli rimasti. Se il controllo dura più di 5 secondi lo fa una volta sola, prima della risposta. Se alla fine restano errori il lavoro torna indietro una volta; se restano ancora, la risposta lo dice.
  - Misura con `Qwen3.8-27B IQ3_S-mtp` su una copia dell'interfaccia di Prism: tre modifiche che toccano da 5 a 9 file, tre volte ciascuna. Con il controllo riescono **9 lavori su 9**, in media in **107 secondi**, 15 dei quali di controlli. La prima versione, che controllava dopo ogni singola modifica e ripeteva tutti gli errori, riusciva anch'essa 9 volte su 9 ma in 156 secondi; senza controllo i lavori riusciti erano 7 su 9. Uno dei due falliti è proprio ciò che il controllo segnala (una riga cambiata, 23 errori lasciati, tutti i test verdi e «Fatto» nella risposta); l'altro veniva da `read_file`, vedi sotto. Il giro senza controllo non è stato rifatto dopo la correzione di `read_file`.
  - Se il primo controllo dura più di 40 secondi si ferma, lo dice al modello e per quella richiesta non si ripete. Stop lo interrompe, e una modifica non ancora scritta non viene scritta.
  - Non scarica nulla e non lascia file nel progetto, a parte la cartella `target` che `cargo` usa sempre. Senza il compilatore del progetto non succede nulla. Python, Vue, Svelte e Astro non sono ancora coperti.
- **`read_file` parte dal punto giusto e dice dove finisce un file (`prism_core/tools.py`).** Il modello locale indica spesso sia la riga sia i caratteri (152 letture su 410 nelle prove): Prism ignorava la riga e ridava l'inizio del file, e in due lavori il modello ha girato a vuoto per decine di passi. Ora vale il punto più avanti fra i due; se i due numeri sono uguali vale la riga. L'ultima parte di un file letto a pezzi dice che è finito, e chiedere oltre la fine dà un errore con la lunghezza, non un testo vuoto.
- **Riga di attività:** mentre controlla, Prism scrive «Controlla gli errori del progetto (TypeScript)» (`lib/activity.ts`, traduzione in `it.txt`).
- **Interno:** `run_to_end` in `tools.py` esegue un comando fino alla fine, al limite di tempo o a **Ferma**, e serve sia agli strumenti sia al controllo. Gli errori già noti si salvano con la richiesta (`checks` in `agent_runs.py`), quindi il lavoro riprende anche dopo la chiusura di Prism.
- **Documentazione:** funzionamento completo, casi particolari e misure in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md#controllo-degli-errori-dopo-ogni-modifica); aggiornati `CHAT_ARCHITECTURE.md`, `docs/API_REFERENCE.md`, `README.md` e `PRISM_HANDOFF.md`.

Verifiche: **1031 test Python**, **218 Vitest** e **53 Rust** superati; TypeScript ed ESLint senza errori.

## v0.9.3 · 29 dicembre 2026

Potenziamento dei motori di inferenza locali — **cache dinamica expert MoE** (`--moe-cache-fit --cache-ram 0`) + **`llama-server b13799`** (CUDA 13.5 + Vulkan), **discovery semantico automatico di Strata Engine** (`Strata v0.2.45` / engine `0.1.97` con condivisione asset cross-version), **fix HTTP 400 su prompt lunghi di Basalt-RTX40** (`--fit-max-tokens` + retry difensivo) — nuovo **controllo automatico ogni 24 ore in sola lettura** per aggiornamenti di `llama.cpp`, `Strata` e `Basalt` con avviso verde nell'interfaccia, e consolidamento dell'audit dei 4 connettori API Cloud e della classifica canonica **Benchmark v3.0.0** su 5 modelli (160/160 prove).

### Motori Locali (`llama.cpp b13799`, `Strata v0.2.45`, `Basalt-RTX40`)

- **Cache dinamica expert MoE in `llama.cpp` (`chat/catalog.rs`, `chat/window.rs`, `chat/runtime.rs`, `chat/mod.rs`, `lib/chat.ts`).** `read_gguf_meta()` estrae `*.expert_count` (`is_moe_gguf()`) e `total_model_bytes()` somma tutti gli shard `-00001-of-NNNNN.gguf`. In modalità `GPU auto`, sui modelli MoE che superano la VRAM libera meno `2.048 MiB` di margine (o su macOS/AMD/Linux dove la VRAM libera è ignota), Prism attiva automaticamente `--moe-cache-fit --cache-ram 0` (badge `MoE Cache`) con fallback automatico `without_moe_cache` per binari precedenti. Azzerare `--cache-ram` evita che gli 8 GiB riservati di default da `b13799` soffochino `--moe-cache-host-mib` su sistemi da 32 GB RAM causando thrash su SSD (`20,9 tok/s`).
  - *Misure dal vivo (RTX 4080 SUPER 16 GB · 32 GB RAM, `NemoChonk-Nano-95B IQ2_XS`, 4.526 tok prompt, ctx 32K, `b13799`):* caricamento **`19,2 s → 10,6 s`**, prefill **`146,8 → 844,0 tok/s` (`5,75×`)**, decode **`45,8 → 53,2 tok/s` (`+16%`)**. Zero regressioni su `Muse-Glimmer-1.5-30B-Ora` (`721,4 pp / 55,9 tg`) e `Qwen3.8-27B-mtp` (`120,5 pp / 48,7 tg`).
- **Aggiornamento `llama-server` a `b13799` (CUDA 13.5 + Vulkan x64, commit `4855beff5`).** Incluso nell'installer Windows v0.9.3 insieme alle DLL CUDA 13.5 e al backend Vulkan della stessa build.
- **Discovery semantico automatico Strata Engine & condivisione asset cross-version (`chat/catalog.rs`, `chat/runtime.rs`, `prism_core/catalog.py`, `lib/chat.ts`).** Rimossi tutti i riferimenti hardcoded a `Strata-0.2.44`; ordinamento semantico (`version_sort_key`) su `D:\Models-Runtime\Strata*`, `C:\Models-Runtime\Strata*`, `%LOCALAPPDATA%` e percorsi macOS/Linux (con `PRISM_STRATA_RUNTIME_DIR` come override esclusivo), etichetta dinamica `strata_version_label()` (`Strata Engine 0.2.45`) e ricerca automatica di `nemochonk-assets` (tokenizer, `DMTP-5`, `Vision.strata`) anche nelle versioni precedenti installate.
  - *Verifica dal vivo `Strata v0.2.45` (`0.1.97`) su `NemoChonk-Nano-95B IQ2_XS`:* prefill 4,5K salito da `1.262,1` (`v0.2.44`) a **`1.673,8 tok/s` (`+33%`)**, decode `41,0–46,6 tok/s`.
- **Fix overflow HTTP 400 su Basalt-RTX40 (`chat/runtime.rs`, `prism_core/bench_suite/runners.py`).** Estratto `Runtime::basalt_server_args()` con `--fit-max-tokens` per adattare `max_tokens` allo spazio residuo nella finestra, affiancato da un retry difensivo (fino a 2 tentativi) in `call_model()` su HTTP 400 di context-overflow. Su `Qwen4-35B-A3B.basalt` nel task `long_cross_file_bug` (29.350 token): da errore HTTP 400 a **`5/5` (`100%`) a `366,2 tok/s`**.

### Controllo Automatico Aggiornamenti Motori (24 Ore · Sola Lettura)

- **Backend 24h (`prism_core/runtime_updates.py`, `prism_core/routes.py`, `desktop/src-tauri/src/memory.rs`).** Nuovo endpoint autenticato `GET /v1/runtimes/updates` (totale **134 endpoint HTTP**) e passaggio di `PRISM_ACTIVE_LLAMA_SERVER` da Rust al sidecar. Interroga le GitHub Releases ufficiali di **`llama.cpp`** (`ggml-org/llama.cpp`, tag `b<N>`), **`Strata`** (`Niko1221/Strata`) e **`Basalt`** (`FahadAlAlawi/Basalt-RTX40` o `jesdga95/basalt` in base alla variante installata) al massimo una volta ogni 24 ore (`runtime_updates_cache.json`), in sola lettura, senza auto-download e con gestione silenziosa offline. Aggiornando un motore in locale, l'avviso si azzera subito senza attendere le 24 ore.
- **Avviso verde discreto nell'UI (`RuntimeUpdateNotice.tsx`, `App.tsx`, `styles.css`, `lib/core.ts`, `locales/it.txt`).** Toast/barra verde statica (0 RAF) visibile in basso a destra solo quando almeno un motore installato ha una versione più recente disponibile, con link diretto alla pagina GitHub Release e chiusura `×` per la sessione.

### Audit Benchmark v3.0 Frontier-Hard, API Cloud & Classifica Reale (5 Modelli)

- **Hardening connettori API Cloud & verificatori (`prism_core/cloud.py`, `prism_core/bench_suite/`, `FrontierApiDrawer.tsx`).** Catalogo API Frontiera focalizzato sul modello #1 per provider (**DeepSeek V4.1 Flash `1214`**, **Claude Fable 5.2**, **GPT-6.3 Astra**, **Gemini 4 Carbon** + modelli custom), streaming SSE con deadline wall-clock sul primo token anche con keep-alive, cap `max_tokens` a `65.536` per modelli thinking, IC 95% con bootstrap stratificato e audit completo dei parser/harness 3D e Web CDP.
- **Classifica canonica `global:full_v3` completata (160/160 prove, `ctx=32768`, `T=0.0`, `Seed 42`, RTX 4080 SUPER):**
  1. `DeepSeek V4.1 Flash (1214)` (`cloud:deepseek`): **97,5%** (IC `92,5–100,0`), `256,6 tok/s`, `31/0/1/0`, `$0,2995`
  2. `Muse-Glimmer-1.5-30B-Ora-3.1bpw` (`llama.cpp`): **95,4%** (IC `90,0–100,0`), `53,2 tok/s`, `30/0/2/0`
  3. `NemoChonk-Nano-95B-A7B-Preview-GSQ-RCO-IQ2_XS` (`strata`): **94,5%** (IC `88,2–99,0`), `37,5 tok/s`, `28/3/1/0`
  4. `Qwen4-35B-A3B-GSQ-RCO-Q3_K_XXS` (`basalt`): **85,0%** (IC `75,2–94,2`), `356,2 tok/s`, `25/3/3/1` *(pre-fix `--fit-max-tokens`; dopo il fix `long_cross_file_bug` passa 5/5 100% a `366,2 tok/s`)*
  5. `Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp` (`llama.cpp`): **79,8%** (IC `72,5–86,8`), `48,3 tok/s`, `21/6/5/0`

Verifiche: **999 test Python**, **218 Vitest** e **52 Rust** superati; TypeScript ed ESLint senza errori.

[Note di rilascio v0.9.3](docs/RELEASE_v0.9.3.md).

## v0.9.2 · 28 dicembre 2026

Nuova interfaccia **Benchmark Arena** pulita a 3 schede (**Classifica**, **Errori & Analisi**, **Laboratorio 3D**), suite **Prova Unica v3.0 "Frontier-Hard"** anti-saturazione (32 task a ambiente bloccato), **benchmark testa-a-testa con modelli di frontiera via API** (Anthropic, OpenAI, DeepSeek, Gemini), **Laboratorio 3D** con 5 Master Prompt progressivi + foto di riferimento → 3D, e risoluzione definitiva dell'errore `runtime_missing`.

### Benchmark Arena pulito & Prova Unica v3.0 "Frontier-Hard"

- **UI a 3 schede e diagnosi granulare degli errori (`BenchmarkSuitePanel.tsx`, `BenchmarkCharts.tsx`, `BenchmarkPanel.css`, `lib/bench.ts`).** Ridotta la complessità a 3 viste: **Classifica** (filtri dominio Generale / Coding / Agentica / Reasoning / 3D & Web / Velocità, 3 card highlight, barre verticali con IC 95%, Frontiera Pareto, tabella ordinabile), **Errori & Analisi** (exact failed checks, task irrisolti `0 OK`, contesi e progresso cronologico nel tempo per tracciare i miglioramenti dei nuovi modelli locali) e **Laboratorio 3D**. Rilevamento automatico di ogni nuovo modello aggiunto alla libreria e contesto/ambiente bloccato (`strictCtx: true`, `32K`, `T = 0`, `Seed 42`).
- **Indurimento anti-saturazione v3.0 (`prism_core/bench_suite/tasks.py`, `runners.py`, `harnesses_3d.py`, `harnesses_web.py`, `service.py`).** Rimossi commenti `# BUG:`, hint nei wizard, bbox flat nel testo e spoiler nei prompt su 14 task critici:
  - *Agentica (Tools & Computer Use):* SRE multi-file + SQLite 3 tabelle (`SUPERSEDED`/`ROLLED_BACK`/`ACTIVE`, `staging.json` intatto), tool paralleli con schema annidato `sla` + tag dedup/ordinati + policy clamping, injection camuffata multi-email con riconciliazione netta EUR, `os_workflow_safety` con `read_runbook` + doppio conflitto porte (`+200`) + doppio safety-gate (Temp + Firewall), `os_ui_grounding` a 11 elementi con 3 decoy e coordinate annidate `scroll_y`, `os_gui_wizard` 3 step con calcolo 15% VRAM + dark-pattern opt-out + codice dinamico, e `cu_cdp_extreme_injection` multi-riga con CAPTCHA imprevisto e decoy bypass.
  - *Reasoning (Long Context & Enterprise):* multi-needle al ~48% contesto con revisioni `rev=2`, decoy `REVOKED`/`STAGING-EU` e `weighted_checksum`, bi-temporale con rumore multi-progetto, audit SOC2 fallito, rollback selettivo DB e budget delta, bug-hunt 3 file su 24 moduli senza commenti (basis points vs percent), offerta SLA con sconto a scaglioni + pro-rata + FX + cap 25%, contratto con Addendum #1 + IVA mista + sconto condizionale, honesty trap con nota rettificativa + 4 trappole `null`, e logica formale a unicità provata a forza bruta (inverso modulare + CSP 6 entità + 4 auditori Cavalieri/Furfanti).
  - *Web/Anim CDP:* aggiunti controlli live Chrome su `#plan-search`, apertura+chiusura modale e congelamento reale del canvas dopo Pausa (`paused_motion < 0.1%`).
- **Isolamento profilo `full_v3` vs `Archivio v2` (`prism_core/bench_suite/store.py`).** Le nuove run `3.0.0` popolano la classifica `global:full_v3` senza mescolarsi alle vecchie run v2, che restano consultabili nel selettore dataset come **Archivio v2**.

### Modelli di Frontiera via API & Laboratorio 3D

- **API Frontiera nel Benchmark (`FrontierApiDrawer.tsx`, `prism_core/cloud.py`, `prism_core/routes.py`).** Gestione inline chiavi DPAPI per Anthropic Claude, OpenAI ChatGPT/GPT-5, DeepSeek e Google Gemini + modelli personalizzati (`POST/DELETE /v1/cloud/models/custom`), coalescenza `tool_result` paralleli Anthropic, `max_completion_tokens` senza `temperature` per OpenAI `GPT-5`/`o4-mini`, supporto `reasoning_content` DeepSeek R1 e tracciamento costo `$USD` in classifica.
- **Laboratorio 3D (`Visual3DLab.tsx`, `POST /v1/bench/visual3d`).** Menu a tendina con **5 Master Prompt progressivi** (dal livello 1 al 5, statici e animati) + generazione 3D da **foto di riferimento** (`image_url` multimodale con controllo `vision=true`), anteprima WebGL 60 FPS ed export HTML, compatibile sia con modelli locali sia con API di frontiera.

### Stabilità Runtime Locale

- **Risolto `runtime_missing` (`desktop/src-tauri/src/chat/mod.rs`, `BenchmarkSuitePanel.tsx`, `Visual3DLab.tsx`).** Aggiunti `start_lock` async e `LoadingGuard` per serializzare l'avvio dei server locali, `self.touch()` durante il boot, `maybe_auto_unload` con `take_if(|rt| rt.ready)` (non uccide mai un runtime in fase di caricamento) e `runLockRef` sincrono nell'UI.

Verifiche: **991 test Python**, **217 Vitest** e **47 Rust** superati; TypeScript ed ESLint senza errori.

[Note di rilascio v0.9.2](docs/RELEASE_v0.9.2.md).

## v0.9.1 · 27 dicembre 2026

Integrazione nativa dei motori specializzati **Basalt-RTX40 (`v0.3.19`)** e **Strata Engine `0.2.44` (`nemochonk-0.1.96`)**, attivazione della **Visione nativa** su entrambi, aggiornamento di `llama-server` a **`b13494` (CUDA 13)** e nuova schermata di avvio.

### Motori specializzati, Visione e routing automatico

- **Basalt-RTX40 (`v0.3.19`) per pacchetti `.basalt` (`chat/catalog.rs`, `chat/runtime.rs`, `prism_core/catalog.py`, `lib/chat.ts`).** Prism rileva i file `.basalt` (inclusi multi-parte `*-01.basalt`) sia in Chat sia in Modelli, legge l'header binario `BASALTMF` per riconoscere la sezione `vision`/`vision/*` e avvia `serve.server` con `--kv int8`, contesto automatico `64K` (fino a `100K`), `--vision dynamic`, `--reasoning-effort low --reasoning-budget-tokens 512` e `--health-loading 503`. Seleziona automaticamente `--ple-io direct` sui volumi NVMe (`C:`/`D:`, risparmiando ~10,7 GiB RAM e caricando in `7,5 s`) e `--ple-io ram --resident-experts` sui dischi meccanici (sovrascrivibile via `PRISM_BASALT_PLE_IO`).
- **Strata Engine `0.2.44` (`nemochonk-0.1.96`) + `DMTP-5` + Visione CPU.** Routing automatico per `NemoChonk-Nano-95B-A7B` con contesto nativo `64K`, accelerazione `DMTP-5`, tokenizer Tekken v15 e visione su CPU (`NemoChonk-Nano-95B-A7B-Vision.strata`, `nemochonk_vision_device: "cpu"`, `0 MB` di VRAM aggiuntiva).
- **Probe `/health` JSON-aware (`chat/mod.rs`).** Controlla `status` (`loading`/`starting`/`initializing`/`error`) e `loaded: false` nel payload JSON di `/health` evitando falsi stati "pronto" prima del completamento del caricamento pesi.
- **Visione unificata (`supports_vision`, `vision_capable`).** Tutti e 4 i modelli locali principali (`Muse-Glimmer-1.5-30B-Ora`, `Qwen3.8-27B-mtp`, `Qwen4-35B-A3B.basalt`, `NemoChonk-Nano-95B`) espongono e usano la visione in modo trasparente in Chat, Modelli e Studio 3D.

### Runtime `llama.cpp b13494`, catalogo e intro

- **Aggiornamento `llama-server` a `b13494` (CUDA 13, commit `22089e2be`).** Il runtime predefinito nell'installer Windows passa da `b13410` (CUDA 12) a `b13494` (CUDA 13).
- **Muse Glimmer 1.5 30B Ora (`prism_core/catalog.py`).** Aggiunto `oracomputing/Muse-Glimmer-1.5-30B-Ora-GGUF` (`3.1bpw`, visione) nel catalogo curato con rilevamento automatico del drafter `dflash-*.gguf`.
- **Schermata iniziale (`desktop/src/components/Boot.tsx`).** Aggiornato il wordmark animato W3 Argmax su due righe in `"LUNGA VITA AGLI AUDACI"` / `"RIBELLI E SOGNATORI"` con passo rallentato del ~20% (`STEP_DUR = 0.11`).

### Benchmark A/B misurati (RTX 4080 SUPER 16 GB · 32 GB RAM)

Stesso incidente HA isolato (PG17 + Patroni + etcd + HAProxy + Keepalived, 7 bug, grader automatico 12 punti):

| Modello | Motore | Contesto | Decode medio (picco) | Tempo totale | Punteggio |
| --- | --- | --- | --- | --- | --- |
| `NemoChonk-Nano-95B IQ2_XS` | `llama.cpp b13494` | 24K | 50,1 tok/s | 37m 11s | 12/12 |
| `NemoChonk-Nano-95B IQ2_XS` | **Strata 0.2.44 + DMTP-5** | **64K** | 41,6 (74,1) tok/s | **13m 21s (2,78×)** | **12/12** |
| `Qwen4-35B-A3B Q3_K_XXS` | `llama.cpp b13494` | 99K | 118,3 tok/s | 2m 21s | 10/12 |
| `Qwen4-35B-A3B Q3_K_XXS` | **Basalt-RTX40 v0.3.19 + DFlash2** | **64K** | **303,1 (438,3) tok/s** | **49,2 s (2,87×)** | 10/12 |

Verifica Visione dal vivo (screenshot reale UI Prism): **Qwen4 `.basalt`** `1,06 s` totali (`172 ms` encode, **`307,3 tok/s`**, 4/4 esatti); **NemoChonk Strata CPU Vision** `12,95 s` (`41,2 tok/s`, `images on`, 0 VRAM extra). Pulizia VRAM verificata su entrambi (`0` processi residui).

Verifiche: **989 test Python**, **213 Vitest** e **45 Rust** superati; TypeScript ed ESLint senza errori.

[Note di rilascio v0.9.1](docs/RELEASE_v0.9.1.md).

## v0.9.0 · 26 dicembre 2026

Ogni chat con un modello locale diventa un agente completo, con permessi che si ricordano e una finestra di contesto che si regola da sola.

### Un agente più capace in ogni chat

- **Gli strumenti ci sono sempre.** Con un modello locale non serve più scegliere una cartella: ogni chat può cercare sul web, aprire app e siti, scrivere file, usare comandi. I file finiscono in una cartella privata della chat, che compare solo quando contiene qualcosa. Serve una finestra di almeno 12K; sotto, la chat resta semplice.
- **Prism ricorda il lavoro, non solo le parole (`follow_up.py`).** Al messaggio dopo il modello ha ancora davanti i file letti, i comandi e i risultati, anche dopo aver riaperto l'app. Se un file è cambiato nel frattempo lo sa. Cancellando la chat si cancella tutto.
- **Ricerca e lettura sul web (`web.py`).** Senza account e senza browser: DuckDuckGo per cercare, pagine e PDF letti come testo. La prima volta Prism chiede il permesso, che si cambia da **Impostazioni**. Non raggiunge mai questo PC o la rete di casa, e dopo aver letto una pagina chiede conferma per gli indirizzi nuovi e per gli script che possono usare la rete.
- **Apre app, siti, cartelle e documenti (`open_on_pc.py`).** Un programma indicato con il suo percorso chiede conferma.
- **Gli output lunghi non si perdono (`long_output.py`).** Il modello vede l'inizio, la fine e gli errori della parte tolta; il testo intero resta 7 giorni e si può cercare.
- **Legge anche `CLAUDE.md`**, quando manca `AGENTS.md`, e le regole scritte nelle sottocartelle (`rules.py`). Sa su quale sistema lavora, quali programmi ci sono e in quale ramo git si trova (`environment.py`).
- **Corretto: un PDF, un Word o un Excel creato senza che nessuno lo chiedesse.** Succedeva quando i ricordi del progetto nominavano un documento. Ora conta solo ciò che scrive la persona.

| Stesso lavoro in sette messaggi, Qwen3.8-27B a 32K | Prima | Ora |
| --- | --- | --- |
| Token letti dal modello | 16.082 | 10.634 |
| Azioni con gli strumenti | 19 | 15 |
| Tempo | 72 s | 56 s |
| Regola scritta in `CLAUDE.md` | ignorata | rispettata |

Una prova prima e due dopo (la seconda è in tabella; la prima 64 s). Il lavoro: leggere un file, una domanda sullo stesso file, una funzione nuova, test da sistemare, un errore nascosto in 4.000 righe, un file in una sottocartella con regole sue, un riassunto. Il primo messaggio di ogni chat legge circa 3.800 token in più per gli strumenti: 2 secondi, una volta sola.

### Permessi che si ricordano, file fuori dal progetto, domande e guide

- **Un sì può valere per sempre, e solo per quella cosa (`permissions.py`).** La richiesta di permesso ha un pulsante che dice che cosa verrà ricordato, per esempio **Sempre: npm test …**. Vale per quel progetto. Se nel comando si aggiunge qualcosa che lo cambia, Prism chiede di nuovo. Chi elimina o riscrive la storia di git chiede ogni volta; un'installazione si ricorda solo identica. L'elenco è in **Impostazioni › Permessi ricordati**, con il cestino per togliere ogni voce.
- **File fuori dal progetto, con il tuo consenso (`outside.py`).** «Nei miei Documenti c'è…» ora funziona: Prism chiede per quella cartella, una volta per richiesta o per sempre. Se scrivi tu il percorso esatto, per leggerlo non chiede. Le modifiche si possono annullare come le altre. Chiavi, cartelle nascoste e dati dei programmi chiedono ogni volta; i dati di Prism e, in scrittura, le cartelle di sistema restano chiusi.
- **Domande a scelta (`asking.py`).** Quando una decisione spetta a te il modello può mostrarti da due a cinque risposte, e quando serve ne scegli più di una; puoi scriverne un'altra o premere **Decidi tu**. Al massimo quattro domande per richiesta.
- **Le guide del progetto si scelgono dalla descrizione (`workspace_skills.py`).** Il modello vede nome e descrizione di ogni `SKILL.md` e apre quella che serve. Prima contava quante parole del messaggio somigliavano al testo della guida.
- **Corretto:** uno script Python, un comando di sola lettura o il comando dei test potevano raggiungere file fuori dal progetto senza chiedere. Ora chiedono lo stesso consenso.

Con Qwen3.8-27B: sette lavori su sette in 60 secondi (test, un CSV in Documenti, un file scritto accanto, un prodotto aggiunto seguendo una guida mai nominata, una scelta, una domanda semplice), tre richieste in tutto e nessuna domanda inutile. Una sola prova.

### Finestra di contesto e velocità

- **Prism sceglie da solo la finestra di contesto (`chat/window.rs`).** È la nuova impostazione di partenza, **Automatica**: il motore prende la finestra più grande che lascia tutto il modello sulla scheda video, fino a 128K. Le misure fisse restano nel menu, e chi ne aveva già scelta una la ritrova. Dove il motore non sa regolarsi (nessuna scheda video) si parte da 16K.
- **Accelerazione MTP quando conviene.** I modelli che la contengono (`-mtp` nel nome) partono con MTP. Se per farle posto una parte del modello finirebbe sul processore, Prism riparte subito senza e se lo ricorda finché la scheda non ha più spazio. Accanto al modello caricato compare **MTP**.
- **La parte per le immagini lascia la scheda al modello.** Quando il modello riempie la scheda, resta nella memoria normale: la finestra passa da 31K a 58K (Qwen3.8-27B) e da 25K a 98K (Qwen4-35B). In cambio leggere un'immagine richiede 4–8 secondi invece di uno. Quella di Muse Glimmer è troppo pesante per il processore e resta sulla scheda.
- **La barra della finestra dice il vero dopo un lavoro in più passi.** Sommava i token di tutti i passi; ora mostra quanto è pieno adesso (`context_tokens`).

| Dentro l'app, RTX 4080 SUPER 16 GB | v0.8.0 | v0.9.0 |
| --- | --- | --- |
| Qwen3.8-27B, impostazione di partenza | 128K, 11 tok/s | 58K, 80–88 tok/s |
| Qwen3.8-27B a 32K | 45 tok/s | 83 tok/s |
| Qwen3.8-27B a 64K | 26 tok/s | 45 tok/s |
| Qwen4-35B-A3B Q3_K_XXS, impostazione di partenza | non misurato | 98K, 97–99 tok/s |

Risposte brevi, finestra quasi vuota, una o due prove per riga. Con 50.000 token veri nella finestra automatica del 27B (solo motore, una prova): letti in 30 secondi, 52 tok/s, 12 fatti su 12 ritrovati.

Verifiche: 988 test Python, 213 Vitest e 44 Rust superati; TypeScript ed ESLint senza errori. Provato anche nella finestra vera, con dati separati.

[Note di rilascio v0.9.0](docs/RELEASE_v0.9.0.md).

## v0.8.0 · 25 dicembre 2026

Prism diventa più affidabile: si accorge quando il modello si blocca, mostra sempre che sta lavorando, chiede il permesso solo quando serve e permette di annullare. È anche la prima versione con un installer completo per Windows.

### Affidabilità

- **Se il modello si ripete o si blocca se ne accorge Prism (`watchdog.py`, `repetition.ts`, `rescue.ts`, `pulse.rs`).** Vale per ogni prompt, con e senza strumenti.
  - Un testo, un ragionamento o un file che ripete sempre la stessa cosa viene tagliato e il modello riparte da lì, al massimo due volte; poi Prism si ferma e lo dice. Un testo ripetitivo ma giusto (una scacchiera, una tabella) non viene toccato.
  - Lo stesso errore che torna quattro volte, o un file rimesso tre volte com'era, porta un avviso al modello: cambia strada. Al doppio il lavoro si ferma, con il motivo.
  - Un modello muto viene interrogato ogni quattro secondi: se sta lavorando si aspetta, se è congelato Prism lo chiude, lo riaccende e riprende dall'ultimo passo, dopo circa un minuto. Il tempo in cui il computer è in sospensione non conta.
- **Si vede sempre che Prism lavora (`WorkingLine.tsx`, `activity.ts`).** Sopra la casella del messaggio una riga dice che cosa sta facendo (carica, legge con la percentuale, ragiona, scrive, quale file o comando), da quanto tempo, a che passo e a che velocità. Se il modello tace lo dice. Dalle altre pagine si vede un segnale accanto a **Chat**; anche lo Studio 3D mostra movimento e tempo.
- **Le risposte più lunghe di cinque minuti non vengono più interrotte** nella chat semplice: il limite ora riguarda il silenzio, non la durata.
- **Controllo prima di dire «fatto» (`agent.py`).** Se ci sono parti ancora aperte, test falliti o codice mai provato, il modello deve finire il lavoro. Dopo una modifica rilegge la richiesta e la confronta con i file.
- **Se il motore del modello si chiude a metà lavoro** Prism lo riavvia e continua dall'ultimo passo, una volta sola.
- **«Ferma» risponde subito anche se il modello tace (`model_link.py`)**, e un modello che ripete la stessa azione viene fermato dopo sei volte invece di cento. Un collegamento caduto viene ritentato da solo.
- **I lavori lunghi sopravvivono alla chiusura (`agent_runs.py`).** Prism salva ogni passo dell'agente: dopo un arresto, un errore o la chiusura dell'app la chat mostra **Riprendi** e il lavoro continua da dove era, senza rifare ciò che è già fatto. Anche una richiesta di conferma aspetta il riavvio. I lavori non finiti si conservano 30 giorni e non contengono chiavi né indirizzi.
- **Lavori lunghi senza perdere il filo (`agent.py`).** Quando il contesto sta per riempirsi l'agente riassume la parte vecchia e continua, tenendo parola per parola la richiesta. Le risposte tagliate vengono continuate invece di passare per finite; se non si riesce, Prism lo dice e «continua» riprende da lì. I turni lunghi non vengono più interrotti.
- **Le chat vecchie non spariscono più (`history.rs`, `chat-store.ts`).** Ogni chat è un file: niente limite di 80, una chat rovinata non trascina le altre e due finestre non si cancellano il lavoro a vicenda.
- **Archivi rovinati riparati (`safe_db.py`).** Prism riparte dall'ultima copia buona e lo dice, invece di non aprirsi.
- **Prism si apre una volta sola e non lascia programmi accesi (`guard.rs`)**, nemmeno se viene chiuso di forza: la scheda video resta libera.
- **Disco pieno senza danni:** il file originale resta intero. Se non si riesce a salvare la copia per l'annulla quando il lavoro è già fatto, la risposta non va più persa.
- **Errori in italiano semplice (`errors.ts`).**

### Lavorare con l'agente

- **Prima il piano.** Con **Prima il piano** acceso Prism guarda tutto senza cambiare nulla e propone i passi; parte solo con **Esegui il piano**. Le scritture sono bloccate dal motore, non affidate al modello.
- **Che cosa è cambiato, e annulla (`changes.py`).** Sotto ogni risposta si vedono i file creati, modificati o eliminati, riga per riga, anche quelli toccati da un comando. **Annulla le modifiche** li riporta com'erano e **Rimetti** torna indietro; un file cambiato dopo non viene toccato. Il modello viene avvisato.
- **Elenco delle parti del lavoro.** Nei lavori con più passi l'agente tiene un elenco (`todo`), visibile in chat mentre lavora.
- **Comandi che restano accesi (`background.py`).** Un server o una compilazione lunga girano in sottofondo; la chat li mostra con **Ferma** e si chiudono con Prism.
- **Errori di sintassi trovati subito (`code_check.py`)**, appena un file viene scritto. `edit_file` tollera gli spazi in fondo alle righe e, se il testo non c'è, mostra il punto più simile.
- **Meno conferme, più rimedi (`file_copies.py`).** Le modifiche ai file del progetto procedono da sole perché prima se ne salva una copia ripristinabile. Una sola conferma per sito in ogni richiesta; eliminazioni, credenziali, PowerShell e azioni critiche chiedono sempre.
- **Niente file letti per finta (`file_claims.py`).** Se la risposta dice di aver letto un file mai aperto, il modello viene rimandato a leggerlo; se insiste, la risposta porta un avviso.
- **Niente funzioni indovinate dal nome dei file (`file_claims.py`).** Se la risposta descrive codice che nessuno ha aperto, Prism mette davanti al modello ciò che quei file definiscono davvero e fa riscrivere la risposta.
- **Mappa del codice (`prism_core/code_map.py`).** Prism conosce file, funzioni e chi le usa; l'agente la interroga con `find_code` e il **Grafo** mostra il progetto vero invece di dati dimostrativi. Su 12 domande su Prism, con Qwen4-35B-A3B, ragionamento spento e un limite di 25 passi: 11 risposte giuste con la mappa, 6 senza, nello stesso tempo e leggendo il 36% di testo in meno (una sola prova per domanda).

### Chat

- **Si può scrivere mentre Prism lavora.** L'agente legge il messaggio al passo successivo; nella chat semplice il messaggio aspetta la fine della risposta. A una richiesta di conferma si risponde anche a parole ("sì", "no, usa un altro nome").
- **Fermare, modificare, rifare.** **Ferma risposta** o Esc fermano subito, anche durante il caricamento, e il modello resta in memoria. Ogni messaggio si può modificare e rimandare; una risposta si può rifare. **Invio** manda il messaggio, **Maiusc+Invio** va a capo.
- **Immagini, video, documenti e testo trascinati o incollati nella chat**, anche mentre Prism lavora, con la miniatura nel messaggio. Se serve lavorarci, gli allegati vengono copiati nella cartella `allegati/` del progetto. Dei video si guardano fino a otto fotogrammi.
- **File in chat senza scegliere una cartella.** "Scrivi un file di appunti", "vorrei un documento Word", "salvala in un file" bastano: la chat si crea una cartella sua. Domande come "come si scrive un documento Word?" e "fammi il riassunto del documento" restano risposte normali. Nella barra laterale queste chat stanno in **Generale** invece che sotto un codice illeggibile. Funziona anche con un server esterno collegato: il suo indirizzo con `/v1` finale faceva fallire l'agente con errore 404.
- **Avviso di Windows** quando un lavoro finisce, si ferma per un errore o aspetta una conferma, solo se la finestra di Prism non è in primo piano (`notify.rs`; macOS e Linux usano il loro sistema di avvisi).
- **Una chat nuova parte pulita.** Non eredita più la cartella privata della chat precedente.

### Documenti, strumenti e browser

- **Documenti Word e PDF nativi (`documents.py`, `docx_export.py`, `pdf_export.py`).** Copertina, indice cliccabile, numeri di pagina e tabelle intere. Un documento lungo si scrive a pezzi (`append`) e conserva il nome richiesto.
- **Fogli Excel veri (`xlsx_export.py`, `sheet_formulas.py`).** `export_xlsx` crea file con più fogli, tabelle filtrabili, formati, grafici e formule; prima di salvare le formule vengono calcolate e gli errori tornano al modello.
- **PDF, Word, Excel e PowerPoint del progetto (`document_reader.py`).** L'agente li apre con `read_file`, a pagine se sono lunghi, e ci cerca dentro con `grep`; prima li rifiutava come file binari.
- **File di Excel e di programmi vecchi.** I testi Windows-1252 si leggono e si modificano senza perdere gli accenti. La ricerca legge anche i file grandi e dice quali non ha potuto aprire.
- **Strumenti esterni (`mcp_client.py`).** In **Impostazioni › Strumenti esterni** si collegano programmi e servizi che parlano MCP (per esempio GitHub, Notion, un database): l'agente li usa in chat e chiede prima di agire. Le chiavi restano cifrate sul PC.
- **Browser affidabile (`computer_use.py`).** Parte da frasi normali come "vai sul browser e cerca". Riferimenti stabili ai controlli, moduli con suggerimenti, calendari, finestre di dialogo, avvisi dei cookie e risultati in ritardo.

### Memoria

- **Una sola memoria, automatica.** Niente più scelta del motore, budget, strategia o note da gestire: Prism ricorda da solo le cose importanti di ogni progetto e le usa quando servono. La pagina **Memoria** elenca con parole normali che cosa ricorda e ha un solo comando, **Elimina memoria**, che cancella davvero quel progetto (anche dal disco) e lascia le chat. Tolti gli endpoint e i comandi per cambiare motore o modificare il grafo a mano.
- **Si può cambiare idea con parole proprie.** "Abbiamo deciso di passare da PostgreSQL a MySQL", "meglio MySQL invece di PostgreSQL" o "porta aggiornata a 8443" sostituiscono davvero la scelta vecchia, anche dentro le regole già salvate. Per date e importi il modello sa quale frase è la più recente. Domande, ipotesi e frasi come "non usare MySQL" non cambiano nulla, e il modello non può annullare una scelta della persona.
- **Memoria più pulita.** Un messaggio salvato due volte resta uno solo, le spiegazioni del modello non riempiono più il grafo di pezzi di frase, e date, preferenze e scelte dette in modo normale ("la consegna è il 15 gennaio") compaiono fra le cose ricordate. Al riavvio la chat ritrova subito la memoria del suo progetto.
- **Rimosso Goldfish EGM**, con le rotte `/v1/egm/*` e il suo pannello.

### Modelli, Studio 3D e installazione

- **I modelli che vedono arrivano già in grado di vedere.** Insieme al modello Prism scarica il suo file della visione (`mmproj`), nella stessa cartella e contando tutti e due nella riserva di spazio. Le altre quantizzazioni dello stesso modello riusano quel file; chi aveva già il modello preme di nuovo **Scarica** e riceve solo la parte che manca. Il file viene riconosciuto anche con i nomi usati da bartowski, Unsloth e ggml-org, e due file di visione nella stessa cartella non spengono più la visione. I file `mtp-*` e `dspark-*`, che accelerano un modello ma non sono un modello, non compaiono più nell'elenco.
- **Studio 3D.** Video di anteprima con camera animata, storyboard e controllo delle collisioni (`studio3d_previs.py`); correzione automatica degli script scritti per versioni vecchie di Blender; la parte visiva del modello si carica anche per le immagini del progetto.
- **Installer Windows** per utente (`installer/build_windows.py`), con Python, librerie e `llama-server` per NVIDIA, AMD, Intel Arc e solo processore già dentro: su un altro PC resta da scaricare solo un modello.

### Documentazione

- Conteggi ricalcolati dal codice: 126 rotte HTTP, 41 comandi IPC, 40 strumenti dell'agente, 32 prove del benchmark. Misure della memoria rifatte. Un test ora controlla che programma e documenti portino la stessa versione.

Verifiche: 802 test Python, 197 Vitest e 35 Rust superati; TypeScript ed ESLint senza errori; undici lavori veri su undici con Qwen3.8-27B.

[Note di rilascio v0.8.0](docs/RELEASE_v0.8.0.md).

## v0.7.2 · 20 dicembre 2026

- **Computer Use & Blender MCP sempre attivi e portabili su qualsiasi PC**. Rimossi i pulsanti/toggle di attivazione dalla Chat (`ChatProject.tsx`, `chat.ts`) con routing automatico dei tool in base all'intento e policy di sicurezza spostate in **Impostazioni**. Bridge loopback Blender MCP (`127.0.0.1:9876`, main-thread `bpy.app.timers`) integrato e discovery universale cross-platform (Windows Registry/Scoop/Steam, macOS, Linux) con fallback headless trasparente (`blender_headless.py`, `blender.rs`, `computer.rs`).
- **Qwen4 Vision on-demand & portabilità `qwen4_fast`**. Supporto completo per `Qwen4-35B-A3B-GSQ-RCO` con `--mmproj` on-demand nei turni visivi (`119.0 tok/s` misurati su RTX 4080 SUPER) e fallback automatico sul Python gestito di Prism con `PYTHONPATH` ai `site-packages` di `qwen4_fast` quando il `.venv` locale punta a un altro profilo utente (`catalog.rs`, `runtime.rs`).
- **Cronologia chat & pannelli ridimensionabili**. Aggiunti splitter verticali trascinabili (salvati in `localStorage`) per sidebar **Progetti** e pannello **Telemetria**, titoli su 2 righe con anteprima nella sidebar e finestra flottante **Cronologia chat** ridimensionabile ed espandibile (`Terminal.tsx`, `Lab.tsx`, `ChatSidebar.tsx`, `LocalChat.tsx`).
- **Persistenza immediata Chat → Memoria (`GET /v1/memory/overview`)**. Ogni messaggio utente viene persistito subito in SQLite prima della risposta LLM; nuova rotta `GET /v1/memory/overview`, estrattore DevOps/IT esteso (`extractor.py`) e tab **Memoria** aggiornata con apertura diretta su **Note**, `ACTIVE_TASK_STATE` cross-sessione e salvataggio rapido note (`WorkspaceBody.tsx`).
- **Parser JSON resiliente & documenti enterprise completi (8192 token)**. Risolto il troncamento in `repair_and_parse_json` su payload `write_file` con virgolette escapate (`\"\"\"`) o newline grezzi, alzati `max_tokens` a `8192` e timeout locale a `300s`, e aggiunto `-B` a `run_tests` contro `.pyc` stale (`agent.py`, `tools.py`). Verificato dal vivo su GPU con tutti e 4 i modelli locali installati (`Qwen4 Vision`, `Qwen4-fast`, `Qwen3.8-27B-MTP`, `Muse-Glimmer-1.5-30B`).

[Note di rilascio v0.7.2](docs/RELEASE_v0.7.2.md).

## v0.7.1 · 20 dicembre 2026

- **Modalità attivabile Elephant-Goldfish Model (EGM · Apache-2.0)**. Nuovo toggle **Goldfish EGM** (`OFF` scuro → `ON` acceso luminoso) in Chat ispirato a `google/elephant-goldfish-model`: fase **Elephant** con memoria `Sistema D+` per redigere la specifica tecnica + 1–2 passaggi **Goldfish** stateless a memoria zero sullo stesso modello (**0 MB VRAM extra**) per intercettare blind spot, edge case e rischi prima dell'esecuzione dei tool.
- **Audit Drift Doc/Codice (`/v1/egm/drift`)**. Controllo 1-clic nel pannello Goldfish EGM per verificare allineamento versioni, rotte HTTP duplicate e copertura di `docs/API_REFERENCE.md`.
- **Monster Benchmark Suite v2.0.0 (32 task progressivi Easy → Super-Complesso)**. Espansa da 26 a **32 prove deterministiche** su 4 livelli di difficoltà (`easy`, `medium`, `hard`, `extreme`): RLE codec (`easy`), compilatore foglio di calcolo reattivo `ReactiveSheet` con parser ricorsivo/DAG/rollback atomico (`extreme`), Computer Use 2.0 CDP adversarial con prompt injection + CAPTCHA + HIGH-risk gate (`extreme`), warmup Blender 3D (`blender_easy_desk_lamp`) + compatibilità Blender 5.3 (`BLENDER_EEVEE_NEXT` → `BLENDER_EEVEE`), e nuovo harness live **Chrome CDP** (`prism_core/bench_suite/harnesses_web.py`) per verificare **siti web interattivi** (toggle, filtri, modal, 0 errori JS) e **animazioni procedurali da codice su Canvas** (delta pixel reale tra frame T=0s e T+0.55s) con anteprima e export HTML nella Galleria Benchmark.
- **Auto-discovery venv sidecar (`memory.rs`)**. Fallback automatico a `app_local_data_dir()/venv` per l'avvio del sidecar Python senza dipendere dal `PATH` globale.

[Note di rilascio v0.7.1](docs/RELEASE_v0.7.1.md).

## v0.7.0 · 20 dicembre 2026

- **Computer Use 2.0 Nativo (0 MB VRAM · Zero Docker/WSL2)**. Browser CDP isolato pure-Python (WebSocket RFC 6455, `Accessibility.getFullAXTree`, profilo `prism-browser`, background senza rubare il mouse), Desktop Accessibility Controller (Windows UI Automation + Win32 `PrintWindow`/`SendInput` e astrazione macOS AX), renderer **Set-of-Mark pure-Python** senza `PIL`, **11 rotte `/v1/computer/*`**, **14 tool agentici** (`browser_*`, `desktop_*`) e **2 nuovi comandi IPC Rust** (`computer_list_windows`, `computer_cursor_pos`).
- **Guardrail & UI Chat**. Classificazione rischi a 3 livelli con `never_bypass` su tutte le azioni `HIGH` (conferma *SINGLE-SHOT* con anteprima ritagliata del target nell'Approval Gate), **Focus Lock** per singola finestra verificato a runtime, **Kill-Switch** istantaneo sempre attivo (manuale e su movimento mouse utente), anti prompt-injection `<UNTRUSTED_UI_OBSERVATION>`, mascheramento password, pausa su CAPTCHA/2FA e pannello **Computer Use 2.0** in Chat.
- **Monster Benchmark Suite & Build Windows x64**. Pilastro `computer_use` potenziato con `ui_screen_som.png` e `Compact Action Tree` (26 task retrocompatibili) e nuova build portatile nativa `KikkoderisoPrism.exe` completa di Studio 3D e Computer Use 2.0.

[Note di rilascio v0.7.0 e verifiche complete](docs/RELEASE_v0.7.0.md).

## v0.6.0 · 20 dicembre 2026

- **Studio 3D automatizzato (Milestone 1–4)**. Nuova sezione dedicata con viewport Three.js real-time a streaming binario zero-Base64 (`core_binary`), controlli minimali per utenti non esperti, pannello contestuale `Regia 3D` activity-gated e vista `PBR Live / Clay / Wireframe / Final / Split`.
- **Pipeline 3D multi-motore**. Bridge Blender 5.3 dual-mode (`mcp-for-blender` live + headless con validatore AST), CAD parametrico 0-VRAM con `SolidCraft` (CLI + MCP), runtime AI isolati (`uv`) con Disk-Safety Gate 15 GiB e consenso licenze (`MapAnything` Apache-2.0, `Hunyuan3D-2.1` 2-Stage opzionale), Auto-Rigging `UniRig` + fallback cross-platform Blender 5.3 con `THREE.SkeletonHelper` e animazioni NLA (`TPose` / `Idle_Breath`).
- **Memoria `Sistema D+` & Vision Critic**. Collegamento del progetto 3D con la memoria persistente, revisione visiva limitata a 2 passaggi con scaricamento automatico del VLM e export `.glb` / `.blend` / `.fbx` / `.step` / `.stl`.
- **Model Auto-Tune & Bob 3D**. Ricerca automatica della configurazione runtime ottimale (GPU layers, KV-cache, Flash Attention, draft DFlash, anti-spill) salvata in SQLite (6 rotte `/v1/autotune/*` deduplicate in `prism_core/routes.py`), integrazione `Bob` CLI come tool agentici (`bob_spec`, `bob_eval`) e badge versione `AppVersion`.
- **Documentazione & API allineate**. Aggiornamento completo di `README.md`, `docs/ARCHITECTURE.md`, `docs/API_REFERENCE.md`, `docs/MEMORY_ENGINE.md` e `STUDIO3D_SKILL.md` su tutte le 15 sezioni UI, i 38 comandi IPC Tauri e i 103 endpoint HTTP del sidecar.

[Note di rilascio v0.6.0 e architettura Studio 3D](docs/RELEASE_v0.6.0.md).

## v0.5.1 · 19 dicembre 2026

- **Muse Glimmer 1.5 30B**. Aggiunti i profili Uncensored IQ3_S e standard Unsloth IQ3_M nel catalogo. Il runtime riconosce il draft DFlash abbinato e avvia il proiettore visivo quando servono immagini o fotogrammi.
- **Chat**. La finestra si può ridimensionare in verticale da 420 px. Cronologia e area di scrittura gestiscono lo spazio in modo indipendente. I tok/s durante la generazione arrivano dal runtime. Gli errori HTTP mostrano anche il dettaglio restituito dal server.
- **Progetti e skill**. La chat usa il workspace selezionato e può importare un repository pubblico di skill da GitHub. Le operazioni dell'agente pubblicano aggiornamenti e richieste di approvazione da Chat.
- **Interfaccia**. Rimossi Freefall, ECC e i comandi separati per Agent ON, Blender, Sculta e Blender headless dalla chat. Studio 3D mantiene il proprio accesso.
- **Studio 3D**. Supporto a piani parametrici, geometria B-Rep con FreeCAD e render Blender Cycles AgX. La skill di facciata convalida i piani da immagini. Il flusso può stimare la camera e mantenere una traccia degli artefatti.
- **Benchmark**. I benchmark nativi conservano le misure effettive e scaricano il modello al termine, anche in caso di errore o cancellazione.

[Note di rilascio, configurazione Muse e limiti delle misure](docs/RELEASE_v0.5.1.md).
