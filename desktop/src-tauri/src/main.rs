#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod bundle;
mod chat;
mod guard;
mod history;
mod memory;
mod notify;

use std::{env, fs, sync::atomic::{AtomicBool, Ordering}, time::Duration};
use tauri::Manager;

static AUTORUN_CONSUMED: AtomicBool = AtomicBool::new(false);

#[tauri::command]
fn app_set_zoom(window: tauri::WebviewWindow, factor: f64) -> Result<f64, String> {
    let clamped = if factor.is_finite() { factor.clamp(0.6, 1.8) } else { 1.0 };
    window.set_zoom(clamped).map_err(|e| e.to_string())?;
    Ok(clamped)
}

#[tauri::command]
fn app_take_bench_autorun(app: tauri::AppHandle) -> Option<String> {
    if AUTORUN_CONSUMED.swap(true, Ordering::SeqCst) {
        return None;
    }
    if let Ok(val) = env::var("PRISM_BENCH_AUTORUN") {
        let trimmed = val.trim().to_owned();
        if !trimmed.is_empty() {
            return Some(trimmed);
        }
    }
    if let Ok(dir) = app.path().app_local_data_dir() {
        let marker = dir.join("bench_autorun.once");
        if let Ok(raw) = fs::read_to_string(&marker) {
            let _ = fs::remove_file(&marker);
            let trimmed = raw.trim().to_owned();
            if !trimmed.is_empty() {
                return Some(trimmed);
            }
        }
    }
    None
}

fn main() {
    let Some(only) = guard::OnlyOne::claim() else { return };
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(chat::ChatEngine::new())
        .manage(chat::github::GithubLogin::default())
        .manage(memory::MemorySidecar::new())
        .setup(|app| {
            only.answer(app.handle().clone());
            let handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let mut tick = tokio::time::interval(Duration::from_secs(15));
                loop {
                    tick.tick().await;
                    handle.state::<chat::ChatEngine>().maybe_auto_unload();
                }
            });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            app_set_zoom,
            app_take_bench_autorun,
            notify::app_notify,
            history::chats_load,
            history::chats_save,
            history::chats_keep_old,
            chat::chat_catalog,
            chat::chat_list_drafts,
            chat::chat_send,
            chat::chat_stop,
            chat::chat_unload,
            chat::chat_runtime_status,
            chat::chat_ensure_runtime,
            chat::chat_set_idle_unload,
            chat::chat_summarize,
            chat::chat_external_models,
            chat::attachments::chat_extract_attachment,
            chat::computer::computer_execute,
            chat::computer::computer_list_windows,
            chat::computer::computer_cursor_pos,
            chat::project::project_snapshot,
            chat::project::project_workspace,
            chat::project::project_read,
            chat::project::project_write,
            chat::project::project_attach,
            chat::project::project_export_pdf,
            chat::project::project_open_file,
            chat::project::project_reveal_in_explorer,
            chat::project::project_run_python,
            chat::github::github_login,
            chat::github::github_cancel_login,
            chat::github::github_repositories,
            chat::blender::blender_scene,
            chat::blender::blender_execute,
            memory::memory_status,
            memory::memory_ingest,
            memory::memory_retrieve,
            memory::memory_graph_state,
            memory::memory_reflect,
            memory::core_request,
            memory::core_binary
        ])
        .build(tauri::generate_context!())
        .expect("Could not start kikkoderiso Prism")
        .run(|app, event| {
            if matches!(event, tauri::RunEvent::Exit) {
                app.state::<chat::ChatEngine>().shutdown();
                app.state::<memory::MemorySidecar>().shutdown();
            }
        });
}
