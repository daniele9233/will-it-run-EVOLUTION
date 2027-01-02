use std::{fs, net::TcpListener, path::{Path, PathBuf}, process::Stdio, time::Duration};

use serde::{Deserialize, Serialize};
use tokio::process::{Child, Command};

use super::window;

pub const MODEL_ALIAS: &str = "prism-local";

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct LaunchConfig {
    pub gpu_layers: String,
    pub kv_cache: String,
    pub flash_attn: String,
    pub ctx_size: u32,
    pub draft_model: Option<PathBuf>,
    pub spec_type: String,
    pub spec_draft_n_max: u32,
    pub from_autotune: bool,
    /// Keep the vision part in the memory of the computer, so the card is left to the model and its window.
    pub vision_in_ram: bool,
    /// Let llama.cpp size its dynamic VRAM LRU cache for oversized MoE models (`--moe-cache-fit`).
    #[serde(default)]
    pub moe_cache_fit: bool,
}

impl LaunchConfig {
    pub fn sanitize_gpu_layers(raw: &str) -> String {
        let trimmed = raw.trim().to_ascii_lowercase();
        if trimmed == "auto" || trimmed == "all" {
            return trimmed;
        }
        if let Ok(n) = trimmed.parse::<u32>() {
            return n.min(999).to_string();
        }
        "auto".to_owned()
    }

    pub fn sanitize_kv_cache(raw: &str) -> String {
        match raw.trim().to_ascii_lowercase().as_str() {
            "q4_0" => "q4_0".to_owned(),
            "f16" => "f16".to_owned(),
            _ => "q8_0".to_owned(),
        }
    }

    pub fn sanitize_flash_attn(raw: &str) -> String {
        match raw.trim().to_ascii_lowercase().as_str() {
            "on" => "on".to_owned(),
            "off" => "off".to_owned(),
            _ => "auto".to_owned(),
        }
    }

    pub fn sanitize_spec_type(raw: &str) -> String {
        match raw.trim().to_ascii_lowercase().as_str() {
            "draft-dflash" => "draft-dflash".to_owned(),
            "draft-simple" => "draft-simple".to_owned(),
            "draft-mtp" => "draft-mtp".to_owned(),
            _ => "none".to_owned(),
        }
    }

    pub fn sanitized(mut self) -> Self {
        self.gpu_layers = Self::sanitize_gpu_layers(&self.gpu_layers);
        self.kv_cache = Self::sanitize_kv_cache(&self.kv_cache);
        self.flash_attn = Self::sanitize_flash_attn(&self.flash_attn);
        // Only an engine free to place the layers can choose the window too.
        self.ctx_size = match self.ctx_size {
            window::AUTO if self.gpu_layers == "auto" => window::AUTO,
            window::AUTO => window::LEAST,
            size => size.clamp(4096, 262_144),
        };
        self.spec_type = Self::sanitize_spec_type(&self.spec_type);
        self.spec_draft_n_max = self.spec_draft_n_max.clamp(1, 16);
        if self.spec_type == "none" {
            self.draft_model = None;
        } else if self.spec_type != "draft-mtp" && self.draft_model.is_none() {
            self.spec_type = "none".to_owned();
        }
        if self.gpu_layers != "auto" {
            self.moe_cache_fit = false;
        }
        self
    }

    pub fn summary(&self) -> String {
        let gpu_tag = match self.gpu_layers.as_str() {
            "auto" => "GPU auto".to_owned(),
            "all" => "GPU 100%".to_owned(),
            n => format!("GPU {n}L"),
        };
        let ctx_tag = if self.ctx_size == window::AUTO {
            "auto".to_owned()
        } else if self.ctx_size >= 1024 {
            format!("{}K", self.ctx_size / 1024)
        } else {
            self.ctx_size.to_string()
        };
        let mut parts = vec![
            gpu_tag,
            format!("KV {}", self.kv_cache),
            format!("FA {}", self.flash_attn),
            format!("Ctx {ctx_tag}"),
        ];
        if self.moe_cache_fit {
            parts.push("MoE Cache".to_owned());
        }
        if self.spec_type != "none" {
            let label = self
                .draft_model
                .as_ref()
                .and_then(|p| p.file_stem())
                .and_then(|s| s.to_str())
                .unwrap_or(&self.spec_type);
            let short = if label.len() > 20 {
                format!("{}…", &label[..18])
            } else {
                label.to_owned()
            };
            parts.push(format!("Draft {short}"));
        }
        parts.join(" · ")
    }
}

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
    pub vision_capable: bool,
    pub draft_model: Option<PathBuf>,
    pub launch_config: LaunchConfig,
    pub actual_ctx: Option<u32>,
    pub supports_logprobs: bool,
    pub endpoint: Endpoint,
    pub child: Child,
    pub temp_config: Option<PathBuf>,
    pub stderr_log: Option<PathBuf>,
    pub ready: bool,
}

fn open_stderr_capture(prefix: &str, port: u16) -> (Stdio, Option<PathBuf>) {
    let path = std::env::temp_dir().join(format!("{prefix}-{port}-{}.log", uuid::Uuid::new_v4().simple()));
    match fs::File::create(&path) {
        Ok(file) => (Stdio::from(file), Some(path)),
        Err(_) => (Stdio::null(), None),
    }
}

impl Drop for Runtime {
    fn drop(&mut self) {
        if let Some(cfg) = self.temp_config.take() {
            let _ = fs::remove_file(cfg);
        }
        if let Some(log) = self.stderr_log.take() {
            let _ = fs::remove_file(log);
        }
    }
}

/// Whether the engine sees nothing but graphics integrated in the processor. They are slower than the processor itself
/// (an UHD 770 writes at a third of its speed), so they are worse than no card at all.
/// Same rule as `vendor_from_name` in `prism_core/hardware.py`, which plans the memory.
fn only_integrated_graphics(devices: &str) -> bool {
    let mut names = devices.lines().filter_map(|line| {
        let (_, device) = line.trim().split_once(": ")?;
        Some(device.rsplit_once(" (")?.0.to_ascii_lowercase())
    }).peekable();
    names.peek().is_some() && names.all(|name| {
        if name.contains("amd") || name.contains("radeon") {
            name.contains("graphics") && !name.contains("rx ")
        } else {
            name.contains("intel") && !name.contains("arc")
        }
    })
}

/// Asks the engine once which cards it sees. Only the Vulkan library can pick integrated graphics.
fn processor_is_faster(executable: &Path) -> bool {
    static ANSWER: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
    if !executable.with_file_name("ggml-vulkan.dll").is_file() {
        return false;
    }
    *ANSWER.get_or_init(|| {
        let mut command = std::process::Command::new(executable);
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x0800_0000);
        }
        command.arg("--list-devices").stdin(Stdio::null()).output()
            .is_ok_and(|found| only_integrated_graphics(&String::from_utf8_lossy(&found.stdout)))
    })
}

fn free_port() -> Result<u16, String> {
    let socket = TcpListener::bind(("127.0.0.1", 0)).map_err(|e| e.to_string())?;
    let port = socket.local_addr().map_err(|e| e.to_string())?.port();
    drop(socket);
    Ok(port)
}

/// Strata's NemoChonk engine lends the card to a picture and takes it back since 0.1.99, and goes back to the
/// processor by itself when there is no room. Before, the picture reader stayed on the card.
fn vision_borrows_the_card(engine_exe: &Path) -> bool {
    engine_exe
        .parent()
        .and_then(|dir| fs::read(dir.join("engine-component.json")).ok())
        .and_then(|raw| serde_json::from_slice::<serde_json::Value>(&raw).ok())
        .and_then(|component| component["version"].as_str().map(|v| super::catalog::version_numbers(v) >= vec![0, 1, 99]))
        .unwrap_or(false)
}

impl Runtime {
    /// llama-server ends an answer when its reader goes away, so the model can stay loaded. The other engines go on to the end.
    pub fn stops_when_nobody_listens(&self) -> bool {
        matches!(super::catalog::resolve_engine(&self.model), Some(super::catalog::LocalEngine::LlamaCpp))
    }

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
        if let Some(log) = self.stderr_log.take() {
            let _ = fs::remove_file(log);
        }
    }

    pub fn read_stderr_tail(&self) -> String {
        let Some(path) = self.stderr_log.as_deref() else {
            return String::new();
        };
        let Ok(raw) = fs::read_to_string(path) else {
            return String::new();
        };
        let lines: Vec<&str> = raw
            .lines()
            .map(str::trim)
            .filter(|l| !l.is_empty())
            .collect();
        if lines.is_empty() {
            return String::new();
        }
        let error_lines: Vec<&str> = lines
            .iter()
            .copied()
            .filter(|l| {
                let low = l.to_ascii_lowercase();
                low.contains("error") || low.contains("failed") || low.contains("unknown") || low.contains("invalid")
            })
            .collect();
        let chosen = if !error_lines.is_empty() {
            error_lines[error_lines.len().saturating_sub(3)..].join(" | ")
        } else {
            lines[lines.len().saturating_sub(3)..].join(" | ")
        };
        chosen.chars().take(360).collect()
    }

    pub fn spawn(executable: &Path, model: PathBuf, projector: Option<&Path>, config: LaunchConfig) -> Result<Self, String> {
        let cpu_only = processor_is_faster(executable);
        let mut cfg = config.sanitized();
        if cpu_only {
            cfg.moe_cache_fit = false;
        }
        let ctx = if cfg.ctx_size == window::AUTO { window::LEAST } else { cfg.ctx_size };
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
        let (stderr_stdio, stderr_log) = open_stderr_capture("prism-llama-stderr", port);
        command
            .arg("--model").arg(&model)
            .args([
                "--host", "127.0.0.1",
                "--port", &port.to_string(),
                "--alias", MODEL_ALIAS,
                "--parallel", "1",
                "--flash-attn", &cfg.flash_attn,
                "--cache-type-k", &cfg.kv_cache,
                "--cache-type-v", &cfg.kv_cache,
                "--reasoning-budget", "512",
                "--no-webui",
            ])
            .env("LLAMA_API_KEY", &token)
            .stdin(Stdio::null()).stdout(Stdio::null()).stderr(stderr_stdio)
            .kill_on_drop(true);
        command.args(window::engine_args(&cfg));
        if cpu_only {
            command.args(["--device", "none"]);
        }
        if let Some(projector) = projector {
            command.arg("--mmproj").arg(projector);
            if cfg.vision_in_ram {
                command.arg("--no-mmproj-offload");
            }
        }
        if super::catalog::is_muse_glimmer_15(&model) {
            command.args(["--chat-template-kwargs", r#"{"reasoning_effort":"medium"}"#]);
        }
        if cfg.spec_type == "draft-mtp" {
            command.args([
                "--spec-type", "draft-mtp",
                "--spec-draft-n-max", &cfg.spec_draft_n_max.to_string(),
            ]);
        } else if let Some(draft) = cfg.draft_model.as_deref() {
            if cfg.spec_type != "none" {
                command.arg("--model-draft").arg(draft).args([
                    "--spec-type", &cfg.spec_type,
                    "--spec-draft-n-max", &cfg.spec_draft_n_max.to_string(),
                    "--n-gpu-layers-draft", "all",
                ]);
            }
        }
        #[cfg(windows)]
        command.creation_flags(0x0800_0000);
        let child = command.spawn().map_err(|e| {
            if let Some(ref log) = stderr_log {
                let _ = fs::remove_file(log);
            }
            format!("Cannot start llama-server: {e}")
        })?;
        crate::guard::tie(&child);
        let draft_model = cfg.draft_model.clone();
        Ok(Self {
            model,
            served_model: MODEL_ALIAS.to_owned(),
            ctx_size: ctx,
            requested_ctx: ctx,
            projector: projector.map(Path::to_path_buf),
            vision_capable: projector.is_some(),
            draft_model,
            launch_config: cfg,
            actual_ctx: None,
            supports_logprobs: true,
            child,
            temp_config: None,
            stderr_log,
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
        from_autotune: bool,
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

        let (stderr_stdio, stderr_log) = open_stderr_capture("prism-strata-stderr", port);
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
            .stdin(Stdio::null()).stdout(Stdio::null()).stderr(stderr_stdio)
            .kill_on_drop(true);
        #[cfg(windows)]
        command.creation_flags(0x0800_0000);
        let child = command.spawn().map_err(|e| {
            let _ = fs::remove_file(&temp_cfg);
            if let Some(ref log) = stderr_log {
                let _ = fs::remove_file(log);
            }
            format!("Cannot start Strata Qwen4 server: {e}")
        })?;
        crate::guard::tie(&child);
        Ok(Self {
            model,
            served_model,
            ctx_size: ctx,
            requested_ctx: ctx_size,
            projector: None,
            vision_capable: false,
            draft_model: None,
            launch_config: LaunchConfig {
                gpu_layers: "all".to_owned(),
                kv_cache: "q8_0".to_owned(),
                flash_attn: "on".to_owned(),
                ctx_size: ctx,
                draft_model: dflash2_pack.map(Path::to_path_buf),
                spec_type: if dflash2_pack.is_some() { "draft-dflash".to_owned() } else { "none".to_owned() },
                spec_draft_n_max: 4,
                from_autotune,
                vision_in_ram: false,
                moe_cache_fit: false,
            },
            actual_ctx: Some(ctx),
            supports_logprobs: false,
            child,
            temp_config: Some(temp_cfg),
            stderr_log,
            ready: false,
            endpoint: Endpoint { url: format!("http://127.0.0.1:{port}"), token },
        })
    }

    #[allow(clippy::too_many_arguments)]
    fn nemochonk_config(
        control_dir: &Path,
        engine_exe: &Path,
        model_path: &Path,
        tokenizer_dir: &Path,
        dmtp5_pack: Option<&Path>,
        vision_pack: Option<&Path>,
        served_model: &str,
        ctx: u32,
    ) -> serde_json::Value {
        let mut cfg = serde_json::json!({
            "arch": "nemochonk",
            "backend": "cuda",
            "exe": engine_exe.to_string_lossy().to_string(),
            "cwd": engine_exe.parent().unwrap_or(control_dir).to_string_lossy().to_string(),
            "tokenizer": tokenizer_dir.to_string_lossy().to_string(),
            "model_name": served_model,
            "reasoning_effort": "low",
            "reasoning_budget_tokens": 1536,
            "args": [
                "--model", model_path.to_string_lossy().to_string(),
                "--ctx", ctx.to_string(),
            ],
        });
        if let Some(pack) = dmtp5_pack {
            cfg["nemochonk_dmtp5"] = serde_json::json!(pack.to_string_lossy().to_string());
        }
        if let Some(vision) = vision_pack {
            cfg["nemochonk_vision"] = serde_json::json!(vision.to_string_lossy().to_string());
            cfg["nemochonk_vision_device"] = serde_json::json!(if vision_borrows_the_card(engine_exe) { "gpu" } else { "cpu" });
        }
        cfg
    }

    #[allow(clippy::too_many_arguments)]
    pub fn spawn_strata_nemochonk(
        model: PathBuf,
        python: &Path,
        control_dir: &Path,
        engine_exe: &Path,
        model_path: &Path,
        tokenizer_dir: &Path,
        dmtp5_pack: Option<&Path>,
        vision_pack: Option<&Path>,
        served_model: &str,
        ctx_size: u32,
        from_autotune: bool,
    ) -> Result<Self, String> {
        let ctx = ctx_size.clamp(8192, 65_536);
        let port = free_port()?;
        let token = uuid::Uuid::new_v4().simple().to_string();
        let cfg = Self::nemochonk_config(control_dir, engine_exe, model_path, tokenizer_dir, dmtp5_pack, vision_pack, served_model, ctx);
        let temp_cfg = std::env::temp_dir().join(format!(
            "prism-strata-ncx-{port}-{}.json",
            uuid::Uuid::new_v4().simple()
        ));
        fs::write(&temp_cfg, serde_json::to_string_pretty(&cfg).map_err(|e| e.to_string())?)
            .map_err(|e| format!("Cannot write Strata NemoChonk config: {e}"))?;

        let (stderr_stdio, stderr_log) = open_stderr_capture("prism-strata-ncx-stderr", port);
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
            .stdin(Stdio::null()).stdout(Stdio::null()).stderr(stderr_stdio)
            .kill_on_drop(true);
        #[cfg(windows)]
        command.creation_flags(0x0800_0000);
        let child = command.spawn().map_err(|e| {
            let _ = fs::remove_file(&temp_cfg);
            if let Some(ref log) = stderr_log {
                let _ = fs::remove_file(log);
            }
            format!("Cannot start Strata NemoChonk server: {e}")
        })?;
        crate::guard::tie(&child);
        Ok(Self {
            model,
            served_model: served_model.to_owned(),
            ctx_size: ctx,
            requested_ctx: ctx_size,
            projector: vision_pack.map(Path::to_path_buf),
            vision_capable: vision_pack.is_some(),
            draft_model: dmtp5_pack.map(Path::to_path_buf),
            launch_config: LaunchConfig {
                gpu_layers: "auto".to_owned(),
                kv_cache: "f16".to_owned(),
                flash_attn: "on".to_owned(),
                ctx_size: ctx,
                draft_model: dmtp5_pack.map(Path::to_path_buf),
                spec_type: if dmtp5_pack.is_some() { "draft-mtp".to_owned() } else { "none".to_owned() },
                spec_draft_n_max: 5,
                from_autotune,
                vision_in_ram: vision_pack.is_some() && !vision_borrows_the_card(engine_exe),
                moe_cache_fit: false,
            },
            actual_ctx: Some(ctx),
            supports_logprobs: false,
            child,
            temp_config: Some(temp_cfg),
            stderr_log,
            ready: false,
            endpoint: Endpoint { url: format!("http://127.0.0.1:{port}"), token },
        })
    }

    fn basalt_server_args(
        pack_path: &Path,
        engine_exe: &Path,
        port: u16,
        token: &str,
        ctx: u32,
        ple_io_ram: bool,
        has_vision: bool,
    ) -> Vec<std::ffi::OsString> {
        let ple_io = if ple_io_ram { "ram" } else { "direct" };
        let mut args: Vec<std::ffi::OsString> = vec![
            "-m".into(), "serve.server".into(),
            "--model".into(), pack_path.as_os_str().to_owned(),
            "--alias".into(), MODEL_ALIAS.into(),
            "--engine-bin".into(), engine_exe.as_os_str().to_owned(),
            "--host".into(), "127.0.0.1".into(),
            "--port".into(), port.to_string().into(),
            "--api-key".into(), token.into(),
            "--kv".into(), "int8".into(),
            "--max-context".into(), ctx.to_string().into(),
            "--ple-io".into(), ple_io.into(),
            "--reasoning-effort".into(), "low".into(),
            "--reasoning-budget-tokens".into(), "512".into(),
            "--health-loading".into(), "503".into(),
            "--fit-max-tokens".into(),
        ];
        if has_vision {
            args.push("--vision".into());
            args.push("dynamic".into());
        }
        if ple_io_ram {
            args.push("--resident-experts".into());
        }
        args
    }

    #[allow(clippy::too_many_arguments)]
    pub fn spawn_basalt(
        model: PathBuf,
        python: &Path,
        basalt_root: &Path,
        engine_exe: &Path,
        pack_path: &Path,
        ple_io_ram: bool,
        has_vision: bool,
        ctx_size: u32,
        from_autotune: bool,
    ) -> Result<Self, String> {
        let ctx = ctx_size.clamp(8192, 102_400);
        let port = free_port()?;
        let token = uuid::Uuid::new_v4().simple().to_string();
        let (stderr_stdio, stderr_log) = open_stderr_capture("prism-basalt-stderr", port);
        let mut command = Command::new(python);
        command
            .current_dir(basalt_root)
            .args(Self::basalt_server_args(pack_path, engine_exe, port, &token, ctx, ple_io_ram, has_vision))
            .stdin(Stdio::null()).stdout(Stdio::null()).stderr(stderr_stdio)
            .kill_on_drop(true);
        #[cfg(windows)]
        command.creation_flags(0x0800_0000);
        let child = command.spawn().map_err(|e| {
            if let Some(ref log) = stderr_log {
                let _ = fs::remove_file(log);
            }
            format!("Cannot start Basalt-RTX40 server: {e}")
        })?;
        crate::guard::tie(&child);
        Ok(Self {
            model,
            served_model: MODEL_ALIAS.to_owned(),
            ctx_size: ctx,
            requested_ctx: ctx_size,
            projector: None,
            vision_capable: has_vision,
            draft_model: None,
            launch_config: LaunchConfig {
                gpu_layers: "all".to_owned(),
                kv_cache: "q8_0".to_owned(),
                flash_attn: "on".to_owned(),
                ctx_size: ctx,
                draft_model: None,
                spec_type: "draft-dflash".to_owned(),
                spec_draft_n_max: 8,
                from_autotune,
                vision_in_ram: false,
                moe_cache_fit: false,
            },
            actual_ctx: Some(ctx),
            supports_logprobs: false,
            child,
            temp_config: None,
            stderr_log,
            ready: false,
            endpoint: Endpoint { url: format!("http://127.0.0.1:{port}"), token },
        })
    }

    #[allow(clippy::too_many_arguments)]
    pub fn spawn_qwen4_fast(
        model: PathBuf,
        python: &Path,
        serve_py: &Path,
        models_dir: &Path,
        cwd: &Path,
        site_packages: Option<&Path>,
        ctx_size: u32,
        from_autotune: bool,
    ) -> Result<Self, String> {
        // Reserve enough VRAM on <=16 GiB WDDM GPUs so CUDA Graph capture + KV cache never hit 0.00 GiB free
        // (which stalls startup >240s when WebView2 / desktop compositor is active).
        let free_mib = super::catalog::nvidia_free_vram_mib().unwrap_or(14_000.0);
        let max_safe_ctx = if free_mib < 18_000.0 { 32_768 } else { 131_072 };
        let ctx = ctx_size.clamp(4096, max_safe_ctx);
        let vram_reserve_mb: u32 = if free_mib < 15_500.0 { 3584 } else if free_mib < 20_000.0 { 3072 } else { 2048 };
        let port = free_port()?;
        let mut command = Command::new(python);
        command.current_dir(cwd);
        if let Some(sp) = site_packages {
            command.arg("-B").env("PYTHONPATH", sp);
        } else {
            command.args(["-I", "-B"]);
        }
        let clean_posix = |p: &Path| -> String {
            p.to_string_lossy()
                .trim_start_matches(r"\\?\")
                .replace('\\', "/")
        };
        let iq_exe = cwd.join(if cfg!(windows) { "qwen4_fast_iq.exe" } else { "qwen4_fast_iq" });
        let iq_dir = models_dir.join("iq3_xxs");
        let iq_weights = iq_dir.join("qwen4_iq.q4iq");
        let ple_gguf = iq_dir.join("Qwen4-35B-A3B-ngram-IQ4_NL.gguf");
        let dflash = iq_dir.join("dflash2_q4.q4iq");
        let custom_engine_cmd = if iq_exe.is_file() && iq_weights.is_file() && ple_gguf.is_file() && dflash.is_file() {
            Some(format!(
                "\"{}\" --model \"{}\" --ple-gguf \"{}\" --dflash \"{}\" --max-seq {} --kv int8 --vram-reserve-mb {} --serve-stdin",
                clean_posix(&iq_exe),
                clean_posix(&iq_weights),
                clean_posix(&ple_gguf),
                clean_posix(&dflash),
                ctx,
                vram_reserve_mb,
            ))
        } else {
            None
        };
        command
            .arg(serve_py)
            .args([
                "--host", "127.0.0.1",
                "--port", &port.to_string(),
                "--models-dir",
            ])
            .arg(models_dir);
        if let Some(ref engine_cmd) = custom_engine_cmd {
            command.args(["--engine-cmd", engine_cmd]);
        } else {
            command.args([
                "--track", "iq3_xxs",
                "--kv", "int8",
                "--max-seq", &ctx.to_string(),
            ]);
        }
        let (stderr_stdio, stderr_log) = open_stderr_capture("prism-qwen4fast-stderr", port);
        command
            .args([
                "--mode", "hybrid",
                "--reasoning-effort", "off",
                "--model-id", MODEL_ALIAS,
            ])
            .env("HF_HUB_DISABLE_TELEMETRY", "1")
            .env("DO_NOT_TRACK", "1")
            .env("PYTHONNOUSERSITE", "1")
            .stdin(Stdio::null()).stdout(Stdio::null()).stderr(stderr_stdio)
            .kill_on_drop(true);
        #[cfg(windows)]
        command.creation_flags(0x0800_0000);
        let child = command.spawn().map_err(|e| {
            if let Some(ref log) = stderr_log {
                let _ = fs::remove_file(log);
            }
            format!("Cannot start qwen4_fast server: {e}")
        })?;
        crate::guard::tie(&child);
        Ok(Self {
            model,
            served_model: MODEL_ALIAS.to_owned(),
            ctx_size: ctx,
            requested_ctx: ctx_size,
            projector: None,
            vision_capable: false,
            draft_model: None,
            launch_config: LaunchConfig {
                gpu_layers: "all".to_owned(),
                kv_cache: "q8_0".to_owned(),
                flash_attn: "on".to_owned(),
                ctx_size: ctx,
                draft_model: None,
                spec_type: "none".to_owned(),
                spec_draft_n_max: 4,
                from_autotune,
                vision_in_ram: false,
                moe_cache_fit: false,
            },
            actual_ctx: Some(ctx),
            supports_logprobs: false,
            child,
            temp_config: None,
            stderr_log,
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn integrated_graphics_are_left_alone_only_without_a_graphics_card() {
        let list = |names: &[&str]| names.iter().enumerate().fold("Available devices:\n".to_owned(), |text, (i, name)| {
            format!("{text}  Vulkan{i}: {name} (16268 MiB, 15500 MiB free)\n")
        });
        let intel = "Intel(R) UHD Graphics 770";
        assert!(only_integrated_graphics(&list(&[intel])));
        assert!(only_integrated_graphics(&list(&["AMD Radeon(TM) Graphics"])));
        assert!(!only_integrated_graphics(&list(&["AMD Radeon RX 7900 XTX", "AMD Radeon(TM) Graphics"])));
        assert!(!only_integrated_graphics(&list(&[intel, "Intel(R) Arc(TM) A770 Graphics"])));
        assert!(!only_integrated_graphics(&list(&[intel, "NVIDIA GeForce RTX 4080 SUPER"])));
        assert!(!only_integrated_graphics("Available devices:\n  (none)\n"));
        assert!(!only_integrated_graphics(""));
    }

    #[test]
    fn launch_config_sanitizes_untrusted_values() {
        let cfg = LaunchConfig {
            gpu_layers: "all --evil".into(),
            kv_cache: "invalid".into(),
            flash_attn: "weird".into(),
            ctx_size: 1024,
            draft_model: None,
            spec_type: "draft-simple".into(),
            spec_draft_n_max: 99,
            from_autotune: true,
            vision_in_ram: false,
            moe_cache_fit: true,
        }
        .sanitized();
        assert_eq!(cfg.gpu_layers, "auto");
        assert_eq!(cfg.kv_cache, "q8_0");
        assert_eq!(cfg.flash_attn, "auto");
        assert_eq!(cfg.ctx_size, 4096);
        assert_eq!(cfg.spec_type, "none");
        assert_eq!(cfg.spec_draft_n_max, 16);
        assert!(cfg.moe_cache_fit);
        assert!(cfg.summary().contains("MoE Cache"));
    }

    #[test]
    fn launch_config_preserves_valid_autotune_combo_and_summary() {
        let cfg = LaunchConfig {
            gpu_layers: "36".into(),
            kv_cache: "q4_0".into(),
            flash_attn: "on".into(),
            ctx_size: 32768,
            draft_model: Some(PathBuf::from("Qwen3-0.6B.gguf")),
            spec_type: "draft-simple".into(),
            spec_draft_n_max: 6,
            from_autotune: true,
            vision_in_ram: false,
            moe_cache_fit: true,
        }
        .sanitized();
        assert_eq!(cfg.gpu_layers, "36");
        assert_eq!(cfg.kv_cache, "q4_0");
        assert_eq!(cfg.flash_attn, "on");
        assert_eq!(cfg.ctx_size, 32768);
        assert_eq!(cfg.spec_type, "draft-simple");
        assert_eq!(cfg.spec_draft_n_max, 6);
        assert!(!cfg.moe_cache_fit);
        assert_eq!(cfg.summary(), "GPU 36L · KV q4_0 · FA on · Ctx 32K · Draft Qwen3-0.6B");
    }

    #[test]
    fn launch_config_allows_native_mtp_without_external_draft_file() {
        let cfg = LaunchConfig {
            gpu_layers: "all".into(),
            kv_cache: "q8_0".into(),
            flash_attn: "on".into(),
            ctx_size: 16384,
            draft_model: None,
            spec_type: "draft-mtp".into(),
            spec_draft_n_max: 4,
            from_autotune: true,
            vision_in_ram: false,
            moe_cache_fit: false,
        }
        .sanitized();
        assert_eq!(cfg.spec_type, "draft-mtp");
        assert_eq!(cfg.summary(), "GPU 100% · KV q8_0 · FA on · Ctx 16K · Draft draft-mtp");
    }

    #[test]
    fn basalt_launch_args_clamp_max_tokens_to_remaining_context() {
        let args: Vec<String> = Runtime::basalt_server_args(
            Path::new("model.basalt"),
            Path::new("basalt.exe"),
            8080,
            "tok",
            32_768,
            false,
            true,
        )
        .into_iter()
        .map(|s| s.to_string_lossy().into_owned())
        .collect();
        assert!(args.contains(&"--fit-max-tokens".to_owned()));
        assert!(args.windows(2).any(|w| w == ["--max-context", "32768"]));
        assert!(args.windows(2).any(|w| w == ["--vision", "dynamic"]));
        assert!(!args.contains(&"--resident-experts".to_owned()));
    }

    #[test]
    fn nemochonk_reads_pictures_on_the_card_only_where_the_engine_lends_the_memory() {
        let root = std::env::temp_dir().join(format!("prism-ncx-{}", uuid::Uuid::new_v4().simple()));
        let device = |engine: &str, component: Option<&str>| {
            let dir = root.join(engine);
            fs::create_dir_all(&dir).unwrap();
            if let Some(text) = component {
                fs::write(dir.join("engine-component.json"), text).unwrap();
            }
            let file = Path::new("file");
            Runtime::nemochonk_config(&root, &dir.join("strata-nemochonk.exe"), file, file, None, Some(file), "m", 32_768)
                ["nemochonk_vision_device"].as_str().unwrap().to_owned()
        };
        // Since 0.1.99 the engine borrows the memory for a picture and gives it back; before, it kept it.
        assert_eq!(device("a", Some(r#"{"version": "0.1.101"}"#)), "gpu");
        assert_eq!(device("b", Some(r#"{"version": "0.1.99"}"#)), "gpu");
        assert_eq!(device("c", Some(r#"{"version": "0.1.97"}"#)), "cpu");
        assert_eq!(device("d", Some("not json")), "cpu");
        assert_eq!(device("nemochonk-0.1.101", None), "cpu", "an engine that does not say its version stays as it was");
        let file = Path::new("file");
        let plain = Runtime::nemochonk_config(&root, file, file, file, None, None, "m", 32_768);
        assert!(plain.get("nemochonk_vision_device").is_none());
        fs::remove_dir_all(root).unwrap();
    }
}
