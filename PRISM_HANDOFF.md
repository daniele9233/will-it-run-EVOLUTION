# Prism — passaggio di consegne

Aggiornato il 2 gennaio 2027. Sorgenti dell'interfaccia in `desktop`, parte nativa in `desktop/src-tauri`, motore Python in `memory_engine` e `prism_core`. Controllare `git status --short` prima di preparare un commit.

## Stato al 2 gennaio 2027

**In lavorazione, dopo la v0.9.3 e non ancora pubblicato:** prima parte della fase 3 dell'agente, cioè il controllo degli errori dopo ogni modifica (`prism_core/project_check.py`) e `read_file` che parte dalla riga chiesta e dice dove il file finisce; motori aggiornati (`Strata v0.2.49`, `Basalt-RTX40 v0.3.21`, `llama-server b13909`) e NemoChonk che legge le immagini sulla scheda grafica. Il numero di versione non è cambiato. Funzionamento, limiti e misure in `docs/ARCHITECTURE.md`: [controllo degli errori](docs/ARCHITECTURE.md#controllo-degli-errori-dopo-ogni-modifica), [immagini sulla scheda](docs/ARCHITECTURE.md#immagini-di-nemochonk-sulla-scheda-grafica), [aggiornare un motore](docs/ARCHITECTURE.md#aggiornare-un-motore-a-mano).

Versione pubblicata: **v0.9.3** ([note](docs/RELEASE_v0.9.3.md), [changelog](CHANGELOG.md)), sul ramo principale `main`: **cache dinamica expert MoE** in `llama.cpp` (`--moe-cache-fit --cache-ram 0`, badge `MoE Cache`) + aggiornamento a **`llama-server b13799`** (CUDA 13.5 + Vulkan), **discovery semantico automatico per Strata Engine** con condivisione cross-version di `nemochonk-assets` e supporto **`Strata v0.2.45`** (`engine 0.1.97`), **fix context-overflow HTTP 400 su Basalt-RTX40** (`--fit-max-tokens` + retry difensivo), **controllo automatico ogni 24 ore in sola lettura** (`prism_core/runtime_updates.py` + `GET /v1/runtimes/updates` + `RuntimeUpdateNotice.tsx`) con avviso verde discreto per aggiornamenti di `llama.cpp`, `Strata` e `Basalt`, e audit completo dei 4 connettori API Frontiera + classifica canonica Benchmark v3.0.0 su 5 modelli (160/160 prove). Su GitHub sono pubblicate le release fino a `v0.9.3`. L'obiettivo di roadmap resta portare l'agente al livello di Claude Code e opencode.

| Area | Che cosa c'è adesso |
| --- | --- |
| Benchmark v3.0 Hard & API Frontiera | Interfaccia Arena pulita a 3 schede (**Classifica**, **Errori & Analisi** con controllo esatto dei punti falliti e progresso cronologico, **Laboratorio 3D** con 5 Master Prompt progressivi + foto → 3D). Prova Unica da 32 task (`32K`, `T = 0`, `Seed 42`) anti-saturazione con audit completo dei 4 connettori API Frontiera (**DeepSeek V4.1 Flash `1214`**, **Claude Fable 5.2**, **GPT-6.3 Astra**, **Gemini 4 Carbon**, SSE con wall-clock deadline, budget thinking `65K`, IC 95% stratificato, costi `$USD`). Classifica `global:full_v3` completata su 5 modelli (160/160 celle) separata da `Archivio v2`. |
| Runtime, MoE Cache & Avvisi 24h | `llama-server` (CUDA 13.5 + Vulkan: `b13799` nella v0.9.3, `b13909` in lavorazione) con **`--moe-cache-fit --cache-ram 0`** automatico sui MoE GGUF più grandi della VRAM (+ fallback retrocompatibile e somma multi-shard), **Basalt-RTX40** (`.basalt`, DFlash2, `--kv int8`, `--fit-max-tokens`, `--ple-io direct|ram`, `--vision dynamic`), **Strata Engine** rilevato dinamicamente per versione semantica (provata fino a `v0.2.49` / `0.1.101`, `DMTP-5`, condivisione cross-version `nemochonk-assets`, `Vision.strata` sul processore nella v0.9.3 e sulla scheda in lavorazione) e `qwen4_fast`. Controllo automatico ogni 24 ore in sola lettura (`runtime_updates.py` + `RuntimeUpdateNotice.tsx`) con avviso verde discreto se `llama.cpp`, `Strata` o `Basalt` pubblicano una nuova release. Avvio serializzato (`start_lock` + `LoadingGuard`) e auto-unload protetto da `take_if(|rt| rt.ready)`. |
| Memoria | Una sola, automatica, per progetto. Capisce i cambi di idea detti con parole proprie; una frase del modello non sostituisce mai una scelta della persona. Unico comando: **Elimina memoria**. |
| Agente in ogni chat | Con un modello locale gli strumenti ci sono sempre, web e app compresi (`web.py`, `open_on_pc.py`). Il lavoro resta noto da un messaggio all'altro (`follow_up.py`, `agent_history`), gli output lunghi si possono riaprire (`long_output.py`) e le regole del progetto comprendono `CLAUDE.md` e le sottocartelle (`rules.py`). |
| Errori dopo le modifiche *(non ancora pubblicato)* | Quando cambia file TypeScript o Rust, l'agente viene a sapere alla fine di ogni giro che cosa si è rotto in più in tutto il progetto, detto dal compilatore del progetto (`project_check.py`). Ogni errore è spiegato una volta. Se alla fine ne restano, il lavoro torna indietro una volta e poi la risposta lo dice. |
| Permessi e domande | Un sì può valere per sempre per un solo comando, cartella o strumento, in un solo progetto (`permissions.py`, elenco in **Impostazioni**). I file fuori dal progetto si raggiungono con il consenso (`outside.py`). Il modello può fare domande a scelta (`asking.py`) e apre le guide dalla descrizione (`workspace_skills.py`). |
| Codice | Mappa di file, funzioni e usi (`code_map.py`), usata dall'agente con `find_code` e mostrata nel **Grafo**. |
| Lavori lunghi | Riassunto della parte vecchia quando il contesto si riempie, risposte tagliate continuate, copie dei file prima di ogni modifica. Il lavoro sopravvive alla chiusura di Prism e riprende da dove era (`agent_runs.py`); un avviso di sistema dice quando finisce o aspetta (`notify.rs`). |
| Chat | Si può scrivere mentre Prism lavora, fermare, modificare un messaggio, rifare una risposta; immagini, video, documenti e testo si trascinano o si incollano. Invio manda, Maiusc+Invio va a capo (`lib/chat-turns.ts`, `ChatMessage.tsx`). |
| Guardia sul modello | Ripetizioni, giri a vuoto e blocchi si notano da soli e il lavoro riparte: `watchdog.py` per l'agente, `rescue.ts` e `pulse.rs` per la chat semplice. La riga di attività è in `WorkingLine.tsx`. |
| Piano e annulla | **Prima il piano** guarda senza toccare nulla e parte solo dopo l'approvazione. Ogni risposta mostra i file cambiati riga per riga e si può annullare (`changes.py`, `AnswerWork.tsx`). |
| Affidabilità | Controllo finale prima di dire «fatto» (`_left_to_do`), comandi in sottofondo (`background.py`), «Ferma» immediata e nuovi tentativi (`model_link.py`), ripartenza se il motore del modello si chiude, archivi riparati (`safe_db.py`), una chat per file (`history.rs`), una sola copia di Prism e nessun programma lasciato acceso (`guard.rs`). |
| Strumenti esterni | Programmi e servizi MCP collegati da **Impostazioni** (`mcp_client.py`, `ExternalTools.tsx`). |
| Documenti | Word e PDF nativi, scritti a pezzi; fogli Excel con formule calcolate (`xlsx_export.py`). PDF, Word, Excel e PowerPoint del progetto si leggono (`document_reader.py`). |
| Browser e computer | Moduli complessi, una conferma per sito in ogni richiesta, azioni critiche sempre da approvare. |
| Installer | `installer/build_windows.py`: app, Python e `llama-server` in un solo file, senza diritti di amministratore. |
| Tolto | Goldfish EGM, scelta del motore di memoria, note da gestire a mano. |

### Due forme di Prism

- **Exe sciolto:** esegue il Python del repository in cui si trova. Una modifica in `prism_core/` o `memory_engine/` vale dopo aver chiuso e riaperto l'app; TypeScript e Rust richiedono un nuovo exe.
- **Installato:** porta con sé motore, Python e runtime e ignora il repository. Ogni modifica richiede un nuovo installer.

L'installer creato in locale finisce in `release/installer/`, fuori dal repository; lo stesso file è nella release su GitHub. Fa eccezione l'installer di prova del 2 gennaio 2027, `release/installer/dopo-v0.9.3-motori/` (SHA-256 `d92857cb…75ee2dc`): contiene il lavoro non ancora pubblicato e porta ancora il numero 0.9.3. Si riconosce da `runtime\llama-server.exe --version`, che risponde `13909`. È installato su questo PC dal 2 gennaio 2027.

Il numero di versione sta in `desktop/package.json`, `desktop/package-lock.json`, `desktop/src-tauri/tauri.conf.json`, `Cargo.toml` e `Cargo.lock`. Un test (`installer/tests/`) controlla che siano uguali fra loro e nei documenti.

### Verifiche del 2 gennaio (motori, in lavorazione)

Stesse richieste, stesso PC (RTX 4080 SUPER 16 GB, 32 GB RAM), finestra 32K, `T = 0`, memoria video liberata dopo ogni prova.

| Motore e modello | Prima | Dopo | Esito |
| --- | --- | --- | --- |
| Strata, `NemoChonk IQ2_XS`, prima parola su un'immagine | `0.1.97` processore: 22-29 s | `0.1.101` scheda: 3-4 s | adottato |
| Strata, lettura di 7.674 token | 2.022 tok/s | 2.672-2.687 tok/s | indicativo: nella prova con `0.1.97` un altro programma occupava 2,6 GB della scheda |
| Strata, scrittura di 900 token | 32,8 tok/s | 33,5-35,1 tok/s | pari |
| Basalt, `Qwen4 Q3_K_XXS`, lettura di 8.023 token | `0.3.19`: 5.313-5.460 tok/s | `0.3.21`: 6.406-6.452 tok/s | circa +19% |
| Basalt, scrittura di 900 token | 360-444 tok/s | 430-445 tok/s | pari |
| `llama-server`, `Qwen3.8-27B`, lettura e scrittura | `b13799` | `b13909` | pari, vedi sotto |
| `llama-server`, `Muse-Glimmer` come lo avvia Prism quando ci sono immagini (senza DFlash), scrittura | `b13799`: 55,6 tok/s | `b13909`: 55,4 tok/s | pari |

- **Attenzione ai tok/s con l'acceleratore acceso:** su una richiesta Qwen è passato da 96 a 113 tok/s, ma solo perché la build nuova ha scritto un testo diverso e più prevedibile (parole anticipate accettate: 62% e 79%). Sulle altre richieste le due build sono uguali. Prima di dire che un motore è più veloce, guardare `draft acceptance` nel suo log.
- **Scheda già occupata** (4,6 GB presi da un altro programma): NemoChonk parte e legge le immagini in 3-4 secondi, picco 15.918 MiB su 16.376. La RAM libera scende a zero, come con la versione precedente.
- **Chiamate agli strumenti:** cinque richieste uguali per tutti, stesso risultato prima e dopo su ogni modello. Basalt le vincola già alla grammatica; l'engine NemoChonk di Strata non lo sa fare (`constrained_decoding: false`).
- **Da valutare, Muse con visione e acceleratore insieme:** quando la richiesta ha immagini, o può averne bisogno (`needs_vision`), Prism carica il file della visione e spegne DFlash (`chat/mod.rs`, `projector.is_none()`); nelle richieste di solo testo DFlash è già acceso. Con la `b13909` tenerli accesi tutti e due porta la scrittura da 55 a 110-124 tok/s in tre prove su tre, e le cinque chiamate agli strumenti da 26 a 9-11 secondi; con la `b13799` arrivava solo a 69-70. Il limite è la memoria video: 15.500-15.800 MiB su 16.376 con una finestra da 32K.
- **Installer di prova:** i file Python di Prism sono identici ai sorgenti (97 su 97) e `llama-server` è la `b13909`. Aperta la finestra vera dal pacchetto, con dati separati: i tre motori si caricano (23, 17 e 11 secondi), leggono bene un'immagine e allo scarico non resta nessun processo. Modelli e immagini sono stati mandati con comandi diretti, non dalla pagina della chat.
- **Test automatici:** **1031 test Python**, **218 Vitest** (20 file) e **53 Rust** superati; TypeScript ed ESLint senza errori. `test_a_travel_form_can_be_filled_and_its_result_read` è caduto una volta con sei gruppi di test in parallelo e poi è passato tre volte su tre da solo: a PC carico la pagina viene letta prima che compaiano i risultati.
- **Non provato:** macOS, altre schede, la prova con la guida di Blender.

### Verifiche del 2 gennaio (controllo degli errori, in lavorazione)

- **Test automatici:** **1030 test Python**, **218 Vitest** (20 file) e **52 Rust** superati; TypeScript ed ESLint senza errori.
- **Tre modifiche vere su una copia di `desktop/`, tre volte ciascuna** (`Qwen3.8-27B IQ3_S-mtp`, finestra 49.152, RTX 4080 SUPER 16 GB), controllate sui file prodotti: nessun errore di `tsc`, 218 test verdi, forma nuova al posto della vecchia.

  | Lavoro | Senza controllo | Prima versione | Versione attuale |
  | --- | --- | --- | --- |
  | `Workspace.go` riceve un oggetto (9 file) | 2/3 · 9 (fallito), 81, 74 s | 3/3 · 168, 147, 172 s | 3/3 · 203, 75, 74 s |
  | `ChatMetrics.timings` (7 file) | 3/3 · 149, 117, 287 s | 3/3 · 157, 149, 178 s | 3/3 · 122, 117, 144 s |
  | `StoredMessage.stopped` diventa un oggetto (5 file) | 2/3 · 80 (fallito), 95, 61 s | 3/3 · 118, 157, 156 s | 3/3 · 72, 76, 84 s |

- **Che cosa ha corretto la versione attuale:** la prima controllava dopo ogni singola modifica (19 controlli e 38.700 caratteri di messaggi per lavoro); ora controlla una volta per giro e non ripete gli errori già spiegati (4 controlli, 2.900 caratteri).
- **I due falliti senza controllo:** in uno il modello ha cambiato una riga, ha lasciato 23 errori negli altri file e ha risposto «Fatto» con tutti i test verdi; nell'altro ha riletto 27 volte la fine di un file, perché `read_file` ignorava la riga quando il modello dava anche i caratteri. Lo stesso difetto ha fatto fallire una prova intermedia con il controllo attivo (100 passi senza una modifica): è da lì che è stato trovato e corretto.
- **Da sapere sui numeri:** il giro senza controllo non è stato rifatto dopo la correzione di `read_file`, quindi il vantaggio vero può essere più piccolo. Su sei lavori più piccoli il controllo non cambiava gli errori finali: zero con e senza.
- **Non provato:** la nuova frase nella riga di attività nell'app aperta (c'è solo il test), Rust con un modello vero, macOS.

### Verifiche del 29 dicembre (v0.9.3)

- **Test automatici:** **999 test Python** (`memory_engine`, `prism_core`, `installer`, inclusi `test_runtime_updates.py`, discovery semantico Strata e retry HTTP 400), **218 Vitest** (20 file) e **52 Rust** superati; TypeScript ed ESLint senza errori.
- **Benchmark canonico completo v3.0.0 (`global:full_v3`, 160/160 celle in `prism_core.sqlite3`, RTX 4080 SUPER 16 GB · `ctx=32768`, `T=0.0`, `Seed 42`):**
  - `DeepSeek V4.1 Flash (1214)` (`cloud:deepseek`): **97,5%** (IC `92,5–100,0`), `256,6 tok/s`, `31/0/1/0`, `$0,2995`
  - `Muse-Glimmer-1.5-30B-Ora-3.1bpw` (`llama.cpp`): **95,4%** (IC `90,0–100,0`), `53,2 tok/s`, `30/0/2/0`
  - `NemoChonk-Nano-95B-A7B-Preview-GSQ-RCO-IQ2_XS` (`strata`): **94,5%** (IC `88,2–99,0`), `37,5 tok/s`, `28/3/1/0`
  - `Qwen4-35B-A3B-GSQ-RCO-Q3_K_XXS` (`basalt`): **85,0%** (IC `75,2–94,2`), `356,2 tok/s`, `25/3/3/1` *(pre-fix `--fit-max-tokens`)*
  - `Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp` (`llama.cpp`): **79,8%** (IC `72,5–86,8`), `48,3 tok/s`, `21/6/5/0`
- **Verifiche dal vivo motori (RTX 4080 SUPER 16 GB · 32 GB RAM):**
  - `llama.cpp b13799` + `--moe-cache-fit --cache-ram 0` su `NemoChonk-Nano-95B IQ2_XS` (4.526 tok prompt, 32K ctx): caricamento `19,2 s → 10,6 s`, prefill `146,8 → 844,0 tok/s` (`5,75×`), decode `45,8 → 53,2 tok/s` (`+16%`). Nessuna regressione su `Muse-Glimmer-1.5-30B-Ora` (`721,4 pp / 55,9 tg`) e `Qwen3.8-27B-mtp` (`120,5 pp / 48,7 tg`).
  - `Strata v0.2.45` (`0.1.97`) su `NemoChonk-Nano-95B IQ2_XS`: prefill 4,5K `1.262,1 → 1.673,8 tok/s` (`+33%`), decode `41,0–46,6 tok/s`, riutilizzo automatico di `D:\Models-Runtime\Strata-0.2.44\nemochonk-assets`.
  - `Basalt-RTX40` + `--fit-max-tokens` su `long_cross_file_bug` (29.350 token): da HTTP 400 a **`5/5` (`100%`) a `366,2 tok/s`**.
  - Controllo aggiornamenti 24h dal vivo: rilevati `llama.cpp b13799 → b13801`, `Strata v0.2.45` (aggiornato) e `Basalt-RTX40 v0.3.19 → v0.3.20`.
- **Installer Windows v0.9.3:** compilato con `llama-server b13799` (CUDA 13.5 + Vulkan) + `multilingual-e5-small` e installato in-place sul PC.

### Verifiche del 28 dicembre (v0.9.2)

- **Test automatici:** **991 test Python** (inclusi `12/12` `test_bench_suite.py` con Chrome CDP live su `#plan-search`, modale e blocco loop Pausa, più unicità brute-force di CSP 6 entità e 4 auditori su 10 seed), **217 Vitest** e **47 Rust** superati; TypeScript ed ESLint senza errori.
- **Audit saturazione v2 → v3.0 Hard:** verificate le 3 run v2 complete (`NemoChonk-Nano-95B`, `Muse-Glimmer-1.5-30B`, `Qwen4-35B`, tutte al 100% su 21/32 task e 27/32 risolti); rimossi tutti gli aiuti (`# BUG:`, hint wizard, spoiler prompt, bbox flat) e separato il profilo `full_v3` da `Archivio v2`.
- **Stabilità avvio runtime (`runtime_missing`):** verificato a freddo `Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp.gguf` (`13,2 s` di boot senza race né auto-unload prematuro) + 2 nuovi test unitari Rust su `start_lock`/`LoadingGuard`.
- **Installer Windows v0.9.2:** compilato con `llama-server b13494` (CUDA 13) + `multilingual-e5-small` e installato in-place sul PC.

### Verifiche del 27 dicembre (v0.9.1)

- **Test automatici:** **989 test Python**, **213 Vitest** e **45 Rust** superati; TypeScript ed ESLint senza errori.

- **Benchmark A/B HA Incident (PG17 + Patroni + etcd + HAProxy + Keepalived, 7 bug, 12 punti):**
  - `NemoChonk-Nano-95B IQ2_XS`: `llama.cpp b13494` (`24K`, `50,1 tok/s`, `37m 11s`, `12/12`) vs **Strata 0.2.44 + DMTP-5** (`64K`, `41,6` / picco `74,1 tok/s`, `0` compattazioni, **`13m 21s` — 2,78×**, **`12/12`**).
  - `Qwen4-35B-A3B Q3_K_XXS`: `llama.cpp b13494` (`99K`, `118,3 tok/s`, `2m 21s`, `10/12`) vs **Basalt-RTX40 v0.3.19 + DFlash2** (`64K`, **`303,1` / picco `438,3 tok/s`**, **`49,2 s` — 2,87×**, `10/12`). Su NVMe `D:\` con `--ple-io direct`: pesi caricati in `7,5–7,8 s`, `-10,7 GiB` RAM, `236,7 tok/s` medi su 1.024 token.
- **Visione dal vivo (RTX 4080 SUPER, screenshot reale UI Prism):**
  - `Qwen4-35B-A3B.basalt` (`--vision dynamic`, `--ple-io direct`): pronto in `16,86 s`, risposta esatta 4/4 in **`1,06 s`** (`172 ms` encode, **`307,3 tok/s`**), VRAM pulita (`14,9 GiB` liberi).
  - `NemoChonk-Nano-95B IQ2_XS` (`Strata 0.2.44` + `Vision.strata` su CPU): pronto in `25,09 s`, `images on`, risposta accurata in `12,95 s` (**`41,2 tok/s`**), VRAM pulita (`14,8 GiB` liberi).

### Verifiche del 25 dicembre

- 988 test Python, 213 Vitest e 44 Rust superati; TypeScript ed ESLint senza errori.
- **Agente, fase 2, con Qwen3.8-27B:** sette lavori su sette in 60 secondi, tre richieste di permesso in tutto, nessuna domanda inutile, guida giusta aperta senza nominarla (una prova). In un exe di prova con dati separati: scheda del permesso, «Sempre» per una cartella e per un comando, rifiuto rispettato, domanda con una e con più risposte, risposta scritta a mano, «Decidi tu», elenco nelle Impostazioni e cestino.
- **Agente, fase 1, con Qwen3.8-27B:** lo stesso lavoro in sette messaggi è passato da 72 a 56 secondi e da 16.082 a 10.634 token letti, rispettando `CLAUDE.md` che prima era ignorato (una prova prima, due dopo). In un exe di prova con dati separati: saluto, ricerca con richiesta di consenso, domanda sulla pagina già letta (20 token da leggere), file salvato, calcolatrice aperta, chiusura e riapertura con la pagina ancora nota.
- **La finestra vera ha trovato quattro difetti che i test non vedevano, corretti:** `answerId` non veniva salvato con la chat, quindi il lavoro si dimenticava al riavvio (`savedMessages`); i ragionamenti tolti dalla storia facevano rileggere le pagine web; un ricordo che nominava un PDF ne faceva creare uno; `PRISM_DATA_DIR` non spostava la memoria né le cartelle delle chat, quindi una copia di prova scriveva fra i dati veri.
- **Finestra automatica e MTP, in un exe di prova con dati separati:** Qwen3.8-27B parte con 58K e scrive a 80–88 token al secondo (con la v0.8.0: 128K e 11); l'agente crea un testo e un Excel in 15 secondi, caricamento compreso, e poi li modifica; un'immagine viene letta senza ricaricare il modello. Qwen4-35B parte con 98K a circa 98. Con poca memoria sulla scheda (simulata) MTP si spegne da solo e la finestra scende a 16K. Muse Glimmer è stato misurato solo col motore, non nell'app. Una o due prove per caso.
- **Blocchi, nell'app vera con Qwen3.8-27B:** motore congelato a metà risposta, riacceso dopo circa un minuto e risposta completata; testo ripetuto tagliato e ripreso; quattro testi ripetitivi ma giusti lasciati interi. Nessun istante di lavoro senza la riga di attività. In Studio 3D è stata provata solo la riga, senza costruire una scena.
- **Versione installata, 0.9.0:** installata sopra la 0.8.0 su questo PC, dati identici prima e dopo. Provata con dati separati: file scritto fuori dal progetto con «Sempre in questa cartella», programma Python eseguito con quello incluso, domanda a scelta, ricerca sul web con consenso. Alla chiusura nessun motore resta acceso.
- **Versione installata, 0.8.0:** l'installer 0.8.0 è stato installato e provato su questo PC con dati separati e con una copia dei dati della 0.7.2 (4 chat e 10 messaggi, identici). I test Python passano anche con il Python e le librerie incluse; due prove su PDF vengono saltate perché `fitz` serve solo ai test. Installandolo sono emersi due difetti invisibili dal repository, corretti: una copia per l'annulla che non si salvava faceva perdere la risposta, e il nome del file di blocco era uguale per dati diversi.
- **Lavori veri con Qwen3.8-27B IQ3_S, controllati sui file prodotti e non sulle parole** (test rotti, rinomina in tutto il progetto, sito in sette richieste, server da lasciare acceso, CSV, file lungo, foto da ordinare, errore nascosto in 3.000 righe, funzione nuova, domanda): 8 riusciti prima, 10 dopo, più uno in modalità piano. Una prova per lavoro. I controlli finali costano circa un terzo di tempo in più (da 279 a 375 secondi per i dieci lavori). Rifatti dopo la guardia sul modello: 11 su 11, 381 secondi per gli stessi dieci.
- **Lavori lunghi e documenti, con Qwen3.8-27B sulla scheda video:** da un PDF, un Word e un Excel ha creato in 15 secondi il foglio delle scadenze con il totale in formula. Ha letto un messaggio arrivato a metà lavoro, si è fermato liberando la scheda video in 0,1 secondi e, dopo un riavvio, ha finito senza rifare il file già scritto. Una sola prova.
- **Memoria, nell'exe vero con dati puliti (RTX 4080 SUPER):** ricorda tra chat diverse; dopo il passaggio da PostgreSQL a MySQL risponde MySQL e tiene la regola che nominava PostgreSQL; aggiorna una data spostata; l'elenco è giusto dopo il riavvio; dopo **Elimina memoria** le chat restano e la risposta è «Non lo so». VRAM libera alla fine.
- **Benchmark della memoria:** 100% nelle suite misurate (tabella nel [README](README.md)). La suite con un modello sulla GPU non è stata ripetuta: `Holo-3.1-9B` non è più installato.
- **Mappa del codice:** 11 risposte giuste su 12 con la mappa, 6 senza (una prova per domanda).

### Limiti noti

- **Il controllo degli errori copre solo TypeScript e Rust.** Python ha bisogno di `ruff`, che oggi Prism non include; con Vue, Svelte e Astro il controllo non parte. Serve il compilatore del progetto già installato (`node_modules`, `cargo`): Prism non scarica nulla.
- **Dopo un riassunto della conversazione il modello può rileggere gli stessi file e sbagliare modifiche scritte a memoria.** È successo in una prova su nove: 203 secondi invece di circa 75, ma lavoro riuscito.

- `Qwen4-35B-A3B-ngram` a volte risponde sul codice senza aprire i file (2 volte su 4 nelle prove, con errori). Prism lo segnala con un avviso, ma non lo impedisce. Nei progetti è anche più lento: oltre 20 secondi per risposte brevi.
- **Una finestra scelta a mano può ancora rallentare molto.** Qwen3.8-27B a 128K su 16 GiB non sta tutto sulla scheda (11 token al secondo con la v0.8.0). L'avviso sullo spill non è comparso in tre messaggi di prova. **Automatica** lo evita.
- MTP si riconosce solo dal nome del file (`-mtp`), e la finestra automatica con una scheda AMD, Intel o un Mac non è mai stata provata.
- **Alcuni siti rifiutano i programmi:** Wikipedia e Stack Overflow rispondono 403 a `web_fetch`. Prism lo dice e propone un'altra fonte, senza aggirare il blocco. Per Wikipedia servirebbe dichiarare un contatto (sito o email) nel programma: è una scelta di chi lo pubblica.
- **Un permesso ricordato si fida del contenuto del progetto.** «Sempre: npm test …» esegue ciò che il progetto ha scritto in quel comando, anche se poi cambia. Un comando con variabili, blocchi o reindirizzamenti non si può ricordare e chiede ogni volta.
- Lanciando 12 gruppi di test insieme, 2 volte su circa 140 Python si è interrotto alla chiusura (`0xc0000409`) con tutti i test già superati. Causa non trovata; non si ripete a comando.
- `test_hot_swap_and_async_background_write_path` misura un tempo (meno di 50 ms) e può fallire quando il computer è carico; da solo passa.
- L'installer non è firmato, quindi Windows avvisa al primo avvio.
- `Strata` (discovery semantico automatico su `Strata*`) e `Basalt-RTX40` sono rilevati via `PRISM_STRATA_RUNTIME_DIR` / `PRISM_BASALT_RUNTIME_DIR` con fallback su `D:\Models-Runtime\`. Altre ricerche (`qwen4_fast`, Sculta, Blender, modelli per la memoria, Three.js nel benchmark) tengono percorsi `D:\` come ultimo tentativo: da togliere per rispettare [`AGENTS.md`](AGENTS.md).
- Dopo un riavvio Prism non può rileggere le immagini allegate prima, se non erano state copiate nel progetto. Modificare un messaggio non annulla i file già scritti: per quello c'è **Annulla le modifiche** sotto la risposta.
- **Annulla le modifiche** non copre i file oltre 20 MB, né, per ciò che cambia un comando, i file oltre 1 MB o i progetti con più di 3.000 file.
- Un archivio appena creato non ha ancora una copia di riserva: nasce al secondo avvio.
- La versione per macOS è predisposta ma mai provata su un Mac.

### Prossimi passi proposti

1. Nuovo installer con il controllo degli errori e la correzione di `read_file`: l'app installata non li ha ancora.
2. Agente, resto della fase 3: aiutanti con un contesto separato, uno alla volta. Da decidere se includere `ruff` per controllare anche Python.
3. Provare l'installer su un PC senza nulla di installato.
4. Firmare l'installer.
5. Prima prova su un Mac.

---

# Registro storico (15–16 dicembre 2026)

Da qui in poi il testo descrive il lavoro com'era in quei giorni. Percorsi, numeri e schermate possono essere cambiati: vale la sezione qui sopra.

## Richiesta di Daniele

- Inkling mostrava **20–43 tok/s** nel selettore mentre il monitor misurava **111,9 tok/s** durante la stessa risposta.
- Dopo aver scelto una cartella, alla domanda «mi sai dire cosa c'è all'interno di questa directory?» il modello rispondeva di non poter vedere il filesystem.
- Nella chat, rimuovere le etichette visibili «Cartella dei modelli» e «Blender MCP». Usare un piccolo logo di Blender che diventa verde dopo il collegamento.
- Il pulsante GitHub deve avviare l'accesso nel browser e poi mostrare i repository accessibili, compresi i privati.

## Implementazione presente

| Area | Stato e punti di ingresso |
| --- | --- |
| Velocità | `desktop/src/lib/chat.ts` e `desktop/src/components/LocalChat.tsx`. Rimossa la stima derivata dalla dimensione dei pesi. Il selettore usa la misura live quando il runtime ha prodotto almeno 16 token, poi conserva la misura locale per modello, GPU e runtime anche se la risposta è stata interrotta. Il riferimento iniziale di Inkling su RTX 4080 SUPER è 111,9 tok/s, preso dallo screenshot dell'utente. Gli altri modelli mostrano la prima misura disponibile. Restano le stime dei preset Qwen4 Fast e Strata. |
| Cronologia, Sidebar Progetti stile Claude Code e Nuova Chat Pulita | `desktop/src/components/ChatSidebar.tsx`, `desktop/src/components/Terminal.tsx`, `desktop/src/components/Lab.tsx`, `desktop/src/lib/chat.ts`, `desktop/src/components/WorkspaceBody.tsx`. Barra laterale sinistra stile Claude Code (`Progetti`) aperta di default in **Chat** e richiamabile dal pulsante **Progetti** su **Home (Backbone)** e **LLM (Dentro un LLM)**: raggruppa tutte le chat dentro ciascuna cartella/progetto, include `+ Nuova chat`, `+ Cartella` (dialogo nativo Windows), ricerca full-text, filtri `#tag`, tag inline, archiviazione, eliminazione e pulsante `+` per nuova chat nel singolo progetto. Cambiare modello o selezionare una nuova directory/repository apre automaticamente una **nuova chat pulita**, salvando la conversazione precedente nello storico del rispettivo progetto. |
| Visualizzatore Context Window, Multi-backend, 128K e Auto-unload VRAM | `desktop/src-tauri/src/chat/catalog.rs`, `runtime.rs`, `mod.rs`, `main.rs`, `Terminal.tsx`, `LocalChat.tsx`, `WorkspaceBody.tsx`. Barra grafica **Finestra di contesto** sempre visibile in cima alla chat su **Home**, **Chat** e **LLM**, con segmenti colorati (`Prompt di sistema` ambra, `Cronologia` verde, `File allegati` rosa), conteggio token esatto coerente col totale, percentuale e selettore rapido **Automatica** (di partenza) `/ 8K / 16K / 32K / 64K / 128K` (`chat/window.rs`, KV cache `q8_0`). Multi-backend (`llama.cpp`, `MLX`, `vLLM`, `ExLlamaV2 / TabbyAPI`, `Ollama`, `OpenAI-compatible`), 3 strategie di gestione contesto lungo (`Troncamento`, `Finestra scorrevole`, `Riassunto automatico` via `chat_summarize`), watchdog Rust per **Auto-unload intelligente VRAM** (default `10 min`) + pulsante **Scarica VRAM** nel Monitor. |
| Segnale / Chat, HOME Backbone, LLM e Grafo unificati | `desktop/src/components/Lab.tsx`, `labs.css`, `Scope.tsx`, `backbone.ts`, `Prism.tsx`, `TokenLab.tsx`, `GraphLab.tsx`. **Home (Backbone)**, **LLM (Dentro un LLM)** e **Grafo** adottano ora lo stesso identico linguaggio visivo terminale di Chat/Video/Arena (stesso `console-head`, pannelli con bordi netti e legende incassate, separatori `dashed`, stessa `.terminal-nav` in basso) mantenendo il canvas ampio a tutto schermo. Home e LLM integrano il componente completo `LocalChat` (con selettore `[ Chat ] Ispettore`, barra Context Window e sidebar `Progetti` attivabile, stato/bozza condivisi con Chat). `Segnale / Chat`, `Backbone` 3D e `Dentro un LLM` si muovono in tempo reale solo in base al prompt e ai token/probabilità (`top_logprobs`) reali del modello attivo. |
| Toolkit cartella locale (multi-file, PDF nativo e Python 1-clic) | `desktop/src-tauri/src/chat/project.rs` espone `project_snapshot`, `project_read`, `project_write`, `project_export_pdf` (generatore PDF 1.4 multipagina A4 nativo in Rust con supporto WinAnsi per accenti italiani/spagnoli, titoli Markdown, elenchi e numerazione pagine), `project_open_file` e `project_run_python` (esecuzione sicura di script Python dentro la cartella selezionata con timeout 30s e cattura stdout/stderr). `desktop/src/components/ChatProject.tsx` e `chat.ts` supportano creazione multi-file (`<!-- SAVE_FILE: percorso -->`), generazione PDF automatica (`<!-- SAVE_PDF: file.pdf -->` o richiesta PDF nel prompt + pulsante rapido `PDF`), apertura diretta (`Apri file`) e barra 1-clic **Esegui script Python nella cartella** con correzione automatica in caso di errore. |
| Drag-and-drop universale per qualsiasi file | `desktop/src-tauri/src/chat/attachments.rs` (`chat_extract_attachment`), `desktop/src/lib/chat-attachments.ts`, `desktop/src/components/Media.tsx`, `desktop/src/App.tsx`. Trascinare **qualsiasi file** in qualsiasi punto della finestra (non solo foto/video, fino a 8 allegati per turno e 50 MiB) è ora supportato: immagini e video usano la pipeline visione, file di testo/codice fino a 24.000 caratteri, mentre **PDF, DOCX, XLSX, PPTX, ODT, EPUB, ZIP, RTF e file binari** vengono estratti/ispezionati lato backend (`chat_extract_attachment`) e inviati nel contesto chat (limite portato a 120 KB). |
| Avvio automatico integrato Qwen4 (`Strata` e `qwen4_fast`) | `desktop/src-tauri/src/chat/catalog.rs`, `runtime.rs`, `mod.rs`, `desktop/src/lib/chat.ts`. Entrambi i modelli Qwen4 presenti su questo PC (`Qwen4-35B-A3B-PLE-Q4` via **Strata Engine 0.1.79 + Control 0.1.80 + DFlash2** e `Qwen4-35B-A3B-ngram-IQ4_NL` via **qwen4_fast CUDA**) vengono rilevati come runtime nativi gestiti (non più `Runtime esterno`) e avviati automaticamente al primo messaggio, con chiusura pulita dell'intero albero processi (`taskkill /F /T`) al cambio modello, allo `Scarica VRAM` e all'auto-unload. |
| Controllo PC locale (Computer Use) | `desktop/src-tauri/src/chat/computer.rs` (`computer_execute`), `desktop/src-tauri/src/chat/mod.rs`, `desktop/src/lib/chat.ts`, `desktop/src/components/ChatProject.tsx`. Tutti i modelli in Prism ricevono il bridge locale per eseguire azioni sul PC Windows (`open_app` con risoluzione di Chrome, Edge, Firefox, Blocco note, Calcolatrice, Esplora file, VS Code, Blender, Terminale, Impostazioni e collegamenti Start Menu `.lnk`; `open_url`; `search_web`; `open_path`; e `run_command` con conferma esplicita 1-clic). Le aperture sicure vengono eseguite subito mostrando il banner verde **Azione PC** con pulsante **Riesegui**. |
| Zoom globale, Colori Progetti, Eliminazione Cartella Progetto e Mostra in Explorer | `desktop/src/App.tsx`, `Terminal.tsx`, `Lab.tsx`, `ChatSidebar.tsx`, `ChatProject.tsx`, `WorkspaceBody.tsx`, `desktop/src-tauri/src/chat/project.rs` (`project_reveal_in_explorer`). Zoom globale fluido `70%–150%` a tutto schermo su tutte le schermate (controllo `- / 100% / +` nell'intestazione e in Impostazioni + `Ctrl +`, `Ctrl -`, `Ctrl 0` e `Ctrl + rotella`, persistito in `prism.ui.zoom`). Palette da 8 colori personalizzabili per ogni cartella progetto (sidebar e Sessioni), eliminazione dell'intera cartella progetto e relative chat da Prism con conferma sicura (senza toccare i file su disco), e **Mostra in Explorer** diretto su cartelle progetto, file nel selettore e file/PDF salvati (`explorer.exe /select`). |
| Blender e runtime locale | `desktop/src-tauri/src/chat/runtime.rs`, `desktop/src-tauri/src/chat/mod.rs` e `desktop/src/components/ChatProject.tsx`. Il piccolo logo di Blender apre il pannello di collegamento e diventa verde dopo una risposta valida del server Blender. Contesto `llama-server` portato a `8K` con KV cache `q8_0`, `--reasoning-budget 512` e `max_tokens` a `4096` (evita risposte vuote sui modelli di ragionamento). Prompt di sistema aggiornato per generare un unico script `bpy` compatibile con Blender 4.x/5.x (senza `read_factory_settings` o API deprecate). Quando una risposta contiene uno script Blender, in chat compare subito la barra visibile **Esegui lo script in Blender** (con revisione del codice e pulsante **Chiedi al modello di correggere** se Blender segnala un errore Python). |
| GitHub | `desktop/src-tauri/src/chat/github.rs` usa GitHub CLI (`gh`, già installato su questo PC). Se manca una sessione valida, Prism avvia il device flow e apre `https://github.com/login/device` nel browser. Il codice temporaneo compare in Prism e la conferma dell'account avviene nel browser. `gh api --paginate --slurp` elenca i repository e la stessa sessione legge l'albero e i file del repository selezionato. Prism non legge né mostra il token di GitHub. |

## Build e file da provare

- Build Tauri Windows riuscita con `cmd.exe /c .build\build-chat.cmd`. Risultato `D:\Kikkoderiso-Preview\.build\target\release\KikkoderisoPrism.exe`.
- `npm --prefix desktop run build` genera `D:\Kikkoderiso-Preview\kikkoderiso.html`, anteprima offline. Per modelli locali, GitHub e Blender usare l'eseguibile Windows.
- Build portatile di questa revisione in `D:\Kikkoderiso-Preview\release\chat-revision\KikkoderisoPrism.exe`. La copia di release e il binario Tauri più recente sono stati confrontati tramite SHA-256 (`AA63CA80670EA6F4EB33FF4AA708D4B7123F00CED30742D46915475E8293FD3C`).
- La build precedente usata da Daniele è in `release\chat-preview\KikkoderisoPrism.exe`.

## Verifiche completate (15 dicembre 2026)

Tutte le verifiche desktop sotto indicate sono state eseguite sulla build portatile `D:\Kikkoderiso-Preview\release\chat-revision\KikkoderisoPrism.exe` su GPU reale **NVIDIA GeForce RTX 4080 SUPER**:

- **Cartella locale (dialogo nativo di Windows)**: selezionata una cartella tramite il vero dialogo Windows (`Scegli cartella progetto`) senza allegare singoli file (`5 voci nel contesto`). Inkling 2 Mini ha elencato file e sottocartelle; aggiunto `file-prova-aggiunto.txt` su disco, la richiesta successiva ha aggiornato automaticamente l'inventario (`6 voci nel contesto`) rilevando il nuovo file.
- **Velocità (Inkling 2 Mini su RTX 4080 SUPER)**: rimossa la vecchia stima 20–43 tok/s; il selettore parte da `111.9 tok/s (Riferimento)`, aggiorna in tempo reale `(Decode live)` e conserva la misura reale (`Ultima misurazione`, coerente col monitor) anche passando a un altro modello e tornando a Inkling.
- **Blender — prompt «crea con blender una mano robotica in 3d» su tutti e 5 i modelli locali diretti** (Blender 5.3 + `BlenderMCPServer` su `127.0.0.1:9876`):
  - `Holo-3.1-9B.Q4_K_M`: script `bpy` generato ed eseguito al primo tentativo (`Robotic hand created successfully!`).
  - `granite-4.2-8b-Q5_K_M`: script `bpy` generato; dopo 1 clic su *Chiedi al modello di correggere*, eseguito con successo (`7` oggetti creati).
  - `Inkling-2-Mini-GSQ-RCO-IQ3_S`: script `bpy` generato; dopo 1 clic su *Chiedi al modello di correggere*, eseguito con successo (`51`–`72` oggetti 3D creati).
  - `Qwen3.8-27B-GSQ-RCO-IQ3_S-mtp`: script `bpy` generato ed eseguito al primo tentativo su 8K context.
  - `Qwen3.8-27B-Uncensored-HauhauCS-Aggressive-Q3_K_P`: script `bpy` generato ed eseguito al primo tentativo su 8K context.
  - I due modelli `Qwen4-35B-A3B-PLE-Q4` e `Qwen4-35B-A3B-ngram-IQ4_NL` richiedono il loro server esterno collegato in **Runtime del modello** (`strata-q4-lite` / `qwen4_fast`) e non sono stati avviati in questa tornata.
- **Cronologia chat, Sidebar Progetti stile Claude Code, Context Window visibile e Reset automatico**: verificati live su GPU RTX 4080 SUPER:
  - Barra laterale sinistra `Progetti` aperta di default in **Chat** (collassabile/riapribile) e attivabile su **Home** e **LLM**, con progetti raggruppati, `+ Cartella`, ricerca, `#tag` inline e riapertura completa di chat + cartella progetto.
  - Barra grafica **Finestra di contesto** visibile in cima a **Home**, **Chat** e **LLM**, con somma esatta dei token (`Prompt di sistema + Cronologia + File allegati = Totale`), segmenti colorati e selettore inline **Automatica** / `8K..128K` funzionante anche a modello già caricato.
  - Cambio modello (`Inkling -> Holo`) e cambio directory (`qa-proj-alpha -> qa-proj-beta`) azzerano subito la chat attiva aprendo una conversazione pulita mentre conservano quella precedente nella sidebar sotto il rispettivo progetto.
  - Toolkit cartella locale: salvataggio automatico `SAVE_FILE` (`note.txt`), generazione PDF multipagina (`letteratura_spagnola.pdf` su `Holo-3.1-9B` e `Inkling-2-Mini`), ed esecuzione 1-clic `Esegui script Python nella cartella` (`output_py.txt` creato e `PYTHON_SCRIPT_OK` stampato con aggiornamento automatico del contesto).
  - Auto-ripristino catalogo modelli (`D:\Models`) se una cartella modelli salvata in precedenza risulta vuota o non contiene file `.gguf`.
- **Drag-and-drop universale, entrambi i Qwen4 nativi e controllo PC (16 dicembre 2026)**:
  - **Qualsiasi file trascinato**: trascinati `rapporto_segreto.pdf` (anche sulla barra superiore esterna alla chat), `documento.docx`, `archivio.zip` e `campione.bin`; tutti e 4 accettati senza errori e letti esattamente dal modello (`CODICE_PDF_9942`, `CODICE_DOCX_7731`, `CONTENUTO_ZIP_5512`, `BLOB_BINARIO_PRISM_8811`).
  - **Qwen4 nativi**: verificati entrambi dal vivo su RTX 4080 SUPER senza alcun server manuale: `Qwen4-35B-A3B-PLE-Q4` su **Strata Engine** (`151.9 tok/s`, risposta corretta, `0` processi residui dopo `Scarica VRAM`) e `Qwen4-35B-A3B-ngram-IQ4_NL` su **qwen4_fast** (`102.2 tok/s`, risposta corretta + apertura Chrome, `0` processi residui dopo `Scarica VRAM`).
  - **Controllo PC (`usa il computer per aprire google chrome`)**: verificato live con `Holo-3.1-9B` e `Qwen4-35B-A3B-ngram-IQ4_NL` — Google Chrome si apre realmente sul desktop Windows con banner verde `Azione PC: Aperto Google Chrome [Riesegui]`.
- **Zoom globale, colori cartelle progetto, eliminazione progetto e Mostra in Explorer (16 dicembre 2026)**:
  - **Zoom `70%–150%`**: verificato su Home, LLM, Chat e Impostazioni (`80%` = `10.83px`, `100%` = `13.54px`, `120%` = `16.24px`), riempimento 100% edge-to-edge senza margini vuoti né tagli, funzionante via pulsanti, `Ctrl + / - / 0` e `Ctrl + rotella`.
  - **Colori cartelle progetto**: cambio colore in 1 clic dalla palette a 8 tinte (verificato Ciano `#5bc0eb`) sincronizzato tra sidebar **Progetti** e tab **Sessioni**.
  - **Mostra in Explorer**: verificata apertura reale di Esplora file Windows sia sulla cartella progetto sia con selezione diretta (`/select`) del file `test_file.txt`.
  - **Eliminazione intera cartella progetto**: rimozione completa del progetto e delle sue chat da Prism tramite conferma inline sicura, verificando che i file reali su disco restino intatti.
- **GitHub**: sessione `gh` reale (`daniele9233`) elenca **70 repository** (**13 privati** + **57 pubblici**) e carica i file di un repository privato; con `GH_CONFIG_DIR` vuoto il flusso apre `https://github.com/login/device` in Chrome con codice dispositivo monouso.
- **Ancora da verificare opzionalmente**: completamento manuale del login OAuth nel browser partendo da un PC disconnesso da `gh`, e test del prompt Blender con i runtime esterni `Qwen4` (Strata / `qwen4_fast`).

## Verifiche di build e unità

- `tsc --noEmit`, `eslint src` e `vitest run` (**30 test superati**, incluso controllo chiavi i18n) superati dopo le ultime modifiche.
