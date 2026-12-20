# Kikkoderiso Prism v0.7.0

![Prism v0.7.0](../assets/prism-v0.7.0.svg)

Questa release introduce **Computer Use 2.0 Nativo** (Browser CDP isolato + Desktop Accessibility Tree Windows UIA / macOS AX + Set-of-Mark pure-Python + Policy Engine & Kill-Switch a **0 MB VRAM** e **zero Docker/WSL2**), unisce tutta la sezione **Studio 3D** (Milestone 1–4) e **Model Auto-Tune**, e distribuisce la **nuova build portatile Windows x64 `KikkoderisoPrism.exe`**.

## Novità principali

### 1. Computer Use 2.0 Nativo (0 MB VRAM · Zero Docker / Zero WSL2)
- **Browser CDP Controller isolato (`prism_core/computer_use.py`):** client WebSocket **RFC 6455 pure-Python** (zero dipendenze esterne) che avvia Chrome/Edge in un profilo isolato (`prism-browser`) su porta loopback effimera (`headless` in background senza rubare il mouse oppure visibile). Legge `Accessibility.getFullAXTree` + DOM/bbox, comprime l'albero in `Compact Action Tree` (`[e1..eN]`, KV-cache safe), calcola il diff strutturale tra step e applica validazione regex stretta anti-injection (`^[ed]\d{1,4}$`).
- **Desktop Accessibility Controller cross-platform (`computer_use.py` + `computer.rs`):**
  - **Windows:** lettura nativa **Windows UI Automation (`UIAutomationClient`)**, `EnumWindows`, `PrintWindow` PNG e `SendInput`/`keybd_event` con **Focus Lock** verificato a runtime su `GetForegroundWindow()`.
  - **macOS Apple Silicon:** astrazione pulita su `AXUIElement` / `osascript` e `screencapture`.
  - 2 nuovi comandi IPC Rust nativi (`computer_list_windows`, `computer_cursor_pos`, zero nuovi crate Cargo → **40 comandi IPC** totali).
- **Set-of-Mark pure-Python (`prism_core/computer_use_som.py`):** codec PNG 8-bit completo senza `PIL/Pillow` che disegna badge numerati `[e1..eN]` / `[d1..dN]` colorati per rischio e genera l'**anteprima ritagliata del controllo target** per la card dell'Approval Gate.
- **Sicurezza a 3 livelli & Guardrail:**
  - Classificazione `LOW` / `MEDIUM` / `HIGH`: tutte le azioni `HIGH` (pulsanti critici *Invia/Paga/Elimina/Download*, campi password/carte/OTP, domini fuori allowlist, schemi `javascript:`/`file:`, app sensibili e hotkey distruttive) hanno **`never_bypass = True`** (richiesta sempre conferma singola *SINGLE-SHOT*).
  - **Kill-Switch istantaneo** (sempre cliccabile anche durante `busy`, blocca controller + `chat.stop()`, oltre a scattare automaticamente se l'utente muove fisicamente il mouse).
  - Wrapper `<UNTRUSTED_UI_OBSERVATION>` contro prompt injection indiretta, mascheramento `[REDACTED_PASSWORD]`, pausa automatica su CAPTCHA/2FA (`human_intervention_required`) e log audit redatto (`audit.jsonl`).
- **11 nuove rotte `/v1/computer/*` e 14 nuovi tool agentici (`browser_*`, `desktop_*`)** + pannello **Computer Use 2.0** in Chat (`ChatProject.tsx`) e Approval Gate potenziato (`LocalChat.tsx`).
- **Monster Benchmark Suite:** il pilastro `computer_use` genera ora anche `ui_screen_som.png` e `Compact Action Tree` protetto da `<UNTRUSTED_UI_OBSERVATION>` mantenendo i 26 task retrocompatibili.

### 2. Tutto Studio 3D (M1–M4), Auto-Tune & Build Windows x64 `KikkoderisoPrism.exe`
- Include nella build desktop nativa l'intera sezione **Studio 3D** (viewport Three.js binario zero-Base64 `core_binary`, Blender 5.3 Live MCP/Headless + AST safety, SolidCraft CAD 0-VRAM, runtime AI isolati `uv`, MapAnything Apache-2.0, Hunyuan3D-2.1 2-Stage opzionale, Auto-Rigging UniRig + fallback Blender 5.3 con `SkeletonHelper` & NLA, memoria `Sistema D+`, Vision Critic e pannello `Regia 3D`), **Model Auto-Tune**, **Bob 3D CLI** e badge **`v0.7.0`** (`AppVersion`).

## Avvio Windows
Scarica `KikkoderisoPrism.exe`, verifica il checksum in `SHA256SUMS.txt` e sostituisci l'eseguibile nella tua directory portatile (o avvialo da `release/v0.7.0/`). La libreria modelli e `runtime/` vengono rilevati automaticamente.

## Verifiche eseguite
- **Computer Use 2.0 E2E reale (`test_computer_use.py`, `-W error::ResourceWarning`):** **6/6 PASS** su Google Chrome CDP reale + Windows UI Automation reale + Set-of-Mark + Focus Lock + Kill-Switch + anti-injection (`0` processi orfani). Totale suite Python nel repo: **87 test su 17 file**.
- **Frontend Desktop:** `scripts/build_locale.py` (`541` stringhe IT, `0` mancanti), `tsc --noEmit`, `eslint src`, `vitest run` (**10 file / 43 test PASS**).
- **Rust Tauri Release Build:** `build-chat.cmd` (`KikkoderisoPrism.exe` x64 compilato offline, `40` comandi IPC, `114` endpoint HTTP unici verificati).

Vedi anche [`CHANGELOG.md`](../CHANGELOG.md), [`docs/ARCHITECTURE.md`](ARCHITECTURE.md), [`docs/API_REFERENCE.md`](API_REFERENCE.md) e [`STUDIO3D_SKILL.md`](../STUDIO3D_SKILL.md).
