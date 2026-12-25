---
name: prism-build-deploy
description: >-
  Use this skill when running verification suites, compiling offline Rust/Tauri
  checks or release builds of KikkoderisoPrism.exe, deploying updated binaries
  to release folders, or launching the desktop app on Windows.
---

# Kikkoderiso Prism — Build, Verify & Desktop Deploy

## 1. Pre-Build Verification Suite
Run all checks before building the native binary:

1. Rebuild Italian locale if `desktop/src/locales/it.txt` was touched:
   `python -X utf8 scripts/build_locale.py`
2. Run Python tests (memory, Prism Core & installer):
   `python -m pytest memory_engine/tests/ prism_core/tests/ installer/tests/ -v`
3. Run TypeScript, ESLint, Vitest, and Vite checks:
   `npm --prefix desktop run typecheck`
   `npm --prefix desktop run lint`
   `npm --prefix desktop test`
   `npm --prefix desktop run build`

## 2. Offline Rust `cargo check` (Windows)
Cargo dependencies are vendored/cached locally. Do **not** add new Cargo crates while offline. Run `cargo check` via `cmd /c`:

```bat
call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\Common7\Tools\VsDevCmd.bat" -arch=x64 -host_arch=x64 >nul && set "PATH=D:\workspace\prism-rust\rustup\toolchains\stable-x86_64-pc-windows-msvc\bin;%PATH%" && set "CARGO_HOME=D:\Kikkoderiso-Preview\.build\cargo" && set "CARGO_TARGET_DIR=D:\Kikkoderiso-Preview\.build\target" && set "CARGO_NET_OFFLINE=true" && cd /d D:\Kikkoderiso-Preview\desktop\src-tauri && cargo check
```

## 3. Native Release Build
Compile the optimized `KikkoderisoPrism.exe` (`D:\Kikkoderiso-Preview\.build\target\release\KikkoderisoPrism.exe`):

```bat
cmd /c D:\Kikkoderiso-Preview\.build\build-chat.cmd
```

## 4. Safe Windows Release Deploy & Desktop Launch
> **Critical:** Never launch `KikkoderisoPrism.exe` directly via PowerShell `Start-Process` inside tool commands — the tool's Job Object terminates direct child processes on command exit. Always detach via `explorer.exe`.

1. Stop existing `KikkoderisoPrism` and any lingering `llama-server` processes.
2. Copy `D:\Kikkoderiso-Preview\.build\target\release\KikkoderisoPrism.exe` to:
   - `D:\Kikkoderiso-Preview\release\chat-revision\KikkoderisoPrism.exe`
   - `D:\Kikkoderiso-Preview\release\sistema-d-plus\KikkoderisoPrism.exe`
3. Verify identical `SHA-256` hashes across source and both release targets.
4. Launch `explorer.exe "D:\Kikkoderiso-Preview\release\chat-revision\KikkoderisoPrism.exe"`.
5. Wait ~3 seconds and verify:
   - `Get-Process -Name KikkoderisoPrism` shows an active PID & `MainWindowTitle`.
   - `Get-Process -Name llama-server` count is `0` (no orphaned servers).

## 5. Complete Windows Installer
The loose `KikkoderisoPrism.exe` runs the Python code of the repository it sits in; it is not enough on another PC. For a PC with nothing installed build the installer, which carries its own engine, Python and `llama-server`:

```bat
python installer/build_windows.py --runtime <llama.cpp folder> --vulkan <llama.cpp Vulkan folder> --embeddings <multilingual-e5-small folder>
```

- The script downloads nothing. The result is one `-setup.exe` in `release/installer/`.
- An installed Prism ignores the repository: any change to Python, TypeScript or Rust needs a new installer.
- Publishing a release or a tag needs the owner's explicit approval.
