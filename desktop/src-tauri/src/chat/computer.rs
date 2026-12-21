use std::{
    env,
    path::{Path, PathBuf},
    process::{Command as StdCommand, Stdio},
    time::Duration,
};

use serde::{Deserialize, Serialize};
use tokio::{process::Command, time::timeout};
use walkdir::WalkDir;

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ComputerAction {
    pub action: String,
    #[serde(default)]
    pub target: String,
    #[serde(default)]
    pub args: Vec<String>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ComputerActionResult {
    pub success: bool,
    pub action: String,
    pub target: String,
    pub summary: String,
    pub output: String,
}

fn percent_encode(input: &str) -> String {
    let mut out = String::with_capacity(input.len() * 2);
    for b in input.bytes() {
        if b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.' | b'~') {
            out.push(b as char);
        } else if b == b' ' {
            out.push('+');
        } else {
            out.push_str(&format!("%{:02X}", b));
        }
    }
    out
}

#[cfg(windows)]
fn resolve_chrome_exe() -> Option<PathBuf> {
    let mut candidates = vec![
        PathBuf::from(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        PathBuf::from(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    ];
    if let Some(local) = env::var_os("LOCALAPPDATA") {
        candidates.push(PathBuf::from(local).join(r"Google\Chrome\Application\chrome.exe"));
    }
    candidates.into_iter().find(|p| p.is_file())
}

#[cfg(windows)]
fn resolve_blender_exe() -> Option<PathBuf> {
    for key in ["PRISM_BLENDER", "WILLITRUN_BLENDER"] {
        if let Some(val) = env::var_os(key) {
            let p = PathBuf::from(val);
            if p.is_file() { return Some(p); }
        }
    }
    let mut roots = Vec::new();
    for env_key in ["ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"] {
        if let Some(base) = env::var_os(env_key) {
            let base = PathBuf::from(base);
            roots.push(base.join("Blender Foundation"));
            roots.push(base.join("Programs").join("Blender Foundation"));
        }
    }
    let mut versioned = Vec::new();
    for root in roots {
        if let Ok(rd) = std::fs::read_dir(root) {
            for entry in rd.flatten() {
                let cand = entry.path().join("blender.exe");
                if cand.is_file() {
                    versioned.push(cand);
                }
            }
        }
    }
    versioned.sort();
    if let Some(latest) = versioned.pop() {
        return Some(latest);
    }
    let mut fallbacks = vec![
        PathBuf::from(r"D:\programms\Blender\blender.exe"),
        PathBuf::from(r"C:\Blender\blender.exe"),
    ];
    if let Some(profile) = env::var_os("USERPROFILE") {
        fallbacks.push(PathBuf::from(profile).join(r"scoop\apps\blender\current\blender.exe"));
    }
    if let Some(pf86) = env::var_os("ProgramFiles(x86)") {
        fallbacks.push(PathBuf::from(pf86).join(r"Steam\steamapps\common\Blender\blender.exe"));
    }
    fallbacks.into_iter().find(|p| p.is_file())
}

#[cfg(windows)]
fn resolve_known_app(normalized: &str) -> Option<(String, Option<PathBuf>)> {
    match normalized {
        "chrome" | "google chrome" | "googlechrome" | "browser chrome" => {
            Some(("Google Chrome".into(), resolve_chrome_exe().or_else(|| Some(PathBuf::from("chrome")))))
        }
        "edge" | "microsoft edge" | "msedge" => Some(("Microsoft Edge".into(), Some(PathBuf::from("msedge")))),
        "firefox" | "mozilla firefox" => Some(("Mozilla Firefox".into(), Some(PathBuf::from("firefox")))),
        "notepad" | "blocco note" | "blocconote" => Some(("Blocco note".into(), Some(PathBuf::from("notepad.exe")))),
        "calc" | "calculator" | "calcolatrice" => Some(("Calcolatrice".into(), Some(PathBuf::from("calc.exe")))),
        "explorer" | "file explorer" | "esplora file" | "esplora risorse" => {
            Some(("Esplora file".into(), Some(PathBuf::from("explorer.exe"))))
        }
        "paint" | "mspaint" => Some(("Paint".into(), Some(PathBuf::from("mspaint.exe")))),
        "cmd" | "prompt" | "prompt dei comandi" | "command prompt" => {
            Some(("Prompt dei comandi".into(), Some(PathBuf::from("cmd.exe"))))
        }
        "powershell" | "terminal" | "terminale" | "windows terminal" => {
            Some(("Terminale".into(), Some(PathBuf::from("wt.exe"))))
        }
        "task manager" | "taskmgr" | "gestione attivita" | "gestione attività" => {
            Some(("Gestione attività".into(), Some(PathBuf::from("taskmgr.exe"))))
        }
        "settings" | "impostazioni" | "impostazioni di windows" => {
            Some(("Impostazioni".into(), Some(PathBuf::from("ms-settings:"))))
        }
        "vscode" | "vs code" | "visual studio code" | "code" => {
            Some(("Visual Studio Code".into(), Some(PathBuf::from("code"))))
        }
        "blender" => {
            Some(("Blender".into(), resolve_blender_exe().or_else(|| Some(PathBuf::from("blender")))))
        }
        "word" | "microsoft word" => Some(("Microsoft Word".into(), Some(PathBuf::from("winword")))),
        "excel" | "microsoft excel" => Some(("Microsoft Excel".into(), Some(PathBuf::from("excel")))),
        "powerpoint" | "microsoft powerpoint" => Some(("Microsoft PowerPoint".into(), Some(PathBuf::from("powerpnt")))),
        "outlook" | "microsoft outlook" => Some(("Microsoft Outlook".into(), Some(PathBuf::from("outlook")))),
        "spotify" => Some(("Spotify".into(), Some(PathBuf::from("spotify:")))),
        "discord" => Some(("Discord".into(), Some(PathBuf::from("discord:")))),
        "steam" => Some(("Steam".into(), Some(PathBuf::from("steam:")))),
        "vlc" | "vlc media player" => Some(("VLC".into(), Some(PathBuf::from("vlc")))),
        _ => None,
    }
}

#[cfg(windows)]
fn find_start_menu_shortcut(query: &str) -> Option<PathBuf> {
    let needle = query.trim().to_ascii_lowercase();
    if needle.len() < 2 { return None; }
    let mut roots = Vec::new();
    if let Some(pd) = env::var_os("ProgramData") {
        roots.push(PathBuf::from(pd).join(r"Microsoft\Windows\Start Menu\Programs"));
    }
    if let Some(ad) = env::var_os("APPDATA") {
        roots.push(PathBuf::from(ad).join(r"Microsoft\Windows\Start Menu\Programs"));
    }
    let mut best: Option<(usize, PathBuf)> = None;
    for root in roots {
        if !root.is_dir() { continue; }
        for entry in WalkDir::new(root).max_depth(4).into_iter().flatten() {
            if !entry.file_type().is_file() { continue; }
            let path = entry.path();
            if !path.extension().and_then(|e| e.to_str()).is_some_and(|e| e.eq_ignore_ascii_case("lnk")) {
                continue;
            }
            let stem = path.file_stem().and_then(|s| s.to_str()).unwrap_or_default().to_ascii_lowercase();
            if stem == needle {
                return Some(path.to_path_buf());
            }
            if stem.contains(&needle) {
                let score = stem.len() - needle.len();
                if best.as_ref().is_none_or(|(b, _)| score < *b) {
                    best = Some((score, path.to_path_buf()));
                }
            }
        }
    }
    best.map(|(_, p)| p)
}

#[cfg(windows)]
fn spawn_detached_exe(exe: &Path, args: &[String]) -> Result<(), String> {
    use std::os::windows::process::CommandExt;
    const DETACHED_PROCESS: u32 = 0x0000_0008;
    const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;
    StdCommand::new(exe)
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .creation_flags(DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP)
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("Impossibile avviare {}: {e}", exe.display()))
}

#[cfg(windows)]
fn shell_start(target: &str, args: &[String]) -> Result<(), String> {
    use std::os::windows::process::CommandExt;
    let mut cmd = StdCommand::new("cmd");
    cmd.args(["/C", "start", "", target]);
    for arg in args {
        cmd.arg(arg);
    }
    cmd.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null())
        .creation_flags(0x0800_0000);
    let status = cmd.status().map_err(|e| format!("Avvio shell fallito: {e}"))?;
    if status.success() {
        Ok(())
    } else {
        Err(format!("Windows non ha trovato l'applicazione o la risorsa «{target}»."))
    }
}

fn expand_user_path(raw: &str) -> PathBuf {
    let trimmed = raw.trim().trim_matches('"');
    let home = env::var_os("USERPROFILE")
        .or_else(|| env::var_os("HOME"))
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."));
    match trimmed.to_ascii_lowercase().as_str() {
        "desktop" | "scrivania" => return home.join("Desktop"),
        "documents" | "documenti" => return home.join("Documents"),
        "downloads" | "download" => return home.join("Downloads"),
        "pictures" | "immagini" => return home.join("Pictures"),
        "home" | "~" => return home,
        _ => {}
    }
    if let Some(rest) = trimmed.strip_prefix("~/").or_else(|| trimmed.strip_prefix("~\\")) {
        return home.join(rest);
    }
    PathBuf::from(trimmed)
}

#[tauri::command]
pub async fn computer_execute(action: ComputerAction) -> Result<ComputerActionResult, String> {
    let kind = action.action.trim().to_ascii_lowercase();
    let target = action.target.trim().to_owned();
    let args: Vec<String> = action.args.into_iter().take(8).collect();

    match kind.as_str() {
        "open_app" | "launch" => {
            if target.is_empty() || target.len() > 260 {
                return Err("Specifica il nome dell'applicazione da aprire.".into());
            }
            let normalized = target.to_ascii_lowercase();
            #[cfg(windows)]
            {
                if let Some((label, resolved)) = resolve_known_app(&normalized) {
                    if let Some(exe) = resolved {
                        if exe.is_file() {
                            spawn_detached_exe(&exe, &args)?;
                        } else {
                            let target_str = exe.to_string_lossy().to_string();
                            if shell_start(&target_str, &args).is_err() {
                                if let Some(lnk) = find_start_menu_shortcut(&normalized) {
                                    shell_start(&lnk.to_string_lossy(), &args)?;
                                } else {
                                    return Err(format!("Applicazione «{label}» non trovata su questo PC."));
                                }
                            }
                        }
                        return Ok(ComputerActionResult {
                            success: true,
                            action: "open_app".into(),
                            target: label.clone(),
                            summary: format!("Aperto {label}"),
                            output: String::new(),
                        });
                    }
                }
                let direct = Path::new(&target);
                if direct.is_file() {
                    spawn_detached_exe(direct, &args)?;
                } else if let Some(lnk) = find_start_menu_shortcut(&normalized) {
                    shell_start(&lnk.to_string_lossy(), &args)?;
                } else {
                    shell_start(&target, &args)?;
                }
                Ok(ComputerActionResult {
                    success: true,
                    action: "open_app".into(),
                    target: target.clone(),
                    summary: format!("Aperto {target}"),
                    output: String::new(),
                })
            }
            #[cfg(not(windows))]
            {
                let opener = if cfg!(target_os = "macos") { "open" } else { "xdg-open" };
                StdCommand::new(opener).arg(&target).spawn().map_err(|e| e.to_string())?;
                Ok(ComputerActionResult {
                    success: true,
                    action: "open_app".into(),
                    target: target.clone(),
                    summary: format!("Aperto {target}"),
                    output: String::new(),
                })
            }
        }
        "open_url" => {
            let url = if target.starts_with("http://") || target.starts_with("https://") {
                target.clone()
            } else if !target.is_empty() && !target.contains(' ') && target.contains('.') {
                format!("https://{target}")
            } else {
                return Err("Indirizzo web non valido.".into());
            };
            #[cfg(windows)]
            {
                if let Some(chrome) = resolve_chrome_exe() {
                    spawn_detached_exe(&chrome, &[url.clone()])?;
                } else {
                    shell_start(&url, &[])?;
                }
            }
            #[cfg(not(windows))]
            {
                let opener = if cfg!(target_os = "macos") { "open" } else { "xdg-open" };
                StdCommand::new(opener).arg(&url).spawn().map_err(|e| e.to_string())?;
            }
            Ok(ComputerActionResult {
                success: true,
                action: "open_url".into(),
                target: url.clone(),
                summary: format!("Aperto {url}"),
                output: String::new(),
            })
        }
        "search_web" => {
            if target.is_empty() {
                return Err("Specifica cosa cercare sul web.".into());
            }
            let url = format!("https://www.google.com/search?q={}", percent_encode(&target));
            #[cfg(windows)]
            {
                if let Some(chrome) = resolve_chrome_exe() {
                    spawn_detached_exe(&chrome, &[url.clone()])?;
                } else {
                    shell_start(&url, &[])?;
                }
            }
            #[cfg(not(windows))]
            {
                let opener = if cfg!(target_os = "macos") { "open" } else { "xdg-open" };
                StdCommand::new(opener).arg(&url).spawn().map_err(|e| e.to_string())?;
            }
            Ok(ComputerActionResult {
                success: true,
                action: "search_web".into(),
                target: target.clone(),
                summary: format!("Ricerca su Google: «{target}»"),
                output: url,
            })
        }
        "open_path" => {
            let resolved = expand_user_path(&target);
            if !resolved.exists() {
                return Err(format!("Percorso non trovato: {}", resolved.display()));
            }
            #[cfg(windows)]
            {
                use std::os::windows::process::CommandExt;
                StdCommand::new("explorer.exe")
                    .arg(&resolved)
                    .creation_flags(0x0800_0000)
                    .spawn()
                    .map_err(|e| e.to_string())?;
            }
            #[cfg(not(windows))]
            {
                let opener = if cfg!(target_os = "macos") { "open" } else { "xdg-open" };
                StdCommand::new(opener).arg(&resolved).spawn().map_err(|e| e.to_string())?;
            }
            let shown = resolved.to_string_lossy().to_string();
            Ok(ComputerActionResult {
                success: true,
                action: "open_path".into(),
                target: shown.clone(),
                summary: format!("Aperto {shown}"),
                output: String::new(),
            })
        }
        "run_command" => {
            if target.is_empty() || target.len() > 8000 {
                return Err("Comando vuoto o troppo lungo.".into());
            }
            #[cfg(windows)]
            let mut cmd = {
                let mut c = Command::new("powershell.exe");
                c.args(["-NoProfile", "-NonInteractive", "-Command", &target]);
                c.creation_flags(0x0800_0000);
                c
            };
            #[cfg(not(windows))]
            let mut cmd = {
                let mut c = Command::new("sh");
                c.args(["-c", &target]);
                c
            };
            cmd.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped()).kill_on_drop(true);
            let out = timeout(Duration::from_secs(30), cmd.output())
                .await
                .map_err(|_| "Il comando ha superato il timeout di 30 secondi.".to_owned())?
                .map_err(|e| format!("Impossibile eseguire il comando: {e}"))?;
            let stdout = String::from_utf8_lossy(&out.stdout).trim().chars().take(4000).collect::<String>();
            let stderr = String::from_utf8_lossy(&out.stderr).trim().chars().take(2000).collect::<String>();
            let combined = match (stdout.is_empty(), stderr.is_empty()) {
                (false, true) => stdout,
                (true, false) => stderr,
                (false, false) => format!("{stdout}\n{stderr}"),
                (true, true) => String::new(),
            };
            let ok = out.status.success();
            Ok(ComputerActionResult {
                success: ok,
                action: "run_command".into(),
                target,
                summary: if ok { "Comando eseguito sul PC".into() } else { "Comando terminato con errore".into() },
                output: combined,
            })
        }
        _ => Err(format!("Azione computer non supportata: {kind}")),
    }
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DesktopWindowInfo {
    pub hwnd: isize,
    pub pid: u32,
    pub title: String,
    pub bbox: [i32; 4],
    pub is_foreground: bool,
}

#[cfg(windows)]
mod win32_native {
    use super::DesktopWindowInfo;
    use std::ffi::c_void;

    #[repr(C)]
    pub struct Rect {
        pub left: i32,
        pub top: i32,
        pub right: i32,
        pub bottom: i32,
    }

    #[repr(C)]
    pub struct Point {
        pub x: i32,
        pub y: i32,
    }

    type EnumWindowsProc = unsafe extern "system" fn(isize, isize) -> i32;

    #[link(name = "user32")]
    extern "system" {
        fn EnumWindows(cb: EnumWindowsProc, lparam: isize) -> i32;
        fn IsWindowVisible(hwnd: isize) -> i32;
        fn GetWindowTextLengthW(hwnd: isize) -> i32;
        fn GetWindowTextW(hwnd: isize, buf: *mut u16, max_count: i32) -> i32;
        fn GetWindowRect(hwnd: isize, rect: *mut Rect) -> i32;
        fn GetForegroundWindow() -> isize;
        fn GetWindowThreadProcessId(hwnd: isize, pid: *mut u32) -> u32;
        fn GetCursorPos(pt: *mut Point) -> i32;
    }

    struct EnumState {
        fg: isize,
        out: Vec<DesktopWindowInfo>,
    }

    unsafe extern "system" fn enum_cb(hwnd: isize, lparam: isize) -> i32 {
        let state = &mut *(lparam as *mut c_void as *mut EnumState);
        if IsWindowVisible(hwnd) == 0 {
            return 1;
        }
        let len = GetWindowTextLengthW(hwnd);
        if len <= 0 {
            return 1;
        }
        let mut buf = vec![0u16; (len as usize) + 1];
        let copied = GetWindowTextW(hwnd, buf.as_mut_ptr(), buf.len() as i32);
        if copied <= 0 {
            return 1;
        }
        let title = String::from_utf16_lossy(&buf[..copied as usize]).trim().to_owned();
        if title.is_empty() {
            return 1;
        }
        let mut rect = Rect { left: 0, top: 0, right: 0, bottom: 0 };
        if GetWindowRect(hwnd, &mut rect) == 0 {
            return 1;
        }
        if (rect.right - rect.left) < 40 || (rect.bottom - rect.top) < 30 {
            return 1;
        }
        let mut pid: u32 = 0;
        GetWindowThreadProcessId(hwnd, &mut pid);
        state.out.push(DesktopWindowInfo {
            hwnd,
            pid,
            title: title.chars().take(160).collect(),
            bbox: [rect.left, rect.top, rect.right, rect.bottom],
            is_foreground: hwnd == state.fg,
        });
        1
    }

    pub fn list_windows() -> Vec<DesktopWindowInfo> {
        let mut state = EnumState {
            fg: unsafe { GetForegroundWindow() },
            out: Vec::new(),
        };
        unsafe {
            EnumWindows(enum_cb, (&mut state as *mut EnumState) as isize);
        }
        state.out.sort_by(|a, b| (!a.is_foreground).cmp(&!b.is_foreground).then_with(|| a.title.cmp(&b.title)));
        state.out.truncate(60);
        state.out
    }

    pub fn cursor_pos() -> [i32; 2] {
        let mut pt = Point { x: 0, y: 0 };
        unsafe {
            GetCursorPos(&mut pt);
        }
        [pt.x, pt.y]
    }
}

#[tauri::command]
pub async fn computer_list_windows() -> Result<Vec<DesktopWindowInfo>, String> {
    #[cfg(windows)]
    {
        Ok(win32_native::list_windows())
    }
    #[cfg(target_os = "macos")]
    {
        let out = StdCommand::new("osascript")
            .args([
                "-e",
                r#"tell application "System Events" to get name of every window of (every process whose visible is true)"#,
            ])
            .output()
            .map_err(|e| e.to_string())?;
        let text = String::from_utf8_lossy(&out.stdout);
        let wins = text
            .split(',')
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .enumerate()
            .map(|(i, title)| DesktopWindowInfo {
                hwnd: (i + 1) as isize,
                pid: 0,
                title: title.chars().take(160).collect(),
                bbox: [0, 0, 1280, 800],
                is_foreground: i == 0,
            })
            .collect();
        Ok(wins)
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        Ok(Vec::new())
    }
}

#[tauri::command]
pub async fn computer_cursor_pos() -> Result<[i32; 2], String> {
    #[cfg(windows)]
    {
        Ok(win32_native::cursor_pos())
    }
    #[cfg(not(windows))]
    {
        Ok([0, 0])
    }
}
