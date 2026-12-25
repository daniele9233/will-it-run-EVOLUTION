"""Real Windows Hardware Detection, Live GPU/RAM Telemetry & Per-Process VRAM Spill Probe.

Zero dependency on LM Studio: combines `nvidia-smi`, a single fast Windows CIM/PowerShell
round-trip, native Win32 `GetDiskFreeSpaceExW` / `IsProcessorFeaturePresent`, and Windows
per-process `\\GPU Process Memory(*)\\Shared Usage` spill detection.
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Real memory bandwidth lookup table (GB/s) for accurate tok/s estimation.
_GPU_BANDWIDTH_GBPS: tuple[tuple[str, float], ...] = (
    ("rtx 5090", 1792.0),
    ("rtx 5080", 960.0),
    ("rtx 5070 ti", 896.0),
    ("rtx 5070", 672.0),
    ("rtx 4090", 1008.0),
    ("rtx 4080 super", 736.0),
    ("rtx 4080", 717.0),
    ("rtx 4070 ti super", 672.0),
    ("rtx 4070 ti", 504.0),
    ("rtx 4070 super", 504.0),
    ("rtx 4070", 504.0),
    ("rtx 4060 ti", 288.0),
    ("rtx 4060", 272.0),
    ("rtx 3090 ti", 1008.0),
    ("rtx 3090", 936.0),
    ("rtx 3080 ti", 912.0),
    ("rtx 3080", 760.0),
    ("rtx 3070 ti", 608.0),
    ("rtx 3070", 448.0),
    ("rtx 3060 ti", 448.0),
    ("rtx 3060", 360.0),
    ("rtx a6000", 768.0),
    ("rtx 6000 ada", 960.0),
    ("rx 7900 xtx", 960.0),
    ("rx 7900 xt", 800.0),
    ("rx 9070 xt", 640.0),
    ("rx 7800 xt", 624.0),
    ("arc b580", 456.0),
    ("arc a770", 512.0),
)

_CPU_FEATURES: dict[str, int] = {
    "avx": 39,
    "avx2": 40,
    "avx512": 41,
}

_MODEL_PROCESS_MARKS = (
    "llama-server",
    "llama",
    "qwen4_fast",
    "qwen4-fast",
    "strata",
    "ollama",
    "vllm",
)


class CpuInfo(BaseModel):
    name: str = "Unknown CPU"
    cores: int = 0
    threads: int = 0
    max_mhz: int = 0
    avx2: bool | None = None
    avx512: bool | None = None


class RamInfo(BaseModel):
    total_gb: float = 0.0
    available_gb: float = 0.0
    used_gb: float = 0.0
    speed_mhz: int | None = None
    ddr_type: str = "DDR"
    bandwidth_gbps: float = 48.0


class GpuInfo(BaseModel):
    index: int = 0
    name: str = "Unknown GPU"
    vendor: str = "unknown"
    backend: str = "cpu"
    vram_total_mb: float = 0.0
    vram_used_mb: float = 0.0
    vram_free_mb: float = 0.0
    driver: str | None = None
    cuda_version: str | None = None
    temperature_c: float | None = None
    power_w: float | None = None
    power_limit_w: float | None = None
    utilization_pct: float | None = None
    bandwidth_gbps: float = 320.0
    is_integrated: bool = False


class DriveInfo(BaseModel):
    mount: str
    label: str = ""
    total_gb: float = 0.0
    free_gb: float = 0.0
    media_type: str = "SSD"


class ResourceBudget(BaseModel):
    usable_vram_gb: float = 0.0
    usable_ram_gb: float = 0.0
    total_vram_gb: float = 0.0
    total_ram_gb: float = 0.0
    windows_vram_reserve_gb: float = 1.15
    windows_ram_reserve_gb: float = 6.0
    primary_gpu_name: str | None = None
    primary_gpu_bw_gbps: float = 0.0
    ram_bw_gbps: float = 48.0
    summary: str = ""


class HardwareProfile(BaseModel):
    os_name: str = ""
    os_version: str = ""
    cpu: CpuInfo = Field(default_factory=CpuInfo)
    ram: RamInfo = Field(default_factory=RamInfo)
    gpus: list[GpuInfo] = Field(default_factory=list)
    drives: list[DriveInfo] = Field(default_factory=list)
    budget: ResourceBudget = Field(default_factory=ResourceBudget)
    detected_at: float = 0.0


class LiveTelemetry(BaseModel):
    timestamp: float = 0.0
    gpu_name: str | None = None
    vram_total_mb: float = 0.0
    vram_used_mb: float = 0.0
    vram_free_mb: float = 0.0
    gpu_util_pct: float | None = None
    gpu_temp_c: float | None = None
    gpu_power_w: float | None = None
    ram_total_gb: float = 0.0
    ram_used_gb: float = 0.0
    ram_available_gb: float = 0.0
    cpu_load_pct: float | None = None
    nvme_free_gb: float | None = None
    nvme_mount: str | None = None
    spill_mib: float | None = None


def estimate_gpu_bandwidth(name: str) -> float:
    low = name.lower()
    for needle, bw in _GPU_BANDWIDTH_GBPS:
        if needle in low:
            return bw * (0.72 if "laptop" in low or "mobile" in low else 1.0)
    if "rtx" in low:
        return 448.0
    if "radeon rx" in low:
        return 384.0
    return 180.0


def vendor_from_name(name: str) -> tuple[str, str, bool]:
    low = name.lower()
    if "nvidia" in low or "geforce" in low or "quadro" in low or "rtx" in low:
        return "nvidia", "cuda", False
    if "amd" in low or "radeon" in low:
        igpu = "graphics" in low and "rx " not in low
        return "amd", "vulkan", igpu
    if "intel" in low:
        igpu = "arc" not in low
        return "intel", "vulkan", igpu
    return "unknown", "cpu", True


def cpu_instruction_features() -> dict[str, bool | None]:
    if sys.platform != "win32":
        return {k: None for k in _CPU_FEATURES}
    try:
        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        return {k: bool(k32.IsProcessorFeaturePresent(fid)) for k, fid in _CPU_FEATURES.items()}
    except Exception:
        return {k: None for k in _CPU_FEATURES}


def free_bytes_for_path(path: str | Path) -> int | None:
    """Instant Win32 free-bytes query on the drive holding `path`."""
    target = str(Path(path).resolve())
    if sys.platform == "win32":
        free = ctypes.c_ulonglong(0)
        try:
            ok = ctypes.windll.kernel32.GetDiskFreeSpaceExW(  # type: ignore[attr-defined]
                ctypes.c_wchar_p(target), ctypes.byref(free), None, None
            )
            return int(free.value) if ok else None
        except Exception:
            pass
    try:
        st = os.statvfs(target)  # type: ignore[attr-defined]
        return int(st.f_bavail * st.f_frsize)
    except Exception:
        return None


def _parse_float(val: str) -> float | None:
    cleaned = re.sub(r"[^0-9.\-]", "", (val or "").strip())
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def probe_nvidia_smi(timeout: float = 4.0) -> list[GpuInfo]:
    """Query `nvidia-smi` for exact NVIDIA GPU stats, driver, temp, power, and VRAM."""
    query = (
        "index,name,memory.total,memory.used,memory.free,"
        "driver_version,temperature.gpu,power.draw,power.limit,utilization.gpu"
    )
    try:
        proc = subprocess.run(
            ["nvidia-smi", f"--query-gpu={query}", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0 or not proc.stdout.strip():
        return []

    cuda_ver: str | None = None
    try:
        hdr = subprocess.run(
            ["nvidia-smi"],
            capture_output=True,
            text=True,
            timeout=2.5,
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        m = re.search(r"CUDA Version:\s*([0-9]+\.[0-9]+)", hdr.stdout or "")
        if m:
            cuda_ver = m.group(1)
    except Exception:
        pass

    gpus: list[GpuInfo] = []
    for line in proc.stdout.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 10:
            continue
        name = parts[1]
        v_tot = _parse_float(parts[2]) or 0.0
        v_used = _parse_float(parts[3]) or 0.0
        v_free = _parse_float(parts[4]) or max(0.0, v_tot - v_used)
        gpus.append(
            GpuInfo(
                index=int(_parse_float(parts[0]) or len(gpus)),
                name=name,
                vendor="nvidia",
                backend="cuda",
                vram_total_mb=round(v_tot, 1),
                vram_used_mb=round(v_used, 1),
                vram_free_mb=round(v_free, 1),
                driver=parts[5] or None,
                cuda_version=cuda_ver,
                temperature_c=_parse_float(parts[6]),
                power_w=_parse_float(parts[7]),
                power_limit_w=_parse_float(parts[8]),
                utilization_pct=_parse_float(parts[9]),
                bandwidth_gbps=estimate_gpu_bandwidth(name),
                is_integrated=False,
            )
        )
    return gpus


_WIN_CIM_SCRIPT = r"""
$os = Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, TotalVisibleMemorySize, FreePhysicalMemory
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1 Name, NumberOfCores, NumberOfLogicalProcessors, MaxClockSpeed, LoadPercentage
$mem = @(Get-CimInstance Win32_PhysicalMemory | Select-Object Speed, ConfiguredClockSpeed, SMBIOSMemoryType)
# AdapterRAM stops at 4 GB: the exact size is the one the driver writes in the registry.
$sizes = @{}
Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\0*' -ErrorAction SilentlyContinue | ForEach-Object {
  $size = $_.'HardwareInformation.qwMemorySize'
  if ($_.DriverDesc -and $size) { $sizes[$_.DriverDesc] = [int64]$size }
}
$gpus = @(Get-CimInstance Win32_VideoController | Select-Object Name, AdapterRAM, DriverVersion, @{ Name = 'MemorySize'; Expression = { $sizes[$_.Name] } })
$disks = @(Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | Select-Object DeviceID, VolumeName, Size, FreeSpace)
$media = @{}
try {
  Get-PhysicalDisk | ForEach-Object { $media[$_.FriendlyName] = $_.MediaType }
} catch {}
[PSCustomObject]@{
  os = $os
  cpu = $cpu
  mem = $mem
  gpus = $gpus
  disks = $disks
  has_nvme = ($media.Values -contains 'SSD' -or $media.Values -contains 'NVMe')
} | ConvertTo-Json -Depth 4 -Compress
"""


def _probe_windows_cim(timeout: float = 8.0) -> dict[str, Any]:
    if sys.platform != "win32":
        return {}
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _WIN_CIM_SCRIPT],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {}
        return json.loads(proc.stdout.strip())
    except Exception:
        return {}


def _fast_windows_ram() -> tuple[float, float, float]:
    """Sub-millisecond native Win32 GlobalMemoryStatusEx (total_gb, avail_gb, used_gb)."""
    if sys.platform != "win32":
        return 0.0, 0.0, 0.0

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    st = MEMORYSTATUSEX()
    st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    try:
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):  # type: ignore[attr-defined]
            tot = st.ullTotalPhys / (1024**3)
            avail = st.ullAvailPhys / (1024**3)
            return round(tot, 2), round(avail, 2), round(max(0.0, tot - avail), 2)
    except Exception:
        pass
    return 0.0, 0.0, 0.0


def compute_budget(profile: HardwareProfile) -> ResourceBudget:
    """Compute safely usable VRAM and RAM after Windows desktop + safety margin."""
    discrete = [g for g in profile.gpus if not g.is_integrated and g.vram_total_mb >= 2048]
    primary = max(discrete, key=lambda g: g.vram_total_mb) if discrete else (profile.gpus[0] if profile.gpus else None)

    total_vram_gb = round((primary.vram_total_mb / 1024.0), 2) if primary else 0.0
    # Reserve ~1.15 GB for Windows DWM + Prism WebView2 + safety margin on >=8GB cards
    vram_reserve = 1.15 if total_vram_gb >= 12.0 else (0.85 if total_vram_gb >= 6.0 else 0.45)
    usable_vram_gb = round(max(0.0, total_vram_gb - vram_reserve), 2) if primary and not primary.is_integrated else 0.0

    total_ram_gb = round(profile.ram.total_gb, 2)
    ram_reserve = min(8.0, max(4.0, round(total_ram_gb * 0.22, 1)))
    usable_ram_gb = round(max(0.0, total_ram_gb - ram_reserve), 2)

    if primary and usable_vram_gb > 0:
        summary = f"{primary.name} · {usable_vram_gb:.1f}/{total_vram_gb:.1f} GiB VRAM utilizzabili · {usable_ram_gb:.1f} GiB RAM"
    else:
        summary = f"CPU-only · {usable_ram_gb:.1f}/{total_ram_gb:.1f} GiB RAM utilizzabili"

    return ResourceBudget(
        usable_vram_gb=usable_vram_gb,
        usable_ram_gb=usable_ram_gb,
        total_vram_gb=total_vram_gb,
        total_ram_gb=total_ram_gb,
        windows_vram_reserve_gb=vram_reserve,
        windows_ram_reserve_gb=ram_reserve,
        primary_gpu_name=primary.name if primary else None,
        primary_gpu_bw_gbps=primary.bandwidth_gbps if primary else 0.0,
        ram_bw_gbps=profile.ram.bandwidth_gbps,
        summary=summary,
    )


_SPILL_SCRIPT = (
    r"$s=(Get-Counter '\GPU Process Memory(*)\Shared Usage' -ErrorAction SilentlyContinue).CounterSamples;"
    r"foreach($x in $s){ if($x.CookedValue -ge 1MB){ $m=[regex]::Match($x.InstanceName,'pid_(\d+)');"
    r" if($m.Success){ $pidv=[int]$m.Groups[1].Value; $p=Get-Process -Id $pidv -ErrorAction SilentlyContinue;"
    r" '{0}|{1}|{2}|{3}' -f [int64]$x.CookedValue,$pidv,$p.ProcessName,$p.Path } } }"
)


def parse_model_spill(output: str, *, target_pid: int | None = None) -> float:
    """Parse MiB of GPU Shared System RAM used by local LLM processes (or exact `target_pid`)."""
    total = 0
    for line in output.splitlines():
        parts = line.strip().split("|", 3)
        if len(parts) < 4 or not parts[0].isdigit() or not parts[1].isdigit():
            continue
        cooked = int(parts[0])
        pid = int(parts[1])
        who = f"{parts[2]} {parts[3]}".lower()
        if target_pid is not None:
            if pid == target_pid:
                total += cooked
        elif any(mark in who for mark in _MODEL_PROCESS_MARKS):
            total += cooked
    return round(total / (1024 * 1024), 1)


def probe_model_spill_mib(*, target_pid: int | None = None, timeout: float = 8.0) -> float | None:
    """Measure how many MiB of GPU memory a running model spilled into slow system RAM."""
    if sys.platform != "win32":
        return None
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _SPILL_SCRIPT],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        if proc.returncode != 0:
            return None
        return parse_model_spill(proc.stdout or "", target_pid=target_pid)
    except Exception:
        return None


class HardwareService:
    """Cached hardware detector + sub-second live GPU/RAM/NVMe telemetry."""

    def __init__(self, *, cache_ttl_s: float = 120.0) -> None:
        self._lock = threading.Lock()
        self._cache: HardwareProfile | None = None
        self._cache_ttl = cache_ttl_s

    def detect(self, *, force: bool = False) -> HardwareProfile:
        with self._lock:
            if not force and self._cache is not None and (time.time() - self._cache.detected_at) < self._cache_ttl:
                return self._cache

        cim = _probe_windows_cim()
        nv_gpus = probe_nvidia_smi()

        os_obj = cim.get("os") or {}
        os_name = str(os_obj.get("Caption") or platform.system()).strip()
        os_ver = str(os_obj.get("Version") or platform.release()).strip()

        feats = cpu_instruction_features()
        cpu_obj = cim.get("cpu") or {}
        cpu = CpuInfo(
            name=str(cpu_obj.get("Name") or platform.processor() or "CPU").strip(),
            cores=int(cpu_obj.get("NumberOfCores") or (os.cpu_count() or 4) // 2),
            threads=int(cpu_obj.get("NumberOfLogicalProcessors") or (os.cpu_count() or 8)),
            max_mhz=int(cpu_obj.get("MaxClockSpeed") or 0),
            avx2=feats.get("avx2"),
            avx512=feats.get("avx512"),
        )

        tot_ram, avail_ram, used_ram = _fast_windows_ram()
        if tot_ram <= 0 and os_obj.get("TotalVisibleMemorySize"):
            tot_ram = round(float(os_obj["TotalVisibleMemorySize"]) / (1024 * 1024), 2)
            avail_ram = round(float(os_obj.get("FreePhysicalMemory") or 0) / (1024 * 1024), 2)
            used_ram = round(max(0.0, tot_ram - avail_ram), 2)

        mem_list = cim.get("mem") or []
        if isinstance(mem_list, dict):
            mem_list = [mem_list]
        speeds = [int(m.get("ConfiguredClockSpeed") or m.get("Speed") or 0) for m in mem_list if isinstance(m, dict)]
        max_spd = max(speeds) if speeds else None
        ddr_type = "DDR5" if (max_spd and max_spd >= 4200) else ("DDR4" if (max_spd and max_spd >= 2100) else "DDR")
        channels = min(4, max(2, len(mem_list))) if mem_list else 2
        ddr_bw = round((max_spd or 3600) * 8 * channels / 1000.0 * 0.78, 1)
        ram = RamInfo(
            total_gb=tot_ram,
            available_gb=avail_ram,
            used_gb=used_ram,
            speed_mhz=max_spd,
            ddr_type=ddr_type,
            bandwidth_gbps=ddr_bw,
        )

        # Merge nvidia-smi (ground truth for NVIDIA) with WMI GPUs (AMD/Intel)
        gpus = list(nv_gpus)
        nv_names = {g.name.lower() for g in gpus}
        cim_gpus = cim.get("gpus") or []
        if isinstance(cim_gpus, dict):
            cim_gpus = [cim_gpus]
        for cg in cim_gpus:
            if not isinstance(cg, dict):
                continue
            cname = str(cg.get("Name") or "").strip()
            if not cname or any(cname.lower() in n or n in cname.lower() for n in nv_names):
                continue
            vendor, backend, is_igpu = vendor_from_name(cname)
            if vendor == "nvidia" and gpus:
                continue
            vram_mb = round(float(cg.get("MemorySize") or cg.get("AdapterRAM") or 0) / (1024 * 1024), 1)
            gpus.append(
                GpuInfo(
                    index=len(gpus),
                    name=cname,
                    vendor=vendor,
                    backend=backend,
                    vram_total_mb=vram_mb,
                    vram_free_mb=vram_mb,
                    driver=str(cg.get("DriverVersion") or "") or None,
                    bandwidth_gbps=estimate_gpu_bandwidth(cname),
                    is_integrated=is_igpu,
                )
            )

        drives: list[DriveInfo] = []
        cim_disks = cim.get("disks") or []
        if isinstance(cim_disks, dict):
            cim_disks = [cim_disks]
        media_hint = "NVMe/SSD" if cim.get("has_nvme") else "SSD"
        for d in cim_disks:
            if not isinstance(d, dict) or not d.get("DeviceID"):
                continue
            tot_b = float(d.get("Size") or 0)
            free_b = float(d.get("FreeSpace") or 0)
            drives.append(
                DriveInfo(
                    mount=str(d["DeviceID"]),
                    label=str(d.get("VolumeName") or ""),
                    total_gb=round(tot_b / (1024**3), 1),
                    free_gb=round(free_b / (1024**3), 1),
                    media_type=media_hint,
                )
            )

        profile = HardwareProfile(
            os_name=os_name,
            os_version=os_ver,
            cpu=cpu,
            ram=ram,
            gpus=gpus,
            drives=drives,
            detected_at=time.time(),
        )
        profile.budget = compute_budget(profile)
        with self._lock:
            self._cache = profile
        return profile

    def live(self, *, models_dir: Path | None = None, include_spill: bool = False, target_pid: int | None = None) -> LiveTelemetry:
        """Fast live reading (~40–80 ms) for SystemBar VRAM/Temp/Power/RAM/NVMe gauges."""
        nv = probe_nvidia_smi(timeout=2.0)
        gpu = max(nv, key=lambda g: g.vram_total_mb) if nv else None
        tot_ram, avail_ram, used_ram = _fast_windows_ram()

        nvme_free: float | None = None
        nvme_mount: str | None = None
        probe_path = models_dir if (models_dir and models_dir.exists()) else Path.cwd()
        fb = free_bytes_for_path(probe_path)
        if fb is not None:
            nvme_free = round(fb / (1024**3), 1)
            nvme_mount = probe_path.drive or str(probe_path)[:2]

        spill = probe_model_spill_mib(target_pid=target_pid) if include_spill else None

        return LiveTelemetry(
            timestamp=time.time(),
            gpu_name=gpu.name if gpu else None,
            vram_total_mb=gpu.vram_total_mb if gpu else 0.0,
            vram_used_mb=gpu.vram_used_mb if gpu else 0.0,
            vram_free_mb=gpu.vram_free_mb if gpu else 0.0,
            gpu_util_pct=gpu.utilization_pct if gpu else None,
            gpu_temp_c=gpu.temperature_c if gpu else None,
            gpu_power_w=gpu.power_w if gpu else None,
            ram_total_gb=tot_ram,
            ram_used_gb=used_ram,
            ram_available_gb=avail_ram,
            nvme_free_gb=nvme_free,
            nvme_mount=nvme_mount,
            spill_mib=spill,
        )
