"""External tools through MCP, the standard Claude and other assistants use: programs on this PC or services on the network."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import queue
import re
import shlex
import shutil
import subprocess
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

import httpx

from . import computer_use
from .cloud import SecretError, dpapi_protect, dpapi_unprotect
from .paths import redact_text
from .tools import MAX_OUTPUT, NO_WINDOW, ToolClassification

PREFIX = "mcp__"
PROTOCOL = "2025-06-18"
START_TIMEOUT_S = 90.0  # npx and uvx download the program the first time
CALL_TIMEOUT_S = 600.0
RETRY_AFTER_S = 60.0  # a server that failed is not started again at every message
FOUND_TOOLS = 8
_KEPT_SCHEMA = ("type", "description", "enum", "const", "items", "properties", "required", "anyOf", "oneOf", "allOf", "minimum", "maximum")
_SHELL_FILES = (".cmd", ".bat")


class McpError(RuntimeError):
    """What went wrong with an external tool, in words for the person."""


class _Expired(McpError):
    """The server forgot this session: open another one."""


# --- What the person writes ---


def _pairs(text: str, web: bool) -> dict[str, str]:
    found: dict[str, str] = {}
    for line in filter(None, map(str.strip, (text or "").splitlines())):
        match = re.match(r"([\w-]+)\s*[:=]\s*(.+)$", line) if web else re.match(r"([\w.]+)\s*=\s*(.*)$", line)
        if match:
            found[match[1]] = match[2]
        elif web:
            found["Authorization"] = line if line.lower().startswith(("bearer ", "basic ")) else f"Bearer {line}"
        else:
            raise ValueError(f"Non capisco «{line[:20]}…»: scrivi una chiave per riga, come NOME=valore.")
    return found


def _checked(name: str, spec: Any) -> dict[str, Any]:
    if not isinstance(spec, dict) or not (isinstance(spec.get("command"), str) and spec["command"].strip() or isinstance(spec.get("url"), str)):
        raise ValueError(f"«{name}» non indica né un comando né un indirizzo.")
    if "url" in spec:
        url = httpx.URL(spec["url"])
        if url.scheme != "https" and not (url.scheme == "http" and url.host in ("127.0.0.1", "localhost", "::1")):
            raise ValueError("L'indirizzo deve iniziare con https:// (http:// solo per questo PC).")
    return {key: spec[key] for key in ("command", "args", "env", "cwd", "url", "headers") if spec.get(key) is not None}


def parse_source(name: str, source: str, secrets: str = "") -> dict[str, dict[str, Any]]:
    """The servers described by a command, an address or the JSON other assistants use."""
    name, source = name.strip(), source.strip()
    if not source:
        raise ValueError("Scrivi il comando o l'indirizzo del server.")
    if source.startswith("{"):
        try:
            data = json.loads(source)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Il testo JSON ha un errore alla riga {exc.lineno}.") from None
        several = data.get("mcpServers") or data.get("servers")
        found = {str(key): _checked(str(key), spec) for key, spec in several.items()} if isinstance(several, dict) else {name: _checked(name, data)}
    elif re.match(r"https?://", source, re.IGNORECASE):
        found = {name: _checked(name, {"url": source, "headers": _pairs(secrets, True)})}
    else:
        parts = [part[1:-1] if len(part) > 1 and part[0] == part[-1] and part[0] in "\"'" else part for part in shlex.split(source, posix=False)]
        found = {name: {"command": parts[0], "args": parts[1:], "env": _pairs(secrets, False)}}
    if not found or not all(key.strip() for key in found):
        raise ValueError("Dai un nome al server.")
    return found


# --- Connections ---


class _Pipe:
    """A server that runs as a program on this PC and speaks one JSON message per line."""

    def __init__(self, spec: dict[str, Any]) -> None:
        command = str(spec["command"])
        program = shutil.which(command, path=(spec.get("env") or {}).get("PATH"))
        if program is None:
            known = {"npx": "Node.js", "node": "Node.js", "uvx": "uv", "uv": "uv", "docker": "Docker"}.get(Path(command).stem.lower())
            raise McpError(f"Il programma «{command}» non è su questo PC" + (f": installa {known}." if known else "."))
        args = [str(arg) for arg in spec.get("args") or []]
        if program.lower().endswith(_SHELL_FILES) and any(re.search(r'["&|<>^%\r\n]', arg) for arg in args):
            raise McpError("Il comando contiene simboli che Windows non passa in modo sicuro a questo programma.")
        self.errors: deque[str] = deque(maxlen=12)
        self.inbox: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self.closed = False
        try:
            self.proc = subprocess.Popen(
                [program, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=spec.get("cwd") or str(Path.home()),
                env={**os.environ, **{key: str(value) for key, value in (spec.get("env") or {}).items()}},
                creationflags=NO_WINDOW, start_new_session=os.name != "nt",
            )
        except OSError as exc:
            raise McpError(f"Non riesco ad avviare «{command}»: {exc.strerror or exc}") from None
        threading.Thread(target=self._read, daemon=True).start()
        self._listen = threading.Thread(target=self._read_errors, daemon=True)
        self._listen.start()

    def _read(self) -> None:
        for line in self.proc.stdout or ():
            try:
                message = json.loads(line.decode("utf-8", "replace"))
            except json.JSONDecodeError:
                continue  # some programs print a greeting first
            for part in message if isinstance(message, list) else [message]:
                if isinstance(part, dict):
                    self.inbox.put(part)
        self.inbox.put(None)

    def _read_errors(self) -> None:
        for line in self.proc.stderr or ():
            self.errors.append(line.decode("utf-8", "replace").rstrip())

    def send(self, message: dict[str, Any]) -> None:
        try:
            assert self.proc.stdin is not None
            self.proc.stdin.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            raise McpError(self.why()) from None

    def why(self) -> str:
        self._listen.join(timeout=1.0)
        said = redact_text("\n".join(filter(None, self.errors)))[-600:]
        return f"Il server si è chiuso{f' dicendo: {said}' if said else '.'}"

    def ask(self, message: dict[str, Any], timeout: float, cancelled: Callable[[], bool]) -> dict[str, Any]:
        self.send(message)
        end = time.monotonic() + timeout
        while True:
            try:
                reply = self.inbox.get(timeout=0.1)
            except queue.Empty:
                if cancelled() or time.monotonic() > end:
                    self.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": message["id"]}})
                    raise McpError("interrotto dall'utente." if cancelled() else f"nessuna risposta dopo {timeout:.0f} s.") from None
                continue
            if reply is None:
                self.closed = True
                self.inbox.put(None)
                raise McpError(self.why())
            if "method" in reply and "id" in reply:  # the server asks something: only ping has an answer here
                answer = {"result": {}} if reply["method"] == "ping" else {"error": {"code": -32601, "message": "Non disponibile"}}
                self.send({"jsonrpc": "2.0", "id": reply["id"], **answer})
            elif reply.get("id") == message["id"] and ("result" in reply or "error" in reply):
                return reply

    def alive(self) -> bool:
        return not self.closed and self.proc.poll() is None

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()  # the polite way to say it is over
            self.proc.wait(timeout=1.0)
        except (OSError, subprocess.TimeoutExpired):
            pass
        computer_use._kill_process_tree(self.proc)


class _Web:
    """A server on the network: one POST for each message, answered as JSON or as a stream."""

    def __init__(self, spec: dict[str, Any]) -> None:
        self.url = str(spec["url"])
        self.client = httpx.Client(headers={"Accept": "application/json, text/event-stream", **(spec.get("headers") or {})}, timeout=httpx.Timeout(30.0, read=5.0))
        self.session: dict[str, str] = {}

    def send(self, message: dict[str, Any]) -> None:
        try:
            self.client.post(self.url, json=message, headers=self.session, timeout=30.0)
        except httpx.HTTPError:
            pass  # a notice: nobody waits for an answer

    def ask(self, message: dict[str, Any], timeout: float, cancelled: Callable[[], bool]) -> dict[str, Any]:
        done: queue.Queue[dict[str, Any] | Exception] = queue.Queue()
        threading.Thread(target=self._post, args=(message, timeout, done), daemon=True).start()
        while True:
            try:
                reply = done.get(timeout=0.1)
            except queue.Empty:
                if cancelled():
                    self.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": message["id"]}})
                    raise McpError("interrotto dall'utente.") from None
                continue
            if isinstance(reply, Exception):
                raise reply
            return reply

    def _post(self, message: dict[str, Any], timeout: float, done: queue.Queue[Any]) -> None:
        try:
            with self.client.stream("POST", self.url, json=message, headers=self.session, timeout=httpx.Timeout(30.0, read=timeout)) as response:
                if response.status_code in (401, 403):
                    raise McpError("Il server rifiuta l'accesso: controlla la chiave. Chi chiede di entrare dal browser non è ancora supportato.")
                if response.status_code == 404 and self.session:
                    raise _Expired("La sessione con il server è scaduta.")
                if not response.is_success:
                    raise McpError(f"Il server ha risposto con l'errore {response.status_code}.")
                if session := response.headers.get("mcp-session-id"):
                    self.session = {"Mcp-Session-Id": session, "MCP-Protocol-Version": PROTOCOL}
                if "text/event-stream" not in response.headers.get("content-type", ""):
                    response.read()
                    done.put(response.json())
                    return
                data: list[str] = []
                for line in response.iter_lines():
                    if line.startswith("data:"):
                        data.append(line[5:].strip())
                    elif not line and data:
                        reply = json.loads("\n".join(data))
                        data = []
                        if reply.get("id") == message["id"] and ("result" in reply or "error" in reply):
                            done.put(reply)
                            return
                raise McpError("Il server ha chiuso la risposta a metà.")
        except McpError as exc:
            done.put(exc)
        except (httpx.HTTPError, ValueError) as exc:
            done.put(McpError(f"Server non raggiungibile ({type(exc).__name__})."))

    def alive(self) -> bool:
        return True

    def close(self) -> None:
        self.client.close()


# --- Servers and their tools ---


def _simple(schema: Any, root: dict[str, Any], depth: int = 0) -> Any:
    """A schema without the parts that local runtimes cannot turn into a grammar."""
    if not isinstance(schema, dict) or depth > 8:
        return {}
    ref = str(schema.get("$ref") or "")
    if ref.startswith("#/"):
        target: Any = root
        for step in ref[2:].split("/"):
            target = target.get(step, {}) if isinstance(target, dict) else {}
        return _simple({**target, **{k: v for k, v in schema.items() if k != "$ref"}}, root, depth + 1)
    out: dict[str, Any] = {}
    for key in _KEPT_SCHEMA:
        if key not in schema:
            continue
        value = schema[key]
        if key == "properties":
            value = {name: _simple(part, root, depth + 1) for name, part in value.items()} if isinstance(value, dict) else {}
        elif key == "items":
            value = _simple(value, root, depth + 1)
        elif key in ("anyOf", "oneOf", "allOf"):
            value = [_simple(part, root, depth + 1) for part in value]
        elif key == "description":
            value = str(value)[:300]
        out[key] = value
    return out


class _Server:
    def __init__(self, name: str, spec: dict[str, Any]) -> None:
        self.name = name
        self.spec = spec
        self.lock = threading.RLock()
        self.link: _Pipe | _Web | None = None
        self.tools: dict[str, dict[str, Any]] = {}  # the name the model sees -> the tool
        self.error = ""
        self.failed_at = 0.0
        self.last_id = 0

    def _request(self, method: str, params: dict[str, Any], timeout: float, cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
        assert self.link is not None
        self.last_id += 1
        reply = self.link.ask({"jsonrpc": "2.0", "id": self.last_id, "method": method, "params": params}, timeout, cancelled)
        if "error" in reply:
            raise McpError(str((reply["error"] or {}).get("message") or "errore del server"))
        return reply["result"] if isinstance(reply["result"], dict) else {}

    def start(self, *, again: bool = False) -> None:
        with self.lock:
            if self.link is not None and self.link.alive():
                return
            if self.error and not again and time.monotonic() - self.failed_at < RETRY_AFTER_S:
                raise McpError(self.error)
            self.stop()
            try:
                self.link = _Web(self.spec) if "url" in self.spec else _Pipe(self.spec)
                self._request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "kikkoderiso-prism", "version": "1"}}, START_TIMEOUT_S)
                self.link.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
                self.tools, cursor = {}, None
                while True:
                    page = self._request("tools/list", {"cursor": cursor} if cursor else {}, START_TIMEOUT_S)
                    for tool in page.get("tools") or []:
                        self.tools[self._public_name(str(tool.get("name")))] = tool
                    cursor = page.get("nextCursor")
                    if not cursor:
                        break
                self.error = ""
            except McpError as exc:
                self.error, self.failed_at = str(exc), time.monotonic()
                self.stop()
                raise

    def _public_name(self, tool: str) -> str:
        name = f"{PREFIX}{re.sub(r'[^A-Za-z0-9_-]', '_', self.name)}__{re.sub(r'[^A-Za-z0-9_-]', '_', tool)}"
        return name if len(name) <= 64 else f"{name[:55]}_{hashlib.sha1(name.encode()).hexdigest()[:8]}"

    def stop(self) -> None:
        link, self.link = self.link, None  # without waiting for a running call: closing is what ends it
        if link is not None:
            link.close()

    def call(self, name: str, args: dict[str, Any], cancelled: Callable[[], bool]) -> dict[str, Any]:
        with self.lock:
            params = {"name": self.tools[name]["name"], "arguments": args}
            for again in (False, True):
                self.start(again=again)
                try:
                    return self._request("tools/call", params, CALL_TIMEOUT_S, cancelled)
                except _Expired:
                    self.stop()
            raise McpError("La sessione con il server continua a scadere.")


class McpHub:
    """The servers the person added, started when they are needed."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._servers: dict[str, _Server] = {}
        self._config: dict[str, dict[str, Any]] = {}
        if path and path.is_file():
            try:
                self._config = json.loads(path.read_text(encoding="utf-8")).get("mcpServers") or {}
            except (OSError, ValueError, AttributeError):
                self._config = {}
        for name, saved in self._config.items():
            self._servers[name] = _Server(name, self._opened(saved))

    @staticmethod
    def _opened(saved: dict[str, Any]) -> dict[str, Any]:
        spec = {key: value for key, value in saved.items() if key not in ("protected", "enabled", "ask")}
        for part, values in (saved.get("protected") or {}).items():
            try:
                spec[part] = json.loads(dpapi_unprotect(base64.b64decode(values["data"])))
            except (SecretError, ValueError, KeyError):
                spec[part] = {}  # another Windows account: the keys must be written again
        return spec

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        draft = self.path.with_suffix(".tmp")
        draft.touch(mode=0o600)
        draft.write_text(json.dumps({"mcpServers": self._config}, ensure_ascii=False, indent=2), encoding="utf-8")
        draft.replace(self.path)

    def add(self, servers: dict[str, dict[str, Any]]) -> None:
        with self._lock:
            for name, spec in servers.items():
                saved = {key: value for key, value in spec.items() if key not in ("env", "headers")}
                hidden = {part: spec[part] for part in ("env", "headers") if spec.get(part)}
                if hidden:
                    saved["protected"] = {
                        part: {"names": list(values), "data": base64.b64encode(dpapi_protect(json.dumps(values).encode("utf-8"))).decode("ascii")}
                        for part, values in hidden.items()
                    }
                if old := self._servers.pop(name, None):
                    old.stop()
                self._config[name] = {**saved, "enabled": True, "ask": True}
                self._servers[name] = _Server(name, dict(spec))
            self._save()

    def change(self, name: str, *, enabled: bool | None = None, ask: bool | None = None) -> None:
        with self._lock:
            saved = self._config[name]
            if ask is not None:
                saved["ask"] = ask
            if enabled is not None:
                saved["enabled"] = enabled
                self._servers[name].error = ""
                if not enabled:
                    self._servers[name].stop()
            self._save()

    def remove(self, name: str) -> None:
        with self._lock:
            self._config.pop(name, None)
            if server := self._servers.pop(name, None):
                server.stop()
            self._save()

    def _enabled(self) -> list[_Server]:
        with self._lock:
            return [server for name, server in self._servers.items() if self._config[name].get("enabled", True)]

    def active(self) -> bool:
        return bool(self._enabled())

    def connect(self) -> None:
        """Start every server together; one that fails keeps its reason and does not stop the others."""
        servers = self._enabled()

        def start(server: _Server) -> None:
            try:
                server.start()
            except McpError:
                pass

        if servers:
            with ThreadPoolExecutor(len(servers)) as pool:
                list(pool.map(start, servers))

    def status(self) -> list[dict[str, Any]]:
        with self._lock:
            servers = list(self._servers.items())
            config = {name: dict(saved) for name, saved in self._config.items()}
        out = []
        for name, server in servers:
            saved = config[name]
            state = "off" if not saved.get("enabled", True) else "error" if server.error else "ready" if server.link is not None else "idle"
            out.append({
                "name": name, "where": saved.get("url") or " ".join([str(saved.get("command")), *map(str, saved.get("args") or [])]),
                "enabled": saved.get("enabled", True), "ask": saved.get("ask", True), "state": state, "error": server.error,
                "tools": len(server.tools) if state == "ready" else 0, "tool_names": [str(tool.get("name")) for tool in server.tools.values()] if state == "ready" else [],
                "secrets": [key for part in (saved.get("protected") or {}).values() for key in part["names"]],
            })
        return out

    def _find(self, name: str) -> tuple[_Server, dict[str, Any]] | None:
        for server in self._enabled():
            if name in server.tools:
                return server, server.tools[name]
        return None

    def schemas(self) -> list[dict[str, Any]]:
        """Every tool in the form language models expect."""
        self.connect()
        return [
            {"type": "function", "function": {
                "name": name, "description": f"[{server.name}] {str(tool.get('description') or tool.get('title') or tool.get('name'))[:800]}",
                "parameters": {"type": "object", "properties": {}, **_simple(tool.get("inputSchema") or {}, tool.get("inputSchema") or {})},
            }}
            for server in self._enabled() for name, tool in server.tools.items()
        ]

    def classify(self, name: str, *, trust_session: bool = False) -> ToolClassification:
        found = self._find(name)
        if found is None:
            return ToolClassification(tool=name, risk="low", reason="Strumento non disponibile.", requires_approval=False)
        server, tool = found
        hints = tool.get("annotations") or {}
        what = f"«{tool.get('title') or tool.get('name')}» di {server.name}"
        if hints.get("readOnlyHint") is True:
            return ToolClassification(tool=name, risk="low", reason=f"{what}: sola lettura.", requires_approval=False)
        destructive = hints.get("destructiveHint") is True
        ask = self._config[server.name].get("ask", True) and not trust_session
        reason = f"Lo strumento {what} può cancellare o cambiare dati fuori dal progetto." if destructive else f"Lo strumento {what} può agire fuori dal progetto."
        return ToolClassification(tool=name, risk="high" if destructive else "medium", reason=reason, requires_approval=ask, once_per_target=not destructive)

    def call(self, name: str, args: dict[str, Any], cancelled: Callable[[], bool] = lambda: False) -> tuple[bool, str, list[tuple[str, str]]]:
        """Whether it worked, its text, and its pictures as (name, data URL)."""
        if self._find(name) is None:
            self.connect()
        found = self._find(name)
        if found is None:
            return False, f"ERROR: lo strumento {name} non esiste o il suo server non risponde.", []
        server, tool = found
        try:
            result = server.call(name, args, cancelled)
        except McpError as exc:
            return False, f"ERROR {server.name}: {exc}", []
        texts: list[str] = []
        images: list[tuple[str, str]] = []
        for part in result.get("content") or []:
            kind, resource = part.get("type"), part.get("resource") or {}
            if kind == "text":
                texts.append(str(part.get("text") or ""))
            elif kind == "image":
                images.append((f"{tool.get('name')} {len(images) + 1}", f"data:{part.get('mimeType') or 'image/png'};base64,{part.get('data')}"))
            elif kind == "resource_link":
                texts.append(f"{part.get('name')}: {part.get('uri')}")
            elif resource:
                texts.append(str(resource.get("text") or f"[file {resource.get('uri')}]"))
        text = "\n".join(filter(None, texts))
        if not text and result.get("structuredContent") is not None:
            text = json.dumps(result["structuredContent"], ensure_ascii=False)
        if images:
            text += f"\n[{len(images)} immagini]"
        clean = redact_text(text.strip()) or "(nessun testo)"
        if len(clean) > MAX_OUTPUT:
            clean = f"{clean[:MAX_OUTPUT]}\n... [troncato: altri {len(clean) - MAX_OUTPUT} caratteri]"
        ok = result.get("isError") is not True
        return ok, clean if ok else f"ERROR: {clean}", images

    def close(self) -> None:
        with self._lock:
            for server in self._servers.values():
                server.stop()


# --- When there are too many to show ---


def search_schemas(schemas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Two fixed tools that stand for all the others: what the model is offered never changes, so nothing is read twice."""
    names: dict[str, list[str]] = {}
    for schema in schemas:
        server, _, tool = schema["function"]["name"].removeprefix(PREFIX).partition("__")
        names.setdefault(server, []).append(tool)
    listed = "; ".join(f"{server} ({len(tools)}): {', '.join(tools[:40])}{'…' if len(tools) > 40 else ''}" for server, tools in names.items())
    return [
        {"type": "function", "function": {
            "name": "find_tool", "description": f"Search the external tools and see how to use them, then run one with use_tool. Available: {listed}"[:4000],
            "parameters": {"type": "object", "properties": {"query": {"type": "string", "description": "What you need to do, or the name of a tool."}}, "required": ["query"]},
        }},
        {"type": "function", "function": {
            "name": "use_tool", "description": "Run an external tool found with find_tool.",
            "parameters": {"type": "object", "properties": {
                "name": {"type": "string", "description": "Exact name, e.g. mcp__server__tool."}, "arguments": {"type": "object", "description": "The arguments that tool expects."},
            }, "required": ["name", "arguments"]},
        }},
    ]


def find_tools(schemas: list[dict[str, Any]], query: str) -> str:
    words = {word[:5] for word in re.findall(r"[^\W_]{3,}", query.lower())}

    def score(schema: dict[str, Any]) -> float:
        fn = schema["function"]
        name = " ".join(re.findall(r"[^\W_]+", fn["name"].lower()))
        return sum(3 * (word in name) + (word in fn["description"].lower()) for word in words) + 20 * (fn["name"].lower() == query.strip().lower())

    ranked = sorted(((score(schema), i) for i, schema in enumerate(schemas)), key=lambda pair: (-pair[0], pair[1]))
    best = [schemas[i]["function"] for points, i in ranked[:FOUND_TOOLS] if points > 0]
    return "\n".join(json.dumps(fn, ensure_ascii=False) for fn in best) or "Nessuno strumento corrisponde: prova con altre parole, anche in inglese."
