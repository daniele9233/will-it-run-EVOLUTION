# Kikkoderiso Prism v0.9.3

![Prism v0.9.3](../assets/prism-v0.9.3.svg)

Questa versione potenzia in modo sostanziale i tre motori di inferenza locali di Prism — **cache dinamica degli expert MoE** in `llama.cpp` (`--moe-cache-fit --cache-ram 0` + aggiornamento a **`llama-server b13799`** CUDA 13.5 / Vulkan), **discovery semantico automatico di Strata Engine** (con condivisione asset cross-version e supporto nativo a **`Strata v0.2.45` / engine `0.1.97`**) e **fix del context-overflow HTTP 400 di Basalt-RTX40** (`--fit-max-tokens` + retry difensivo) — aggiunge un **controllo automatico ogni 24 ore in sola lettura** con avviso verde discreto quando `llama.cpp`, `Strata` o `Basalt` pubblicano una nuova release, e consolida l'audit approfondito dei 4 connettori API Cloud e dei verificatori del **Benchmark v3.0 Frontier-Hard** con la classifica completa misurata su 5 modelli (160/160 prove).

## Installazione su Windows

1. Apri `KikkoderisoPrism_0.9.3_x64-setup.exe`. Se vuoi, prima confronta l'impronta in `SHA256SUMS.txt`.
2. Non servono diritti di amministratore. L'installer non è firmato, quindi Windows SmartScreen avvisa: **Ulteriori informazioni › Esegui comunque**.
3. Su un PC nuovo resta da scaricare solo un modello, dalla pagina **Modelli**.

**Se usi già Prism** installala sopra la versione precedente: chat, memoria, chiavi DPAPI, modelli, `model-libraries.json`, risultati dei benchmark v3/v2 e impostazioni restano invariati; il runtime incluso si aggiorna automaticamente a `llama-server b13799` (CUDA 13.5 + Vulkan).

## Novità principali

### 1. Cache Dinamica Expert MoE in `llama.cpp` (`--moe-cache-fit --cache-ram 0`) & `llama-server b13799`

- **Rilevamento automatico MoE e multi-shard (`desktop/src-tauri/src/chat/catalog.rs`):** `read_gguf_meta()` legge la chiave `*.expert_count` dall'header GGUF (`is_moe_gguf()`) e `total_model_bytes()` somma automaticamente tutti gli shard `-00001-of-NNNNN.gguf` invece di contare solo il primo file.
- **Attivazione automatica di `--moe-cache-fit --cache-ram 0` (`chat/window.rs`, `chat/runtime.rs`, `chat/mod.rs`):** in modalità `GPU auto`, quando un modello MoE GGUF supera la VRAM libera meno `2.048 MiB` di margine (oppure su macOS/AMD/Linux dove la VRAM libera non è stimabile a priori), Prism attiva automaticamente lo swapping dinamico degli expert in VRAM/RAM (`--moe-cache-fit`) abbinato a `--cache-ram 0` ed espone il badge **`MoE Cache`** nel riepilogo runtime.
  - **Perché `--cache-ram 0` è decisivo su PC da 32 GB RAM:** `llama-server b13799` riserva di default `8 GiB` di RAM a `--cache-ram 8192` (cache prompt in RAM), riducendo lo spazio disponibile per `--moe-cache-host-mib` fino a `5,8 GiB` e costringendo il motore a leggere gli expert direttamente da SSD (crollo a `20,9 tok/s`). Con `--cache-ram 0` la cache pinned in RAM sale a `14,6 GiB` (+ `11,4 GiB` in VRAM = `26 GiB` totali per `25,86 GiB` di expert di NemoChonk), mantenendo intatta la KV-cache GPU single-slot.
  - **Fallback retrocompatibile automatico:** se viene usato un binario `llama-server` precedente che non riconosce `--moe-cache-fit`, `ChatEngine` riprova automaticamente senza il flag (`without_moe_cache`) senza bloccare l'avvio.
- **Aggiornamento `llama-server` a `b13799` (CUDA 13.5 + Vulkan x64, commit `4855beff5`):** integrato nell'installer Windows v0.9.3 insieme alle librerie CUDA 13.5 e al backend Vulkan della stessa identica build.

#### Misure reali A/B su RTX 4080 SUPER 16 GB · 32 GB RAM (`llama.cpp b13799`, prompt 4.526 tok, ctx 32K)

| Modello | Configurazione | Caricamento | Prefill (`pp`) | Decode (`tg`) |
| :--- | :--- | :---: | :---: | :---: |
| `NemoChonk-Nano-95B IQ2_XS` | `--fit on` standard | `19,2 s` | `146,8 tok/s` | `45,8 tok/s` |
| `NemoChonk-Nano-95B IQ2_XS` | `--moe-cache-fit` (senza `--cache-ram 0`) | `10,8 s` | `~680 tok/s` | `20,9 tok/s` *(SSD thrash)* |
| `NemoChonk-Nano-95B IQ2_XS` | **`--moe-cache-fit --cache-ram 0`** *(nuovo default Prism)* | **`10,6 s`** | **`844,0 tok/s` (`5,75×`)** | **`53,2 tok/s` (`+16%`)** |
| `Muse-Glimmer-1.5-30B-Ora` + `mmproj` | `llama.cpp b13799` (verifica nessuna regressione) | `8,8 s` | `721,4 tok/s` | `55,9 tok/s` |
| `Qwen3.8-27B-mtp` + `mmproj` in RAM | `llama.cpp b13799` (verifica nessuna regressione) | `8,8 s` | `120,5 tok/s` | `48,7 tok/s` |

### 2. Discovery Dinamico Semantico per Strata Engine & Supporto `Strata v0.2.45` (`engine 0.1.97`)

- **Rimozione di tutti i percorsi `Strata-0.2.44` hardcoded (`chat/catalog.rs`, `chat/runtime.rs`, `prism_core/catalog.py`, `desktop/src/lib/chat.ts`):** Prism ora scansiona dinamicamente `D:\Models-Runtime\Strata*`, `C:\Models-Runtime\Strata*`, `%LOCALAPPDATA%` (Windows) e le directory equivalenti su macOS/Linux ordinandole per versione semantica (`version_sort_key`, così `0.2.45 > 0.2.44` e `0.2.10 > 0.2.9`), mantenendo `PRISM_STRATA_RUNTIME_DIR` come override esclusivo.
- **Condivisione automatica degli asset cross-version (`nemochonk_asset_roots`):** quando si installa una nuova release di Strata (es. `Strata-0.2.45`), Prism riutilizza automaticamente tokenizer, `DMTP-5` e pacchetto visione (`NemoChonk-Nano-95B-A7B-Vision.strata`) presenti nella cartella `nemochonk-assets` di una versione precedente senza duplicare gigabyte di file.
- **Etichetta backend dinamica (`strata_version_label`):** l'UI mostra automaticamente la versione reale rilevata (es. `Strata Engine 0.2.45`).
- **Verifica dal vivo `Strata v0.2.45` (`control-0.1.97` + `nemochonk-0.1.97`, CUDA 13) su `NemoChonk-Nano-95B IQ2_XS`:** prefill su prompt da 4,5K passato da `1.262,1 tok/s` (`v0.2.44`) a **`1.673,8 tok/s` (`+33%`)**, con decode stabile a **`41,0–46,6 tok/s`**.

### 3. Fix Context-Overflow HTTP 400 su Basalt-RTX40 (`--fit-max-tokens` + Retry Difensivo)

- **Flag nativo `--fit-max-tokens` (`desktop/src-tauri/src/chat/runtime.rs`):** estratto `Runtime::basalt_server_args()` aggiungendo `--fit-max-tokens`, così Basalt-RTX40 riduce automaticamente `max_tokens` allo spazio residuo nella finestra invece di restituire `HTTP 400 Bad Request` sui prompt lunghi (~29K token con `ctx=32768` e `max_tokens=6144`).
- **Retry difensivo in `prism_core/bench_suite/runners.py`:** `call_model()` gestisce ora fino a 2 retry con riduzione progressiva di `max_tokens` su qualunque server locale OpenAI-compatible che segnali overflow di contesto via HTTP 400.
- **Verifica dal vivo (`Qwen4-35B-A3B.basalt` sul task `long_cross_file_bug`, 29.350 token di prompt):** da `HTTP 400 Bad Request` (`0%`) a **`5/5` (`100%`) a `366,2 tok/s`**.

### 4. Controllo Automatico Ogni 24 Ore per `llama.cpp`, `Strata` e `Basalt` (Sola Lettura)

- **Modulo backend cross-platform (`prism_core/runtime_updates.py` + `GET /v1/runtimes/updates`):**
  - Rileva le versioni realmente installate sul PC per **`llama.cpp`** (ricevendo da Rust `PRISM_ACTIVE_LLAMA_SERVER` in `memory.rs` e leggendo `llama-server --version` / cartella build), **`Strata`** e **`Basalt`** (distinguendo automaticamente **`Basalt-RTX40`** su `FahadAlAlawi/Basalt-RTX40` da **`Basalt`** upstream su `jesdga95/basalt`).
  - Interroga le GitHub Releases ufficiali (`ggml-org/llama.cpp` filtrando le build `b<N>`, `Niko1221/Strata`, `FahadAlAlawi/Basalt-RTX40` / `jesdga95/basalt`) **al massimo una volta ogni 24 ore** salvando il risultato in `runtime_updates_cache.json`.
  - **Sola lettura e resiliente offline:** non scarica né modifica mai alcun binario; se il PC è offline fallisce in silenzio senza errori in UI; se aggiorni manualmente un motore in locale, l'avviso scompare immediatamente al riavvio senza aspettare le 24 ore.
- **Avviso verde discreto nell'UI (`desktop/src/components/RuntimeUpdateNotice.tsx`, `App.tsx`, `styles.css`):**
  - Compare in basso a destra sopra la barra di navigazione **solo** quando almeno un motore installato ha una nuova versione disponibile (`● Aggiornamenti motori disponibili: llama.cpp b13799 → b13801 · Basalt-RTX40 v0.3.19 → v0.3.20`).
  - Ogni motore è cliccabile per aprire direttamente la relativa pagina GitHub Releases nel browser, con pulsante `×` per chiudere l'avviso nella sessione corrente e zero loop di animazione (`0` RAF).

### 5. Audit Benchmark v3.0 Frontier-Hard, Connettori API Cloud & Classifica Reale su 5 Modelli

Consolidati in questa release anche gli interventi di hardening dei 4 connettori cloud e dei verificatori della suite v3.0 (`prism_core/cloud.py`, `prism_core/bench_suite/runners.py`, `harnesses_3d.py`, `harnesses_web.py`, `scoring.py`, `FrontierApiDrawer.tsx`):

- **Catalogo API Frontiera snellito al modello #1 per provider:** **DeepSeek V4.1 Flash (`1214`)**, **Claude Fable 5.2**, **GPT-6.3 Astra** e **Gemini 4 Carbon** (sempre estendibile con ID custom via `/v1/cloud/models/custom`).
- **Streaming SSE, deadline sul primo token e budget reasoning 65K:** timeout wall-clock sul primo token anche in presenza di keep-alive SSE, budget `max_tokens` cloud fino a `65.536` per modelli thinking (evitando troncamenti su DeepSeek V4.1 Flash), bootstrap stratificato per gli IC 95% e 3 fix di equità sui verificatori 3D/Web/parser.

#### Classifica Canonica Misurata — Prism Benchmark Suite v3.0.0 (`global:full_v3`, 32 task · `ctx=32768` · `T=0.0` · `Seed 42`)

Tutte le **160 celle** (5 modelli × 32 task) eseguite una alla volta su **NVIDIA GeForce RTX 4080 SUPER 16 GB · 32 GB RAM** e persistite in `prism_core.sqlite3`:

| # | Modello | Motore | Punteggio | IC 95% | Velocità (`tok/s`) | Esiti (OK / Parz. / Fail / Err) | Costo API |
| :---: | :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| 1 | `DeepSeek V4.1 Flash (1214)` | `cloud:deepseek` | **97,5%** | `92,5–100,0` | `256,6 tok/s` | `31 / 0 / 1 / 0` | `$0,2995` |
| 2 | `Muse-Glimmer-1.5-30B-Ora-3.1bpw` | `llama.cpp` | **95,4%** | `90,0–100,0` | `53,2 tok/s` | `30 / 0 / 2 / 0` | `$0` (locale) |
| 3 | `NemoChonk-Nano-95B-A7B-Preview-GSQ-RCO-IQ2_XS` | `strata` | **94,5%** | `88,2–99,0` | `37,5 tok/s` | `28 / 3 / 1 / 0` | `$0` (locale) |
| 4 | `Qwen4-35B-A3B-GSQ-RCO-Q3_K_XXS` | `basalt` | **85,0%** | `75,2–94,2` | `356,2 tok/s` | `25 / 3 / 3 / 1`\* | `$0` (locale) |
| 5 | `Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp` | `llama.cpp` | **79,8%** | `72,5–86,8` | `48,3 tok/s` | `21 / 6 / 5 / 0` | `$0` (locale) |

<sub>* L'unico errore di `Qwen4-35B-A3B` in tabella era l'HTTP 400 su `long_cross_file_bug` prima dell'introduzione di `--fit-max-tokens`: rieseguito dopo il fix in v0.9.3 ha chiuso **5/5 (100%) a `366,2 tok/s`**.</sub>

## Verifiche

- **Test automatici:** **999 test Python** (`memory_engine`, `prism_core`, `installer`, inclusi `test_runtime_updates.py`, discovery semantico Strata e retry HTTP 400), **218 Vitest** (20 file, inclusa verifica 1:1 del catalogo italiano) e **52 Rust** superati (`0` errori TypeScript ed ESLint; `vite build` pulita).
- **Verifica live controllo aggiornamenti 24h:** rilevati dal vivo sul PC di test `llama.cpp b13799 → b13801`, `Strata v0.2.45` (aggiornato) e `Basalt-RTX40 v0.3.19 → v0.3.20`.
- **Installer Windows v0.9.3:** compilato con `llama-server b13799` (CUDA 13.5 + Vulkan) + `multilingual-e5-small` e installato in-place sul PC preservando dati, modelli, benchmark e configurazioni.

## Limiti noti

- **Basalt-RTX40** e **Strata** restano runtime CUDA opzionali esterni rilevati automaticamente via `PRISM_BASALT_RUNTIME_DIR`, `PRISM_STRATA_RUNTIME_DIR` o `D:\Models-Runtime\` (ora con discovery semantico automatico per Strata).
- Il controllo aggiornamenti dei motori ogni 24 ore è intenzionalmente in sola lettura (mostra solo l'avviso verde con il link alla release ufficiale, senza download o sostituzione automatica dei binari).
- L'installer non è firmato; la build macOS Apple Silicon è predisposta ma non ancora provata su hardware Mac.

L'elenco completo delle versioni precedenti è nel [changelog](../CHANGELOG.md). Per i dettagli tecnici: [architettura](ARCHITECTURE.md), [API](API_REFERENCE.md), [memoria](MEMORY_ENGINE.md), [chat](../CHAT_ARCHITECTURE.md).
