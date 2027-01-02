# Architettura Tecnica — kikkoderiso (`will-it-run-EVOLUTION`)

Questo documento descrive l'architettura interna, i confini di sicurezza, la gestione della VRAM e la mappa completa dei moduli di **kikkoderiso**.

---

## 1. Topologia a 3 Livelli

L'applicazione desktop usa un'architettura rigorosamente separata in 3 processi/strati che comunicano esclusivamente su IPC nativo o loopback autenticato:

1. **Livello Presentazione (`desktop/src/`) — React 19 + TypeScript 6 + Vite 8 + Three.js + Canvas 2D**
   - Interfaccia terminale unificata (**15 sezioni** con **Studio 3D** e **Benchmark** unificato + schermata iniziale `Boot.tsx` + badge `AppVersion.tsx`).
   - Nessun accesso diretto al filesystem, ai token del sidecar o ai processi locali: ogni operazione privilegiata passa tramite `invoke()` verso Rust/Tauri.
   - Supporta sia la modalità desktop nativa (`nativeChat === true`) sia la preview statica sandboxed.
2. **Livello Host Nativo (`desktop/src-tauri/src/`) — Rust + Tauri 2**
   - Gestisce il ciclo di vita completo dei runtime di inferenza locali (`llama-server` con MoE Cache dinamica, `Basalt-RTX40` con `--fit-max-tokens`, `Strata` con discovery semantico automatico, `qwen4_fast`), con chiusura pulita dell'intero albero processi all'uscita (`RunEvent::Exit`), al cambio modello e allo `Scarica VRAM`.
   - Avvia e supervisiona il sidecar Python su porta effimera `127.0.0.1` serializzato tramite `start_lock` async (prevenzione cold-start race su chiamate parallele) generando un **Bearer Token casuale per avvio** tenuto solo in memoria Rust e passando `PRISM_ACTIVE_LLAMA_SERVER` al sidecar per la rilevazione della build attiva.
   - Espone **41 comandi IPC** (chat streaming SSE + `top_logprobs`, catalogo draft, estrazione allegati universali, Computer Use 2.0 `computer_execute`/`computer_list_windows`/`computer_cursor_pos`, generatore PDF 1.4 nativo, GitHub CLI, Blender MCP, proxy autenticato `core_request`, streaming binario `core_binary`, `app_take_bench_autorun` e bridge `memory_*`).
3. **Livello Sidecar Unico (`memory_engine/server.py` + `prism_core/routes.py`) — Python FastAPI + SQLite WAL**
   - Un unico demone HTTP loopback (`127.0.0.1:<ephemeral_port>`) con **134 endpoint HTTP** (`133` rotte `/v1/*` protette da `Authorization: Bearer <token>` + `GET /health` per il readiness probe di Rust).
   - Ospita sia la memoria automatica dei progetti (`memory_engine/`) sia tutti i sottosistemi `prism_core/` (Hardware, **Model Auto-Tune**, **Benchmark Suite v3.0 Frontier-Hard + Laboratorio 3D + API Cloud**, **Controllo aggiornamenti motori 24h**, Fit Engine, HF Explorer, Download Manager, Smart VRAM Gateway, Agent Loop + **mappa del codice** (`code_map.py`), Tools con Sculta, Bob, **Blender MCP portabile** e **Computer Use 2.0 sempre attivo**, **Studio 3D** + CAD3D FreeCAD + Runtime AI isolati, Workspace Skills, Cloud DPAPI Vault).

---

## Percorsi in lavorazione (dopo la v0.9.3, non ancora pubblicati)

| Flusso | Componenti |
| --- | --- |
| Errori dopo ogni modifica dell'agente | `prism_core/project_check.py` (misura, confronto, messaggi), `agent.py` (`_run_one_tool`, `_check_project`, `_tell_mistakes`, `_left_to_do`), `agent_runs.py` (`checks`, salvato con la richiesta), `tools.py` (`run_to_end`), `lib/activity.ts` (riga di attività). |
| Lettura di un file a pezzi | `tools.py` (`read_file`): dove comincia se ci sono sia `line` sia `offset`, e dove il file finisce. |
| Immagini di NemoChonk sulla scheda grafica | `chat/runtime.rs` (`nemochonk_config`, `vision_borrows_the_card`), `chat/catalog.rs` (`version_numbers`). |
| Avviso aggiornamenti solo con i file pronti | `prism_core/runtime_updates.py` (`_llama_files_ready`). |

### Controllo degli errori dopo ogni modifica

Un nome cambiato in un file ne può rompere altri. `code_check.py` guarda solo se il file appena scritto si legge; `project_check.py` chiede al **compilatore del progetto** che cosa si è rotto nel resto, e al modello arrivano solo gli errori **in più** rispetto a prima della richiesta.

**Il percorso di una richiesta**

1. **Prima della prima modifica.** `write_file`, `edit_file`, `delete_file` o `restore_file` stanno per toccare un `.ts`, `.tsx`, `.mts`, `.cts` o `.rs`: `before` cerca la configurazione più vicina dentro il progetto (`tsconfig.json`, `Cargo.toml`), esegue il controllo e ricorda gli errori che ci sono già. Limite 40 secondi (`LIMIT_FIRST`). Una configurazione sopra la cartella scelta dalla persona non viene usata.
2. **Dopo ogni modifica riuscita.** `changed` segna soltanto che quella parte del progetto è da riguardare.
3. **Finite le modifiche di un giro.** `_tell_mistakes`, all'inizio del giro seguente e prima di chiamare il modello, fa **un solo controllo** (`news`) e aggiunge il testo all'ultimo risultato che il modello deve ancora leggere. Vale anche se l'ultima modifica del giro è fallita o è stata rifiutata.
4. **Prima della risposta.** `at_the_end` ricontrolla ciò che è ancora da riguardare (limite 120 secondi, `LIMIT_LAST`). Se restano errori in più, `_left_to_do` rimanda indietro il lavoro una volta; se restano ancora, la risposta finisce con «Attenzione: dopo le modifiche il controllo del progetto trova …».

**Quali comandi**

| Linguaggio | Comando | Note |
| --- | --- | --- |
| TypeScript | `node <typescript del progetto>/bin/tsc --noEmit --incremental -p <tsconfig>` | Il `typescript` è quello in `node_modules`. Un `tsconfig.json` che elenca solo `references` viene seguito nelle sue parti. La cache sta in `prism-check` nella cartella temporanea del sistema, non nel progetto. |
| Rust | `cargo check --workspace --offline --message-format=short` | Usa la cartella `target` del progetto, come sempre. |

**Quali errori sono «in più».** Due errori sono lo stesso se coincidono file, codice e messaggio: la riga può essersi spostata. Se lo stesso errore compare una volta in più di prima, quello nuovo è quello su una riga che prima non c'era. Se all'inizio il progetto non si poteva controllare nel suo insieme, contano solo i file modificati in questa richiesta.

**Che cosa legge il modello.** Un errore è spiegato una volta sola (file, righe, codice, messaggio, testo della riga), al massimo 8 tipi nuovi per volta, prima quelli nei file appena modificati. Degli altri restano file e righe: «Anche in: …» oppure «Già spiegati, ancora in: …», fino a 40. Quando la parte vecchia della conversazione viene riassunta (`_make_room`), `forgotten` fa spiegare di nuovo gli errori rimasti. Se non c'è nulla di nuovo Prism tace: il file potrebbe non essere fra quelli controllati, e «tutto bene» sarebbe falso. Lo dice invece quando gli errori segnalati spariscono. Il testo entra solo in coda, quindi la KV-cache resta valida.

**Stato salvato** in `run.checks["TypeScript|<cartella>"]`, quindi sopravvive alla chiusura di Prism:

| Campo | Significato |
| --- | --- |
| `before` | Gli errori che c'erano prima della richiesta |
| `left` | Gli errori in più all'ultimo controllo |
| `told` | Quelli già spiegati al modello |
| `due` | `""` già controllato, `"now"` da controllare a fine giro, `"end"` da controllare prima della risposta |
| `seconds` | Durata dell'ultimo controllo: oltre 5 secondi (`QUICK`) si aspetta la fine del lavoro |
| `file` | Un file di quella parte, per ritrovare la configurazione |
| `off` | Al posto di tutto il resto: il controllo è saltato e perché |

**Quando si comporta diversamente**

| Caso | Che cosa succede |
| --- | --- |
| Il controllo dura più di 5 secondi | Una volta sola, prima della risposta |
| Il primo controllo supera i 40 secondi, non parte o non riesce | Si ferma, lo dice una volta al modello e per quella richiesta non si ripete |
| `run_python`, `powershell`, `git`, `background_task`, o un file che nessun compilatore riconosce (`tsconfig.json`, `package.json`) | Possono cambiare il risultato: si ricontrolla prima della risposta |
| La persona preme **Ferma** durante il controllo | Il compilatore viene chiuso subito; una modifica non ancora scritta non viene scritta |
| Manca `node`, `typescript` o `cargo` | Nessun controllo e nessun messaggio; Prism non scarica nulla |
| Nel progetto ci sono `vue-tsc`, `svelte-check` o `@astrojs/check` | Nessun controllo: `tsc` da solo non capisce quei file |
| Python e gli altri linguaggi | Non coperti; resta il controllo di sintassi di `code_check.py` |

**Lettura di un file (`read_file`).** I modelli locali indicano spesso sia `line` sia `offset` (152 letture su 410 nelle prove). Vale il punto più avanti fra i due; se i due numeri sono uguali, `offset` ripete la riga e vale la riga. L'ultima parte di un file letto a pezzi finisce con `[fine del file: N caratteri, non c'è altro da leggere]`; chiedere oltre la fine dà un errore con la lunghezza.

**Misure** (2 gennaio 2027, `Qwen3.8-27B IQ3_S-mtp`, finestra 49.152, RTX 4080 SUPER): tre modifiche vere su una copia di `desktop/`, tre volte ciascuna. Riuscito vuol dire nessun errore di `tsc`, 218 test verdi e la forma nuova al posto della vecchia.

| | Riusciti | Secondi per lavoro | Controlli per lavoro | Secondi di controlli | Caratteri dei messaggi |
| --- | --- | --- | --- | --- | --- |
| Senza controllo | 7/9 | 106 (123 i riusciti) | 0 | 0 | 0 |
| Un controllo per modifica (prima versione) | 9/9 | 156 | 19 | 34 | 38.700 |
| Un controllo per giro, errori spiegati una volta, `read_file` corretto | 9/9 | 107 | 4 | 15 | 2.900 |

La riga senza controllo è di prima della correzione di `read_file`, che aiuta anche lì: non è un confronto alla pari con l'ultima. Nove prove per riga sono poche, e i tempi variano molto (da 72 a 203 secondi nell'ultima).

Test: `prism_core/tests/test_project_check.py` (29, due con `tsc` e `cargo` veri se ci sono) e, per `read_file`, `test_agent_tools_and_reasoning.py`.

### Immagini di NemoChonk sulla scheda grafica

Strata legge le immagini con un pacchetto a parte (`NemoChonk-Nano-95B-A7B-Vision.strata`). Fino alla v0.9.3 Prism chiedeva sempre di farlo sul processore, perché sulla scheda quel pacchetto toglieva memoria al modello. Dall'engine `0.1.99` Strata prende in prestito la memoria solo mentre legge l'immagine, poi la restituisce.

- **Chi decide.** `vision_borrows_the_card()` legge la versione in `engine-component.json`, accanto all'eseguibile. Dalla `0.1.99` in su Prism scrive `nemochonk_vision_device: "gpu"` nella configurazione; con una versione più vecchia, o se il file manca o non si legge, resta `"cpu"`.
- **Se la memoria video non basta** passa al processore il motore stesso, non Prism. Nelle prove non è mai servito: con 4,6 GB già occupati da un altro programma l'immagine è stata letta sulla scheda, con un picco di 15.918 MiB su 16.376.
- **Misure** (`IQ2_XS`, finestra 32K, RTX 4080 SUPER): prima parola della risposta dopo 3-4 secondi invece di 22-29. Quattro immagini difficili lette senza errori nei due modi, in 31 secondi invece di 154.

Test: `nemochonk_reads_pictures_on_the_card_only_where_the_engine_lends_the_memory` in `chat/runtime.rs`.

### Aggiornare un motore a mano

Prism avvisa e basta: non scarica e non sostituisce motori. Le cartelle che riconosce su Windows:

| Motore | Dove | Che cosa serve |
| --- | --- | --- |
| Strata | `D:\Models-Runtime\Strata-<versione>\` (anche `C:\Models-Runtime` e `%LOCALAPPDATA%`) | `control-<engine>\` e `nemochonk-<engine>\`, dagli archivi ufficiali `strata-control-…` e `strata-nemochonk-…-cuda13`. I pacchetti condivisi (`nemochonk-assets`) possono restare nella cartella di una versione precedente, che in quel caso **non va cancellata**. |
| Basalt-RTX40 | `D:\Models-Runtime\Basalt-RTX40\basalt-rtx40-v<versione>-windows-x64\` | L'archivio ufficiale così com'è. Usa il Python di Strata se non ha il suo. |
| `llama-server` | Dentro l'installer: `installer/build_windows.py --runtime <cartella> --vulkan <cartella>` | Le due cartelle devono essere della stessa build; in quella CUDA servono anche `cudart64_13.dll`, `cublas64_13.dll` e `cublasLt64_13.dll`. |

Strata e Basalt vengono scelti dalla versione più alta: la nuova vale dal caricamento successivo, e per tornare indietro basta spostare la sua cartella. `PRISM_STRATA_RUNTIME_DIR`, `PRISM_BASALT_RUNTIME_DIR` e `PRISM_LLAMA_SERVER` indicano un percorso preciso.

## Percorsi aggiunti nella v0.9.3

| Flusso | Componenti |
| --- | --- |
| Cache dinamica expert MoE (`--moe-cache-fit --cache-ram 0`) & `llama.cpp b13799` | `chat/catalog.rs` (`*.expert_count`, `is_moe_gguf`, `total_model_bytes` multi-shard), `chat/window.rs` (`use_moe_cache_fit`, `engine_args`), `chat/runtime.rs` (`moe_cache_fit`, pill `MoE Cache`), `chat/mod.rs` (fallback `without_moe_cache`), `lib/chat.ts`. Attivato in `GPU auto` per MoE GGUF oltre la VRAM libera (`-2048 MiB`), evitando l'erosione della cache RAM host su PC da 32 GB. |
| Discovery semantico Strata & asset cross-version (`Strata v0.2.45`) | `chat/catalog.rs` (`version_numbers`, `version_sort_key`, `discover_strata_roots_in`, `nemochonk_asset_roots`, `strata_version_label`), `prism_core/catalog.py` (`_version_sort_key`, `_discover_strata_roots`, `_strata_nemochonk_roots`). Rileva automaticamente la versione più recente in `Strata*` (con `PRISM_STRATA_RUNTIME_DIR` override esclusivo) e condivide `nemochonk-assets` tra versioni. Ultima provata: `v0.2.49` / `0.1.101`. |
| Fix overflow HTTP 400 Basalt-RTX40 | `chat/runtime.rs` (`Runtime::basalt_server_args` con `--fit-max-tokens`) e `prism_core/bench_suite/runners.py` (retry difensivo con clamp di `max_tokens` su HTTP 400 di context-overflow). |
| Controllo aggiornamenti motori 24h (sola lettura) | `prism_core/runtime_updates.py` (`check_runtime_updates`, cache 24h `runtime_updates_cache.json`, GitHub Releases di `ggml-org/llama.cpp`, `Niko1221/Strata`, `FahadAlAlawi/Basalt-RTX40` / `jesdga95/basalt`), `prism_core/routes.py` (`GET /v1/runtimes/updates`), `memory.rs` (`PRISM_ACTIVE_LLAMA_SERVER`), `lib/core.ts` (`getRuntimeUpdates`), `RuntimeUpdateNotice.tsx`, `App.tsx`, `styles.css`. Avviso verde statico (0 RAF) solo se un motore installato ha una nuova release. |
| Hardening API Frontiera & Benchmark v3.0 | `prism_core/cloud.py` (4 flagship #1, SSE con wall-clock deadline sul primo token), `prism_core/bench_suite/runners.py` (budget thinking `65K`, parser/harness audit), `scoring.py` (bootstrap stratificato IC 95%). |

## Percorsi aggiunti nella v0.9.2

| Flusso | Componenti |
| --- | --- |
| Benchmark UI Arena a 3 schede & Analisi Errori | `BenchmarkSuitePanel.tsx`, `BenchmarkCharts.tsx`, `BenchmarkPanel.css`, `lib/bench.ts` (`BENCH_CATEGORIES`, `computeCategoryRanking`, `pickHighlights`, `buildFailureAnalysis`, `MASTER_3D_PROMPTS`). Filtri per dominio, barre verticali IC 95%, Frontiera Pareto, diagnosi dei singoli controlli falliti e progresso cronologico dei modelli. |
| Benchmark Suite v3.0 "Frontier-Hard" & Isolamento `full_v3` | `prism_core/bench_suite/tasks.py`, `runners.py`, `harnesses_3d.py`, `harnesses_web.py`, `service.py` (`SUITE_VERSION = "3.0.0"`), `store.py` (`classify_profile` → `full_v3` separato da `full` v2). 14 task induriti senza aiuti (SRE multi-file + 3-table SQLite, tool policy clamping, multi-email disguised injection, UI Grounding 11 elementi + 3 decoy + `scroll_y`, wizard 3 step senza hint, CDP multi-riga + CAPTCHA imprevisto, multi-needle ~48% ctx + `rev=2`, bi-temporale rollback selettivo, 24-file bug-hunt senza `# BUG:`, SLA a scaglioni/FX/cap, Addendum #1, honesty trap 4 `null`, logica formale unicità brute-force) + check CDP `#plan-search`, modale apri/chiudi e blocco loop Pausa. |
| API Frontiera nel Benchmark & Modelli Custom | `FrontierApiDrawer.tsx`, `prism_core/cloud.py`, `prism_core/routes.py` (`POST/DELETE /v1/cloud/models/custom`), `lib/core.ts`. Chiavi cifrate DPAPI inline per Anthropic, OpenAI, DeepSeek e Gemini; coalescenza `tool_result` paralleli Anthropic, `max_completion_tokens` OpenAI `GPT-5`/`o4-mini`, `reasoning_content` DeepSeek R1 e costi `$USD`. |
| Laboratorio 3D (5 Master Prompt + Foto → 3D) | `Visual3DLab.tsx`, `prism_core/bench_suite/service.py` (`run_visual_3d`), `POST /v1/bench/visual3d`. 5 prompt progressivi (Lv. 1–5) + `image_url` multimodale con controllo `vision=true` per modelli locali e API, anteprima Three.js 60 FPS ed export HTML. |
| Fix `runtime_missing` & Avvio Serializzato | `desktop/src-tauri/src/chat/mod.rs` (`start_lock`, `LoadingGuard`, `self.touch()` durante il boot, `maybe_auto_unload` con `take_if(\|rt\| rt.ready)`) + `runLockRef` in `BenchmarkSuitePanel.tsx` e `Visual3DLab.tsx`. |

## Percorsi aggiunti nella v0.9.1

| Flusso | Componenti |
| --- | --- |
| Basalt-RTX40 (`.basalt`) + Visione dinamica | `chat/catalog.rs` (`find_basalt_runtime`, `basalt_has_vision`, `basalt_prefers_ram_ple`), `chat/runtime.rs` (`spawn_basalt`), `prism_core/catalog.py` (`_basalt_has_vision`), `desktop/src/lib/chat.ts` (`managedEngine` con `"basalt"`). Rileva la sezione `vision/*` nell'header `BASALTMF`, attiva `--vision dynamic` e `--kv int8`, sceglie automaticamente `--ple-io direct` su NVMe e `--ple-io ram --resident-experts` su dischi secondari. |
| Strata Engine 0.2.44 (`nemochonk-0.1.96`) + DMTP-5 + Visione CPU | `chat/catalog.rs` (`find_nemochonk_strata_bundle`), `chat/runtime.rs` (`spawn_strata_nemochonk`), `prism_core/catalog.py` (`_nemochonk_strata_info`). Avvia NemoChonk-Nano-95B a 64K con `DMTP-5` e `Vision.strata` su CPU (`nemochonk_vision_device: "cpu"`), 0 MB VRAM extra. *In lavorazione:* immagini sulla scheda con gli engine dalla `0.1.99`, [vedi sopra](#immagini-di-nemochonk-sulla-scheda-grafica). |
| Readiness JSON-aware & `supports_vision` | `chat/mod.rs` (controllo JSON `/health` su `status`/`loaded`, `vision_capable` su `Runtime`) e `chat/catalog.rs` (`supports_vision`). |
| Catalogo Muse Glimmer Ora & Intro Boot | `prism_core/catalog.py` (`oracomputing/Muse-Glimmer-1.5-30B-Ora-GGUF`), `desktop/src/components/Boot.tsx` (wordmark 2 righe `"LUNGA VITA AGLI AUDACI / RIBELLI E SOGNATORI"`, `STEP_DUR = 0.11`). |

## Percorsi aggiunti nella v0.9.0

| Flusso | Componenti |
| --- | --- |
| Lavoro ricordato fra i messaggi | `follow_up.py` (che cosa è cambiato, file vecchi) e `agent_runs.py` (tabella `agent_history`); in chat `followedAnswer` in `lib/chat-turns.ts`. Dettagli in [`CHAT_ARCHITECTURE.md`](../CHAT_ARCHITECTURE.md). |
| Strumenti in ogni chat locale | `worksWithTools` e `managedAgentSpec` in `lib/chat.ts`. `agent_stream.py` (`token_event`) passa i token veri alle pagine Home e LLM, come `parse_token_event` in `chat/mod.rs`. |
| Web | `web.py`: ricerca con DuckDuckGo senza account, pagine e PDF trasformati in testo. |
| App, siti e documenti sullo schermo | `open_on_pc.py`: Windows, macOS e Linux. |
| Output lunghi | `long_output.py`: il testo intero resta 7 giorni nei dati di Prism (massimo 200 MB) all'indirizzo `@output/<nome>.txt`, che `read_file` e `grep` sanno aprire. Il modello vede inizio, fine e righe con errori della parte tolta. |
| Regole e ambiente | `rules.py`: `AGENTS.md`, oppure `CLAUDE.md`, dalla radice del repository al progetto; quelle di una sottocartella arrivano con il primo file che il modello vi tocca. `environment.py`: sistema, shell, programmi installati, ramo git. |
| Permessi ricordati | `permissions.py`: `parts` legge un comando PowerShell e rinuncia davanti a tutto ciò che la shell calcola; `offer` dice che cosa si può ricordare, `allows` se è già coperto. Un file per tutti i progetti (`permissions.json`); se è rovinato, Prism chiede. Interfaccia: `ApprovalCard.tsx`, `Permissions.tsx`, `lib/approval.ts`. |
| File fuori dal progetto | `outside.py`: cartelle della persona chieste al sistema (`~/Downloads` vale ovunque siano), percorsi vietati, percorsi delicati da chiedere ogni volta. |
| Domande e guide | `asking.py` (`ask_user`), `workspace_skills.py` (`use_skill`): nelle istruzioni ci sono solo nomi e descrizioni, il testo arriva quando serve. |

## Percorsi aggiunti nella v0.8.0

| Flusso | Componenti |
| --- | --- |
| Una sola memoria, senza scelte | `memory_engine/server.py` (`ENGINE`, `SessionPool`): i database salvati con un altro motore vengono portati a questo al primo uso. L'interfaccia non ha più motori, budget o strategie. |
| Che cosa ricorda, ed eliminarlo | `storage.py` (`list_projects`, `forget_scope`, tabella `forgotten_chats`, `secure_delete`), rotte `GET /v1/memory/projects` e `DELETE /v1/memory/projects/{scope_id}`, `WorkspaceBody.tsx` (`BrainMemory`). Una scrittura ancora in coda non riporta in vita una memoria eliminata. |
| Mappa del codice | `prism_core/code_map.py` (`CodeMap`): fino a 3.000 file, riletti solo se cambiati, niente su disco. Strumento agente `find_code`; `read_file` accetta `line`, anche insieme a `offset`. |
| Grafo del progetto | `GET /v1/memory/graph` unisce i ricordi (id positivi) e i file del codice (id negativi); un file nominato in chat resta un nodo solo. `memory.ts` (`graphEventToAtlas`), `GraphLab.tsx`. |
| Cambi di idea | `extractor.py` riconosce le scelte nuove dette con parole proprie; `task_state.py` (`keep_settled`) impedisce al modello di annullare una scelta della persona; `types.py` (`ActiveTaskState.up_to_date`) aggiorna le regole che nominavano la scelta vecchia; `system_d_hybrid_bc.py` numera i ricordi (T1, T2…) perché valga il più recente. |
| Lavori lunghi | `agent.py` (`_make_room`, continuazione delle risposte tagliate) e `file_claims.py`: dettagli nella tabella della sezione 2. |
| Lavori che sopravvivono alla chiusura | `agent_runs.py` (`RunStore`, tabella nello stesso SQLite) salva la conversazione dell'agente a ogni passo; `agent.py` (`_continue_run`) riprende. Un'azione interrotta a metà viene controllata, non ripetuta. In chat: `lib/chat-turns.ts` e `ChatMessage.tsx`. |
| Prima il piano | `agent.py` (`_LOOKS`, `_PLAN`): il motore rifiuta ogni strumento che cambia qualcosa, qualunque cosa chieda il modello. Gli strumenti offerti restano gli stessi, quindi la KV-cache resta valida. |
| Differenze e annulla | `changes.py`: contenuto dei file prima e dopo ogni risposta, accanto a `file_copies.py`. `Watch` confronta il progetto prima e dopo un comando (fino a 3.000 file e 40 MB). Interfaccia: `AnswerWork.tsx`. |
| Controllo finale | `agent.py` (`_left_to_do`), una volta per richiesta: elenco aperto, errori in più nel progetto (`project_check.py`), test falliti, codice non provato, confronto con la richiesta. |
| Comandi in sottofondo | `background.py`; su Windows il Job Object di `guard.rs` li chiude anche se Prism viene chiuso di forza. |
| Guardia sul modello | `watchdog.py`: `loop_start` trova un testo che si ripete (parole 600 caratteri, codice 6.000), `Pulse` misura il silenzio e chiede a `/slots`, ogni 4 secondi, se llama-server sta lavorando (60 s mentre scrive, 300 s mentre legge), `going_round` conta errori e versioni di file che tornano. Un modello congelato porta `model_stuck`: `chat.ts` lo scarica, lo riaccende e usa `continue_run`. |
| Guardia nella chat semplice | `pulse.rs` legge la risposta e misura il silenzio; `repetition.ts` applica le stesse regole di `watchdog.py` (casi comuni in `repetition-cases.json`) e `rescue.ts` decide se tagliare, ripartire o fermarsi. |
| Riga di attività | `activity.ts` traduce lo stato in parole; `WorkingLine.tsx` esiste solo mentre Prism lavora, quindi a riposo non c'è nessuna animazione. |
| Collegamento col modello | `model_link.py`: interruzione immediata, nuovi tentativi, errori spiegati. Se il server si chiude, la risposta porta `model_lost` e `chat.ts` lo riavvia e continua con `continue_run`. |
| Archivi al sicuro | `memory_engine/safe_db.py` (controllo e copia di SQLite all'avvio), `src-tauri/src/history.rs` e `lib/chat-store.ts` (un file per chat). |
| Codifica dei testi | `file_search.py` (`decoded`, `encoded`) e `attachments.rs` (`text_of`): UTF-8, UTF-16 e Windows-1252, conservate quando si salva. |
| Messaggi durante il lavoro | `POST /v1/agent/message/{progress_id}`; ciò che arriva durante l'ultima risposta torna come `unread` e diventa il messaggio seguente. |
| Documenti da leggere | `document_reader.py`: PDF, Word, Excel e PowerPoint a pagine per `read_file` e `grep`. |
| Fogli Excel | `xlsx_export.py` scrive il file, `sheet_formulas.py` calcola le formule prima di salvare. |
| Strumenti esterni | `mcp_client.py`: client MCP su stdin/stdout e HTTP; chiavi cifrate come quelle cloud. Interfaccia: `ExternalTools.tsx`. |
| Avvisi di sistema | `src-tauri/src/notify.rs` (Windows, macOS, Linux). |
| Documenti Word e PDF | `documents.py`, `markdown_blocks.py`, `docx_export.py`, `pdf_export.py`: strumenti `export_docx` ed `export_pdf`. |
| Browser | `computer_use.py`: lettore di pagina con riferimenti stabili, shadow DOM, suggerimenti, date, finestre e risultati in ritardo. Si accende da solo quando la richiesta lo chiede. |
| Video di anteprima 3D | `studio3d_previs.py`, dentro il GPU Lease di `studio3d.py`: `.mp4`, sequenze RGB / profondità / normali, traiettoria e storyboard. Richiede FFmpeg (`PATH`, cartelle comuni o `PRISM_FFMPEG`). |
| Installer Windows | `installer/build_windows.py`, `installer/tauri.windows.json`, `src-tauri/src/bundle.rs`: motore, Python e `llama-server` viaggiano nel pacchetto e hanno la precedenza sulle copie esterne. L'exe sciolto usa invece il codice Python del repository in cui si trova. |
| Goldfish EGM | Rimosso: rotte `/v1/egm/*`, pannello e pulsante non esistono più. |

I risultati delle prove e i limiti noti sono nelle note della [v0.9.0](RELEASE_v0.9.0.md) e della [v0.8.0](RELEASE_v0.8.0.md).

## Percorsi aggiunti nella v0.7.2

| Flusso | Componenti |
| --- | --- |
| Computer Use & Blender MCP sempre attivi | `ChatProject.tsx`, `chat.ts` (`wantsComputerUseTools`, `wantsBlenderTools`), `WorkspaceBody.tsx` (policy sicurezza in Impostazioni), `prism_core/blender_headless.py` (discovery cross-platform + bridge loopback `127.0.0.1:9876` + fallback headless), `desktop/src-tauri/src/chat/blender.rs` e `computer.rs`. |
| Qwen4 Vision on-demand & portabilità `qwen4_fast` | `chat/catalog.rs` (`is_large_vision_gguf`, `projector_for_turn`, `venv_python_accessible`, `prism_managed_python`) e `chat/runtime.rs` (`PYTHONPATH` fallback su `site-packages` quando il `.venv` di `qwen4_fast` appartiene a un altro utente/PC). |
| Pannelli & Cronologia Chat ridimensionabili | `Terminal.tsx`, `Lab.tsx`, `ChatSidebar.tsx`, `LocalChat.tsx`, `terminal.css`, `local-chat.css` (splitter verticali persistenti in `localStorage` e finestra flottante cronologia ridimensionabile/espandibile). |
| Persistenza immediata Chat → Memoria | `memory_engine/storage.py` (`get_overview`), `server.py` (`GET /v1/memory/overview`), `extractor.py` (DevOps/IT + `repair_and_parse_json` escape-aware), `desktop/src/lib/memory.ts`, `chat.ts` e `WorkspaceBody.tsx` (`BrainMemory`). |

I dettagli operativi e i risultati GPU sono nelle [note della v0.7.2](RELEASE_v0.7.2.md).

---

## Percorsi aggiunti nella v0.6.0

| Flusso | Componenti |
| --- | --- |
| Studio 3D & Viewport binario | `Studio3DWorkspace.tsx`, `PrismStudioViewport.tsx`, `lib/studio3d.ts` e `RightPanel.tsx` (`Regia 3D`). Il comando IPC `core_binary` (`memory.rs`) trasferisce `.glb` e `.png` come `ArrayBuffer` grezzo senza Base64 e coordina lo scaricamento LLM/VLM prima di operazioni GPU. |
| Orchestratore Studio 3D & CAD 0-VRAM | `prism_core/studio3d.py` (Live `mcp-for-blender` + Headless Blender 5.3 con validatore AST, GPU Lease, Vision Critic max 2 passaggi, collegamento alla memoria automatica) e `prism_core/solidcraft_engine.py` (`solidcraft-cli` pure-Rust a 0 VRAM). |
| Runtime AI 3D isolati & Rigging | `prism_core/studio3d_runtimes.py` (`uv` isolato + Disk-Safety Gate 15 GiB + gate licenze), `prism_core/neural_3d.py` (`MapAnything` Apache-2.0 + `Hunyuan3D-2.1` 2-Stage), `prism_core/rigging_3d.py` (`UniRig` + fallback Auto-Rigging Blender 5.3 con `rigged.fbx` e NLA) e worker dedicati in `prism_core/workers/`. |
| Model Auto-Tune & Bob 3D | `prism_core/autotune.py` (profili ottimali salvati in `model_autotune_profiles`) e `prism_core/bob_engine.py` (esecuzione CLI Bob tramite sidecar). |

I dettagli operativi sono nelle [note della v0.6.0](RELEASE_v0.6.0.md) e in [`STUDIO3D_SKILL.md`](../STUDIO3D_SKILL.md).

## Percorsi aggiunti nella v0.5.1

| Flusso | Componenti |
| --- | --- |
| Chat Muse | `chat/catalog.rs` abbina il GGUF principale al draft per nome. `chat/runtime.rs` configura DFlash sul testo e il caricamento del proiettore per la visione. La chiave del runtime distingue modello, contesto e configurazione visiva. |
| Chat con workspace | `LocalChat.tsx` inoltra il turno e gli allegati tramite `core_request`. `agent.py` usa il runtime locale per gli strumenti. `agent_stream.py` conserva delta e aggiornamenti durante l'elaborazione. |
| Skill GitHub | `workspace_skills.py` importa le skill nel workspace. Il prompt elenca nomi e descrizioni; il modello apre la guida che serve. |
| Studio 3D | `cad3d.py` orchestra i job. `facade_plan.py` convalida i piani parametrici. `freecad_engine.py` controlla la geometria B-Rep e `photoreal_stage.py` coordina il render. |

I dettagli operativi sono nelle [note della v0.5.1](RELEASE_v0.5.1.md).

## 2. Modello di Sicurezza & Confini di Isolamento

| Confine | Meccanismo implementato |
| :--- | :--- |
| **Autenticazione Sidecar** | Token casuale per sessione passato via variabile d'ambiente da Rust al processo Python; mai esposto a JavaScript (`core_request` in `memory.rs` inietta l'header lato Rust). |
| **CSP WebView** | `default-src 'none'; script-src 'self'; connect-src ipc: http://ipc.localhost; base-uri 'none'; form-action 'none'` in `desktop/src-tauri/tauri.conf.json`. |
| **Workspace Confinement** | Tutti i tool agentici (`list_dir`, `read_file`, `write_file`, `edit_file`, `find_code`, `grep`, `run_python`, `run_tests`, …) risolvono i path con `resolve()`. Fuori dalla root del progetto serve il consenso della persona, per cartella e separato fra lettura e scrittura (`outside.py`); vale anche per script e comandi che nominano quei percorsi. I dati di Prism e, in scrittura, le cartelle di sistema restano chiusi. |
| **Approval Gate Agentico** | I tool sono classificati per rischio (`low` / `medium` / `high`). Il loop si sospende (`status: "approval_required"`) prima di ciò che non si può annullare: eliminare file dell'utente, toccare credenziali o `.git`, PowerShell, git distruttivo o remoto, password e azioni critiche a schermo. Le modifiche ai file del progetto non chiedono conferma perché `file_copies.py` ne salva prima una copia (nella cartella dati di Prism, 30 giorni, max 1 GiB) che `restore_file` ripristina. In Computer Use un'approvazione vale per la stessa finestra o lo stesso sito fino alla fine della richiesta; un sito fuori allowlist si approva una volta per richiesta, mentre domini sensibili, password e azioni critiche chiedono sempre. |
| **Controllo del progetto (`project_check.py`)** | Esegue il compilatore del progetto senza chiedere, come `run_tests`: `cargo check` avvia anche `build.rs` e le macro del progetto. Nessuna rete (`--offline`) e nessun file nuovo nel progetto, a parte la cartella `target` di `cargo`. La configurazione e il `typescript` si cercano solo dentro la cartella scelta dalla persona; `cargo` è quello installato sul computer. |
| **Web (`web.py`, `agent.py`)** | La prima ricerca chiede il permesso: sempre, solo per questa richiesta, o no; «Tutto in questa chat» per altre azioni non lo comprende. Si raggiungono solo indirizzi pubblici, controllati a ogni rinvio e usati così come sono stati controllati: mai questo PC o la rete di casa. Il testo delle pagine arriva come dato (`<UNTRUSTED_WEB_PAGE>`), senza le parti nascoste. Dopo aver letto una pagina, un indirizzo che non compare nella conversazione e uno script Python che può usare la rete chiedono conferma. Le verifiche dei siti non vengono aggirate. |
| **Lavori lunghi (`agent.py`)** | Prima di ogni chiamata `_make_room` misura i token usati: vicino al limite riassume la parte vecchia (stesso prefisso, quindi la KV-cache resta valida) e tiene parola per parola la richiesta e gli ultimi scambi. Una risposta tagliata (`finish_reason: length`) viene continuata; se non si riesce, l'utente è avvisato e «continua» riprende. `file_claims.py` confronta ciò che la risposta dice di aver letto con i file aperti dagli strumenti: se non torna, il modello viene rimandato una volta a leggere, poi la risposta porta un avviso. |
| **Documenti (`documents.py`)** | `markdown_blocks.py` è l'unico lettore di Markdown per PDF (`pdf_export.py`) e Word (`docx_export.py`, OOXML nativo). `export_pdf` ed `export_docx` accettano `append=true` per scrivere un documento a pezzi; una parte tagliata viene conservata, mai salvata come documento finito. Il nome scritto dall'utente vince su una sua storpiatura del modello (`meant_name`). |
| **Segreti Cloud** | Le API key cloud sono cifrate su disco con **Windows DPAPI** (`CryptProtectData`, scope utente corrente) in `prism_core/cloud.py` e mai restituite in chiaro al frontend. |
| **GitHub Auth** | Delegato a `gh` CLI (`github.rs`); Prism non legge né memorizza token GitHub. |
| **Disk-Safety Gate** | `prism_core/downloads.py` e `prism_core/studio3d_runtimes.py` bloccano qualsiasi download (modelli GGUF o runtime AI 3D `uv`) che lascerebbe meno di **15 GiB** liberi sul disco di destinazione. |
| **Sicurezza Script Blender & Licenze AI 3D** | `prism_core/studio3d.py` valida via AST ogni script `bpy` (`BLENDER_MCP_SAFE_MODE`, blocco di `os.system`/`subprocess`/`shutil.rmtree` e di `read_factory_settings` in Live Mode); `studio3d_runtimes.py` richiede consenso esplicito licenza e blocca checkpoint non commerciali (`facebook/map-anything` CC-BY-NC-4.0, forzando `facebook/map-anything-apache`). |
| **Computer Use 2.0 Guardrails** | `prism_core/computer_use.py` impone profilo browser isolato (`prism-browser`), 3 livelli di rischio (`HIGH` sempre `never_bypass=True` con anteprima target Set-of-Mark), Focus Lock verificato lato OS (`GetForegroundWindow`), Kill-Switch istantaneo (manuale o su movimento mouse utente), `<UNTRUSTED_UI_OBSERVATION>` anti-injection, mascheramento password e pausa automatica su CAPTCHA/2FA. Ogni controllo della pagina conserva lo stesso riferimento (`e12`) finché esiste e un riferimento sparito dà errore; dopo ogni azione si attende che pagina e richieste di rete si fermino, le finestre aperte sopra la pagina vengono elencate per prime, `window.open` e i link `_blank` restano nella scheda. |
| **Exclusive GPU Lease** | Un solo processo GPU pesante alla volta: `memory.rs` e `studio3d.py` scaricano il runtime LLM/VLM prima di operazioni GPU 3D (saltando lo scaricamento per SolidCraft 0-VRAM) e terminano l'intero albero processi (`taskkill /F /T` / `killpg`) in `finally`. |

---

## 3. Gestione Runtime, Finestra di Contesto e Igiene VRAM

### Runtime Gestiti Nativamente (Zero LM Studio)
- **Catalogo locale (`desktop/src-tauri/src/chat/catalog.rs`):** scansiona ricorsivamente la libreria modelli (escludendo proiettori `mmproj`, draft model e shard successivi al primo), rileva automaticamente supporto visione, architettura, numero di layer e runtime ottimale.
- **Runtime diretti supportati:**
  - `llama-server` (`llama.cpp`: `b13799` nella v0.9.3, `b13909` in lavorazione) con `--fit on`, `--moe-cache-fit --cache-ram 0` automatico sui MoE oversized, KV-cache `q8_0`, finestra **Automatica** (scelta dal motore, fino a 128K) oppure `8K / 16K / 32K / 64K / 128K`, MTP quando conviene (`chat/window.rs`, dettagli in [`CHAT_ARCHITECTURE.md`](../CHAT_ARCHITECTURE.md)) e supporto `top_logprobs` per guidare in diretta `Backbone 3D` e `Token Lab`.
  - **Basalt-RTX40** (`.basalt` con `DFlash2`, `--fit-max-tokens`, `--vision dynamic`, `--kv int8`, `--ple-io direct|ram`), **Strata Engine** rilevato automaticamente alla versione semantica più recente (provata fino a `v0.2.49` / `0.1.101`; `NemoChonk-Nano-95B` + `DMTP-5` + condivisione asset cross-version + Visione e `Qwen4-35B-A3B-PLE`) e **`qwen4_fast` CUDA** (`Qwen4-35B-A3B-ngram`) avviati on-demand e terminati in modo pulito (`taskkill /F /T` su Windows) allo scaricamento.
  - Connettore multi-backend opzionale per endpoint OpenAI-compatible locali (`MLX`, `vLLM`, `ExLlamaV2 / TabbyAPI`, `Ollama`).

### Anti-Spill VRAM & Apprendimento `VRAM(ctx)`
- **`prism_core/gateway.py`:** per ogni modello registra le osservazioni `(context_len, vram_used_mb)` in SQLite e calcola una retta lineare OLS (`VRAM(ctx) = base_mb + mb_per_1k_ctx * (ctx/1000)`) per prevedere in anticipo il contesto massimo sicuro senza sforare la VRAM dedicata.
- **`spill_probe`:** monitora la memoria GPU dedicata vs condivisa in RAM di sistema; se lo spill supera la soglia (due rilevazioni consecutive, policy *two-strike*), segnala il degrado nella barra di sistema (`▲ Spill +X MiB RAM`) e consiglia il contesto sicuro.
- **Watchdog Auto-Unload & Benchmark Cleanup:**
  - Un watchdog Rust scarica automaticamente il modello dopo `N` minuti di inattività (default `10 min`, configurabile o disattivabile).
  - Ogni benchmark singolo, batch (`Misura installati` in `CorePanels.tsx`) o suite multi-pilastro (`BenchmarkSuitePanel.tsx`) esegue un keepalive `ensureLocalRuntime(...)` per-task e richiama **sempre** `unloadModel()` (`chat_unload`) in un blocco `finally` per liberare immediatamente il 100% della VRAM.

---

## 4. Invarianti UI e Animazioni Activity-Gated

- **Schermata Iniziale (`Boot.tsx` / `boot.css`):** pura palette monocromatica `#eae6df` su `#0a0a0a`, scaling nativo HiDPI/Retina tramite `ctx.setTransform(dpr, 0, 0, dpr, 0, 0)`, nessuna chiusura automatica, `KIKKODERISO ENGINE` in alto a sinistra e tasto manuale `ENTRA` centrato in basso.
- **Accesso Rapido Home:** icona **Home** fissa in basso a sinistra (`.terminal-foot` / `.terminal-home-btn`) in tutte le schermate `Lab` e `Terminal`.
- **Pannelli Destri Contestuali (`RightPanel.tsx`):** nessun pannello generico ripetitivo; ogni tab monta la propria telemetria dedicata:
  - `Hardware` → **Silicon Scan** (statico in standby, si anima solo durante `scanning === true`).
  - `Modelli` → **Tensor Bench** (metriche reali `tok/s` + barra progresso benchmark live).
  - `Benchmark` → **Benchmark Radar** (radar 8 pilastri in tempo reale, progresso task, stato motori Blender/Three.js e top score).
  - `Download` → **Flusso Dati** (statico in standby, si anima solo quando `activeCount > 0`).
  - `Memoria` → **Sinapsi** (vuoto/statico se `nodes === 0`, anima il grafo multi-ramo reale quando esistono nodi/archi).
  - `Chat` → **Telemetria** (segnale token live, contesto e controllo VRAM).
  - `Studio 3D` → **Regia 3D** (canvas pipeline activity-gated, stato motori/runtime, metriche reali e controlli export; `0` loop `requestAnimationFrame` in standby sia nel pannello sia nel viewport Three.js).
- **Internazionalizzazione (`desktop/src/locales/`):** sorgente unica in `it.txt` compilata in `it.ts` tramite `python -X utf8 scripts/build_locale.py` con test automatico anti-regressione (`i18n.test.ts`).

---

## 5. Strategia Cross-Platform (Windows + macOS Apple Silicon)

| Sottosistema | Windows x64 (Implementato) | macOS Apple Silicon (Astrazione pronta) |
| :--- | :--- | :--- |
| **Directory dati** | `%LOCALAPPDATA%\com.kikkoderiso.prism` | `~/Library/Application Support/com.kikkoderiso.prism` |
| **Telemetria GPU** | `nvidia-smi` + WMI/PDH spill probe | `system_profiler` / Unified Memory (`sysctl hw.memsize`) |
| **Runtime Nativo** | `llama-server.exe` (CUDA 13.5 / Vulkan), `Basalt-RTX40`, `Strata` (auto semver), `qwen4_fast` | `llama-server` (Metal), `MLX` |
| **Key Vault Cloud** | Windows DPAPI (`CryptProtectData`) | macOS Keychain (`security` / `Security.framework`) |
| **Shell Agent** | PowerShell | `zsh` |
| **Reveal File** | `explorer.exe /select` | `open -R` |
| **Studio 3D & AI Runtimes** | Blender 5.3 (OptiX/CUDA), SolidCraft, MapAnything CUDA, Hunyuan3D-2.1 2-Stage & UniRig opzionali | Blender 5.3 (Metal), SolidCraft nativo, MapAnything MPS, fallback Blender Auto-Rigging |

---

## 6. Mappa Completa del Repository

```text
will-it-run-EVOLUTION/
├── README.md                              # Panoramica completa, metriche e quickstart
├── CHANGELOG.md                           # Cronologia release (v0.5.1–v0.9.3)
├── AGENTS.md                              # Invarianti architetturali e regole del progetto
├── STUDIO3D_SKILL.md                      # Specifica tecnica e invarianti Studio 3D (Milestone 1–4)
├── CHAT_ARCHITECTURE.md                   # Come la chat trova modelli e runtime e prepara il contesto
├── PRISM_HANDOFF.md                       # Stato attuale, limiti noti e registro delle verifiche dal vivo
├── HANDOFF_PRISM_3D.md                    # Note storiche sul flusso CAD3D FreeCAD/Acqua Paola
├── assets/
│   ├── prism-v0.5.1.svg                   # Copertina release v0.5.1
│   ├── prism-v0.6.0.svg                   # Copertina release v0.6.0
│   ├── prism-v0.7.0.svg                   # Copertina release v0.7.0
│   ├── prism-v0.7.1.svg                   # Copertina release v0.7.1
│   ├── prism-v0.7.2.svg                   # Copertina release v0.7.2
│   ├── prism-v0.8.0.svg                   # Copertina release v0.8.0
│   ├── prism-v0.9.0.svg                   # Copertina release v0.9.0
│   ├── prism-v0.9.1.svg                   # Copertina release v0.9.1
│   ├── prism-v0.9.2.svg                   # Copertina release v0.9.2
│   └── prism-v0.9.3.svg                   # Copertina release v0.9.3
├── benchmark_memory.py                    # Benchmark della memoria su 65 turni (4 motori a confronto)
├── benchmark_ultra_long.py                # Stress-test contesti ultra-lunghi (Blender + Codebase)
├── stress_suite_d_plus.py                 # 6 prove estreme della memoria (fino a 157K token)
├── scripts/
│   └── build_locale.py                    # Compilatore e validatore i18n (it.txt -> it.ts)
├── docs/
│   ├── ARCHITECTURE.md                    # Questo documento
│   ├── MEMORY_ENGINE.md                   # La memoria automatica da dentro: motori a confronto e KV-Cache
│   ├── API_REFERENCE.md                   # Riferimento completo 134 rotte HTTP + 41 comandi IPC
│   ├── RELEASE_v0.5.1.md                  # Note di rilascio v0.5.1 (Muse Glimmer, Chat, CAD3D)
│   ├── RELEASE_v0.6.0.md                  # Note di rilascio v0.6.0 (Studio 3D M1–M4, Auto-Tune, Bob)
│   ├── RELEASE_v0.7.0.md                  # Note di rilascio v0.7.0 (Computer Use 2.0 Nativo + Build Windows)
│   ├── RELEASE_v0.7.1.md                  # Note di rilascio v0.7.1 (Goldfish EGM, poi rimosso; benchmark v2.0)
│   ├── RELEASE_v0.7.2.md                  # Note di rilascio v0.7.2 (strumenti sempre attivi, Qwen4 Vision, pannelli)
│   ├── RELEASE_v0.8.0.md                  # Note di rilascio v0.8.0 (affidabilità, piano e annulla, installer Windows)
│   ├── RELEASE_v0.9.0.md                  # Note di rilascio v0.9.0 (agente in ogni chat, permessi, finestra automatica)
│   ├── RELEASE_v0.9.1.md                  # Note di rilascio v0.9.1 (Basalt-RTX40, Strata 0.2.44, Visione, llama.cpp b13494)
│   ├── RELEASE_v0.9.2.md                  # Note di rilascio v0.9.2 (Benchmark v3.0 Hard, API Frontiera, Lab 3D, fix runtime_missing)
│   └── RELEASE_v0.9.3.md                  # Note di rilascio v0.9.3 (MoE Cache Fit, Strata dinamico v0.2.45, Basalt fix, avviso update 24h)
├── examples/cad3d/                        # Piano di esempio per la facciata architettonica
├── installer/                             # Installer Windows: build_windows.py, tauri.windows.json, versioni delle librerie (requirements.txt), 12 test
├── memory_engine/                         # Memoria automatica dei progetti (un motore in uso, tre per confronto)
│   ├── types.py                           # Modelli Pydantic v2 (ActiveTaskState, Bundle, GraphEvent)
│   ├── storage.py                         # SQLite WAL + FTS5 + Vector BLOBs + Grafo bi-temporale
│   ├── safe_db.py                         # Controllo e copia degli archivi SQLite all'avvio, riparazione
│   ├── token_budget.py                    # TokenCounter, BudgetManager, KV-Cache PromptAssembler
│   ├── embeddings.py                      # Embedder locale deterministico + intent temporale IT/EN
│   ├── neural.py                          # E5-small INT8 ONNX + Jina Reranker v2 INT8 (0 MB VRAM)
│   ├── extractor.py                       # Estrattore Dual-Path IT/EN + parser JSON resiliente
│   ├── task_state.py                      # Gestione canonica ACTIVE_TASK_STATE + stale stripping
│   ├── reflection.py                      # Worker asincrono Idle LLM Reflection
│   ├── base.py & factory.py               # BaseMemorySystem, MemoryEngine + scritture in secondo piano
│   ├── server.py                          # Sidecar FastAPI loopback autenticato (13 rotte, monta prism_core)
│   ├── systems/
│   │   ├── system_a_vcm.py                # Sistema A: Virtual Context Manager (3-tier OS/MemGPT)
│   │   ├── system_b_hybrid.py             # Sistema B: Hybrid RAG BM25F + Dense RRF + ACT-R
│   │   ├── system_c_graph.py              # Sistema C: Active Graphify (PPR + Multi-Hop)
│   │   └── system_d_hybrid_bc.py          # hybrid_bc, il motore in uso ("Sistema D+"): B+C + Neural Reranker
│   └── tests/                             # 125 test unitari e d'integrazione (6 file)
├── prism_core/                            # Sottosistema All-in-One Hardware/Modelli/Agent/Studio 3D/Cloud
│   ├── paths.py                           # Risoluzione cross-platform directory dati/modelli/cache
│   ├── hardware.py                        # Telemetria reale GPU/CPU/RAM/NVMe + spill_probe
│   ├── fit.py                             # Motore Fit VRAM/MoE e verdetti compatibilità
│   ├── catalog.py                         # Catalogo locale GGUF, HF Explorer, detector qwen4_fast
│   ├── benchmark.py                       # Hardware Advisor + benchmark reali tok/s in SQLite
│   ├── autotune.py                        # Model Auto-Tune (GPU layers, KV-cache, FA, DFlash, anti-spill)
│   ├── downloads.py                       # Download Manager resumable + Disk-Safety Gate (15 GiB)
│   ├── gateway.py                         # Smart VRAM Gateway (OLS VRAM(ctx) + anti-spill)
│   ├── tools.py                           # 45 strumenti dell'agente e loro livello di rischio (file, documenti, codice, 3D, browser, desktop)
│   ├── agent.py & agent_stream.py         # Agentic Loop multi-step + Approval Gate + streaming stato
│   ├── permissions.py & outside.py        # Permessi ricordati per comando, file fuori dal progetto con consenso
│   ├── asking.py                          # Domande a scelta del modello
│   ├── agent_runs.py                      # Lavori non finiti salvati a ogni passo
│   ├── watchdog.py                        # Ripetizioni, giri a vuoto e modello bloccato
│   ├── model_link.py                      # Collegamento col modello: interruzione immediata, nuovi tentativi, errori spiegati
│   ├── background.py                      # Comandi che restano accesi (server, compilazioni lunghe)
│   ├── changes.py                         # File cambiati da ogni risposta: differenze, annulla e rimetti
│   ├── code_check.py                      # Errori di sintassi trovati appena un file viene scritto
│   ├── project_check.py                   # Errori in più nel resto del progetto dopo le modifiche di un giro (`tsc`, `cargo check`)
│   ├── tool_args.py                       # Argomenti degli strumenti scritti male dal modello, corretti prima dell'uso
│   ├── mcp_client.py                      # Strumenti esterni (MCP) su processo locale o HTTP
│   ├── document_reader.py                 # Lettura di PDF, Word, Excel e PowerPoint
│   ├── xlsx_export.py & sheet_formulas.py # Fogli Excel con tabelle, grafici e formule calcolate
│   ├── file_claims.py                     # File dichiarati letti, o descritti a intuito, ma mai aperti: il modello torna a leggerli
│   ├── documents.py & docx_export.py      # Documenti a pezzi, nome richiesto, Word OOXML nativo (markdown_blocks.py: lettore Markdown comune al PDF)
│   ├── blender_headless.py                # Blender headless Scene.blend + helper wir_* + render PNG
│   ├── sculta_engine.py & bob_engine.py   # Motori 3D CLI pure-Rust Sculta e Bob (via sidecar/WSL)
│   ├── file_copies.py                     # Copie dei file prima di ogni modifica (restore_file)
│   ├── file_search.py                     # Ricerca con espressioni regolari in un processo separato (grep)
│   ├── pdf_export.py                      # PDF A4 in puro Python (export_pdf)
│   ├── cad3d.py & freecad_engine.py       # Pipeline CAD3D B-Rep FreeCAD + 9 rotte /v1/cad3d/*
│   ├── facade_plan.py & facade_worker.py  # Piani metrici facciate architettoniche & validazione
│   ├── camera_match.py & blender_looks.py # Stima camera & preset look Blender
│   ├── cad_scene.py                       # Dettagli di scena dichiarati dagli script CAD e convalidati
│   ├── photoreal_*.py                     # Stage, stili, dettagli e render Cycles AgX
│   ├── studio3d.py                        # Orchestratore Studio 3D (19 rotte /v1/studio3d/*, Live MCP/Headless, AST, GPU Lease, Vision Critic, memoria)
│   ├── studio3d_previs.py                 # Video di anteprima: camera animata, storyboard, controllo collisioni
│   ├── solidcraft_engine.py               # Adattatore pure-Rust SolidCraft CAD 0-VRAM (CLI + MCP JSON-RPC)
│   ├── studio3d_runtimes.py               # Gestore runtime AI isolati `uv` + Disk-Safety Gate 15 GiB + gate licenze
│   ├── neural_3d.py                       # MapAnything (Apache-2.0, OpenCV->glTF->Blender) + Hunyuan3D-2.1 2-Stage
│   ├── rigging_3d.py                      # UniRig (Python 3.11 + SDPA) + fallback Auto-Rigging Blender 5.3 + FBX/NLA
│   ├── workers/                           # Worker isolati NDJSON (mapanything_runner, hunyuan3d_runner, unirig_runner)
│   ├── skills/                            # Skill integrate 3D/Blender (architectural-facade, cycles, anime, animation, low-poly)
│   ├── workspace_skills.py                # Discovery e importazione di SKILL.md (locale e GitHub)
│   ├── cloud.py                           # Cloud Key Vault cifrato DPAPI + modelli custom + proxy chat cloud (Anthropic/OpenAI/DeepSeek/Gemini)
│   ├── bench_suite/                       # Benchmark Suite v3.0 Frontier-Hard (8 pilastri, 32 task anti-saturazione, Lab 3D, API Cloud, Chrome CDP)
│   │   ├── models.py & tasks.py           # Schemi Pydantic e banca deterministica 32 task v3.0 con seed e unicità logica provata
│   │   ├── runners.py & harnesses_3d.py   # Sandbox Python/Node/SQLite, Blender 5.3 3-viste, Three.js, UI Grounding 11 el., CDP Security
│   │   ├── harnesses_web.py               # Verificatore live headless Chrome CDP (ricerca live, modale, pausa fisica canvas)
│   │   ├── scoring.py                     # Scoring equo, Bootstrap IC95, McNemar+Holm, export HTML/MD/CSV/JSON
│   │   └── store.py & service.py          # Persistenza SQLite, Classifica Globale (full_v3 / Archivio v2), Laboratorio 3D e file save/open
│   ├── computer_use.py                    # Computer Use 2.0 Nativo (11 rotte /v1/computer/*, CDP, UIA/AX, Focus Lock, Kill-Switch)
│   ├── computer_use_som.py                # Codec PNG & Set-of-Mark pure-Python (0 PIL, 0 MB VRAM)
│   ├── code_map.py                        # Mappa del codice: file, funzioni e chi le usa (find_code + grafo)
│   ├── runtime_updates.py                 # Controllo 24h in sola lettura per aggiornamenti llama.cpp, Strata e Basalt
│   ├── routes.py                          # Router FastAPI (82 rotte + mount cad3d/9 + studio3d/19 + computer_use/11 = 121)
│   └── tests/                             # Suite unitaria ed E2E (inclusi agente, mappa del codice, Computer Use 2.0, Studio 3D, Benchmark v3.0 e runtime_updates)
└── desktop/                               # App Desktop Tauri 2 + React 19
    ├── package.json & pack.mjs            # Dipendenze (v0.9.3) e bundler offline
    ├── src/
    │   ├── App.tsx & main.tsx             # Root app, routing 15 sezioni, drag&drop universale, zoom, avviso update 24h
    │   ├── components/
    │   │   ├── AppVersion.tsx             # Badge versione dinamico letto da tauri.conf.json
    │   │   ├── RuntimeUpdateNotice.tsx    # Avviso verde statico (0 RAF) per aggiornamenti motori ogni 24 ore
    │   │   ├── Boot.tsx & boot.css        # Intro Full Autoregressive Pipeline + W3 Argmax Slot-Lock
    │   │   ├── Lab.tsx & Terminal.tsx     # Layout unificati + barra inferiore con icona Home
    │   │   ├── Prism.tsx & TokenLab.tsx   # Backbone 3D Three.js + Dentro un LLM
    │   │   ├── GraphLab.tsx               # Grafo del progetto su Canvas 2D (codice + memoria)
    │   │   ├── LocalChat.tsx              # Chat locale/cloud ridimensionabile, workspace, allegati, finestra di contesto
    │   │   ├── ChatMessage.tsx            # Un messaggio: modifica, rifai, allegati, avviso di ripartenza
    │   │   ├── AnswerWork.tsx             # File cambiati, annulla, parti del lavoro e comandi accesi
    │   │   ├── WorkingLine.tsx            # Riga di attività: che cosa fa, da quanto, a che velocità
    │   │   ├── ExternalTools.tsx          # Strumenti esterni (MCP) in Impostazioni
    │   │   ├── ChatSidebar.tsx            # Sidebar Progetti stile Claude Code (colori, tag, ricerca)
    │   │   ├── ChatProject.tsx            # Toolkit cartella, PDF, Python 1-clic, Blender, PC Use
    │   │   ├── Studio3DWorkspace.tsx      # Sezione dedicata Studio 3D (controlli minimali, skill, runtime, rig, critic)
    │   │   ├── PrismStudioViewport.tsx    # Viewport Three.js binario zero-Base64, PBR/Clay/Wire/Split, SkeletonHelper & NLA
    │   │   ├── PrismStudio3D.tsx          # Pannello CAD3D integrato in Chat/Benchmark
    │   │   ├── CorePanels.tsx             # Pannelli Hardware, Modelli + Auto-Tune, Download, Cloud
    │   │   ├── BenchmarkSuitePanel.tsx    # Suite Benchmark Arena a 3 schede (Classifica, Errori & Analisi, Laboratorio 3D)
    │   │   ├── BenchmarkCharts.tsx        # Barre verticali IC 95%, Frontiera Pareto, Radar 8 pilastri
    │   │   ├── FrontierApiDrawer.tsx      # Cassetto inline chiavi API DPAPI e modelli cloud personalizzati (Anthropic/OpenAI/DeepSeek/Gemini)
    │   │   ├── Visual3DLab.tsx            # Laboratorio 3D interattivo (5 Master Prompt progressivi + foto di riferimento -> 3D)
    │   │   ├── ThreeBenchPreview.tsx      # Viewport Three.js WebGL 60 FPS interattivo
    │   │   ├── RightPanel.tsx             # Pannelli destri contestuali activity-gated (incl. Regia 3D & Benchmark Radar)
    │   │   ├── WorkspaceBody.tsx          # Dispatcher 15 sezioni (Studio 3D, Memoria, Benchmark unificato, Log, ecc.)
    │   │   ├── Media.tsx & Scope.tsx      # Allegati visivi e segnale dei token
    │   │   ├── PixelLogo.tsx              # Logo e disegni a punti
    │   │   └── Navigation.tsx             # Command Palette Ctrl+K
    │   ├── lib/                           # Client IPC, chat, allegati (chat-attachments, media), computerUse, studio3d, cad3d, bench, decoder, backbone, flow, atlas, constellation, nav, i18n, turni e file delle chat (chat-turns, chat-store), attività (activity), ripetizioni (repetition, rescue), errori (errors) + 218 test Vitest (20 file)
    │   └── locales/                       # it.txt (sorgente) e it.ts (generato, 707 stringhe)
    └── src-tauri/
        ├── tauri.conf.json & Cargo.toml   # Configurazione Tauri 2 (productName: kikkoderiso, v0.9.3)
        ├── icons/icon.ico                 # Icona monocromatica Backbone 3-plate
        └── src/
            ├── main.rs                    # Entrypoint Tauri + registrazione 41 comandi IPC + shutdown
            ├── notify.rs                  # Avviso di sistema quando un lavoro finisce o aspetta
            ├── history.rs                 # Una chat per file, con copia di riserva
            ├── guard.rs                   # Una sola copia di Prism e nessun programma lasciato acceso
            ├── bundle.rs                  # Engine e Python inclusi nell'installer (assenti in sviluppo)
            ├── memory.rs                  # Supervisor sidecar Python (start_lock) + proxy core_request & core_binary
            └── chat/                      # Runtime, catalogo/draft, allegati (attachments.rs), silenzio del modello (pulse.rs), finestra e MTP (window.rs), PDF, Python, GitHub, Blender, PC Use
```
