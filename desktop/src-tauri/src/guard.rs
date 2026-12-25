//! Prism runs once, and nothing it started outlives it, even when it is closed by force.

use std::{
    env,
    ffi::OsString,
    fs::{self, File, TryLockError},
    hash::{DefaultHasher, Hash, Hasher},
    io::Write,
    net::{Ipv4Addr, TcpListener, TcpStream},
    path::PathBuf,
};

use tauri::{AppHandle, Manager};

/// Without dots: `with_extension` would take what follows the last one for an extension and drop it.
const NAME: &str = "kikkoderiso-prism";

/// The place of this copy of Prism: another one waits for it to end.
pub struct OnlyOne {
    _lock: Option<File>,
    calls: Option<TcpListener>,
}

/// Two copies with different data may live together: it is how Prism is tried out.
fn place() -> PathBuf {
    place_for(env::var_os("PRISM_DATA_DIR"))
}

fn place_for(data: Option<OsString>) -> PathBuf {
    let mut hash = DefaultHasher::new();
    data.hash(&mut hash);
    env::var_os("USER").hash(&mut hash);
    env::temp_dir().join(format!("{NAME}-{:x}", hash.finish()))
}

impl OnlyOne {
    /// `None` when Prism is already open: that window has been asked to come forward.
    pub fn claim() -> Option<Self> {
        Self::claim_at(&place())
    }

    fn claim_at(place: &std::path::Path) -> Option<Self> {
        let port_file = place.with_extension("port");
        // A lock that cannot be made must not keep Prism closed.
        let lock = File::options().create(true).truncate(false).write(true).open(place.with_extension("lock")).ok();
        if let Some(Err(TryLockError::WouldBlock)) = lock.as_ref().map(File::try_lock) {
            if let Some(port) = fs::read_to_string(&port_file).ok().and_then(|text| text.trim().parse::<u16>().ok()) {
                let _ = TcpStream::connect((Ipv4Addr::LOCALHOST, port));
            }
            return None;
        }
        let calls = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).ok();
        if let Some(port) = calls.as_ref().and_then(|calls| calls.local_addr().ok()) {
            let _ = File::create(port_file).and_then(|mut file| write!(file, "{}", port.port()));
        }
        Some(Self { _lock: lock, calls })
    }

    /// Come forward every time someone opens Prism again. What they send is never read.
    pub fn answer(self, app: AppHandle) {
        std::thread::spawn(move || {
            let Some(calls) = &self.calls else { loop { std::thread::park(); } };
            for _ in calls.incoming().flatten() {
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.unminimize();
                    let _ = window.show();
                    let _ = window.set_focus();
                }
            }
        });
    }
}

/// Tie a program to Prism: when Prism ends, however it ends, the program ends too and frees the GPU.
#[cfg(windows)]
pub fn tie(child: &tokio::process::Child) {
    use std::{ffi::c_void, sync::OnceLock};
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation, SetInformationJobObject,
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_BREAKAWAY_OK, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };
    // Windows closes the job with the last handle to it, and this one lives as long as Prism.
    static JOB: OnceLock<usize> = OnceLock::new();
    let job = *JOB.get_or_init(|| unsafe {
        let job = CreateJobObjectW(std::ptr::null(), std::ptr::null());
        let mut limits: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_BREAKAWAY_OK;
        SetInformationJobObject(job, JobObjectExtendedLimitInformation, (&raw const limits).cast::<c_void>(),
            std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32);
        job as usize
    });
    if let Some(handle) = child.raw_handle() {
        unsafe { AssignProcessToJobObject(job as _, handle as _); }
    }
}

#[cfg(unix)]
pub fn tie(child: &tokio::process::Child) {
    use std::process::{Command, Stdio};
    let Some(pid) = child.id() else { return };
    let watch = "while kill -0 \"$1\" 2>/dev/null && kill -0 \"$2\" 2>/dev/null; do sleep 2; done; kill \"$2\" 2>/dev/null";
    let _ = Command::new("sh").args(["-c", watch, "prism-guard", &std::process::id().to_string(), &pid.to_string()])
        .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn();
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_second_copy_calls_the_first_one_and_ends() {
        let place = env::temp_dir().join(format!("prism-one-{}", uuid::Uuid::new_v4().simple()));
        let first = OnlyOne::claim_at(&place).expect("nobody else is open");
        assert!(OnlyOne::claim_at(&place).is_none());
        let calls = first.calls.as_ref().unwrap();
        calls.set_nonblocking(true).unwrap();
        assert!((0..50).any(|_| { std::thread::sleep(std::time::Duration::from_millis(20)); calls.accept().is_ok() }));
        drop(first);
        assert!(OnlyOne::claim_at(&place).is_some());
        for end in ["lock", "port"] { let _ = fs::remove_file(place.with_extension(end)); }
    }

    #[test]
    fn copies_with_different_data_do_not_share_a_lock() {
        let lock = |data: &str| place_for(Some(data.into())).with_extension("lock");
        assert_ne!(lock("prova-a"), lock("prova-b"));
        assert_eq!(lock("prova-a"), lock("prova-a"));
        assert_ne!(place_for(None).with_extension("lock"), lock("prova-a"));
    }

    /// The test starts itself again as "Prism", which starts a program and is then killed.
    #[tokio::test]
    async fn what_prism_started_ends_when_prism_is_killed() {
        let long = |command: &str| {
            let mut program = tokio::process::Command::new(command);
            if cfg!(windows) { program.args(["-n", "60", "127.0.0.1"]); } else { program.arg("60"); }
            program.stdin(std::process::Stdio::null()).stdout(std::process::Stdio::null());
            program
        };
        let program = if cfg!(windows) { "ping" } else { "sleep" };
        if let Some(note) = env::var_os("PRISM_GUARD_TEST") {
            let child = long(program).spawn().unwrap();
            tie(&child);
            fs::write(note, child.id().unwrap().to_string()).unwrap();
            tokio::time::sleep(std::time::Duration::from_secs(60)).await;
            return;
        }
        let note = env::temp_dir().join(format!("prism-guard-{}", uuid::Uuid::new_v4().simple()));
        let mut prism = tokio::process::Command::new(env::current_exe().unwrap())
            .args(["what_prism_started_ends_when_prism_is_killed", "--nocapture"]).env("PRISM_GUARD_TEST", &note).spawn().unwrap();
        let wait = || tokio::time::sleep(std::time::Duration::from_millis(100));
        let mut pid = String::new();
        for _ in 0..200 { wait().await; pid = fs::read_to_string(&note).unwrap_or_default(); if !pid.is_empty() { break; } }
        let alive = || {
            let out = if cfg!(windows) {
                std::process::Command::new("tasklist").args(["/NH", "/FI", &format!("PID eq {pid}")]).output()
            } else {
                std::process::Command::new("ps").args(["-p", &pid, "-o", "pid="]).output()
            };
            String::from_utf8_lossy(&out.unwrap().stdout).contains(&pid)
        };
        assert!(!pid.is_empty() && alive());
        prism.kill().await.unwrap();
        for _ in 0..60 { if !alive() { break; } wait().await; }
        assert!(!alive(), "still running after Prism was killed");
        let _ = fs::remove_file(note);
    }
}
