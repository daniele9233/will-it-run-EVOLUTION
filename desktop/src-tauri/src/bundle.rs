//! Parts that travel inside the installed app: the Python engine and the interpreter that runs it.
//! A development build has neither next to it and keeps using the repository and the system Python.

use std::{
    env,
    ffi::OsString,
    path::{Path, PathBuf},
};

use tauri::{AppHandle, Manager};

const PYTHON: &str = if cfg!(windows) { "python/python.exe" } else { "python/bin/python3" };

fn engine_in(resources: &Path) -> Option<PathBuf> {
    let engine = resources.join("engine");
    engine.join("memory_engine").join("server.py").is_file().then_some(engine)
}

fn python_in(resources: &Path) -> Option<PathBuf> {
    Some(resources.join(PYTHON)).filter(|python| python.is_file())
}

/// Folder with `memory_engine/` and `prism_core/` shipped by the installer.
pub fn engine(app: &AppHandle) -> Option<PathBuf> {
    engine_in(&app.path().resource_dir().ok()?)
}

/// Interpreter shipped by the installer, with every library the engine needs.
pub fn python(app: &AppHandle) -> Option<PathBuf> {
    python_in(&app.path().resource_dir().ok()?)
}

/// PATH that lets `python` work in the agent's commands, or `None` when the person already has a Python.
/// Windows puts a `python.exe` in `WindowsApps` that only opens the Store: it does not count.
pub fn path_with_python(python: &Path, path: Option<OsString>) -> Option<OsString> {
    let folders: Vec<PathBuf> = path.as_deref().map(|value| env::split_paths(value).collect()).unwrap_or_default();
    let name = if cfg!(windows) { "python.exe" } else { "python3" };
    let installed = folders.iter().any(|folder| {
        !folder.to_string_lossy().to_ascii_lowercase().contains("windowsapps") && folder.join(name).is_file()
    });
    if installed {
        return None;
    }
    env::join_paths(std::iter::once(python.parent()?.to_path_buf()).chain(folders)).ok()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    struct Folder(PathBuf);
    impl Folder {
        fn new() -> Self {
            let path = std::env::temp_dir().join(format!("prism-bundle-{}", uuid::Uuid::new_v4().simple()));
            fs::create_dir_all(&path).unwrap();
            Self(path)
        }
        fn file(&self, relative: &str) -> PathBuf {
            let path = self.0.join(relative);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(&path, b"x").unwrap();
            path
        }
    }
    impl Drop for Folder {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn an_installed_app_finds_its_own_engine_and_python() {
        let app = Folder::new();
        app.file("engine/memory_engine/server.py");
        let python = app.file(PYTHON);
        assert_eq!(engine_in(&app.0), Some(app.0.join("engine")));
        assert_eq!(python_in(&app.0), Some(app.0.join(PYTHON)));
        assert!(python.is_file());
    }

    #[test]
    fn a_development_build_has_no_bundled_parts() {
        let app = Folder::new();
        app.file("memory_engine/server.py");
        assert_eq!(engine_in(&app.0), None);
        assert_eq!(python_in(&app.0), None);
    }

    #[test]
    fn commands_get_the_bundled_python_when_the_pc_has_none() {
        let app = Folder::new();
        let python = app.file(PYTHON);
        let store = Folder::new();
        store.file("Microsoft/WindowsApps/python.exe");
        let alias = store.0.join("Microsoft").join("WindowsApps");
        let path = std::env::join_paths([&alias]).unwrap();

        let found = path_with_python(&python, Some(path)).expect("a new PATH");
        let folders: Vec<_> = std::env::split_paths(&found).collect();
        assert_eq!(folders, [python.parent().unwrap().to_path_buf(), alias]);
    }

    #[test]
    fn the_python_installed_by_the_person_wins() {
        let app = Folder::new();
        let python = app.file(PYTHON);
        let own = Folder::new();
        own.file(if cfg!(windows) { "python.exe" } else { "python3" });
        let path = std::env::join_paths([&own.0]).unwrap();
        assert_eq!(path_with_python(&python, Some(path)), None);
    }
}
