"""Open something on the person's PC: an app, a web address, a folder or a document."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Literal

from . import outside

Kind = Literal["site", "place", "program", "app"]

_SITE_RE = re.compile(r"(?:https?://\S+|www\.\S+|[\w-]+(?:\.[\w-]+)*\.(?:com|it|org|net|eu|io|dev|ai|gov|edu)(?:/\S*)?)", re.IGNORECASE)
# Files that act when they are opened: the person must agree first.
_PROGRAMS = frozenset({
    ".exe", ".com", ".scr", ".pif", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".msi", ".msp", ".msc", ".cpl", ".lnk",
    ".url", ".reg", ".jar", ".py", ".pyw", ".appref-ms", ".application", ".sh", ".command", ".app", ".desktop", ".run", ".appimage",
})
# What Windows calls the apps people name most. The others are looked up in the Start menu.
_WINDOWS_APPS = {
    "chrome": "chrome", "google chrome": "chrome", "edge": "msedge", "microsoft edge": "msedge", "firefox": "firefox", "mozilla firefox": "firefox",
    "notepad": "notepad", "blocco note": "notepad", "calc": "calc", "calculator": "calc", "calcolatrice": "calc", "paint": "mspaint", "mspaint": "mspaint",
    "explorer": "explorer", "file explorer": "explorer", "esplora file": "explorer", "esplora risorse": "explorer",
    "cmd": "cmd", "prompt dei comandi": "cmd", "command prompt": "cmd", "terminal": "wt", "terminale": "wt", "windows terminal": "wt", "powershell": "powershell",
    "task manager": "taskmgr", "gestione attività": "taskmgr", "gestione attivita": "taskmgr", "settings": "ms-settings:", "impostazioni": "ms-settings:",
    "word": "winword", "microsoft word": "winword", "excel": "excel", "microsoft excel": "excel", "powerpoint": "powerpnt", "microsoft powerpoint": "powerpnt",
    "outlook": "outlook", "microsoft outlook": "outlook", "spotify": "spotify:", "discord": "discord:", "steam": "steam:", "vlc": "vlc",
}


def is_site(target: str) -> bool:
    return bool(_SITE_RE.fullmatch(target.strip().strip('"')))


def _place(target: str, workspace: Path) -> Path | None:
    name = target.strip().strip('"')
    if name.lower().rstrip("/\\") in outside.NAMES:
        return outside.person_folder(outside.NAMES[name.lower().rstrip("/\\")])
    path = Path(outside.expanded(name))
    path = path if path.is_absolute() else workspace / path
    try:
        return path.resolve() if path.exists() else None
    except OSError:
        return None


def what_is(target: str, workspace: Path) -> tuple[Kind, str]:
    """What the person or the model means with these words."""
    name = target.strip().strip('"')
    if not name or len(name) > 2_000 or "\n" in name:
        raise ValueError("Scrivi che cosa aprire: un'app, un indirizzo web, una cartella o un file.")
    if name.startswith(("\\\\", "//")):
        raise ValueError("Le cartelle di rete non si aprono da qui.")
    if place := _place(name, workspace):
        return "program" if place.is_file() and place.suffix.lower() in _PROGRAMS or place.suffix.lower() == ".app" else "place", str(place)
    if _SITE_RE.fullmatch(name):
        return "site", name if name.lower().startswith(("http://", "https://")) else f"https://{name}"
    if re.search(r"[:/\\<>|&;\"]", name):
        raise ValueError(f"'{name[:200]}' non esiste su questo PC.")
    return "app", name


def _in_start_menu(name: str) -> Path | None:
    wanted, best = name.lower(), None
    for base in (os.environ.get("ProgramData"), os.environ.get("APPDATA")):
        root = Path(base or "", "Microsoft", "Windows", "Start Menu", "Programs")
        for link in root.rglob("*.lnk") if base and root.is_dir() else ():
            stem = link.stem.lower()
            if stem == wanted:
                return link
            if len(wanted) > 2 and re.search(rf"\b{re.escape(wanted)}\b", stem) and not re.search(r"uninstall|disinstalla", stem) and (best is None or len(stem) < len(best.stem)):
                best = link
    return best


def _start(command: list[str]) -> None:
    subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def _open_with_system(target: str) -> None:
    if os.name == "nt":
        os.startfile(target)  # type: ignore[attr-defined]
    else:
        _start(["open" if sys.platform == "darwin" else "xdg-open", target])


def _open_app(name: str) -> None:
    if os.name == "nt":
        link = None if name.lower() in _WINDOWS_APPS else _in_start_menu(name)
        known = _WINDOWS_APPS.get(name.lower())
        if known is None and link is None:
            raise ValueError(f"L'app '{name}' non è installata su questo PC, o ha un altro nome.")
        _open_with_system(known or str(link))
    elif sys.platform == "darwin":
        if subprocess.run(["open", "-a", name], capture_output=True, timeout=20, check=False).returncode:
            raise ValueError(f"L'app '{name}' non è installata su questo Mac, o ha un altro nome.")
    elif found := shutil.which(name.lower().replace(" ", "-")) or shutil.which(name.lower()):
        _start([found])
    else:
        raise ValueError(f"L'app '{name}' non è installata su questo PC, o ha un altro nome.")


def open_it(target: str, workspace: Path) -> str:
    kind, value = what_is(target, workspace)
    try:
        if kind == "app":
            _open_app(value)
        else:
            _open_with_system(value)
    except OSError as exc:
        raise ValueError(f"Non riesco ad aprire '{value}': {exc.strerror or exc}.") from None
    return f"Aperto sul PC dell'utente: {value}. Tu non vedi la finestra."
