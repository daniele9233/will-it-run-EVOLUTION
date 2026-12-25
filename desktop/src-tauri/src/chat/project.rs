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
    if !super::attachments::is_text(&bytes) { return Err("invalid_project_file".into()); }
    let text = super::attachments::text_of(&bytes);
    Ok(if truncated { format!("{text}\n[truncated]") } else { text })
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
    let push_escaped = |buf: &mut Vec<u8>, b: u8| {
        if matches!(b, b'\\' | b'(' | b')') {
            buf.push(b'\\');
        }
        buf.push(b);
    };
    for ch in text.chars() {
        let multi: Option<&[u8]> = match ch {
            '\u{2192}' => Some(b"->"),
            '\u{2190}' => Some(b"<-"),
            '\u{2194}' => Some(b"<->"),
            '\u{21D2}' => Some(b"=>"),
            '\u{2264}' => Some(b"<="),
            '\u{2265}' => Some(b">="),
            '\u{2260}' => Some(b"!="),
            '\u{2713}' | '\u{2714}' | '\u{2705}' => Some(b"[OK]"),
            '\u{2717}' | '\u{2718}' | '\u{274C}' => Some(b"[X]"),
            '\u{26A0}' => Some(b"[!]"),
            '\u{2500}' | '\u{2501}' | '\u{2550}' => Some(b"-"),
            '\u{2502}' | '\u{2503}' | '\u{2551}' => Some(b"|"),
            '\u{250C}' | '\u{2510}' | '\u{2514}' | '\u{2518}' | '\u{251C}' | '\u{2524}' | '\u{252C}' | '\u{2534}' | '\u{253C}' => Some(b"+"),
            '\t' => Some(b"    "),
            _ => None,
        };
        if let Some(bytes) = multi {
            for &b in bytes {
                push_escaped(&mut out, b);
            }
            continue;
        }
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
            _ => None,
        };
        if let Some(b) = byte {
            push_escaped(&mut out, b);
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
        if wlen > max_chars {
            if !current.is_empty() {
                lines.push(current);
                current = String::new();
            }
            let chars: Vec<char> = word.chars().collect();
            for chunk in chars.chunks(max_chars) {
                let part: String = chunk.iter().collect();
                if part.chars().count() == max_chars {
                    lines.push(part);
                } else {
                    current = part;
                }
            }
            continue;
        }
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

fn wrap_code_line(raw: &str, max_chars: usize) -> Vec<String> {
    let expanded = raw.replace('\t', "    ");
    let chars: Vec<char> = expanded.chars().collect();
    if chars.len() <= max_chars {
        return vec![expanded];
    }
    chars.chunks(max_chars).map(|c| c.iter().collect()).collect()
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
        is_code: bool,
        is_callout: bool,
        color_rgb: &'static str,
    }

    let mut specs: Vec<LineSpec> = Vec::new();
    let clean_title = strip_markdown_inline(title.trim());
    let mut skipped_first_h1 = false;

    let mut in_code = false;
    for raw in content.lines() {
        let trimmed = raw.trim();
        if trimmed.starts_with("<!--") && trimmed.ends_with("-->") {
            continue;
        }
        if trimmed.starts_with("```") {
            in_code = !in_code;
            specs.push(LineSpec {
                text: String::new(), font: "F1", size: 8.0, leading: 5.0, indent: 0.0,
                space_before: 0.0, rule_after: false, is_code: false, is_callout: false, color_rgb: "0.14 0.18 0.22",
            });
            continue;
        }
        if in_code {
            for line in wrap_code_line(raw, 84) {
                specs.push(LineSpec {
                    text: line, font: "F3", size: 8.4, leading: 11.6, indent: 10.0,
                    space_before: 0.0, rule_after: false, is_code: true, is_callout: false, color_rgb: "0.14 0.18 0.22",
                });
            }
            continue;
        }
        if trimmed.is_empty() {
            specs.push(LineSpec {
                text: String::new(),
                font: "F1",
                size: 10.0,
                leading: 6.0,
                indent: 0.0,
                space_before: 0.0,
                rule_after: false,
                is_code: false,
                is_callout: false,
                color_rgb: "0.14 0.18 0.22",
            });
            continue;
        }
        if trimmed.starts_with("### ") || trimmed.starts_with("#### ") {
            let heading = strip_markdown_inline(trimmed.trim_start_matches('#').trim());
            for (i, line) in wrap_text(&heading, 68).into_iter().enumerate() {
                specs.push(LineSpec {
                    text: line, font: "F2", size: 11.2, leading: 16.0, indent: 0.0,
                    space_before: if i == 0 { 8.0 } else { 0.0 }, rule_after: false, is_code: false, is_callout: false,
                    color_rgb: "0.05 0.49 0.48",
                });
            }
        } else if trimmed.starts_with("## ") {
            let heading = strip_markdown_inline(trimmed.trim_start_matches("## ").trim());
            let wrapped = wrap_text(&heading, 58);
            let last_idx = wrapped.len().saturating_sub(1);
            for (i, line) in wrapped.into_iter().enumerate() {
                specs.push(LineSpec {
                    text: line, font: "F2", size: 13.0, leading: 18.5, indent: 0.0,
                    space_before: if i == 0 { 12.0 } else { 0.0 }, rule_after: i == last_idx, is_code: false, is_callout: false,
                    color_rgb: "0.06 0.16 0.27",
                });
            }
        } else if trimmed.starts_with("# ") {
            let heading = strip_markdown_inline(trimmed.trim_start_matches("# ").trim());
            if !skipped_first_h1 && !clean_title.is_empty() && heading.eq_ignore_ascii_case(&clean_title) {
                skipped_first_h1 = true;
                continue;
            }
            skipped_first_h1 = true;
            let wrapped = wrap_text(&heading, 48);
            let last_idx = wrapped.len().saturating_sub(1);
            for (i, line) in wrapped.into_iter().enumerate() {
                specs.push(LineSpec {
                    text: line, font: "F2", size: 15.0, leading: 21.0, indent: 0.0,
                    space_before: if i == 0 && !specs.is_empty() { 14.0 } else { 0.0 },
                    rule_after: i == last_idx, is_code: false, is_callout: false,
                    color_rgb: "0.06 0.16 0.27",
                });
            }
        } else if trimmed.starts_with("> ") || trimmed == ">" {
            let body = strip_markdown_inline(trimmed.trim_start_matches('>').trim());
            for line in wrap_text(&body, 78) {
                specs.push(LineSpec {
                    text: line, font: "F1", size: 9.8, leading: 14.2, indent: 12.0,
                    space_before: 0.0, rule_after: false, is_code: false, is_callout: true,
                    color_rgb: "0.06 0.16 0.27",
                });
            }
        } else if trimmed.starts_with("- ") || trimmed.starts_with("* ") {
            let body = strip_markdown_inline(trimmed[2..].trim());
            for (i, line) in wrap_text(&body, 78).into_iter().enumerate() {
                let text = if i == 0 { format!("\u{2022} {line}") } else { format!("  {line}") };
                specs.push(LineSpec {
                    text, font: "F1", size: 10.2, leading: 14.8, indent: 10.0,
                    space_before: if i == 0 { 1.5 } else { 0.0 }, rule_after: false, is_code: false, is_callout: false,
                    color_rgb: "0.14 0.18 0.22",
                });
            }
        } else if trimmed == "---" || trimmed == "***" {
            specs.push(LineSpec {
                text: String::new(), font: "F1", size: 10.0, leading: 10.0, indent: 0.0,
                space_before: 4.0, rule_after: true, is_code: false, is_callout: false,
                color_rgb: "0.14 0.18 0.22",
            });
        } else if trimmed.starts_with('|') && trimmed.ends_with('|') {
            if trimmed.chars().all(|c| matches!(c, '|' | '-' | ':' | ' ')) {
                continue;
            }
            let cells: Vec<String> = trimmed.trim_matches('|').split('|').map(|c| strip_markdown_inline(c.trim())).collect();
            let row_text = cells.join("  |  ");
            for line in wrap_text(&row_text, 84) {
                specs.push(LineSpec {
                    text: line, font: "F3", size: 8.6, leading: 12.6, indent: 6.0,
                    space_before: 0.0, rule_after: false, is_code: true, is_callout: false,
                    color_rgb: "0.14 0.18 0.22",
                });
            }
        } else {
            let body = strip_markdown_inline(trimmed);
            for line in wrap_text(&body, 86) {
                specs.push(LineSpec {
                    text: line, font: "F1", size: 10.2, leading: 14.8, indent: 0.0,
                    space_before: 0.0, rule_after: false, is_code: false, is_callout: false,
                    color_rgb: "0.14 0.18 0.22",
                });
            }
        }
    }

    let left = 48.0_f32;
    let right = 547.0_f32;
    let width = right - left;
    let top = 782.0_f32;
    let bottom = 58.0_f32;
    let mut pages: Vec<Vec<u8>> = vec![Vec::new()];

    // Enterprise cover banner on page 1
    let display_title = if clean_title.is_empty() { "Documento Tecnico Enterprise".to_owned() } else { clean_title };
    let banner_lines = wrap_text(&display_title, 44);
    let banner_h = 34.0 + (banner_lines.len().min(3) as f32) * 22.0 + 10.0;
    let banner_y = 806.0 - banner_h;
    {
        let first = pages.last_mut().unwrap();
        let _ = write!(first, "q 0.059 0.165 0.267 rg {left:.1} {banner_y:.1} {width:.1} {banner_h:.1} re f Q\n");
        let _ = write!(first, "q 0.055 0.486 0.482 rg {left:.1} {banner_y:.1} 5.5 {banner_h:.1} re f Q\n");
        let _ = write!(first, "BT /F2 7.8 Tf 0.56 0.85 0.85 rg 1 0 0 1 {:.1} {:.1} Tm (ENTERPRISE TECHNICAL DOCUMENTATION) Tj ET\n",
            left + 16.0, banner_y + banner_h - 18.0);
        let mut ty = banner_y + banner_h - 40.0;
        for line in banner_lines.iter().take(3) {
            let _ = write!(first, "BT /F2 17.0 Tf 1 1 1 rg 1 0 0 1 {:.1} {:.1} Tm (", left + 16.0, ty);
            first.extend_from_slice(&pdf_escape_winansi(line));
            first.extend_from_slice(b") Tj ET\n");
            ty -= 22.0;
        }
    }
    let mut y = banner_y - 16.0;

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
        if spec.is_code || spec.is_callout {
            let bg = if spec.is_code { "0.945 0.961 0.976" } else { "0.933 0.969 0.969" };
            let box_y = y - spec.leading;
            let _ = write!(stream, "q {bg} rg {left:.1} {box_y:.1} {width:.1} {:.1} re f Q\n", spec.leading + 1.0);
            let _ = write!(stream, "q 0.055 0.486 0.482 rg {left:.1} {box_y:.1} 3.0 {:.1} re f Q\n", spec.leading + 1.0);
        }
        if !spec.text.is_empty() {
            y -= spec.size;
            let _ = write!(stream, "BT /{font} {size:.1} Tf {rgb} rg 1 0 0 1 {x:.1} {y:.1} Tm (",
                font = spec.font, size = spec.size, rgb = spec.color_rgb, x = left + spec.indent, y = y);
            stream.extend_from_slice(&pdf_escape_winansi(&spec.text));
            stream.extend_from_slice(b") Tj ET\n");
            y -= spec.leading - spec.size;
        } else {
            y -= spec.leading;
        }
        if spec.rule_after {
            y -= 3.0;
            let _ = write!(stream, "q 0.82 0.86 0.89 RG 0.6 w {left:.1} {y:.1} m {right:.1} {y:.1} l S Q\n");
            y -= 7.0;
        }
    }

    let total_pages = pages.len();
    let short_hdr: String = display_title.chars().take(72).collect();
    for (idx, stream) in pages.iter_mut().enumerate() {
        if idx > 0 {
            let _ = write!(stream, "BT /F2 8.0 Tf 0.055 0.486 0.482 rg 1 0 0 1 {left:.1} 808.0 Tm (");
            stream.extend_from_slice(&pdf_escape_winansi(&short_hdr.to_uppercase()));
            stream.extend_from_slice(b") Tj ET\n");
            let _ = write!(stream, "q 0.055 0.486 0.482 RG 0.55 w {left:.1} 802.0 m {right:.1} 802.0 l S Q\n");
        }
        let _ = write!(stream, "q 0.82 0.86 0.89 RG 0.5 w {left:.1} 40.0 m {right:.1} 40.0 l S Q\n");
        let _ = write!(stream, "BT /F1 8.0 Tf 0.40 0.45 0.51 rg 1 0 0 1 {left:.1} 27.0 Tm (");
        stream.extend_from_slice(&pdf_escape_winansi(&short_hdr));
        stream.extend_from_slice(b") Tj ET\n");
        let footer = format!("Pagina {} / {}", idx + 1, total_pages);
        let fx = right - (footer.len() as f32) * 4.5;
        let _ = write!(stream, "BT /F2 8.0 Tf 0.40 0.45 0.51 rg 1 0 0 1 {fx:.1} 27.0 Tm (");
        stream.extend_from_slice(&pdf_escape_winansi(&footer));
        stream.extend_from_slice(b") Tj ET\n");
    }

    // Assemble PDF 1.4 objects:
    // 1: Catalog, 2: Pages, 3: Helvetica (F1), 4: Helvetica-Bold (F2), 5: Courier (F3),
    // then for each page i: (6 + 2*i) = Page, (7 + 2*i) = Content stream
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
    let kids: Vec<String> = (0..total_pages).map(|i| format!("{} 0 R", 6 + i * 2)).collect();
    let pages_dict = format!("<< /Type /Pages /Kids [{}] /Count {} >>", kids.join(" "), total_pages);
    push_obj(&mut pdf, &mut offsets, 2, pages_dict.as_bytes());
    push_obj(&mut pdf, &mut offsets, 3, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>");
    push_obj(&mut pdf, &mut offsets, 4, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>");
    push_obj(&mut pdf, &mut offsets, 5, b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>");

    for (i, stream) in pages.iter().enumerate() {
        let page_id = 6 + i * 2;
        let content_id = 7 + i * 2;
        let page_dict = format!(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R /F2 4 0 R /F3 5 0 R >> >> /Contents {content_id} 0 R >>"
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

const MAX_ATTACHMENT: usize = 50 * 1024 * 1024;

#[derive(Deserialize)]
struct Attachment { folder: String, name: String }

/// A copy of an attached file, in the `allegati` folder of the project. It never replaces another file.
fn save_attachment(location: &str, name: &str, bytes: &[u8]) -> Result<String, String> {
    let base = name.replace('\\', "/");
    let clean: String = base.rsplit('/').next().unwrap_or_default().chars().take(120)
        .map(|c| if c.is_control() || "<>:\"|?*".contains(c) { '_' } else { c }).collect();
    let clean = clean.trim().trim_end_matches(['.', ' ']);
    let clean = if clean.is_empty() { "file" } else { clean };
    let (stem, extension) = match clean.rsplit_once('.') {
        Some((stem, extension)) if !stem.is_empty() => (stem.to_owned(), format!(".{extension}")),
        _ => (clean.to_owned(), String::new()),
    };
    let device = stem.split('.').next().unwrap_or_default().to_ascii_uppercase();
    let reserved = matches!(device.as_str(), "CON" | "PRN" | "AUX" | "NUL")
        || device.len() == 4 && (device.starts_with("COM") || device.starts_with("LPT")) && device.ends_with(|c: char| c.is_ascii_digit());
    let stem = if reserved { format!("_{stem}") } else { stem };
    for number in 1..1000 {
        let file = if number == 1 { format!("{stem}{extension}") } else { format!("{stem} ({number}){extension}") };
        let relative = Path::new("allegati").join(&file);
        let (_root, target) = resolve_target_in_folder(location, &relative)?;
        if fs::read(&target).is_ok_and(|saved| saved == bytes) { return Ok(format!("allegati/{file}")); }
        match fs::OpenOptions::new().write(true).create_new(true).open(&target) {
            Ok(mut created) => {
                created.write_all(bytes).map_err(|e| e.to_string())?;
                return Ok(format!("allegati/{file}"));
            }
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {}
            Err(error) => return Err(error.to_string()),
        }
    }
    Err("invalid_project_file".into())
}

/// The bytes of the file are the body of the request; folder and name travel in a header, as base64 JSON.
#[tauri::command]
pub async fn project_attach(request: tauri::ipc::Request<'_>) -> Result<String, String> {
    let tauri::ipc::InvokeBody::Raw(bytes) = request.body() else { return Err("invalid_project_file".into()) };
    if bytes.is_empty() || bytes.len() > MAX_ATTACHMENT { return Err("invalid_project_file".into()); }
    let about: Attachment = request.headers().get("x-attachment").and_then(|value| STANDARD.decode(value.as_bytes()).ok())
        .and_then(|json| serde_json::from_slice(&json).ok()).ok_or("invalid_project_file")?;
    let bytes = bytes.clone();
    tauri::async_runtime::spawn_blocking(move || save_attachment(&about.folder, &about.name, &bytes))
        .await.map_err(|e| e.to_string())?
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
pub async fn project_run_python(app: tauri::AppHandle, source: Source, code: String) -> Result<ScriptResult, String> {
    if code.trim().is_empty() || code.len() > 80_000 {
        return Err("invalid_project_file".into());
    }
    let Source::Folder(location) = source else {
        return Err("invalid_directory".into());
    };
    let root = folder(&location)?;
    let python_bin = crate::bundle::python(&app).unwrap_or_else(|| if cfg!(windows) { "python" } else { "python3" }.into());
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

#[cfg(test)]
mod attachment_tests {
    use super::*;

    fn project() -> PathBuf {
        let path = std::env::temp_dir().join(format!("prism-attach-{}", uuid::Uuid::new_v4().simple()));
        fs::create_dir_all(&path).unwrap();
        path
    }

    #[test]
    fn an_attached_file_becomes_part_of_the_project() {
        let root = project();
        let folder = root.to_string_lossy();
        assert_eq!(save_attachment(&folder, "Logo città.png", b"uno").unwrap(), "allegati/Logo città.png");
        assert_eq!(fs::read(root.join("allegati/Logo città.png")).unwrap(), b"uno");
        // The same file again is not copied twice; another one with the same name never replaces it.
        assert_eq!(save_attachment(&folder, "Logo città.png", b"uno").unwrap(), "allegati/Logo città.png");
        assert_eq!(save_attachment(&folder, "Logo città.png", b"due").unwrap(), "allegati/Logo città (2).png");
        assert_eq!(fs::read(root.join("allegati/Logo città.png")).unwrap(), b"uno");
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn a_name_cannot_leave_the_folder() {
        let root = project();
        let folder = root.to_string_lossy();
        for name in ["../../fuori.txt", "..\\fuori.txt", "C:\\Windows\\fuori.txt", "/etc/fuori.txt"] {
            assert!(save_attachment(&folder, name, name.as_bytes()).unwrap().starts_with("allegati/fuori"), "{name}");
        }
        for (name, saved) in [("..", "file"), ("", "file"), ("CON.txt", "_CON.txt"), ("a:b?.txt", "a_b_.txt"), ("fine. ", "fine")] {
            assert_eq!(save_attachment(&folder, name, b"x").unwrap(), format!("allegati/{saved}"), "{name}");
        }
        assert!(fs::read_dir(&root).unwrap().count() == 1);
        assert!(save_attachment("non/assoluta", "a.txt", b"a").is_err());
        fs::remove_dir_all(root).unwrap();
    }
}
