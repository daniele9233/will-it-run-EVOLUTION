import io
import json
import zipfile
from contextlib import contextmanager

import httpx
import pytest

from prism_core import workspace_skills
from prism_core.agent import AgentOrchestrator, _Progress
from prism_core.agent_stream import completion_error, read_completion
from prism_core.cloud import CloudVault
from prism_core.tools import ApprovalManager


def test_import_matches_browser_skill_and_preserves_markdown_references(tmp_path, monkeypatch):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("source/skills/web-game-playtest/SKILL.md", "---\nname: web-game-playtest\n---\nTest the controls.")
        archive.writestr("source/skills/web-game-playtest/references/plans.md", "Example plan.")
        archive.writestr("source/skills/web-game-playtest/scripts/runner.py", "raise RuntimeError('not run')")
        archive.writestr("source/../../SKILL.md", "Out of bounds.")
    monkeypatch.setattr(workspace_skills, "_read_archive", lambda *_: (buffer.getvalue(), "a" * 40))
    result = workspace_skills.import_github_skills(tmp_path, "https://github.com/example/game-skills.git")
    assert result["count"] == 1
    result = workspace_skills.discover_workspace_skills(tmp_path, "Crea un gioco giocabile sul browser")
    assert "- web-game-playtest" in result["prompt_block"] and "Test the controls." in workspace_skills.read_guide(tmp_path, "web-game-playtest")
    assert list(tmp_path.rglob("plans.md"))
    assert not list(tmp_path.rglob("runner.py"))
    assert workspace_skills.import_github_skills(tmp_path, "https://github.com/example/game-skills")["count"] == 1
    with pytest.raises(ValueError):
        workspace_skills.import_github_skills(tmp_path, "https://github.com.example/game/skills")


def test_agent_stream_reports_native_speed_and_reassembles_file_tool():
    response = httpx.Response(200, headers={"content-type": "text/event-stream"}, text=(
        'data: {"choices":[{"delta":{"content":"Working"}}]}\n\n'
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1",'
        '"function":{"name":"write_file","arguments":"{\\"path\\":\\"index.html\\","}}]}}]}\n\n'
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,'
        '"function":{"arguments":"\\"content\\":\\"hello\\"}"}}]}}],'
        '"usage":{"completion_tokens":9},"timings":{"predicted_per_second":75.5}}\n\n'
        'data: [DONE]\n\n'
    ))
    updates = []
    result = read_completion(response, updates.append, lambda: False)
    completion = result["choices"][0]["message"]
    assert completion["content"] == "Working"
    assert completion["tool_calls"][0]["function"]["arguments"] == '{"path":"index.html","content":"hello"}'
    assert updates[-1]["decode"] == 75.5
    assert updates[-1]["tokens"] == 9


def test_agent_streams_text_tool_fallback_after_http_400(tmp_path, monkeypatch):
    requests = []
    rejected = httpx.Response(400, json={"error": {"message": "tool format unsupported"}})
    accepted = httpx.Response(200, headers={"content-type": "text/event-stream"}, text=(
        'data: {"choices":[{"delta":{"content":"Creato"}}],'
        '"usage":{"completion_tokens":9},"timings":{"predicted_per_second":79.5}}\n\n'
        'data: [DONE]\n\n'
    ))

    @contextmanager
    def stream(_method, _url, *, json, **_kwargs):
        requests.append(json)
        yield rejected if "tools" in json else accepted

    monkeypatch.setattr(httpx.Client, "stream", lambda _self, *args, **kwargs: stream(*args, **kwargs))
    monkeypatch.setattr(httpx, "post", lambda *_args, **_kwargs: rejected)
    assert completion_error(rejected).endswith("tool format unsupported")

    model = {"endpoint": "http://127.0.0.1:1", "native_timings": True, "_progress": _Progress()}
    orchestrator = AgentOrchestrator(approvals=ApprovalManager(), cloud_vault=CloudVault(secrets_dir=tmp_path / "secrets"))
    tools = [{"type": "function", "function": {"name": "write_file"}}]
    messages = [
        {"role": "system", "content": "Static prompt"},
        {"role": "user", "content": "Create a file"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "write_file", "arguments": json.dumps({"path": "index.html"})}},
        ]},
        {"role": "tool", "name": "write_file", "content": "Created index.html"},
        {"role": "tool", "name": "read_file", "content": "Verified index.html"},
    ]
    reply = orchestrator._call_llm(model, messages, tools)
    assert reply["content"] == "Creato"
    assert reply["decode_tps"] == 79.5
    assert len(requests) == 2
    fallback = requests[-1]["messages"]
    assert [message["role"] for message in fallback] == ["system", "user", "assistant", "user"]
    assert fallback[0]["content"].startswith("Static prompt")
    assert "Created index.html" in fallback[-1]["content"]
    assert "Verified index.html" in fallback[-1]["content"]
    assert messages[-1]["role"] == "tool"
    assert requests[-1]["timings_per_token"] is True
    orchestrator._call_llm(model, messages, tools)
    assert len(requests) == 3 and "tools" not in requests[-1]
