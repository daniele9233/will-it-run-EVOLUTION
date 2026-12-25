//! A notice of the system when Prism finishes, or needs an answer, while another window is in use.

use std::process::{Command, Stdio};

/// Windows shows notices only of registered apps. A copy of Prism that was never installed registers itself here.
#[cfg(windows)]
const TOAST: &str = "$id = 'com.kikkoderiso.prism'
$key = \"HKCU:\\Software\\Classes\\AppUserModelId\\$id\"
if (-not (Test-Path $key)) { New-Item $key -Force | Out-Null; New-ItemProperty $key -Name DisplayName -Value 'Prism' -Force | Out-Null }
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$text = $xml.GetElementsByTagName('text')
$null = $text.Item(0).AppendChild($xml.CreateTextNode($env:PRISM_NOTICE_TITLE))
$null = $text.Item(1).AppendChild($xml.CreateTextNode($env:PRISM_NOTICE_BODY))
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show([Windows.UI.Notifications.ToastNotification]::new($xml))";

/// The words never become part of a command: they may come from a model.
fn notice(title: &str, body: &str) -> Command {
    let words = |text: &str, most: usize| text.chars().filter(|c| !c.is_control()).take(most).collect::<String>();
    let (title, body) = (words(title, 100), words(body, 300));
    #[cfg(windows)]
    let command = {
        use std::os::windows::process::CommandExt;
        let mut command = Command::new("powershell");
        command.args(["-NoProfile", "-NonInteractive", "-Command", TOAST])
            .env("PRISM_NOTICE_TITLE", title).env("PRISM_NOTICE_BODY", body).creation_flags(0x0800_0000);
        command
    };
    #[cfg(target_os = "macos")]
    let command = {
        let mut command = Command::new("osascript");
        command.args(["-e", "on run argv", "-e", "display notification (item 2 of argv) with title (item 1 of argv)", "-e", "end run"])
            .args([title, body]);
        command
    };
    #[cfg(not(any(windows, target_os = "macos")))]
    let command = {
        let mut command = Command::new("notify-send");
        command.args(["--app-name", "Prism", "--"]).args([title, body]);
        command
    };
    command
}

/// Tell the person, unless they are already looking at Prism.
#[tauri::command]
pub async fn app_notify(window: tauri::WebviewWindow, title: String, body: String) -> Result<bool, String> {
    if window.is_focused().unwrap_or(false) { return Ok(false); }
    let _ = window.request_user_attention(Some(tauri::UserAttentionType::Informational));
    tauri::async_runtime::spawn_blocking(move || {
        notice(&title, &body).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).status().map(|status| status.success())
    }).await.map_err(|e| e.to_string())?.map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_notice_carries_its_words_apart_from_the_command() {
        let command = notice("Finito \"$(calc)\"", "riga 'uno'; Remove-Item x\0");
        let line = format!("{:?}", command.get_args().collect::<Vec<_>>());
        if cfg!(windows) {
            assert!(!line.contains("calc") && !line.contains("Remove-Item"), "{line}");
            let words: Vec<_> = command.get_envs().filter_map(|(_, value)| value?.to_str()).collect();
            assert!(words.contains(&"riga 'uno'; Remove-Item x"), "{words:?}");
        }
    }
}
