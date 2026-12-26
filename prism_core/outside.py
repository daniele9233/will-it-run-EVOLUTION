"""Files outside the project: where they are, and what a yes of the person has to cover before Prism touches them.

This is consent, not a sandbox: a program that Prism starts has the rights of the person who uses the PC.
"""

from __future__ import annotations

import ast
import os
import re
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Literal

from . import permissions
from .paths import prism_local_dir, prism_roaming_dir

Kind = Literal["read", "write", "delete"]

TOOLS: dict[str, Kind] = {
    "list_dir": "read", "read_file": "read", "grep": "read", "write_file": "write", "edit_file": "write", "restore_file": "write", "delete_file": "delete",
    "export_pdf": "write", "export_docx": "write", "export_xlsx": "write",
}
NAMES = {
    "desktop": "Desktop", "scrivania": "Desktop", "documents": "Documents", "documenti": "Documents", "downloads": "Downloads", "download": "Downloads", "scaricati": "Downloads",
    "pictures": "Pictures", "immagini": "Pictures", "music": "Music", "musica": "Music", "videos": "Videos", "video": "Videos", "home": "",
}
_WINDOWS_IDS = {
    "Desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641", "Documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7", "Downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "Pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB", "Music": "4BD8D571-6D19-48D3-BE97-422220080E43", "Videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
}
_HOME_RE = re.compile(r"(?:~|%USERPROFILE%|\$env:USERPROFILE|\$HOME)(?=[\\/]|$)", re.IGNORECASE)
_KEYS_RE = re.compile(r"(?:^|/)(?:\.env(?:\.[^/]*)?|\.npmrc|\.pypirc|\.netrc|\.git-credentials|id_(?:rsa|dsa|ecdsa|ed25519)|[^/]*\.(?:pem|key|pfx|p12|kdbx))$", re.IGNORECASE)
_PYTHON_WRITES_RE = re.compile(
    r"open\([^)\n]*,\s*(?:mode\s*=\s*)?['\"][^'\"]*[wax+]|\b(?:write\w*|to_(?:csv|excel|json|parquet|sql|pickle|html)|save\w*|dump|copy\w*|move|rename|replace|mkdir|makedirs|touch|unlink|remove|"
    r"rmtree|rmdir|extract\w*|symlink\w*|link|chmod|truncate|system|popen|run|call|check_\w+|Popen|startfile|exec|eval)\s*\("
)
_HOME_WORDS = frozenset({"home", "expanduser", "expandvars"})
_HOME_VARIABLES = frozenset({"USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "HOMEPATH", "ONEDRIVE"})


def person_folder(name: str) -> Path:
    """Desktop, Documents, Downloads... where this PC really keeps them: they may have been moved, or be in OneDrive."""
    return _windows_folder(name) or Path.home() / name if name else Path.home()


@lru_cache(maxsize=16)
def _windows_folder(name: str) -> Path | None:
    if os.name == "nt":
        import ctypes
        import uuid

        found = ctypes.c_wchar_p()
        folder_id = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(_WINDOWS_IDS[name]).bytes_le)
        try:
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(found)) == 0 and found.value:
                return Path(found.value)
        except OSError:
            pass
        finally:
            ctypes.windll.ole32.CoTaskMemFree(found)
    return None


def expanded(raw: str) -> str:
    """`~/Downloads/x` as the full path it stands for on this PC. Any other path as it is."""
    text = raw.strip().strip('"')
    start = _HOME_RE.match(text)
    if not start:
        return raw
    first, _, rest = text[start.end() :].replace("\\", "/").strip("/").partition("/")
    known = NAMES.get(first.lower()) if first else None
    return (person_folder(known) / rest if known else Path.home() / first / rest).as_posix()


def target(workspace: Path, raw: str) -> Path:
    """The file or folder these words mean, inside the project or not. Network folders are refused before touching them."""
    text, root = expanded(raw or "").strip(), workspace.resolve()
    if text.replace("\\", "/").startswith("//") and not text.lower().startswith(str(root).lower()):
        raise ValueError("Le cartelle di rete non si aprono da qui.")
    path = Path(text)
    return path.resolve() if path.is_absolute() else (root / text).resolve()


def locate(workspace: Path, raw: str) -> Path | None:
    """The full path of something outside the project. None when it is inside."""
    path, root = target(workspace, raw), workspace.resolve()
    return None if path == root or root in path.parents else path


def name_of(workspace: Path, path: Path) -> str:
    """How the model calls a file: from the project, or in full."""
    root = workspace.resolve()
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else path.as_posix()


def folder_of(tool: str, path: Path) -> Path:
    return path if tool == "list_dir" or path.is_dir() else path.parent


def _below(path: Path, folders: Iterable[Path]) -> bool:
    return any(path == folder or folder in path.parents for folder in folders)


@lru_cache(maxsize=1)
def _system_folders() -> tuple[Path, ...]:
    if os.name == "nt":
        found = [os.environ.get(name) for name in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData")]
        return tuple(Path(item).resolve() for item in found if item)
    shared = ["/bin", "/sbin", "/usr", "/etc", "/lib", "/boot", "/dev", "/proc", "/sys"]
    return tuple(Path(item) for item in (*shared, *(("/System", "/Library", "/private/etc") if sys.platform == "darwin" else ())))


def forbidden(path: Path, kind: Kind) -> str:
    """Why Prism never goes there, whatever the person answers. Empty when it may ask."""
    own = [prism_local_dir().resolve(), prism_roaming_dir().resolve()]
    if _below(path, own) and not _below(path, [own[0] / "workspaces"]):
        return "Qui Prism tiene i suoi dati, le chiavi e i permessi."
    if kind != "read" and _below(path, _system_folders()):
        return "È una cartella del sistema: Prism non la modifica."
    return ""


def delicate(path: Path) -> bool:
    """Keys, and the folders where programs keep their settings and sign-ins: asked every single time."""
    home = Path.home().resolve()
    inner = path.relative_to(home).parts if path.is_relative_to(home) else ()
    return bool(_KEYS_RE.search(path.as_posix())) or any(part.startswith(".") for part in path.parts[1:]) or (bool(inner) and inner[0].lower() in ("appdata", "library"))


def lasting(folder: Path) -> bool:
    """A yes for good makes sense: not for a whole disk, nor for everything the person has."""
    home = Path.home().resolve()
    return folder != folder.parent and folder != home and folder not in home.parents and not _below(folder, _system_folders()) and not delicate(folder)


# --- Paths written in commands and in scripts --------------------------------------------------------------------------


def _folders(workspace: Path, words: Iterable[str]) -> list[Path]:
    found: list[Path] = []
    for word in words:
        text = re.sub(r"^-[\w-]+[:=]", "", word).strip()
        if not text or len(text) > 400 or "\n" in text or "://" in text:
            continue
        rooted = bool(re.match(r"[A-Za-z]:[\\/]|\\\\|//|[\\/]", text) or _HOME_RE.match(text))
        if not rooted and not re.search(r"(?:^|[\\/])\.\.(?:[\\/]|$)", text):
            continue
        try:
            path = locate(workspace, text)
            # A switch such as /S, or an address of a site such as /api/list, is not a file of this PC.
            if path is None or (text.startswith("/") and not path.exists() and (os.name == "nt" or path.parent == Path(path.anchor) or not path.parent.exists())):
                continue
            found.append(path if path.is_dir() else path.parent)
        except (OSError, ValueError):
            found.append(Path(text))  # a network folder, or a name that cannot be read: the person decides
    return list(dict.fromkeys(found))


def in_command(command: str, workspace: Path) -> list[Path]:
    """The folders outside the project named by a line that `permissions.parts` can read."""
    return _folders(workspace, (word for words in permissions.parts(command) or [] for word in words[1:]))


def in_python(code: str, workspace: Path) -> tuple[Kind, list[Path]]:
    """The folders outside the project named by a script, and whether it only seems to read them."""
    try:
        nodes = list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError, RecursionError):
        return "read", []
    words = [node.value for node in nodes if isinstance(node, ast.Constant) and isinstance(node.value, str)]
    folders = _folders(workspace, words)
    if any(isinstance(node, ast.Attribute) and node.attr in _HOME_WORDS for node in nodes) or _HOME_VARIABLES & set(words):
        folders = [folder for folder in folders if Path.home() not in folder.parents] or [Path.home()]
    return "write" if _PYTHON_WRITES_RE.search(code) else "read", folders


def named_by(words: str, path: Path) -> bool:
    """The person wrote this very path, or a folder that holds it: asking again would be asking twice."""
    said, home = words.replace("\\", "/").lower(), Path.home().resolve()
    for item in (path, *path.parents):
        if item == item.parent or item == home or item in home.parents:
            return False
        if re.search(rf"{re.escape(item.as_posix().lower())}/?(?=$|[\s\"'`»”),;:!?]|\.(?:\s|$))", said):
            return True
    return False


def expand_path(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    """The same arguments with the full path in place of `~/…`."""
    path = args.get("path")
    return {**args, "path": expanded(path)} if tool in TOOLS and isinstance(path, str) and expanded(path) != path else args
