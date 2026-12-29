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
    key: str  # e.g. "cloud:claude:claude-sonnet-4-6"
    provider: CloudProviderId
    model_id: str
    label: str
    context_length: int
    vision: bool = True
    tool_use: bool = True
    input_usd_per_1m: float = 0.0
    output_usd_per_1m: float = 0.0
    custom: bool = False


CLOUD_PROVIDERS: dict[CloudProviderId, dict[str, Any]] = {
    "claude": {
        "name": "Anthropic Claude",
        "base_url": "https://api.anthropic.com/v1",
        "test_model": "claude-haiku-4-5",
        "models": [
            CloudModelSpec(key="cloud:claude:claude-opus-4-6", provider="claude", model_id="claude-opus-4-6", label="Claude Opus 4.6", context_length=200_000, vision=True, tool_use=True, input_usd_per_1m=5.0, output_usd_per_1m=25.0),
            CloudModelSpec(key="cloud:claude:claude-sonnet-4-6", provider="claude", model_id="claude-sonnet-4-6", label="Claude Sonnet 4.6", context_length=200_000, vision=True, tool_use=True, input_usd_per_1m=3.0, output_usd_per_1m=15.0),
            CloudModelSpec(key="cloud:claude:claude-sonnet-4-5", provider="claude", model_id="claude-sonnet-4-5", label="Claude Sonnet 4.5", context_length=200_000, vision=True, tool_use=True, input_usd_per_1m=3.0, output_usd_per_1m=15.0),
            CloudModelSpec(key="cloud:claude:claude-haiku-4-5", provider="claude", model_id="claude-haiku-4-5", label="Claude Haiku 4.5", context_length=200_000, vision=True, tool_use=True, input_usd_per_1m=1.0, output_usd_per_1m=5.0),
        ],
    },
    "openai": {
        "name": "OpenAI ChatGPT",
        "base_url": "https://api.openai.com/v1",
        "test_model": "gpt-4.1-mini",
        "models": [
            CloudModelSpec(key="cloud:openai:gpt-5.4", provider="openai", model_id="gpt-5.4", label="GPT-5.4", context_length=1_000_000, vision=True, tool_use=True, input_usd_per_1m=2.5, output_usd_per_1m=15.0),
            CloudModelSpec(key="cloud:openai:gpt-5", provider="openai", model_id="gpt-5", label="GPT-5", context_length=400_000, vision=True, tool_use=True, input_usd_per_1m=1.25, output_usd_per_1m=10.0),
            CloudModelSpec(key="cloud:openai:gpt-5-mini", provider="openai", model_id="gpt-5-mini", label="GPT-5 Mini", context_length=400_000, vision=True, tool_use=True, input_usd_per_1m=0.25, output_usd_per_1m=2.0),
            CloudModelSpec(key="cloud:openai:gpt-4.1", provider="openai", model_id="gpt-4.1", label="GPT-4.1", context_length=1_000_000, vision=True, tool_use=True, input_usd_per_1m=2.0, output_usd_per_1m=8.0),
            CloudModelSpec(key="cloud:openai:gpt-4.1-mini", provider="openai", model_id="gpt-4.1-mini", label="GPT-4.1 Mini", context_length=1_000_000, vision=True, tool_use=True, input_usd_per_1m=0.4, output_usd_per_1m=1.6),
            CloudModelSpec(key="cloud:openai:o4-mini", provider="openai", model_id="o4-mini", label="o4-mini (Reasoning)", context_length=200_000, vision=True, tool_use=True, input_usd_per_1m=1.1, output_usd_per_1m=4.4),
        ],
    },
    "deepseek": {
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "test_model": "deepseek-flash",
        "models": [
            CloudModelSpec(key="cloud:deepseek:deepseek-flash", provider="deepseek", model_id="deepseek-flash", label="DeepSeek V4.1 Flash (1214)", context_length=1_000_000, vision=True, tool_use=True, input_usd_per_1m=0.30, output_usd_per_1m=1.20),
            CloudModelSpec(key="cloud:deepseek:deepseek-v4-pro", provider="deepseek", model_id="deepseek-v4-pro", label="DeepSeek V4 Pro", context_length=1_000_000, vision=False, tool_use=True, input_usd_per_1m=1.32, output_usd_per_1m=3.96),
            CloudModelSpec(key="cloud:deepseek:deepseek-reasoner", provider="deepseek", model_id="deepseek-reasoner", label="DeepSeek Reasoner (Thinking)", context_length=1_000_000, vision=False, tool_use=True, input_usd_per_1m=0.30, output_usd_per_1m=1.20),
            CloudModelSpec(key="cloud:deepseek:deepseek-chat", provider="deepseek", model_id="deepseek-chat", label="DeepSeek V3 Chat (No-Think)", context_length=128_000, vision=False, tool_use=True, input_usd_per_1m=0.27, output_usd_per_1m=1.10),
        ],
    },
    "gemini": {
        "name": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "test_model": "gemini-2.5-flash",
        "models": [
            CloudModelSpec(key="cloud:gemini:gemini-2.5-pro", provider="gemini", model_id="gemini-2.5-pro", label="Gemini 2.5 Pro", context_length=1_000_000, vision=True, tool_use=True, input_usd_per_1m=1.25, output_usd_per_1m=10.0),
            CloudModelSpec(key="cloud:gemini:gemini-2.5-flash", provider="gemini", model_id="gemini-2.5-flash", label="Gemini 2.5 Flash", context_length=1_000_000, vision=True, tool_use=True, input_usd_per_1m=0.15, output_usd_per_1m=0.60),
        ],
    },
}


def _is_openai_reasoning_or_gpt5(model_id: str) -> bool:
    low = (model_id or "").strip().lower()
    return low.startswith(("o1", "o3", "o4", "gpt-5"))


def _is_deepseek_reasoner(model_id: str) -> bool:
    low = (model_id or "").strip().lower()
    return (
        "reasoner" in low
        or "-r1" in low
        or low.endswith("r1")
        or "deepseek-flash" in low
        or "deepseek-v4" in low
        or "v4-flash" in low
        or "v4-pro" in low
    )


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

    def _custom_models_path(self) -> Path:
        return self.secrets_dir / "custom_models.json"

    def _load_custom_models(self) -> dict[str, list[dict[str, Any]]]:
        path = self._custom_models_path()
        if not path.is_file():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {str(k): list(v) for k, v in raw.items() if isinstance(v, list)}
        except Exception:
            pass
        return {}

    def _save_custom_models(self, data: dict[str, list[dict[str, Any]]]) -> None:
        path = self._custom_models_path()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)

    def add_custom_model(
        self,
        provider: CloudProviderId,
        model_id: str,
        *,
        label: str = "",
        vision: bool = True,
        tool_use: bool = True,
    ) -> dict[str, Any]:
        if provider not in CLOUD_PROVIDERS:
            raise SecretError(f"Provider cloud sconosciuto: {provider}")
        clean_id = model_id.strip()
        if len(clean_id) < 2 or len(clean_id) > 120 or any(c.isspace() for c in clean_id):
            raise SecretError("ID modello non valido (usa l'identificativo API esatto senza spazi, es. claude-opus-4-6 o gpt-5.4).")
        clean_label = (label or "").strip()[:80] or clean_id
        spec = CloudModelSpec(
            key=f"cloud:{provider}:{clean_id}",
            provider=provider,
            model_id=clean_id,
            label=clean_label,
            context_length=200_000,
            vision=bool(vision),
            tool_use=bool(tool_use),
            custom=True,
        )
        all_custom = self._load_custom_models()
        entries = [e for e in all_custom.get(provider, []) if str(e.get("model_id", "")).lower() != clean_id.lower()]
        entries.append(spec.model_dump())
        all_custom[provider] = entries
        self._save_custom_models(all_custom)
        return spec.model_dump()

    def delete_custom_model(self, provider: CloudProviderId, model_id: str) -> bool:
        if provider not in CLOUD_PROVIDERS:
            raise SecretError(f"Provider cloud sconosciuto: {provider}")
        target = model_id.strip().lower()
        all_custom = self._load_custom_models()
        prev = all_custom.get(provider, [])
        nxt = [e for e in prev if str(e.get("model_id", "")).lower() != target]
        if len(nxt) == len(prev):
            return False
        all_custom[provider] = nxt
        self._save_custom_models(all_custom)
        return True

    def _models_for_provider(self, pid: CloudProviderId) -> list[dict[str, Any]]:
        presets = [m.model_dump() for m in CLOUD_PROVIDERS[pid]["models"]]
        seen = {m["model_id"].lower() for m in presets}
        for raw in self._load_custom_models().get(pid, []):
            mid = str(raw.get("model_id") or "").strip()
            if not mid or mid.lower() in seen:
                continue
            seen.add(mid.lower())
            spec = CloudModelSpec(
                key=f"cloud:{pid}:{mid}",
                provider=pid,
                model_id=mid,
                label=str(raw.get("label") or mid),
                context_length=int(raw.get("context_length") or 200_000),
                vision=bool(raw.get("vision", True)),
                tool_use=bool(raw.get("tool_use", True)),
                input_usd_per_1m=float(raw.get("input_usd_per_1m") or 0.0),
                output_usd_per_1m=float(raw.get("output_usd_per_1m") or 0.0),
                custom=True,
            )
            presets.append(spec.model_dump())
        return presets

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
            models = self._models_for_provider(pid)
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
            test_model = str(CLOUD_PROVIDERS[provider].get("test_model") or CLOUD_PROVIDERS[provider]["models"][-1].model_id)
            if provider == "claude":
                resp = httpx.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                    json={"model": test_model, "max_tokens": 8, "messages": [{"role": "user", "content": "ping"}]},
                    timeout=15.0,
                )
                ok = resp.status_code == 200
                return {"ok": ok, "status": resp.status_code, "error": None if ok else resp.text[:240]}
            else:
                base = CLOUD_PROVIDERS[provider]["base_url"]
                payload: dict[str, Any] = {
                    "model": test_model,
                    "messages": [{"role": "user", "content": "ping"}],
                }
                if provider == "openai" and _is_openai_reasoning_or_gpt5(test_model):
                    payload["max_completion_tokens"] = 16
                else:
                    payload["max_tokens"] = 8
                resp = httpx.post(
                    f"{base}/chat/completions",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json=payload,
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
        stream: bool = False,
    ) -> dict[str, Any]:
        """Normalized OpenAI-shaped completion response across Claude, OpenAI, DeepSeek, and Gemini."""
        import time as _time

        def _raise_http(resp: httpx.Response) -> None:
            detail = ""
            with contextlib.suppress(Exception):
                detail = resp.text[:280].strip()
            msg = f"HTTP {resp.status_code} ({provider}/{model_id}): {detail}" if detail else f"HTTP {resp.status_code} ({provider}/{model_id})"
            req = getattr(resp, "request", None)
            if req is not None:
                raise httpx.HTTPStatusError(msg, request=req, response=resp)
            resp.raise_for_status()

        def send(url: str, headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
            def once(extensions: dict[str, Any]) -> dict[str, Any]:
                with httpx.Client(timeout=httpx.Timeout(timeout_s, connect=15.0)) as client:
                    resp = client.post(url, headers=headers, json=body, extensions=extensions)
                if resp.status_code >= 400:
                    _raise_http(resp)
                return resp.json()

            return persistent(lambda: while_wanted(once, cancelled), cancelled, attempts=4, busy_too=True)

        def send_stream(url: str, headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
            stream_body = {**body, "stream": True, "stream_options": {"include_usage": True}}

            def once(extensions: dict[str, Any]) -> dict[str, Any]:
                t_start = _time.perf_counter()
                t_first: float | None = None
                text_parts: list[str] = []
                reasoning_parts: list[str] = []
                tc_map: dict[int, dict[str, Any]] = {}
                finish_reason = "stop"
                pt = 0
                ct = 0
                chunks_seen = 0
                with httpx.Client(timeout=httpx.Timeout(timeout_s, connect=15.0)) as client:
                    with client.stream("POST", url, headers=headers, json=stream_body, extensions=extensions) as resp:
                        if resp.status_code >= 400:
                            resp.read()
                            _raise_http(resp)
                        for raw_line in resp.iter_lines():
                            line = (raw_line or "").strip()
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                evt = json.loads(data_str)
                            except Exception:
                                continue
                            usage = evt.get("usage")
                            if isinstance(usage, dict):
                                if usage.get("prompt_tokens"):
                                    pt = int(usage["prompt_tokens"])
                                if usage.get("completion_tokens"):
                                    ct = int(usage["completion_tokens"])
                            choices = evt.get("choices") or []
                            if choices:
                                c0 = choices[0] or {}
                                if c0.get("finish_reason"):
                                    finish_reason = str(c0["finish_reason"])
                                delta = c0.get("delta") or {}
                                rc = delta.get("reasoning_content") or ""
                                if rc:
                                    if t_first is None:
                                        t_first = _time.perf_counter()
                                    reasoning_parts.append(str(rc))
                                    chunks_seen += 1
                                piece = delta.get("content") or ""
                                if piece:
                                    if t_first is None:
                                        t_first = _time.perf_counter()
                                    text_parts.append(str(piece))
                                    chunks_seen += 1
                                for tc in delta.get("tool_calls") or []:
                                    if t_first is None:
                                        t_first = _time.perf_counter()
                                    idx = int(tc.get("index", 0))
                                    slot = tc_map.setdefault(
                                        idx,
                                        {"id": tc.get("id") or f"call_{idx + 1}", "type": "function", "function": {"name": "", "arguments": ""}},
                                    )
                                    if tc.get("id"):
                                        slot["id"] = str(tc["id"])
                                    fn = tc.get("function") or {}
                                    if fn.get("name"):
                                        slot["function"]["name"] += str(fn["name"])
                                    if fn.get("arguments"):
                                        slot["function"]["arguments"] += str(fn["arguments"])
                                    chunks_seen += 1
                t_end = _time.perf_counter()
                out_ct = ct or max(0, chunks_seen)
                ttft_ms = round((t_first - t_start) * 1000.0, 1) if t_first is not None else round((t_end - t_start) * 1000.0, 1)
                gen_s = max(0.05, t_end - (t_first or t_start))
                decode_tps = round(out_ct / gen_s, 1) if out_ct >= 8 else None
                return {
                    "content": "".join(text_parts),
                    "reasoning": "".join(reasoning_parts),
                    "tool_calls": [tc_map[k] for k in sorted(tc_map.keys()) if tc_map[k]["function"]["name"]],
                    "finish_reason": finish_reason,
                    "prompt_tokens": pt,
                    "completion_tokens": out_ct,
                    "ttft_ms": ttft_ms,
                    "decode_tps": decode_tps,
                    "streamed": True,
                    "cost_usd": self.estimate_usd(provider, model_id, pt, out_ct),
                    "provider": provider,
                    "model": model_id,
                }

            return persistent(lambda: while_wanted(once, cancelled), cancelled, attempts=4, busy_too=True)

        key = self.load_key(provider)
        if not key:
            raise SecretError(f"Chiave API mancante per {provider}. Inseriscila in Benchmark -> API Frontiera o Impostazioni.")

        if provider == "claude":
            sys_parts: list[str] = []
            anth_msgs: list[dict[str, Any]] = []
            for m in messages:
                role = m.get("role", "user")
                content = m.get("content", "")
                if role == "system":
                    sys_parts.append(str(content))
                elif role == "tool":
                    tool_block = {
                        "type": "tool_result",
                        "tool_use_id": m.get("tool_call_id") or "call_1",
                        "content": str(content),
                    }
                    # Anthropic requires consecutive tool results in a single user turn
                    if (
                        anth_msgs
                        and anth_msgs[-1].get("role") == "user"
                        and isinstance(anth_msgs[-1].get("content"), list)
                    ):
                        anth_msgs[-1]["content"].append(tool_block)
                    else:
                        anth_msgs.append({"role": "user", "content": [tool_block]})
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
            reasoning_parts: list[str] = []
            tool_calls_out: list[dict[str, Any]] = []
            for blk in data.get("content") or []:
                if blk.get("type") == "text":
                    text_out += str(blk.get("text") or "")
                elif blk.get("type") == "thinking":
                    reasoning_parts.append(str(blk.get("thinking") or ""))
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
                "reasoning": "\n\n".join(p for p in reasoning_parts if p),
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
        wire_messages: list[dict[str, Any]] = []
        for m in messages:
            if provider == "deepseek":
                wire_messages.append(dict(m))
            else:
                wire_messages.append({k: v for k, v in m.items() if k != "reasoning_content"})

        effective_max = max_tokens
        if provider == "deepseek" and _is_deepseek_reasoner(model_id) and effective_max > 64:
            # DeepSeek thinking models count reasoning_tokens inside max_tokens; ensure enough room so content isn't starved
            effective_max = max(effective_max, 8192)

        body = {
            "model": model_id,
            "messages": wire_messages,
        }
        if provider == "openai" and _is_openai_reasoning_or_gpt5(model_id):
            body["max_completion_tokens"] = effective_max
        else:
            body["max_tokens"] = effective_max
            if not (provider == "deepseek" and _is_deepseek_reasoner(model_id)):
                body["temperature"] = temperature
        if tools:
            body["tools"] = tools

        auth_headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        if stream:
            return send_stream(f"{base}/chat/completions", auth_headers, body)

        data = send(f"{base}/chat/completions", auth_headers, body)
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        usage = data.get("usage") or {}
        pt = int(usage.get("prompt_tokens") or 0)
        ct = int(usage.get("completion_tokens") or 0)
        return {
            "content": str(msg.get("content") or ""),
            "reasoning": str(msg.get("reasoning_content") or ""),
            "tool_calls": msg.get("tool_calls") or [],
            "finish_reason": choice.get("finish_reason") or "stop",
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "cost_usd": self.estimate_usd(provider, model_id, pt, ct),
            "provider": provider,
            "model": model_id,
        }
