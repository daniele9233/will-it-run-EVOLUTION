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

## 4. Trying a Loose Exe
> **Critical:** never launch the app directly via PowerShell `Start-Process` inside tool commands — the tool's Job Object terminates direct child processes on command exit. Detach via `explorer.exe`.

1. Copy the built exe to a new folder under `release/` and check that the `SHA-256` hashes match.
2. To leave the owner's data alone set `PRISM_DATA_DIR`, `PRISM_MEMORY_DB` and `WEBVIEW2_USER_DATA_FOLDER` to folders of your own. Chats that create files still use the real `workspaces/` folder: remove only what the test created.
3. Stop only the processes you started. After closing, `llama-server` must not be running.

## 5. Complete Windows Installer
The loose `KikkoderisoPrism.exe` runs the Python code of the repository it sits in; it is not enough on another PC. For a PC with nothing installed build the installer, which carries its own engine, Python and `llama-server`:

```bat
python installer/build_windows.py --runtime <llama.cpp folder> --vulkan <llama.cpp Vulkan folder> --embeddings <multilingual-e5-small folder>
```

- The script downloads nothing. The result is one `-setup.exe` in `release/installer/`.
- An installed Prism ignores the repository: any change to Python, TypeScript or Rust needs a new installer.
- Desktop and Start menu shortcuts open the installed Prism, not the exe files in `release/`.

## 6. Releasing a Version
1. Set the version in `desktop/package.json`, `desktop/package-lock.json`, `desktop/src-tauri/tauri.conf.json`, `Cargo.toml` and `Cargo.lock`.
2. Update `CHANGELOG.md`, `README.md`, `PRISM_HANDOFF.md`, `docs/` and add `docs/RELEASE_v<version>.md` (also in `.gitignore`) and its cover in `assets/`. `installer/tests/` fails while versions differ.
3. Run every check in section 1 and the Rust tests, build the installer and install it once before publishing.
4. Tag `v<version>` and attach the installer and `SHA256SUMS.txt` to the GitHub release.
- Publishing a release or a tag needs the owner's explicit approval.
