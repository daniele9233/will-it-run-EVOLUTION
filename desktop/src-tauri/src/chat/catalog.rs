use serde::{Deserialize, Serialize};
use std::{collections::HashSet, env, fs, io::Read, path::{Path, PathBuf}};
use tauri::{AppHandle, Manager};

const SERVER: &str = if cfg!(windows) { "llama-server.exe" } else { "llama-server" };

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BackendInfo {
    pub id: String,
    pub label: String,
    pub available: bool,
    pub default_url: String,
    pub formats: Vec<String>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Model {
    id: String,
    name: String,
    size: u64,
    vision: bool,
    projector_size: u64,
    needs_external: bool,
    format: String,
    recommended_backend: String,
    architecture: Option<String>,
    layers: Option<u32>,
    max_context: Option<u32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    expert_count: Option<u32>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Catalog {
    directory: PathBuf,
    runtime: Option<PathBuf>,
    models: Vec<Model>,
    gpu: Option<String>,
    backends: Vec<BackendInfo>,
}

#[derive(Default)]
struct GgufMeta {
    architecture: Option<String>,
    layers: Option<u32>,
    max_context: Option<u32>,
    expert_count: Option<u32>,
    needs_external: bool,
}

fn read_u32(buf: &[u8], pos: &mut usize) -> Option<u32> {
    let slice = buf.get(*pos..*pos + 4)?;
    *pos += 4;
    Some(u32::from_le_bytes(slice.try_into().ok()?))
}

fn read_u64(buf: &[u8], pos: &mut usize) -> Option<u64> {
    let slice = buf.get(*pos..*pos + 8)?;
    *pos += 8;
    Some(u64::from_le_bytes(slice.try_into().ok()?))
}

fn read_str<'a>(buf: &'a [u8], pos: &mut usize) -> Option<&'a str> {
    let len = read_u64(buf, pos)? as usize;
    let slice = buf.get(*pos..*pos + len)?;
    *pos += len;
    std::str::from_utf8(slice).ok()
}

fn skip_gguf_value(buf: &[u8], pos: &mut usize, vtype: u32) -> Option<(Option<u64>, Option<String>)> {
    let scalar_len = |t: u32| match t {
        0 | 1 | 7 => Some(1),
        2 | 3 => Some(2),
        4 | 5 | 6 => Some(4),
        10 | 11 | 12 => Some(8),
        _ => None,
    };
    if let Some(len) = scalar_len(vtype) {
        let start = *pos;
        if start + len > buf.len() { return None; }
        *pos += len;
        let num = match vtype {
            4 => Some(u32::from_le_bytes(buf[start..start + 4].try_into().ok()?) as u64),
            5 => i32::from_le_bytes(buf[start..start + 4].try_into().ok()?).try_into().ok(),
            10 => Some(u64::from_le_bytes(buf[start..start + 8].try_into().ok()?)),
            _ => None,
        };
        return Some((num, None));
    }
    if vtype == 8 {
        let s = read_str(buf, pos)?;
        return Some((None, Some(s.to_owned())));
    }
    if vtype == 9 {
        let etype = read_u32(buf, pos)?;
        let count = read_u64(buf, pos)? as usize;
        if let Some(len) = scalar_len(etype) {
            let skip = count.checked_mul(len)?;
            if *pos + skip > buf.len() { return None; }
            *pos += skip;
        } else {
            if count > 4096 { return None; }
            for _ in 0..count {
                skip_gguf_value(buf, pos, etype)?;
            }
        }
        return Some((None, None));
    }
    None
}

fn read_gguf_meta(model: &Path) -> GgufMeta {
    let mut meta = GgufMeta::default();
    let Ok(file) = fs::File::open(model) else { return meta };
    let mut buf = Vec::with_capacity(65536);
    if file.take(65536).read_to_end(&mut buf).is_err() || buf.len() < 24 || !buf.starts_with(b"GGUF") {
        return meta;
    }
    let mut pos = 4;
    let Some(_version) = read_u32(&buf, &mut pos) else { return meta };
    let Some(_tensors) = read_u64(&buf, &mut pos) else { return meta };
    let Some(n_kv) = read_u64(&buf, &mut pos) else { return meta };
    for _ in 0..n_kv.min(96) {
        let Some(key) = read_str(&buf, &mut pos).map(str::to_owned) else { break };
        let Some(vtype) = read_u32(&buf, &mut pos) else { break };
        let Some((num, text)) = skip_gguf_value(&buf, &mut pos, vtype) else { break };
        if key == "general.architecture" {
            if let Some(arch) = text {
                if arch == "strata-ple" { meta.needs_external = true; }
                meta.architecture = Some(arch);
            }
        } else if key == "split.no" && num.is_some_and(|n| n != 0) {
            meta.needs_external = true;
        } else if key.ends_with(".block_count") {
            meta.layers = num.and_then(|n| u32::try_from(n).ok());
        } else if key.ends_with(".context_length") {
            meta.max_context = num.and_then(|n| u32::try_from(n).ok());
        } else if key.ends_with(".expert_count") {
            meta.expert_count = num.and_then(|n| u32::try_from(n).ok());
        }
    }
    // Check fallback marker for strata-ple / auxiliary split even if KV parse stopped early.
    if !meta.needs_external {
        const SPLIT: &[u8] = b"\x08\0\0\0\0\0\0\0split.no\x02\0\0\0";
        let part_offset = 24 + SPLIT.len();
        if buf.get(24..part_offset) == Some(SPLIT)
            && buf.get(part_offset..part_offset + 2).is_some_and(|bytes| bytes != [0, 0]) {
            meta.needs_external = true;
        }
    }
    meta
}

pub fn model_directory(app: &AppHandle, directory: Option<&Path>) -> Result<PathBuf, String> {
    if let Some(path) = directory {
        if !path.is_absolute() || !path.is_dir() {
            return Err("invalid_directory".into());
        }
        return Ok(path.to_path_buf());
    }
    if let Some(path) = env::var_os("PRISM_MODELS_DIR") {
        return model_directory(app, Some(Path::new(&path)));
    }
    if let Some(libraries) = configured_model_libraries() {
        return Ok(libraries.primary);
    }
    if let Some(path) = portable_models_dir() {
        return Ok(path);
    }
    let roaming = app.path().app_data_dir().map_err(|e| e.to_string())?.join("models");
    let local = app.path().app_local_data_dir().map_err(|e| e.to_string())?.join("models");
    Ok(library_folder(Path::new(if cfg!(windows) { r"D:\Models" } else { "" }), roaming, local))
}

/// The same local folder the Python engine downloads to: models weigh gigabytes and must not roam with the profile.
fn library_folder(shared: &Path, roaming: PathBuf, local: PathBuf) -> PathBuf {
    if shared.is_dir() {
        shared.into()
    } else if roaming.is_dir() {
        roaming
    } else {
        local
    }
}

fn portable_root() -> Option<PathBuf> {
    let exe = env::current_exe().ok()?;
    let root = exe.parent()?;
    root.join("models").is_dir().then(|| root.to_path_buf())
}

pub(crate) fn portable_models_dir() -> Option<PathBuf> {
    portable_root().map(|root| root.join("models"))
}

#[derive(Deserialize, Serialize)]
pub(crate) struct ModelLibraries {
    pub(crate) primary: PathBuf,
    additional: PathBuf,
}

pub(crate) fn configured_model_libraries() -> Option<ModelLibraries> {
    let exe = env::current_exe().ok()?;
    let root = exe.parent()?;
    let data = fs::read(root.join("model-libraries.json")).ok()?;
    let config: ModelLibraries = serde_json::from_slice(&data).ok()?;
    let primary = root.join(config.primary);
    let additional = root.join(config.additional);
    primary.is_dir().then_some(ModelLibraries { primary, additional })
}

fn model_roots(directory: &Path) -> impl Iterator<Item = PathBuf> {
    let additional = configured_model_libraries().and_then(|libraries| {
        let selected = directory.canonicalize().ok()?;
        let linked = libraries.additional.canonicalize().ok()?;
        (libraries.primary.canonicalize().ok()? == selected && linked != selected && linked.is_dir())
            .then_some(libraries.additional)
    });
    std::iter::once(directory.to_path_buf()).chain(additional)
}

pub fn runtime(app: &AppHandle) -> Option<PathBuf> {
    if let Some(path) = env::var_os("PRISM_LLAMA_SERVER").map(PathBuf::from) {
        return (path.is_absolute() && path.is_file()).then_some(path);
    }
    let latest_local_llama = if cfg!(windows) {
        let base = Path::new(r"D:\Models\llama.cpp");
        fs::read_dir(base).ok().and_then(|rd| {
            let mut dirs: Vec<PathBuf> = rd
                .flatten()
                .map(|e| e.path())
                .filter(|p| p.is_dir() && p.join(SERVER).is_file())
                .collect();
            dirs.sort_by_key(|p| {
                let name = p.file_name().and_then(|n| n.to_str()).unwrap_or("");
                let num: u64 = name
                    .rsplit_once('b')
                    .and_then(|(_, d)| d.parse::<u64>().ok())
                    .unwrap_or(0);
                (num, name.to_owned())
            });
            dirs.pop()
        })
    } else {
        None
    };
    [
        portable_root().map(|path| path.join("runtime")),
        app.path().app_local_data_dir().ok().map(|path| path.join("runtime")),
        app.path().resource_dir().ok().map(|path| path.join("runtime")),
        env::current_exe().ok().and_then(|path| path.parent().map(|dir| dir.join("runtime"))),
        latest_local_llama,
        cfg!(windows).then(|| PathBuf::from(r"D:\Models\llama.cpp\runtime-b13145")),
    ].into_iter().flatten().map(|path| path.join(SERVER)).find(|path| path.is_file())
}

pub(crate) fn bundled_runtime_for_model(model: &Path) -> Option<PathBuf> {
    // Models bundled inside a self-contained runtime tree (e.g. `.../muse-glimmer/models/<model>/<file>.gguf`
    // with sibling `.../muse-glimmer/runtime/llama-server(.exe)`) must run on their matching binary so
    // custom architectures / vision projectors (like `muse-glimmer-1.5`) never crash on a generic llama-server.
    for ancestor in model.ancestors().skip(1).take(4) {
        if ancestor
            .file_name()
            .and_then(|n| n.to_str())
            .is_some_and(|n| n.eq_ignore_ascii_case("models"))
        {
            if let Some(bundle_root) = ancestor.parent() {
                let candidate = bundle_root.join("runtime").join(SERVER);
                if candidate.is_file() {
                    return Some(candidate);
                }
            }
        }
    }
    if is_muse_glimmer_15(model) {
        if let Some(libraries) = configured_model_libraries() {
            for lib in [libraries.additional, libraries.primary] {
                if let Some(bundle_root) = lib.parent() {
                    let candidate = bundle_root.join("runtime").join(SERVER);
                    if candidate.is_file() {
                        return Some(candidate);
                    }
                }
            }
        }
    }
    None
}

pub fn runtime_for_model(app: &AppHandle, model: &Path) -> Option<PathBuf> {
    if let Some(path) = env::var_os("PRISM_LLAMA_SERVER").map(PathBuf::from) {
        return (path.is_absolute() && path.is_file()).then_some(path);
    }
    if let Some(bundled) = bundled_runtime_for_model(model) {
        return Some(bundled);
    }
    runtime(app)
}

fn command_on_path(bin: &str) -> bool {
    let Some(paths) = env::var_os("PATH") else { return false };
    let exts: &[&str] = if cfg!(windows) { &["", ".exe", ".cmd", ".bat"] } else { &[""] };
    env::split_paths(&paths).any(|dir| exts.iter().any(|ext| dir.join(format!("{bin}{ext}")).is_file()))
}

pub fn detect_backends(app: &AppHandle) -> Vec<BackendInfo> {
    let llama_ok = runtime(app).is_some() || command_on_path("llama-server");
    let strata_legacy_ok = cfg!(windows)
        && Path::new(r"D:\Models-Runtime\Qwen4-Strata-512K").is_dir()
        && Path::new(r"D:\Models\Qwen4-Strata-512K\Qwen4-35B-A3B-Compact.strata").is_file();
    let strata_found = find_nemochonk_strata_runtime();
    let strata_label = strata_found
        .as_ref()
        .map(|(root, _, ctrl, _)| strata_version_label(root, ctrl))
        .unwrap_or_else(|| "Strata Engine".into());
    let strata_ok = strata_found.is_some() || strata_legacy_ok;
    let basalt_ok = find_basalt_runtime().is_some();
    let qwen4_fast_ok = cfg!(windows)
        && Path::new(r"D:\Models\qwen4_fast\src\qwen4_fast_iq.exe").is_file()
        && Path::new(r"D:\Models\qwen4_fast\src\tools\serve.py").is_file();
    let mlx_ok = cfg!(target_os = "macos") && (command_on_path("mlx_lm.server") || command_on_path("mlx_lm"));
    let vllm_ok = command_on_path("vllm");
    let exl2_ok = command_on_path("tabby") || command_on_path("exllamav2");
    let ollama_ok = command_on_path("ollama");
    vec![
        BackendInfo {
            id: "llama.cpp".into(),
            label: "llama.cpp (GGUF)".into(),
            available: llama_ok,
            default_url: "http://127.0.0.1:8080/v1".into(),
            formats: vec!["gguf".into()],
        },
        BackendInfo {
            id: "strata".into(),
            label: strata_label,
            available: strata_ok,
            default_url: "http://127.0.0.1:8080/v1".into(),
            formats: vec!["strata".into(), "gguf".into()],
        },
        BackendInfo {
            id: "basalt".into(),
            label: "Basalt-RTX40 (CUDA)".into(),
            available: basalt_ok,
            default_url: "http://127.0.0.1:8080/v1".into(),
            formats: vec!["basalt".into()],
        },
        BackendInfo {
            id: "qwen4_fast".into(),
            label: "qwen4_fast (CUDA)".into(),
            available: qwen4_fast_ok,
            default_url: "http://127.0.0.1:8080/v1".into(),
            formats: vec!["q4iq".into(), "gguf".into()],
        },
        BackendInfo {
            id: "mlx".into(),
            label: "MLX (Apple Silicon)".into(),
            available: mlx_ok,
            default_url: "http://127.0.0.1:8080/v1".into(),
            formats: vec!["mlx".into(), "safetensors".into()],
        },
        BackendInfo {
            id: "vllm".into(),
            label: "vLLM (OpenAI API)".into(),
            available: vllm_ok,
            default_url: "http://127.0.0.1:8000/v1".into(),
            formats: vec!["safetensors".into(), "gptq".into(), "awq".into(), "gguf".into()],
        },
        BackendInfo {
            id: "exllamav2".into(),
            label: "ExLlamaV2 / TabbyAPI".into(),
            available: exl2_ok,
            default_url: "http://127.0.0.1:5000/v1".into(),
            formats: vec!["exl2".into(), "safetensors".into()],
        },
        BackendInfo {
            id: "ollama".into(),
            label: "Ollama (Local API)".into(),
            available: ollama_ok,
            default_url: "http://127.0.0.1:11434/v1".into(),
            formats: vec!["gguf".into(), "ollama".into()],
        },
        BackendInfo {
            id: "external".into(),
            label: "OpenAI-compatible / Custom".into(),
            available: true,
            default_url: "http://127.0.0.1:8080/v1".into(),
            formats: vec!["gguf".into(), "strata".into(), "basalt".into(), "safetensors".into(), "mlx".into(), "exl2".into()],
        },
    ]
}

fn is_model(path: &Path) -> bool {
    let Some(name) = path.file_stem().and_then(|name| name.to_str()) else { return false };
    let name = name.to_ascii_lowercase();
    let extension = path.extension().and_then(|ext| ext.to_str()).unwrap_or_default();
    if extension.eq_ignore_ascii_case("basalt") {
        // Multi-part Basalt packs are named `NAME-01.basalt`, `NAME-02.basalt`; only part 1 is runnable.
        if let Some((_, tail)) = name.rsplit_once('-') {
            if tail.len() == 2 && tail.bytes().all(|c| c.is_ascii_digit()) {
                return tail == "01";
            }
        }
        return true;
    }
    if !extension.eq_ignore_ascii_case("gguf")
        || name.contains("mmproj") || name.contains("-draft-") || name.ends_with("-draft")
        || ["dflash-", "dspark-", "mtp-"].iter().any(|aux| name.starts_with(aux)) || name.ends_with("-lora") {
        return false;
    }
    if let Some((head, total)) = name.rsplit_once("-of-") {
        if total.len() == 5 && total.bytes().all(|c| c.is_ascii_digit()) {
            return head.ends_with("-00001");
        }
    }
    true
}

pub fn resolve_model(directory: &Path, id: &str) -> Result<PathBuf, String> {
    // Keep absolute paths and traversal outside the model library out of the command.
    let relative = Path::new(id);
    if relative.components().any(|part| !matches!(part, std::path::Component::Normal(_))) {
        return Err("invalid_model".into());
    }
    for root in model_roots(directory) {
        let Ok(root) = root.canonicalize() else { continue };
        let Ok(model) = root.join(relative).canonicalize() else { continue };
        if model.starts_with(&root) && model.is_file() && is_model(&model) {
            return Ok(model);
        }
    }
    Err("invalid_model".into())
}

pub fn resolve_draft_model(directory: &Path, id: &str) -> Result<PathBuf, String> {
    let relative = Path::new(id);
    if relative.components().any(|part| !matches!(part, std::path::Component::Normal(_))) {
        return Err("invalid_draft_model".into());
    }
    for root in model_roots(directory) {
        let Ok(root) = root.canonicalize() else { continue };
        let Ok(draft) = root.join(relative).canonicalize() else { continue };
        let is_gguf = draft.extension().and_then(|e| e.to_str()).is_some_and(|e| e.eq_ignore_ascii_case("gguf"));
        let stem = draft.file_stem().and_then(|s| s.to_str()).unwrap_or_default().to_ascii_lowercase();
        if draft.starts_with(&root) && draft.is_file() && is_gguf && !stem.contains("mmproj") && !stem.ends_with("-lora") {
            return Ok(draft);
        }
    }
    Err("invalid_draft_model".into())
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DraftCandidateInfo {
    pub id: String,
    pub name: String,
    pub size_bytes: u64,
    pub architecture: Option<String>,
    pub spec_type: String,
    pub n_max: u32,
}

pub fn find_draft_candidates(directory: &Path, target_model: &Path) -> Vec<DraftCandidateInfo> {
    let target_canon = target_model.canonicalize().unwrap_or_else(|_| target_model.to_path_buf());
    let target_size = fs::metadata(&target_canon).map(|m| m.len()).unwrap_or(0);
    let target_meta = read_gguf_meta(&target_canon);
    let target_arch = target_meta.architecture.as_deref().map(str::to_ascii_lowercase);
    let target_parent = target_canon.parent().map(Path::to_path_buf);

    let mut out: Vec<DraftCandidateInfo> = Vec::new();
    let mut seen: HashSet<PathBuf> = HashSet::new();

    // 1. Exact paired dflash-* draft model if present
    if let Some(dflash) = dflash_draft(&target_canon) {
        if let Ok(canon) = dflash.canonicalize() {
            if seen.insert(canon.clone()) {
                for root in model_roots(directory) {
                    let Ok(rc) = root.canonicalize() else { continue };
                    if let Ok(rel) = canon.strip_prefix(&rc) {
                        if let (Some(id), Some(name)) = (rel.to_str(), canon.file_stem().and_then(|s| s.to_str())) {
                            let size_bytes = fs::metadata(&canon).map(|m| m.len()).unwrap_or(0);
                            out.push(DraftCandidateInfo {
                                id: id.to_owned(),
                                name: name.to_owned(),
                                size_bytes,
                                architecture: Some("dflash".to_owned()),
                                spec_type: "draft-dflash".to_owned(),
                                n_max: 4,
                            });
                            break;
                        }
                    }
                }
            }
        }
    }

    // 2. Scan model libraries for sibling *-draft*.gguf or smaller same-architecture GGUF models
    let max_draft_bytes: u64 = (4_500_u64 * 1024 * 1024).min(if target_size > 0 { (target_size * 38) / 100 } else { 4_500_u64 * 1024 * 1024 });
    for root in model_roots(directory) {
        let Ok(root_canon) = root.canonicalize() else { continue };
        let mut pending = vec![root_canon.clone()];
        while let Some(folder) = pending.pop() {
            let Ok(entries) = fs::read_dir(&folder) else { continue };
            for entry in entries.flatten() {
                let Ok(kind) = entry.file_type() else { continue };
                let path = entry.path();
                let fname = entry.file_name().to_string_lossy().to_ascii_lowercase();
                if kind.is_dir() && !fname.starts_with('.') {
                    pending.push(path);
                    continue;
                }
                if !kind.is_file() || !fname.ends_with(".gguf") || fname.contains("mmproj") || fname.ends_with("-lora.gguf") {
                    continue;
                }
                let Ok(canon) = path.canonicalize() else { continue };
                if canon == target_canon || !seen.insert(canon.clone()) {
                    continue;
                }
                let Ok(meta_fs) = fs::metadata(&canon) else { continue };
                let size_bytes = meta_fs.len();
                let stem = canon.file_stem().and_then(|s| s.to_str()).unwrap_or_default().to_owned();
                let stem_low = stem.to_ascii_lowercase();
                if let Some((head, total)) = stem_low.rsplit_once("-of-") {
                    if total.len() == 5 && total.bytes().all(|c| c.is_ascii_digit()) && !head.ends_with("-00001") {
                        continue;
                    }
                }
                let is_sibling_draft = target_parent.as_deref() == canon.parent()
                    && (stem_low.contains("-draft") || stem_low.starts_with("dflash-"));
                let gguf = read_gguf_meta(&canon);
                if gguf.needs_external {
                    continue;
                }
                let arch_low = gguf.architecture.as_deref().map(str::to_ascii_lowercase);
                let is_dflash = arch_low.as_deref() == Some("dflash");
                let same_arch_small = target_arch.is_some()
                    && arch_low == target_arch
                    && size_bytes > 0
                    && size_bytes <= max_draft_bytes;
                if !is_sibling_draft && !same_arch_small {
                    continue;
                }
                let Ok(rel) = canon.strip_prefix(&root_canon) else { continue };
                let Some(id) = rel.to_str() else { continue };
                out.push(DraftCandidateInfo {
                    id: id.to_owned(),
                    name: stem,
                    size_bytes,
                    architecture: gguf.architecture,
                    spec_type: if is_dflash { "draft-dflash".to_owned() } else { "draft-simple".to_owned() },
                    n_max: if is_dflash { 4 } else { 6 },
                });
            }
        }
    }

    out.sort_by(|a, b| {
        let a_pri = if a.spec_type == "draft-dflash" { 0 } else { 1 };
        let b_pri = if b.spec_type == "draft-dflash" { 0 } else { 1 };
        a_pri.cmp(&b_pri).then_with(|| a.size_bytes.cmp(&b.size_bytes))
    });
    out.truncate(8);
    out
}

pub fn dflash_draft(model: &Path) -> Option<PathBuf> {
    let name = model.file_name()?.to_str()?;
    let draft = model.with_file_name(format!("dflash-{name}"));
    if !draft.symlink_metadata().ok()?.file_type().is_file() {
        return None;
    }
    (read_gguf_meta(&draft).architecture.as_deref() == Some("dflash")).then_some(draft)
}

pub fn is_muse_glimmer_15(model: &Path) -> bool {
    model.file_stem().and_then(|name| name.to_str())
        .is_some_and(|name| name.to_ascii_lowercase().starts_with("muse-glimmer-1.5-"))
}

pub fn is_large_vision_gguf(model: &Path) -> bool {
    model.file_stem().and_then(|name| name.to_str()).is_some_and(|name| {
        let low = name.to_ascii_lowercase();
        low.starts_with("muse-glimmer-1.5-") || low.starts_with("qwen4-")
    })
}

pub fn projector_for_turn(model: &Path, projector: Option<PathBuf>, uses_vision: bool) -> Option<PathBuf> {
    // Load the mmproj vision projector on demand for 30B+ models so text-only turns stay
    // fast and spill-free on 16 GiB GPUs while image/video turns always use full vision.
    projector.filter(|_| uses_vision || !is_large_vision_gguf(model))
}

/// The name of a model without its quantization: every size of the same model shares it.
fn model_base(stem: &str) -> String {
    let stem = stem.to_ascii_lowercase().replace(['_', '.'], "-");
    let is_quant = |part: &str| {
        matches!(part, "ud" | "f16" | "bf16" | "f32" | "mxfp4" | "nvfp4")
            || part.trim_start_matches('i').strip_prefix('q').is_some_and(|rest| rest.starts_with(|c: char| c.is_ascii_digit()))
    };
    stem.split('-').take_while(|part| !is_quant(part)).collect::<Vec<_>>().join("-")
}

/// Which vision file to use when a model has several: F16 runs on every backend, F32 is twice the size for nothing.
fn projector_rank(name: &str) -> u8 {
    if name.contains("bf16") { 1 } else if name.contains("f16") { 0 } else if name.contains("f32") { 3 } else { 2 }
}

pub fn projector(model: &Path) -> Option<PathBuf> {
    let stem = model.file_stem()?.to_str()?.to_ascii_lowercase();
    let parent = model.parent()?;
    let mut matched = Vec::new();
    let mut generic = Vec::new();
    for entry in fs::read_dir(parent).ok()?.flatten() {
        if !entry.file_type().is_ok_and(|kind| kind.is_file()) { continue; }
        let path = entry.path();
        let name = entry.file_name().to_string_lossy().to_ascii_lowercase();
        if !name.ends_with(".gguf") || !name.contains("mmproj") { continue; }
        let prefix: String = name.split("mmproj").next().unwrap_or_default().trim_end_matches(['.', '-', '_']).into();
        if !prefix.is_empty() && stem.starts_with(&prefix) { matched.push((name, path)); }
        else { generic.push((name, path)); }
    }
    if matched.is_empty() {
        // The usual GGUF layout keeps the projector with the quantizations of the same model.
        let model_family = parent.file_name()?.to_str()?.to_ascii_lowercase();
        let family = model_family.split(['-', '_']).take(2).collect::<Vec<_>>().join("-");
        let base = model_base(&stem);
        let one_model = || fs::read_dir(parent).is_ok_and(|files| files.flatten().map(|file| file.path()).filter(|path| is_model(path))
            .all(|path| path.file_stem().and_then(|name| name.to_str()).is_some_and(|name| model_base(name) == base)));
        matched = generic.into_iter().filter(|(name, _)| {
            let Some(rest) = name.strip_prefix("mmproj") else { return false };
            let rest = rest.trim_end_matches(".gguf").replace('_', "-");
            let rest = rest.trim_matches('-');
            // Without the model's name in it, the file belongs to the only model of the folder.
            rest.is_empty() || rest.contains(&family)
                || (matches!(rest.trim_start_matches("model-"), "f16" | "bf16" | "f32" | "q8-0") && one_model())
        }).collect();
    }
    matched.into_iter().min_by_key(|(name, _)| projector_rank(name)).map(|(_, path)| path)
}

#[derive(Clone, Debug)]
pub enum LocalEngine {
    LlamaCpp,
    Qwen4Strata {
        python: PathBuf,
        control_dir: PathBuf,
        engine_exe: PathBuf,
        strata_model: PathBuf,
        ple_gguf: PathBuf,
        tokenizer_dir: PathBuf,
        dflash2_pack: Option<PathBuf>,
        dflash2_vocab: Option<PathBuf>,
    },
    NemoChonkStrata {
        python: PathBuf,
        control_dir: PathBuf,
        engine_exe: PathBuf,
        model_path: PathBuf,
        tokenizer_dir: PathBuf,
        dmtp5_pack: Option<PathBuf>,
        vision_pack: Option<PathBuf>,
        served_model: String,
    },
    BasaltRtx40 {
        python: PathBuf,
        basalt_root: PathBuf,
        engine_exe: PathBuf,
        pack_path: PathBuf,
        ple_io_ram: bool,
        has_vision: bool,
    },
    Qwen4Fast {
        python: PathBuf,
        serve_py: PathBuf,
        models_dir: PathBuf,
        cwd: PathBuf,
        site_packages: Option<PathBuf>,
    },
}

pub(super) fn version_numbers(name: &str) -> Vec<u64> {
    let mut nums = Vec::new();
    let mut cur: Option<u64> = None;
    for ch in name.chars() {
        if let Some(d) = ch.to_digit(10) {
            cur = Some(cur.unwrap_or(0).saturating_mul(10).saturating_add(u64::from(d)));
        } else if let Some(n) = cur.take() {
            nums.push(n);
        }
    }
    nums.extend(cur);
    nums
}

fn version_sort_key(name: &str) -> (Vec<u64>, String) {
    (version_numbers(name), name.to_ascii_lowercase())
}

fn pick_latest_dir(parent: &Path, prefix: &str, check: impl Fn(&Path) -> bool) -> Option<PathBuf> {
    let mut dirs: Vec<PathBuf> = fs::read_dir(parent).ok()?.flatten()
        .filter(|e| e.file_type().is_ok_and(|t| t.is_dir()))
        .map(|e| e.path())
        .filter(|p| {
            p.file_name().and_then(|n| n.to_str())
                .is_some_and(|n| n.starts_with(prefix)) && check(p)
        })
        .collect();
    dirs.sort_by_key(|p| {
        let name = p.file_name().and_then(|n| n.to_str()).unwrap_or("");
        version_sort_key(name)
    });
    dirs.pop()
}

fn find_strata_bundle(ple_gguf: &Path) -> Option<LocalEngine> {
    let fname = ple_gguf.file_name()?.to_str()?.to_ascii_lowercase();
    if !fname.contains("qwen4") || (!fname.contains("ple") && !fname.contains("strata")) {
        return None;
    }
    let runtime_roots = [
        env::var_os("PRISM_STRATA_RUNTIME_DIR").map(PathBuf::from),
        cfg!(windows).then(|| PathBuf::from(r"D:\Models-Runtime\Qwen4-Strata-512K")),
    ];
    let runtime_root = runtime_roots.into_iter().flatten().find(|p| p.is_dir())?;
    let control_dir = pick_latest_dir(&runtime_root, "control-", |d| {
        d.join("python").join("python.exe").is_file() && d.join("serve").join("server.py").is_file()
    })?;
    let engine_dir = pick_latest_dir(&runtime_root, "runtime-", |d| {
        d.join("strata-q4-lite.exe").is_file()
    })?;
    let engine_exe = engine_dir.join("strata-q4-lite.exe");
    let python = control_dir.join("python").join("python.exe");

    // Locate the Qwen4-Strata-512K weights folder (beside D:\Models or sibling of strata-engine)
    let mut weight_candidates = Vec::new();
    if let Some(env_dir) = env::var_os("PRISM_STRATA_MODEL_DIR").map(PathBuf::from) {
        weight_candidates.push(env_dir);
    }
    if let Some(root) = ple_gguf.ancestors().nth(3) {
        weight_candidates.push(root.join("Qwen4-Strata-512K"));
    }
    if cfg!(windows) {
        weight_candidates.push(PathBuf::from(r"D:\Models\Qwen4-Strata-512K"));
    }
    let weights_dir = weight_candidates.into_iter().find(|d| {
        d.join("Qwen4-35B-A3B-Compact.strata").is_file() && d.join("tokenizer").is_dir()
    })?;
    let strata_model = weights_dir.join("Qwen4-35B-A3B-Compact.strata");
    let tokenizer_dir = weights_dir.join("tokenizer");
    let dflash_dir = weights_dir.join("dflash2");
    let dflash2_pack = dflash_dir.join("qwen4-35b-a3b-dflash2.q4_0-selq4.pack");
    let dflash2_vocab = dflash_dir.join("draft_vocab.bin");
    let (dflash2_pack, dflash2_vocab) = if dflash2_pack.is_file() && dflash2_vocab.is_file() {
        (Some(dflash2_pack), Some(dflash2_vocab))
    } else {
        (None, None)
    };
    Some(LocalEngine::Qwen4Strata {
        python,
        control_dir,
        engine_exe,
        strata_model,
        ple_gguf: ple_gguf.to_path_buf(),
        tokenizer_dir,
        dflash2_pack,
        dflash2_vocab,
    })
}

fn venv_python_accessible(venv_dir: &Path) -> bool {
    let cfg_path = venv_dir.join("pyvenv.cfg");
    let Ok(cfg) = fs::read_to_string(&cfg_path) else {
        return true;
    };
    let exe_name = if cfg!(windows) { "python.exe" } else { "python3" };
    for line in cfg.lines() {
        let Some((k, v)) = line.split_once('=') else { continue };
        let key = k.trim().to_ascii_lowercase();
        let val = v.trim();
        if val.is_empty() { continue; }
        if key == "executable" && !Path::new(val).is_file() {
            return false;
        }
        if key == "home" && !Path::new(val).join(exe_name).is_file() {
            return false;
        }
    }
    true
}

fn prism_managed_python() -> Option<PathBuf> {
    if let Some(p) = env::var_os("PRISM_PYTHON").map(PathBuf::from) {
        if p.is_file() {
            return Some(p);
        }
    }
    #[cfg(windows)]
    if let Some(local) = env::var_os("LOCALAPPDATA").map(PathBuf::from) {
        let venv = local.join("com.kikkoderiso.prism").join("venv");
        let py = venv.join("Scripts").join("python.exe");
        if py.is_file() && venv_python_accessible(&venv) {
            return Some(py);
        }
    }
    #[cfg(not(windows))]
    if let Some(home) = env::var_os("HOME").map(PathBuf::from) {
        for base in [
            home.join("Library").join("Application Support").join("com.kikkoderiso.prism").join("venv"),
            home.join(".local").join("share").join("com.kikkoderiso.prism").join("venv"),
        ] {
            let py = base.join("bin").join("python3");
            if py.is_file() && venv_python_accessible(&base) {
                return Some(py);
            }
        }
    }
    None
}

fn find_qwen4_fast_bundle(ngram_gguf: &Path) -> Option<LocalEngine> {
    let fname = ngram_gguf.file_name()?.to_str()?.to_ascii_lowercase();
    if !fname.contains("qwen4") {
        return None;
    }
    let mut roots = Vec::new();
    if let Some(env_dir) = env::var_os("PRISM_QWEN4_FAST_DIR").map(PathBuf::from) {
        roots.push(env_dir);
    }
    for anc in ngram_gguf.ancestors().take(4) {
        roots.push(anc.to_path_buf());
    }
    if cfg!(windows) {
        roots.push(PathBuf::from(r"D:\Models\qwen4_fast"));
        roots.push(PathBuf::from(r"F:\MODELLILOCALI\qwen4_fast"));
    }
    let root = roots.into_iter().find(|r| {
        r.join("src").join("tools").join("serve.py").is_file()
            && r.join("src").join("qwen4_fast_iq.exe").is_file()
            && r.join("models").join("iq3_xxs").join("qwen4_iq.q4iq").is_file()
    })?;
    // Ensure this GGUF actually belongs to qwen4_fast (either inside it or named ngram)
    if !ngram_gguf.starts_with(&root) && !fname.contains("ngram") {
        return None;
    }
    let venv_dir = root.join(".venv");
    let venv_py = venv_dir.join("Scripts").join("python.exe");
    let (python, site_packages) = if venv_py.is_file() && venv_python_accessible(&venv_dir) {
        (venv_py, None)
    } else if let Some(fallback_py) = prism_managed_python() {
        let sp = venv_dir.join("Lib").join("site-packages");
        (fallback_py, sp.is_dir().then_some(sp))
    } else if venv_py.is_file() {
        (venv_py, None)
    } else {
        return None;
    };
    Some(LocalEngine::Qwen4Fast {
        python,
        serve_py: root.join("src").join("tools").join("serve.py"),
        models_dir: root.join("models"),
        cwd: root.join("src"),
        site_packages,
    })
}

fn discover_strata_roots_in(parent: &Path) -> Vec<PathBuf> {
    let Ok(entries) = fs::read_dir(parent) else { return Vec::new() };
    let mut dirs: Vec<PathBuf> = entries
        .flatten()
        .filter(|e| e.file_type().is_ok_and(|t| t.is_dir()))
        .map(|e| e.path())
        .filter(|p| {
            p.file_name()
                .and_then(|n| n.to_str())
                .is_some_and(|n| {
                    let low = n.to_ascii_lowercase();
                    low == "strata" || low.starts_with("strata-")
                })
        })
        .collect();
    dirs.sort_by(|a, b| {
        let ka = version_sort_key(a.file_name().and_then(|n| n.to_str()).unwrap_or(""));
        let kb = version_sort_key(b.file_name().and_then(|n| n.to_str()).unwrap_or(""));
        kb.cmp(&ka)
    });
    dirs
}

fn strata_nemochonk_roots() -> Vec<PathBuf> {
    if let Some(p) = env::var_os("PRISM_STRATA_RUNTIME_DIR").map(PathBuf::from) {
        return vec![p];
    }
    let mut roots = Vec::new();
    let mut push_unique = |path: PathBuf| {
        if !roots.iter().any(|existing: &PathBuf| existing == &path) {
            roots.push(path);
        }
    };
    #[cfg(windows)]
    {
        for base in [PathBuf::from(r"D:\Models-Runtime"), PathBuf::from(r"C:\Models-Runtime")] {
            for dir in discover_strata_roots_in(&base) {
                push_unique(dir);
            }
        }
        if let Some(local) = env::var_os("LOCALAPPDATA").map(PathBuf::from) {
            for dir in discover_strata_roots_in(&local) {
                push_unique(dir);
            }
            push_unique(local.join("Strata"));
        }
    }
    #[cfg(not(windows))]
    {
        if let Some(home) = env::var_os("HOME").map(PathBuf::from) {
            for base in [
                home.join("Models-Runtime"),
                home.join(".local").join("share"),
                home.join("Library").join("Application Support"),
            ] {
                for dir in discover_strata_roots_in(&base) {
                    push_unique(dir);
                }
            }
        }
    }
    roots
}

fn strata_version_label(runtime_root: &Path, control_dir: &Path) -> String {
    if let Some(name) = runtime_root.file_name().and_then(|n| n.to_str()) {
        if let Some(ver) = name
            .strip_prefix("Strata-")
            .or_else(|| name.strip_prefix("strata-"))
            .map(|s| s.trim_start_matches('v').trim())
            .filter(|s| !s.is_empty() && s.chars().next().is_some_and(|c| c.is_ascii_digit()))
        {
            return format!("Strata Engine {ver}");
        }
    }
    if let Ok(raw) = fs::read_to_string(control_dir.join("VERSION")) {
        let ver = raw.trim().trim_start_matches('v');
        if !ver.is_empty() {
            return format!("Strata Engine {ver}");
        }
    }
    "Strata Engine".into()
}

fn find_nemochonk_strata_runtime_in(roots: &[PathBuf]) -> Option<(PathBuf, PathBuf, PathBuf, PathBuf)> {
    let py_rel = if cfg!(windows) { Path::new("python").join("python.exe") } else { Path::new("python").join("bin").join("python3") };
    let exe_name = if cfg!(windows) { "strata-nemochonk.exe" } else { "strata-nemochonk" };
    for root in roots {
        if !root.is_dir() { continue; }
        let Some(control_dir) = pick_latest_dir(root, "control-", |d| {
            d.join(&py_rel).is_file() && d.join("serve").join("server.py").is_file()
        }) else { continue };
        let Some(engine_dir) = pick_latest_dir(root, "nemochonk-", |d| {
            d.join(exe_name).is_file()
        }) else { continue };
        return Some((root.clone(), control_dir.join(&py_rel), control_dir, engine_dir.join(exe_name)));
    }
    None
}

fn find_nemochonk_strata_runtime() -> Option<(PathBuf, PathBuf, PathBuf, PathBuf)> {
    let roots = strata_nemochonk_roots();
    find_nemochonk_strata_runtime_in(&roots)
}

fn nemochonk_asset_roots(model: &Path, runtime_root: &Path, all_roots: &[PathBuf]) -> Vec<PathBuf> {
    let mut dirs = Vec::new();
    let mut push_unique = |path: PathBuf| {
        if !dirs.iter().any(|existing: &PathBuf| existing == &path) {
            dirs.push(path);
        }
    };
    if let Some(parent) = model.parent() {
        push_unique(parent.to_path_buf());
    }
    push_unique(runtime_root.join("nemochonk-assets"));
    push_unique(runtime_root.to_path_buf());
    if let Some(parent) = runtime_root.parent() {
        push_unique(parent.join("nemochonk-assets"));
    }
    for root in all_roots {
        push_unique(root.join("nemochonk-assets"));
        push_unique(root.clone());
    }
    dirs
}

fn nemochonk_served_model_id(fname_low: &str) -> String {
    if fname_low.contains("iq3_s") { "nemochonk-gsq-rco-iq3_s".into() }
    else if fname_low.contains("iq3_xxs") { "nemochonk-gsq-rco-iq3_xxs".into() }
    else if fname_low.contains("iq2_s") { "nemochonk-gsq-rco-iq2_s".into() }
    else if fname_low.contains("iq2_xs") { "nemochonk-gsq-rco-iq2_xs".into() }
    else if fname_low.contains("iq2_xxs") { "nemochonk-gsq-rco-iq2_xxs".into() }
    else { "nemochonk-nano-95b-a7b".into() }
}

fn find_nemochonk_strata_bundle(model: &Path) -> Option<LocalEngine> {
    let fname = model.file_name()?.to_str()?.to_ascii_lowercase();
    if !fname.contains("nemochonk")
        || fname.starts_with("mtp-")
        || fname.starts_with("mmproj-")
        || fname.contains("dmtp5")
        || fname.contains("vision")
    {
        return None;
    }
    let ext = model.extension().and_then(|e| e.to_str()).unwrap_or_default();
    if !ext.eq_ignore_ascii_case("gguf") && !ext.eq_ignore_ascii_case("strata") {
        return None;
    }
    let all_roots = strata_nemochonk_roots();
    let (runtime_root, python, control_dir, engine_exe) = find_nemochonk_strata_runtime_in(&all_roots)?;
    let asset_dirs = nemochonk_asset_roots(model, &runtime_root, &all_roots);
    let tokenizer_dir = asset_dirs
        .iter()
        .map(|d| d.join("tokenizer"))
        .find(|d| d.join("tekken.json").is_file() && d.join("tokenizer.json").is_file())?;
    let dmtp5_pack = asset_dirs
        .iter()
        .map(|d| d.join("NemoChonk-Nano-95B-A7B-DMTP5.strata"))
        .find(|p| p.is_file());
    let vision_pack = asset_dirs
        .iter()
        .map(|d| d.join("NemoChonk-Nano-95B-A7B-Vision.strata"))
        .find(|p| p.is_file());
    Some(LocalEngine::NemoChonkStrata {
        python,
        control_dir,
        engine_exe,
        model_path: model.to_path_buf(),
        tokenizer_dir,
        dmtp5_pack,
        vision_pack,
        served_model: nemochonk_served_model_id(&fname),
    })
}

fn basalt_has_vision(path: &Path) -> bool {
    let Ok(file) = fs::File::open(path) else { return false };
    let mut buf = Vec::with_capacity(65536);
    if file.take(65536).read_to_end(&mut buf).is_err() || buf.len() < 64 || &buf[0..8] != b"BASALTMF" {
        return false;
    }
    let n_sections = u32::from_le_bytes(buf[12..16].try_into().unwrap_or([0; 4])) as usize;
    let max_entries = ((buf.len().saturating_sub(64)) / 128).min(n_sections).min(511);
    for i in 0..max_entries {
        let base = 64 + i * 128;
        let raw_name = &buf[base..base + 64];
        let end = raw_name.iter().position(|&b| b == 0).unwrap_or(64);
        if let Ok(name) = std::str::from_utf8(&raw_name[..end]) {
            let low = name.to_ascii_lowercase();
            if low == "vision" || low.starts_with("vision.") || low.starts_with("vision/") {
                return true;
            }
        }
    }
    false
}

fn find_basalt_runtime() -> Option<(PathBuf, PathBuf, PathBuf)> {
    let exe_name = if cfg!(windows) { "basalt.exe" } else { "basalt" };
    let mut base_roots = Vec::new();
    if let Some(p) = env::var_os("PRISM_BASALT_RUNTIME_DIR").map(PathBuf::from) {
        base_roots.push(p);
    }
    if cfg!(windows) {
        base_roots.push(PathBuf::from(r"D:\Models-Runtime\Basalt-RTX40"));
    }
    let mut basalt_root: Option<PathBuf> = None;
    for base in base_roots {
        if base.join("bin").join(exe_name).is_file() && base.join("serve").join("server.py").is_file() {
            basalt_root = Some(base);
            break;
        }
        if let Some(sub) = pick_latest_dir(&base, "basalt-rtx40-", |d| {
            d.join("bin").join(exe_name).is_file() && d.join("serve").join("server.py").is_file()
        }) {
            basalt_root = Some(sub);
            break;
        }
    }
    let root = basalt_root?;
    let engine_exe = root.join("bin").join(exe_name);
    let venv_py = if cfg!(windows) {
        root.join(".venv").join("Scripts").join("python.exe")
    } else {
        root.join(".venv").join("bin").join("python3")
    };
    let python = if venv_py.is_file() && venv_python_accessible(&root.join(".venv")) {
        venv_py
    } else if let Some((_, strata_py, _, _)) = find_nemochonk_strata_runtime() {
        strata_py
    } else if let Some(managed) = prism_managed_python() {
        managed
    } else {
        return None;
    };
    Some((python, root, engine_exe))
}

fn basalt_prefers_ram_ple(pack: &Path) -> bool {
    if let Some(val) = env::var_os("PRISM_BASALT_PLE_IO").and_then(|v| v.into_string().ok()) {
        let low = val.trim().to_ascii_lowercase();
        if low == "ram" { return true; }
        if low == "direct" { return false; }
    }
    // Keep `--ple-io direct` on fast NVMe volumes (C:/D:) so Qwen4 uses 0 GiB extra RAM for PLE;
    // fall back to `--ple-io ram` on secondary mechanical drives (e.g. F:\).
    #[cfg(windows)]
    {
        let s = pack.to_string_lossy().to_ascii_uppercase();
        let trimmed = s.trim_start_matches(r"\\?\");
        if let Some(drive) = trimmed.chars().next() {
            if trimmed.get(1..2) == Some(":") && drive != 'C' && drive != 'D' {
                return true;
            }
        }
    }
    false
}

fn find_basalt_bundle(model: &Path) -> Option<LocalEngine> {
    let ext = model.extension().and_then(|e| e.to_str()).unwrap_or_default();
    if !ext.eq_ignore_ascii_case("basalt") {
        return None;
    }
    let (python, basalt_root, engine_exe) = find_basalt_runtime()?;
    Some(LocalEngine::BasaltRtx40 {
        python,
        basalt_root,
        engine_exe,
        pack_path: model.to_path_buf(),
        ple_io_ram: basalt_prefers_ram_ple(model),
        has_vision: basalt_has_vision(model),
    })
}

pub fn supports_vision(model: &Path) -> bool {
    match resolve_engine(model) {
        Some(LocalEngine::BasaltRtx40 { has_vision, .. }) => has_vision,
        Some(LocalEngine::NemoChonkStrata { vision_pack, .. }) => vision_pack.is_some(),
        _ => projector(model).is_some(),
    }
}

pub fn resolve_engine(model: &Path) -> Option<LocalEngine> {
    if let Some(basalt) = find_basalt_bundle(model) {
        return Some(basalt);
    }
    if let Some(nemochonk) = find_nemochonk_strata_bundle(model) {
        return Some(nemochonk);
    }
    if let Some(fast) = find_qwen4_fast_bundle(model) {
        return Some(fast);
    }
    if let Some(strata) = find_strata_bundle(model) {
        return Some(strata);
    }
    if model.extension().and_then(|e| e.to_str()).is_some_and(|e| e.eq_ignore_ascii_case("gguf"))
        && !read_gguf_meta(model).needs_external
    {
        return Some(LocalEngine::LlamaCpp);
    }
    None
}

pub fn is_moe_gguf(model: &Path) -> bool {
    model.extension().and_then(|e| e.to_str()).is_some_and(|e| e.eq_ignore_ascii_case("gguf"))
        && read_gguf_meta(model).expert_count.is_some_and(|n| n > 1)
}

/// Total weight bytes for single-file and split (`-00001-of-NNNNN.gguf`) GGUF models.
pub fn total_model_bytes(model: &Path) -> Option<u64> {
    let first = fs::metadata(model).ok()?.len();
    let stem = model.file_stem()?.to_str()?;
    let ext = model.extension()?.to_str()?;
    if !ext.eq_ignore_ascii_case("gguf") {
        return Some(first);
    }
    let Some((head, total_str)) = stem.rsplit_once("-of-") else {
        return Some(first);
    };
    if total_str.len() != 5 || !total_str.bytes().all(|c| c.is_ascii_digit()) {
        return Some(first);
    }
    let Some(prefix) = head.strip_suffix("-00001") else {
        return Some(first);
    };
    let Ok(total_parts) = total_str.parse::<u32>() else {
        return Some(first);
    };
    if !(2..=64).contains(&total_parts) {
        return Some(first);
    }
    let parent = model.parent()?;
    let mut sum = first;
    for part in 2..=total_parts {
        let shard = parent.join(format!("{prefix}-{part:05}-of-{total_str}.{ext}"));
        if let Ok(info) = fs::metadata(&shard) {
            sum = sum.saturating_add(info.len());
        }
    }
    Some(sum)
}

pub fn needs_external(model: &Path) -> bool {
    resolve_engine(model).is_none()
}

pub fn scan(app: &AppHandle, directory: Option<&Path>) -> Result<Catalog, String> {
    let root = model_directory(app, directory)?;
    let mut models = Vec::new();
    let mut ids = HashSet::new();
    for library in model_roots(&root) {
        for model in scan_library(&library)? {
            let key = if cfg!(windows) { model.id.to_lowercase() } else { model.id.clone() };
            if ids.insert(key) {
                models.push(model);
            }
        }
    }
    models.sort_by(|a, b| a.size.cmp(&b.size).then_with(|| a.id.cmp(&b.id)));
    Ok(Catalog { directory: root, runtime: runtime(app), models, gpu: nvidia_gpu(), backends: detect_backends(app) })
}

fn scan_library(root: &Path) -> Result<Vec<Model>, String> {
    let mut models = Vec::new();
    if root.is_dir() {
        let mut pending = vec![root.to_path_buf()];
        while let Some(folder) = pending.pop() {
            let entries = match fs::read_dir(&folder) {
                Ok(entries) => entries,
                Err(error) if folder == root => return Err(error.to_string()),
                Err(_) => continue,
            };
            let mut has_config = false;
            let mut safetensors_size: u64 = 0;
            let mut has_safetensors = false;
            let mut child_dirs = Vec::new();
            for entry in entries.flatten() {
                let Ok(kind) = entry.file_type() else { continue };
                let path = entry.path();
                let fname = entry.file_name().to_string_lossy().to_ascii_lowercase();
                if kind.is_dir() && !fname.starts_with('.') {
                    child_dirs.push(path);
                } else if kind.is_file() {
                    if fname == "config.json" { has_config = true; }
                    if fname.ends_with(".safetensors") {
                        has_safetensors = true;
                        safetensors_size += entry.metadata().map(|m| m.len()).unwrap_or(0);
                    }
                    if is_model(&path) {
                        let Some(id) = path.strip_prefix(&root).ok().and_then(Path::to_str) else { continue };
                        let Some(name) = path.file_stem().and_then(|stem| stem.to_str()) else { continue };
                        let Ok(info) = entry.metadata() else { continue };
                        let projector = projector(&path);
                        let projector_size = projector.as_ref().and_then(|file| file.metadata().ok()).map_or(0, |info| info.len());
                        let meta = read_gguf_meta(&path);
                        let engine = resolve_engine(&path);
                        let (needs_ext, format, recommended_backend, architecture, layers, max_context, has_vision, extra_proj_size) = match engine {
                            Some(LocalEngine::Qwen4Strata { .. }) => (
                                false,
                                "strata".to_owned(),
                                "strata".to_owned(),
                                Some("qwen4_strata".to_owned()),
                                Some(40),
                                Some(131_072),
                                projector.is_some(),
                                projector_size,
                            ),
                            Some(LocalEngine::NemoChonkStrata { vision_pack, .. }) => {
                                let vp_size = vision_pack.as_ref().and_then(|p| p.metadata().ok()).map_or(0, |m| m.len());
                                (
                                    false,
                                    "strata".to_owned(),
                                    "strata".to_owned(),
                                    meta.architecture.or_else(|| Some("nemochonk".to_owned())),
                                    meta.layers.or(Some(72)),
                                    Some(65_536),
                                    vision_pack.is_some(),
                                    vp_size,
                                )
                            }
                            Some(LocalEngine::BasaltRtx40 { has_vision, .. }) => {
                                let low = name.to_ascii_lowercase();
                                let arch = if low.contains("qwen4") { "qwen4exp" } else { "basalt" };
                                let n_layers = if low.contains("qwen4") { Some(40) } else { None };
                                (
                                    false,
                                    "basalt".to_owned(),
                                    "basalt".to_owned(),
                                    Some(arch.to_owned()),
                                    n_layers,
                                    Some(131_072),
                                    has_vision,
                                    0,
                                )
                            }
                            Some(LocalEngine::Qwen4Fast { .. }) => (
                                false,
                                "q4iq".to_owned(),
                                "qwen4_fast".to_owned(),
                                Some("qwen4_fast".to_owned()),
                                Some(40),
                                Some(131_072),
                                projector.is_some(),
                                projector_size,
                            ),
                            Some(LocalEngine::LlamaCpp) => (
                                false,
                                "gguf".to_owned(),
                                "llama.cpp".to_owned(),
                                meta.architecture,
                                meta.layers,
                                meta.max_context,
                                projector.is_some(),
                                projector_size,
                            ),
                            None => {
                                let is_basalt = path.extension().and_then(|e| e.to_str()).is_some_and(|e| e.eq_ignore_ascii_case("basalt"));
                                (
                                    true,
                                    if is_basalt {
                                        "basalt".to_owned()
                                    } else if meta.architecture.as_deref() == Some("strata-ple") {
                                        "strata".to_owned()
                                    } else {
                                        "gguf".to_owned()
                                    },
                                    "external".to_owned(),
                                    meta.architecture,
                                    meta.layers,
                                    meta.max_context,
                                    if is_basalt { basalt_has_vision(&path) } else { projector.is_some() },
                                    projector_size,
                                )
                            }
                        };
                        models.push(Model {
                            id: id.into(), name: name.into(), size: info.len(), vision: has_vision,
                            projector_size: extra_proj_size, needs_external: needs_ext, format, recommended_backend,
                            architecture, layers, max_context, expert_count: meta.expert_count,
                        });
                    }
                }
            }
            if has_config && has_safetensors && folder != root {
                if let (Some(id), Some(name)) = (
                    folder.strip_prefix(&root).ok().and_then(Path::to_str),
                    folder.file_name().and_then(|n| n.to_str()),
                ) {
                    let lower = name.to_ascii_lowercase();
                    let (format, recommended_backend) = if lower.contains("exl2") {
                        ("exl2".to_owned(), "exllamav2".to_owned())
                    } else if lower.contains("mlx") {
                        ("mlx".to_owned(), "mlx".to_owned())
                    } else {
                        ("safetensors".to_owned(), "vllm".to_owned())
                    };
                    models.push(Model {
                        id: id.into(), name: name.into(), size: safetensors_size, vision: false,
                        projector_size: 0, needs_external: true, format, recommended_backend,
                        architecture: None, layers: None, max_context: None, expert_count: None,
                    });
                }
            }
            pending.extend(child_dirs);
        }
    }
    Ok(models)
}

fn nvidia_gpu() -> Option<String> {
    if !cfg!(windows) { return None; }
    let system = env::var_os("SystemRoot").map(PathBuf::from)?;
    let mut command = std::process::Command::new(system.join("System32").join("nvidia-smi.exe"));
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000);
    }
    let result = command.args(["--query-gpu=name", "--format=csv,noheader"]).output().ok()?;
    if !result.status.success() { return None; }
    String::from_utf8_lossy(&result.stdout).lines().next().map(str::trim).filter(|name| !name.is_empty()).map(str::to_owned)
}

pub fn nvidia_free_vram_mib() -> Option<f64> {
    if !cfg!(windows) { return None; }
    let system = env::var_os("SystemRoot").map(PathBuf::from)?;
    let mut command = std::process::Command::new(system.join("System32").join("nvidia-smi.exe"));
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000);
    }
    let result = command.args(["--query-gpu=memory.free", "--format=csv,noheader,nounits"]).output().ok()?;
    if !result.status.success() { return None; }
    String::from_utf8_lossy(&result.stdout)
        .lines()
        .filter_map(|ln| ln.trim().parse::<f64>().ok())
        .reduce(f64::max)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bundled_runtime_prefers_sibling_runtime_dir() {
        let root = env::temp_dir().join(format!("prism-rt-test-{}", uuid::Uuid::new_v4().simple()));
        let model_file = root
            .join("models")
            .join("Muse-Glimmer-1.5-30B")
            .join("Muse-Glimmer-1.5-30B-Uncensored-IQ3_S.gguf");
        let rt_file = root.join("runtime").join(SERVER);
        fs::create_dir_all(model_file.parent().unwrap()).unwrap();
        fs::create_dir_all(rt_file.parent().unwrap()).unwrap();
        fs::write(&model_file, b"GGUF").unwrap();
        fs::write(&rt_file, b"bin").unwrap();
        assert_eq!(bundled_runtime_for_model(&model_file), Some(rt_file));
        let _ = fs::remove_dir_all(&root);
    }

    /// The vision file Prism pairs with `model` in a folder that holds `files`.
    fn paired(folder: &str, model: &str, files: &[&str]) -> Option<String> {
        let root = env::temp_dir().join(format!("prism-vision-test-{}", uuid::Uuid::new_v4().simple()));
        let dir = root.join(folder);
        fs::create_dir_all(&dir).unwrap();
        for file in files.iter().chain([&model]) { fs::write(dir.join(file), b"GGUF").unwrap(); }
        let found = projector(&dir.join(model)).map(|path| path.file_name().unwrap().to_string_lossy().into_owned());
        let _ = fs::remove_dir_all(&root);
        found
    }

    #[test]
    fn a_model_finds_its_vision_file_under_the_names_publishers_use() {
        // bartowski writes the publisher with an underscore, the repository name has one too.
        assert_eq!(paired("google_gemma-3-12b-it-GGUF", "google_gemma-3-12b-it-Q4_K_M.gguf", &["mmproj-google_gemma-3-12b-it-f16.gguf"]).as_deref(),
            Some("mmproj-google_gemma-3-12b-it-f16.gguf"));
        assert_eq!(paired("Qwen2.5-VL-7B-Instruct-GGUF", "Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf", &["mmproj-Qwen2.5-VL-7B-Instruct-f16.gguf"]).as_deref(),
            Some("mmproj-Qwen2.5-VL-7B-Instruct-f16.gguf"));
        // Unsloth and older ggml-org repositories do not repeat the model's name.
        assert_eq!(paired("gemma-3-12b-it-GGUF", "gemma-3-12b-it-Q4_K_M.gguf", &["mmproj-F16.gguf", "gemma-3-12b-it-UD-Q5_K_XL.gguf"]).as_deref(), Some("mmproj-F16.gguf"));
        assert_eq!(paired("gemma-3-12b-it-GGUF", "gemma-3-12b-it-Q4_K_M.gguf", &["mmproj-model-f16.gguf"]).as_deref(), Some("mmproj-model-f16.gguf"));
    }

    #[test]
    fn two_vision_files_of_the_same_model_do_not_turn_vision_off() {
        assert_eq!(paired("Qwen4-35B-A3B-GSQ-RCO-GGUF", "Qwen4-35B-A3B-IQ3_S.gguf",
            &["mmproj-Qwen4-35B-A3B-f32.gguf", "mmproj-Qwen4-35B-A3B-BF16.gguf", "mmproj-Qwen4-35B-A3B-F16.gguf"]).as_deref(),
            Some("mmproj-Qwen4-35B-A3B-F16.gguf"));
    }

    #[test]
    fn a_model_does_not_take_the_vision_file_of_another() {
        assert_eq!(paired("Models", "Qwen3-14B-Q4_K_M.gguf", &["mmproj-google_gemma-3-12b-it-f16.gguf"]), None);
        // Nothing tells whose file this is when different models share the folder.
        assert_eq!(paired("Models", "Qwen3-14B-Q4_K_M.gguf", &["mmproj-F16.gguf", "gemma-3-12b-it-Q4_K_M.gguf"]), None);
    }

    #[test]
    fn the_draft_of_a_model_is_not_a_model() {
        assert!(!is_model(Path::new("mtp-NemoChonk-Nano-95B-A7B-Preview-MXFP4.gguf")));
        assert!(!is_model(Path::new("dspark-Inkling-2-Mini-Q8_0.gguf")));
        assert!(is_model(Path::new("Qwen3.8-27B-GSQ-RCO-IQ3_S-MTP.gguf")));
        assert!(is_model(Path::new("Qwen4-35B-A3B-GSQ-RCO-Q3_K_XXS.basalt")));
        assert!(is_model(Path::new("DeepSeek-V4.1-Flash-1214-01.basalt")));
        assert!(!is_model(Path::new("DeepSeek-V4.1-Flash-1214-02.basalt")));
    }

    #[test]
    fn basalt_header_detects_vision_section() {
        let root = env::temp_dir().join(format!("prism-basalt-test-{}", uuid::Uuid::new_v4().simple()));
        fs::create_dir_all(&root).unwrap();
        let make_pack = |name: &str, sections: &[&str]| {
            let mut buf = vec![0u8; 64 + sections.len() * 128];
            buf[0..8].copy_from_slice(b"BASALTMF");
            buf[8..12].copy_from_slice(&2u32.to_le_bytes());
            buf[12..16].copy_from_slice(&(sections.len() as u32).to_le_bytes());
            for (i, sec) in sections.iter().enumerate() {
                let start = 64 + i * 128;
                buf[start..start + sec.len()].copy_from_slice(sec.as_bytes());
            }
            let p = root.join(name);
            fs::write(&p, &buf).unwrap();
            p
        };
        let text_only = make_pack("text.basalt", &["dense", "experts", "gguf"]);
        let with_vision = make_pack("vis.basalt", &["dense", "experts", "vision", "gguf"]);
        assert!(!basalt_has_vision(&text_only));
        assert!(basalt_has_vision(&with_vision));
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn models_go_to_the_local_folder_on_a_new_pc() {
        let root = env::temp_dir().join(format!("prism-models-test-{}", uuid::Uuid::new_v4().simple()));
        let (shared, roaming, local) = (root.join("shared"), root.join("roaming"), root.join("local"));
        fs::create_dir_all(&root).unwrap();
        assert_eq!(library_folder(&shared, roaming.clone(), local.clone()), local);

        // Models already downloaded by an older version stay where they are.
        fs::create_dir_all(&roaming).unwrap();
        assert_eq!(library_folder(&shared, roaming.clone(), local.clone()), roaming);

        fs::create_dir_all(&shared).unwrap();
        assert_eq!(library_folder(&shared, roaming, local), shared);
        let _ = fs::remove_dir_all(&root);
    }

    fn write_test_gguf(path: &Path, arch: &str, expert_count: Option<u32>) {
        let mut buf = Vec::new();
        buf.extend_from_slice(b"GGUF");
        buf.extend_from_slice(&3u32.to_le_bytes()); // version
        buf.extend_from_slice(&0u64.to_le_bytes()); // tensors
        let n_kv: u64 = if expert_count.is_some() { 2 } else { 1 };
        buf.extend_from_slice(&n_kv.to_le_bytes());
        let push_str = |b: &mut Vec<u8>, s: &str| {
            b.extend_from_slice(&(s.len() as u64).to_le_bytes());
            b.extend_from_slice(s.as_bytes());
        };
        push_str(&mut buf, "general.architecture");
        buf.extend_from_slice(&8u32.to_le_bytes()); // string
        push_str(&mut buf, arch);
        if let Some(n) = expert_count {
            push_str(&mut buf, &format!("{arch}.expert_count"));
            buf.extend_from_slice(&4u32.to_le_bytes()); // u32
            buf.extend_from_slice(&n.to_le_bytes());
        }
        fs::write(path, &buf).unwrap();
    }

    #[test]
    fn gguf_metadata_distinguishes_moe_from_dense_models() {
        let root = env::temp_dir().join(format!("prism-moe-test-{}", uuid::Uuid::new_v4().simple()));
        fs::create_dir_all(&root).unwrap();
        let moe = root.join("NemoChonk-95B.gguf");
        let dense = root.join("Qwen3.8-27B.gguf");
        let single = root.join("SingleExpert.gguf");
        write_test_gguf(&moe, "nemochonk", Some(512));
        write_test_gguf(&dense, "qwen35", None);
        write_test_gguf(&single, "dense", Some(1));
        assert!(is_moe_gguf(&moe));
        assert!(!is_moe_gguf(&dense));
        assert!(!is_moe_gguf(&single));
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn total_model_bytes_sums_split_gguf_shards() {
        let root = env::temp_dir().join(format!("prism-shards-test-{}", uuid::Uuid::new_v4().simple()));
        fs::create_dir_all(&root).unwrap();
        let s1 = root.join("NemoChonk-MXFP4-00001-of-00002.gguf");
        let s2 = root.join("NemoChonk-MXFP4-00002-of-00002.gguf");
        fs::write(&s1, vec![0u8; 1024]).unwrap();
        fs::write(&s2, vec![0u8; 2048]).unwrap();
        assert_eq!(total_model_bytes(&s1), Some(3072));
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn strata_discovery_picks_highest_semantic_version_and_shares_assets() {
        let root = env::temp_dir().join(format!("prism-strata-disc-{}", uuid::Uuid::new_v4().simple()));
        let py_rel = if cfg!(windows) { Path::new("python").join("python.exe") } else { Path::new("python").join("bin").join("python3") };
        let exe_name = if cfg!(windows) { "strata-nemochonk.exe" } else { "strata-nemochonk" };

        let v44 = root.join("Strata-0.2.44");
        let v45 = root.join("Strata-0.2.45");
        let v9 = root.join("Strata-0.2.9");
        let unrelated = root.join("Basalt-RTX40");
        for dir in [&v44, &v45, &v9, &unrelated] {
            fs::create_dir_all(dir).unwrap();
        }
        // Populate control + engine in v44 (0.1.96) and v45 (0.1.97 and 0.1.100)
        for (base, ctrl, eng) in [(&v44, "control-0.1.96", "nemochonk-0.1.96"), (&v45, "control-0.1.97", "nemochonk-0.1.97"), (&v45, "control-0.1.100", "nemochonk-0.1.100")] {
            let py = base.join(ctrl).join(&py_rel);
            fs::create_dir_all(py.parent().unwrap()).unwrap();
            fs::write(&py, b"").unwrap();
            let srv = base.join(ctrl).join("serve").join("server.py");
            fs::create_dir_all(srv.parent().unwrap()).unwrap();
            fs::write(&srv, b"").unwrap();
            let exe = base.join(eng).join(exe_name);
            fs::create_dir_all(exe.parent().unwrap()).unwrap();
            fs::write(&exe, b"").unwrap();
        }
        // Put nemochonk-assets ONLY in older v44 to confirm cross-version reuse
        let tok_dir = v44.join("nemochonk-assets").join("tokenizer");
        fs::create_dir_all(&tok_dir).unwrap();
        fs::write(tok_dir.join("tekken.json"), b"{}").unwrap();
        fs::write(tok_dir.join("tokenizer.json"), b"{}").unwrap();
        fs::write(v44.join("nemochonk-assets").join("NemoChonk-Nano-95B-A7B-Vision.strata"), b"v").unwrap();

        let roots = discover_strata_roots_in(&root);
        assert_eq!(roots, vec![v45.clone(), v44.clone(), v9.clone()]);
        let (picked_root, _, picked_ctrl, picked_exe) = find_nemochonk_strata_runtime_in(&roots).unwrap();
        assert_eq!(picked_root, v45);
        assert_eq!(picked_ctrl.file_name().unwrap(), "control-0.1.100");
        assert_eq!(picked_exe.parent().unwrap().file_name().unwrap(), "nemochonk-0.1.100");
        assert_eq!(strata_version_label(&picked_root, &picked_ctrl), "Strata Engine 0.2.45");

        let model = root.join("NemoChonk-Nano-95B-A7B-Preview-GSQ-RCO-IQ2_XS.gguf");
        let asset_dirs = nemochonk_asset_roots(&model, &picked_root, &roots);
        assert!(asset_dirs.iter().any(|d| d.join("NemoChonk-Nano-95B-A7B-Vision.strata").is_file()));
        let _ = fs::remove_dir_all(&root);
    }
}
