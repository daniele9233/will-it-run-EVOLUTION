use std::{
    env, fs,
    net::TcpListener,
    path::{Path, PathBuf},
    process::Stdio,
    sync::Mutex,
    time::Duration,
};

use serde::Deserialize;
use serde_json::{json, Value};

#[derive(Clone, Debug, Deserialize)]
pub struct SavedAutoTuneProfile {
    pub gpu_layers: String,
    pub kv_cache: String,
    pub flash_attn: String,
    pub ctx_size: u32,
    pub draft_model: Option<String>,
    pub spec_type: String,
    pub spec_draft_n_max: u32,
}
use tauri::{AppHandle, Manager, State};
use tokio::{
    process::{Child, Command},
    time::Instant,
};

struct RunningSidecar {
    url: String,
    token: String,
    db_path: PathBuf,
    child: Child,
    ready: bool,
    /// When it last answered.
    heard: Instant,
}

/// An answer this recent is proof enough that the engine works.
const FRESH: Duration = Duration::from_secs(30);
/// A busy engine is slow to answer. One that says nothing for this long is stuck, and only a new one helps.
const PATIENCE: Duration = Duration::from_secs(25);

impl RunningSidecar {
    fn kill_tree(&mut self) {
        if let Some(pid) = self.child.id() {
            #[cfg(windows)]
            {
                use std::os::windows::process::CommandExt;
                let _ = std::process::Command::new("taskkill")
                    .args(["/F", "/T", "/PID", &pid.to_string()])
                    .stdin(Stdio::null())
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .creation_flags(0x0800_0000)
                    .status();
            }
        }
        let _ = self.child.start_kill();
    }
}

/// The last line of a log: in Python it is the one that names the error.
/// Why the engine gave no answer. The interface has the words for it.
fn failure(error: reqwest::Error) -> String {
    if error.is_timeout() { "engine_timeout".into() } else { "engine_unreachable".into() }
}

fn last_words(log: &Path) -> String {
    let text = fs::read(log).unwrap_or_default();
    let text = String::from_utf8_lossy(&text);
    text.lines().rev().map(str::trim).find(|line| !line.is_empty()).unwrap_or("?").chars().take(300).collect()
}

pub struct MemorySidecar {
    proc: Mutex<Option<RunningSidecar>>,
    start_lock: tokio::sync::Mutex<()>,
    client: reqwest::Client,
}

impl MemorySidecar {
    pub fn new() -> Self {
        let client = reqwest::Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .connect_timeout(Duration::from_secs(2))
            .timeout(Duration::from_secs(15))
            .build()
            .expect("loopback memory HTTP client");
        Self {
            proc: Mutex::new(None),
            start_lock: tokio::sync::Mutex::new(()),
            client,
        }
    }

    pub fn shutdown(&self) {
        if let Some(mut sidecar) = self.proc.lock().unwrap().take() {
            sidecar.kill_tree();
        }
    }

    fn locate_engine_root(app: &AppHandle) -> Option<PathBuf> {
        let mut candidates: Vec<PathBuf> = Vec::new();
        if let Some(env_root) = env::var_os("PRISM_MEMORY_ROOT").map(PathBuf::from) {
            candidates.push(env_root);
        }
        candidates.extend(crate::bundle::engine(app));
        if let Ok(cwd) = env::current_dir() {
            candidates.push(cwd.clone());
            for anc in cwd.ancestors().take(4) {
                candidates.push(anc.to_path_buf());
            }
        }
        if let Ok(exe) = env::current_exe() {
            for anc in exe.ancestors().take(6) {
                candidates.push(anc.to_path_buf());
            }
        }
        if let Ok(res_dir) = app.path().resource_dir() {
            candidates.push(res_dir);
        }
        #[cfg(windows)]
        candidates.push(PathBuf::from(r"D:\Kikkoderiso-Preview"));

        candidates
            .into_iter()
            .find(|dir| dir.join("memory_engine").join("server.py").is_file())
    }

    fn resolve_db_path(app: &AppHandle, root: &Path) -> PathBuf {
        if let Some(env_db) = env::var_os("PRISM_MEMORY_DB").map(PathBuf::from) {
            return env_db;
        }
        if let Ok(data) = crate::history::data_dir(app) {
            let mem_dir = data.join("memory");
            if fs::create_dir_all(&mem_dir).is_ok() {
                return mem_dir.join("prism_memory.sqlite3");
            }
        }
        let fallback = root.join(".memory");
        let _ = fs::create_dir_all(&fallback);
        fallback.join("prism_memory.sqlite3")
    }

    fn free_port() -> Result<u16, String> {
        let socket = TcpListener::bind(("127.0.0.1", 0)).map_err(|e| e.to_string())?;
        let port = socket.local_addr().map_err(|e| e.to_string())?.port();
        drop(socket);
        Ok(port)
    }

    /// The engine that is running and has answered in the last `fresh`.
    fn heard_from(&self, fresh: Duration) -> Option<(String, String)> {
        let mut slot = self.proc.lock().unwrap();
        let running = slot.as_mut().filter(|running| running.ready)?;
        (matches!(running.child.try_wait(), Ok(None)) && running.heard.elapsed() < fresh)
            .then(|| (running.url.clone(), running.token.clone()))
    }

    /// The running engine, if it still answers.
    async fn answering(&self, patience: Duration) -> Option<(String, String)> {
        let asked = Instant::now();
        while let Some(running) = self.heard_from(Duration::MAX) {
            let health = self.client.get(format!("{}/health", running.0)).timeout(patience.min(Duration::from_secs(5))).send().await;
            if health.is_ok_and(|r| r.status().is_success()) {
                if let Some(sidecar) = self.proc.lock().unwrap().as_mut() { sidecar.heard = Instant::now(); }
                return Some(running);
            }
            if asked.elapsed() >= patience { return None; }
            tokio::time::sleep(Duration::from_millis(200)).await;
        }
        None
    }

    async fn ensure_running(&self, app: &AppHandle) -> Result<(String, String), String> {
        if let Some(running) = self.heard_from(FRESH) { return Ok(running); }
        let _guard = self.start_lock.lock().await;
        if let Some(running) = self.heard_from(FRESH) { return Ok(running); }
        if let Some(running) = self.answering(PATIENCE).await { return Ok(running); }
        if let Some(mut stale) = self.proc.lock().unwrap().take() { stale.kill_tree(); }

        let root = Self::locate_engine_root(app).ok_or_else(|| "memory_engine_not_found".to_owned())?;
        let db_path = Self::resolve_db_path(app, &root);
        let port = Self::free_port()?;
        let token = uuid::Uuid::new_v4().simple().to_string();
        let chosen_python = env::var("PRISM_PYTHON").ok().filter(|s| !s.trim().is_empty());
        let bundled_python = crate::bundle::python(app).filter(|_| chosen_python.is_none());
        let python_bin = chosen_python
            .or_else(|| bundled_python.as_ref().map(|path| path.to_string_lossy().to_string()))
            .or_else(|| {
                app.path().app_local_data_dir().ok().and_then(|dir| {
                    let cand = if cfg!(windows) {
                        dir.join("venv").join("Scripts").join("python.exe")
                    } else {
                        dir.join("venv").join("bin").join("python")
                    };
                    cand.is_file().then(|| cand.to_string_lossy().to_string())
                })
            })
            .unwrap_or_else(|| if cfg!(windows) { "python".into() } else { "python3".into() });

        // What the engine says when it cannot start is the only clue to why.
        let log = db_path.with_file_name("engine.log");
        let complaints = fs::File::create(&log).map_or_else(|_| Stdio::null(), Stdio::from);
        let mut cmd = Command::new(&python_bin);
        cmd.current_dir(&root)
            .args([
                "-m",
                "memory_engine.server",
                "--host",
                "127.0.0.1",
                "--port",
                &port.to_string(),
                "--db",
            ])
            .arg(&db_path)
            .env("PRISM_MEMORY_TOKEN", &token)
            .env("PYTHONIOENCODING", "utf-8")
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(complaints)
            .kill_on_drop(true);
        #[cfg(windows)]
        cmd.creation_flags(0x0800_0000);
        if let Some(python) = &bundled_python {
            // Libraries of another Python on this PC must not get into the bundled one.
            cmd.env_remove("PYTHONHOME").env_remove("PYTHONPATH").env("PYTHONNOUSERSITE", "1");
            if let Some(path) = crate::bundle::path_with_python(python, env::var_os("PATH")) {
                cmd.env("PATH", path);
            }
        }

        if env::var_os("PRISM_CAD_DATA_DIR").is_none() && env::var_os("PRISM_DATA_DIR").is_none() {
            if let Ok(local_dir) = app.path().app_local_data_dir() {
                cmd.env("PRISM_CAD_DATA_DIR", local_dir);
            }
        }
        if env::var_os("PRISM_RESOURCE_DIR").is_none() {
            if let Ok(resource_dir) = app.path().resource_dir() {
                cmd.env("PRISM_RESOURCE_DIR", resource_dir);
            }
        }
        if env::var_os("PRISM_ACTIVE_LLAMA_SERVER").is_none() {
            if let Some(llama_bin) = crate::chat::active_llama_runtime(app) {
                cmd.env("PRISM_ACTIVE_LLAMA_SERVER", llama_bin);
            }
        }
        let model_libraries = crate::chat::configured_model_libraries();
        if let Some(libraries) = &model_libraries {
            cmd.env("PRISM_MODEL_LIBRARIES", serde_json::to_string(libraries).map_err(|e| e.to_string())?);
        }
        if env::var_os("PRISM_MODELS_DIR").is_none() {
            // One folder for the catalog and the downloads: the engine ignores one that does not exist yet.
            let models = crate::chat::model_directory(app, None)?;
            fs::create_dir_all(&models).map_err(|e| e.to_string())?;
            cmd.env("PRISM_MODELS_DIR", models);
        }
        let child = cmd
            .spawn()
            .map_err(|e| format!("Cannot start memory sidecar ({python_bin}): {e}"))?;
        crate::guard::tie(&child);
        let url = format!("http://127.0.0.1:{port}");
        {
            *self.proc.lock().unwrap() = Some(RunningSidecar {
                url: url.clone(),
                token: token.clone(),
                db_path,
                child,
                ready: false,
                heard: Instant::now(),
            });
        }

        let deadline = Instant::now() + Duration::from_secs(60);
        while Instant::now() < deadline {
            {
                let mut slot = self.proc.lock().unwrap();
                let sidecar = slot.as_mut().ok_or("memory_sidecar_stopped")?;
                if sidecar.child.try_wait().map_err(|e| e.to_string())?.is_some() {
                    return Err(format!("engine_failed: {}", last_words(&log)));
                }
            }
            let health = self
                .client
                .get(format!("{url}/health"))
                .timeout(Duration::from_millis(800))
                .send()
                .await;
            if health.is_ok_and(|r| r.status().is_success()) {
                let mut slot = self.proc.lock().unwrap();
                if let Some(sidecar) = slot.as_mut() {
                    sidecar.ready = true;
                    sidecar.heard = Instant::now();
                }
                return Ok((url, token));
            }
            tokio::time::sleep(Duration::from_millis(120)).await;
        }
        Err("engine_unreachable".into())
    }

    async fn post_json(&self, app: &AppHandle, path: &str, body: Value) -> Result<Value, String> {
        let (url, token) = self.ensure_running(app).await?;
        let resp = self
            .client
            .post(format!("{url}{path}"))
            .bearer_auth(&token)
            .json(&body)
            .send()
            .await
            .map_err(|e| format!("memory_request_failed: {e}"))?;
        if !resp.status().is_success() {
            return Err(format!("memory_http_{}", resp.status().as_u16()));
        }
        resp.json::<Value>().await.map_err(failure)
    }

    async fn get_json(&self, app: &AppHandle, path: &str, query: &[(&str, &str)]) -> Result<Value, String> {
        let (url, token) = self.ensure_running(app).await?;
        let mut parsed = reqwest::Url::parse(&format!("{url}{path}")).map_err(|e| e.to_string())?;
        {
            let mut pairs = parsed.query_pairs_mut();
            for (k, v) in query {
                pairs.append_pair(k, v);
            }
        }
        let resp = self
            .client
            .get(parsed)
            .bearer_auth(&token)
            .send()
            .await
            .map_err(|e| format!("memory_request_failed: {e}"))?;
        if !resp.status().is_success() {
            return Err(format!("memory_http_{}", resp.status().as_u16()));
        }
        resp.json::<Value>().await.map_err(failure)
    }
    pub fn notify_llm_runtime_bg(
        &self,
        app: &AppHandle,
        endpoint_url: String,
        model_id: String,
        bearer_token: String,
        busy: Option<bool>,
    ) {
        let running = {
            let slot = self.proc.lock().unwrap();
            slot.as_ref()
                .filter(|s| s.ready)
                .map(|s| (s.url.clone(), s.token.clone()))
        };
        let Some((sidecar_url, sidecar_token)) = running else {
            return;
        };
        let client = self.client.clone();
        let _ = app;
        tauri::async_runtime::spawn(async move {
            let _ = client
                .post(format!("{sidecar_url}/v1/memory/llm_runtime"))
                .bearer_auth(&sidecar_token)
                .json(&json!({
                    "endpoint_url": endpoint_url,
                    "model_id": model_id,
                    "bearer_token": bearer_token,
                    "busy": busy,
                }))
                .timeout(Duration::from_secs(3))
                .send()
                .await;
        });
    }

    pub async fn request_json(
        &self,
        app: &AppHandle,
        method: &str,
        path: &str,
        body: Option<Value>,
    ) -> Result<Value, String> {
        let clean = path.trim();
        if !clean.starts_with("/v1/") || clean.contains("..") {
            return Err("invalid_core_path".into());
        }
        let (url, token) = self.ensure_running(app).await?;
        let full = format!("{url}{clean}");
        let req = match method.to_ascii_uppercase().as_str() {
            "GET" => self.client.get(&full),
            "POST" => {
                let mut r = self.client.post(&full);
                if let Some(payload) = body {
                    r = r.json(&payload);
                }
                r
            }
            "DELETE" => self.client.delete(&full),
            _ => return Err("unsupported_method".into()),
        };
        let resp = req
            .bearer_auth(&token)
            .timeout(core_timeout(clean))
            .send()
            .await
            .map_err(failure)?;
        if !resp.status().is_success() {
            let status = resp.status();
            let txt = resp.text().await.unwrap_or_default();
            return Err(format!("Core HTTP {status}: {txt}"));
        }
        resp.json::<Value>().await.map_err(failure)
    }

    pub async fn request_bytes(&self, app: &AppHandle, path: &str) -> Result<Vec<u8>, String> {
        let clean = path.trim();
        if !clean.starts_with("/v1/studio3d/") || clean.contains("..") {
            return Err("invalid_binary_core_path".into());
        }
        let (url, token) = self.ensure_running(app).await?;
        let full = format!("{url}{clean}");
        let resp = self
            .client
            .get(&full)
            .bearer_auth(&token)
            .timeout(Duration::from_secs(60))
            .send()
            .await
            .map_err(failure)?;
        if !resp.status().is_success() {
            let status = resp.status();
            let txt = resp.text().await.unwrap_or_default();
            return Err(format!("Core HTTP {status}: {txt}"));
        }
        let bytes = resp.bytes().await.map_err(failure)?;
        Ok(bytes.to_vec())
    }

    pub async fn gateway_plan_ctx(
        &self,
        model_key: &str,
        requested_ctx: u32,
        size_bytes: Option<u64>,
    ) -> Option<u32> {
        let (url, token) = {
            let slot = self.proc.lock().unwrap();
            slot.as_ref().filter(|s| s.ready).map(|s| (s.url.clone(), s.token.clone()))?
        };
        let resp = self
            .client
            .post(format!("{url}/v1/gateway/plan"))
            .bearer_auth(&token)
            .json(&json!({
                "model_key": model_key,
                "requested_ctx": requested_ctx,
                "size_bytes": size_bytes,
            }))
            .timeout(Duration::from_secs(3))
            .send()
            .await
            .ok()?;
        if !resp.status().is_success() {
            return None;
        }
        let data: Value = resp.json().await.ok()?;
        data.get("recommended_ctx").and_then(Value::as_u64).and_then(|v| u32::try_from(v).ok())
    }

    pub async fn autotune_lookup(
        &self,
        app: &AppHandle,
        model_id: &str,
        model_key: &str,
    ) -> Option<SavedAutoTuneProfile> {
        let (url, token) = self.ensure_running(app).await.ok()?;
        let mut parsed = reqwest::Url::parse(&format!("{url}/v1/autotune/profile")).ok()?;
        {
            let mut pairs = parsed.query_pairs_mut();
            pairs.append_pair("model_id", model_id);
            pairs.append_pair("model_key", model_key);
        }
        let resp = self
            .client
            .get(parsed)
            .bearer_auth(&token)
            .timeout(Duration::from_secs(3))
            .send()
            .await
            .ok()?;
        if !resp.status().is_success() {
            return None;
        }
        let data: Value = resp.json().await.ok()?;
        let prof = data.get("profile")?;
        if prof.is_null() {
            return None;
        }
        serde_json::from_value::<SavedAutoTuneProfile>(prof.clone()).ok()
    }

    pub fn gateway_record_load_bg(
        &self,
        model_key: String,
        ctx_size: u32,
        vram_delta_mib: f64,
        target_pid: Option<u32>,
        size_bytes: Option<u64>,
    ) {
        let running = {
            let slot = self.proc.lock().unwrap();
            slot.as_ref().filter(|s| s.ready).map(|s| (s.url.clone(), s.token.clone()))
        };
        let Some((url, token)) = running else { return };
        let client = self.client.clone();
        tauri::async_runtime::spawn(async move {
            let _ = client
                .post(format!("{url}/v1/gateway/record"))
                .bearer_auth(&token)
                .json(&json!({
                    "model_key": model_key,
                    "ctx_size": ctx_size,
                    "vram_delta_mib": vram_delta_mib,
                    "target_pid": target_pid,
                    "size_bytes": size_bytes,
                }))
                .timeout(Duration::from_secs(12))
                .send()
                .await;
        });
    }
}

#[tauri::command]
pub async fn memory_status(app: AppHandle, state: State<'_, MemorySidecar>) -> Result<Value, String> {
    let (url, _) = state.ensure_running(&app).await?;
    let resp = state
        .client
        .get(format!("{url}/health"))
        .send()
        .await
        .map_err(failure)?;
    let mut val = resp.json::<Value>().await.map_err(failure)?;
    if let Some(obj) = val.as_object_mut() {
        obj.insert("endpoint".into(), json!(url));
        if let Some(sidecar) = state.proc.lock().unwrap().as_ref() {
            obj.insert("db_path".into(), json!(sidecar.db_path.to_string_lossy()));
        }
    }
    Ok(val)
}

#[tauri::command]
pub async fn memory_ingest(app: AppHandle, state: State<'_, MemorySidecar>, payload: Value) -> Result<Value, String> {
    state.post_json(&app, "/v1/memory/ingest", payload).await
}

#[tauri::command]
pub async fn memory_retrieve(app: AppHandle, state: State<'_, MemorySidecar>, payload: Value) -> Result<Value, String> {
    state.post_json(&app, "/v1/memory/retrieve", payload).await
}

#[tauri::command]
pub async fn memory_graph_state(
    app: AppHandle,
    state: State<'_, MemorySidecar>,
    session_id: String,
    project_key: Option<String>,
) -> Result<Value, String> {
    let pk = project_key.unwrap_or_else(|| "default".into());
    state
        .get_json(&app, "/v1/memory/graph", &[("session_id", &session_id), ("project_key", &pk)])
        .await
}

#[tauri::command]
pub async fn memory_reflect(
    app: AppHandle,
    state: State<'_, MemorySidecar>,
    session_id: String,
    project_key: Option<String>,
) -> Result<Value, String> {
    state
        .post_json(
            &app,
            "/v1/memory/reflect",
            json!({
                "session_id": session_id,
                "project_key": project_key.unwrap_or_else(|| "default".into()),
            }),
        )
        .await
}

#[tauri::command]
pub async fn core_request(
    app: AppHandle,
    state: State<'_, MemorySidecar>,
    method: String,
    path: String,
    body: Option<Value>,
) -> Result<Value, String> {
    let clean = path.trim();
    if method.eq_ignore_ascii_case("POST") && clean == "/v1/agent/turn" {
        let mut payload = body.ok_or("agent_body_required")?;
        if payload.pointer("/model_spec/mode").and_then(Value::as_str) == Some("managed") {
            let uses_vision = agent_uses_vision(&payload);
            let turn = payload.get("progress_id").and_then(Value::as_str).unwrap_or_default().to_owned();
            let spec = payload.get_mut("model_spec").and_then(Value::as_object_mut).ok_or("agent_model_required")?;
            let model = spec.remove("model_id").and_then(|value| value.as_str().map(str::to_owned))
                .ok_or("agent_model_required")?;
            let directory = spec.remove("models_dir").and_then(|value| value.as_str().map(str::to_owned));
            let context = spec.remove("ctx_size").and_then(|value| value.as_u64()).and_then(|value| u32::try_from(value).ok());
            let engine = app.state::<crate::chat::ChatEngine>();
            let _lease = crate::chat::StudioExecution::acquire_for(&engine, &turn)?;
            let runtime = engine.unless_stopped(crate::chat::ensure_runtime(app.clone(), engine.clone(), directory, model, context, uses_vision)).await?;
            spec.insert("mode".into(), json!("local"));
            for key in ["endpoint", "token", "model"] {
                spec.insert(key.into(), runtime[key].clone());
            }
            if let Some(actual_ctx) = runtime.get("ctxSize").and_then(Value::as_u64) {
                spec.insert("ctx_size".into(), json!(actual_ctx));
            }
            let result = state.request_json(&app, &method, &path, Some(payload)).await;
            engine.touch();
            return result;
        }
        return state.request_json(&app, &method, &path, Some(payload)).await;
    }
    if method.eq_ignore_ascii_case("POST") && clean == "/v1/agent/resume" {
        let engine = app.state::<crate::chat::ChatEngine>();
        let resumed = state.request_json(&app, &method, &path, body);
        return crate::chat::keep_awake(&engine, Duration::from_secs(60), resumed).await;
    }
    if method.eq_ignore_ascii_case("POST") && clean == "/v1/cad3d/generate" {
        let mut payload = body.ok_or("cad3d_body_required")?;
        let fields = payload.as_object_mut().ok_or("cad3d_body_invalid")?;
        let model = fields.remove("model_id").and_then(|v| v.as_str().map(str::to_owned))
            .ok_or("cad3d_model_required")?;
        let directory = fields.remove("models_dir").and_then(|v| v.as_str().map(str::to_owned));
        let engine = app.state::<crate::chat::ChatEngine>();
        let lease = crate::chat::StudioExecution::acquire(&engine)?;
        let result = async {
            let runtime = crate::chat::ensure_runtime(app.clone(), engine.clone(), directory, model, Some(16384), true).await?;
            payload["runtime"] = runtime;
            state.request_json(&app, &method, &path, Some(payload)).await
        }.await;
        lease.unload().await;
        return result;
    }
    if method.eq_ignore_ascii_case("POST") && matches!(clean, "/v1/cad3d/build" | "/v1/cad3d/rerender") {
        let engine = app.state::<crate::chat::ChatEngine>();
        let lease = crate::chat::StudioExecution::acquire(&engine)?;
        lease.unload().await;
        return state.request_json(&app, &method, &path, body).await;
    }
    if method.eq_ignore_ascii_case("POST") && clean == "/v1/studio3d/plan" {
        let mut payload = body.ok_or("studio3d_body_required")?;
        let model = payload
            .as_object_mut()
            .and_then(|fields| fields.remove("model_id"))
            .and_then(|v| v.as_str().map(str::to_owned))
            .filter(|s| !s.trim().is_empty());
        let directory = payload
            .as_object_mut()
            .and_then(|fields| fields.remove("models_dir"))
            .and_then(|v| v.as_str().map(str::to_owned));
        if let Some(model_id) = model {
            let refs_array_count = payload
                .get("references")
                .and_then(Value::as_array)
                .map(|arr| {
                    arr.iter()
                        .filter(|v| v.as_str().is_some_and(|s| !s.trim().is_empty()))
                        .count()
                })
                .unwrap_or(0);
            let single_ref = payload
                .get("reference")
                .and_then(Value::as_str)
                .is_some_and(|s| !s.trim().is_empty());
            let ref_count = refs_array_count.max(usize::from(single_ref));
            let uses_vision = ref_count > 0;
            // 16K holds up to 5 resized 768px photos (~4.5K prompt tokens) + 4 Blender steps (~4K output tokens)
            // while keeping 30B vision models 100% resident in 16 GiB VRAM without WDDM KV-cache paging spikes.
            let plan_ctx = 16_384;
            let engine = app.state::<crate::chat::ChatEngine>();
            let lease = crate::chat::StudioExecution::acquire(&engine)?;
            let result = async {
                let runtime = crate::chat::ensure_runtime(app.clone(), engine.clone(), directory, model_id, Some(plan_ctx), uses_vision).await?;
                payload["runtime"] = runtime;
                state.request_json(&app, &method, &path, Some(payload)).await
            }.await;
            lease.unload().await;
            return result;
        }
        return state.request_json(&app, &method, &path, Some(payload)).await;
    }
    if method.eq_ignore_ascii_case("POST")
        && clean.starts_with("/v1/studio3d/projects/")
        && clean.ends_with("/critique")
    {
        let mut payload = body.ok_or("studio3d_critique_body_required")?;
        let model = payload
            .as_object_mut()
            .and_then(|fields| fields.remove("model_id"))
            .and_then(|v| v.as_str().map(str::to_owned))
            .filter(|s| !s.trim().is_empty())
            .ok_or("studio3d_vision_model_required")?;
        let directory = payload
            .as_object_mut()
            .and_then(|fields| fields.remove("models_dir"))
            .and_then(|v| v.as_str().map(str::to_owned));
        let engine = app.state::<crate::chat::ChatEngine>();
        let lease = crate::chat::StudioExecution::acquire(&engine)?;
        let result = async {
            let runtime = crate::chat::ensure_runtime(app.clone(), engine.clone(), directory, model, Some(16384), true).await?;
            payload["runtime"] = runtime;
            state.request_json(&app, &method, &path, Some(payload)).await
        }.await;
        // Guaranteed VRAM release before Blender applies the critique patch!
        lease.unload().await;
        return result;
    }
    if method.eq_ignore_ascii_case("POST")
        && (clean == "/v1/studio3d/run"
            || (clean.starts_with("/v1/studio3d/projects/")
                && (clean.ends_with("/render") || clean.ends_with("/apply_patch"))))
    {
        // Pure SolidCraft B-Rep CAD runs (`uses_gpu: false`) use 0 VRAM and do NOT unload the local LLM!
        let uses_gpu = clean.ends_with("/render")
            || clean.ends_with("/apply_patch")
            || body
                .as_ref()
                .and_then(|v| v.get("uses_gpu"))
                .and_then(Value::as_bool)
                .unwrap_or(true);
        if uses_gpu {
            let engine = app.state::<crate::chat::ChatEngine>();
            let lease = crate::chat::StudioExecution::acquire(&engine)?;
            lease.unload().await;
        }
        return state.request_json(&app, &method, &path, body).await;
    }
    state.request_json(&app, &method, &path, body).await
}

#[tauri::command]
pub async fn core_binary(
    app: AppHandle,
    state: State<'_, MemorySidecar>,
    path: String,
) -> Result<tauri::ipc::Response, String> {
    let bytes = state.request_bytes(&app, &path).await?;
    Ok(tauri::ipc::Response::new(bytes))
}

fn agent_uses_vision(payload: &Value) -> bool {
    payload.get("needs_vision").and_then(Value::as_bool) == Some(true)
        || payload.get("messages").and_then(Value::as_array).is_some_and(|messages| {
        messages.iter().filter_map(|message| message.get("content").and_then(Value::as_array))
            .flatten().any(|part| part.get("type").and_then(Value::as_str) == Some("image_url"))
    })
}

fn core_timeout(path: &str) -> Duration {
    Duration::from_secs(if matches!(path, "/v1/agent/turn" | "/v1/agent/resume") {
        // A long job can take the whole day; the user can stop it at any time from the chat.
        86_400
    } else if path.starts_with("/v1/bench/") {
        // Frontier thinking cloud models + Blender Cycles CPU / multi-turn agent loops can take >300s per task.
        900
    } else if path.starts_with("/v1/cad3d/") || path.starts_with("/v1/studio3d/") {
        810
    } else {
        300
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn an_engine_that_runs_but_never_answers_is_not_trusted() {
        let deaf = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let mut program = Command::new(if cfg!(windows) { "ping" } else { "sleep" });
        if cfg!(windows) { program.args(["-n", "30", "127.0.0.1"]); } else { program.arg("30"); }
        let child = program.stdin(Stdio::null()).stdout(Stdio::null()).kill_on_drop(true).spawn().unwrap();
        let engine = MemorySidecar::new();
        *engine.proc.lock().unwrap() = Some(RunningSidecar {
            url: format!("http://{}", deaf.local_addr().unwrap()), token: "t".into(), db_path: PathBuf::new(), child, ready: true,
            heard: Instant::now(),
        });
        assert!(engine.heard_from(FRESH).is_some(), "a recent answer is enough");
        assert!(engine.answering(Duration::from_millis(600)).await.is_none(), "it says nothing");

        std::thread::spawn(move || for stream in deaf.incoming().flatten() {
            use std::io::{Read, Write};
            let mut stream = stream;
            let _ = stream.read(&mut [0; 1024]);
            let _ = stream.write_all(b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\nconnection: close\r\n\r\nok");
        });
        assert!(engine.answering(Duration::from_secs(10)).await.is_some());
    }

    #[test]
    fn the_vision_part_is_loaded_for_attached_and_project_images() {
        let attached = json!({"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "x"}}]}]});
        assert!(agent_uses_vision(&attached));
        let text = json!([{"role": "user", "content": "guarda foto.png"}]);
        assert!(agent_uses_vision(&json!({"messages": text, "needs_vision": true})));
        assert!(!agent_uses_vision(&json!({"messages": text, "needs_vision": false})));
        assert!(!agent_uses_vision(&json!({"messages": text})));
    }

    #[test]
    fn long_agent_turns_are_not_cut_off() {
        assert_eq!(core_timeout("/v1/agent/turn"), Duration::from_secs(86_400));
        assert_eq!(core_timeout("/v1/agent/resume"), Duration::from_secs(86_400));
        assert_eq!(core_timeout("/v1/agent/progress/run"), Duration::from_secs(300));
        assert_eq!(core_timeout("/v1/bench/sessions/s1/execute"), Duration::from_secs(900));
        assert_eq!(core_timeout("/v1/studio3d/run"), Duration::from_secs(810));
        assert_eq!(core_timeout("/v1/models/files"), Duration::from_secs(300));
    }
}
