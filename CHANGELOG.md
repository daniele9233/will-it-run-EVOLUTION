# Changelog

## In lavorazione

- **Una sola memoria, automatica.** Niente più scelta del motore, budget, strategia o note da gestire: Prism ricorda da solo le cose importanti di ogni progetto e le usa quando servono. La pagina **Memoria** elenca con parole normali che cosa ricorda e ha un solo comando, **Elimina memoria**, che cancella davvero quel progetto (anche dal disco) e lascia le chat. Tolti gli endpoint e i comandi per cambiare motore o modificare il grafo a mano.
- **Mappa del codice (`prism_core/code_map.py`).** Prism conosce file, funzioni e chi le usa; l'agente la interroga con `find_code` e il **Grafo** mostra il progetto vero invece di dati dimostrativi. Su 12 domande su Prism, con Qwen4-35B-A3B, ragionamento spento e un limite di 25 passi: 11 risposte giuste con la mappa, 6 senza, nello stesso tempo e leggendo il 36% di testo in meno (una sola prova per domanda).
- **Niente funzioni indovinate dal nome dei file (`file_claims.py`).** Se la risposta descrive codice che nessuno ha aperto, Prism mette davanti al modello ciò che quei file definiscono davvero e fa riscrivere la risposta.
- **Memoria più pulita.** Un messaggio salvato due volte resta uno solo, le spiegazioni del modello non riempiono più il grafo di pezzi di frase, e date, preferenze e scelte dette in modo normale ("la consegna è il 15 gennaio") compaiono fra le cose ricordate. Al riavvio la chat ritrova subito la memoria del suo progetto.
- **Si può cambiare idea con parole proprie.** "Abbiamo deciso di passare da PostgreSQL a MySQL", "meglio MySQL invece di PostgreSQL" o "porta aggiornata a 8443" sostituiscono davvero la scelta vecchia, anche dentro le regole già salvate. Per date e importi il modello sa quale frase è la più recente. Domande, ipotesi e frasi come "non usare MySQL" non cambiano nulla, e il modello non può annullare una scelta della persona.
- **Rimosso Goldfish EGM**, con le rotte `/v1/egm/*` e il suo pannello.
- **Installer Windows** per utente (`installer/build_windows.py`), con Python, librerie e `llama-server` per NVIDIA, AMD, Intel Arc e solo processore già dentro: su un altro PC resta da scaricare solo un modello.
- **Lavori lunghi senza perdere il filo (`agent.py`).** Quando il contesto sta per riempirsi l'agente riassume la parte vecchia e continua, tenendo parola per parola la richiesta. Le risposte tagliate vengono continuate invece di passare per finite; se non si riesce, Prism lo dice e «continua» riprende da lì. I turni lunghi non vengono più interrotti.
- **Documenti Word e PDF nativi (`documents.py`, `docx_export.py`, `pdf_export.py`).** Copertina, indice cliccabile, numeri di pagina e tabelle intere. Un documento lungo si scrive a pezzi (`append`) e conserva il nome richiesto.
- **Niente file letti per finta (`file_claims.py`).** Se la risposta dice di aver letto un file mai aperto, il modello viene rimandato a leggerlo; se insiste, la risposta porta un avviso.
- **Meno conferme, più rimedi (`file_copies.py`).** Le modifiche ai file del progetto procedono da sole perché prima se ne salva una copia ripristinabile. Una sola conferma per sito in ogni richiesta; eliminazioni, credenziali, PowerShell e azioni critiche chiedono sempre.
- **Browser affidabile (`computer_use.py`).** Parte da frasi normali come "vai sul browser e cerca". Riferimenti stabili ai controlli, moduli con suggerimenti, calendari, finestre di dialogo, avvisi dei cookie e risultati in ritardo.
- **Studio 3D.** Video di anteprima con camera animata, storyboard e controllo delle collisioni (`studio3d_previs.py`); correzione automatica degli script scritti per versioni vecchie di Blender; la parte visiva del modello si carica anche per le immagini del progetto.
- **Correzioni alla documentazione.** Comandi IPC (36, non 40), prove del benchmark (32, non 26), nomi veri degli strumenti dell'agente, misure della memoria rifatte, spiegato che cosa serve all'exe pubblicato.

Verifiche: 547 test Python, 66 Vitest e 13 Rust superati; TypeScript ed ESLint senza errori.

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
