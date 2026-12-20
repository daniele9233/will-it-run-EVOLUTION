# Riferimento API — Sidecar HTTP (`/v1/*`) & Comandi IPC Tauri

Tutte le rotte del sidecar Python sono esposte esclusivamente su `127.0.0.1:<ephemeral_port>` e protette da `Authorization: Bearer <ephemeral_token>` (eccetto `GET /health`). Il frontend React **non** accede mai direttamente al token: tutte le chiamate passano attraverso il comando Rust `core_request` o i wrapper tipizzati `memory_*`.

---

## 1. Endpoint HTTP Sidecar — Memory Engine (12 rotte)

Definiti in [`memory_engine/server.py`](../memory_engine/server.py):

| Metodo | Endpoint | Auth | Descrizione |
| :--- | :--- | :---: | :--- |
| `GET` | `/health` | No | Stato readiness sidecar, versioni engine, stato modelli ONNX |
| `GET` | `/v1/memory/sessions` | Bearer | Elenco sessioni/progetti presenti nello store SQLite |
| `POST` | `/v1/memory/llm_runtime` | Bearer | Registra endpoint/stato `llm_busy` del runtime locale per Idle Reflection |
| `POST` | `/v1/memory/reflect` | Bearer | Trigger esplicito (o idle) della riflessione asincrona sul turno corrente |
| `POST` | `/v1/memory/ingest` | Bearer | Ingestione turno (`turn_id`, `role`, `content`, `scope_id`, `metadata`) |
| `POST` | `/v1/memory/retrieve` | Bearer | Retrieval memoria entro `token_budget` con metadata spiegabili e `GraphActivationEvent` |
| `POST` | `/v1/memory/assemble` | Bearer | Assemblaggio prompt KV-Cache-safe (Block 0..3 + Window-Echo Dedup) |
| `POST` | `/v1/memory/hot_swap` | Bearer | Cambio a caldo tra `system_a`, `system_b`, `system_c`, `hybrid_bc` con backfill |
| `POST` | `/v1/memory/consolidate` | Bearer | Consolidamento manuale (dedup, superseding, WAL checkpoint) |
| `GET` | `/v1/memory/inspect` | Bearer | Ispezione completa `ACTIVE_TASK_STATE`, conteggi e metriche per UI `Memoria` |
| `GET` | `/v1/memory/graph` | Bearer | Snapshot nodi/archi del grafo Graphify (incluso stato `active` / `superseded`) |
| `POST` | `/v1/memory/graph/mutate` | Bearer | Mutazione bidirezionale del grafo dalla UI (aggiungi/modifica/depreca nodi o archi) |

---

## 2. Endpoint HTTP Sidecar — Prism Core & Benchmark Suite (53 rotte)

Definiti in [`prism_core/routes.py`](../prism_core/routes.py):

### Hardware & Benchmark Reali
| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/hardware/profile` | Profilo hardware completo (GPU, VRAM, CPU, RAM, volumi disco, piattaforma) |
| `GET` | `/v1/hardware/live` | Telemetria istantanea (carico GPU/CPU, VRAM, temperatura, Watt, NVMe, `spill_mib`) |
| `POST` | `/v1/hardware/recommend` | **Silicon Scan Advisor**: raccomanda modelli, quantizzazioni ed engine ottimali per l'hardware reale |
| `GET` | `/v1/benchmarks/measured` | Restituisce tutte le misure reali `tok/s` persistite in SQLite `model_benchmarks` |
| `POST` | `/v1/benchmarks/record` | Persiste una misura reale `tok/s` (da decode live chat o benchmark) |
| `POST` | `/v1/benchmarks/run` | Esegue un benchmark reale su runtime locale e registra i risultati |

### Modelli, Fit Engine & Hugging Face Explorer
| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `POST` | `/v1/models/fit` | Calcola verdetto compatibilità (`EXCELLENT` / `GOOD` / `TIGHT` / `TOO_LARGE`), VRAM stimata e fit MoE |
| `GET` | `/v1/models/search` | Ricerca live modelli GGUF su Hugging Face con filtro architettura/quantizzazione |
| `GET` | `/v1/models/files` | Lista file `.gguf` scaricabili di un repository Hugging Face con dimensioni e stime |
| `GET` | `/v1/models/qwen4_fast` | Rileva disponibilità e percorso del runtime locale `qwen4_fast` |

### Download Manager & Disk-Safety Gate
| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/downloads` | Elenco download attivi, in pausa, completati o falliti con velocità e progresso |
| `POST` | `/v1/downloads/plan` | Verifica preventiva spazio disco contro il **Disk-Safety Gate (15 GiB minimi liberi)** |
| `POST` | `/v1/downloads` | Avvia un nuovo download resumable verificato nella libreria locale di Prism |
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
| `GET` | `/v1/tools/schemas` | Schema JSON dei tool confinati al workspace e relativo livello di rischio |
| `POST` | `/v1/tools/execute` | Esecuzione diretta di un singolo tool confinato al workspace |
| `POST` | `/v1/agent/turn` | Avvia un turno dell'Agentic Loop (può fermarsi su `awaiting_approval` per tool rischiosi) |
| `POST` | `/v1/agent/resume` | Riprende un turno sospeso dopo decisione utente (`approved: true/false`) |
| `GET` | `/v1/agent/progress/{progress_id}` | Testo parziale, passi eseguiti e velocità misurata |
| `POST` | `/v1/agent/cancel/{progress_id}` | Interrompe il turno attivo prima del successivo passo agente |

### Headless Blender + Visual Review
| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/blender/status` | Rileva installazione Blender locale, versione e percorso `Scene.blend` |
| `GET` | `/v1/blender/scene_info` | Estrae inventario oggetti, materiali, luci e camere della scena |
| `POST` | `/v1/blender/execute` | Esegue script Python `bpy` headless con helper `wir_*` e genera preview PNG |
| `POST` | `/v1/blender/open` | Apre `Scene.blend` nella GUI nativa di Blender |

### Sculta 3D Engine (Pure-Rust · 4 rotte)
| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/sculta/status` | Rileva binario `sculta`, versione e percorso `.glb` / preview corrente |
| `GET` | `/v1/sculta/spec` | Restituisce la specifica compatta `Sculta-Pipe` per gli agenti AI |
| `POST` | `/v1/sculta/eval` | Valuta codice `Sculta-Pipe` (`--no-fs`, `--critique`), esporta `.glb` e renderizza preview PNG (`quad/iso/front/top`) |
| `POST` | `/v1/sculta/open` | Apre il file `.glb` generato o lo seleziona in Explorer / Finder |

### Studio 3D Automatizzato (`/v1/studio3d/*` · v0.6.0)

Definiti in [`prism_core/studio3d.py`](../prism_core/studio3d.py) e montati da [`prism_core/routes.py`](../prism_core/routes.py):

| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/studio3d/status` | Rileva Blender 5.x, bridge `mcp-for-blender` live, `solidcraft-cli`, GPU e stato runtime isolati |
| `GET` / `POST` | `/v1/studio3d/projects` | Elenca o crea un progetto 3D con workspace atomico su `app_local_data_dir()/studio3d/projects/<id>` |
| `GET` / `DELETE` | `/v1/studio3d/projects/{id}` | Recupera stato, artefatti, rig, animazioni e log del progetto, oppure lo elimina |
| `POST` | `/v1/studio3d/plan` / `/v1/studio3d/run` | Pianifica o esegue la pipeline 3D selezionata (Sculpting, Box Modeling, CAD SolidCraft 0-VRAM, Neurale, Auto-Rigging) |
| `POST` | `/v1/studio3d/cad/build` | Costruzione parametrica SolidCraft a 0 GiB VRAM con handoff `.glb` / `.step` / `.stl` |
| `POST` | `/v1/studio3d/projects/{id}/render` | Esegue render Cycles/EEVEE e produce anteprima finale + multi-vista |
| `POST` | `/v1/studio3d/projects/{id}/rig` | Esegue Auto-Rigging (UniRig o fallback Blender 5.3) con export `rigged.fbx` e clip NLA |
| `POST` | `/v1/studio3d/projects/{id}/critique` & `.../apply_patch` | Vision Critic multi-vista (`MAX_CRITIC_PASSES = 2`) con scaricamento automatico del VLM e patch mirata |
| `GET` | `/v1/studio3d/projects/{id}/artifact/{kind}` | Restituisce artefatti binari (`.glb`, `.png`) tramite `core_binary` senza codifica Base64 |
| `POST` | `/v1/studio3d/projects/{id}/export` & `.../open` | Esporta o apre `.glb`, `.blend`, `.fbx`, `.step`, `.stl` |
| `GET` / `POST` | `/v1/studio3d/runtimes/*` | Stato, installazione isolata `uv` (con Disk-Safety Gate 15 GiB e consenso licenza) e rimozione dei runtime AI 3D |

### Model Auto-Tune & Bob 3D (v0.6.0)

| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` / `POST` | `/v1/autotune/*` | Esegue prove reali hardware (GPU layers, KV-cache, Flash Attention, draft DFlash) e persiste il profilo ottimale |
| `GET` / `POST` | `/v1/bob/*` | Specifica e valutazione script `Bob` 3D tramite sidecar autenticato |

### Prism Studio 3D (CAD3D · v0.5.1)

| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/cad3d/status` | Disponibilità di FreeCAD, Blender, kit PBR e dispositivi Cycles rilevati |
| `POST` | `/v1/cad3d/generate` | Genera o corregge uno script FreeCAD con il runtime locale gestito da Tauri. Con scena e revisione esegue la revisione visiva. Con `phase: "look"` genera i parametri dello stile |
| `POST` | `/v1/cad3d/build` | Esegue lo script geometrico, valida il manifest metrico e crea una revisione Blender |
| `POST` | `/v1/cad3d/rerender` | Crea una revisione con le mesh esistenti e aggiorna stile, inquadratura, luce e terreno |
| `GET` | `/v1/cad3d/geometry` | Recupera lo script di una scena preparata dall'agente |
| `GET` | `/v1/cad3d/preview` | Recupera il render principale, le quattro viste o il GLB per WebGL |
| `POST` | `/v1/cad3d/open` / `/v1/cad3d/export` | Apre la scena o la cartella e salva il GLB nel percorso scelto dall'utente |
| `POST` | `/v1/cad3d/cancel/{operation}` | Annulla l'operazione e termina l'eventuale processo di rendering o CAD |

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

- **Skill del progetto:** Prism scopre i file `SKILL.md` del workspace e importa le guide da un URL GitHub indicato in chat.
| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `POST` | `/v1/skills/workspace` | Scopre file `SKILL.md` e istruzioni locali dentro la cartella progetto |
| `POST` | `/v1/skills/import` | Importa guide da un repo GitHub pubblico nel workspace indicato |

### Cloud DPAPI Vault
| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/cloud/status` | Stato configurazione provider cloud (senza mai esporre le chiavi in chiaro) |
| `POST` | `/v1/cloud/key` | Cifra e salva la chiave API del provider tramite **Windows DPAPI** |
| `DELETE` | `/v1/cloud/key/{provider}` | Rimuove la chiave cifrata del provider dal vault locale |
| `POST` | `/v1/cloud/test/{provider}` | Verifica la validità della chiave e connettività del provider |
| `POST` | `/v1/cloud/chat` | Inoltra una richiesta chat al provider cloud configurato (`0 VRAM`) |

### Unified Monster Benchmark Suite (18 rotte)
| Metodo | Endpoint | Descrizione |
| :--- | :--- | :--- |
| `GET` | `/v1/bench/overview` | Elenco pilastri, pacchetti, 26 task con seed, stato motori (Blender, Three.js, Node, GPU) e modelli cloud |
| `GET` | `/v1/bench/sessions` | Storico pulito delle scansioni per modello (`include_comparisons=false` di default) |
| `GET` | `/v1/bench/global` | **Classifica Automatica Unificata** (`global:<profile>`) di tutti i modelli testati per profilo (`auto`, `quick`, `standard`, `full`, `3d_only`) |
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

---

## 3. Comandi IPC Rust / Tauri (35 comandi)

Registrati in [`desktop/src-tauri/src/main.rs`](../desktop/src-tauri/src/main.rs):

| Gruppo | Comandi |
| :--- | :--- |
| **App UI** | `app_set_zoom`, `app_take_bench_autorun` |
| **Chat & Runtime Locale** | `chat_catalog`, `chat_send`, `chat_stop`, `chat_unload`, `chat_runtime_status`, `chat_ensure_runtime`, `chat_set_idle_unload`, `chat_summarize`, `chat_external_models` |
| **Allegati Universali** | `chat_extract_attachment` (PDF, DOCX, XLSX, PPTX, ODT, EPUB, ZIP, RTF, testo, binari) |
| **Computer Use Locale** | `computer_execute` (`open_app`, `open_url`, `search_web`, `open_path`, `run_command`) |
| **Toolkit Progetto** | `project_snapshot`, `project_read`, `project_write`, `project_export_pdf`, `project_open_file`, `project_reveal_in_explorer`, `project_run_python` |
| **GitHub CLI** | `github_login`, `github_cancel_login`, `github_repositories` |
| **Blender MCP Live** | `blender_scene`, `blender_execute` |
| **Memory Engine & Core Proxy** | `memory_status`, `memory_ingest`, `memory_retrieve`, `memory_hot_swap`, `memory_consolidate`, `memory_inspect`, `memory_graph_state`, `memory_graph_mutate`, `memory_reflect`, `core_request`, `core_binary` |
