# Riferimento API — Sidecar HTTP (`/v1/*`) & Comandi IPC Tauri

Tutte le rotte del sidecar Python sono esposte esclusivamente su `127.0.0.1:<ephemeral_port>` e protette da `Authorization: Bearer <ephemeral_token>` (eccetto `GET /health`). Il frontend React **non** accede mai direttamente al token: tutte le chiamate passano attraverso i comandi Rust `core_request`, `core_binary` (streaming binario senza Base64 per `.glb`/`.png`) o i wrapper tipizzati `memory_*`.

**Totale API verificate:** **134 endpoint HTTP** (`13` Memory Engine + `82` Prism Core & Benchmark Suite + `9` CAD3D + `19` Studio 3D + `11` Computer Use 2.0) e **41 comandi IPC Rust/Tauri**.

---

## 1. Endpoint HTTP Sidecar — Memory Engine (13 rotte)

Definiti in [`memory_engine/server.py`](../memory_engine/server.py):

| Metodo | Endpoint | Auth | Descrizione |
| :--- | :--- | :---: | :--- |
| `GET` | `/health` | No | Stato readiness sidecar, versioni engine, stato modelli ONNX; `repairs` elenca gli archivi riparati all'avvio, `core_error` dice perché `prism_core` non è partito |
| `GET` | `/v1/memory/sessions` | Bearer | Elenco sessioni/progetti presenti nello store SQLite |
| `GET` | `/v1/memory/projects` | Bearer | Che cosa Prism ricorda di ogni progetto (`projects`: nome, chat, obiettivo, frasi ricordate) e chat già lette o dimenticate (`known_chats`) |
| `DELETE` | `/v1/memory/projects/{scope_id}` | Bearer | Elimina per sempre la memoria di un progetto (`{"forgotten": true}`) |
| `GET` | `/v1/memory/overview` | Bearer | Panoramica cross-sessione (`sessions`, `recent_turns`, `memories`, `task_states`, `latest_graph`) con flush automatico delle scritture pendenti |
| `POST` | `/v1/memory/llm_runtime` | Bearer | Registra endpoint/stato `llm_busy` del runtime locale per Idle Reflection |
| `POST` | `/v1/memory/reflect` | Bearer | Trigger esplicito (o idle) della riflessione asincrona sul turno corrente |
| `POST` | `/v1/memory/ingest` | Bearer | Ingestione turno (`turn_id`, `role`, `content`, `scope_id`, `metadata`) |
| `POST` | `/v1/memory/retrieve` | Bearer | Retrieval memoria entro `token_budget` con metadata spiegabili e `GraphActivationEvent` |
| `POST` | `/v1/memory/assemble` | Bearer | Assemblaggio prompt KV-Cache-safe (Block 0..3 + Window-Echo Dedup) |
| `POST` | `/v1/memory/consolidate` | Bearer | Consolidamento manuale (dedup, superseding, WAL checkpoint) |
| `GET` | `/v1/memory/inspect` | Bearer | Ispezione completa `ACTIVE_TASK_STATE`, conteggi e metriche per UI `Memoria` |
| `GET` | `/v1/memory/graph` | Bearer | Grafo del progetto: ricordi e, se il progetto è una cartella, file del codice con i loro collegamenti (`entity_type: "Code"`, `area` = cartella) |

---

## 2. Endpoint HTTP Sidecar — Prism Core, Benchmark Suite, CAD3D, Studio 3D, Computer Use 2.0 (121 rotte)

Definiti in [`prism_core/routes.py`](../prism_core/routes.py) (`82` rotte), [`prism_core/cad3d.py`](../prism_core/cad3d.py) (`9` rotte), [`prism_core/studio3d.py`](../prism_core/studio3d.py) (`19` rotte) e [`prism_core/computer_use.py`](../prism_core/computer_use.py) (`11` rotte):

### Hardware & Benchmark Reali

| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/hardware/profile` | Profilo hardware completo (GPU, VRAM, CPU, RAM, volumi disco, piattaforma) |
| `GET` | `/v1/hardware/live` | Telemetria istantanea (carico GPU/CPU, VRAM, temperatura, Watt, NVMe, `spill_mib`) |
| `POST` | `/v1/hardware/recommend` | **Silicon Scan Advisor**: raccomanda modelli, quantizzazioni ed engine ottimali per l'hardware reale |
| `GET` | `/v1/benchmarks/measured` | Restituisce tutte le misure reali `tok/s` persistite in SQLite `model_benchmarks` |
| `POST` | `/v1/benchmarks/record` | Persiste una misura reale `tok/s` (da decode live chat o benchmark) |
| `POST` | `/v1/benchmarks/run` | Esegue un benchmark reale su runtime locale e registra i risultati |

### Model Auto-Tune (6 rotte · v0.6.0)

| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/autotune/profiles` | Elenca tutti i profili runtime ottimali salvati in SQLite (`model_autotune_profiles`) |
| `GET` | `/v1/autotune/profile` | Recupera il profilo ottimale per `model_id`, `model_key` o `model_name` |
| `DELETE` | `/v1/autotune/profile` | Elimina il profilo salvato per il modello indicato |
| `POST` | `/v1/autotune/plan` | Genera la griglia di candidati (GPU layers, KV-cache `q8_0`/`q4_0`/`f16`, Flash Attention, contesto, draft DFlash) |
| `POST` | `/v1/autotune/measure` | Misura dal vivo `tok/s`, TTFT, VRAM e RAM spill su un singolo candidato runtime |
| `POST` | `/v1/autotune/commit` | Seleziona il candidato vincente tra le prove e salva il profilo in SQLite + benchmark reali |

### Modelli, Fit Engine & Hugging Face Explorer

| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `POST` | `/v1/models/fit` | Calcola verdetto compatibilità (`EXCELLENT` / `GOOD` / `TIGHT` / `TOO_LARGE`), VRAM stimata e fit MoE |
| `GET` | `/v1/models/search` | Ricerca live modelli GGUF su Hugging Face con filtro architettura/quantizzazione |
| `GET` | `/v1/models/files` | Lista file `.gguf` scaricabili di un repository Hugging Face con dimensioni e stime |
| `GET` | `/v1/models/qwen4_fast` | Rileva disponibilità e percorso del runtime locale `qwen4_fast` |
| `GET` | `/v1/runtimes/updates` | Controllo in sola lettura (cache 24h in `runtime_updates_cache.json`, opzionale `?force=true`) di eventuali release GitHub più recenti per i motori installati `llama.cpp`, `Strata` e `Basalt`/`Basalt-RTX40`. *In lavorazione:* una build di `llama.cpp` ancora senza i file per il sistema in uso non viene proposta |

### Download Manager & Disk-Safety Gate

| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/downloads` | Elenco download attivi, in pausa, completati o falliti con velocità e progresso |
| `POST` | `/v1/downloads/plan` | Verifica preventiva spazio disco contro il **Disk-Safety Gate (15 GiB minimi liberi)** |
| `POST` | `/v1/downloads` | Avvia un nuovo download resumable verificato nella libreria locale di Prism; con `vision` (il file `mmproj` indicato da `/v1/models/files`) mette in coda anche quello, se nella cartella non c'è già. Risponde con `downloads`, `download` (il primo) e `plan` |
| `POST` | `/v1/downloads/{download_id}/action` | Azioni sul job (`pause`, `resume`, `cancel`, `retry`) |

### Smart VRAM Gateway & Anti-Spill

| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/gateway/profiles` | Profili OLS appresi `VRAM(ctx)` per tutti i modelli misurati |
| `POST` | `/v1/gateway/plan` | Calcola il context window massimo sicuro per un modello dato lo stato VRAM corrente |
| `POST` | `/v1/gateway/record` | Registra un campione reale `(ctx, vram_mb)` aggiornando la regressione lineare |
| `POST` | `/v1/gateway/spill` | Valuta lo spill VRAM→RAM (policy *two-strike*) e restituisce azione di mitigazione |

### Tools & Agentic Loop (con Approval Gate)

| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/tools/schemas` | Schema JSON dei tool dell'agente e relativo livello di rischio (elenco qui sotto) |
| `POST` | `/v1/tools/execute` | Esecuzione diretta di un singolo tool confinato al workspace |
| `GET` | `/v1/tools/web` | Se l'agente può cercare e leggere sul web senza chiedere (`allowed`) |
| `POST` | `/v1/tools/web` | Cambia quel permesso (`{"allowed": true}`) |
| `GET` | `/v1/tools/permissions` | Permessi dati per sempre: `id`, `project` (vuoto per le chat senza progetto), `kind` (`command`, `prefix`, `tool`, `open`, `read`, `write`) e `shown` |
| `DELETE` | `/v1/tools/permissions/{rule_id}` | Toglie un permesso e restituisce l'elenco aggiornato |
| `POST` | `/v1/agent/turn` | Avvia un turno dell'Agentic Loop (può fermarsi con `status: "approval_required"` per tool rischiosi). Con `continue_run` riprende un lavoro non finito; `decision` (`approved`, `approved_session`, `approved_always`, `denied`) e `comment` rispondono alla sua richiesta di conferma o alla sua domanda (`ask_user`). In `pending_approval`, `remember` dice che cosa coprirebbe `approved_always`; vuoto se va chiesto ogni volta. Con `plan: true` guarda soltanto e risponde con un piano. `follows` è il `run_id` della risposta che precede il messaggio: il lavoro fatto fin lì è ancora noto; `newer` dice quanti messaggi sono arrivati dopo. La risposta porta anche `ttft_ms`, `prefill_ms`, `todo`, `changes`, `changes_id`, `loops` (ripetizioni tagliate), `model_lost` (il motore si è chiuso) e `model_stuck` (il motore è congelato) |
| `POST` | `/v1/agent/resume` | Riprende un turno sospeso dopo decisione utente; l'interfaccia usa `/v1/agent/turn` con `continue_run` |
| `POST` | `/v1/agent/message/{progress_id}` | Consegna un messaggio all'agente mentre lavora: lo legge al passo successivo |
| `GET` | `/v1/agent/unfinished?session_id=` | Lavori non finiti di una chat (fermati, interrotti o in attesa di conferma) |
| `DELETE` | `/v1/agent/unfinished?session_id=` | Scarta i lavori non finiti di una chat; con `forget=true` cancella anche quelli finiti e gli output salvati |
| `GET` | `/v1/agent/progress/{progress_id}` | Testo parziale, passi eseguiti e velocità misurata; che cosa sta facendo (`stage`, `tool`, `target`, `read`; con `tool: "project_check"` controlla gli errori e `target` è `TypeScript` o `Rust`), secondi di silenzio (`quiet`) e ripetizioni tagliate (`loops`). Con `?since=N` anche gli ultimi token con le loro probabilità (`trace`, `traced`) |
| `POST` | `/v1/agent/cancel/{progress_id}` | Interrompe il turno attivo; ciò che è stato fatto resta salvato e si può riprendere |
| `GET` | `/v1/agent/changes/{change_id}?session_id=` | File cambiati da una risposta, con le differenze riga per riga |
| `POST` | `/v1/agent/changes/{change_id}` | Annulla quelle modifiche, o le rimette (`back: true`); `skipped` elenca i file cambiati dopo, lasciati stare |
| `GET` | `/v1/agent/background?session_id=` | Comandi ancora accesi in una chat |
| `DELETE` | `/v1/agent/background/{task_id}?session_id=` | Ferma un comando acceso |
| `GET` | `/v1/mcp/servers` | Strumenti esterni collegati e loro stato (`?connect=true` li avvia) |
| `POST` | `/v1/mcp/servers` | Aggiunge uno strumento esterno da comando, indirizzo o JSON |
| `POST` | `/v1/mcp/servers/{name}` | Accende o spegne uno strumento, o la richiesta di conferma (`enabled`, `ask`) |
| `DELETE` | `/v1/mcp/servers/{name}` | Rimuove uno strumento esterno e le sue chiavi |

**Strumenti dell'agente (45).** I primi sei gruppi e la memoria ci sono in ogni chat con un modello locale; gli altri si accendono da soli quando la richiesta li riguarda.

| Gruppo | Strumenti |
| :--- | :--- |
| File | `list_dir`, `read_file`, `write_file`, `edit_file`, `delete_file`, `restore_file` |
| Persona e guide | `ask_user` (domanda con risposte da scegliere), `use_skill` (apre una guida `SKILL.md` del progetto) |
| Web e PC | `web_search`, `web_fetch` (pagine, PDF, testo; solo indirizzi pubblici), `open_on_pc` (app, siti, cartelle, documenti) |
| Codice | `find_code` (mappa del codice), `grep`, `run_python`, `run_tests`, `git`, `powershell` |
| Lavoro | `todo` (parti del lavoro), `background_task` (legge o ferma un comando avviato con `powershell` e `background: true`) |
| Documenti | `export_pdf`, `export_docx`, `export_xlsx`; `read_file` e `grep` aprono anche PDF, Word, Excel e PowerPoint |
| Strumenti esterni | `mcp__<server>__<strumento>`; se sono molti, `find_tool` li cerca e `use_tool` li usa |
| Memoria | `memory_recall`, `memory_remember` |
| 3D | `blender_scene_info`, `blender_execute`, `bob_spec`, `bob_eval`, `sculta_spec`, `sculta_eval`, `photoreal_3d_build` |
| Browser | `browser_navigate`, `browser_snapshot`, `browser_click`, `browser_type`, `browser_scroll`, `browser_extract`, `browser_screenshot` |
| Desktop | `desktop_list_windows`, `desktop_snapshot`, `desktop_focus_window`, `desktop_click`, `desktop_type`, `desktop_hotkey`, `desktop_screenshot` |

**Da dove legge `read_file`.** Una parte è lunga al massimo 12.000 caratteri.

| Argomenti | Da dove comincia |
| :--- | :--- |
| nessuno | Dall'inizio |
| `line` | Da quella riga (la prima è 1); oltre l'ultima dà un errore con il numero di righe |
| `offset` | Da quel carattere; oltre la fine dà un errore con la lunghezza del file |
| `line` e `offset` uguali | Dalla riga: il modello ha scritto due volte lo stesso numero |
| `line` e `offset` diversi | Dal punto più avanti fra i due |

Se il file continua, la parte finisce con `[altri N caratteri: richiama read_file con offset=M]`; l'ultima parte di un file letto a pezzi finisce con `[fine del file: N caratteri, non c'è altro da leggere]`.

**Controllo del progetto.** Non è uno strumento che il modello può chiamare: parte da solo dopo le modifiche a `.ts`, `.tsx`, `.mts`, `.cts` e `.rs`. Il suo testo si trova in coda a `output` dell'ultimo passo del giro (`CONTROLLO TypeScript: 3 errori in più rispetto a prima delle tue modifiche.` e l'elenco) e il tempo è compreso in `duration_ms` di quel passo. Se alla fine restano errori, `answer` termina con `Attenzione: dopo le modifiche il controllo del progetto trova …`. Nessuna rotta e nessun campo nuovo. Funzionamento in [`ARCHITECTURE.md`](ARCHITECTURE.md#controllo-degli-errori-dopo-ogni-modifica).

### Blender MCP Universale & Headless + Visual Review

| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/blender/status` | Discovery cross-platform Blender locale, stato bridge live MCP (`127.0.0.1:9876`), versione e `Scene.blend` |
| `GET` | `/v1/blender/scene_info` | Estrae inventario oggetti, materiali, luci e camere (bridge live MCP se aperto, altrimenti fallback headless) |
| `POST` | `/v1/blender/execute` | Esegue script Python `bpy` su bridge live MCP o headless con helper `wir_*` e preview PNG |
| `POST` | `/v1/blender/open` | Apre `Scene.blend` nella GUI nativa di Blender iniettando automaticamente il bridge MCP loopback di Prism |

### Sculta 3D Engine (Pure-Rust · 4 rotte)

| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/sculta/status` | Rileva binario `sculta`, versione e percorso `.glb` / preview corrente |
| `GET` | `/v1/sculta/spec` | Restituisce la specifica compatta `Sculta-Pipe` per gli agenti AI |
| `POST` | `/v1/sculta/eval` | Valuta codice `Sculta-Pipe` (`--no-fs`, `--critique`), esporta `.glb` e renderizza preview PNG (`quad/iso/front/top`) |
| `POST` | `/v1/sculta/open` | Apre il file `.glb` generato o lo seleziona in Explorer / Finder |

### Studio 3D Automatizzato (`prism_core/studio3d.py` · 19 rotte · v0.6.0)

Montato su `/v1/studio3d/*` da [`prism_core/routes.py`](../prism_core/routes.py). Le richieste GPU-intensive (`plan`, `run` con `uses_gpu=true`, `render`, `critique`, `apply_patch`) sono coordinate da `memory.rs` con scaricamento automatico del runtime LLM/VLM.

| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/studio3d/status` | Rileva Blender 5.x, bridge `mcp-for-blender` live (`127.0.0.1:9876`), `solidcraft-cli`, hardware/GPU e capability matrix |
| `GET` | `/v1/studio3d/runtimes` | Elenca i pacchetti runtime AI isolati (`mapanything`, `hunyuan3d`, `unirig`, `solidcraft`), stato installazione, licenza e requisiti VRAM/disco |
| `POST` | `/v1/studio3d/runtimes/{pack_id}/install` | Avvia l'installazione isolata `uv` in `app_local_data_dir()/runtimes/studio3d/` previo **Disk-Safety Gate (15 GiB)** e consenso licenza esplicito |
| `GET` | `/v1/studio3d/runtimes/jobs/{job_id}` | Polling avanzamento, fase e log di un job di installazione runtime |
| `POST` | `/v1/studio3d/runtimes/jobs/{job_id}/cancel` | Annulla un'installazione runtime in corso e termina il processo figlio |
| `DELETE` | `/v1/studio3d/runtimes/{pack_id}` | Rimuove il runtime isolato dal disco liberando spazio |
| `GET` | `/v1/studio3d/projects` | Elenca i progetti Studio 3D persistiti (`limit` opzionale, default `20`) |
| `POST` | `/v1/studio3d/plan` | Genera il piano DAG strutturato (stile, modalità Sculpting/Box Modeling/CAD, skill e contesto dalla memoria del progetto) |
| `POST` | `/v1/studio3d/projects/{project_id}/critique` | Esegue il **Vision Critic** multi-vista (limite `MAX_CRITIC_PASSES = 2`) con scaricamento automatico del VLM |
| `POST` | `/v1/studio3d/projects/{project_id}/apply_patch` | Applica una patch correttiva mirata generata dal Vision Critic preservando gli step precedenti |
| `POST` | `/v1/studio3d/cad/build` | Costruzione CAD parametrica pure-Rust con **SolidCraft** a **0 GiB VRAM** (`uses_gpu=false`) + handoff `.glb`/`.step`/`.stl` |
| `POST` | `/v1/studio3d/run` | Avvia la pipeline 3D asincrona (modellazione/sculpting Blender, MapAnything, Hunyuan3D 2-Stage, Auto-Rigging UniRig o fallback Blender 5.3) |
| `GET` | `/v1/studio3d/jobs/{job_id}` | Restituisce stato live, eventi NDJSON, step completati, artefatti `.glb`/`.png` e metriche reali del job |
| `POST` | `/v1/studio3d/jobs/{job_id}/cancel` | Interrompe il job e termina l'intero albero processi (`taskkill /F /T` / `killpg`) liberando la VRAM |
| `POST` | `/v1/studio3d/projects/{project_id}/render` | Avvia il render finale Blender Cycles AgX / EEVEE Next sul master `.blend` del progetto |
| `POST` | `/v1/studio3d/projects/{project_id}/sync_live` | Sincronizza lo stato corrente dalla sessione Blender Live (`mcp-for-blender`) nel workspace del progetto |
| `GET` | `/v1/studio3d/projects/{project_id}/artifact` | Restituisce un artefatto binario del progetto (`?path=steps/...` o `renders/...`) consumato via `core_binary` senza Base64 |
| `POST` | `/v1/studio3d/projects/{project_id}/export` | Esporta l'asset in `.glb`, `.blend`, `.fbx` (rigged), `.step` o `.stl` nel percorso richiesto |
| `POST` | `/v1/studio3d/projects/{project_id}/open` | Apre la scena in Blender o mostra file/cartella in Explorer / Finder |

### Computer Use 2.0 Nativo (`prism_core/computer_use.py` · 11 rotte · 0 MB VRAM · Zero Docker)

Montato su `/v1/computer/*` da [`prism_core/routes.py`](../prism_core/routes.py). Combina **Browser CDP isolato** (WebSocket RFC 6455 pure-Python), **Desktop Accessibility Tree** (Windows UI Automation / macOS AXUIElement), **Set-of-Mark pure-Python** (`computer_use_som.py`), **Focus Lock**, **Kill-Switch** e classificazione a 3 livelli con `never_bypass` su tutte le azioni `HIGH`.

| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/computer/status` | Stato capability (Chrome/Edge CDP, Windows UIA / macOS AX, 0 MB VRAM, policy, cursore, audit count) |
| `GET` | `/v1/computer/policy` | Restituisce la policy persistita (`mode`, `allowed_domains`, `blocked_domains`, `allowed_apps`, `focus_lock_window`, `kill_switch_active`) |
| `POST` | `/v1/computer/policy` | Aggiorna modalità sicurezza (`read_only`/`assisted`/`trusted_session`), allowlist domini/app e Focus Lock |
| `POST` | `/v1/computer/kill_switch` | Congela o riattiva istantaneamente tutte le azioni interattive (`active: true/false`) |
| `POST` | `/v1/computer/browser/start` | Avvia Chrome/Edge in profilo isolato (`prism-browser`) su porta loopback effimera (`headless` o visibile) |
| `POST` | `/v1/computer/browser/stop` | Chiude il browser isolato e termina l'intero albero processi (`taskkill /F /T` / `killpg`) |
| `POST` | `/v1/computer/browser/action` | Esegue `navigate`, `snapshot`, `click`, `type`, `scroll`, `extract`, `screenshot` o `som` con Policy Engine & diff |
| `GET` | `/v1/computer/desktop/windows` | Elenca le finestre desktop visibili (HWND, PID, titolo, processo, bbox, foreground) e posizione cursore |
| `POST` | `/v1/computer/desktop/action` | Esegue `snapshot` UIA/AX, `focus`, `click`, `type`, `hotkey`, `screenshot`, `som`, `set_focus_lock` o `clear_focus_lock` |
| `GET` | `/v1/computer/artifact` | Restituisce screenshot PNG / overlay Set-of-Mark (`?path=...`) tramite `core_binary` |
| `GET` | `/v1/computer/audit` | Restituisce il registro audit redatto (`audit.jsonl`, zero password/segreti) |

### Bob 3D CLI (Tool Agentici · v0.6.0)

[`prism_core/bob_engine.py`](../prism_core/bob_engine.py) è esposto attraverso il registry tool del sidecar (`/v1/tools/execute` e `/v1/agent/turn`) con i due tool `bob_spec` (rischio basso) e `bob_eval` (rischio medio, genera `scene.glb` e preview PNG nel workspace via binario nativo o WSL su Windows).

### Prism Studio 3D (CAD3D / FreeCAD · 9 rotte)

| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/cad3d/status` | Disponibilità di FreeCAD, Blender, kit PBR e dispositivi Cycles rilevati |
| `POST` | `/v1/cad3d/generate` | Genera o corregge uno script FreeCAD con il runtime locale gestito da Tauri. Con scena e revisione esegue la revisione visiva. Con `phase: "look"` genera i parametri dello stile |
| `POST` | `/v1/cad3d/build` | Esegue lo script geometrico, valida il manifest metrico e crea una revisione Blender |
| `POST` | `/v1/cad3d/rerender` | Crea una revisione con le mesh esistenti e aggiorna stile, inquadratura, luce e terreno |
| `GET` | `/v1/cad3d/geometry` | Recupera lo script di una scena preparata dall'agente |
| `GET` | `/v1/cad3d/preview` | Recupera il render principale, le quattro viste o il GLB per WebGL |
| `POST` | `/v1/cad3d/open` | Apre la scena in Blender o la sua cartella |
| `POST` | `/v1/cad3d/export` | Salva il GLB nel percorso scelto dall'utente |
| `POST` | `/v1/cad3d/cancel/{key}` | Annulla l'operazione identificata da `key` e termina l'eventuale processo di rendering o CAD |

Il frontend usa `core_request`. Gli script possono aggiungere solidi a ruoli PBR mediante
`add(role, shape)` con coordinate in metri, asse Z verticale e vista frontale verso −Y.
Con `detail(kind, ...)` il modello può anche indicare iscrizioni, cascate, pini,
lampioni, edifici di contesto e la camera. Il sidecar convalida i parametri e Blender
realizza i dettagli dichiarati. Le scene già salvate possono continuare a usare
il manifest con le sole parti CAD.
Con il profilo `architectural-facade` il modello locale restituisce un piano metrico JSON
e Prism lo valida prima di assemblare il B-Rep. In Chat e Benchmark 3D il flusso è
selezionabile come **Facciata architettonica da riferimento**. Il critic rivede lo stesso
piano. Il piano scelto si può ispezionare nello script FreeCAD della scena.
La geometria e le revisioni sono salvate in `cad3d` nella directory dati applicativa.
Ogni revisione completata include `hero.png`, `quad_views.png`, `scene_photoreal.blend`
con texture incorporate e `preview_pbr.glb`. Il tool agente `photoreal_3d_build`
prepara la geometria. Il pannello Chat avvia Blender dopo lo scaricamento del modello.

`build` e `rerender` accettano `style` (`cycles`, `animation`, `anime`, `low-poly`),
`frame` (`landscape`, `portrait`, `square`) e un oggetto facoltativo `direction` con
`warmth`, `saturation`, `contrast`, `wetness` ed `exposure` restituiti dalla fase `look`.
Le richieste precedenti usano per default Cycles e formato orizzontale.

Il sidecar cerca FreeCAD e il kit nelle risorse e nei tool locali di Prism, oppure
nelle installazioni rilevate. Impostare `PRISM_FREECAD_BIN`, `PRISM_BLENDER`
o `PRISM_CINEMATIC_KIT` per usare le rispettive copie locali.

### Skill del progetto (2 rotte)

Prism scopre i file `SKILL.md` del workspace e importa le guide da un URL GitHub indicato in chat.

| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `POST` | `/v1/skills/workspace` | Elenca le guide `SKILL.md` del progetto con la loro descrizione; `matched` indica quelle nominate nel messaggio |
| `POST` | `/v1/skills/import` | Importa guide da un repo GitHub pubblico nel workspace indicato |

### Cloud DPAPI Vault & Modelli di Frontiera (7 rotte)

| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/cloud/status` | Stato configurazione provider cloud (Anthropic, OpenAI, DeepSeek, Gemini, OpenRouter, Groq) e catalogo modelli configurati (senza mai esporre le chiavi in chiaro) |
| `POST` | `/v1/cloud/key` | Cifra e salva la chiave API del provider tramite **Windows DPAPI** |
| `DELETE` | `/v1/cloud/key/{provider}` | Rimuove la chiave cifrata del provider dal vault locale |
| `POST` | `/v1/cloud/test/{provider}` | Verifica la validità della chiave e connettività del provider |
| `POST` | `/v1/cloud/models/custom` | Registra un ID modello cloud personalizzato (`provider`, `model_id`, `label`, `vision`) nel catalogo locale |
| `DELETE` | `/v1/cloud/models/custom/{provider}/{model_id}` | Rimuove un modello cloud personalizzato |
| `POST` | `/v1/cloud/chat` | Inoltra una richiesta chat al provider cloud configurato (`0 VRAM`, compatibile con Anthropic `tool_result` paralleli, OpenAI `GPT-5`/`o4-mini` e DeepSeek R1 `reasoning_content`) |

### Unified Benchmark Suite v3.0 "Frontier-Hard" & Laboratorio 3D (19 rotte)

| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/bench/overview` | Elenco pilastri, pacchetti, configurazione canonica bloccata (`32K`, `T=0`, `Seed 42`), 32 task v3.0 Hard (`suite_version: "3.0.0"`), stato motori (Blender, Three.js, Chrome CDP, Node, GPU) e modelli cloud configurati |
| `GET` | `/v1/bench/sessions` | Storico pulito delle scansioni per modello (`include_comparisons=false` di default) con `profile_id` (`full_v3`, `full`, `standard`, `quick`, `3d_only`, `custom`) |
| `GET` | `/v1/bench/global` | **Classifica Automatica Unificata** (`global:<profile>`) di tutti i modelli testati per profilo (`auto` privilegia `full_v3` > `full` v2 > altri, mantenendo `Archivio v2` isolato) |
| `POST` | `/v1/bench/sessions` | Crea una nuova sessione di benchmark persistita in SQLite |
| `GET` | `/v1/bench/sessions/{session_id}` | Report completo (supporta sia `bench_*` sia virtuali `global:<profile>`) |
| `POST` | `/v1/bench/sessions/{session_id}/execute` | Esegue un singolo task deterministico sul modello locale/cloud e aggiorna matrice + artefatti |
| `POST` | `/v1/bench/sessions/{session_id}/vote` | Salva/aggiorna il voto visivo umano (1–5 stelle) combinato allo score automatico |
| `POST` | `/v1/bench/sessions/{session_id}/status` | Aggiorna stato sessione (`paused`, `stopped`, `completed`) o titolo |
| `DELETE` | `/v1/bench/sessions/{session_id}` | Elimina una sessione di benchmark e i relativi artefatti |
| `POST` | `/v1/bench/compare` | Crea una sessione di confronto multi-sessione personalizzata |
| `GET` | `/v1/bench/sessions/{session_id}/duel` | Duello statistico 1v1 (delta pilastri, vittorie/pareggi, Sign-test p-value, task divergenti) |
| `GET` | `/v1/bench/sessions/{session_id}/quants` | Laboratorio Quantizzazioni (Bootstrap 95% IC, McNemar + correzione Holm-Bonferroni, verdetto perdita/rumore) |
| `GET` | `/v1/bench/sessions/{session_id}/artifact` | Restituisce artefatti ricchi (render 3-viste Blender, bundle JSON Three.js, overlay UI Grounding, timeline agente) |
| `POST` | `/v1/bench/sessions/{session_id}/open_blender` | Apre il file `.blend` generato dal modello nella GUI nativa di Blender |
| `GET` | `/v1/bench/sessions/{session_id}/export` | Genera il report esportabile in `html`, `md`, `csv` o `json` |
| `POST` | `/v1/bench/sessions/{session_id}/export_save` | Salva nativamente il report su disco (percorso scelto dal dialogo Windows o `Downloads/Kikkoderiso-Benchmarks`) |
| `POST` | `/v1/bench/save_text` | Salva nativamente file testuali/HTML (es. scena Three.js standalone interattiva) |
| `POST` | `/v1/bench/open_file` | Apre un file salvato con l'app predefinita di sistema o lo seleziona in Explorer (`reveal=true`) |
| `POST` | `/v1/bench/visual3d` | **Laboratorio 3D:** genera, verifica in sandbox Three.js e serializza una scena WebGL 3D (da Master Prompt o da `reference_image` multimodale per modelli con visione), su runtime locale o API di frontiera |

---

## 3. Comandi IPC Rust / Tauri (41 comandi)

Registrati in [`desktop/src-tauri/src/main.rs`](../desktop/src-tauri/src/main.rs):

| Gruppo | Comandi |
| :--- | :--- |
| **App UI** | `app_set_zoom`, `app_take_bench_autorun`, `app_notify` (avviso di sistema, solo se la finestra non è in primo piano) |
| **Chat & Runtime Locale** | `chat_catalog`, `chat_list_drafts`, `chat_send`, `chat_stop`, `chat_unload`, `chat_runtime_status`, `chat_ensure_runtime`, `chat_set_idle_unload`, `chat_summarize`, `chat_external_models` |
| **Cronologia chat** | `chats_load`, `chats_save`, `chats_keep_old` (mette da parte il vecchio archivio illeggibile) |
| **Allegati Universali** | `chat_extract_attachment` (PDF, DOCX, XLSX, PPTX, ODT, EPUB, ZIP, RTF, testo, binari) |
| **Computer Use Locale & 2.0** | `computer_execute` (`open_app`, `open_url`, `search_web`, `open_path`, `run_command`), `computer_list_windows`, `computer_cursor_pos` |
| **Toolkit Progetto** | `project_snapshot`, `project_workspace`, `project_read`, `project_write`, `project_attach` (copia un allegato in `allegati/`), `project_export_pdf`, `project_open_file`, `project_reveal_in_explorer`, `project_run_python` |
| **GitHub CLI** | `github_login`, `github_cancel_login`, `github_repositories` |
| **Blender MCP Live** | `blender_scene`, `blender_execute` |
| **Memory Engine & Core Proxy** | `memory_status`, `memory_ingest`, `memory_retrieve`, `memory_graph_state`, `memory_reflect`, `core_request`, `core_binary` |
