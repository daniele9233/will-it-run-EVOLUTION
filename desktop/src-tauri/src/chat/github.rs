use std::{io::ErrorKind, process::Stdio, time::Duration};

use serde::{Deserialize, Serialize};
use serde_json::Value;
use tauri::{ipc::Channel, State};
use tokio::{io::{AsyncBufReadExt, BufReader}, process::Command, sync::{Mutex, Notify}, time::timeout};

#[derive(Default)]
pub struct GithubLogin {
    active: Mutex<()>,
    cancel: Notify,
}

#[derive(Deserialize, Serialize)]
pub struct Repository {
    full_name: String,
    private: bool,
}

fn command() -> Command {
    let mut command = Command::new("gh");
    command.env_remove("GH_TOKEN").env_remove("GITHUB_TOKEN")
        .env("GH_PROMPT_DISABLED", "1")
        .env("GH_NO_UPDATE_NOTIFIER", "1")
        .env("NO_COLOR", "1")
        .stdin(Stdio::null())
        .kill_on_drop(true);
    #[cfg(windows)]
    command.creation_flags(0x0800_0000);
    command
}

fn command_error(error: std::io::Error) -> String {
    if error.kind() == ErrorKind::NotFound { "github_cli_missing".into() }
    else { "github_request_failed".into() }
}

pub async fn api(endpoint: &str, paginate: bool) -> Result<Value, String> {
    let mut command = command();
    command.args(["api", "--hostname", "github.com", "--method", "GET", endpoint]);
    if paginate {
        command.args(["--paginate", "--slurp"]);
    }
    let output = timeout(Duration::from_secs(45), command.output()).await
        .map_err(|_| "github_request_failed")?.map_err(command_error)?;
    if !output.status.success() {
        let error = String::from_utf8_lossy(&output.stderr);
        if error.contains("HTTP 401") || error.contains("gh auth login") || error.contains("GH_TOKEN") {
            return Err("github_login_required".into());
        }
        return Err("github_request_failed".into());
    }
    serde_json::from_slice(&output.stdout).map_err(|_| "github_request_failed".into())
}

#[tauri::command]
pub async fn github_repositories() -> Result<Vec<Repository>, String> {
    let pages = api("user/repos?per_page=100&affiliation=owner,collaborator,organization_member&sort=full_name", true).await?;
    let pages: Vec<Vec<Repository>> = serde_json::from_value(pages).map_err(|_| "github_request_failed")?;
    Ok(pages.into_iter().flatten().collect())
}

fn device_code(line: &str) -> Option<&str> {
    let (_, value) = line.split_once("one-time code:")?;
    let code = value.trim();
    let (left, right) = code.split_once('-')?;
    (left.len() == 4 && right.len() == 4 && left.bytes().chain(right.bytes())
        .all(|byte| byte.is_ascii_uppercase() || byte.is_ascii_digit())).then_some(code)
}

fn open_device_login() -> Result<(), String> {
    let opener = if cfg!(windows) { "explorer.exe" }
        else if cfg!(target_os = "macos") { "open" }
        else { "xdg-open" };
    Command::new(opener).arg("https://github.com/login/device")
        .spawn().map_err(|_| "github_browser_failed")?;
    Ok(())
}

#[tauri::command]
pub async fn github_login(login: State<'_, GithubLogin>, events: Channel<String>) -> Result<(), String> {
    let cancelled = login.cancel.notified();
    let _guard = login.active.try_lock().map_err(|_| "github_login_busy")?;
    let mut child = command().args(["auth", "login", "--hostname", "github.com", "--web"])
        .stdout(Stdio::null()).stderr(Stdio::piped()).spawn().map_err(command_error)?;
    let stderr = child.stderr.take().ok_or("github_login_failed")?;
    let mut lines = BufReader::new(stderr).lines();
    let oauth = async {
        while let Some(line) = lines.next_line().await.map_err(command_error)? {
            if let Some(code) = device_code(&line) {
                events.send(code.to_owned()).map_err(|_| "github_login_failed")?;
                open_device_login()?;
            }
        }
        if child.wait().await.map_err(command_error)?.success() {
            Ok(())
        } else {
            Err("github_login_failed".to_owned())
        }
    };
    tokio::select! {
        _ = cancelled => Err("github_login_cancelled".into()),
        result = timeout(Duration::from_secs(900), oauth) => result.map_err(|_| "github_login_failed".to_owned())?,
    }
}

#[tauri::command]
pub fn github_cancel_login(login: State<'_, GithubLogin>) {
    login.cancel.notify_waiters();
}
