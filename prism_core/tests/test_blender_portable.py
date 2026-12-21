"""Tests for portable, zero-setup Blender MCP discovery and embedded bridge script."""

from __future__ import annotations

from pathlib import Path

from prism_core import blender_headless


def test_embedded_mcp_bridge_script_is_valid_python_and_loopback(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(blender_headless, "prism_local_dir", lambda: tmp_path)
    bridge_path = blender_headless.ensure_mcp_bridge_script()
    assert bridge_path.is_file()
    source = bridge_path.read_text(encoding="utf-8")
    compile(source, str(bridge_path), "exec")
    assert "127.0.0.1" in source
    assert "bpy.app.timers" in source
    assert "D:\\" not in source


def test_find_blender_executable_respects_env_override(tmp_path: Path, monkeypatch) -> None:
    fake_exe = tmp_path / "blender.exe"
    fake_exe.write_bytes(b"MZ")
    monkeypatch.setenv("PRISM_BLENDER", str(fake_exe))
    found = blender_headless.find_blender_executable()
    assert found == fake_exe.resolve()
