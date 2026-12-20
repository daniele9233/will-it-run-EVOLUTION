# Kikkoderiso Prism v0.6.0

![Prism v0.6.0](../assets/prism-v0.6.0.svg)

Questa versione introduce la sezione **Studio 3D** completamente automatizzata (Milestone 1–4), il sistema **Model Auto-Tune** per individuare e salvare il profilo runtime ottimale sul proprio hardware, l'integrazione CLI **Bob 3D** e il badge di versione nativo (`AppVersion`) in tutta l'interfaccia.

## Novità principali

### 1. Sezione dedicata Studio 3D (Milestone 1–4)
- **Viewport Three.js real-time a zero-Base64 (`PrismStudioViewport.tsx` + `core_binary` IPC):** streaming binario diretto di asset `.glb` e render `.png` tramite `tauri::ipc::Response`, hot-swap della mesh preservando la posizione della camera utente, rilascio completo della memoria WebGL/GPU (`.dispose()`) e viste **PBR Live**, **Clay**, **Wireframe**, **Final Render** e **Split Compare** con animazioni activity-gated (`0` loop `requestAnimationFrame` in standby).
- **Bridge Blender dual-mode (`prism_core/studio3d.py`):** supporto **Live `mcp-for-blender`** (`127.0.0.1:9876`) e **Headless `blender -b`** con validatore AST di sicurezza (`BLENDER_MCP_SAFE_MODE`), Exclusive GPU Lease con scaricamento automatico del runtime LLM prima di operazioni GPU intensive e pulizia rigorosa dell'albero processi.
- **CAD parametrico 0-VRAM con SolidCraft (`prism_core/solidcraft_engine.py`):** adattatore pure-Rust (`solidcraft-cli` CLI + MCP JSON-RPC 2.0) per hard-surface e meccanica ad alta precisione senza consumare VRAM GPU, con handoff Blender 5.3 e export `.glb` / `.step` / `.stl` / `.blend`.
- **Runtime AI isolati (`uv`) e Pipeline Neurale 3D (`prism_core/studio3d_runtimes.py`, `prism_core/neural_3d.py`):**
  - Gestione ambienti Python isolati sotto `app_local_data_dir()/runtimes/studio3d/` protetta da **Disk-Safety Gate (15 GiB minimi)** e gate di consenso licenza esplicito.
  - **MapAnything** (`facebook/map-anything-apache`, Apache-2.0, CUDA + macOS MPS) per ricostruzione multi-vista e posa camera con conversione verificata OpenCV → glTF Y-up → Blender Z-up (`det = +1`).
  - **Hunyuan3D-2.1** opzionale (licenza comunitaria, avviso esplicito su restrizioni geografiche) con esecuzione rigida **2-Stage** (`Shape PID A` → uscita → `Paint --low-vram PID B` → uscita) per restare entro 16 GiB VRAM.
- **Auto-Rigging & Animazioni (`prism_core/rigging_3d.py`):**
  - Supporto **UniRig** (MIT, ambiente Python 3.11 isolato con fallback `--use-sdpa` su Windows) e fallback cross-platform **Blender 5.3 Auto-Rigging** (15 ossa umanoide bipede o prop articolato, skinning normalizzato, export atomico `.fbx` e `.glb` con clip NLA `TPose` e `Idle_Breath`).
  - Visualizzazione scheletro (`THREE.SkeletonHelper`), selettore clip e controlli Play/Pausa/Turntable direttamente nel viewport di Studio 3D.
- **Memoria `Sistema D+` & Vision Critic (`POST .../critique`, `.../apply_patch`):**
  - Integrazione nativa del progetto 3D con il motore di memoria persistente (`Sistema D+`) e revisione visiva multi-vista con scaricamento immediato del VLM e limite rigoroso di `2` passaggi (`MAX_CRITIC_PASSES = 2`).
- **Pannello contestuale `Regia 3D`:** sostituisce il pannello laterale generico con stato pipeline live activity-gated, metriche reali e controlli di esportazione (`.glb`, `.blend`, `.fbx`, `.step`, `.stl`).

### 2. Model Auto-Tune, Bob 3D e Librerie Modelli
- **Model Auto-Tune (`prism_core/autotune.py`):** misura sul proprio PC combinazioni reali di GPU layers, KV-cache (`q8_0`/`q4_0`/`f16`), Flash Attention, contesto e speculative decoding (DFlash/draft), rileva lo spill VRAM→RAM e salva il profilo vincente in SQLite (`model_autotune_profiles`) tramite le 6 rotte `/v1/autotune/*` (con pulizia delle definizioni duplicate in `prism_core/routes.py`).
- **Bob 3D CLI (`prism_core/bob_engine.py`):** esecuzione di script `Bob` attraverso i tool agentici del sidecar (`bob_spec`, `bob_eval`, nativo o WSL su Windows) con export `.glb` e preview render.
- **Badge versione (`AppVersion.tsx`):** visualizzazione coerente della versione letta da `tauri.conf.json` in `Boot`, `Lab` e `Terminal`.

## Nota sulla build Windows (`KikkoderisoPrism.exe`)

Questa release aggiorna sorgenti, manifesti, test e documentazione alla versione **v0.6.0** senza includere una nuova compilazione dell'eseguibile nativo (`KikkoderisoPrism.exe`). Per compilare e distribuire il binario portatile Windows x64 con Studio 3D v0.6.0:

```bat
cmd /c D:\Kikkoderiso-Preview\.build\build-chat.cmd
```

In alternativa è possibile avviare l'ambiente desktop in sviluppo con `npm --prefix desktop run tauri dev`.

## Verifiche eseguite
- **Studio 3D Python (19/19 test su Blender 5.3.0 reale + RTX 4080 SUPER):** `test_studio3d.py`, `test_solidcraft_engine.py`, `test_studio3d_neural.py`, `test_studio3d_rigging.py` (`0` ResourceWarning, `0` processi orfani, VRAM ripristinata alla baseline). Totale suite Python nel repo: **81 test su 16 file** (`17` in `memory_engine/tests/`, `64` in `prism_core/tests/`).
- **Frontend Desktop:** `scripts/build_locale.py` (`510` stringhe IT, `0` mancanti), `tsc --noEmit`, `eslint src`, `vitest run` (`9` suite / `40` test).
- **Rust Tauri:** `cargo check` offline (`0` errori, **38 comandi IPC** registrati) e audit completo di tutte le **103 rotte HTTP** del sidecar (`12` Memory + `63` Prism Core/Benchmark + `9` CAD3D + `19` Studio 3D).

Vedi anche [`STUDIO3D_SKILL.md`](../STUDIO3D_SKILL.md), [`CHANGELOG.md`](../CHANGELOG.md), [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) e [`docs/API_REFERENCE.md`](API_REFERENCE.md).
