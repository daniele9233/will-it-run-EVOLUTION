# Kikkoderiso Prism v0.9.1

![Prism v0.9.1](../assets/prism-v0.9.1.svg)

Questa versione integra nativamente in Prism i motori specializzati **Basalt-RTX40 (`v0.3.19`)** per i pacchetti `.basalt` (`Qwen4-35B-A3B` + `DFlash2`) e **Strata Engine `0.2.44`** (`nemochonk-0.1.96` + `DMTP-5`) per `NemoChonk-Nano-95B-A7B`, attiva la **Visione nativa** su entrambi senza penalizzare la VRAM, aggiorna il runtime predefinito `llama-server` a **`b13494` (CUDA 13)** e personalizza la schermata iniziale.

## Installazione su Windows

1. Apri `KikkoderisoPrism_0.9.1_x64-setup.exe`. Se vuoi, prima confronta l'impronta in `SHA256SUMS.txt`.
2. Non servono diritti di amministratore. L'installer non è firmato, quindi Windows SmartScreen avvisa: **Ulteriori informazioni › Esegui comunque**.
3. Su un PC nuovo resta da scaricare solo un modello, dalla pagina **Modelli**.

**Se usi già Prism** installala sopra la versione precedente: chat, memoria, chiavi, modelli, `model-libraries.json` e impostazioni restano invariati.

## Novità principali

### 1. Routing automatico Basalt-RTX40 (`v0.3.19`) + DFlash2 + Visione dinamica

- **Scoperta pacchetti `.basalt` in Chat e Modelli:** sia il catalogo Rust (`chat/catalog.rs`) sia quello Python (`prism_core/catalog.py`) riconoscono i file `.basalt` (inclusi gli archivi multi-parte `*-01.basalt`) e leggono l'header binario `BASALTMF` (64 KiB) per rilevare automaticamente la sezione `vision` / `vision/*`.
- **Avvio gestito a zero configurazione (`chat/runtime.rs::spawn_basalt`):** finestra automatica `64K` (regolabile fino a `100K`), KV-cache `int8`, `--reasoning-effort low --reasoning-budget-tokens 512`, `--health-loading 503` e chiusura completa dell'albero processi (`taskkill /F /T`) allo scaricamento VRAM.
- **Gestione PLE intelligente NVMe vs HDD (`basalt_prefers_ram_ple`):** usa automaticamente `--ple-io direct` sui volumi NVMe principali (`C:` / `D:`, risparmiando ~10,7 GiB di RAM e caricando i pesi in **7,5–7,8 s**), passando a `--ple-io ram --resident-experts` sui dischi secondari meccanici (es. `F:\`). Sovrascrivibile con `PRISM_BASALT_PLE_IO=direct|ram`.
- **Visione nativa senza costi fissi di VRAM (`--vision dynamic`):** quando il file `.basalt` contiene `vision/mmproj`, il proiettore viene caricato solo per codificare l'immagine (**172 ms** per 266 token immagine) e subito rilasciato, mantenendo **307,3 tok/s** in decode con DFlash2.

### 2. Routing automatico Strata Engine `0.2.44` (`nemochonk-0.1.96`) + DMTP-5 + Visione CPU

- **Rilevamento automatico di `NemoChonk-Nano-95B-A7B`:** riconosce il runtime `Strata 0.2.44` (`PRISM_STRATA_RUNTIME_DIR` o `D:\Models-Runtime\Strata-0.2.44`), aggancia `control-0.1.96`, `strata-nemochonk.exe`, tokenizer Tekken v15 e acceleratore speculativo `NemoChonk-Nano-95B-A7B-DMTP5.strata`, aprendo una finestra nativa da **64K** (`65.536` token) invece dei 24K raggiungibili su 16 GiB VRAM con `llama.cpp`.
- **Visione nativa a 0 MB di VRAM extra (`nemochonk_vision_device: "cpu"`):** quando è presente `NemoChonk-Nano-95B-A7B-Vision.strata`, Prism attiva automaticamente `images on` mantenendo l'encoder visivo su CPU (**41,2 tok/s** in decode sul test visivo dal vivo, pronto in `25,1 s`).
- **Probe `/health` JSON-aware (`chat/mod.rs`):** interpreta correttamente lo stato JSON (`status: loading|starting|initializing|error`, `loaded: false`), evitando falsi positivi di prontezza sui server che rispondono HTTP 200 mentre stanno ancora caricando i pesi.

### 3. Runtime `llama-server` aggiornato a `b13494` (CUDA 13), Muse Glimmer Ora e Intro Avvio

- **`llama-server b13494` (`1.2.0-dev`, commit `22089e2be`, CUDA 13):** aggiorna il runtime predefinito incluso nell'installer Windows da `b13410` (CUDA 12) a `b13494` (CUDA 13, Clang 22.1.8), con pieno supporto per Muse Glimmer 1.5, Meta DFlash e MTP.
- **Catalogo offline aggiornato (`prism_core/catalog.py`):** aggiunto `oracomputing/Muse-Glimmer-1.5-30B-Ora-GGUF` (`3.1bpw`, visione e ragionamento) in cima al catalogo curato, con riconoscimento automatico del drafter locale `dflash-*.gguf`.
- **Schermata iniziale (`desktop/src/components/Boot.tsx`):** la pipeline autoregressiva W3 Argmax compone ora su due righe `"LUNGA VITA AGLI AUDACI"` / `"RIBELLI E SOGNATORI"`, con cadenza rallentata del ~20% (`STEP_DUR = 0.11`) per una lettura più chiara dell'animazione dei token.

## Benchmark A/B misurati dal vivo

Tutte le misure sono state eseguite su **Windows 11 · Intel 14C/28T · 32 GB RAM · NVIDIA GeForce RTX 4080 SUPER 16 GB · Samsung 990 PRO NVMe (`D:\`)**, sullo stesso identico incidente sistemistico HA isolato (**PostgreSQL 17 + Patroni + etcd + HAProxy + Keepalived** con 7 bug reali, validatore automatico a **12 punti**):

| Modello | Motore | Contesto | Prefill (tok/s) | Decode medio (picco) | Tempo totale | Turni / Passi | Punteggio |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `NemoChonk-Nano-95B IQ2_XS` | `llama.cpp b13494` (`q8_0` KV) | 24K | 399 | 50,1 tok/s | 37m 11s | 62 / 216 | **12/12** |
| `NemoChonk-Nano-95B IQ2_XS` | **Strata 0.2.44 + DMTP-5** | **64K** | **1.330–3.265** | 41,6 (picco 74,1) | **13m 21s (2,78×)** | **22 / 48** (0 compattazioni) | **12/12** |
| `Qwen4-35B-A3B Q3_K_XXS` | `llama.cpp b13494` (`q8_0` KV) | 99K | 3.697 | 118,3 tok/s | 2m 21s | 21 / 38 | 10/12 |
| `Qwen4-35B-A3B Q3_K_XXS` | **Basalt-RTX40 v0.3.19 + DFlash2** | **64K** (`int8` KV) | **4.882–7.588** (picco 8.095) | **303,1 (picco 438,3)** | **49,2 s (2,87×)** | **13 / 27** | 10/12 |

### Verifica Visione dal vivo (screenshot reale UI Prism)

| Modello | Motore Visione | Caricamento | Tempo risposta | Velocità decode | VRAM residua dopo cleanup | Esito |
| --- | --- | --- | --- | --- | --- | --- |
| `Qwen4-35B-A3B.basalt` | Basalt-RTX40 (`--vision dynamic`, `--ple-io direct`) | 16,86 s (pesi 7,5 s) | **1,06 s** (encode 172 ms) | **307,3 tok/s** (67% DFlash2) | 1.130 MiB (14,9 GiB liberi) | 4/4 righe esatte |
| `NemoChonk-Nano-95B IQ2_XS` | Strata 0.2.44 (`Vision.strata` su CPU) | 25,09 s | 12,95 s (`images on`) | **41,2 tok/s** (58,5% cache) | 1.258 MiB (14,8 GiB liberi) | Lettura accurata |

## Verifiche

- **Test automatici:** **989 test Python**, **213 dell'interfaccia (Vitest)** e **45 Rust** superati (`0` errori TypeScript ed ESLint; `vite build` pulita).
- **Visione dal vivo su RTX 4080 SUPER:** verificati sia `Basalt-RTX40 v0.3.19` sia `Strata 0.2.44` su screenshot reale con `nvidia-smi` prima, durante e dopo la chiusura (`0` processi residui).
- **Installer Windows v0.9.1:** compilato con `llama-server b13494` (CUDA 13) e installato in-place sul PC preservando dati, modelli e configurazioni.

## Limiti noti

- **Basalt-RTX40** e **Strata 0.2.44** sono runtime CUDA opzionali esterni (non inclusi nell'installer base per dimensioni e requisiti GPU NVIDIA RTX 40+ / CUDA 13); Prism li rileva automaticamente via `PRISM_BASALT_RUNTIME_DIR`, `PRISM_STRATA_RUNTIME_DIR` o percorsi standard su Windows (`D:\Models-Runtime\`).
- `llama-server` incluso nell'installer v0.9.1 è la build CUDA 13 (`b13494`, senza libreria Vulkan nella stessa build).
- L'installer non è firmato; la build macOS Apple Silicon è predisposta ma non ancora provata su hardware Mac.

L'elenco completo delle versioni precedenti è nel [changelog](../CHANGELOG.md). Per i dettagli tecnici: [architettura](ARCHITECTURE.md), [API](API_REFERENCE.md), [memoria](MEMORY_ENGINE.md), [chat](../CHAT_ARCHITECTURE.md).
