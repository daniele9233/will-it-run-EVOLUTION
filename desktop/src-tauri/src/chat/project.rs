use std::{
    fs::{self, File},
    io::{Read, Write},
    path::{Component, Path, PathBuf},
};

use base64::{engine::general_purpose::STANDARD, Engine as _};
use reqwest::Url;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use tauri::Manager;

use super::github;

const MAX_FILE: usize = 6_000;
const MAX_WRITE: usize = 512_000;
const MAX_RESULTS: usize = 400;

#[derive(Deserialize)]
#[serde(tag = "kind", content = "location", rename_all = "lowercase")]
pub enum Source { Folder(String), Github(String) }

#[derive(Default, Serialize)]
pub struct Snapshot {
    entries: Vec<String>,
    files: Vec<String>,
    partial: bool,
}

impl Snapshot {
    fn add(&mut self, path: String, directory: bool, readable: bool) {
        if self.entries.len() >= MAX_RESULTS {
            self.partial = true;
            return;
        }
        if readable {
            self.files.push(path.clone());
        }
        self.entries.push(if directory { format!("{path}/") } else { path });
    }

    fn sort(&mut self) {
        self.entries.sort_unstable_by(|a, b| {
            let depth = |path: &str| path.trim_end_matches('/').bytes().filter(|byte| *byte == b'/').count();
            depth(a).cmp(&depth(b)).then_with(|| a.cmp(b))
        });
        self.files.sort_unstable();
    }
}

fn text_path(path: &Path) -> bool {
    let Some(name) = path.file_name().and_then(|name| name.to_str()) else { return false };
    let extension = path.extension().and_then(|ext| ext.to_str()).unwrap_or_default().to_ascii_lowercase();
    !name.starts_with('.') && (matches!(name, "README" | "Makefile" | "Dockerfile" | "LICENSE")
        || matches!(extension.as_str(), "md" | "txt" | "toml" | "json" | "yaml" | "yml" | "ts" | "tsx" | "js" | "jsx" | "css" | "html" | "py" | "rs" | "go" | "java" | "kt" | "cs" | "cpp" | "c" | "h" | "sql" | "sh" | "ps1" | "glsl" | "swift"))
}

fn folder(location: &str) -> Result<std::path::PathBuf, String> {
    let path = Path::new(location);
    if !path.is_absolute() || !path.is_dir() { return Err("invalid_directory".into()); }
    path.canonicalize().map_err(|e| e.to_string())
}

fn github_url(repository: &str, parts: &[&str]) -> Result<Url, String> {
    let slug = repository.trim().strip_prefix("https://github.com/").unwrap_or(repository.trim());
    let slug = slug.trim_end_matches('/').trim_end_matches(".git");
    let (owner, name) = slug.split_once('/').ok_or("invalid_repository")?;
    let valid = |value: &str| !value.is_empty() && value.len() <= 100 && !matches!(value, "." | "..")
        && value.bytes().all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_' | b'.'));
    if !valid(owner) || !valid(name) { return Err("invalid_repository".into()); }
    let mut url = Url::parse("https://api.github.com/").unwrap();
    url.path_segments_mut().unwrap().extend(["repos", owner, name]).extend(parts.iter().copied());
    Ok(url)
}

async fn github_request(url: Url) -> Result<Value, String> {
    let mut endpoint = url.path().trim_start_matches('/').to_owned();
    if let Some(query) = url.query() {
        endpoint.push('?');
        endpoint.push_str(query);
    }
    github::api(&endpoint, false).await
}

fn local_snapshot(location: &str) -> Result<Snapshot, String> {
    let root = folder(location)?;
    let mut inventory = Snapshot::default();
    let top_level = walkdir::WalkDir::new(&root).min_depth(1).max_depth(1).sort_by_file_name();
    let nested = walkdir::WalkDir::new(&root).max_depth(8).sort_by_file_name().into_iter()
        .filter_entry(|entry| {
            if entry.depth() == 0 || !entry.file_type().is_dir() { return true; }
            let name = entry.file_name().to_string_lossy();
            !name.starts_with('.') && !matches!(name.as_ref(), "node_modules" | "target" | "dist" | "vendor" | "__pycache__")
        }).filter(|item| item.as_ref().map_or_else(|error| error.depth() >= 2, |entry| entry.depth() >= 2));
    for result in top_level.into_iter().chain(nested) {
        let entry = match result {
            Ok(entry) => entry,
            Err(error) if error.depth() == 0 => return Err(error.to_string()),
            Err(_) => {
                inventory.partial = true;
                continue;
            }
        };
        let Ok(relative) = entry.path().strip_prefix(&root) else { continue };
        let path = relative.to_string_lossy().replace('\\', "/");
        let directory = entry.file_type().is_dir();
        if directory {
            let name = entry.file_name().to_string_lossy();
            inventory.partial |= entry.depth() == 8 || name.starts_with('.')
                || matches!(name.as_ref(), "node_modules" | "target" | "dist" | "vendor" | "__pycache__");
        }
        if inventory.entries.len() == MAX_RESULTS {
            inventory.partial = true;
            break;
        }
        inventory.add(path, directory, entry.file_type().is_file() && text_path(relative));
    }
    Ok(inventory)
}

#[tauri::command]
pub fn project_workspace(app: tauri::AppHandle, session: String) -> Result<String, String> {
    let id = uuid::Uuid::parse_str(&session).map_err(|_| "invalid_session")?;
    let home = app.path().app_local_data_dir().map_err(|error| error.to_string())?;
    let path = home.join("workspaces").join(id.to_string());
    fs::create_dir_all(&path).map_err(|error| error.to_string())?;
    Ok(path.to_string_lossy().into_owned())
}

#[tauri::command]
pub async fn project_snapshot(source: Source) -> Result<Snapshot, String> {
    let mut inventory = match source {
        Source::Folder(location) => tauri::async_runtime::spawn_blocking(move || local_snapshot(&location))
            .await.map_err(|e| e.to_string())??,
        Source::Github(repository) => {
            let mut url = github_url(&repository, &["git", "trees", "HEAD"])?;
            url.query_pairs_mut().append_pair("recursive", "1");
            let result = github_request(url).await?;
            let rows = result.get("tree").and_then(Value::as_array).ok_or("invalid_repository")?;
            let mut inventory = Snapshot {
                partial: result.get("truncated").and_then(Value::as_bool) == Some(true),
                ..Snapshot::default()
            };
            let mut paths: Vec<_> = rows.iter().filter_map(|row| {
                Some((row.get("path")?.as_str()?, row.get("type")?.as_str()?))
            }).collect();
            paths.sort_unstable_by_key(|(path, _)| path.bytes().filter(|byte| *byte == b'/').count());
            inventory.partial |= paths.len() > MAX_RESULTS;
            for (path, kind) in paths.into_iter().take(MAX_RESULTS) {
                inventory.add(path.to_owned(), kind == "tree", kind == "blob" && text_path(Path::new(path)));
            }
            inventory
        }
    };
    inventory.sort();
    Ok(inventory)
}

#[tauri::command]
pub async fn project_read(source: Source, path: String) -> Result<String, String> {
    let relative = Path::new(&path);
    if !text_path(relative) || relative.components().any(|part| !matches!(part, Component::Normal(_))) {
        return Err("invalid_project_file".into());
    }
    let mut bytes = match source {
        Source::Folder(location) => tauri::async_runtime::spawn_blocking(move || {
            let root = folder(&location)?;
            let file = root.join(path).canonicalize().map_err(|_| "invalid_project_file")?;
            if !file.starts_with(&root) || !file.is_file() { return Err("invalid_project_file".into()); }
            let mut bytes = Vec::new();
            File::open(file).and_then(|file| file.take((MAX_FILE + 1) as u64).read_to_end(&mut bytes)).map_err(|e| e.to_string())?;
            Ok::<_, String>(bytes)
        }).await.map_err(|e| e.to_string())??,
        Source::Github(repository) => {
            let mut parts = vec!["contents"];
            parts.extend(path.split('/'));
            let result = github_request(github_url(&repository, &parts)?).await?;
            let encoded = result.get("content").and_then(Value::as_str).ok_or("invalid_project_file")?;
            STANDARD.decode(encoded.lines().collect::<String>()).map_err(|e| e.to_string())?
        }
    };
    let truncated = bytes.len() > MAX_FILE;
    bytes.truncate(MAX_FILE);
    let text = match std::str::from_utf8(&bytes) {
        Ok(text) => text,
        Err(error) if truncated && error.error_len().is_none() => std::str::from_utf8(&bytes[..error.valid_up_to()]).unwrap(),
        Err(_) => return Err("invalid_project_file".into()),
    };
    Ok(if truncated { format!("{text}\n[truncated]") } else { text.to_owned() })
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SavedArtifact {
    path: String,
    full_path: String,
    pages: usize,
}

fn safe_relative(raw: &str) -> Result<PathBuf, String> {
    let trimmed = raw.trim().replace('\\', "/");
    let clean = trimmed.trim_start_matches("./");
    if clean.is_empty() || clean.len() > 200 {
        return Err("invalid_project_file".into());
    }
    let rel = Path::new(clean);
    if rel.is_absolute() || rel.components().any(|part| !matches!(part, Component::Normal(_))) {
        return Err("invalid_project_file".into());
    }
    Ok(rel.to_path_buf())
}

fn resolve_target_in_folder(location: &str, relative: &Path) -> Result<(PathBuf, PathBuf), String> {
    let root = folder(location)?;
    let target = root.join(relative);
    if let Some(parent) = target.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        let canonical_parent = parent.canonicalize().map_err(|_| "invalid_project_file")?;
        if !canonical_parent.starts_with(&root) {
            return Err("invalid_project_file".into());
        }
        let name = target.file_name().ok_or("invalid_project_file")?;
        return Ok((root, canonical_parent.join(name)));
    }
    Err("invalid_project_file".into())
}

fn pdf_escape_winansi(text: &str) -> Vec<u8> {
    let mut out = Vec::with_capacity(text.len() + 16);
    for ch in text.chars() {
        let byte = match ch {
            '\u{0020}'..='\u{007E}' => Some(ch as u8),
            '\u{00A0}'..='\u{00FF}' => Some(ch as u8),
            '\u{2018}' => Some(0x91),
            '\u{2019}' => Some(0x92),
            '\u{201C}' => Some(0x93),
            '\u{201D}' => Some(0x94),
            '\u{2022}' => Some(0x95),
            '\u{2013}' => Some(0x96),
            '\u{2014}' => Some(0x97),
            '\u{2026}' => Some(0x85),
            '\u{20AC}' => Some(0x80),
            '\t' => Some(b' '),
            _ => None,
        };
        if let Some(b) = byte {
            match b {
                b'\\' | b'(' | b')' => {
                    out.push(b'\\');
                    out.push(b);
                }
                _ => out.push(b),
            }
        }
    }
    out
}

fn strip_markdown_inline(line: &str) -> String {
    let mut out = String::with_capacity(line.len());
    let chars: Vec<char> = line.chars().collect();
    let mut i = 0;
    while i < chars.len() {
        if i + 1 < chars.len() && ((chars[i] == '*' && chars[i + 1] == '*') || (chars[i] == '_' && chars[i + 1] == '_')) {
            i += 2;
            continue;
        }
        if chars[i] == '`' {
            i += 1;
            continue;
        }
        out.push(chars[i]);
        i += 1;
    }
    out
}

fn wrap_text(text: &str, max_chars: usize) -> Vec<String> {
    let mut lines = Vec::new();
    let mut current = String::new();
    for word in text.split_whitespace() {
        let wlen = word.chars().count();
        let clen = current.chars().count();
        if clen == 0 {
            current.push_str(word);
        } else if clen + 1 + wlen <= max_chars {
            current.push(' ');
            current.push_str(word);
        } else {
            lines.push(current);
            current = word.to_owned();
        }
    }
    if !current.is_empty() {
        lines.push(current);
    }
    lines
}

fn render_markdown_pdf(title: &str, content: &str) -> (Vec<u8>, usize) {
    struct LineSpec {
        text: String,
        font: &'static str,
        size: f32,
        leading: f32,
        indent: f32,
        space_before: f32,
        rule_after: bool,
    }

    let mut specs: Vec<LineSpec> = Vec::new();
    let clean_title = strip_markdown_inline(title.trim());
    let first_non_empty = content.lines().find(|l| !l.trim().is_empty()).unwrap_or("");
    if !clean_title.is_empty() && !first_non_empty.trim_start().starts_with("# ") {
        for (idx, line) in wrap_text(&clean_title, 44).into_iter().enumerate() {
            specs.push(LineSpec {
                text: line,
                font: "F2",
                size: 18.0,
                leading: 24.0,
                indent: 0.0,
                space_before: if idx == 0 { 0.0 } else { 0.0 },
                rule_after: false,
            });
        }
        if let Some(last) = specs.last_mut() {
            last.rule_after = true;
        }
    }

    let mut in_code = false;
    for raw in content.lines() {
        let trimmed = raw.trim();
        if trimmed.starts_with("<!--") && trimmed.ends_with("-->") {
            continue;
        }
        if trimmed.starts_with("```") {
            in_code = !in_code;
            continue;
        }
        if trimmed.is_empty() {
            specs.push(LineSpec {
                text: String::new(),
                font: "F1",
                size: 10.5,
                leading: 8.0,
                indent: 0.0,
                space_before: 0.0,
                rule_after: false,
            });
            continue;
        }
        if !in_code && trimmed.starts_with("### ") {
            let heading = strip_markdown_inline(trimmed.trim_start_matches("### ").trim());
            for (i, line) in wrap_text(&heading, 66).into_iter().enumerate() {
                specs.push(LineSpec {
                    text: line, font: "F2", size: 12.0, leading: 17.0, indent: 0.0,
                    space_before: if i == 0 { 10.0 } else { 0.0 }, rule_after: false,
                });
            }
        } else if !in_code && trimmed.starts_with("## ") {
            let heading = strip_markdown_inline(trimmed.trim_start_matches("## ").trim());
            for (i, line) in wrap_text(&heading, 58).into_iter().enumerate() {
                specs.push(LineSpec {
                    text: line, font: "F2", size: 14.0, leading: 20.0, indent: 0.0,
                    space_before: if i == 0 { 14.0 } else { 0.0 }, rule_after: false,
                });
            }
        } else if !in_code && trimmed.starts_with("# ") {
            let heading = strip_markdown_inline(trimmed.trim_start_matches("# ").trim());
            let wrapped = wrap_text(&heading, 44);
            let last_idx = wrapped.len().saturating_sub(1);
            for (i, line) in wrapped.into_iter().enumerate() {
                specs.push(LineSpec {
                    text: line, font: "F2", size: 18.0, leading: 24.0, indent: 0.0,
                    space_before: if i == 0 && !specs.is_empty() { 14.0 } else { 0.0 },
                    rule_after: i == last_idx,
                });
            }
        } else if !in_code && (trimmed.starts_with("- ") || trimmed.starts_with("* ")) {
            let body = strip_markdown_inline(trimmed[2..].trim());
            for (i, line) in wrap_text(&body, 78).into_iter().enumerate() {
                let text = if i == 0 { format!("\u{2022} {line}") } else { format!("  {line}") };
                specs.push(LineSpec {
                    text, font: "F1", size: 10.8, leading: 15.5, indent: 12.0,
                    space_before: if i == 0 { 2.0 } else { 0.0 }, rule_after: false,
                });
            }
        } else if trimmed == "---" || trimmed == "***" {
            specs.push(LineSpec {
                text: String::new(), font: "F1", size: 10.0, leading: 12.0, indent: 0.0,
                space_before: 4.0, rule_after: true,
            });
        } else {
            let body = strip_markdown_inline(trimmed);
            for line in wrap_text(&body, 84) {
                specs.push(LineSpec {
                    text: line, font: "F1", size: 10.8, leading: 15.8, indent: 0.0,
                    space_before: 0.0, rule_after: false,
                });
            }
        }
    }

    let left = 54.0_f32;
    let right = 541.0_f32;
    let top = 786.0_f32;
    let bottom = 62.0_f32;
    let mut pages: Vec<Vec<u8>> = vec![Vec::new()];
    let mut y = top;

    for spec in specs {
        let needed = spec.space_before + spec.leading + if spec.rule_after { 10.0 } else { 0.0 };
        if y - needed < bottom && !pages.last().unwrap().is_empty() {
            pages.push(Vec::new());
            y = top;
        }
        let stream = pages.last_mut().unwrap();
        if !stream.is_empty() {
            y -= spec.space_before;
        }
        if !spec.text.is_empty() {
            y -= spec.size;
            let _ = write!(stream, "BT /{font} {size:.1} Tf 0.12 g 1 0 0 1 {x:.1} {y:.1} Tm (",
                font = spec.font, size = spec.size, x = left + spec.indent, y = y);
            stream.extend_from_slice(&pdf_escape_winansi(&spec.text));
            stream.extend_from_slice(b") Tj ET\n");
            y -= spec.leading - spec.size;
        } else {
            y -= spec.leading;
        }
        if spec.rule_after {
            y -= 4.0;
            let _ = write!(stream, "0.78 G 0.6 w {left:.1} {y:.1} m {right:.1} {y:.1} l S\n");
            y -= 8.0;
        }
    }

    let total_pages = pages.len();
    for (idx, stream) in pages.iter_mut().enumerate() {
        let footer = format!("{} / {}", idx + 1, total_pages);
        let _ = write!(stream, "BT /F1 9.0 Tf 0.45 g 1 0 0 1 286.0 30.0 Tm (");
        stream.extend_from_slice(&pdf_escape_winansi(&footer));
        stream.extend_from_slice(b") Tj ET\n");
    }

    // Assemble PDF 1.4 objects:
    // 1: Catalog, 2: Pages, 3: Helvetica (F1), 4: Helvetica-Bold (F2),
    // then for each page i: (5 + 2*i) = Page, (6 + 2*i) = Content stream
    let mut pdf = Vec::new();
    pdf.extend_from_slice(b"%PDF-1.4\n%\xE2\xE3\xCF\xD3\n");
    let mut offsets: Vec<usize> = vec![0];

    let push_obj = |pdf: &mut Vec<u8>, offsets: &mut Vec<usize>, id: usize, body: &[u8]| {
        offsets.push(pdf.len());
        let _ = write!(pdf, "{id} 0 obj\n");
        pdf.extend_from_slice(body);
        pdf.extend_from_slice(b"\nendobj\n");
    };

    push_obj(&mut pdf, &mut offsets, 1, b"<< /Type /Catalog /Pages 2 0 R >>");
    let kids: Vec<String> = (0..total_pages).map(|i| format!("{} 0 R", 5 + i * 2)).collect();
    let pages_dict = format!("<< /Type /Pages /Kids [{}] /Count {} >>", kids.join(" "), total_pages);
    push_obj(&mut pdf, &mut offsets, 2, pages_dict.as_bytes());
    push_obj(&mut pdf, &mut offsets, 3, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>");
    push_obj(&mut pdf, &mut offsets, 4, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>");

    for (i, stream) in pages.iter().enumerate() {
        let page_id = 5 + i * 2;
        let content_id = 6 + i * 2;
        let page_dict = format!(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {content_id} 0 R >>"
        );
        push_obj(&mut pdf, &mut offsets, page_id, page_dict.as_bytes());
        let mut content_obj = format!("<< /Length {} >>\nstream\n", stream.len()).into_bytes();
        content_obj.extend_from_slice(stream);
        content_obj.extend_from_slice(b"endstream");
        push_obj(&mut pdf, &mut offsets, content_id, &content_obj);
    }

    let xref_pos = pdf.len();
    let _ = write!(pdf, "xref\n0 {}\n0000000000 65535 f \n", offsets.len());
    for offset in offsets.iter().skip(1) {
        let _ = write!(pdf, "{offset:010} 00000 n \n");
    }
    let _ = write!(
        pdf,
        "trailer\n<< /Size {} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n",
        offsets.len()
    );
    (pdf, total_pages)
}

#[tauri::command]
pub async fn project_write(source: Source, path: String, content: String) -> Result<SavedArtifact, String> {
    if content.len() > MAX_WRITE {
        return Err("invalid_project_file".into());
    }
    let Source::Folder(location) = source else {
        return Err("invalid_directory".into());
    };
    let rel = safe_relative(&path)?;
    tauri::async_runtime::spawn_blocking(move || {
        let (_root, target) = resolve_target_in_folder(&location, &rel)?;
        fs::write(&target, content.as_bytes()).map_err(|e| e.to_string())?;
        Ok(SavedArtifact {
            path: rel.to_string_lossy().replace('\\', "/"),
            full_path: target.to_string_lossy().trim_start_matches(r"\\?\").to_owned(),
            pages: 0,
        })
    }).await.map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn project_export_pdf(source: Source, path: String, title: String, content: String) -> Result<SavedArtifact, String> {
    if content.trim().is_empty() || content.len() > MAX_WRITE {
        return Err("invalid_project_file".into());
    }
    let Source::Folder(location) = source else {
        return Err("invalid_directory".into());
    };
    let mut name = path.trim().replace('\\', "/");
    if !name.to_ascii_lowercase().ends_with(".pdf") {
        name.push_str(".pdf");
    }
    let rel = safe_relative(&name)?;
    tauri::async_runtime::spawn_blocking(move || {
        let (_root, target) = resolve_target_in_folder(&location, &rel)?;
        let (bytes, pages) = render_markdown_pdf(&title, &content);
        fs::write(&target, bytes).map_err(|e| e.to_string())?;
        Ok(SavedArtifact {
            path: rel.to_string_lossy().replace('\\', "/"),
            full_path: target.to_string_lossy().trim_start_matches(r"\\?\").to_owned(),
            pages,
        })
    }).await.map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn project_open_file(source: Source, path: String) -> Result<(), String> {
    let Source::Folder(location) = source else {
        return Err("invalid_directory".into());
    };
    let rel = safe_relative(&path)?;
    let root = folder(&location)?;
    let target = root.join(&rel).canonicalize().map_err(|_| "invalid_project_file")?;
    if !target.starts_with(&root) || !target.is_file() {
        return Err("invalid_project_file".into());
    }
    let clean_path = target.to_string_lossy().trim_start_matches(r"\\?\").to_owned();
    let opener = if cfg!(windows) { "explorer.exe" }
        else if cfg!(target_os = "macos") { "open" }
        else { "xdg-open" };
    std::process::Command::new(opener).arg(clean_path).spawn().map_err(|e| e.to_string())?;
    Ok(())
}

#[tauri::command]
pub async fn project_reveal_in_explorer(source: Source, path: Option<String>) -> Result<(), String> {
    let Source::Folder(location) = source else {
        return Err("invalid_directory".into());
    };
    let root = folder(&location)?;
    let target = match path.as_deref().map(str::trim).filter(|p| !p.is_empty()) {
        Some(rel_raw) => {
            let rel = safe_relative(rel_raw)?;
            let candidate = root.join(&rel).canonicalize().map_err(|_| "invalid_project_file")?;
            if !candidate.starts_with(&root) {
                return Err("invalid_project_file".into());
            }
            candidate
        }
        None => root.clone(),
    };
    let clean_path = target.to_string_lossy().trim_start_matches(r"\\?\").to_owned();
    if clean_path.contains('"') {
        return Err("invalid_project_file".into());
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let mut cmd = std::process::Command::new("explorer.exe");
        if target.is_file() {
            cmd.raw_arg(format!("/select,\"{clean_path}\""));
        } else {
            cmd.arg(&clean_path);
        }
        cmd.spawn().map_err(|e| e.to_string())?;
    }
    #[cfg(target_os = "macos")]
    {
        let mut cmd = std::process::Command::new("open");
        if target.is_file() { cmd.arg("-R"); }
        cmd.arg(&clean_path).spawn().map_err(|e| e.to_string())?;
    }
    #[cfg(all(not(windows), not(target_os = "macos")))]
    {
        let dir = if target.is_file() { target.parent().unwrap_or(&root) } else { &target };
        std::process::Command::new("xdg-open").arg(dir).spawn().map_err(|e| e.to_string())?;
    }
    Ok(())
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ScriptResult {
    success: bool,
    stdout: String,
    stderr: String,
}

#[tauri::command]
pub async fn project_run_python(source: Source, code: String) -> Result<ScriptResult, String> {
    if code.trim().is_empty() || code.len() > 80_000 {
        return Err("invalid_project_file".into());
    }
    let Source::Folder(location) = source else {
        return Err("invalid_directory".into());
    };
    let root = folder(&location)?;
    let python_bin = if cfg!(windows) { "python" } else { "python3" };
    let mut cmd = tokio::process::Command::new(python_bin);
    cmd.arg("-c").arg(&code)
        .current_dir(&root)
        .env("PYTHONIOENCODING", "utf-8")
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .kill_on_drop(true);
    #[cfg(windows)]
    cmd.creation_flags(0x0800_0000);
    let output = tokio::time::timeout(std::time::Duration::from_secs(30), cmd.output())
        .await
        .map_err(|_| "Script timed out after 30s.".to_owned())?
        .map_err(|e| format!("Python execution failed: {e}"))?;
    let stdout = String::from_utf8_lossy(&output.stdout).trim().chars().take(4000).collect();
    let stderr = String::from_utf8_lossy(&output.stderr).trim().chars().take(4000).collect();
    Ok(ScriptResult {
        success: output.status.success(),
        stdout,
        stderr,
    })
}
