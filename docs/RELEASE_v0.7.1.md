# Kikkoderiso Prism v0.7.1

![Prism v0.7.1](../assets/prism-v0.7.1.svg)

Questa release introduce la modalità attivabile **Elephant-Goldfish Model (EGM)** in Chat (ispirata a `google/elephant-goldfish-model`, licenza Apache-2.0) e l'audit deterministico **Doc/Codice Drift**, a **0 MB VRAM extra**.

## Novità principali

- **Modalità attivabile `Goldfish EGM` (`prism_core/egm.py`, `agent.py`, `ChatProject.tsx`):**
  - **Fase Elephant (memoria lunga `Sistema D+`):** utilizza il contesto di progetto e l'inventario del workspace per redigere una Specifica Tecnica compatta (*Obiettivo, File e Contratti, Edge Case e Sicurezza, Piano di Verifica*) prima di modificare codice.
  - **Fase Goldfish (1–2 passaggi stateless a memoria zero):** riusa lo stesso modello già caricato in VRAM senza alcuna cronologia chat per individuare assunzioni nascoste, bug sottili, race condition e fix concreti da applicare nell'implementazione.
  - **Audit Drift Doc/Codice (`POST /v1/egm/drift`):** pulsante 1-clic che confronta manifesti (`package.json`, `tauri.conf.json`, `Cargo.toml`), rotte HTTP uniche/duplicate, comandi IPC e `docs/API_REFERENCE.md`.
- **Fallback sidecar Python (`memory.rs`):** cerca automaticamente `app_local_data_dir()/venv` se `PRISM_PYTHON` non è impostato.
- **Monster Benchmark Suite v2.0.0 (32 task · Easy → Super-Complesso):**
  - 4 livelli di difficoltà (`easy`, `medium`, `hard`, `extreme`) su 8 pilastri: aggiunti RLE codec (`easy`), compilatore/DAG `ReactiveSheet` con rollback atomico (`extreme`), Computer Use 2.0 CDP adversarial con prompt injection + CAPTCHA (`extreme`), lampada Blender 3D (`easy`) + shim Blender 5.3 (`BLENDER_EEVEE_NEXT` → `BLENDER_EEVEE`), e nuovo verificatore live **headless Chrome CDP** (`harnesses_web.py`) per **siti web interattivi** e **animazioni procedurali Canvas** con delta movimento frame-to-frame e Galleria dedicata.
- **Build portatile Windows x64 `KikkoderisoPrism.exe`:** include `v0.7.1` nel badge `AppVersion`, Goldfish EGM, Monster Benchmark Suite v2.0.0, Computer Use 2.0 Nativo e Studio 3D completo.

Vedi [`CHANGELOG.md`](../CHANGELOG.md), [`docs/ARCHITECTURE.md`](ARCHITECTURE.md) e [`docs/API_REFERENCE.md`](API_REFERENCE.md).
