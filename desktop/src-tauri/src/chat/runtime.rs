use std::{fs, net::TcpListener, path::{Path, PathBuf}, process::Stdio, time::Duration};

use tokio::process::{Child, Command};

pub const MODEL_ALIAS: &str = "prism-local";
pub const DEFAULT_CTX_SIZE: u32 = 131_072;

#[derive(Clone)]
pub struct Endpoint {
    pub url: String,
    pub token: String,
}

pub fn external_url(address: &str) -> Result<String, String> {
    let mut url = reqwest::Url::parse(address.trim()).map_err(|_| "invalid_runtime_endpoint")?;
    if url.scheme() != "http" || !matches!(url.host_str(), Some("127.0.0.1" | "[::1]" | "localhost"))
        || !url.username().is_empty() || url.password().is_some() || url.query().is_some()
        || url.fragment().is_some() || !matches!(url.path().trim_end_matches('/'), "" | "/v1") {
        return Err("invalid_runtime_endpoint".into());
    }
    url.set_path("");
    Ok(url.as_str().trim_end_matches('/').to_owned())
}

pub struct Runtime {
    pub model: PathBuf,
    pub served_model: String,
    pub ctx_size: u32,
    pub requested_ctx: u32,
    pub projector: Option<PathBuf>,
    pub draft_model: Option<PathBuf>,
    pub actual_ctx: Option<u32>,
    pub supports_logprobs: bool,
    pub endpoint: Endpoint,
    pub child: Child,
    pub temp_config: Option<PathBuf>,
    pub ready: bool,
}

fn free_port() -> Result<u16, String> {
    let socket = TcpListener::bind(("127.0.0.1", 0)).map_err(|e| e.to_string())?;
    let port = socket.local_addr().map_err(|e| e.to_string())?.port();
    drop(socket);
    Ok(port)
}

impl Runtime {
    pub fn kill_tree(&mut self) {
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
        if let Some(cfg) = self.temp_config.take() {
            let _ = fs::remove_file(cfg);
        }
    }

    pub fn spawn(executable: &Path, model: PathBuf, projector: Option<&Path>, draft: Option<&Path>, ctx_size: u32) -> Result<Self, String> {
        let ctx = ctx_size.clamp(4096, 262_144);
        let port = free_port()?;
        let token = uuid::Uuid::new_v4().simple().to_string();
        let mut command = Command::new(executable);
        if let Some(directory) = executable.parent() {
            command.current_dir(directory);
        }
        // Avoid inherited llama.cpp flags overriding the local-only launch configuration.
        for (name, _) in std::env::vars_os().filter(|(name, _)| name.to_string_lossy().starts_with("LLAMA_")) {
            command.env_remove(name);
        }
        let fit_min = ctx.min(8192).to_string();
        command
            .arg("--model").arg(&model)
            .args([
                "--host", "127.0.0.1",
                "--port", &port.to_string(),
                "--alias", MODEL_ALIAS,
                "--ctx-size", &ctx.to_string(),
                "--parallel", "1",
                "--flash-attn", "auto",
                "--cache-type-k", "q8_0",
                "--cache-type-v", "q8_0",
                "--fit", "on",
                "--fit-ctx", &fit_min,
                "--reasoning-budget", "512",
                "--no-webui",
            ])
            .env("LLAMA_API_KEY", &token)
            .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null())
            .kill_on_drop(true);
        if let Some(projector) = projector {
            command.arg("--mmproj").arg(projector);
        }
        if super::catalog::is_muse_glimmer_15(&model) {
            command.args(["--chat-template-kwargs", r#"{"reasoning_effort":"medium"}"#]);
        }
        if let Some(draft) = draft {
            command.arg("--model-draft").arg(draft)
                .args(["--spec-type", "draft-dflash", "--spec-draft-n-max", "4"]);
        }
        #[cfg(windows)]
        command.creation_flags(0x0800_0000);
        let child = command.spawn().map_err(|e| format!("Cannot start llama-server: {e}"))?;
        Ok(Self {
            model,
            served_model: MODEL_ALIAS.to_owned(),
            ctx_size: ctx,
            requested_ctx: ctx_size,
            projector: projector.map(Path::to_path_buf),
            draft_model: draft.map(Path::to_path_buf),
            actual_ctx: None,
            supports_logprobs: true,
            child,
            temp_config: None,
            ready: false,
            endpoint: Endpoint { url: format!("http://127.0.0.1:{port}"), token },
        })
    }

    #[allow(clippy::too_many_arguments)]
    pub fn spawn_strata(
        model: PathBuf,
        python: &Path,
        control_dir: &Path,
        engine_exe: &Path,
        strata_model: &Path,
        ple_gguf: &Path,
        tokenizer_dir: &Path,
        dflash2_pack: Option<&Path>,
        dflash2_vocab: Option<&Path>,
        ctx_size: u32,
    ) -> Result<Self, String> {
        let ctx = ctx_size.clamp(8192, 131_072);
        let port = free_port()?;
        let token = uuid::Uuid::new_v4().simple().to_string();
        let served_model = "qwen4-35b-a3b-compact".to_owned();
        let mut engine_args = vec![
            "--model".to_owned(),
            strata_model.to_string_lossy().to_string(),
            "--ple-gguf".to_owned(),
            ple_gguf.to_string_lossy().to_string(),
            "--max-ctx".to_owned(),
            ctx.to_string(),
            "--kv".to_owned(),
            "int8".to_owned(),
        ];
        if let (Some(pack), Some(vocab)) = (dflash2_pack, dflash2_vocab) {
            engine_args.push("--draft-model".into());
            engine_args.push(pack.to_string_lossy().to_string());
            engine_args.push("--mtp-draft-vocab".into());
            engine_args.push(vocab.to_string_lossy().to_string());
        }
        let cfg = serde_json::json!({
            "arch": "qwen4exp_q4_lite",
            "backend": "cuda",
            "exe": engine_exe.to_string_lossy().to_string(),
            "cwd": engine_exe.parent().unwrap_or(control_dir).to_string_lossy().to_string(),
            "tokenizer": tokenizer_dir.to_string_lossy().to_string(),
            "model_name": served_model,
            "effort": "low",
            "args": engine_args,
        });
        let temp_cfg = std::env::temp_dir().join(format!("prism-strata-{port}-{}.json", uuid::Uuid::new_v4().simple()));
        fs::write(&temp_cfg, serde_json::to_string_pretty(&cfg).map_err(|e| e.to_string())?)
            .map_err(|e| format!("Cannot write Strata config: {e}"))?;

        let mut command = Command::new(python);
        command
            .current_dir(control_dir)
            .args(["-m", "serve.server", "--engine", "strata", "--config"])
            .arg(&temp_cfg)
            .args([
                "--host", "127.0.0.1",
                "--port", &port.to_string(),
                "--api-key", &token,
                "--shutdown-timeout", "10",
            ])
            .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null())
            .kill_on_drop(true);
        #[cfg(windows)]
        command.creation_flags(0x0800_0000);
        let child = command.spawn().map_err(|e| {
            let _ = fs::remove_file(&temp_cfg);
            format!("Cannot start Strata Qwen4 server: {e}")
        })?;
        Ok(Self {
            model,
            served_model,
            ctx_size: ctx,
            requested_ctx: ctx_size,
            projector: None,
            draft_model: None,
            actual_ctx: Some(ctx),
            supports_logprobs: false,
            child,
            temp_config: Some(temp_cfg),
            ready: false,
            endpoint: Endpoint { url: format!("http://127.0.0.1:{port}"), token },
        })
    }

    pub fn spawn_qwen4_fast(
        model: PathBuf,
        python: &Path,
        serve_py: &Path,
        models_dir: &Path,
        cwd: &Path,
        ctx_size: u32,
    ) -> Result<Self, String> {
        // qwen4_fast IQ3_XXS with SM89 prefill patch supports up to 128K (93.7% experts in VRAM).
        let ctx = ctx_size.clamp(4096, 131_072);
        let port = free_port()?;
        let mut command = Command::new(python);
        command
            .current_dir(cwd)
            .args(["-I", "-B"])
            .arg(serve_py)
            .args([
                "--host", "127.0.0.1",
                "--port", &port.to_string(),
                "--models-dir",
            ])
            .arg(models_dir)
            .args([
                "--track", "iq3_xxs",
                "--kv", "int8",
                "--max-seq", &ctx.to_string(),
                "--mode", "hybrid",
                "--reasoning-effort", "off",
                "--model-id", MODEL_ALIAS,
            ])
            .env("HF_HUB_DISABLE_TELEMETRY", "1")
            .env("DO_NOT_TRACK", "1")
            .env("PYTHONNOUSERSITE", "1")
            .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null())
            .kill_on_drop(true);
        #[cfg(windows)]
        command.creation_flags(0x0800_0000);
        let child = command.spawn().map_err(|e| format!("Cannot start qwen4_fast server: {e}"))?;
        Ok(Self {
            model,
            served_model: MODEL_ALIAS.to_owned(),
            ctx_size: ctx,
            requested_ctx: ctx_size,
            projector: None,
            draft_model: None,
            actual_ctx: Some(ctx),
            supports_logprobs: false,
            child,
            temp_config: None,
            ready: false,
            endpoint: Endpoint { url: format!("http://127.0.0.1:{port}"), token: String::new() },
        })
    }
}

pub fn local_client() -> reqwest::Client {
    reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .connect_timeout(Duration::from_secs(2))
        .timeout(Duration::from_secs(300))
        .build().expect("loopback HTTP client")
}
