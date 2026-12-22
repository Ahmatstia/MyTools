"""Personalized Windows PC Health, Live Telemetry & Native NVMe SMART Engine.

Reads real-time NVMe SMART Health Log (Page 0x02) directly via Windows stornvme
IOCTL_STORAGE_QUERY_PROPERTY (zero UAC / zero external binaries), combines it
with psutil live CPU/RAM/Disk/Network/Process metrics, NVIDIA GPU telemetry,
Windows Battery Health (powercfg), PCIe ASPM power diagnostics, and Windows
System Event Viewer disk/crash watchdog.
"""
from __future__ import annotations

import ctypes
import json
import os
import platform
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from pathlib import Path
from typing import Any

import psutil

from removebg.config import OUTPUTS, ROOT

DATA_DIR = ROOT / "data"
HISTORY_FILE = DATA_DIR / "pc_health_history.json"

IOCTL_STORAGE_QUERY_PROPERTY = 0x2D1400
STORAGE_DEVICE_PROTOCOL_SPECIFIC_PROPERTY = 49
PROPERTY_STANDARD_QUERY = 0
PROTOCOL_TYPE_NVME = 3
NVME_DATA_TYPE_LOG_PAGE = 2
NVME_LOG_PAGE_HEALTH_INFO = 2
FILE_SHARE_READ_WRITE = 0x00000001 | 0x00000002
OPEN_EXISTING = 3

EVENT_TRANSLATIONS: dict[tuple[str, int], tuple[str, str, str]] = {
    ("disk", 157): (
        "critical",
        "Disk terputus mendadak (Surprise Removed)",
        "SSD/HDD tiba-tiba hilang dari sistem. Sering dipicu oleh PCIe Link State Power Management (ASPM) terlalu agresif atau soket M.2/SATA agak longgar.",
    ),
    ("disk", 51): (
        "warning",
        "Error baca/tulis paging pada disk",
        "Terjadi gangguan I/O saat Windows membaca/menulis ke penyimpanan.",
    ),
    ("disk", 7): (
        "critical",
        "Bad block terdeteksi pada disk",
        "Sektor penyimpanan bermasalah. Segera backup data penting dan pantau nilai Media Errors SMART.",
    ),
    ("disk", 11): (
        "critical",
        "Error controller penyimpanan",
        "Controller disk melaporkan kesalahan perangkat keras/driver.",
    ),
    ("disk", 153): (
        "warning",
        "Operasi I/O disk diulang (Retry)",
        "Permintaan baca/tulis sempat timeout dan diulang oleh Windows.",
    ),
    ("stornvme", 129): (
        "critical",
        "Reset controller NVMe (Timeout)",
        "SSD NVMe sempat tidak merespons sehingga driver stornvme melakukan reset paksa.",
    ),
    ("ntfs", 50): (
        "warning",
        "Delayed Write Failed (NTFS)",
        "Penulisan cache ke partisi gagal karena drive sempat terputus atau sibuk ekstrem.",
    ),
    ("ntfs", 55): (
        "critical",
        "Indikasi kerusakan struktur NTFS",
        "Disarankan menjalankan chkdsk pada partisi terkait setelah backup data.",
    ),
    ("kernel-power", 41): (
        "warning",
        "Sistem mati mendadak / restart tidak normal",
        "Laptop pernah mati paksa, kehabisan daya mendadak, atau crash sistem.",
    ),
    ("bugcheck", 1001): (
        "critical",
        "Blue Screen of Death (BSOD)",
        "Windows mengalami crash kernel dan melakukan reboot otomatis.",
    ),
}

ASPM_LABELS = {
    0: "Mati (Off · Paling Stabil untuk NVMe)",
    1: "Hemat Daya Sedang (Moderate)",
    2: "Hemat Daya Maksimum (Rawan NVMe Drop)",
}

_cache_lock = threading.Lock()
_static_cache: dict[str, Any] = {
    "hardware": None,
    "hardware_ts": 0.0,
    "disks_meta": None,
    "disks_meta_ts": 0.0,
    "battery_report": None,
    "battery_report_ts": 0.0,
    "events": None,
    "events_ts": 0.0,
    "aspm": None,
    "aspm_ts": 0.0,
    "gpu": None,
    "gpu_ts": 0.0,
    "last_history_ts": 0.0,
}

_rate_lock = threading.Lock()
_rate_state: dict[str, Any] = {
    "ts": 0.0,
    "disk_read": 0,
    "disk_write": 0,
    "net_recv": 0,
    "net_sent": 0,
}


class _WindowsPdhMonitor:
    """Native Windows PDH reader matching Task Manager's exact 1-second counters."""

    PDH_FMT_DOUBLE = 0x00000200

    class _FmtValue(ctypes.Structure):
        _fields_ = [("CStatus", wintypes.DWORD), ("doubleValue", ctypes.c_double)]

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pdh: Any = None
        self._query = wintypes.HANDLE()
        self._handles: dict[str, wintypes.HANDLE] = {}
        self._core_handles: list[wintypes.HANDLE] = []
        self._initialized = False
        self._primed = False
        self._base_mhz = 0

    def _init_locked(self) -> bool:
        if self._initialized:
            return bool(self._handles)
        self._initialized = True
        if os.name != "nt":
            return False
        try:
            freq = psutil.cpu_freq()
            self._base_mhz = int(freq.max or freq.current or 0) if freq else 0
            pdh = ctypes.WinDLL("pdh.dll")
            q = wintypes.HANDLE()
            if pdh.PdhOpenQueryW(None, 0, ctypes.byref(q)) != 0:
                return False
            self._pdh = pdh
            self._query = q
            counter_map = {
                "cpu_time": r"\Processor Information(_Total)\% Processor Time",
                "cpu_freq": r"\Processor Information(_Total)\Processor Frequency",
                "cpu_perf": r"\Processor Information(_Total)\% Processor Performance",
                "disk_idle": r"\PhysicalDisk(_Total)\% Idle Time",
                "disk_read_bps": r"\PhysicalDisk(_Total)\Disk Read Bytes/sec",
                "disk_write_bps": r"\PhysicalDisk(_Total)\Disk Write Bytes/sec",
            }
            for key, path in counter_map.items():
                h = wintypes.HANDLE()
                if pdh.PdhAddEnglishCounterW(q, path, 0, ctypes.byref(h)) == 0:
                    self._handles[key] = h
            self._disk_idle_handles: list[tuple[str, wintypes.HANDLE]] = []
            # Bind per-physical-disk % Idle Time counters matching Task Manager's Disk 0 / Disk 1 Active Time
            for part_idx in range(4):
                for letter in ("C:", "D:", "E:", "F:"):
                    inst = f"{part_idx} {letter}"
                    h = wintypes.HANDLE()
                    if pdh.PdhAddEnglishCounterW(q, rf"\PhysicalDisk({inst})\% Idle Time", 0, ctypes.byref(h)) == 0:
                        self._disk_idle_handles.append((letter, h))
            logical = psutil.cpu_count(logical=True) or 0
            for idx in range(logical):
                h = wintypes.HANDLE()
                if pdh.PdhAddEnglishCounterW(q, rf"\Processor Information(0,{idx})\% Processor Time", 0, ctypes.byref(h)) == 0:
                    self._core_handles.append(h)
            pdh.PdhCollectQueryData(q)
            return bool(self._handles)
        except Exception:
            return False

    def _read_handle(self, handle: wintypes.HANDLE) -> float | None:
        val = self._FmtValue()
        rc = self._pdh.PdhGetFormattedCounterValue(handle, self.PDH_FMT_DOUBLE, None, ctypes.byref(val))
        if rc == 0 and val.CStatus == 0:
            return float(val.doubleValue)
        return None

    def sample(self) -> dict[str, Any] | None:
        with self._lock:
            if not self._init_locked():
                return None
            if not self._primed:
                time.sleep(0.15)
                self._primed = True
            if self._pdh.PdhCollectQueryData(self._query) != 0:
                return None
            out: dict[str, Any] = {}
            for key, handle in self._handles.items():
                val = self._read_handle(handle)
                if val is not None:
                    out[key] = val
            cores = []
            for h in self._core_handles:
                val = self._read_handle(h)
                cores.append(round(max(0.0, min(100.0, val)), 1) if val is not None else 0.0)
            if cores:
                out["per_core"] = cores
            per_disk = []
            for label, h in getattr(self, "_disk_idle_handles", []):
                idle = self._read_handle(h)
                if idle is not None:
                    per_disk.append({"label": label, "active_pct": round(max(0.0, min(100.0, 100.0 - idle)), 1)})
            if per_disk:
                out["per_disk_active"] = per_disk
                out["disk_active"] = max(item["active_pct"] for item in per_disk)
            elif "disk_idle" in out:
                out["disk_active"] = round(max(0.0, min(100.0, 100.0 - out["disk_idle"])), 1)
            if "cpu_freq" in out and out["cpu_freq"] > 200:
                out["live_mhz"] = round(out["cpu_freq"])
            elif self._base_mhz and "cpu_perf" in out:
                out["live_mhz"] = round(self._base_mhz * (out["cpu_perf"] / 100.0))
            return out


_pdh_monitor = _WindowsPdhMonitor()


class _LiveTelemetrySampler:
    """1-second background sampler (matching Windows Task Manager cadence) that auto-idles when unused."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._latest: dict[str, Any] | None = None
        self._last_request_ts: float = 0.0
        self._running = False
        self._prev_proc_cpu: dict[tuple[int, float], float] = {}
        self._prev_proc_ts: float = 0.0

    def _sample_processes(self, now: float) -> tuple[int, list[dict[str, Any]], list[dict[str, Any]]]:
        logical_cpus = max(1, psutil.cpu_count(logical=True) or 1)
        dt = now - self._prev_proc_ts if self._prev_proc_ts > 0 else 0.0
        new_cpu_map: dict[tuple[int, float], float] = {}
        grouped: dict[str, dict[str, Any]] = {}
        total_procs = 0

        for p in psutil.process_iter(["pid", "name", "create_time", "memory_info", "cpu_times"]):
            try:
                info = p.info
                pid = int(info.get("pid") or 0)
                name = str(info.get("name") or "").strip()
                if not name or pid == 0 or name.lower() == "system idle process":
                    continue
                total_procs += 1
                ctime = float(info.get("create_time") or 0.0)
                ct = info.get("cpu_times")
                cpu_total_s = float((ct.user + ct.system) if ct else 0.0)
                key = (pid, ctime)
                new_cpu_map[key] = cpu_total_s

                cpu_pct = 0.0
                if 0.2 <= dt <= 10.0 and key in self._prev_proc_cpu:
                    delta = max(0.0, cpu_total_s - self._prev_proc_cpu[key])
                    cpu_pct = min(100.0, (delta / (dt * logical_cpus)) * 100.0)

                mi = info.get("memory_info")
                # Match Task Manager's Memory column closely using Private Working Set / private bytes when available
                mem_bytes = int(getattr(mi, "private", 0) or getattr(mi, "rss", 0) or 0) if mi else 0
                mem_mb = mem_bytes / (1024**2)

                group_key = name.lower()
                bucket = grouped.get(group_key)
                if bucket is None:
                    grouped[group_key] = {
                        "pid": pid,
                        "name": name,
                        "count": 1,
                        "memory_mb": mem_mb,
                        "cpu_pct": cpu_pct,
                    }
                else:
                    bucket["count"] += 1
                    bucket["memory_mb"] += mem_mb
                    bucket["cpu_pct"] += cpu_pct
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue

        self._prev_proc_cpu = new_cpu_map
        self._prev_proc_ts = now

        rows = [
            {
                "pid": b["pid"],
                "name": b["name"],
                "count": b["count"],
                "memory_mb": round(b["memory_mb"], 1),
                "cpu_pct": round(min(100.0, b["cpu_pct"]), 1),
            }
            for b in grouped.values()
        ]
        top_by_ram = sorted(rows, key=lambda x: x["memory_mb"], reverse=True)[:8]
        top_by_cpu = sorted(rows, key=lambda x: (x["cpu_pct"], x["memory_mb"]), reverse=True)[:8]
        return total_procs, top_by_ram, top_by_cpu

    def collect_once(self) -> dict[str, Any]:
        now = time.time()
        pdh = _pdh_monitor.sample() or {}
        freq = psutil.cpu_freq()
        vm = psutil.virtual_memory()
        swap = psutil.swap_memory()
        disk_io = psutil.disk_io_counters()
        net_io = psutil.net_io_counters()

        if "cpu_time" in pdh:
            cpu_total = max(0.0, min(100.0, float(pdh["cpu_time"])))
        else:
            cpu_total = float(psutil.cpu_percent(interval=None))

        if "per_core" in pdh:
            cpu_per_core = pdh["per_core"]
        else:
            cpu_per_core = [round(x, 1) for x in psutil.cpu_percent(interval=None, percpu=True)]

        live_mhz = int(pdh.get("live_mhz") or (round(freq.current) if freq else 0))
        max_mhz = round(freq.max) if freq else 0

        read_mb_s = 0.0
        write_mb_s = 0.0
        net_down_kb_s = 0.0
        net_up_kb_s = 0.0

        with _rate_lock:
            prev_ts = float(_rate_state["ts"] or 0.0)
            dt = now - prev_ts
            if prev_ts > 0 and 0.15 <= dt <= 30.0:
                if disk_io:
                    read_mb_s = max(0.0, (disk_io.read_bytes - _rate_state["disk_read"]) / dt / (1024**2))
                    write_mb_s = max(0.0, (disk_io.write_bytes - _rate_state["disk_write"]) / dt / (1024**2))
                if net_io:
                    net_down_kb_s = max(0.0, (net_io.bytes_recv - _rate_state["net_recv"]) / dt / 1024)
                    net_up_kb_s = max(0.0, (net_io.bytes_sent - _rate_state["net_sent"]) / dt / 1024)
            _rate_state["ts"] = now
            if disk_io:
                _rate_state["disk_read"] = disk_io.read_bytes
                _rate_state["disk_write"] = disk_io.write_bytes
            if net_io:
                _rate_state["net_recv"] = net_io.bytes_recv
                _rate_state["net_sent"] = net_io.bytes_sent

        if "disk_read_bps" in pdh:
            read_mb_s = max(0.0, float(pdh["disk_read_bps"]) / (1024**2))
        if "disk_write_bps" in pdh:
            write_mb_s = max(0.0, float(pdh["disk_write_bps"]) / (1024**2))
        disk_active_pct = round(max(0.0, min(100.0, float(pdh.get("disk_active", 0.0)))), 1)

        gpu = get_gpu_telemetry()
        battery = psutil.sensors_battery()

        # Live NVMe temperatures without spawning PowerShell
        with _cache_lock:
            cached_disks = list(_static_cache["disks_meta"]) if _static_cache["disks_meta"] else None
        disk_targets = (
            [(d["index"], d["model"], d["drive_letters"]) for d in cached_disks]
            if cached_disks
            else [(idx, f"NVMe {idx}", []) for idx in range(4)]
        )
        ssd_temps = []
        for idx, model, letters in disk_targets:
            sm = read_nvme_smart(idx)
            if sm and sm.get("temperature_c") is not None:
                ssd_temps.append({
                    "index": idx,
                    "model": model,
                    "letters": letters,
                    "temperature_c": sm["temperature_c"],
                    "health_pct": sm["health_pct"],
                })

        total_procs, top_by_ram, top_by_cpu = self._sample_processes(now)
        uptime_sec = max(0, int(now - psutil.boot_time()))

        snap = {
            "timestamp": now,
            "time_label": time.strftime("%H:%M:%S"),
            "uptime_seconds": uptime_sec,
            "source": "Windows PDH (Task Manager)" if "cpu_time" in pdh else "psutil",
            "cpu": {
                "percent": round(cpu_total, 1),
                "per_core": cpu_per_core,
                "freq_mhz": live_mhz,
                "max_mhz": max_mhz,
                "process_count": total_procs,
            },
            "ram": {
                "used_gb": round(vm.used / (1024**3), 2),
                "total_gb": round(vm.total / (1024**3), 2),
                "available_gb": round(vm.available / (1024**3), 2),
                "percent": round(vm.percent, 1),
                "swap_used_gb": round(swap.used / (1024**3), 2),
                "swap_total_gb": round(swap.total / (1024**3), 2),
                "swap_percent": round(swap.percent, 1),
            },
            "gpu": gpu,
            "disk_io": {
                "active_pct": disk_active_pct,
                "per_disk": pdh.get("per_disk_active") or [],
                "read_mb_s": round(read_mb_s, 2),
                "write_mb_s": round(write_mb_s, 2),
            },
            "ssd_temps": ssd_temps,
            "network": {
                "down_kb_s": round(net_down_kb_s, 1),
                "up_kb_s": round(net_up_kb_s, 1),
                "total_recv_gb": round((net_io.bytes_recv if net_io else 0) / (1024**3), 2),
                "total_sent_gb": round((net_io.bytes_sent if net_io else 0) / (1024**3), 2),
            },
            "battery_live": {
                "present": battery is not None,
                "percent": round(battery.percent, 1) if battery else None,
                "plugged_in": bool(battery.power_plugged) if battery else None,
            },
            "top_processes": {
                "by_ram": top_by_ram,
                "by_cpu": top_by_cpu,
            },
        }
        with self._lock:
            self._latest = snap
        return snap

    def _loop(self) -> None:
        while True:
            t0 = time.monotonic()
            try:
                self.collect_once()
            except Exception:
                pass
            with self._lock:
                if time.time() - self._last_request_ts > 15.0:
                    self._running = False
                    return
            elapsed = time.monotonic() - t0
            time.sleep(max(0.15, 1.0 - elapsed))

    def get_snapshot(self) -> dict[str, Any]:
        now = time.time()
        start_thread = False
        cached = None
        with self._lock:
            self._last_request_ts = now
            if not self._running:
                self._running = True
                start_thread = True
            if self._latest is not None and (now - float(self._latest["timestamp"])) < 1.3:
                cached = dict(self._latest)
        if start_thread:
            threading.Thread(target=self._loop, daemon=True).start()
        if cached is not None:
            return cached
        return self.collect_once()


_live_sampler = _LiveTelemetrySampler()


def _run_ps_json(script: str, timeout: int = 12) -> Any:
    if os.name != "nt":
        return None
    full = (
        "$ErrorActionPreference='SilentlyContinue'; "
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
        + script
        + " | ConvertTo-Json -Depth 4 -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", full],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        raw = (proc.stdout or "").strip()
        if not raw:
            return None
        return json.loads(raw)
    except Exception:
        return None


def _as_list(value: Any) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def parse_nvme_health_log(raw_512: bytes) -> dict[str, Any]:
    """Parse standard 512-byte NVMe SMART / Health Information Log (Log Page 0x02)."""
    if len(raw_512) < 216:
        raise ValueError("Payload NVMe Health Log terlalu pendek.")

    critical_warning = raw_512[0]
    temp_k = struct.unpack_from("<H", raw_512, 1)[0]
    temp_c = (temp_k - 273) if 200 <= temp_k <= 450 else None
    avail_spare = int(raw_512[3])
    spare_threshold = int(raw_512[4])
    pct_used = int(raw_512[5])
    health_pct = max(0, min(100, 100 - pct_used))

    read_units = int.from_bytes(raw_512[32:48], "little")
    write_units = int.from_bytes(raw_512[48:64], "little")
    host_read_cmds = int.from_bytes(raw_512[64:80], "little")
    host_write_cmds = int.from_bytes(raw_512[80:96], "little")
    busy_minutes = int.from_bytes(raw_512[96:112], "little")
    power_cycles = int.from_bytes(raw_512[112:128], "little")
    power_on_hours = int.from_bytes(raw_512[128:144], "little")
    unsafe_shutdowns = int.from_bytes(raw_512[144:160], "little")
    media_errors = int.from_bytes(raw_512[160:176], "little")
    error_log_entries = int.from_bytes(raw_512[176:192], "little")
    warn_temp_min = struct.unpack_from("<I", raw_512, 192)[0]
    crit_temp_min = struct.unpack_from("<I", raw_512, 196)[0]

    extra_sensors_c: list[int] = []
    for i in range(8):
        sensor_k = struct.unpack_from("<H", raw_512, 200 + i * 2)[0]
        if 200 <= sensor_k <= 450:
            extra_sensors_c.append(sensor_k - 273)

    host_reads_gb = round(read_units * 512_000 / 1_000_000_000, 1)
    host_writes_gb = round(write_units * 512_000 / 1_000_000_000, 1)
    cycles_per_hour = round(power_cycles / max(1, power_on_hours), 1)

    warning_flags = []
    if critical_warning & 0x01:
        warning_flags.append("Available Spare di bawah ambang batas")
    if critical_warning & 0x02:
        warning_flags.append("Suhu melampaui ambang batas aman")
    if critical_warning & 0x04:
        warning_flags.append("Reliabilitas media menurun drastis")
    if critical_warning & 0x08:
        warning_flags.append("Media masuk mode Read-Only")
    if critical_warning & 0x10:
        warning_flags.append("Volatile memory backup gagal")

    if (
        critical_warning != 0
        or media_errors > 0
        or health_pct <= 20
        or (spare_threshold > 0 and avail_spare <= spare_threshold)
    ):
        status = "bad"
        status_label = "Kritis (Bad)"
    elif health_pct <= 70 or (temp_c is not None and temp_c >= 65) or unsafe_shutdowns >= 50:
        status = "caution"
        status_label = "Perlu Perhatian (Caution)"
    else:
        status = "good"
        status_label = f"Baik ({health_pct}%)"

    attributes = [
        {
            "id": "01",
            "name": "Critical Warning",
            "raw_hex": f"0x{critical_warning:02X}",
            "value": "Normal (0)" if critical_warning == 0 else ", ".join(warning_flags),
            "status": "ok" if critical_warning == 0 else "bad",
        },
        {
            "id": "02",
            "name": "Composite Temperature",
            "raw_hex": f"0x{temp_k:04X}",
            "value": f"{temp_c} °C" if temp_c is not None else "N/A",
            "status": "bad" if (temp_c is not None and temp_c >= 75) else "warn" if (temp_c is not None and temp_c >= 65) else "ok",
        },
        {
            "id": "03",
            "name": "Available Spare",
            "raw_hex": f"0x{avail_spare:02X}",
            "value": f"{avail_spare}% (Ambang {spare_threshold}%)",
            "status": "bad" if (spare_threshold > 0 and avail_spare <= spare_threshold) else "ok",
        },
        {
            "id": "05",
            "name": "Percentage Used (Keausan SSD)",
            "raw_hex": f"0x{pct_used:02X}",
            "value": f"{pct_used}% terpakai (Kesehatan {health_pct}%)",
            "status": "bad" if health_pct <= 20 else "warn" if health_pct <= 70 else "ok",
        },
        {
            "id": "06",
            "name": "Total Host Reads",
            "raw_hex": f"0x{read_units:X}",
            "value": f"{host_reads_gb:,.1f} GB ({host_reads_gb / 1000:.2f} TB)",
            "status": "ok",
        },
        {
            "id": "07",
            "name": "Total Host Writes (TBW)",
            "raw_hex": f"0x{write_units:X}",
            "value": f"{host_writes_gb:,.1f} GB ({host_writes_gb / 1000:.2f} TB)",
            "status": "ok",
        },
        {
            "id": "08",
            "name": "Host Read Commands",
            "raw_hex": f"0x{host_read_cmds:X}",
            "value": f"{host_read_cmds:,}",
            "status": "ok",
        },
        {
            "id": "09",
            "name": "Host Write Commands",
            "raw_hex": f"0x{host_write_cmds:X}",
            "value": f"{host_write_cmds:,}",
            "status": "ok",
        },
        {
            "id": "0A",
            "name": "Controller Busy Time",
            "raw_hex": f"0x{busy_minutes:X}",
            "value": f"{busy_minutes:,} menit",
            "status": "ok",
        },
        {
            "id": "0B",
            "name": "Power Cycles (Siklus Daya)",
            "raw_hex": f"0x{power_cycles:X}",
            "value": f"{power_cycles:,}x ({cycles_per_hour}/jam)",
            "status": "warn" if cycles_per_hour >= 25 else "ok",
        },
        {
            "id": "0C",
            "name": "Power On Hours (Jam Hidup)",
            "raw_hex": f"0x{power_on_hours:X}",
            "value": f"{power_on_hours:,} jam ({power_on_hours / 24:.0f} hari)",
            "status": "ok",
        },
        {
            "id": "0D",
            "name": "Unsafe Shutdowns (Mati Mendadak)",
            "raw_hex": f"0x{unsafe_shutdowns:X}",
            "value": f"{unsafe_shutdowns:,}x",
            "status": "warn" if unsafe_shutdowns >= 50 else "ok",
        },
        {
            "id": "0E",
            "name": "Media & Data Integrity Errors",
            "raw_hex": f"0x{media_errors:X}",
            "value": f"{media_errors:,}",
            "status": "bad" if media_errors > 0 else "ok",
        },
        {
            "id": "0F",
            "name": "Error Information Log Entries",
            "raw_hex": f"0x{error_log_entries:X}",
            "value": f"{error_log_entries:,}",
            "status": "ok",
        },
    ]

    return {
        "supported": True,
        "protocol": "NVMe SMART (Log Page 0x02)",
        "status": status,
        "status_label": status_label,
        "critical_warning": critical_warning,
        "warning_flags": warning_flags,
        "temperature_c": temp_c,
        "temperature_sensors_c": extra_sensors_c,
        "available_spare_pct": avail_spare,
        "available_spare_threshold_pct": spare_threshold,
        "percentage_used_pct": pct_used,
        "health_pct": health_pct,
        "host_reads_gb": host_reads_gb,
        "host_reads_tb": round(host_reads_gb / 1000, 2),
        "host_writes_gb": host_writes_gb,
        "host_writes_tb": round(host_writes_gb / 1000, 2),
        "controller_busy_minutes": busy_minutes,
        "power_cycles": power_cycles,
        "power_cycles_per_hour": cycles_per_hour,
        "power_on_hours": power_on_hours,
        "unsafe_shutdowns": unsafe_shutdowns,
        "media_errors": media_errors,
        "error_log_entries": error_log_entries,
        "warning_temp_minutes": warn_temp_min,
        "critical_temp_minutes": crit_temp_min,
        "attributes": attributes,
    }


def read_nvme_smart(disk_index: int) -> dict[str, Any] | None:
    """Read live NVMe SMART Health Log Page 0x02 directly from PhysicalDrive<N> without UAC."""
    if os.name != "nt":
        return None
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        invalid_handle = wintypes.HANDLE(-1).value
        path = f"\\\\.\\PhysicalDrive{int(disk_index)}"
        handle = k32.CreateFileW(path, 0, FILE_SHARE_READ_WRITE, None, OPEN_EXISTING, 0, None)
        if handle == invalid_handle:
            return None
        try:
            buf = bytearray(8 + 40 + 512)
            struct.pack_into("<II", buf, 0, STORAGE_DEVICE_PROTOCOL_SPECIFIC_PROPERTY, PROPERTY_STANDARD_QUERY)
            struct.pack_into(
                "<IIIIIIIIII",
                buf,
                8,
                PROTOCOL_TYPE_NVME,
                NVME_DATA_TYPE_LOG_PAGE,
                NVME_LOG_PAGE_HEALTH_INFO,
                0,
                40,
                512,
                0,
                0,
                0,
                0,
            )
            arr = (ctypes.c_char * len(buf)).from_buffer(buf)
            returned = wintypes.DWORD(0)
            ok = k32.DeviceIoControl(
                handle,
                IOCTL_STORAGE_QUERY_PROPERTY,
                arr,
                len(buf),
                arr,
                len(buf),
                ctypes.byref(returned),
                None,
            )
            if not ok or returned.value < 8 + 40 + 216:
                return None
            return parse_nvme_health_log(bytes(buf[48 : 48 + 512]))
        finally:
            k32.CloseHandle(handle)
    except Exception:
        return None


def get_gpu_telemetry(force: bool = False) -> dict[str, Any]:
    now = time.time()
    with _cache_lock:
        if not force and _static_cache["gpu"] is not None and (now - _static_cache["gpu_ts"]) < 1.5:
            return dict(_static_cache["gpu"])

    result: dict[str, Any] = {"available": False}
    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        try:
            proc = subprocess.run(
                [
                    nvidia_smi,
                    "--query-gpu=name,driver_version,temperature.gpu,utilization.gpu,utilization.memory,memory.used,memory.total,clocks.gr,clocks.mem,pcie.link.gen.current,pcie.link.width.current,pstate",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=2.5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
            line = (proc.stdout or "").strip().splitlines()
            if proc.returncode == 0 and line:
                parts = [p.strip() for p in line[0].split(",")]
                if len(parts) >= 12:
                    def _num(val: str) -> float | None:
                        try:
                            return float(val)
                        except ValueError:
                            return None

                    mem_used = _num(parts[5]) or 0.0
                    mem_total = _num(parts[6]) or 0.0
                    result = {
                        "available": True,
                        "name": parts[0],
                        "driver_version": parts[1],
                        "temperature_c": int(_num(parts[2])) if _num(parts[2]) is not None else None,
                        "utilization_pct": int(_num(parts[3])) if _num(parts[3]) is not None else 0,
                        "memory_util_pct": int(_num(parts[4])) if _num(parts[4]) is not None else 0,
                        "vram_used_mb": round(mem_used),
                        "vram_total_mb": round(mem_total),
                        "vram_pct": round((mem_used / mem_total) * 100, 1) if mem_total > 0 else 0.0,
                        "clock_gpu_mhz": int(_num(parts[7])) if _num(parts[7]) is not None else None,
                        "clock_mem_mhz": int(_num(parts[8])) if _num(parts[8]) is not None else None,
                        "pcie_gen": parts[9],
                        "pcie_width": parts[10],
                        "pstate": parts[11],
                    }
        except Exception:
            pass

    with _cache_lock:
        _static_cache["gpu"] = result
        _static_cache["gpu_ts"] = now
    return dict(result)


def get_hardware_identity(force: bool = False) -> dict[str, Any]:
    now = time.time()
    with _cache_lock:
        if not force and _static_cache["hardware"] is not None and (now - _static_cache["hardware_ts"]) < 600:
            return dict(_static_cache["hardware"])

    hw_bundle = _run_ps_json(
        "[PSCustomObject]@{ "
        "CS = (Get-CimInstance Win32_ComputerSystem | Select-Object -First 1 Manufacturer,Model,TotalPhysicalMemory); "
        "CPU = (Get-CimInstance Win32_Processor | Select-Object -First 1 Name,NumberOfCores,NumberOfLogicalProcessors,MaxClockSpeed); "
        "BIOS = (Get-CimInstance Win32_BIOS | Select-Object -First 1 Manufacturer,SMBIOSBIOSVersion); "
        "RAM = @(Get-CimInstance Win32_PhysicalMemory | Select-Object BankLabel,Capacity,Speed,Manufacturer,PartNumber) "
        "}",
        timeout=12,
    ) or {}
    cs = hw_bundle.get("CS") if isinstance(hw_bundle.get("CS"), dict) else {}
    cpu = hw_bundle.get("CPU") if isinstance(hw_bundle.get("CPU"), dict) else {}
    bios = hw_bundle.get("BIOS") if isinstance(hw_bundle.get("BIOS"), dict) else {}
    ram_raw = _as_list(hw_bundle.get("RAM"))

    ram_modules = []
    speeds = set()
    sizes = []
    for mod in ram_raw:
        if not isinstance(mod, dict):
            continue
        cap_gb = round(int(mod.get("Capacity") or 0) / (1024**3), 1)
        speed = int(mod.get("Speed") or 0)
        if speed:
            speeds.add(speed)
        if cap_gb:
            sizes.append(cap_gb)
        ram_modules.append({
            "slot": str(mod.get("BankLabel") or "Slot").strip(),
            "capacity_gb": cap_gb,
            "speed_mts": speed,
            "manufacturer": str(mod.get("Manufacturer") or "Unknown").strip(),
            "part_number": str(mod.get("PartNumber") or "").strip(),
        })

    ram_asymmetric = len(set(sizes)) > 1 or len(speeds) > 1
    ram_effective_speed = min(speeds) if speeds else 0
    boot_ts = psutil.boot_time()
    os_name = platform.system()
    os_release = platform.release()
    os_ver = platform.version()
    if os_name == "Windows" and os_release == "10":
        try:
            build_num = int(os_ver.split(".")[-1])
            if build_num >= 22000:
                os_release = "11"
        except (ValueError, IndexError):
            pass

    identity = {
        "hostname": socket.gethostname(),
        "manufacturer": str(cs.get("Manufacturer") or "").strip() or "PC",
        "model": str(cs.get("Model") or "").strip() or platform.machine(),
        "os": f"{os_name} {os_release} (Build {os_ver})",
        "bios_vendor": str(bios.get("Manufacturer") or "").strip(),
        "bios_version": str(bios.get("SMBIOSBIOSVersion") or "").strip(),
        "cpu_name": str(cpu.get("Name") or platform.processor()).strip(),
        "cpu_cores": int(cpu.get("NumberOfCores") or psutil.cpu_count(logical=False) or 0),
        "cpu_threads": int(cpu.get("NumberOfLogicalProcessors") or psutil.cpu_count(logical=True) or 0),
        "cpu_max_mhz": int(cpu.get("MaxClockSpeed") or 0),
        "ram_total_gb": round(psutil.virtual_memory().total / (1024**3), 1),
        "ram_modules": ram_modules,
        "ram_asymmetric": ram_asymmetric,
        "ram_effective_speed_mts": ram_effective_speed,
        "boot_time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(boot_ts)),
        "boot_ts": boot_ts,
    }

    with _cache_lock:
        _static_cache["hardware"] = identity
        _static_cache["hardware_ts"] = now
    return dict(identity)


def get_battery_health(force: bool = False) -> dict[str, Any]:
    now = time.time()
    live = psutil.sensors_battery()
    live_info = {
        "present": live is not None,
        "percent": round(live.percent, 1) if live else None,
        "plugged_in": bool(live.power_plugged) if live else None,
        "seconds_left": (
            int(live.secsleft)
            if live and live.secsleft not in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN) and live.secsleft >= 0
            else None
        ),
    }

    with _cache_lock:
        cached = _static_cache["battery_report"]
        cached_ts = _static_cache["battery_report_ts"]

    if not force and cached is not None and (now - cached_ts) < 300:
        return {**cached, **live_info}

    report: dict[str, Any] = {
        "name": None,
        "manufacturer": None,
        "chemistry": None,
        "design_capacity_mwh": None,
        "full_charge_capacity_mwh": None,
        "health_pct": None,
        "wear_pct": None,
        "cycle_count": None,
    }

    if os.name == "nt" and live is not None:
        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix="mytools_bat_", suffix=".xml")
            os.close(fd)
            proc = subprocess.run(
                ["powercfg", "/batteryreport", "/xml", "/output", tmp_path],
                capture_output=True,
                text=True,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
            if proc.returncode == 0 and Path(tmp_path).is_file():
                root = ET.parse(tmp_path).getroot()
                # Strip XML namespace cleanly
                bat_el = None
                for elem in root.iter():
                    if elem.tag.endswith("Battery"):
                        bat_el = elem
                        break
                if bat_el is not None:
                    def _child_text(tag_suffix: str) -> str:
                        for ch in bat_el:
                            if ch.tag.endswith(tag_suffix) and ch.text:
                                return ch.text.strip()
                        return ""

                    design = int(_child_text("DesignCapacity") or 0)
                    full = int(_child_text("FullChargeCapacity") or 0)
                    cycles = int(_child_text("CycleCount") or 0)
                    health_pct = round(min(100.0, (full / design) * 100.0), 1) if design > 0 and full > 0 else None
                    report = {
                        "name": _child_text("Id") or None,
                        "manufacturer": _child_text("Manufacturer") or None,
                        "chemistry": _child_text("Chemistry") or None,
                        "design_capacity_mwh": design or None,
                        "full_charge_capacity_mwh": full or None,
                        "health_pct": health_pct,
                        "wear_pct": round(100.0 - health_pct, 1) if health_pct is not None else None,
                        "cycle_count": cycles if cycles > 0 else None,
                    }
        except Exception:
            pass
        finally:
            if tmp_path:
                try:
                    Path(tmp_path).unlink(missing_ok=True)
                except OSError:
                    pass

    with _cache_lock:
        _static_cache["battery_report"] = report
        _static_cache["battery_report_ts"] = now

    return {**report, **live_info}


def get_pcie_aspm_status(force: bool = False) -> dict[str, Any]:
    now = time.time()
    with _cache_lock:
        if not force and _static_cache["aspm"] is not None and (now - _static_cache["aspm_ts"]) < 60:
            return dict(_static_cache["aspm"])

    result: dict[str, Any] = {
        "supported": False,
        "ac_index": None,
        "dc_index": None,
        "ac_label": "Tidak diketahui",
        "dc_label": "Tidak diketahui",
        "risky_for_nvme": False,
    }
    if os.name == "nt":
        try:
            proc = subprocess.run(
                ["powercfg", "/q", "SCHEME_CURRENT", "SUB_PCIEXPRESS", "ASPM"],
                capture_output=True,
                text=True,
                timeout=6,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
            out = proc.stdout or ""
            ac_m = re.search(r"Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)", out)
            dc_m = re.search(r"Current DC Power Setting Index:\s*0x([0-9a-fA-F]+)", out)
            if ac_m or dc_m:
                ac_idx = int(ac_m.group(1), 16) if ac_m else None
                dc_idx = int(dc_m.group(1), 16) if dc_m else None
                result = {
                    "supported": True,
                    "ac_index": ac_idx,
                    "dc_index": dc_idx,
                    "ac_label": ASPM_LABELS.get(ac_idx, f"Mode {ac_idx}") if ac_idx is not None else "Tidak diketahui",
                    "dc_label": ASPM_LABELS.get(dc_idx, f"Mode {dc_idx}") if dc_idx is not None else "Tidak diketahui",
                    "risky_for_nvme": ac_idx == 2,
                }
        except Exception:
            pass

    with _cache_lock:
        _static_cache["aspm"] = result
        _static_cache["aspm_ts"] = now
    return dict(result)


def set_pcie_aspm_ac_off() -> dict[str, Any]:
    """Safely disable PCIe Link State Power Management on AC power to prevent NVMe sleep drop-offs."""
    if os.name != "nt":
        raise ValueError("Pengaturan PCIe ASPM hanya tersedia di Windows.")
    for cmd in (
        ["powercfg", "/setacvalueindex", "SCHEME_CURRENT", "SUB_PCIEXPRESS", "ASPM", "0"],
        ["powercfg", "/setactive", "SCHEME_CURRENT"],
    ):
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            raise ValueError(f"Gagal mengubah pengaturan PCIe ASPM Windows: {err or 'Akses ditolak'}")

    status = get_pcie_aspm_status(force=True)
    return {
        "ok": True,
        "message": "PCIe Link State Power Management (saat colok charger) berhasil diubah ke Off agar SSD NVMe tidak mudah sleep/terputus.",
        "aspm": status,
    }


def get_system_events(days: int = 14, force: bool = False) -> list[dict[str, Any]]:
    now = time.time()
    with _cache_lock:
        if not force and _static_cache["events"] is not None and (now - _static_cache["events_ts"]) < 60:
            return list(_static_cache["events"])

    days = max(1, min(30, int(days)))
    script = (
        f"$ev = Get-WinEvent -FilterHashtable @{{LogName='System'; "
        f"ProviderName='disk','stornvme','Ntfs','volmgr','Microsoft-Windows-Kernel-Power','BugCheck'; "
        f"Level=1,2,3; StartTime=(Get-Date).AddDays(-{days})}} -MaxEvents 40; "
        f"$ev | ForEach-Object {{ "
        f"[PSCustomObject]@{{ "
        f"Time = $_.TimeCreated.ToString('yyyy-MM-dd HH:mm:ss'); "
        f"Timestamp = [int64]([DateTimeOffset]$_.TimeCreated).ToUnixTimeSeconds(); "
        f"Provider = $_.ProviderName; "
        f"Id = $_.Id; "
        f"Level = $_.LevelDisplayName; "
        f"Message = ($_.Message -replace '\\s+', ' ').Substring(0, [Math]::Min(240, ($_.Message -replace '\\s+', ' ').Length)) "
        f"}} }}"
    )
    raw_items = _as_list(_run_ps_json(script, timeout=12))
    events: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        provider_raw = str(item.get("Provider") or "")
        provider_key = "kernel-power" if "kernel-power" in provider_raw.lower() else provider_raw.lower()
        ev_id = int(item.get("Id") or 0)
        sev, title, explanation = EVENT_TRANSLATIONS.get(
            (provider_key, ev_id),
            ("warning" if str(item.get("Level") or "").lower() == "warning" else "critical", f"{provider_raw} Event {ev_id}", str(item.get("Message") or "")),
        )
        events.append({
            "time": str(item.get("Time") or ""),
            "timestamp": int(item.get("Timestamp") or 0),
            "provider": provider_raw,
            "event_id": ev_id,
            "level": str(item.get("Level") or ""),
            "severity": sev,
            "title": title,
            "explanation": explanation,
            "raw_message": str(item.get("Message") or ""),
        })

    with _cache_lock:
        _static_cache["events"] = events
        _static_cache["events_ts"] = now
    return list(events)


def _get_disks_static_meta(force: bool = False) -> list[dict[str, Any]]:
    now = time.time()
    with _cache_lock:
        if not force and _static_cache["disks_meta"] is not None and (now - _static_cache["disks_meta_ts"]) < 60:
            return list(_static_cache["disks_meta"])

    script = (
        "$pds = @(Get-PhysicalDisk); "
        "$wds = @(Get-CimInstance Win32_DiskDrive); "
        "$parts = @(Get-Partition | Where-Object { $_.DriveLetter }); "
        "$wds | Sort-Object Index | ForEach-Object { "
        "$idx = [int]$_.Index; "
        "$pd = $pds | Where-Object { [string]$_.DeviceId -eq [string]$idx } | Select-Object -First 1; "
        "$letters = @($parts | Where-Object { [int]$_.DiskNumber -eq $idx } | ForEach-Object { [string]$_.DriveLetter + ':' }); "
        "[PSCustomObject]@{ "
        "Index = $idx; "
        "Model = ($_.Model -as [string]).Trim(); "
        "Firmware = ($_.FirmwareRevision -as [string]).Trim(); "
        "Serial = ($_.SerialNumber -as [string]).Trim(); "
        "Size = [int64]$_.Size; "
        "BusType = if ($pd) { [string]$pd.BusType } else { [string]$_.InterfaceType }; "
        "MediaType = if ($pd) { [string]$pd.MediaType } else { 'Disk' }; "
        "WindowsHealth = if ($pd) { [string]$pd.HealthStatus } else { [string]$_.Status }; "
        "Letters = $letters "
        "} }"
    )
    raw_disks = _as_list(_run_ps_json(script, timeout=12))
    disks_meta: list[dict[str, Any]] = []
    for item in raw_disks:
        if not isinstance(item, dict):
            continue
        disks_meta.append({
            "index": int(item.get("Index") or 0),
            "model": str(item.get("Model") or "Storage Drive").strip(),
            "firmware": str(item.get("Firmware") or "").strip(),
            "serial": str(item.get("Serial") or "").strip(),
            "size_bytes": int(item.get("Size") or 0),
            "size_gb": round(int(item.get("Size") or 0) / 1_000_000_000, 1),
            "bus_type": str(item.get("BusType") or "Unknown").strip(),
            "media_type": str(item.get("MediaType") or "SSD").strip(),
            "windows_health": str(item.get("WindowsHealth") or "Healthy").strip(),
            "drive_letters": [str(x) for x in _as_list(item.get("Letters")) if x],
        })

    with _cache_lock:
        _static_cache["disks_meta"] = disks_meta
        _static_cache["disks_meta_ts"] = now
    return list(disks_meta)


def get_storage_overview(force: bool = False) -> dict[str, Any]:
    disks_meta = _get_disks_static_meta(force=force)
    partitions_map: dict[str, dict[str, Any]] = {}
    partitions_list: list[dict[str, Any]] = []

    for part in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except Exception:
            continue
        letter = part.mountpoint.rstrip("\\")
        entry = {
            "mount": letter,
            "fstype": part.fstype,
            "total_gb": round(usage.total / (1024**3), 1),
            "used_gb": round(usage.used / (1024**3), 1),
            "free_gb": round(usage.free / (1024**3), 1),
            "used_pct": round(usage.percent, 1),
            "free_pct": round(100.0 - usage.percent, 1),
        }
        partitions_map[letter.upper()] = entry
        partitions_list.append(entry)

    disks: list[dict[str, Any]] = []
    for meta in disks_meta:
        smart = read_nvme_smart(meta["index"])
        attached_parts = [partitions_map[ltr.upper()] for ltr in meta["drive_letters"] if ltr.upper() in partitions_map]
        disks.append({
            **meta,
            "partitions": attached_parts,
            "smart": smart or {
                "supported": False,
                "protocol": meta["bus_type"],
                "status": "good" if meta["windows_health"].lower() in {"healthy", "ok"} else "caution",
                "status_label": meta["windows_health"],
                "health_pct": None,
                "temperature_c": None,
                "attributes": [],
            },
        })

    return {"disks": disks, "partitions": partitions_list}


def get_live_telemetry() -> dict[str, Any]:
    return _live_sampler.get_snapshot()


def _dir_size_bytes(path: Path) -> tuple[int, int]:
    total = 0
    files = 0
    if not path.is_dir():
        return 0, 0
    for root_dir, _dirs, filenames in os.walk(path):
        for fname in filenames:
            try:
                total += (Path(root_dir) / fname).stat().st_size
                files += 1
            except OSError:
                continue
    return total, files


def get_mytools_cache_info() -> dict[str, Any]:
    outputs_bytes, outputs_files = _dir_size_bytes(OUTPUTS)
    uploads_dir = OUTPUTS / "uploads"
    uploads_bytes, uploads_files = _dir_size_bytes(uploads_dir)
    profile_cache = DATA_DIR / "desktop-profile" / "Default" / "Cache"
    profile_bytes, _ = _dir_size_bytes(profile_cache)
    total_bytes = outputs_bytes + profile_bytes
    return {
        "outputs_mb": round(max(0, outputs_bytes - uploads_bytes) / (1024**2), 1),
        "uploads_mb": round(uploads_bytes / (1024**2), 1),
        "profile_cache_mb": round(profile_bytes / (1024**2), 1),
        "total_mb": round(total_bytes / (1024**2), 1),
        "total_files": outputs_files,
    }


def clean_mytools_cache(active_job_paths: set[Path] | None = None) -> dict[str, Any]:
    """Safely remove stale MyTools temporary cache files without touching active jobs."""
    protected = {p.resolve() for p in (active_job_paths or set())}
    freed_bytes = 0
    removed_files = 0
    root_outputs = OUTPUTS.resolve()

    if root_outputs.is_dir():
        for entry in list(root_outputs.iterdir()):
            resolved = entry.resolve()
            if entry.name == "uploads":
                # Remove orphaned upload files older than 1 hour
                cutoff = time.time() - 3600
                for sub in list(entry.iterdir()):
                    try:
                        if sub.resolve() in protected:
                            continue
                        if sub.is_file() and sub.stat().st_mtime < cutoff:
                            freed_bytes += sub.stat().st_size
                            sub.unlink(missing_ok=True)
                            removed_files += 1
                    except OSError:
                        continue
                continue
            # Remove output job folders not in protected active jobs
            if resolved in protected:
                continue
            if any(resolved in p.parents or p == resolved for p in protected):
                continue
            try:
                if entry.is_dir():
                    sz, cnt = _dir_size_bytes(entry)
                    shutil.rmtree(entry, ignore_errors=True)
                    freed_bytes += sz
                    removed_files += cnt
                elif entry.is_file():
                    freed_bytes += entry.stat().st_size
                    entry.unlink(missing_ok=True)
                    removed_files += 1
            except OSError:
                continue

    profile_cache = DATA_DIR / "desktop-profile" / "Default" / "Cache"
    if profile_cache.is_dir():
        sz, cnt = _dir_size_bytes(profile_cache)
        shutil.rmtree(profile_cache, ignore_errors=True)
        freed_bytes += sz
        removed_files += cnt

    return {
        "freed_mb": round(freed_bytes / (1024**2), 1),
        "removed_files": removed_files,
        "cache": get_mytools_cache_info(),
    }


def compute_health_audit(
    hardware: dict[str, Any],
    storage: dict[str, Any],
    battery: dict[str, Any],
    gpu: dict[str, Any],
    aspm: dict[str, Any],
    events: list[dict[str, Any]],
) -> dict[str, Any]:
    score = 100
    findings: list[dict[str, Any]] = []

    # 1. NVMe SMART Health & Thermals
    for disk in storage.get("disks") or []:
        sm = disk.get("smart") or {}
        model = disk.get("model", "Disk")
        letters = ", ".join(disk.get("drive_letters") or []) or f"Disk {disk.get('index')}"
        if sm.get("supported"):
            if sm.get("critical_warning", 0) != 0 or sm.get("media_errors", 0) > 0:
                score -= 30
                findings.append({
                    "severity": "critical",
                    "category": "Storage SMART",
                    "title": f"{model} ({letters}) melaporkan error SMART kritis!",
                    "detail": f"Critical Warning: {sm.get('critical_warning')}, Media Errors: {sm.get('media_errors')}. Segera backup seluruh data.",
                })
            health_pct = sm.get("health_pct")
            if health_pct is not None:
                if health_pct <= 50:
                    score -= 20
                    findings.append({
                        "severity": "critical",
                        "category": "Storage SMART",
                        "title": f"Kesehatan SSD {model} tinggal {health_pct}%",
                        "detail": f"Keausan sel NAND sudah tinggi (TBW tertulis {sm.get('host_writes_tb', 0)} TB). Siapkan rencana penggantian SSD.",
                    })
                elif health_pct <= 80:
                    score -= 6
                    findings.append({
                        "severity": "tip",
                        "category": "Storage SMART",
                        "title": f"Kesehatan SSD {model} ({letters}): {health_pct}%",
                        "detail": f"Masih sangat aman dipakai (total tulis {sm.get('host_writes_tb', 0)} TB, {sm.get('power_on_hours', 0):,} jam hidup).",
                    })
            temp_c = sm.get("temperature_c")
            if temp_c is not None:
                if temp_c >= 72:
                    score -= 14
                    findings.append({
                        "severity": "critical",
                        "category": "Suhu SSD",
                        "title": f"Suhu SSD {model} terlalu panas ({temp_c}°C)",
                        "detail": "Suhu NVMe di atas 70°C dapat memicu throttling atau dropout. Pastikan ventilasi laptop tidak tertutup.",
                    })
                elif temp_c >= 60:
                    score -= 5
                    findings.append({
                        "severity": "warning",
                        "category": "Suhu SSD",
                        "title": f"Suhu SSD {model} agak hangat ({temp_c}°C)",
                        "detail": "Pertimbangkan cooling pad atau bersihkan debu kipas jika sering terjadi saat beban berat.",
                    })
            cph = float(sm.get("power_cycles_per_hour") or 0)
            if cph >= 25:
                score -= 6
                findings.append({
                    "severity": "warning",
                    "category": "Stabilisasi NVMe",
                    "title": f"Siklus daya {model} sangat tinggi ({sm.get('power_cycles', 0):,}x dalam {sm.get('power_on_hours', 0):,} jam)",
                    "detail": f"Rata-rata {cph} siklus daya/jam menandakan Windows terlalu sering menidurkan PCIe NVMe, yang rawan membuat SSD tiba-tiba tidak terdeteksi.",
                    "action": "fix_pcie_aspm" if aspm.get("risky_for_nvme") else None,
                })

    # 2. PCIe ASPM power saving check
    if aspm.get("risky_for_nvme"):
        score -= 10
        findings.append({
            "severity": "warning",
            "category": "Manajemen Daya PCIe",
            "title": "PCIe Link State Power Management aktif 'Maximum Power Savings' saat colok charger",
            "detail": "Mode ini sangat sering menyebabkan SSD NVMe kedua (seperti WD Blue SN5000) sleep terlalu dalam lalu tiba-tiba hilang dari Windows (Event ID 157).",
            "action": "fix_pcie_aspm",
        })

    # 3. Windows Event Viewer disk/crash watchdog
    surprise_removals = [e for e in events if e["provider"].lower() == "disk" and e["event_id"] == 157]
    nvme_resets = [e for e in events if e["provider"].lower() == "stornvme" and e["event_id"] == 129]
    disk_io_errs = [e for e in events if e["provider"].lower() == "disk" and e["event_id"] in {51, 7, 11}]
    bsod_or_kp = [e for e in events if e["event_id"] in {41, 1001}]

    if surprise_removals or nvme_resets:
        score -= 15
        latest = (surprise_removals + nvme_resets)[0]
        findings.append({
            "severity": "critical",
            "category": "Log Sistem Windows",
            "title": f"Terdeteksi {len(surprise_removals)}x disk terputus mendadak & {len(nvme_resets)}x NVMe reset (14 hari terakhir)",
            "detail": f"Terakhir terjadi pada {latest['time']}. Data fisik SSD kamu tetap sehat jika SMART 0 Media Errors — matikan PCIe ASPM (AC) dan rutin backup folder penting.",
            "action": "fix_pcie_aspm" if aspm.get("risky_for_nvme") else None,
        })
    elif disk_io_errs:
        score -= 8
        findings.append({
            "severity": "warning",
            "category": "Log Sistem Windows",
            "title": f"Terdeteksi {len(disk_io_errs)}x peringatan I/O disk dalam 14 hari terakhir",
            "detail": f"Terakhir pada {disk_io_errs[0]['time']} ({disk_io_errs[0]['title']}). Pantau stabilitas storage secara berkala.",
        })
    if bsod_or_kp:
        score -= min(10, 3 * len(bsod_or_kp))
        findings.append({
            "severity": "warning",
            "category": "Stabilitas Windows",
            "title": f"Tercatat {len(bsod_or_kp)}x mati mendadak / crash sistem (14 hari terakhir)",
            "detail": f"Terakhir pada {bsod_or_kp[0]['time']} ({bsod_or_kp[0]['title']}).",
        })

    # 4. Partition free space
    for part in storage.get("partitions") or []:
        if part["free_pct"] < 10:
            score -= 12
            findings.append({
                "severity": "critical",
                "category": "Kapasitas Partisi",
                "title": f"Drive {part['mount']} hampir penuh! Tersisa {part['free_gb']} GB ({part['free_pct']}%)",
                "detail": "SSD membutuhkan minimal 15–20% ruang kosong untuk wear-leveling dan menjaga kecepatan tulis tetap kencang.",
                "action": "clean_cache",
            })
        elif part["free_pct"] < 20:
            score -= 5
            findings.append({
                "severity": "tip",
                "category": "Kapasitas Partisi",
                "title": f"Ruang kosong Drive {part['mount']} mulai menipis ({part['free_gb']} GB · {part['free_pct']}%)",
                "detail": "Disarankan menyisakan ≥20% ruang kosong agar performa SSD NVMe dan Windows tetap optimal.",
                "action": "clean_cache",
            })

    # 5. GPU temperature
    if gpu.get("available") and gpu.get("temperature_c") is not None:
        gtemp = gpu["temperature_c"]
        if gtemp >= 86:
            score -= 15
            findings.append({
                "severity": "critical",
                "category": "Suhu GPU",
                "title": f"Suhu {gpu['name']} sangat panas ({gtemp}°C)",
                "detail": "Pastikan mode kipas NitroSense optimal, ventilasi bawah lega, dan pertimbangkan repaste thermal paste jika sudah >1,5 tahun.",
            })
        elif gtemp >= 78:
            score -= 5
            findings.append({
                "severity": "warning",
                "category": "Suhu GPU",
                "title": f"Suhu GPU sedang tinggi ({gtemp}°C)",
                "detail": "Wajar saat rendering/gaming berat, pastikan sirkulasi udara laptop tidak terhalang.",
            })

    # 6. Battery Health
    bat_health = battery.get("health_pct")
    if battery.get("present") and bat_health is not None:
        if bat_health < 70:
            score -= 12
            findings.append({
                "severity": "warning",
                "category": "Kesehatan Baterai",
                "title": f"Kesehatan baterai {battery.get('name') or 'laptop'} menurun ke {bat_health}%",
                "detail": f"Kapasitas penuh saat ini {battery.get('full_charge_capacity_mwh'):,} mWh dari desain awal {battery.get('design_capacity_mwh'):,} mWh.",
            })
        elif bat_health < 85:
            score -= 4
            findings.append({
                "severity": "tip",
                "category": "Kesehatan Baterai",
                "title": f"Kesehatan baterai {bat_health}% (keausan {battery.get('wear_pct')}%)",
                "detail": "Aktifkan batas pengisian 80% di Acer Care Center / NitroSense bila laptop sering dipakai sambil tercolok charger.",
            })

    # 7. Personalized RAM configuration note
    if hardware.get("ram_asymmetric") and len(hardware.get("ram_modules") or []) >= 2:
        mods = " + ".join(f"{m['capacity_gb']} GB ({m['speed_mts']} MT/s)" for m in hardware["ram_modules"])
        findings.append({
            "severity": "ok",
            "category": "Profil Hardware Laptop",
            "title": f"Konfigurasi RAM Flex Dual-Channel ({hardware.get('ram_total_gb')} GB @ {hardware.get('ram_effective_speed_mts')} MT/s)",
            "detail": f"Terpasang {mods}. Sistem otomatis menyesuaikan ke kecepatan terendah ({hardware.get('ram_effective_speed_mts')} MT/s) dan berjalan stabil.",
        })

    if not findings:
        findings.append({
            "severity": "ok",
            "category": "Kondisi Umum",
            "title": "Semua sensor perangkat keras dalam kondisi prima",
            "detail": "SMART SSD sehat, suhu normal, kapasitas lega, dan tidak ada error disk kritis pada Event Viewer.",
        })

    score = max(0, min(100, int(round(score))))
    if score >= 85:
        grade = "Sangat Baik"
        grade_tone = "good"
    elif score >= 65:
        grade = "Perlu Perhatian"
        grade_tone = "warn"
    else:
        grade = "Butuh Tindakan"
        grade_tone = "bad"

    return {
        "score": score,
        "grade": grade,
        "grade_tone": grade_tone,
        "findings": findings,
    }


def _load_history() -> list[dict[str, Any]]:
    if not HISTORY_FILE.is_file():
        return []
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def record_health_snapshot(audit_payload: dict[str, Any], force: bool = False) -> list[dict[str, Any]]:
    now = time.time()
    with _cache_lock:
        if not force and (now - float(_static_cache["last_history_ts"] or 0.0)) < 1800:
            return _load_history()
        _static_cache["last_history_ts"] = now

    history = _load_history()
    disks_summary = []
    for disk in (audit_payload.get("storage") or {}).get("disks") or []:
        sm = disk.get("smart") or {}
        disks_summary.append({
            "index": disk.get("index"),
            "model": disk.get("model"),
            "health_pct": sm.get("health_pct"),
            "temp_c": sm.get("temperature_c"),
            "host_writes_tb": sm.get("host_writes_tb"),
            "unsafe_shutdowns": sm.get("unsafe_shutdowns"),
            "media_errors": sm.get("media_errors"),
        })

    entry = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "timestamp": int(now),
        "score": (audit_payload.get("audit") or {}).get("score"),
        "gpu_temp_c": (audit_payload.get("gpu") or {}).get("temperature_c"),
        "battery_health_pct": (audit_payload.get("battery") or {}).get("health_pct"),
        "disks": disks_summary,
    }
    history.append(entry)
    history = history[-120:]
    try:
        HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = HISTORY_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(HISTORY_FILE)
    except OSError:
        pass
    return history


def get_full_health_overview(force: bool = False, save_snapshot: bool = False) -> dict[str, Any]:
    with ThreadPoolExecutor(max_workers=6) as pool:
        f_hw = pool.submit(get_hardware_identity, force)
        f_storage = pool.submit(get_storage_overview, force)
        f_battery = pool.submit(get_battery_health, force)
        f_gpu = pool.submit(get_gpu_telemetry, force)
        f_aspm = pool.submit(get_pcie_aspm_status, force)
        f_events = pool.submit(get_system_events, 14, force)
        f_cache = pool.submit(get_mytools_cache_info)
        hardware = f_hw.result()
        storage = f_storage.result()
        battery = f_battery.result()
        gpu = f_gpu.result()
        aspm = f_aspm.result()
        events = f_events.result()
        cache = f_cache.result()
    audit = compute_health_audit(hardware, storage, battery, gpu, aspm, events)
    payload = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "hardware": hardware,
        "storage": storage,
        "battery": battery,
        "gpu": gpu,
        "aspm": aspm,
        "events": events,
        "cache": cache,
        "audit": audit,
    }
    payload["history"] = record_health_snapshot(payload, force=save_snapshot)
    return payload


def get_active_alerts() -> dict[str, Any]:
    """Fast lightweight alert check (<100ms) for MyTools.exe System Tray notifications."""
    alerts: list[dict[str, str]] = []
    gpu = get_gpu_telemetry()
    if gpu.get("available") and gpu.get("temperature_c") is not None and gpu["temperature_c"] >= 86:
        alerts.append({
            "id": "gpu_hot",
            "severity": "critical",
            "title": f"Suhu GPU tinggi ({gpu['temperature_c']}°C)",
            "message": f"{gpu['name']} mencapai {gpu['temperature_c']}°C. Pastikan ventilasi laptop terbuka.",
        })

    with _cache_lock:
        cached_disks = list(_static_cache["disks_meta"]) if _static_cache["disks_meta"] else None

    disk_targets = (
        [(d["index"], d["model"]) for d in cached_disks]
        if cached_disks
        else [(idx, f"NVMe Disk {idx}") for idx in range(4)]
    )
    for idx, label in disk_targets:
        sm = read_nvme_smart(idx)
        if not sm:
            continue
        if sm.get("temperature_c") is not None and sm["temperature_c"] >= 68:
            alerts.append({
                "id": f"ssd_hot_{idx}",
                "severity": "warning",
                "title": f"Suhu SSD tinggi ({sm['temperature_c']}°C)",
                "message": f"{label} berada di {sm['temperature_c']}°C.",
            })
        if sm.get("media_errors", 0) > 0 or sm.get("critical_warning", 0) != 0:
            alerts.append({
                "id": f"ssd_smart_{idx}",
                "severity": "critical",
                "title": f"Peringatan SMART pada {label}",
                "message": "Segera backup data penting dan periksa tab Kesehatan PC di MyTools.",
            })

    for part in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(part.mountpoint)
            free_pct = 100.0 - usage.percent
            if free_pct < 10.0:
                letter = part.mountpoint.rstrip("\\")
                alerts.append({
                    "id": f"disk_low_{letter}",
                    "severity": "warning",
                    "title": f"Drive {letter} hampir penuh ({free_pct:.1f}% kosong)",
                    "message": f"Tersisa {usage.free / (1024**3):.1f} GB di Drive {letter}.",
                })
        except Exception:
            continue

    return {"ok": True, "count": len(alerts), "alerts": alerts}


def format_health_report_markdown(overview: dict[str, Any]) -> str:
    hw = overview.get("hardware") or {}
    audit = overview.get("audit") or {}
    bat = overview.get("battery") or {}
    gpu = overview.get("gpu") or {}
    aspm = overview.get("aspm") or {}
    lines = [
        f"# Laporan Kesehatan Laptop — {hw.get('manufacturer', '')} {hw.get('model', '')}".strip(),
        f"- Waktu Audit: {overview.get('generated_at', '')}",
        f"- Skor Kesehatan: **{audit.get('score', 0)}/100 ({audit.get('grade', '')})**",
        f"- OS: {hw.get('os', '')}",
        f"- BIOS: {hw.get('bios_vendor', '')} {hw.get('bios_version', '')}",
        f"- CPU: {hw.get('cpu_name', '')} ({hw.get('cpu_cores', 0)}C/{hw.get('cpu_threads', 0)}T)",
        f"- RAM: {hw.get('ram_total_gb', 0)} GB (@ {hw.get('ram_effective_speed_mts', 0)} MT/s)",
    ]
    if gpu.get("available"):
        lines.append(
            f"- GPU: {gpu.get('name')} (Driver {gpu.get('driver_version')}, Suhu {gpu.get('temperature_c')}°C, VRAM {gpu.get('vram_used_mb')}/{gpu.get('vram_total_mb')} MiB)"
        )
    if bat.get("present"):
        lines.append(
            f"- Baterai: {bat.get('name') or 'Laptop'} — Health {bat.get('health_pct')}% ({bat.get('full_charge_capacity_mwh')} / {bat.get('design_capacity_mwh')} mWh)"
        )
    lines.append(f"- PCIe ASPM (AC): {aspm.get('ac_label', '-')}")
    lines.append("")
    lines.append("## Storage & NVMe SMART")
    for d in (overview.get("storage") or {}).get("disks") or []:
        sm = d.get("smart") or {}
        letters = ", ".join(d.get("drive_letters") or []) or f"Disk {d.get('index')}"
        lines.append(
            f"- **{d.get('model')}** ({letters}, {d.get('size_gb')} GB, FW `{d.get('firmware')}`): "
            f"Status={sm.get('status_label')}, Suhu={sm.get('temperature_c')}°C, "
            f"TBW={sm.get('host_writes_tb')} TB, Jam Hidup={sm.get('power_on_hours')} jam, "
            f"Siklus Daya={sm.get('power_cycles')}, Unsafe Shutdowns={sm.get('unsafe_shutdowns')}, Media Errors={sm.get('media_errors')}"
        )
    lines.append("")
    lines.append("## Temuan & Rekomendasi")
    for f in audit.get("findings") or []:
        lines.append(f"- [{str(f.get('severity', '')).upper()}] **{f.get('title')}** — {f.get('detail')}")
    return "\n".join(lines) + "\n"
