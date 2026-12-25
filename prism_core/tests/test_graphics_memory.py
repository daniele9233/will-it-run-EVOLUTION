"""Windows reports at most 4 GB for any card: bigger AMD and Intel cards must show the memory they really have."""

from __future__ import annotations

from prism_core import hardware

GIB = 1024**3


def detected(monkeypatch, card: dict) -> hardware.HardwareProfile:
    monkeypatch.setattr(hardware, "probe_nvidia_smi", lambda *a, **k: [])
    monkeypatch.setattr(hardware, "_probe_windows_cim", lambda *a, **k: {"gpus": card})
    return hardware.HardwareService().detect(force=True)


def test_a_16_gb_amd_card_counts_as_16_gb(monkeypatch):
    found = detected(monkeypatch, {"Name": "AMD Radeon RX 7800 XT", "AdapterRAM": 4293918720, "MemorySize": 16 * GIB, "DriverVersion": "32.0"})
    assert found.gpus[0].vram_total_mb == 16 * 1024 and found.budget.total_vram_gb == 16
    assert found.budget.usable_vram_gb > 14


def test_a_card_without_the_exact_size_keeps_the_one_windows_gives(monkeypatch):
    found = detected(monkeypatch, {"Name": "AMD Radeon RX 550", "AdapterRAM": 2 * GIB, "MemorySize": None, "DriverVersion": "31.0"})
    assert found.gpus[0].vram_total_mb == 2 * 1024
