//! The chats of the person, one file each: whatever happens to a file costs one chat at most, never the others.

use std::{
    fs::{self, File},
    io::{self, Write},
    path::{Path, PathBuf},
    sync::Mutex,
};

use serde::Serialize;
use serde_json::Value;
use tauri::{AppHandle, Manager};

/// One writer at a time: the same chat may be saved twice in a row.
static WRITING: Mutex<()> = Mutex::new(());

#[derive(Default, Serialize)]
pub struct Loaded {
    chats: Vec<Value>,
    /// Chats whose file cannot be read any more. The file stays on disk, renamed.
    lost: usize,
}

/// Where Prism keeps what belongs to the person.
pub fn data_dir(app: &AppHandle) -> Result<PathBuf, String> {
    match std::env::var_os("PRISM_DATA_DIR").filter(|dir| !dir.is_empty()) {
        Some(dir) => Ok(dir.into()),
        None => app.path().app_local_data_dir().map_err(|e| e.to_string()),
    }
}

fn name_of(id: &str) -> Option<String> {
    let safe = (1..=80).contains(&id.len()) && id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_');
    safe.then(|| format!("{id}.json"))
}

fn read(path: &Path) -> Option<Value> {
    serde_json::from_slice::<Value>(&fs::read(path).ok()?).ok().filter(|chat| chat.get("id").is_some_and(Value::is_string))
}

fn load(folder: &Path) -> io::Result<Loaded> {
    let mut found = Loaded::default();
    if !folder.is_dir() { return Ok(found); }
    let mut names: Vec<String> = fs::read_dir(folder)?.flatten()
        .filter_map(|entry| entry.file_name().into_string().ok())
        .filter_map(|name| name.strip_suffix(".bak").unwrap_or(&name).strip_suffix(".json").map(str::to_owned))
        .collect();
    names.sort();
    names.dedup();
    for name in names {
        let (file, previous) = (folder.join(format!("{name}.json")), folder.join(format!("{name}.json.bak")));
        if let Some(chat) = read(&file) { found.chats.push(chat); continue; }
        if file.exists() { let _ = fs::rename(&file, folder.join(format!("{name}.damaged"))); }
        match read(&previous) {
            Some(chat) => { let _ = fs::copy(&previous, &file); found.chats.push(chat); }
            None => found.lost += 1,
        }
    }
    Ok(found)
}

/// The new text takes the place of the old one only when it is whole on disk.
pub fn replace(path: &Path, bytes: &[u8]) -> io::Result<()> {
    let draft = path.with_extension("tmp");
    let written = File::create(&draft).and_then(|mut file| { file.write_all(bytes)?; file.sync_all() });
    if let Err(error) = written.and_then(|()| {
        if path.exists() {
            let mut previous = path.as_os_str().to_owned();
            previous.push(".bak");
            fs::rename(path, previous)?;
        }
        fs::rename(&draft, path)
    }) {
        let _ = fs::remove_file(&draft);
        return Err(error);
    }
    Ok(())
}

fn save(folder: &Path, chats: &[Value], removed: &[String]) -> io::Result<()> {
    fs::create_dir_all(folder)?;
    for chat in chats {
        let name = chat["id"].as_str().and_then(name_of).ok_or(io::ErrorKind::InvalidInput)?;
        replace(&folder.join(name), &serde_json::to_vec(chat)?)?;
    }
    for name in removed.iter().filter_map(|id| name_of(id)) {
        for file in [folder.join(&name), folder.join(format!("{name}.bak"))] {
            match fs::remove_file(file) {
                Err(error) if error.kind() != io::ErrorKind::NotFound => return Err(error),
                _ => {}
            }
        }
    }
    Ok(())
}

async fn on_disk<T: Send + 'static>(app: AppHandle, work: impl FnOnce(&Path) -> io::Result<T> + Send + 'static) -> Result<T, String> {
    let folder = data_dir(&app)?.join("chats");
    tauri::async_runtime::spawn_blocking(move || {
        let _alone = WRITING.lock().unwrap_or_else(|broken| broken.into_inner());
        work(&folder)
    }).await.map_err(|e| e.to_string())?.map_err(|e| match e.kind() {
        io::ErrorKind::StorageFull => "disk_full".to_owned(),
        _ => e.to_string(),
    })
}

#[tauri::command]
pub async fn chats_load(app: AppHandle) -> Result<Loaded, String> {
    on_disk(app, load).await
}

#[tauri::command]
pub async fn chats_save(app: AppHandle, chats: Vec<Value>, removed: Vec<String>) -> Result<(), String> {
    on_disk(app, move |folder| save(folder, &chats, &removed)).await
}

/// The list of the older versions, kept as it was before it becomes files.
#[tauri::command]
pub async fn chats_keep_old(app: AppHandle, raw: String) -> Result<(), String> {
    on_disk(app, move |folder| {
        fs::create_dir_all(folder)?;
        replace(&folder.join("before-files.old"), raw.as_bytes())
    }).await
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn folder() -> PathBuf {
        std::env::temp_dir().join(format!("prism-chats-{}", uuid::Uuid::new_v4().simple()))
    }

    fn titles(folder: &Path) -> Vec<String> {
        load(folder).unwrap().chats.iter().map(|chat| chat["title"].as_str().unwrap().to_owned()).collect()
    }

    #[test]
    fn hundreds_of_chats_come_back_and_only_the_removed_ones_go() {
        let dir = folder();
        let chats: Vec<Value> = (100..400).map(|n| json!({"id": format!("chat-{n}"), "title": format!("chat {n}")})).collect();
        save(&dir, &chats, &[]).unwrap();
        save(&dir, &[], &["chat-100".into(), "never-existed".into(), "../outside".into()]).unwrap();
        let found = titles(&dir);
        assert_eq!((found.len(), found[0].as_str()), (299, "chat 101"));
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn a_damaged_file_gives_back_the_version_before_and_spares_the_others() {
        let dir = folder();
        save(&dir, &[json!({"id": "a", "title": "a prima"}), json!({"id": "b", "title": "b"}), json!({"id": "c", "title": "c"})], &[]).unwrap();
        save(&dir, &[json!({"id": "a", "title": "a dopo"})], &[]).unwrap();
        fs::write(dir.join("a.json"), "{\"id\": \"a\", \"tit").unwrap();
        fs::write(dir.join("c.json"), "").unwrap();
        let found = load(&dir).unwrap();
        assert_eq!((found.chats.len(), found.lost), (2, 1));
        assert_eq!(titles(&dir), ["a prima", "b"]);
        assert!(dir.join("c.damaged").exists());
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn a_chat_cannot_be_written_outside_its_folder() {
        let dir = folder();
        for id in ["../x", "a/b", "", "C:x"] {
            assert!(save(&dir, &[json!({"id": id})], &[]).is_err(), "{id}");
        }
        fs::remove_dir_all(dir).unwrap();
    }
}
