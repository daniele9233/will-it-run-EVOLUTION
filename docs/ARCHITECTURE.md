# Architettura Tecnica — kikkoderiso (`will-it-run-EVOLUTION`)

Questo documento descrive l'architettura interna, i confini di sicurezza, la gestione della VRAM e la mappa completa dei moduli di **kikkoderiso**.

---

## 1. Topologia a 3 Livelli

L'applicazione desktop usa un'architettura rigorosamente separata in 3 processi/strati che comunicano esclusivamente su IPC nativo o loopback autenticato:

1. **Livello Presentazione (`desktop/src/`) — React 19 + TypeScript 6 + Vite 8 + Three.js + XYFlow**
   - Interfaccia terminale unificata (14 sezioni con **Benchmark** unificato + schermata iniziale `Boot.tsx`).
   - Nessun accesso diretto al filesystem, ai token del sidecar o ai processi locali: ogni operazione privilegiata passa tramite `invoke()` verso Rust/Tauri.
   - Supporta sia la modalità desktop nativa (`nativeChat === true`) sia la preview statica sandboxed.
2. **Livello Host Nativo (`desktop/src-tauri/src/`) — Rust + Tauri 2**
   - Gestisce il ciclo di vita completo dei runtime di inferenza locali (`llama-server`, `Strata`, `qwen4_fast`), con chiusura pulita dell'intero albero processi all'uscita (`RunEvent::Exit`), al cambio modello e allo `Scarica VRAM`.
   - Avvia e supervisiona il sidecar Python su porta effimera `127.0.0.1` serializzato tramite `start_lock` async (prevenzione cold-start race su chiamate parallele) generando un **Bearer Token casuale per avvio** tenuto solo in memoria Rust.
   - Espone **35 comandi IPC** (chat streaming SSE + `top_logprobs`, estrazione allegati universali, Computer Use, generatore PDF 1.4 nativo, GitHub CLI, Blender MCP, proxy autenticato `core_request`, `app_take_bench_autorun` e bridge `memory_*`).
3. **Livello Sidecar Unico (`memory_engine/server.py` + `prism_core/routes.py`) — Python FastAPI + SQLite WAL**
   - Un unico demone HTTP loopback (`127.0.0.1:<ephemeral_port>`) protetto da `Authorization: Bearer <token>` su tutte le 64 rotte operative (solo `/health` è non autenticata per il readiness probe di Rust).
   - Ospita sia il motore di memoria persistente multi-architettura (`memory_engine/`) sia tutti i sottosistemi `prism_core/` (Hardware, **Unified Monster Benchmark Suite**, Fit Engine, HF Explorer, Download Manager, Smart VRAM Gateway, Agent Loop, Tools, Blender Headless, Workspace Skills, Cloud DPAPI Vault).

---

## Percorsi aggiunti nella v0.6.0

| Flusso | Componenti |
| --- | --- |
| Studio 3D & Viewport binario | `Studio3DWorkspace.tsx`, `PrismStudioViewport.tsx`, `lib/studio3d.ts` e `RightPanel.tsx` (`Regia 3D`). Il comando IPC `core_binary` (`memory.rs`) trasferisce `.glb` e `.png` come `ArrayBuffer` grezzo senza Base64 e coordina lo scaricamento LLM/VLM prima di operazioni GPU. |
| Orchestratore Studio 3D & CAD 0-VRAM | `prism_core/studio3d.py` (Live `mcp-for-blender` + Headless Blender 5.3 con validatore AST, GPU Lease, Vision Critic max 2 passaggi, bridge `Sistema D+`) e `prism_core/solidcraft_engine.py` (`solidcraft-cli` pure-Rust a 0 VRAM). |
| Runtime AI 3D isolati & Rigging | `prism_core/studio3d_runtimes.py` (`uv` isolato + Disk-Safety Gate 15 GiB + gate licenze), `prism_core/neural_3d.py` (`MapAnything` Apache-2.0 + `Hunyuan3D-2.1` 2-Stage), `prism_core/rigging_3d.py` (`UniRig` + fallback Auto-Rigging Blender 5.3 con `rigged.fbx` e NLA) e worker dedicati in `prism_core/workers/`. |
| Model Auto-Tune & Bob 3D | `prism_core/autotune.py` (profili ottimali salvati in `model_autotune_profiles`) e `prism_core/bob_engine.py` (esecuzione CLI Bob tramite sidecar). |

I dettagli operativi sono nelle [note della v0.6.0](RELEASE_v0.6.0.md) e in [`STUDIO3D_SKILL.md`](../STUDIO3D_SKILL.md).

## Percorsi aggiunti nella v0.5.1

| Flusso | Componenti |
| --- | --- |
| Chat Muse | `chat/catalog.rs` abbina il GGUF principale al draft per nome. `chat/runtime.rs` configura DFlash sul testo e il caricamento del proiettore per la visione. La chiave del runtime distingue modello, contesto e configurazione visiva. |
| Chat con workspace | `LocalChat.tsx` inoltra il turno e gli allegati tramite `core_request`. `agent.py` usa il runtime locale per gli strumenti. `agent_stream.py` conserva delta e aggiornamenti durante l'elaborazione. |
| Skill GitHub | `workspace_skills.py` importa le skill nel workspace. Il prompt carica le istruzioni compatibili con il progetto selezionato. |
| Studio 3D | `cad3d.py` orchestra i job. `facade_plan.py` convalida i piani parametrici. `freecad_engine.py` controlla la geometria B-Rep e `photoreal_stage.py` coordina il render. |

I dettagli operativi sono nelle [note della v0.5.1](RELEASE_v0.5.1.md).

## 2. Modello di Sicurezza & Confini di Isolamento

| Confine | Meccanismo implementato |
| :--- | :--- |
| **Autenticazione Sidecar** | Token casuale per sessione passato via variabile d'ambiente da Rust al processo Python; mai esposto a JavaScript (`core_request` in `memory.rs` inietta l'header lato Rust). |
| **CSP WebView** | `default-src 'none'; script-src 'self'; connect-src ipc: http://ipc.localhost; base-uri 'none'; form-action 'none'` in `desktop/src-tauri/tauri.conf.json`. |
| **Workspace Confinement** | Tutti i tool agentici (`read_file`, `write_file`, `list_files`, `search_code`, `run_tests`, `run_shell`) risolvono i path con `resolve()` verificando che restino confinati dentro la root del progetto selezionato. |
| **Approval Gate Agentico** | I tool sono classificati per rischio (`read` vs `write` / `exec`). Le azioni di scrittura file o esecuzione comandi sospendono il loop (`status: "awaiting_approval"`) fino a conferma esplicita dell'utente. |
| **Segreti Cloud** | Le API key cloud sono cifrate su disco con **Windows DPAPI** (`CryptProtectData`, scope utente corrente) in `prism_core/cloud.py` e mai restituite in chiaro al frontend. |
| **GitHub Auth** | Delegato a `gh` CLI (`github.rs`); Prism non legge né memorizza token GitHub. |
| **Disk-Safety Gate** | `prism_core/downloads.py` blocca qualsiasi download che lascerebbe meno di **15 GiB** liberi sul disco di destinazione. |

---

## 3. Gestione Runtime, Contesto 128K e Igiene VRAM

### Runtime Gestiti Nativamente (Zero LM Studio)
- **Catalogo locale (`desktop/src-tauri/src/chat/catalog.rs`):** scansiona ricorsivamente la libreria modelli (escludendo proiettori `mmproj`, draft model e shard successivi al primo), rileva automaticamente supporto visione, architettura, numero di layer e runtime ottimale.
- **Runtime diretti supportati:**
  - `llama-server` (`llama.cpp`) con `--fit on --fit-ctx 8192`, KV-cache `q8_0`, contesto selezionabile `8K / 16K / 32K / 64K / 128K` e supporto `top_logprobs` per guidare in diretta `Backbone 3D` e `Token Lab`.
  - **Strata Engine** (`Qwen4-35B-A3B-PLE`) e **`qwen4_fast` CUDA** (`Qwen4-35B-A3B-ngram`) avviati on-demand e terminati in modo pulito (`taskkill /F /T` su Windows) allo scaricamento.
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
  - `Memoria` → **Sinapsi D+** (vuoto/statico se `nodes === 0`, anima il grafo multi-ramo reale quando esistono nodi/archi).
  - `Chat` → **Telemetria** (segnale token live, contesto e controllo VRAM).
- **Internazionalizzazione (`desktop/src/locales/`):** sorgente unica in `it.txt` compilata in `it.ts` tramite `python -X utf8 scripts/build_locale.py` con test automatico anti-regressione (`i18n.test.ts`).

---

## 5. Strategia Cross-Platform (Windows + macOS Apple Silicon)

| Sottosistema | Windows x64 (Implementato) | macOS Apple Silicon (Astrazione pronta) |
| :--- | :--- | :--- |
| **Directory dati** | `%LOCALAPPDATA%\com.kikkoderiso.prism` | `~/Library/Application Support/com.kikkoderiso.prism` |
| **Telemetria GPU** | `nvidia-smi` + WMI/PDH spill probe | `system_profiler` / Unified Memory (`sysctl hw.memsize`) |
| **Runtime Nativo** | `llama-server.exe` (CUDA/Vulkan), `Strata`, `qwen4_fast` | `llama-server` (Metal), `MLX` |
| **Key Vault Cloud** | Windows DPAPI (`CryptProtectData`) | macOS Keychain (`security` / `Security.framework`) |
| **Shell Agent** | PowerShell | `zsh` |
| **Reveal File** | `explorer.exe /select` | `open -R` |

---

## 6. Mappa Completa del Repository

```text
will-it-run-EVOLUTION/
├── README.md                              # Panoramica completa, metriche e quickstart
├── AGENTS.md                              # Invarianti architetturali e regole del progetto
├── CHAT_ARCHITECTURE.md                   # Note sul contratto Chat/Runtime
├── PRISM_HANDOFF.md                       # Registro verifiche live su RTX 4080 SUPER
├── benchmark_memory.py                    # Benchmark comparativo 65 turni (A vs B vs C vs D+)
├── benchmark_ultra_long.py                # Stress-test contesti ultra-lunghi (Blender + Codebase)
├── stress_suite_d_plus.py                 # 6 Torture Suite estreme Sistema D+ (fino a 157K token)
├── scripts/
│   └── build_locale.py                    # Compilatore e validatore i18n (it.txt -> it.ts)
├── docs/
│   ├── ARCHITECTURE.md                    # Questo documento
│   ├── MEMORY_ENGINE.md                   # Deep-dive Sistema A / B / C / D+ e KV-Cache
│   └── API_REFERENCE.md                   # Riferimento completo 65 rotte HTTP + 35 comandi IPC
├── memory_engine/                         # Motore di memoria persistente multi-architettura
│   ├── types.py                           # Modelli Pydantic v2 (ActiveTaskState, Bundle, GraphEvent)
│   ├── storage.py                         # SQLite WAL + FTS5 + Vector BLOBs + Grafo bi-temporale
│   ├── token_budget.py                    # TokenCounter, BudgetManager, KV-Cache PromptAssembler
│   ├── embeddings.py                      # Embedder locale deterministico + intent temporale IT/EN
│   ├── neural.py                          # E5-small INT8 ONNX + Jina Reranker v2 INT8 (0 MB VRAM)
│   ├── extractor.py                       # Estrattore Dual-Path IT/EN + parser JSON resiliente
│   ├── task_state.py                      # Gestione canonica ACTIVE_TASK_STATE + stale stripping
│   ├── reflection.py                      # Worker asincrono Idle LLM Reflection
│   ├── base.py & factory.py               # BaseMemorySystem, MemoryEngine hot-swap + async write
│   ├── server.py                          # Sidecar FastAPI loopback autenticato (monta prism_core)
│   ├── systems/
│   │   ├── system_a_vcm.py                # Sistema A: Virtual Context Manager (3-tier OS/MemGPT)
│   │   ├── system_b_hybrid.py             # Sistema B: Hybrid RAG BM25F + Dense RRF + ACT-R
│   │   ├── system_c_graph.py              # Sistema C: Active Graphify (PPR + Multi-Hop)
│   │   └── system_d_hybrid_bc.py          # Sistema D+: Router adattivo B+C + Neural Reranker
│   └── tests/                             # 20 test unitari e d'integrazione
├── prism_core/                            # Sottosistema All-in-One Hardware/Modelli/Agent/Blender/Cloud
│   ├── paths.py                           # Risoluzione cross-platform directory dati/modelli/cache
│   ├── hardware.py                        # Telemetria reale GPU/CPU/RAM/NVMe + spill_probe
│   ├── fit.py                             # Motore Fit VRAM/MoE e verdetti compatibilità
│   ├── catalog.py                         # Catalogo locale GGUF, HF Explorer, detector qwen4_fast
│   ├── benchmark.py                       # Hardware Advisor + benchmark reali tok/s in SQLite
│   ├── downloads.py                       # Download Manager resumable + Disk-Safety Gate (15 GiB)
│   ├── gateway.py                         # Smart VRAM Gateway (OLS VRAM(ctx) + anti-spill)
│   ├── tools.py                           # Tool confinati al workspace con classificazione rischio
│   ├── agent.py                           # Agentic Loop multi-step + Approval Gate + Error->Fix D+
│   ├── blender_headless.py                # Blender headless Scene.blend + helper wir_* + render PNG
│   ├── workspace_skills.py              # Discovery e importazione di SKILL.md
│   ├── cloud.py                           # Cloud Key Vault cifrato DPAPI + proxy chat cloud
│   ├── bench_suite/                       # Monster Benchmark Suite unificata (8 pilastri, 26 task, 3D)
│   │   ├── models.py & tasks.py           # Schemi Pydantic e banca deterministica 26 task con seed
│   │   ├── runners.py & harnesses_3d.py   # Sandbox Python/Node/SQLite, Blender 3-viste, Three.js, UI Grounding
│   │   ├── scoring.py & exporters.py      # Scoring equo, Bootstrap IC95, McNemar+Holm, export HTML/MD/CSV/JSON
│   │   └── store.py & service.py          # Persistenza SQLite, Classifica Automatica Globale e file save/open
│   ├── routes.py                          # Router FastAPI (53 endpoint /v1/*)
│   └── tests/                             # 22 test unitari ed E2E (incluso Benchmark Suite e Blender reale)
└── desktop/                               # App Desktop Tauri 2 + React 19
    ├── package.json & pack.mjs            # Dipendenze e bundler offline
    ├── src/
    │   ├── App.tsx & main.tsx             # Root app, routing sezioni, drag&drop universale, zoom
    │   ├── components/
    │   │   ├── Boot.tsx & boot.css        # Intro Full Autoregressive Pipeline + W3 Argmax Slot-Lock
    │   │   ├── Lab.tsx & Terminal.tsx     # Layout unificati + barra inferiore con icona Home
    │   │   ├── Prism.tsx & TokenLab.tsx   # Backbone 3D Three.js + Dentro un LLM
    │   │   ├── GraphLab.tsx               # Graphify attivo bidirezionale (XYFlow)
    │   │   ├── LocalChat.tsx              # Chat locale/cloud, workspace, allegati, 128K
    │   │   ├── ChatSidebar.tsx            # Sidebar Progetti stile Claude Code (colori, tag, ricerca)
    │   │   ├── ChatProject.tsx            # Toolkit cartella, PDF, Python 1-clic, Blender, PC Use
    │   │   ├── CorePanels.tsx             # Pannelli Hardware, Modelli, Download, Cloud
    │   │   ├── BenchmarkSuitePanel.tsx    # Suite Benchmark unificata (Classifica automatica, Live, Galleria, Duello)
    │   │   ├── BenchmarkCharts.tsx        # Radar 8 pilastri, Frontiera Pareto, Delta 1v1
    │   │   ├── ThreeBenchPreview.tsx      # Viewport Three.js WebGL 60 FPS interattivo
    │   │   ├── RightPanel.tsx             # Pannelli destri contestuali activity-gated (incl. Benchmark Radar)
    │   │   ├── WorkspaceBody.tsx          # Dispatcher 14 sezioni (Memoria, Benchmark unificato, Log, ecc.)
    │   │   └── Navigation.tsx             # Command Palette Ctrl+K
    │   ├── lib/                           # Client IPC, bench, decoder, backbone, atlas, i18n + 37 test Vitest
    │   └── locales/                       # it.txt (sorgente) e it.ts (generato)
    └── src-tauri/
        ├── tauri.conf.json & Cargo.toml   # Configurazione Tauri 2 (productName: kikkoderiso, v0.4.0)
        ├── icons/icon.ico                 # Icona monocromatica Backbone 3-plate
        └── src/
            ├── main.rs                    # Entrypoint Tauri + registrazione 35 comandi + shutdown
            ├── memory.rs                  # Supervisor sidecar Python (start_lock) + proxy core_request
            └── chat/                      # Runtime, catalogo, allegati, PDF, Python, GitHub, Blender, PC Use
```
