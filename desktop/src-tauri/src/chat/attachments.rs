use std::{
    fs,
    path::Path,
    process::Stdio,
    time::Duration,
};

use tokio::{process::Command, time::timeout};

const MAX_ATTACHMENT_BYTES: usize = 25 * 1024 * 1024;
const MAX_EXTRACTED_CHARS: usize = 24_000;

fn truncate_chars(text: &str, max: usize) -> String {
    let mut iter = text.chars();
    let collected: String = iter.by_ref().take(max).collect();
    if iter.next().is_some() {
        format!("{collected}\n[contenuto troncato a {max} caratteri]")
    } else {
        collected
    }
}

fn looks_like_text(bytes: &[u8]) -> bool {
    if bytes.is_empty() { return false; }
    let sample = &bytes[..bytes.len().min(4096)];
    if sample.contains(&0) { return false; }
    let non_printable = sample.iter().filter(|&&b| b < 9 || (b > 13 && b < 32)).count();
    non_printable * 20 <= sample.len()
}

/// The text of a file, also when an older program saved its accents in the Windows encoding. The end may be cut.
pub fn text_of(bytes: &[u8]) -> String {
    let units = |pair: fn([u8; 2]) -> u16| bytes[2..].chunks_exact(2).map(|c| pair([c[0], c[1]])).collect::<Vec<u16>>();
    if bytes.starts_with(&[0xFF, 0xFE]) { return String::from_utf16_lossy(&units(u16::from_le_bytes)); }
    if bytes.starts_with(&[0xFE, 0xFF]) { return String::from_utf16_lossy(&units(u16::from_be_bytes)); }
    let bytes = bytes.strip_prefix(&[0xEF, 0xBB, 0xBF]).unwrap_or(bytes);
    match std::str::from_utf8(bytes) {
        Ok(text) => return text.to_owned(),
        Err(error) if error.error_len().is_none() && error.valid_up_to() > 0 => {
            return String::from_utf8_lossy(&bytes[..error.valid_up_to()]).into_owned();
        }
        Err(_) => {}
    }
    let loose = String::from_utf8_lossy(bytes);
    let lost = loose.chars().filter(|&c| c == '\u{FFFD}').count();
    let accents = loose.chars().filter(|&c| !c.is_ascii()).count() - lost;
    if accents > lost { return loose.into_owned(); }
    const SPECIAL: [char; 32] = [
        '€', '\u{81}', '‚', 'ƒ', '„', '…', '†', '‡', 'ˆ', '‰', 'Š', '‹', 'Œ', '\u{8D}', 'Ž', '\u{8F}',
        '\u{90}', '‘', '’', '“', '”', '•', '–', '—', '˜', '™', 'š', '›', 'œ', '\u{9D}', 'ž', 'Ÿ',
    ];
    bytes.iter().map(|&b| if (0x80..0xA0).contains(&b) { SPECIAL[usize::from(b - 0x80)] } else { b as char }).collect()
}

pub fn is_text(bytes: &[u8]) -> bool {
    bytes.is_empty() || looks_like_text(bytes) || bytes.starts_with(&[0xFF, 0xFE]) || bytes.starts_with(&[0xFE, 0xFF])
}

fn detect_magic(bytes: &[u8], ext: &str) -> &'static str {
    if bytes.starts_with(b"%PDF-") { return "PDF document"; }
    if bytes.starts_with(b"PK\x03\x04") {
        return match ext {
            "docx" => "Microsoft Word document (.docx)",
            "xlsx" => "Microsoft Excel workbook (.xlsx)",
            "pptx" => "Microsoft PowerPoint presentation (.pptx)",
            "odt" => "OpenDocument text (.odt)",
            "ods" => "OpenDocument spreadsheet (.ods)",
            "odp" => "OpenDocument presentation (.odp)",
            "epub" => "EPUB e-book",
            "jar" => "Java archive (.jar)",
            _ => "ZIP archive",
        };
    }
    if bytes.starts_with(b"BLENDER") { return "Blender 3D scene (.blend)"; }
    if bytes.starts_with(b"{\\rtf") { return "Rich Text Format (.rtf)"; }
    if bytes.starts_with(b"MZ") { return "Windows executable / DLL"; }
    if bytes.starts_with(b"\x89PNG") { return "PNG image"; }
    if bytes.starts_with(b"\xFF\xD8\xFF") { return "JPEG image"; }
    if bytes.starts_with(b"ID3") || bytes.starts_with(b"\xFF\xFB") { return "MP3 audio"; }
    if bytes.starts_with(b"RIFF") { return "RIFF media (WAV/AVI/WebP)"; }
    if bytes.starts_with(b"OggS") { return "Ogg audio/video"; }
    if bytes.starts_with(b"fLaC") { return "FLAC audio"; }
    if bytes.starts_with(b"SQLite format 3") { return "SQLite database"; }
    if bytes.starts_with(b"GGUF") { return "GGUF model weights"; }
    "Binary file"
}

fn extract_ascii_preview(bytes: &[u8], max_chars: usize) -> String {
    let mut out = String::new();
    let mut run = String::new();
    for &b in bytes.iter().take(262_144) {
        if (32..=126).contains(&b) || b == b'\t' {
            run.push(b as char);
        } else {
            if run.len() >= 6 {
                if !out.is_empty() { out.push('\n'); }
                out.push_str(run.trim());
                if out.len() >= max_chars { break; }
            }
            run.clear();
        }
    }
    if run.len() >= 6 && out.len() < max_chars {
        if !out.is_empty() { out.push('\n'); }
        out.push_str(run.trim());
    }
    truncate_chars(&out, max_chars)
}

fn python_extractor_script() -> &'static str {
    r#"
import sys, os, re, zlib, zipfile, xml.etree.ElementTree as ET

path = sys.argv[1]
ext = os.path.splitext(path)[1].lower().lstrip('.')

def extract_pdf(p):
    # Try pypdf / fitz if available
    try:
        import pypdf
        r = pypdf.PdfReader(p)
        parts = []
        for idx, page in enumerate(r.pages[:60], 1):
            t = (page.extract_text() or "").strip()
            if t:
                parts.append(f"[Pagina {idx}]\n{t}")
        if parts:
            return "\n\n".join(parts)
    except Exception:
        pass
    try:
        import fitz
        doc = fitz.open(p)
        parts = []
        for idx, page in enumerate(doc):
            if idx >= 60: break
            t = page.get_text("text").strip()
            if t:
                parts.append(f"[Pagina {idx+1}]\n{t}")
        if parts:
            return "\n\n".join(parts)
    except Exception:
        pass
    # Pure stdlib PDF stream & text operator fallback
    data = open(p, "rb").read()
    chunks = []
    for m in re.finditer(rb'stream\r?\n(.*?)\r?\nendstream', data, re.S):
        raw = m.group(1)
        try:
            raw = zlib.decompress(raw)
        except Exception:
            pass
        text_stream = raw.decode('latin-1', errors='ignore')
        if 'BT' not in text_stream and 'Tj' not in text_stream and 'TJ' not in text_stream:
            continue
        lines = []
        for lit in re.findall(r'\((?:\\.|[^\\()])*\)', text_stream):
            s = lit[1:-1]
            s = s.replace(r'\n', '\n').replace(r'\r', '\r').replace(r'\t', '\t')
            s = s.replace(r'\(', '(').replace(r'\)', ')').replace(r'\\', '\\')
            s = re.sub(r'\\([0-7]{1,3})', lambda mm: chr(int(mm.group(1), 8)), s)
            if s.strip():
                lines.append(s)
        if lines:
            chunks.append(" ".join(lines))
    return "\n\n".join(chunks)

def extract_zip_doc(p, ext):
    with zipfile.ZipFile(p, 'r') as z:
        names = z.namelist()
        if ext == 'docx' and 'word/document.xml' in names:
            root = ET.fromstring(z.read('word/document.xml'))
            paras = []
            for para in root.iter():
                if para.tag.endswith('}p'):
                    txt = "".join(el.text or "" for el in para.iter() if el.tag.endswith('}t'))
                    if txt.strip():
                        paras.append(txt.strip())
            return "\n".join(paras)
        if ext == 'pptx':
            slides = sorted(n for n in names if re.match(r'ppt/slides/slide\d+\.xml$', n))
            out = []
            for idx, sl in enumerate(slides[:80], 1):
                root = ET.fromstring(z.read(sl))
                texts = [el.text.strip() for el in root.iter() if el.tag.endswith('}t') and el.text and el.text.strip()]
                if texts:
                    out.append(f"[Slide {idx}]\n" + "\n".join(texts))
            return "\n\n".join(out)
        if ext == 'xlsx':
            shared = []
            if 'xl/sharedStrings.xml' in names:
                sroot = ET.fromstring(z.read('xl/sharedStrings.xml'))
                for si in sroot.iter():
                    if si.tag.endswith('}si'):
                        shared.append("".join(el.text or "" for el in si.iter() if el.tag.endswith('}t')))
            sheets = sorted(n for n in names if re.match(r'xl/worksheets/sheet\d+\.xml$', n))
            out = []
            for idx, sh in enumerate(sheets[:15], 1):
                root = ET.fromstring(z.read(sh))
                rows = []
                for row in root.iter():
                    if row.tag.endswith('}row'):
                        cells = []
                        for c in row:
                            if not c.tag.endswith('}c'): continue
                            ctype = c.attrib.get('t', '')
                            val = ''
                            for ch in c:
                                if ch.tag.endswith('}v') and ch.text is not None:
                                    if ctype == 's' and ch.text.isdigit() and int(ch.text) < len(shared):
                                        val = shared[int(ch.text)]
                                    else:
                                        val = ch.text
                                elif ch.tag.endswith('}is'):
                                    val = "".join(el.text or "" for el in ch.iter() if el.tag.endswith('}t'))
                            cells.append(val)
                        if any(cells):
                            rows.append(" | ".join(cells))
                        if len(rows) >= 200:
                            break
                if rows:
                    out.append(f"[Foglio {idx}]\n" + "\n".join(rows))
            return "\n\n".join(out)
        if ext in ('odt', 'ods', 'odp') and 'content.xml' in names:
            root = ET.fromstring(z.read('content.xml'))
            texts = [el.text.strip() for el in root.iter() if el.text and el.text.strip()]
            return "\n".join(texts)
        if ext == 'epub':
            htmls = [n for n in names if n.lower().endswith(('.xhtml', '.html', '.htm'))][:30]
            out = []
            for h in htmls:
                raw = z.read(h).decode('utf-8', errors='ignore')
                clean = re.sub(r'<[^>]+>', ' ', raw)
                clean = re.sub(r'\s+', ' ', clean).strip()
                if clean:
                    out.append(clean)
            return "\n\n".join(out)
        # Generic ZIP archive listing + optional small readme
        lines = [f"Archivio ZIP ({len(names)} file):"]
        for info in z.infolist()[:120]:
            lines.append(f"- {info.filename} ({info.file_size} byte)")
        for info in z.infolist():
            low = info.filename.lower()
            if info.file_size > 0 and info.file_size <= 16384 and low.endswith(('.txt', '.md', '.json', '.csv', '.py', '.toml', '.yaml', '.yml')):
                try:
                    preview = z.read(info.filename).decode('utf-8', errors='replace')[:3000]
                    lines.append(f"\n--- Anteprima {info.filename} ---\n{preview}")
                    break
                except Exception:
                    pass
        return "\n".join(lines)

def extract_rtf(p):
    raw = open(p, 'rb').read().decode('latin-1', errors='ignore')
    raw = re.sub(r"\\'([0-9a-fA-F]{2})", lambda m: bytes([int(m.group(1), 16)]).decode('cp1252', errors='ignore'), raw)
    raw = re.sub(r'\\[a-zA-Z]+-?\d* ?', '', raw)
    raw = raw.replace('{', '').replace('}', '')
    return re.sub(r'\s+\n', '\n', raw).strip()

if ext == 'pdf':
    out = extract_pdf(path)
elif ext in ('docx', 'xlsx', 'pptx', 'odt', 'ods', 'odp', 'epub', 'zip', 'jar'):
    out = extract_zip_doc(path, ext)
elif ext == 'rtf':
    out = extract_rtf(path)
else:
    out = ""

sys.stdout.buffer.write((out or "").encode('utf-8', errors='replace'))
"#
}

async fn run_python_extract(app: &tauri::AppHandle, name: &str, bytes: &[u8]) -> Option<String> {
    let ext = Path::new(name).extension().and_then(|e| e.to_str()).unwrap_or("bin");
    let safe_ext: String = ext.chars().filter(|c| c.is_ascii_alphanumeric()).take(8).collect();
    let temp_file = std::env::temp_dir().join(format!(
        "prism-attach-{}.{}",
        uuid::Uuid::new_v4().simple(),
        if safe_ext.is_empty() { "bin" } else { &safe_ext }
    ));
    if fs::write(&temp_file, bytes).is_err() {
        return None;
    }

    let mut result = None;
    let installed = if cfg!(windows) { ["python", "py"] } else { ["python3", "python"] };
    for bin in crate::bundle::python(app).into_iter().chain(installed.map(Into::into)) {
        let mut cmd = Command::new(&bin);
        if bin.as_os_str() == "py" { cmd.arg("-3"); }
        cmd.arg("-c").arg(python_extractor_script()).arg(&temp_file)
            .stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null())
            .kill_on_drop(true);
        #[cfg(windows)]
        cmd.creation_flags(0x0800_0000);
        if let Ok(Ok(out)) = timeout(Duration::from_secs(12), cmd.output()).await {
            if out.status.success() {
                let text = String::from_utf8_lossy(&out.stdout).trim().to_owned();
                if !text.is_empty() {
                    result = Some(text);
                }
                break;
            }
        }
    }
    let _ = fs::remove_file(&temp_file);
    result
}

#[tauri::command]
pub async fn chat_extract_attachment(app: tauri::AppHandle, name: String, bytes: Vec<u8>) -> Result<String, String> {
    if bytes.is_empty() {
        return Err("empty_file".into());
    }
    if bytes.len() > MAX_ATTACHMENT_BYTES {
        return Ok(format!(
            "File allegato: {name} ({:.2} MiB). Il file supera il limite di estrazione completa di 25 MiB; sono disponibili solo nome e dimensione.",
            bytes.len() as f64 / (1024.0 * 1024.0)
        ));
    }

    let ext = Path::new(&name)
        .extension()
        .and_then(|e| e.to_str())
        .map(|s| s.to_ascii_lowercase())
        .unwrap_or_default();

    // 1. UTF-16 BOM text files
    if (bytes.starts_with(&[0xFF, 0xFE]) || bytes.starts_with(&[0xFE, 0xFF])) && bytes.len() >= 4 {
        let text = text_of(&bytes);
        if !text.trim().is_empty() {
            return Ok(truncate_chars(text.trim(), MAX_EXTRACTED_CHARS));
        }
    }

    // 2. Structured document & archive formats (PDF, DOCX, XLSX, PPTX, ODT, EPUB, ZIP, RTF)
    let structured = matches!(
        ext.as_str(),
        "pdf" | "docx" | "xlsx" | "pptx" | "odt" | "ods" | "odp" | "epub" | "zip" | "jar" | "rtf"
    ) || bytes.starts_with(b"%PDF-") || bytes.starts_with(b"PK\x03\x04");

    if structured {
        if let Some(extracted) = run_python_extract(&app, &name, &bytes).await {
            return Ok(truncate_chars(&extracted, MAX_EXTRACTED_CHARS));
        }
    }

    // 3. Plain UTF-8 / Latin-1 text files (any extension: .log, .ini, .ps1, .xml, .svg, .c, .java, etc.)
    if looks_like_text(&bytes) {
        return Ok(truncate_chars(text_of(&bytes).trim(), MAX_EXTRACTED_CHARS));
    }

    // 4. Generic binary file fallback: always accept and provide rich metadata + readable strings
    let kind = detect_magic(&bytes, &ext);
    let preview = extract_ascii_preview(&bytes, 1500);
    let size_kb = bytes.len() as f64 / 1024.0;
    if preview.is_empty() {
        Ok(format!("File allegato: {name}\nTipo rilevato: {kind}\nDimensione: {size_kb:.1} KiB ({} byte).", bytes.len()))
    } else {
        Ok(format!(
            "File allegato: {name}\nTipo rilevato: {kind}\nDimensione: {size_kb:.1} KiB ({} byte)\nStringhe leggibili estratte:\n{preview}",
            bytes.len()
        ))
    }
}

#[cfg(test)]
mod tests {
    use super::{is_text, text_of};

    #[test]
    fn accents_survive_whatever_program_saved_them() {
        assert_eq!(text_of(b"citt\xe0 \x80"), "città €");
        assert_eq!(text_of("città €".as_bytes()), "città €");
        assert_eq!(text_of(b"\xef\xbb\xbfa"), "a");
        assert_eq!(text_of(b"\xff\xfea\0\xe0\0"), "aà");
        assert_eq!(text_of(&"così è".as_bytes()[..7]), "così ");
        assert_eq!(text_of(&["è già così ".as_bytes(), b"\xff"].concat()), "è già così \u{FFFD}");
        assert!(is_text(b"") && is_text(b"\xff\xfea\0") && !is_text(b"\x00\x01\x02"));
    }
}
