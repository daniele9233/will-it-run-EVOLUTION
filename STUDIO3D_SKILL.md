---
name: studio3d-architecture
description: Regole tecniche, invarianti architetturali, contratti IPC/VRAM e checklist di verifica per implementare la sezione "Studio 3D" in Kikkoderiso Prism (Milestone 1-4).
---

# STUDIO 3D — Technical Skill & Engineering Rules (Kikkoderiso Prism)

Questo documento definisce le **regole tecniche vincolanti** da seguire in tutte le fasi di implementazione della sezione **Studio 3D** di Kikkoderiso Prism (Milestone 1 → 4). Ogni regola è allineata agli invarianti globali di [AGENTS.md](AGENTS.md).

---

## 1. Invarianti Architetturali Non Negoziabili

1. **Unico Sidecar Autenticato (Zero HTTP Daemon Extra):**
   - Tutte le rotte API di Studio 3D DEVONO essere montate sul sidecar locale autenticato (`memory_engine/server.py` tramite `prism_core/routes.py`, prefisso `/v1/studio3d/*`).
   - Il frontend React DEVE comunicare esclusivamente attraverso i comandi Tauri Rust (`core_request` e i bridge dedicati in `desktop/src-tauri/src/`).
   - **VIETATO** esporre bearer token al frontend JS o avviare microservizi FastAPI/HTTP secondari persistenti su porte arbitrarie.
   - L'unica eccezione loopback gestita è il socket TCP locale di `mcp-for-blender` (`127.0.0.1:9876`, già incapsulato in `desktop/src-tauri/src/chat/blender.rs`).

2. **Isolated Ephemeral Job Workers (Isolamento Totale Dipendenze):**
   - Nessun modello AI (Hunyuan3D, UniRig, MapAnything) può essere installato nel Python del sidecar di Prism o nel Python interno di Blender.
   - Ogni motore risiede nel proprio slot isolato sotto `app_local_data_dir()/runtimes/studio3d/` (mai percorsi hardcoded `D:\...`), gestito via `uv` / Python standalone o binario nativo:
     - `runtimes/studio3d/solidcraft/` → binario nativo Rust `solidcraft-cli(.exe)` (MIT/Apache-2.0, 0 VRAM).
     - `runtimes/studio3d/env-hunyuan3d/` → Python **3.10**, PyTorch `2.5.1+cu124`, `numpy==1.24.4`, `bpy==4.0`, wheel precompilati `custom_rasterizer` / `DifferentiableRenderer` (opzionale, solo CUDA).
     - `runtimes/studio3d/env-unirig/` → Python **3.11**, PyTorch `2.5.x+cu124`, `numpy==1.26.4`, `bpy==4.2`, `spconv-cu124`, `torch_scatter`/`torch_cluster`, `flash-attn` wheel o fallback SDPA (opzionale, solo CUDA).
     - `runtimes/studio3d/env-mapanything/` → Python **3.12**, PyTorch `>=2.5` (CUDA su Windows, MPS su macOS), checkpoint `facebook/map-anything-apache`.
   - I worker comunicano col sidecar via **subprocess + NDJSON su `stdout`** e scambiano artefatti sul **Shared Workspace Artifact Bus** su disco.

3. **Exclusive GPU Lease & 100% VRAM Hygiene:**
   - **Un solo processo GPU pesante alla volta** (LLM locale, Hunyuan3D, UniRig, MapAnything o Blender Cycles).
   - Prima di avviare qualsiasi worker CUDA/Metal o render Cycles, l'orchestratore DEVE:
     1. Chiamare `chat_unload` (`unloadModel()`) per scaricare il modello LLM locale.
     2. Verificare la VRAM libera reale tramite `HardwareService` / `SmartVramGateway`.
     3. Acquisire il lock esclusivo del **GPU Lease Manager**.
   - Ogni worker GPU DEVE essere terminato in un blocco `finally` (al completamento, su errore o su cancellazione) uccidendo l'intero albero di processi (`taskkill /F /T` su Windows; `os.killpg` / `SIGTERM → SIGKILL` su macOS/Linux) così che il driver OS reclami il **100% della VRAM** (non fare mai affidamento solo su `torch.cuda.empty_cache()`).
   - **Regola 16 GiB VRAM (es. RTX 4080 SUPER) per Hunyuan3D-2.1:**
     - **VIETATO** eseguire Shape (~10 GiB) e Paint (~21 GiB) nello stesso processo (~29 GiB → OOM / DDR spill garantito).
     - Eseguire SEMPRE in **due processi sequenziali separati**: Processo A (`Shape DiT`) → salva mesh intermedia → exit (VRAM a 0) → Processo B (`Paint PBR` con `enable_model_cpu_offload()` / low-VRAM / FP16) → salva `.glb` texturizzato → exit.

4. **Disk-Safety Gate (15 GiB Minimi):**
   - Qualsiasi download di runtime isolati, dipendenze o pesi Hugging Face DEVE passare dal check di spazio libero minimo (`>= 15 GiB` residui sul volume di destinazione) tramite `prism_core/downloads.py` PRIMA di avviare il trasferimento.

5. **Cross-Platform by Design (Windows + macOS Apple Silicon):**
   - Core logic in `prism_core/` e `desktop/src/` completamente agnostica dall'OS.
   - Usare una **Capability Matrix** runtime (`cuda`, `mps`, `vulkan`, `cpu`, `vram_gb`, `blender_version`, `solidcraft_bin`, `installed_packs`) per abilitare/disabilitare o attivare fallback puliti:
     - **macOS Apple Silicon:** SolidCraft (nativo), Blender 5.3+ (Metal), MapAnything (MPS con `PYTORCH_ENABLE_MPS_FALLBACK=1`), Three.js WebGL (nativo). Fallback automatici per moduli CUDA-only: Blender Rigify/template al posto di UniRig; Blender Sculpt/Procedural/SolidCraft al posto di Hunyuan3D Paint.

---

## 2. Contratti Dati, Sistemi di Coordinate e IPC

### 2.1 Sistemi di Coordinate (Zero Errori Y-Up / Z-Up)
- **Interscambio Canonico (`.glb` / Three.js / SolidCraft):** **Y-up**, mano destra, unità **metri** (`1 unit = 1 m`).
- **Blender Interno (`.blend` / `bpy`):** **Z-up**, mano destra, unità **metri**.
  - Affidarsi SEMPRE all'import/export glTF 2.0 nativo di Blender (`bpy.ops.import_scene.gltf` / `bpy.ops.export_scene.gltf`, che gestisce `+Y Up` automaticamente); **non applicare mai rotazioni manuali extra di 90° su mesh glTF**.
- **MapAnything (Camere OpenCV → Blender):**
  - MapAnything produce pose camera in convenzione OpenCV (`+X destra, +Y giù, +Z avanti`).
  - Convertire esplicitamente alla convenzione Blender/OpenGL (`+X destra, +Y su, -Z avanti`) tramite matrice di cambio base `diag(1, -1, -1, 1)` validata da unit test prima di creare camere o allineare la scena.

### 2.2 Workspace di Progetto (Artifact Bus)
Ogni sessione/progetto Studio 3D scrive in modo atomico (`file.tmp` → `os.replace`) dentro `app_local_data_dir()/studio3d/projects/<project_id>/`:
```text
<project_id>/
  scene_manifest.json        # Stato DAG, stile, modalità, skill, step correnti, metrica reale
  inputs/                    # Foto di riferimento normalizzate
  steps/
    001_blockout.glb         # Preview GLB step 1 (decimato <= 150k tris)
    002_sculpt.glb           # Preview GLB step 2
    003_textured.glb         # Preview GLB step 3
    004_rigged.glb           # Preview GLB step 4 (con armature + skin weights)
  master/
    scene.blend              # Scena master ad alta risoluzione (mai sovrascritta senza backup)
    part.step                # Output CAD B-Rep (SolidCraft / FreeCAD)
    rigged.fbx               # Export animazione opzionale
  cameras/
    poses.json               # Pose metriche da MapAnything / camera_match
  renders/
    step_001_preview.png     # Snapshot veloce EEVEE/Viewport
    hero_cycles.png          # Render finale Cycles AgX
  logs/
    pipeline.jsonl           # Log strutturato con secret redaction (`paths.redact_text`)
```

### 2.3 Protocollo Eventi NDJSON dei Worker (`stdout`)
Ogni worker isolato emette una riga JSON valida per evento su `stdout` (i log di debug vanno su `stderr`):
```json
{"event":"stage","stage":"modeling","step":1,"total_steps":5,"label":"Creazione blocco base"}
{"event":"progress","stage":"modeling","pct":60,"vram_used_mb":4120}
{"event":"artifact","step":1,"kind":"preview_glb","path":"steps/001_blockout.glb","triangles":24800,"duration_ms":840}
{"event":"artifact","step":5,"kind":"render_png","path":"renders/hero_cycles.png","engine":"CYCLES_OPTIX","samples":48,"duration_ms":6420}
{"event":"done","ok":true,"manifest":"scene_manifest.json"}
```
In caso di errore: `{"event":"error","stage":"...","code":"VRAM_INSUFFICIENT|CANCELLED|WORKER_CRASH|SYNTAX_ERROR","message":"...","recoverable":true}`.

---

## 3. Regole Blender Bridge (`mcp-for-blender` + Headless Dual-Mode)

1. **Dual-Mode Trasparente per Utenti Non Esperti:**
   - **Live Mode (`mcp-for-blender`):** Usato quando Blender GUI è connesso su `127.0.0.1:9876` (rilevato via `get_scene_info`). Consente esecuzione incrementale live, ispezione scena e sincronizzazione opzionale.
   - **Headless Mode (`blender -b --factory-startup --disable-autoexec`):** Modalità di default / fallback automatico quando Blender non è aperto dall'utente. Garantisce esperienza **zero-setup** senza obbligare l'utente a gestire finestre Blender.
2. **Divieto di `get_viewport_screenshot` in Headless:**
   - `get_viewport_screenshot` / `look` richiede un contesto OpenGL GUI attivo e fallisce in `--background`. In Headless Mode generare SEMPRE `preview.glb` + render EEVEE Next/Cycles offscreen.
3. **Sicurezza ed API Blender 5.3+:**
   - Abilitare validazione AST prima di eseguire qualsiasi script `bpy` generato da LLM (`BLENDER_MCP_SAFE_MODE=1`, vietare `os.system`, `subprocess`, `shutil.rmtree`, rete non autorizzata).
   - **VIETATO** eseguire `bpy.ops.wm.read_factory_settings()` in Live Mode (disattiva l'add-on MCP e tronca il socket). Per ripulire la scena in Live Mode rimuovere selettivamente gli oggetti della collection target.
   - Usare API compatibili **Blender 4.2 / 5.3+**: Principled BSDF `Transmission Weight` (non `Transmission`), `BLENDER_EEVEE_NEXT`, Color Management `AgX`, device Cycles configurato per OS (`OPTIX`/`CUDA`/`HIP` su Windows, `METAL` su macOS, fallback `CPU`).
4. **Budget Preview GLB:**
   - Ogni step che produce/modifica geometria esporta un `preview.glb` con target `<= 150.000` triangoli (usando Decimate non distruttivo solo sull'export di preview) e texture max `2048×2048` (JPEG/WebP embedded), mantenendo sempre la geometria full-res in `master/scene.blend`.

---

## 4. Regole Viewport Real-Time & UI/UX Studio 3D

1. **Architettura Ibrida Viewport (`PrismStudioViewport`):**
   - **Primario (Interattivo 60 FPS):** Three.js (`three` già presente in `desktop/package.json`) con `GLTFLoader` + `DRACOLoader`/`MeshoptDecoder` + `OrbitControls` + `RoomEnvironment` + `ACESFilmicToneMapping`.
   - **Secondario (Fotorealismo):** Overlay/toggle **Render Finale (Cycles/EEVEE)** con slider confronto Prima/Dopo e opzione sync camera da Three.js verso Blender.
2. **Trasferimento Binario Obbligatorio (NO Base64 su Mesh Grandi):**
   - **VIETATO** serializzare file `.glb` in Base64 dentro JSON su `core_request` (causa +33% memoria e freeze del thread UI su mesh > 5 MB).
   - Servire i `.glb` di preview tramite risposta binaria Tauri / protocollo asset locale scoped (`ArrayBuffer` diretto a `GLTFLoader.parseAsync`).
3. **Hot-Swap Senza Flicker & Zero Leak WebGL:**
   - Caricare il nuovo step `.glb` in memoria prima di rimuovere il vecchio gruppo scena.
   - **Preservare la camera utente** (`camera.position` e `controls.target`) tra uno step e l'altro; eseguire auto-framing solo al primo step o su click esplicito "Centra vista".
   - Eseguire sempre `.dispose()` su tutte le vecchie `BufferGeometry`, `Material` e `Texture` alla sostituzione e allo smontaggio del componente.
4. **Activity-Gated Rendering (Regola `AGENTS.md`):**
   - **ZERO loop `requestAnimationFrame` in standby!**
   - Renderizzare on-demand su eventi (`OrbitControls` `change`, `ResizeObserver`, cambio step, cambio shader Clay/Wireframe/PBR).
   - Attivare `requestAnimationFrame` **esclusivamente** durante riproduzione attiva di Turntable o Test Animazione Rig (Milestone 4), fermandolo immediatamente in pausa/idle.
5. **Controlli Minimali & Pannello Destro Dedicato:**
   - Controlli esposti all'utente non esperto:
     1. Prompt testuale + Dropzone Foto (1 o N immagini).
     2. **Stile:** `Fotorealistico`, `Animazione 3D`, `Anime`, `Low-Poly`, `CAD Tecnico`.
     3. **Modalità:** toggle netto `Sculpting Organico` vs `Box Modeling / CAD` (+ `Auto`).
     4. **Pipeline / Skill:** schede selezionabili con stato visivo inequivocabile **scuro/spento (OFF) → acceso/luminoso (ON)**.
   - **Pannello Destro Contestuale:** dedicare il pannello **`Regia 3D`** in `RightPanel.tsx` (NO pannello generico `"Monitor"`). Mostra: avanzamento DAG per fase, lease GPU & VRAM reali, triangoli/tempi reali per step, stato bridge/runtime. Animazioni solo mentre una pipeline è attiva.
6. **File Protetti & Localizzazione:**
   - **NON modificare** `desktop/src/lib/atlas.ts` o `desktop/src/lib/atlas.test.ts`; **NON importare** da `reference/`.
   - Ogni nuova stringa UI aggiunta in `desktop/src/locales/it.txt` richiede SEMPRE la rigenerazione di `desktop/src/locales/it.ts` tramite `python -X utf8 scripts/build_locale.py`.

---

## 5. Regole di Licenza e Distribuzione All-in-One

| Componente | Licenza | Regola Vincolante in Prism |
| --- | --- | --- |
| `ahujasid/mcp-for-blender` | **GPL v3** | Solo confine di processo/socket TCP (`127.0.0.1:9876`) o add-on esterno. **Mai** copiare codice sorgente GPL v3 dentro `prism_core/` o `desktop/src-tauri/`. |
| `Tencent-Hunyuan/Hunyuan3D-2.1` | **Tencent Community License (esclude UE, UK, Corea del Sud)** | **Mai pre-includere** pesi o codice nell'installer commerciale UE di Prism. Esporre come **pack opzionale installato dall'utente** dietro interfaccia astratta `MeshGenAdapter` (intercambiabile con generatori Apache-2.0/MIT). |
| `tangency-labs/solidcraft` | **MIT / Apache-2.0** | Sicuro per distribuzione nativa All-in-One Windows + macOS come binario `solidcraft-cli`. |
| `VAST-AI-Research/UniRig` | **MIT** (codice) | Sicuro come worker isolato; verificare licenza dei singoli checkpoint prima del bundling e mantenere fallback Blender Rigify. |
| `facebookresearch/map-anything` | **Apache-2.0** (codice + `map-anything-apache`) / **CC-BY-NC-4.0** (default) | Usare **ESCLUSIVAMENTE** il checkpoint `facebook/map-anything-apache`. Bloccare/rifiutare il download del checkpoint NC in modalità produzione. |

---

## 6. Regole Specifiche per Milestone

- **Milestone 1 (MVP: UI + Viewport + `mcp-for-blender` + Headless):**
  - Non introdurre ancora venv PyTorch esterni. Focus su tab `Studio 3D`, pannello `Regia 3D`, trasferimento binario GLB, hot-swap camera-preserving, `BlenderBridge` dual-mode (live TCP 9876 + headless fallback), orchestrazione step-by-step Sculpt/Box Modeling + Materiali + Luci + Render Cycles AgX, GPU Lease + `chat_unload` garantito.
- **Milestone 2 (`SolidCraft` CAD B-Rep):**
  - Integrare `solidcraft-cli` (CLI / MCP stdio) come worker CPU zero-VRAM; routing automatico da Box Modeling / CAD Tecnico; export STEP/STL/GLB + handoff diretto a Blender 5.3 per look-dev PBR/Cycles.
- **Milestone 3 (Runtime Manager + `MapAnything` + `Hunyuan3D-2.1`):**
  - Implementare `StudioRuntimeManager` (venv `uv` isolati + Disk-Safety Gate 15 GiB + UI consenso licenze).
  - Integrare `MapAnything` (`facebook/map-anything-apache`, CUDA + macOS MPS) con conversione camere OpenCV → Blender.
  - Integrare `Hunyuan3D-2.1` dietro `MeshGenAdapter` con esecuzione rigorosamente **2-stage** (Shape → exit → Paint con CPU offload) per stare nei 16 GiB VRAM senza spill DDR.
- **Milestone 4 (`UniRig` + Regia Autonoma + memoria automatica):**
  - Integrare `UniRig` (Py 3.11 + `spconv` + fallback SDPA per Windows) e fallback Rigify su macOS.
  - Aggiungere `THREE.SkeletonHelper` e preview animazioni activity-gated nel viewport.
  - Collegare la memoria automatica (preferenze e progetti 3D) e Vision Critic (max 2 passaggi di auto-correzione visiva con `chat_unload` tra un passaggio e l'altro).
- **Dopo la Milestone 4 (video di anteprima, `prism_core/studio3d_previs.py`):**
  - Quando la richiesta parla di camera animata, FPV o storyboard, consegnare `.mp4`, sequenze RGB / profondità / normali, traiettoria `.json` e tavola delle inquadrature.
  - Eseguire tutto dentro lo stesso GPU Lease e controllare su ogni fotogramma che la camera non attraversi gli oggetti.
  - I due `.mp4` richiedono FFmpeg (`PRISM_FFMPEG`, `PATH` o cartelle comuni). Senza FFmpeg non vengono creati; le immagini e gli altri file sì.

---

## 7. Checklist Preflight Obbligatoria (Fine di Ogni Milestone)

Prima di dichiarare completata qualsiasi Milestone:
1. `python -X utf8 scripts/build_locale.py` (se toccato `it.txt`).
2. `npm --prefix desktop run typecheck` — 0 errori.
3. `npm --prefix desktop run lint` — 0 errori.
4. `npm --prefix desktop test` — tutti i test verdi (inclusi `i18n.test.ts` e `nav.test.ts`).
5. `python -m pytest prism_core/tests/ -q` — unit test dedicati per GPU Lease, NDJSON parser, coordinate transform, AST safety e worker cancellation.
6. **Test Reale VRAM & Process Hygiene:** verificare `0` processi worker/Blender/LLM orfani e VRAM tornata a baseline dopo: (a) completamento normale, (b) errore simulato, (c) clic su **Annulla** a metà pipeline.
7. **Audit Cross-Platform:** nessun path hardcoded `D:\...` nel codice core; test di degradazione pulita quando CUDA non è disponibile.
