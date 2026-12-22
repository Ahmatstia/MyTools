"use client";

import {
  Activity,
  AlertTriangle,
  BatteryCharging,
  Check,
  Cpu,
  Download,
  Gauge,
  HardDrive,
  Laptop,
  LoaderCircle,
  MemoryStick,
  Pause,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Thermometer,
  Trash2,
  Wifi,
  Wrench,
  Zap,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { StudioShell } from "@/components/studio-shell";
import { API, apiFetch } from "@/local-api";
import "./pc-health.css";

type SmartAttribute = {
  id: string;
  name: string;
  raw_hex: string;
  value: string;
  status: "ok" | "warn" | "bad";
};

type DiskSmart = {
  supported: boolean;
  protocol: string;
  status: "good" | "caution" | "bad";
  status_label: string;
  critical_warning?: number;
  warning_flags?: string[];
  temperature_c: number | null;
  temperature_sensors_c?: number[];
  available_spare_pct?: number;
  available_spare_threshold_pct?: number;
  percentage_used_pct?: number;
  health_pct: number | null;
  host_reads_gb?: number;
  host_reads_tb?: number;
  host_writes_gb?: number;
  host_writes_tb?: number;
  controller_busy_minutes?: number;
  power_cycles?: number;
  power_cycles_per_hour?: number;
  power_on_hours?: number;
  unsafe_shutdowns?: number;
  media_errors?: number;
  error_log_entries?: number;
  attributes: SmartAttribute[];
};

type PartitionInfo = {
  mount: string;
  fstype: string;
  total_gb: number;
  used_gb: number;
  free_gb: number;
  used_pct: number;
  free_pct: number;
};

type DiskInfo = {
  index: number;
  model: string;
  firmware: string;
  serial: string;
  size_gb: number;
  bus_type: string;
  media_type: string;
  windows_health: string;
  drive_letters: string[];
  partitions: PartitionInfo[];
  smart: DiskSmart;
};

type HardwareIdentity = {
  hostname: string;
  manufacturer: string;
  model: string;
  os: string;
  bios_vendor: string;
  bios_version: string;
  cpu_name: string;
  cpu_cores: number;
  cpu_threads: number;
  cpu_max_mhz: number;
  ram_total_gb: number;
  ram_modules: Array<{
    slot: string;
    capacity_gb: number;
    speed_mts: number;
    manufacturer: string;
    part_number: string;
  }>;
  ram_asymmetric: boolean;
  ram_effective_speed_mts: number;
  boot_time: string;
};

type BatteryHealth = {
  present: boolean;
  name: string | null;
  manufacturer: string | null;
  chemistry: string | null;
  design_capacity_mwh: number | null;
  full_charge_capacity_mwh: number | null;
  health_pct: number | null;
  wear_pct: number | null;
  cycle_count: number | null;
  percent: number | null;
  plugged_in: boolean | null;
  seconds_left: number | null;
};

type GpuInfo = {
  available: boolean;
  name?: string;
  driver_version?: string;
  temperature_c?: number | null;
  utilization_pct?: number;
  memory_util_pct?: number;
  vram_used_mb?: number;
  vram_total_mb?: number;
  vram_pct?: number;
  clock_gpu_mhz?: number | null;
  clock_mem_mhz?: number | null;
  pcie_gen?: string;
  pcie_width?: string;
  pstate?: string;
};

type AspmStatus = {
  supported: boolean;
  ac_index: number | null;
  dc_index: number | null;
  ac_label: string;
  dc_label: string;
  risky_for_nvme: boolean;
};

type SystemEvent = {
  time: string;
  timestamp: number;
  provider: string;
  event_id: number;
  level: string;
  severity: "critical" | "warning" | "info";
  title: string;
  explanation: string;
  raw_message: string;
};

type Finding = {
  severity: "critical" | "warning" | "tip" | "ok";
  category: string;
  title: string;
  detail: string;
  action?: string | null;
};

type HistoryEntry = {
  time: string;
  timestamp: number;
  score: number | null;
  gpu_temp_c: number | null;
  battery_health_pct: number | null;
  disks: Array<{
    index: number;
    model: string;
    health_pct: number | null;
    temp_c: number | null;
    host_writes_tb?: number | null;
    unsafe_shutdowns?: number | null;
    media_errors?: number | null;
  }>;
};

type HealthOverview = {
  generated_at: string;
  hardware: HardwareIdentity;
  storage: {
    disks: DiskInfo[];
    partitions: PartitionInfo[];
  };
  battery: BatteryHealth;
  gpu: GpuInfo;
  aspm: AspmStatus;
  events: SystemEvent[];
  cache: {
    outputs_mb: number;
    uploads_mb: number;
    profile_cache_mb: number;
    total_mb: number;
    total_files: number;
  };
  audit: {
    score: number;
    grade: string;
    grade_tone: "good" | "warn" | "bad";
    findings: Finding[];
  };
  history: HistoryEntry[];
};

type LiveTelemetry = {
  timestamp: number;
  time_label: string;
  uptime_seconds: number;
  source?: string;
  cpu: {
    percent: number;
    per_core: number[];
    freq_mhz: number;
    max_mhz: number;
    process_count: number;
  };
  ram: {
    used_gb: number;
    total_gb: number;
    available_gb: number;
    percent: number;
    swap_used_gb: number;
    swap_total_gb: number;
    swap_percent: number;
  };
  gpu: GpuInfo;
  disk_io: {
    active_pct?: number;
    per_disk?: Array<{ label: string; active_pct: number }>;
    read_mb_s: number;
    write_mb_s: number;
  };
  ssd_temps: Array<{
    index: number;
    model: string;
    letters: string[];
    temperature_c: number;
    health_pct: number | null;
  }>;
  network: {
    down_kb_s: number;
    up_kb_s: number;
    total_recv_gb: number;
    total_sent_gb: number;
  };
  battery_live: {
    present: boolean;
    percent: number | null;
    plugged_in: boolean | null;
  };
  top_processes: {
    by_ram: Array<{ pid: number; name: string; count?: number; memory_mb: number; cpu_pct: number }>;
    by_cpu: Array<{ pid: number; name: string; count?: number; memory_mb: number; cpu_pct: number }>;
  };
};

async function responseJson(response: Response) {
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || "Permintaan gagal. Coba lagi.");
  return body;
}

function formatUptime(sec?: number) {
  if (!sec || sec < 0) return "—";
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  if (d > 0) return `${d}h ${h}j ${m}m`;
  return `${h}j ${m}m`;
}

function formatSpeedKb(kb: number) {
  if (kb >= 1024) return `${(kb / 1024).toFixed(2)} MB/s`;
  return `${kb.toFixed(1)} KB/s`;
}

function tempTone(temp: number | null | undefined, warnAt = 60, hotAt = 75) {
  if (temp == null) return "cool";
  if (temp >= hotAt) return "hot";
  if (temp >= warnAt) return "warm";
  return "cool";
}

function Sparkline({ values, max = 100, color = "#0d9488" }: { values: number[]; max?: number; color?: string }) {
  const w = 220;
  const h = 62;
  const data = values.length >= 2 ? values : [0, ...(values.length ? values : [0])];
  const peak = Math.max(max, ...data, 1);
  const pts = data.map((v, idx) => {
    const x = (idx / Math.max(1, data.length - 1)) * w;
    const y = h - 4 - (Math.max(0, v) / peak) * (h - 8);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const line = pts.join(" ");
  const area = `0,${h} ${line} ${w},${h}`;
  return (
    <svg className="pch-sparkline" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" aria-hidden="true">
      <line x1="0" y1={h * 0.5} x2={w} y2={h * 0.5} stroke="#e2e8f0" strokeWidth="1" strokeDasharray="3 3" />
      <polygon points={area} fill={color} fillOpacity="0.16" />
      <polyline points={line} fill="none" stroke={color} strokeWidth="2.1" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

export default function PcHealthPage() {
  const [overview, setOverview] = useState<HealthOverview | null>(null);
  const [live, setLive] = useState<LiveTelemetry | null>(null);
  const [liveEnabled, setLiveEnabled] = useState(true);
  const [selectedDiskIdx, setSelectedDiskIdx] = useState<number | null>(null);
  const [procTab, setProcTab] = useState<"ram" | "cpu">("ram");

  const [cpuSeries, setCpuSeries] = useState<number[]>([]);
  const [ramSeries, setRamSeries] = useState<number[]>([]);
  const [gpuTempSeries, setGpuTempSeries] = useState<number[]>([]);
  const [diskIoSeries, setDiskIoSeries] = useState<number[]>([]);

  const [loadingOverview, setLoadingOverview] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [fixingAspm, setFixingAspm] = useState(false);
  const [cleaningCache, setCleaningCache] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  const loadOverview = useCallback(async (force = false, saveSnapshot = false) => {
    setError("");
    if (force || saveSnapshot) setRefreshing(true);
    try {
      const url = `${API}/api/pc-health/overview?force=${force ? "1" : "0"}&snapshot=${saveSnapshot ? "1" : "0"}`;
      const data: HealthOverview = await responseJson(await apiFetch(url, { cache: "no-store" }));
      setOverview(data);
      setSelectedDiskIdx((prev) => {
        if (prev !== null && data.storage.disks.some((d) => d.index === prev)) return prev;
        return data.storage.disks[0]?.index ?? null;
      });
      if (saveSnapshot) {
        setNotice(`Snapshot kesehatan & SMART tersimpan (${data.generated_at}).`);
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Gagal membaca status kesehatan laptop.");
    } finally {
      setLoadingOverview(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    loadOverview(false, false);
  }, [loadOverview]);

  useEffect(() => {
    if (!liveEnabled) return;
    let active = true;
    const poll = async () => {
      try {
        const snap: LiveTelemetry = await responseJson(await apiFetch(API + "/api/pc-health/live", { cache: "no-store" }));
        if (!active) return;
        setLive(snap);
        setCpuSeries((prev) => [...prev.slice(-59), snap.cpu.percent]);
        setRamSeries((prev) => [...prev.slice(-59), snap.ram.percent]);
        if (snap.gpu.available && snap.gpu.temperature_c != null) {
          setGpuTempSeries((prev) => [...prev.slice(-59), snap.gpu.temperature_c!]);
        }
        setDiskIoSeries((prev) => [...prev.slice(-59), snap.disk_io.active_pct ?? (snap.disk_io.read_mb_s + snap.disk_io.write_mb_s)]);
      } catch {
        // Keep last good sample on transient poll failure
      }
    };
    poll();
    const timer = window.setInterval(poll, 1000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [liveEnabled]);

  async function handleFixPcieAspm() {
    setError("");
    setNotice("");
    setFixingAspm(true);
    try {
      const res = await responseJson(await apiFetch(API + "/api/pc-health/fix-pcie-aspm", { method: "POST" }));
      setNotice(res.message || "Pengaturan PCIe ASPM berhasil diperbarui.");
      await loadOverview(true, false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Gagal mengubah pengaturan PCIe ASPM.");
    } finally {
      setFixingAspm(false);
    }
  }

  async function handleCleanCache() {
    setError("");
    setNotice("");
    setCleaningCache(true);
    try {
      const res = await responseJson(await apiFetch(API + "/api/pc-health/clean-cache", { method: "POST" }));
      setNotice(`Cache lokal MyTools dibersihkan: ${res.freed_mb} MB (${res.removed_files} file lama dihapus).`);
      await loadOverview(true, false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Gagal membersihkan cache MyTools.");
    } finally {
      setCleaningCache(false);
    }
  }

  const disks = overview?.storage.disks ?? [];
  const selectedDisk = disks.find((d) => d.index === selectedDiskIdx) ?? disks[0] ?? null;
  const liveSsdTempMap = new Map((live?.ssd_temps ?? []).map((t) => [t.index, t.temperature_c]));
  const activeGpu = live?.gpu?.available ? live.gpu : overview?.gpu;

  const score = overview?.audit.score ?? 0;
  const ringCircumference = 2 * Math.PI * 41;
  const ringOffset = ringCircumference * (1 - Math.max(0, Math.min(100, score)) / 100);
  const ringColor =
    overview?.audit.grade_tone === "good"
      ? "#0d9488"
      : overview?.audit.grade_tone === "warn"
      ? "#f59e0b"
      : "#dc2626";

  return (
    <StudioShell
      activeTool="pc-health"
      category="Sistem & Keamanan"
      title="Kesehatan & Monitor PC"
      description="Diagnostik menyeluruh khusus laptopmu: NVMe SMART live ala CrystalDiskInfo (tanpa UAC), monitor CPU/RAM/GPU real-time, kesehatan baterai, dan radar log error SSD Windows."
      maxWidth="wide"
    >
      <div className="pch-grid">
        {error && <div className="error-box" role="alert" style={{ marginTop: 0 }}>{error}</div>}
        {notice && (
          <div className="success-box" style={{ marginTop: 0 }}>
            <Check size={14} style={{ verticalAlign: "-2px", marginRight: 6 }} />
            {notice}
          </div>
        )}

        {/* 1. Hero: Skor Kesehatan + Identitas Laptop */}
        <section className="pch-hero" aria-label="Ringkasan kesehatan perangkat">
          <div className="pch-score-ring">
            <svg viewBox="0 0 98 98">
              <circle cx="49" cy="49" r="41" fill="none" stroke="#e2e8f0" strokeWidth="8" />
              <circle
                cx="49"
                cy="49"
                r="41"
                fill="none"
                stroke={overview ? ringColor : "#cbd5e1"}
                strokeWidth="8"
                strokeLinecap="round"
                strokeDasharray={ringCircumference}
                strokeDashoffset={overview ? ringOffset : ringCircumference}
              />
            </svg>
            <div className="pch-score-ring-center">
              <span className="pch-score-num">{overview ? score : "…"}</span>
              <span className="pch-score-sub">Skor PC</span>
            </div>
          </div>

          <div className="pch-identity">
            <div className="pch-identity-top">
              <h2>
                {overview
                  ? `${overview.hardware.manufacturer} ${overview.hardware.model}`
                  : "Memindai perangkat keras laptop…"}
              </h2>
              {overview && (
                <span className={`pch-grade-pill ${overview.audit.grade_tone}`}>
                  {overview.audit.grade}
                </span>
              )}
            </div>
            {overview && (
              <div className="pch-spec-pills">
                <span className="pch-spec-pill">
                  <Cpu size={13} />
                  {overview.hardware.cpu_name} ({overview.hardware.cpu_cores}C/{overview.hardware.cpu_threads}T)
                </span>
                {activeGpu?.available && (
                  <span className="pch-spec-pill">
                    <Gauge size={13} />
                    {activeGpu.name} · Driver {activeGpu.driver_version}
                  </span>
                )}
                <span className="pch-spec-pill">
                  <MemoryStick size={13} />
                  {overview.hardware.ram_total_gb} GB RAM @ {overview.hardware.ram_effective_speed_mts || "—"} MT/s
                </span>
                <span className="pch-spec-pill">
                  <Laptop size={13} />
                  BIOS {overview.hardware.bios_version || "—"} · Uptime {formatUptime(live?.uptime_seconds)}
                </span>
              </div>
            )}
          </div>

          <div className="pch-hero-actions">
            <button
              type="button"
              className="primary-button"
              onClick={() => loadOverview(true, false)}
              disabled={refreshing || loadingOverview}
              style={{ minHeight: 38, fontSize: 12.5 }}
            >
              {refreshing || loadingOverview ? <LoaderCircle size={15} className="spin" /> : <RefreshCw size={15} />}
              {refreshing ? "Memindai…" : "Audit Ulang Sekarang"}
            </button>
            <div className="pch-hero-actions-row">
              <button
                type="button"
                className="secondary-button"
                style={{ flex: 1, minHeight: 34, padding: "5px 9px", fontSize: 11.5 }}
                onClick={() => loadOverview(true, true)}
                disabled={refreshing}
                title="Simpan titik riwayat SMART & skor hari ini"
              >
                <Activity size={13} />Snapshot
              </button>
              <a
                className="secondary-button"
                style={{ flex: 1, minHeight: 34, padding: "5px 9px", fontSize: 11.5 }}
                href={API + "/api/pc-health/report?format=md"}
              >
                <Download size={13} />Laporan
              </a>
            </div>
          </div>
        </section>

        {/* 2. Live Telemetry Strip */}
        <section style={{ display: "grid", gap: 10 }} aria-label="Monitor real-time">
          <div className="pch-live-bar">
            <span className="pch-live-indicator">
              <span className={`pch-pulse-dot${liveEnabled ? "" : " paused"}`} />
              {liveEnabled
                ? `Monitor Real-Time Aktif · 1 detik (${live?.source || "Windows PDH"})${live ? ` · ${live.time_label}` : ""}`
                : "Monitor Real-Time Dijeda"}
            </span>
            <button
              type="button"
              className="secondary-button"
              style={{ minHeight: 32, padding: "4px 12px", fontSize: 12 }}
              onClick={() => setLiveEnabled((cur) => !cur)}
            >
              {liveEnabled ? <Pause size={13} /> : <Play size={13} />}
              {liveEnabled ? "Jeda Live" : "Lanjutkan Live"}
            </button>
          </div>

          <div className="pch-live-grid">
            {/* CPU */}
            <div className="pch-live-card">
              <div className="pch-live-head">
                <span className="pch-live-label"><Cpu size={13} />CPU</span>
                <span className="pch-live-sub">{live ? `${(live.cpu.freq_mhz / 1000).toFixed(2)} GHz` : "—"}</span>
              </div>
              <div className="pch-live-big">{live ? `${live.cpu.percent.toFixed(1)}%` : "—"}</div>
              <Sparkline values={cpuSeries} max={100} color="#0d9488" />
              {live && live.cpu.per_core.length > 0 && (
                <div className="pch-core-bars" title="Beban per thread CPU">
                  {live.cpu.per_core.slice(0, 12).map((val, idx) => (
                    <div className="pch-core-cell" key={idx} title={`Thread ${idx + 1}: ${val}%`}>
                      <div className="pch-core-fill" style={{ height: `${Math.max(6, Math.min(100, val))}%` }} />
                    </div>
                  ))}
                </div>
              )}
              <span className="pch-live-sub">{live ? `${live.cpu.process_count} proses aktif` : "Membaca sensor CPU…"}</span>
            </div>

            {/* RAM */}
            <div className="pch-live-card">
              <div className="pch-live-head">
                <span className="pch-live-label"><MemoryStick size={13} />RAM</span>
                <span className="pch-live-sub">{live ? `${live.ram.used_gb} / ${live.ram.total_gb} GB` : "—"}</span>
              </div>
              <div className="pch-live-big">{live ? `${live.ram.percent.toFixed(1)}%` : "—"}</div>
              <Sparkline values={ramSeries} max={100} color="#0284c7" />
              <span className="pch-live-sub">
                {live
                  ? `Tersedia ${live.ram.available_gb} GB · Swap ${live.ram.swap_used_gb}/${live.ram.swap_total_gb} GB`
                  : "Membaca memori…"}
              </span>
            </div>

            {/* GPU */}
            <div className="pch-live-card">
              <div className="pch-live-head">
                <span className="pch-live-label"><Thermometer size={13} />GPU Diskrit (RTX)</span>
                {activeGpu?.available && activeGpu.temperature_c != null && (
                  <span className={`pch-temp-badge ${tempTone(activeGpu.temperature_c, 75, 85)}`}>
                    {activeGpu.temperature_c}°C
                  </span>
                )}
              </div>
              <div className="pch-live-big">
                {activeGpu?.available ? `${activeGpu.utilization_pct ?? 0}%` : "Tidak ada"}
              </div>
              <Sparkline values={gpuTempSeries} max={95} color="#ea580c" />
              <span className="pch-live-sub">
                {activeGpu?.available
                  ? `VRAM ${activeGpu.vram_used_mb} / ${activeGpu.vram_total_mb} MiB · PCIe Gen${activeGpu.pcie_gen} x${activeGpu.pcie_width} · ${activeGpu.pstate}`
                  : "GPU diskrit tidak terdeteksi"}
              </span>
            </div>

            {/* Disk I/O & Network */}
            <div className="pch-live-card">
              <div className="pch-live-head">
                <span className="pch-live-label"><Wifi size={13} />Disk Aktif &amp; Jaringan</span>
                <span className="pch-live-sub">
                  {live?.ssd_temps.map((s) => `${s.letters[0] || `D${s.index}`} ${s.temperature_c}°C`).join(" · ") || ""}
                </span>
              </div>
              <div className="pch-live-big">
                {live ? `${(live.disk_io.active_pct ?? 0).toFixed(0)}%` : "—"}
              </div>
              <Sparkline values={diskIoSeries} max={100} color="#7c3aed" />
              <span className="pch-live-sub">
                {live
                  ? `${live.disk_io.per_disk && live.disk_io.per_disk.length > 0 ? live.disk_io.per_disk.map((d) => `${d.label} ${Math.round(d.active_pct)}%`).join(" · ") + " · " : ""}R ${live.disk_io.read_mb_s} · W ${live.disk_io.write_mb_s} MB/s · ↓ ${formatSpeedKb(live.network.down_kb_s)} ↑ ${formatSpeedKb(live.network.up_kb_s)}`
                  : "Menghitung laju I/O…"}
              </span>
            </div>
          </div>
        </section>

        {/* 3. CrystalDiskInfo-Class NVMe SMART Inspector */}
        <section className="pch-card" aria-label="Inspektor SMART NVMe ala CrystalDiskInfo">
          <div className="pch-card-head">
            <div>
              <h3><HardDrive size={17} color="var(--accent)" />NVMe SMART Inspector (Live · Tanpa UAC)</h3>
              <p>
                Membaca langsung register <strong>NVMe SMART Health Log Page 0x02</strong> bawaan driver Windows — suhu, kesehatan sel NAND, TBW, jam hidup, siklus daya, dan error media real-time seperti CrystalDiskInfo.
              </p>
            </div>
          </div>

          {disks.length > 0 && (
            <div className="pch-disk-tabs" role="tablist" aria-label="Pilih SSD fisik">
              {disks.map((disk) => {
                const liveTemp = liveSsdTempMap.get(disk.index) ?? disk.smart.temperature_c;
                const isSelected = selectedDisk?.index === disk.index;
                return (
                  <button
                    key={disk.index}
                    type="button"
                    role="tab"
                    aria-selected={isSelected}
                    className={`pch-disk-tab${isSelected ? " active" : ""}`}
                    onClick={() => setSelectedDiskIdx(disk.index)}
                  >
                    <span className={`pch-cdi-pill ${disk.smart.status}`}>
                      <small>{disk.smart.status === "good" ? "GOOD" : disk.smart.status === "caution" ? "CAUTION" : "BAD"}</small>
                      <strong>{disk.smart.health_pct != null ? `${disk.smart.health_pct}%` : "OK"}</strong>
                    </span>
                    <span className="pch-disk-tab-meta">
                      <strong>{disk.drive_letters.join(", ") || `Disk ${disk.index}`} · {disk.model}</strong>
                      <span>
                        {disk.size_gb} GB · {disk.bus_type} · {liveTemp != null ? `${liveTemp}°C` : "Suhu N/A"}
                      </span>
                    </span>
                  </button>
                );
              })}
            </div>
          )}

          {selectedDisk && (
            <>
              {(() => {
                const sm = selectedDisk.smart;
                const liveTemp = liveSsdTempMap.get(selectedDisk.index) ?? sm.temperature_c;
                const tTone = tempTone(liveTemp, 60, 72);
                return (
                  <>
                    <div className="pch-cdi-banner">
                      <div className={`pch-cdi-big-box ${sm.status}`}>
                        <span>Kesehatan</span>
                        <strong>{sm.health_pct != null ? `${sm.health_pct}%` : sm.status_label}</strong>
                        <span>{sm.status === "good" ? "Baik (Good)" : sm.status === "caution" ? "Perhatian" : "Kritis"}</span>
                      </div>

                      <div className={`pch-cdi-big-box temp-${tTone}`}>
                        <span>Suhu SSD</span>
                        <strong>{liveTemp != null ? `${liveTemp} °C` : "N/A"}</strong>
                        <span>{tTone === "cool" ? "Normal" : tTone === "warm" ? "Hangat" : "Panas!"}</span>
                      </div>

                      <div className="pch-cdi-info">
                        <h4>{selectedDisk.model} ({selectedDisk.size_gb} GB)</h4>
                        <div className="pch-cdi-kv">
                          <span>Partisi: <code>{selectedDisk.drive_letters.join(", ") || "—"}</code></span>
                          <span>Firmware: <code>{selectedDisk.firmware || "—"}</code></span>
                          <span>Antarmuka: <code>{selectedDisk.bus_type} ({sm.protocol})</code></span>
                          <span>Serial: <code>{selectedDisk.serial || "—"}</code></span>
                        </div>
                      </div>
                    </div>

                    {sm.supported && (
                      <div className="pch-smart-tiles">
                        <div className="pch-smart-tile">
                          <span>Total Host Reads</span>
                          <strong>{sm.host_reads_tb} TB</strong>
                          <small>{sm.host_reads_gb?.toLocaleString("id-ID")} GB</small>
                        </div>
                        <div className="pch-smart-tile">
                          <span>Total Writes (TBW)</span>
                          <strong>{sm.host_writes_tb} TB</strong>
                          <small>{sm.host_writes_gb?.toLocaleString("id-ID")} GB</small>
                        </div>
                        <div className="pch-smart-tile">
                          <span>Jam Hidup</span>
                          <strong>{sm.power_on_hours?.toLocaleString("id-ID")} jam</strong>
                          <small>≈ {Math.round((sm.power_on_hours || 0) / 24)} hari</small>
                        </div>
                        <div className={`pch-smart-tile${(sm.power_cycles_per_hour || 0) >= 25 ? " warn" : ""}`}>
                          <span>Siklus Daya</span>
                          <strong>{sm.power_cycles?.toLocaleString("id-ID")}×</strong>
                          <small>{sm.power_cycles_per_hour}/jam</small>
                        </div>
                        <div className="pch-smart-tile">
                          <span>Available Spare</span>
                          <strong>{sm.available_spare_pct}%</strong>
                          <small>Ambang {sm.available_spare_threshold_pct}%</small>
                        </div>
                        <div className={`pch-smart-tile${(sm.media_errors || 0) > 0 ? " bad" : (sm.unsafe_shutdowns || 0) >= 50 ? " warn" : ""}`}>
                          <span>Media Errors / Mati Paksa</span>
                          <strong>{sm.media_errors} / {sm.unsafe_shutdowns}×</strong>
                          <small>Critical Warning: {sm.critical_warning}</small>
                        </div>
                      </div>
                    )}

                    {/* Partition Capacity Bars on this Disk */}
                    {selectedDisk.partitions.length > 0 && (
                      <div style={{ display: "grid", gap: 10 }}>
                        {selectedDisk.partitions.map((part) => (
                          <div className="pch-part-bar-wrap" key={part.mount}>
                            <div className="pch-part-bar-head">
                              <span>Partisi {part.mount} ({part.fstype})</span>
                              <span>
                                Terpakai {part.used_gb} / {part.total_gb} GB · <strong>Sisa {part.free_gb} GB ({part.free_pct}%)</strong>
                              </span>
                            </div>
                            <div className="pch-bar-track">
                              <div
                                className={`pch-bar-fill${part.free_pct < 10 ? " bad" : part.free_pct < 20 ? " warn" : ""}`}
                                style={{ width: `${Math.min(100, part.used_pct)}%` }}
                              />
                            </div>
                          </div>
                        ))}
                      </div>
                    )}

                    {/* Raw SMART Attributes Table */}
                    {sm.attributes.length > 0 && (
                      <div className="pch-table-wrap">
                        <table className="pch-table">
                          <thead>
                            <tr>
                              <th style={{ width: 52 }}>Status</th>
                              <th style={{ width: 52 }}>ID</th>
                              <th>Nama Atribut SMART</th>
                              <th>Nilai Terbaca</th>
                              <th style={{ width: 140 }}>Raw Hex</th>
                            </tr>
                          </thead>
                          <tbody>
                            {sm.attributes.map((attr) => (
                              <tr key={attr.id}>
                                <td><span className={`pch-status-dot ${attr.status}`} title={attr.status} /></td>
                                <td><code>{attr.id}</code></td>
                                <td><strong>{attr.name}</strong></td>
                                <td>{attr.value}</td>
                                <td><code>{attr.raw_hex}</code></td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </>
                );
              })()}
            </>
          )}
        </section>

        {/* 4. Diagnostics + Battery + PCIe ASPM + Cache Cleaner */}
        <div className="pch-two-col">
          {/* Left Column: Audit Findings + Windows Event Watchdog */}
          <div style={{ display: "grid", gap: 20 }}>
            <section className="pch-card">
              <div className="pch-card-head">
                <div>
                  <h3><ShieldCheck size={17} color="var(--accent)" />Diagnosa &amp; Rekomendasi Personal</h3>
                  <p>Analisis otomatis berdasarkan data SMART, Event Viewer, manajemen daya PCIe, kapasitas, dan suhu laptopmu.</p>
                </div>
              </div>

              <div className="pch-findings-list">
                {(overview?.audit.findings ?? []).map((f, idx) => (
                  <div className={`pch-finding ${f.severity}`} key={`${f.title}-${idx}`}>
                    <div className="pch-finding-head">
                      <span className="pch-finding-cat">{f.category}</span>
                      {f.action === "fix_pcie_aspm" && overview?.aspm.risky_for_nvme && (
                        <button
                          type="button"
                          className="primary-button"
                          style={{ width: "auto", minHeight: 30, padding: "4px 11px", fontSize: 11.5 }}
                          onClick={handleFixPcieAspm}
                          disabled={fixingAspm}
                        >
                          {fixingAspm ? <LoaderCircle size={13} className="spin" /> : <Wrench size={13} />}
                          Matikan Hemat Daya PCIe (AC)
                        </button>
                      )}
                      {f.action === "clean_cache" && (
                        <button
                          type="button"
                          className="secondary-button"
                          style={{ minHeight: 30, padding: "4px 11px", fontSize: 11.5 }}
                          onClick={handleCleanCache}
                          disabled={cleaningCache}
                        >
                          {cleaningCache ? <LoaderCircle size={13} className="spin" /> : <Trash2 size={13} />}
                          Bersihkan Cache MyTools
                        </button>
                      )}
                    </div>
                    <strong>{f.title}</strong>
                    <p>{f.detail}</p>
                  </div>
                ))}
              </div>
            </section>

            {/* Windows Event Log Watchdog */}
            <section className="pch-card">
              <div className="pch-card-head">
                <div>
                  <h3><ShieldAlert size={17} color="var(--accent)" />Radar Log Disk, NVMe &amp; Crash Windows (14 Hari)</h3>
                  <p>Otomatis memantau Event ID 157 (disk terputus), 51/50 (error I/O &amp; NTFS), 129 (NVMe reset), 41 (mati mendadak), dan BSOD.</p>
                </div>
              </div>

              {overview && overview.events.length > 0 ? (
                <div className="pch-events-list">
                  {overview.events.map((ev, idx) => (
                    <div className={`pch-event-item ${ev.severity}`} key={`${ev.timestamp}-${ev.event_id}-${idx}`}>
                      <div className="pch-event-head">
                        <strong>
                          <AlertTriangle size={13} style={{ verticalAlign: "-2px", marginRight: 5 }} />
                          {ev.title} ({ev.provider} · ID {ev.event_id})
                        </strong>
                        <span>{ev.time}</span>
                      </div>
                      <p>{ev.explanation}</p>
                      {ev.raw_message && <div className="pch-event-raw">{ev.raw_message}</div>}
                    </div>
                  ))}
                </div>
              ) : (
                <div className="success-box" style={{ marginTop: 0 }}>
                  <Check size={14} style={{ verticalAlign: "-2px", marginRight: 6 }} />
                  Bersih! Tidak ada peringatan disk, NVMe reset, atau crash Windows dalam 14 hari terakhir.
                </div>
              )}
            </section>
          </div>

          {/* Right Column: Battery + PCIe ASPM + Top Processes + Cache + History */}
          <div style={{ display: "grid", gap: 20 }}>
            {/* Battery Health */}
            <section className="pch-card">
              <div className="pch-card-head">
                <div>
                  <h3><BatteryCharging size={17} color="var(--accent)" />Kesehatan Baterai</h3>
                  <p>Data kapasitas asli dari laporan perangkat keras Windows (<code>powercfg</code>).</p>
                </div>
              </div>

              {overview?.battery.present ? (
                <>
                  <div className="pch-part-bar-wrap">
                    <div className="pch-part-bar-head">
                      <span>
                        Daya Saat Ini: <strong>{live?.battery_live.percent ?? overview.battery.percent}%</strong>
                      </span>
                      <span>{(live?.battery_live.plugged_in ?? overview.battery.plugged_in) ? "⚡ Tercolok Charger" : "🔋 Mode Baterai"}</span>
                    </div>
                    <div className="pch-bar-track">
                      <div className="pch-bar-fill" style={{ width: `${live?.battery_live.percent ?? overview.battery.percent ?? 0}%` }} />
                    </div>
                  </div>

                  <div className="pch-mini-kv-grid">
                    <div className="pch-mini-kv">
                      <span>Battery Health</span>
                      <strong>
                        {overview.battery.health_pct != null ? `${overview.battery.health_pct}%` : "N/A"}
                      </strong>
                    </div>
                    <div className="pch-mini-kv">
                      <span>Keausan (Wear Level)</span>
                      <strong>
                        {overview.battery.wear_pct != null ? `${overview.battery.wear_pct}%` : "N/A"}
                      </strong>
                    </div>
                    <div className="pch-mini-kv">
                      <span>Kapasitas Desain</span>
                      <strong>
                        {overview.battery.design_capacity_mwh ? `${overview.battery.design_capacity_mwh.toLocaleString("id-ID")} mWh` : "—"}
                      </strong>
                    </div>
                    <div className="pch-mini-kv">
                      <span>Kapasitas Penuh Kini</span>
                      <strong>
                        {overview.battery.full_charge_capacity_mwh ? `${overview.battery.full_charge_capacity_mwh.toLocaleString("id-ID")} mWh` : "—"}
                      </strong>
                    </div>
                    <div className="pch-mini-kv">
                      <span>Model &amp; Pabrikan</span>
                      <strong>{[overview.battery.name, overview.battery.manufacturer].filter(Boolean).join(" · ") || "—"}</strong>
                    </div>
                    <div className="pch-mini-kv">
                      <span>Kimia / Siklus</span>
                      <strong>
                        {overview.battery.chemistry || "Li-Ion"}
                        {overview.battery.cycle_count ? ` · ${overview.battery.cycle_count}x` : ""}
                      </strong>
                    </div>
                  </div>
                </>
              ) : (
                <p className="field-hint" style={{ margin: 0 }}>Baterai tidak terdeteksi (mode PC desktop).</p>
              )}
            </section>

            {/* PCIe ASPM & Stabilitas NVMe */}
            {overview?.aspm.supported && (
              <section className="pch-card">
                <div className="pch-card-head">
                  <div>
                    <h3><Zap size={17} color="var(--accent)" />Stabilitas PCIe NVMe (ASPM)</h3>
                    <p>Mencegah SSD NVMe kedua masuk deep-sleep lalu tiba-tiba hilang dari Windows.</p>
                  </div>
                </div>
                <div className="pch-mini-kv-grid">
                  <div className="pch-mini-kv">
                    <span>Saat Colok Charger (AC)</span>
                    <strong>{overview.aspm.ac_label}</strong>
                  </div>
                  <div className="pch-mini-kv">
                    <span>Saat Mode Baterai (DC)</span>
                    <strong>{overview.aspm.dc_label}</strong>
                  </div>
                </div>
                <button
                  type="button"
                  className={overview.aspm.risky_for_nvme ? "primary-button" : "secondary-button"}
                  onClick={handleFixPcieAspm}
                  disabled={fixingAspm || overview.aspm.ac_index === 0}
                >
                  {fixingAspm ? <LoaderCircle size={15} className="spin" /> : overview.aspm.ac_index === 0 ? <Check size={15} /> : <Wrench size={15} />}
                  {overview.aspm.ac_index === 0
                    ? "PCIe AC Sudah Optimal (Off)"
                    : "Atur PCIe AC → Off (1-Klik Stabilkan SSD)"}
                </button>
              </section>
            )}

            {/* Top Processes */}
            <section className="pch-card">
              <div className="pch-card-head">
                <div>
                  <h3><Activity size={17} color="var(--accent)" />Proses Terberat (Live)</h3>
                  <p>Cepat kenali aplikasi yang menyedot RAM atau CPU tertinggi.</p>
                </div>
                <div className="pch-tab-pills">
                  <button type="button" className={`pch-tab-pill${procTab === "ram" ? " active" : ""}`} onClick={() => setProcTab("ram")}>RAM</button>
                  <button type="button" className={`pch-tab-pill${procTab === "cpu" ? " active" : ""}`} onClick={() => setProcTab("cpu")}>CPU</button>
                </div>
              </div>

              <div className="pch-table-wrap">
                <table className="pch-table">
                  <thead>
                    <tr>
                      <th>Aplikasi</th>
                      <th style={{ width: 92 }}>RAM</th>
                      <th style={{ width: 72 }}>CPU</th>
                    </tr>
                  </thead>
                  <tbody>
                    {((procTab === "ram" ? live?.top_processes.by_ram : live?.top_processes.by_cpu) ?? []).map((p) => (
                      <tr key={`${p.pid}-${p.name}`}>
                        <td>
                          <strong>{p.name}</strong>{" "}
                          <span style={{ color: "var(--muted)", fontSize: 10.5 }}>
                            {p.count && p.count > 1 ? `(${p.count} proses)` : `#${p.pid}`}
                          </span>
                        </td>
                        <td>{p.memory_mb >= 1024 ? `${(p.memory_mb / 1024).toFixed(2)} GB` : `${p.memory_mb} MB`}</td>
                        <td>{p.cpu_pct}%</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>

            {/* MyTools Cache Cleaner */}
            {overview && (
              <section className="pch-card">
                <div className="pch-card-head">
                  <div>
                    <h3><Trash2 size={17} color="var(--accent)" />Perawatan Cache Lokal MyTools</h3>
                    <p>Bersihkan file hasil sementara lama milik MyTools tanpa menyentuh file pribadimu.</p>
                  </div>
                </div>
                <div className="pch-mini-kv-grid">
                  <div className="pch-mini-kv">
                    <span>Total Cache MyTools</span>
                    <strong>{overview.cache.total_mb} MB</strong>
                  </div>
                  <div className="pch-mini-kv">
                    <span>Output / Upload / Profil</span>
                    <strong>{overview.cache.outputs_mb} / {overview.cache.uploads_mb} / {overview.cache.profile_cache_mb} MB</strong>
                  </div>
                </div>
                <button
                  type="button"
                  className="secondary-button"
                  onClick={handleCleanCache}
                  disabled={cleaningCache}
                >
                  {cleaningCache ? <LoaderCircle size={15} className="spin" /> : <Trash2 size={15} />}
                  {cleaningCache ? "Membersihkan…" : "Bersihkan Cache Lama MyTools"}
                </button>
              </section>
            )}
          </div>
        </div>

        {/* 5. Riwayat Snapshot SMART & Kesehatan */}
        {overview && overview.history.length > 0 && (
          <section className="pch-card" aria-label="Riwayat audit kesehatan laptop">
            <div className="pch-card-head">
              <div>
                <h3><Activity size={17} color="var(--accent)" />Riwayat Tren Kesehatan &amp; SMART ({overview.history.length} Snapshot)</h3>
                <p>Tersimpan otomatis di <code>data/pc_health_history.json</code> untuk memantau perubahan suhu, baterai, dan TBW SSD dari waktu ke waktu.</p>
              </div>
            </div>
            <div className="pch-table-wrap">
              <table className="pch-table">
                <thead>
                  <tr>
                    <th>Waktu</th>
                    <th>Skor</th>
                    <th>GPU</th>
                    <th>Baterai</th>
                    <th>Ringkasan SSD (Health · Suhu · TBW)</th>
                  </tr>
                </thead>
                <tbody>
                  {[...overview.history].reverse().slice(0, 10).map((entry) => (
                    <tr key={entry.timestamp + "-" + entry.time}>
                      <td><code>{entry.time}</code></td>
                      <td><strong>{entry.score ?? "—"}/100</strong></td>
                      <td>{entry.gpu_temp_c != null ? `${entry.gpu_temp_c}°C` : "—"}</td>
                      <td>{entry.battery_health_pct != null ? `${entry.battery_health_pct}%` : "—"}</td>
                      <td>
                        {entry.disks
                          .map((d) => `${d.model}: ${d.health_pct ?? "?"}% · ${d.temp_c ?? "?"}°C · ${d.host_writes_tb ?? "?"} TB`)
                          .join(" | ")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}
      </div>
    </StudioShell>
  );
}
