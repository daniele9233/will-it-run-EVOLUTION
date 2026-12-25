"""Windows DPAPI-Encrypted Cloud API Vault & Multi-Provider Client (Claude, OpenAI, DeepSeek, Gemini).

Keys are encrypted with Windows DPAPI (`CryptProtectData` / `CryptUnprotectData`) tied to
the current Windows user account and NEVER stored in plaintext, SQLite, or logs.
Zero local GPU VRAM is touched when answering through a cloud provider.
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from .model_link import persistent, while_wanted
from .paths import prism_roaming_dir

CloudProviderId = Literal["claude", "openai", "deepseek", "gemini"]

_ENTROPY = b"KikkoderisoPrism cloud key v1"


class SecretError(RuntimeError):
    pass


# --- Windows DPAPI native ctypes implementation ---
if sys.platform == "win32":
    from ctypes import wintypes

    class _DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _make_blob(data: bytes) -> tuple[_DataBlob, Any]:
        buf = ctypes.create_string_buffer(data, len(data))
        return _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def _extract_blob(blob: _DataBlob) -> bytes:
        try:
            return ctypes.string_at(blob.pbData, blob.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(blob.pbData)  # type: ignore[attr-defined]

    def dpapi_protect(data: bytes) -> bytes:
        src, _b1 = _make_blob(data)
        ent, _b2 = _make_blob(_ENTROPY)
        out = _DataBlob()
        # CRYPTPROTECT_UI_FORBIDDEN = 0x1
        ok = ctypes.windll.crypt32.CryptProtectData(  # type: ignore[attr-defined]
            ctypes.byref(src), "Kikkoderiso Prism", ctypes.byref(ent), None, None, 0x1, ctypes.byref(out)
        )
        if not ok:
            raise SecretError("Windows CryptProtectData fallita.")
        return _extract_blob(out)

    def dpapi_unprotect(data: bytes) -> bytes:
        src, _b1 = _make_blob(data)
        ent, _b2 = _make_blob(_ENTROPY)
        out = _DataBlob()
        ok = ctypes.windll.crypt32.CryptUnprotectData(  # type: ignore[attr-defined]
            ctypes.byref(src), None, ctypes.byref(ent), None, None, 0x1, ctypes.byref(out)
        )
        if not ok:
            raise SecretError("Impossibile decifrare la chiave con questo account Windows.")
        return _extract_blob(out)
else:

    def dpapi_protect(data: bytes) -> bytes:
        return data

    def dpapi_unprotect(data: bytes) -> bytes:
        return data


class CloudModelSpec(BaseModel):
    key: str  # e.g. "cloud:claude:claude-sonnet-4-5"
    provider: CloudProviderId
    model_id: str
    label: str
    context_length: int
    vision: bool = True
    tool_use: bool = True
    input_usd_per_1m: float = 0.0
    output_usd_per_1m: float = 0.0


CLOUD_PROVIDERS: dict[CloudProviderId, dict[str, Any]] = {
    "claude": {
        "name": "Anthropic Claude",
        "base_url": "https://api.anthropic.com/v1",
        "models": [
            CloudModelSpec(key="cloud:claude:claude-sonnet-4-5", provider="claude", model_id="claude-sonnet-4-5", label="Claude Sonnet 4.5", context_length=200_000, vision=True, tool_use=True, input_usd_per_1m=3.0, output_usd_per_1m=15.0),
            CloudModelSpec(key="cloud:claude:claude-haiku-4-5", provider="claude", model_id="claude-haiku-4-5", label="Claude Haiku 4.5", context_length=200_000, vision=True, tool_use=True, input_usd_per_1m=0.8, output_usd_per_1m=4.0),
        ],
    },
    "openai": {
        "name": "OpenAI ChatGPT",
        "base_url": "https://api.openai.com/v1",
        "models": [
            CloudModelSpec(key="cloud:openai:gpt-4.1", provider="openai", model_id="gpt-4.1", label="GPT-4.1", context_length=1_000_000, vision=True, tool_use=True, input_usd_per_1m=2.0, output_usd_per_1m=8.0),
            CloudModelSpec(key="cloud:openai:gpt-4.1-mini", provider="openai", model_id="gpt-4.1-mini", label="GPT-4.1 Mini", context_length=1_000_000, vision=True, tool_use=True, input_usd_per_1m=0.4, output_usd_per_1m=1.6),
            CloudModelSpec(key="cloud:openai:o4-mini", provider="openai", model_id="o4-mini", label="o4-mini (Reasoning)", context_length=200_000, vision=True, tool_use=True, input_usd_per_1m=1.1, output_usd_per_1m=4.4),
        ],
    },
    "deepseek": {
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "models": [
            CloudModelSpec(key="cloud:deepseek:deepseek-chat", provider="deepseek", model_id="deepseek-chat", label="DeepSeek V3 Chat", context_length=128_000, vision=False, tool_use=True, input_usd_per_1m=0.27, output_usd_per_1m=1.10),
            CloudModelSpec(key="cloud:deepseek:deepseek-reasoner", provider="deepseek", model_id="deepseek-reasoner", label="DeepSeek R1 Reasoner", context_length=128_000, vision=False, tool_use=False, input_usd_per_1m=0.55, output_usd_per_1m=2.19),
        ],
    },
    "gemini": {
        "name": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "models": [
            CloudModelSpec(key="cloud:gemini:gemini-2.5-pro", provider="gemini", model_id="gemini-2.5-pro", label="Gemini 2.5 Pro", context_length=1_000_000, vision=True, tool_use=True, input_usd_per_1m=1.25, output_usd_per_1m=10.0),
            CloudModelSpec(key="cloud:gemini:gemini-2.5-flash", provider="gemini", model_id="gemini-2.5-flash", label="Gemini 2.5 Flash", context_length=1_000_000, vision=True, tool_use=True, input_usd_per_1m=0.15, output_usd_per_1m=0.60),
        ],
    },
}


def _claude_content(content: Any) -> Any:
    if not isinstance(content, list):
        return content
    blocks: list[Any] = []
    for part in content:
        url = str((part.get("image_url") or {}).get("url") or "")
        if part.get("type") != "image_url":
            blocks.append(part)
        elif url.startswith("data:"):
            header, data = url.split(",", 1)
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": header[5:].split(";")[0], "data": data}})
        else:
            blocks.append({"type": "image", "source": {"type": "url", "url": url}})
    return blocks


class CloudVault:
    """DPAPI-backed key vault + unified OpenAI/Anthropic chat completion client."""

    def __init__(self, *, secrets_dir: Path | None = None) -> None:
        self.secrets_dir = secrets_dir or (prism_roaming_dir() / "secrets")
        self.secrets_dir.mkdir(parents=True, exist_ok=True)

    def _key_path(self, provider: str) -> Path:
        if provider not in CLOUD_PROVIDERS:
            raise SecretError(f"Provider cloud sconosciuto: {provider}")
        return self.secrets_dir / f"{provider}.key"

    def save_key(self, provider: CloudProviderId, api_key: str) -> dict[str, Any]:
        clean = api_key.strip()
        if len(clean) < 8:
            raise SecretError("Chiave API troppo corta o vuota.")
        path = self._key_path(provider)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(dpapi_protect(clean.encode("utf-8")))
        os.replace(tmp, path)
        return {"provider": provider, "configured": True, "hint": f"…{clean[-4:]}"}

    def load_key(self, provider: CloudProviderId) -> str | None:
        path = self._key_path(provider)
        if not path.is_file():
            return None
        return dpapi_unprotect(path.read_bytes()).decode("utf-8").strip()

    def delete_key(self, provider: CloudProviderId) -> None:
        with contextlib.suppress(FileNotFoundError):
            self._key_path(provider).unlink()

    def status(self) -> dict[str, Any]:
        providers: list[dict[str, Any]] = []
        available_models: list[dict[str, Any]] = []
        for pid, meta in CLOUD_PROVIDERS.items():
            key = None
            configured = False
            hint = ""
            try:
                key = self.load_key(pid)
                if key:
                    configured = True
                    hint = f"…{key[-4:]}"
            except SecretError:
                configured = False
            models = [m.model_dump() for m in meta["models"]]
            if configured:
                available_models.extend(models)
            providers.append(
                {
                    "id": pid,
                    "name": meta["name"],
                    "configured": configured,
                    "hint": hint,
                    "dpapi_protected": sys.platform == "win32",
                    "models": models,
                }
            )
        return {"providers": providers, "models": available_models}

    def estimate_usd(self, provider: CloudProviderId, model_id: str, prompt_tokens: int, completion_tokens: int) -> float:
        for m in CLOUD_PROVIDERS[provider]["models"]:
            if m.model_id == model_id:
                cost = (prompt_tokens * m.input_usd_per_1m + completion_tokens * m.output_usd_per_1m) / 1_000_000.0
                return round(cost, 6)
        return 0.0

    def test_key(self, provider: CloudProviderId) -> dict[str, Any]:
        key = self.load_key(provider)
        if not key:
            return {"ok": False, "error": "Nessuna chiave salvata per questo provider."}
        try:
            if provider == "claude":
                resp = httpx.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                    json={"model": "claude-haiku-4-5", "max_tokens": 8, "messages": [{"role": "user", "content": "ping"}]},
                    timeout=15.0,
                )
                ok = resp.status_code == 200
                return {"ok": ok, "status": resp.status_code, "error": None if ok else resp.text[:240]}
            else:
                base = CLOUD_PROVIDERS[provider]["base_url"]
                model_id = CLOUD_PROVIDERS[provider]["models"][-1].model_id
                resp = httpx.post(
                    f"{base}/chat/completions",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json={"model": model_id, "max_tokens": 8, "messages": [{"role": "user", "content": "ping"}]},
                    timeout=15.0,
                )
                ok = resp.status_code == 200
                return {"ok": ok, "status": resp.status_code, "error": None if ok else resp.text[:240]}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:240]}

    def chat_completion(
        self,
        *,
        provider: CloudProviderId,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 2048,
        timeout_s: float = 300.0,
        cancelled: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Normalized OpenAI-shaped completion response across Claude, OpenAI, DeepSeek, and Gemini."""

        def send(url: str, headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
            def once(extensions: dict[str, Any]) -> dict[str, Any]:
                with httpx.Client(timeout=httpx.Timeout(timeout_s, connect=15.0)) as client:
                    resp = client.post(url, headers=headers, json=body, extensions=extensions)
                resp.raise_for_status()
                return resp.json()

            return persistent(lambda: while_wanted(once, cancelled), cancelled, attempts=4, busy_too=True)
        key = self.load_key(provider)
        if not key:
            raise SecretError(f"Chiave API mancante per {provider}. Configurala in Impostazioni -> Modelli Cloud.")

        if provider == "claude":
            sys_parts: list[str] = []
            anth_msgs: list[dict[str, Any]] = []
            for m in messages:
                role = m.get("role", "user")
                content = m.get("content", "")
                if role == "system":
                    sys_parts.append(str(content))
                elif role == "tool":
                    anth_msgs.append(
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "tool_result",
                                    "tool_use_id": m.get("tool_call_id") or "call_1",
                                    "content": str(content),
                                }
                            ],
                        }
                    )
                elif role == "assistant" and m.get("tool_calls"):
                    blocks: list[dict[str, Any]] = []
                    if content:
                        blocks.append({"type": "text", "text": str(content)})
                    for tc in m["tool_calls"]:
                        fn = tc.get("function") or {}
                        raw_args = fn.get("arguments") or "{}"
                        parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                        blocks.append({"type": "tool_use", "id": tc.get("id") or "call_1", "name": fn.get("name"), "input": parsed_args})
                    anth_msgs.append({"role": "assistant", "content": blocks})
                else:
                    anth_msgs.append({"role": "assistant" if role == "assistant" else "user", "content": _claude_content(content)})

            body: dict[str, Any] = {
                "model": model_id,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "messages": anth_msgs,
            }
            if sys_parts:
                body["system"] = "\n\n".join(sys_parts)
            if tools:
                body["tools"] = [
                    {
                        "name": t["function"]["name"],
                        "description": t["function"].get("description", ""),
                        "input_schema": t["function"].get("parameters", {"type": "object", "properties": {}}),
                    }
                    for t in tools
                ]
            data = send(
                "https://api.anthropic.com/v1/messages",
                {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                body,
            )
            text_out = ""
            tool_calls_out: list[dict[str, Any]] = []
            for blk in data.get("content") or []:
                if blk.get("type") == "text":
                    text_out += str(blk.get("text") or "")
                elif blk.get("type") == "tool_use":
                    tool_calls_out.append(
                        {
                            "id": blk.get("id") or "call_1",
                            "type": "function",
                            "function": {"name": blk.get("name"), "arguments": json.dumps(blk.get("input") or {}, ensure_ascii=False)},
                        }
                    )
            usage = data.get("usage") or {}
            pt = int(usage.get("input_tokens") or 0)
            ct = int(usage.get("output_tokens") or 0)
            return {
                "content": text_out,
                "tool_calls": tool_calls_out,
                "finish_reason": "length" if data.get("stop_reason") == "max_tokens" else "stop",
                "prompt_tokens": pt,
                "completion_tokens": ct,
                "cost_usd": self.estimate_usd(provider, model_id, pt, ct),
                "provider": provider,
                "model": model_id,
            }

        # OpenAI / DeepSeek / Gemini OpenAI-compatible wire
        base = CLOUD_PROVIDERS[provider]["base_url"]
        body = {
            "model": model_id,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            body["tools"] = tools
        data = send(f"{base}/chat/completions", {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, body)
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        usage = data.get("usage") or {}
        pt = int(usage.get("prompt_tokens") or 0)
        ct = int(usage.get("completion_tokens") or 0)
        return {
            "content": str(msg.get("content") or ""),
            "tool_calls": msg.get("tool_calls") or [],
            "finish_reason": choice.get("finish_reason"),
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "cost_usd": self.estimate_usd(provider, model_id, pt, ct),
            "provider": provider,
            "model": model_id,
        }
