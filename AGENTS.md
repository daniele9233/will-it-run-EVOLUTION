---
description: Architectural invariants, All-in-One cross-platform (Windows + macOS Apple Silicon) standards, real-metrics/VRAM hygiene, and UI rules for Kikkoderiso Prism.
---

# Kikkoderiso Prism — Project Rules

## 1. Product Vision: All-in-One & Cross-Platform (Windows + Apple)
- **Zero LM Studio dependency (non-negotiable):** Prism is a standalone All-in-One local AI suite. Models download directly into Prism's model library and run on Prism's own managed runtimes. Never introduce LM Studio as a dependency.
- **Cross-platform by design (Windows + macOS Apple Silicon):**
  - Keep core business logic in `prism_core/`, `memory_engine/`, and `desktop/src/` platform-agnostic.
  - Isolate OS-specific calls (GPU telemetry/Unified Memory, Key Vault DPAPI vs macOS Keychain, shell `powershell` vs `zsh`, file reveal `explorer.exe` vs `open`, Blender discovery, native runtime binaries CUDA/Vulkan vs Metal/MLX) behind clean platform abstractions.
  - Avoid adding new hardcoded Windows development paths (e.g. `D:\...`) into core logic; rely on Tauri standard directories (`app_local_data_dir`, `resource_dir`) with optional fallbacks.
- **All-in-One distribution mindset:** Every new subsystem must remain local-first, self-contained, and packable into a zero-setup single download for end users (no mandatory manual Python/server setup or cloud lock-in).

## 2. Real Metrics & VRAM Hygiene
- **Never show estimated `tok/s` on installed local models:** In both `Modelli` and `Hardware`, installed models must show only real measured `tok/s` (persisted in SQLite `model_benchmarks` or measured from real chat decode) or a clear `"Non misurato"` / `"Da misurare"` state with a live benchmark action. Hardware-calibrated estimates are allowed only on non-installed remote models.
- **Automatic VRAM cleanup:** Any standalone or batch model benchmark must ALWAYS call `unloadModel()` (`chat_unload`) in a `finally` block so GPU VRAM is freed immediately upon completion, error, or cancellation. Never leave orphaned `llama-server` or sidecar processes.
- **Disk-Safety Gate:** Any model download must pass the mandatory drive safety reserve check (15 GiB minimum free space).

## 3. Persistent Memory & Sidecar Architecture
- **Single authenticated loopback sidecar:** Mount all Python backend routes onto `memory_engine/server.py` (via `prism_core/routes.py`) and call them from the frontend exclusively through the Rust Tauri `core_request` command (never expose bearer tokens to JS or spawn extra HTTP daemons).
- **Sistema D+ invariants:** Preserve KV-Cache prefix stability (`[Static System] -> [Core Memory / ACTIVE_TASK_STATE] -> [Rolling Window] -> [Retrieved Memory]`), temporal state superseding (`superseded_by`), and non-blocking Write-Path decoupled from Read-Path.

## 4. UI, Animations & Codebase Guardrails
- **No repetitive generic `"Monitor"` right panel:** Every section must use its dedicated contextual panel (`Silicon Scan`, `Tensor Bench`, `Flusso Dati`, `Sinapsi D+`, `Telemetria`, etc.).
- **Activity-gated animations:**
  - `Hardware` (`Silicon Scan`) and `Download` (`Flusso Dati`) animations must stay **completely static in standby** (no active `requestAnimationFrame` loop) and animate **only** while a scan or download is running.
  - `Memoria` (`Sinapsi D+`) must stay **empty/static** when there are zero real memory interconnections and animate the **real multi-branch graph** only when real nodes and edges exist.
- **Unmistakable toggle states:** Selectable option cards (such as ECC skill guides) must clearly transition from **dark/dim (OFF)** to **brightly lit (ON)**.
- **Protected files & i18n:**
  - Keep `Guida` and `Sessioni` tabs removed unless explicitly requested.
  - Do not modify `desktop/src/lib/atlas.ts` or `desktop/src/lib/atlas.test.ts`; never import from `reference/`.
  - Whenever `desktop/src/locales/it.txt` changes, always regenerate `desktop/src/locales/it.ts` with `python -X utf8 scripts/build_locale.py`.
