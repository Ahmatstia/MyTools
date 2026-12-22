"use client";

import {
  ArrowDownToLine,
  Check,
  Copy,
  ExternalLink,
  Globe,
  LoaderCircle,
  Plus,
  Puzzle,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Smartphone,
  X,
} from "lucide-react";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { StudioShell } from "@/components/studio-shell";
import { API, apiFetch } from "@/local-api";
import "./adblock.css";

type BlocklistSource = {
  id: string;
  name: string;
  description: string;
  count: number;
  updated_at: string | null;
};

type AdBlockConfig = {
  enabled: boolean;
  block_ads: boolean;
  block_popups: boolean;
  block_overlays: boolean;
  block_hex_domains: boolean;
  auto_sync: boolean;
  auto_sync_interval_days: number;
  last_auto_sync_at: string | null;
  auto_sync_due: boolean;
  custom_block: string[];
  whitelist: string[];
  builtin_count: number;
  community_count: number;
  total_active_domains: number;
  sources: BlocklistSource[];
  stats: {
    total_blocked_ads: number;
    total_blocked_popups: number;
    total_sessions: number;
  };
  extension_path: string;
  extension_ready: boolean;
};

type BlockedDomainEntry = {
  domain: string;
  reason: string;
  count: number;
};

type VideoCandidate = {
  url: string;
  type: string;
  status: number;
  size?: number;
};

type SafeBrowserSession = {
  id: string;
  state: "queued" | "opening" | "active" | "closed" | "failed";
  message: string;
  current_url: string;
  page_title: string;
  blocked_ads: number;
  blocked_popups: number;
  recent_blocked: BlockedDomainEntry[];
  candidates: VideoCandidate[];
};

async function responseJson(response: Response) {
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || "Permintaan gagal. Coba lagi.");
  return body;
}

const REASON_LABELS: Record<string, string> = {
  custom_block: "Blokir Kustom",
  hex_ad_domain: "Domain Hex Iklan",
  builtin_ad_domain: "Jaringan Iklan",
  community_list: "Daftar Komunitas",
  ad_path_pattern: "Pola URL Iklan",
  popup_tab: "Tab Pop-up",
  hijack_redirect: "Redirect Iklan",
  whitelisted: "Diizinkan (Whitelist)",
  allowed: "Diizinkan",
};

export default function AdBlockPage() {
  const [config, setConfig] = useState<AdBlockConfig | null>(null);
  const [targetUrl, setTargetUrl] = useState("");
  const [session, setSession] = useState<SafeBrowserSession | null>(null);
  const [launching, setLaunching] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [exportingExt, setExportingExt] = useState(false);
  const [downloadingUrl, setDownloadingUrl] = useState<string | null>(null);

  const [newBlockDomain, setNewBlockDomain] = useState("");
  const [newWhiteDomain, setNewWhiteDomain] = useState("");
  const [testInput, setTestInput] = useState("");
  const [testResult, setTestResult] = useState<{ url: string; blocked: boolean; reason: string } | null>(null);

  const [copiedPath, setCopiedPath] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  const loadConfig = useCallback(async () => {
    try {
      const data: AdBlockConfig = await responseJson(await apiFetch(API + "/api/adblock/config", { cache: "no-store" }));
      setConfig(data);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Gagal memuat pengaturan AdBlock.");
    }
  }, []);

  useEffect(() => {
    loadConfig();
    const params = new URLSearchParams(window.location.search);
    const presetUrl = params.get("url");
    if (presetUrl) setTargetUrl(presetUrl);
  }, [loadConfig]);

  // Poll active safe browser session
  useEffect(() => {
    const sid = session?.id;
    if (!sid || session?.state === "closed" || session?.state === "failed") return;
    let active = true;
    const poll = async () => {
      try {
        const snapshot: SafeBrowserSession = await responseJson(
          await apiFetch(API + "/api/adblock/browser/" + sid, { cache: "no-store" })
        );
        if (!active) return;
        setSession(snapshot);
        if (snapshot.state === "closed" || snapshot.state === "failed") {
          loadConfig();
        }
      } catch {
        // Ignore transient poll errors
      }
    };
    const timer = window.setInterval(poll, 1000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [session?.id, session?.state, loadConfig]);

  async function launchSafeBrowser(event: FormEvent) {
    event.preventDefault();
    const trimmed = targetUrl.trim();
    if (!trimmed) {
      setError("Masukkan tautan halaman atau video terlebih dahulu.");
      return;
    }
    setError("");
    setNotice("");
    setLaunching(true);
    try {
      if (session && session.state !== "closed" && session.state !== "failed") {
        await apiFetch(API + "/api/adblock/browser/" + session.id, { method: "DELETE" }).catch(() => {});
      }
      const form = new FormData();
      form.append("url", trimmed);
      const created: SafeBrowserSession = await responseJson(
        await apiFetch(API + "/api/adblock/browser", { method: "POST", body: form })
      );
      setSession(created);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Gagal membuka browser aman.");
    } finally {
      setLaunching(false);
    }
  }

  async function closeSafeBrowser() {
    if (!session) return;
    await apiFetch(API + "/api/adblock/browser/" + session.id, { method: "DELETE" }).catch(() => {});
    setSession((cur) => (cur ? { ...cur, state: "closed", message: "Sesi browser aman ditutup." } : null));
    loadConfig();
  }

  async function downloadDetectedVideo(candidate: VideoCandidate) {
    if (!session) return;
    setError("");
    setDownloadingUrl(candidate.url);
    try {
      const payload = {
        kind: "download",
        platform: "Link umum",
        url: candidate.url,
        quality: "Terbaik",
        name: session.page_title || "",
        capture_id: session.id,
      };
      const form = new FormData();
      form.append("payload", JSON.stringify(payload));
      const created = await responseJson(await apiFetch(API + "/api/jobs", { method: "POST", body: form }));
      window.location.href = `/unduh-media/?job=${encodeURIComponent(created.id)}`;
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Gagal memulai unduhan video.");
      setDownloadingUrl(null);
    }
  }

  async function updateToggle(field: keyof Pick<AdBlockConfig, "enabled" | "block_ads" | "block_popups" | "block_overlays" | "block_hex_domains" | "auto_sync">, value: boolean) {
    setError("");
    try {
      const updated: AdBlockConfig = await responseJson(
        await apiFetch(API + "/api/adblock/config", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ [field]: value }),
        })
      );
      setConfig(updated);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Gagal menyimpan pengaturan.");
    }
  }

  async function updateAutoSyncInterval(days: number) {
    setError("");
    try {
      const updated: AdBlockConfig = await responseJson(
        await apiFetch(API + "/api/adblock/config", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ auto_sync_interval_days: days }),
        })
      );
      setConfig(updated);
      setNotice(`Jadwal auto-sync diatur setiap ${updated.auto_sync_interval_days} hari.`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Gagal mengubah jadwal auto-sync.");
    }
  }

  async function mutateDomain(action: "add_block" | "remove_block" | "add_whitelist" | "remove_whitelist", domain: string) {
    if (!domain.trim()) return;
    setError("");
    setNotice("");
    try {
      const updated: AdBlockConfig = await responseJson(
        await apiFetch(API + "/api/adblock/config", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ [action]: domain.trim() }),
        })
      );
      setConfig(updated);
      if (action === "add_block") setNewBlockDomain("");
      if (action === "add_whitelist") setNewWhiteDomain("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Domain tidak valid.");
    }
  }

  async function syncCommunityLists() {
    setError("");
    setNotice("");
    setSyncing(true);
    try {
      const data = await responseJson(
        await apiFetch(API + "/api/adblock/lists/sync", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({}),
        })
      );
      setConfig(data);
      const errCount = Object.keys(data.sync_errors || {}).length;
      const extNote = data.extension_export
        ? ` Aturan ekstensi Chrome (${Number(data.extension_export.rules_count).toLocaleString("id-ID")} aturan) ikut diperbarui otomatis.`
        : "";
      setNotice(
        `Berhasil memperbarui filter komunitas! Total aktif: ${data.total_active_domains.toLocaleString("id-ID")} domain iklan & pop-up.` +
          extNote +
          (errCount ? ` (${errCount} sumber gagal dijangkau)` : "")
      );
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Gagal menyinkronkan daftar filter.");
    } finally {
      setSyncing(false);
    }
  }

  async function exportToExtension() {
    setError("");
    setNotice("");
    setExportingExt(true);
    try {
      const data = await responseJson(
        await apiFetch(API + "/api/adblock/extension/export", { method: "POST" })
      );
      setNotice(
        `Berhasil menyinkronkan ${Number(data.rules_count).toLocaleString("id-ID")} aturan ke ekstensi Chrome (${data.domains_exported.toLocaleString("id-ID")} domain blokir, ${data.whitelist_count} whitelist). Reload ekstensi di chrome://extensions untuk menerapkan.`
      );
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Gagal mengekspor aturan ke ekstensi.");
    } finally {
      setExportingExt(false);
    }
  }

  async function runUrlTest(event: FormEvent) {
    event.preventDefault();
    if (!testInput.trim()) return;
    setError("");
    try {
      const res = await responseJson(
        await apiFetch(API + "/api/adblock/test-url", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url: testInput.trim() }),
        })
      );
      setTestResult(res);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Gagal menguji URL.");
    }
  }

  function copyExtensionPath() {
    if (!config?.extension_path) return;
    navigator.clipboard.writeText(config.extension_path);
    setCopiedPath(true);
    setTimeout(() => setCopiedPath(false), 2000);
  }

  const sessionActive = session && !["closed", "failed"].includes(session.state);

  return (
    <StudioShell
      activeTool="adblock"
      category="Sistem & Keamanan"
      title="AdBlock & Browser Aman"
      description="Buka situs video penuh iklan tanpa pop-up, kelola database filter lokal, dan sinkronkan ke ekstensi Chrome MyTools AdBlock."
      maxWidth="wide"
    >
      <div className="adblock-grid">
        {/* Ringkasan Statistik */}
        <div className="adblock-stats-row">
          <div className="adblock-stat-card accent">
            <span className="adblock-stat-label">Domain Filter Aktif</span>
            <span className="adblock-stat-value">
              {config ? config.total_active_domains.toLocaleString("id-ID") : "—"}
            </span>
            <span className="adblock-stat-sub">
              {config
                ? `${config.builtin_count} bawaan · ${config.community_count.toLocaleString("id-ID")} komunitas · ${config.custom_block.length} kustom`
                : "Memuat konfigurasi…"}
            </span>
          </div>
          <div className="adblock-stat-card">
            <span className="adblock-stat-label">Iklan &amp; Tracker Diblokir</span>
            <span className="adblock-stat-value">
              {((config?.stats.total_blocked_ads ?? 0) + (sessionActive ? session.blocked_ads : 0)).toLocaleString("id-ID")}
            </span>
            <span className="adblock-stat-sub">
              {sessionActive ? `+${session.blocked_ads} pada sesi aktif` : "Total seluruh sesi lokal"}
            </span>
          </div>
          <div className="adblock-stat-card">
            <span className="adblock-stat-label">Pop-up &amp; Redirect Ditahan</span>
            <span className="adblock-stat-value">
              {((config?.stats.total_blocked_popups ?? 0) + (sessionActive ? session.blocked_popups : 0)).toLocaleString("id-ID")}
            </span>
            <span className="adblock-stat-sub">
              {sessionActive ? `+${session.blocked_popups} pada sesi aktif` : "Tab liar & pembajak klik"}
            </span>
          </div>
          <div className="adblock-stat-card">
            <span className="adblock-stat-label">Status Proteksi</span>
            <span className="adblock-stat-value" style={{ fontSize: 19, color: config?.enabled ? "#0f766e" : "#b91c1c" }}>
              {config ? (config.enabled ? "Aktif Penuh" : "Dijeda") : "…"}
            </span>
            <span className="adblock-stat-sub">
              Berlaku untuk Browser Aman &amp; Unduh Link umum
            </span>
          </div>
        </div>

        {error && <div className="error-box" role="alert" style={{ marginTop: 0 }}>{error}</div>}
        {notice && <div className="success-box" style={{ marginTop: 0 }}><Check size={14} style={{ verticalAlign: "-2px", marginRight: 6 }} />{notice}</div>}

        <div className="adblock-two-col">
          {/* Kolom Kiri: Safe Browser + Live Telemetry */}
          <div style={{ display: "grid", gap: 20 }}>
            <section className="adblock-card">
              <div className="adblock-card-head">
                <div>
                  <h2><Globe size={17} color="var(--accent)" />Buka Link di Browser Bebas Iklan</h2>
                  <p>
                    Tempel tautan situs streaming/embed yang penuh iklan. Jendela browser aman akan terbuka dengan
                    pemblokir iklan, anti-popunder, penghapus overlay klik, dan pendeteksi video otomatis.
                  </p>
                </div>
              </div>

              <form onSubmit={launchSafeBrowser} className="adblock-url-form">
                <input
                  type="url"
                  className="control"
                  value={targetUrl}
                  onChange={(e) => setTargetUrl(e.target.value)}
                  placeholder="https://serverhoss.com/e/... atau link video umum apa saja"
                  aria-label="Tautan halaman yang ingin dibuka bebas iklan"
                />
                <button type="submit" className="primary-button" disabled={launching || !targetUrl.trim()}>
                  {launching ? <LoaderCircle size={16} className="spin" /> : <ShieldCheck size={16} />}
                  {launching ? "Membuka…" : "Buka Bebas Iklan"}
                </button>
              </form>

              {session && (
                <div className="adblock-live-banner" aria-live="polite">
                  <div className="adblock-live-top">
                    <span className="adblock-live-pill">
                      {sessionActive ? <LoaderCircle size={12} className="spin" /> : <ShieldCheck size={12} />}
                      {session.state === "active"
                        ? "Browser Aman Aktif"
                        : session.state === "opening" || session.state === "queued"
                        ? "Membuka Halaman…"
                        : session.state === "failed"
                        ? "Gagal Membuka"
                        : "Sesi Selesai"}
                    </span>
                    <div className="adblock-live-metrics">
                      <span>Iklan diblokir: <b>{session.blocked_ads}</b></span>
                      <span>Pop-up ditahan: <b>{session.blocked_popups}</b></span>
                      <span>Video terdeteksi: <b>{session.candidates.length}</b></span>
                    </div>
                    {sessionActive && (
                      <button type="button" className="danger-button" style={{ minHeight: 32, padding: "4px 10px", fontSize: 12 }} onClick={closeSafeBrowser}>
                        <X size={13} />Tutup Browser
                      </button>
                    )}
                  </div>
                  <p style={{ margin: 0, fontSize: 12, color: "#134e4a" }}>
                    {session.page_title ? <strong>{session.page_title} · </strong> : null}
                    {session.message}
                  </p>

                  {session.candidates.length > 0 && (
                    <div className="adblock-video-list">
                      <strong style={{ fontSize: 12, color: "#0f766e" }}>
                        Video Terdeteksi di Halaman (klik langsung untuk mengunduh tanpa iklan):
                      </strong>
                      {session.candidates.map((cand) => (
                        <div className="adblock-video-item" key={cand.url}>
                          <div className="adblock-video-meta">
                            <strong>{cand.type}</strong>
                            <code>{cand.url}</code>
                          </div>
                          <button
                            type="button"
                            className="secondary-button"
                            style={{ minHeight: 34, padding: "6px 12px", fontSize: 12, whiteSpace: "nowrap" }}
                            disabled={downloadingUrl !== null}
                            onClick={() => downloadDetectedVideo(cand)}
                          >
                            {downloadingUrl === cand.url ? <LoaderCircle size={14} className="spin" /> : <ArrowDownToLine size={14} />}
                            Unduh Video
                          </button>
                        </div>
                      ))}
                    </div>
                  )}

                  {session.recent_blocked.length > 0 && (
                    <div>
                      <strong style={{ display: "block", fontSize: 11.5, color: "#134e4a", marginBottom: 6 }}>
                        Domain Iklan &amp; Pop-up yang Diblokir Sesi Ini:
                      </strong>
                      <div className="adblock-log-table">
                        {session.recent_blocked.map((entry) => (
                          <div className="adblock-log-row" key={entry.domain}>
                            <span className="adblock-log-domain">{entry.domain}</span>
                            <div style={{ display: "flex", alignItems: "center", gap: 6, flexShrink: 0 }}>
                              <span className="adblock-reason-tag">
                                {REASON_LABELS[entry.reason] || entry.reason} ×{entry.count}
                              </span>
                              {entry.domain.includes(".") && (
                                <button
                                  type="button"
                                  className="text-button"
                                  onClick={() => mutateDomain("add_whitelist", entry.domain)}
                                  title="Izinkan domain ini jika situs rusak"
                                >
                                  Izinkan
                                </button>
                              )}
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}

              {/* Toggle Lapisan Proteksi */}
              {config && (
                <div>
                  <label className="field-label">Lapisan Proteksi Aktif</label>
                  <div className="adblock-toggle-grid">
                    <label className="adblock-toggle">
                      <span>
                        <strong>AdBlock Master</strong>
                        <small>Aktifkan seluruh proteksi iklan</small>
                      </span>
                      <input type="checkbox" checked={config.enabled} onChange={(e) => updateToggle("enabled", e.target.checked)} />
                    </label>
                    <label className="adblock-toggle">
                      <span>
                        <strong>Blokir Iklan &amp; Tracker</strong>
                        <small>Hentikan script &amp; banner iklan</small>
                      </span>
                      <input type="checkbox" checked={config.block_ads} onChange={(e) => updateToggle("block_ads", e.target.checked)} />
                    </label>
                    <label className="adblock-toggle">
                      <span>
                        <strong>Anti-Popunder &amp; Redirect</strong>
                        <small>Blokir window.open &amp; tab liar</small>
                      </span>
                      <input type="checkbox" checked={config.block_popups} onChange={(e) => updateToggle("block_popups", e.target.checked)} />
                    </label>
                    <label className="adblock-toggle">
                      <span>
                        <strong>Hapus Overlay &amp; Domain Hex</strong>
                        <small>Lapisan klik transparan &amp; domain acak</small>
                      </span>
                      <input
                        type="checkbox"
                        checked={config.block_overlays && config.block_hex_domains}
                        onChange={(e) => {
                          updateToggle("block_overlays", e.target.checked);
                          updateToggle("block_hex_domains", e.target.checked);
                        }}
                      />
                    </label>
                  </div>
                </div>
              )}
            </section>

            {/* Custom Blocklist, Whitelist & Uji URL */}
            <section className="adblock-card">
              <div className="adblock-card-head">
                <div>
                  <h2><ShieldAlert size={17} color="var(--accent)" />Aturan Kustom &amp; Penguji URL</h2>
                  <p>Tambahkan domain iklan yang ingin diblokir permanen atau kecualikan situs terpercaya.</p>
                </div>
              </div>

              <div style={{ display: "grid", gap: 14 }}>
                <div>
                  <label className="field-label" htmlFor="add-block-domain">Blokir Domain Kustom (Blacklist)</label>
                  <div className="adblock-url-form">
                    <input
                      id="add-block-domain"
                      className="control"
                      value={newBlockDomain}
                      onChange={(e) => setNewBlockDomain(e.target.value)}
                      placeholder="contoh: popup-iklan.com"
                    />
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => mutateDomain("add_block", newBlockDomain)}
                      disabled={!newBlockDomain.trim()}
                    >
                      <Plus size={15} />Blokir
                    </button>
                  </div>
                  <div className="adblock-chip-list" style={{ marginTop: 8 }}>
                    {config?.custom_block.length ? (
                      config.custom_block.map((dom) => (
                        <span className="adblock-chip blocked" key={dom}>
                          {dom}
                          <button type="button" onClick={() => mutateDomain("remove_block", dom)} aria-label={`Hapus ${dom}`}>
                            <X size={12} />
                          </button>
                        </span>
                      ))
                    ) : (
                      <span className="field-hint" style={{ margin: 0 }}>Belum ada domain blokir kustom.</span>
                    )}
                  </div>
                </div>

                <div>
                  <label className="field-label" htmlFor="add-white-domain">Situs Dikecualikan (Whitelist)</label>
                  <div className="adblock-url-form">
                    <input
                      id="add-white-domain"
                      className="control"
                      value={newWhiteDomain}
                      onChange={(e) => setNewWhiteDomain(e.target.value)}
                      placeholder="contoh: situs-aman.com"
                    />
                    <button
                      type="button"
                      className="secondary-button"
                      onClick={() => mutateDomain("add_whitelist", newWhiteDomain)}
                      disabled={!newWhiteDomain.trim()}
                    >
                      <Plus size={15} />Izinkan
                    </button>
                  </div>
                  <div className="adblock-chip-list" style={{ marginTop: 8 }}>
                    {config?.whitelist.length ? (
                      config.whitelist.map((dom) => (
                        <span className="adblock-chip allowed" key={dom}>
                          {dom}
                          <button type="button" onClick={() => mutateDomain("remove_whitelist", dom)} aria-label={`Hapus ${dom}`}>
                            <X size={12} />
                          </button>
                        </span>
                      ))
                    ) : (
                      <span className="field-hint" style={{ margin: 0 }}>Belum ada situs whitelist.</span>
                    )}
                  </div>
                </div>

                <form onSubmit={runUrlTest} style={{ paddingTop: 10, borderTop: "1px solid var(--border)" }}>
                  <label className="field-label" htmlFor="test-adblock-url">Uji Domain / URL</label>
                  <div className="adblock-url-form">
                    <input
                      id="test-adblock-url"
                      className="control"
                      value={testInput}
                      onChange={(e) => setTestInput(e.target.value)}
                      placeholder="contoh: ve.samletfalco.com atau 738f74658a.c101f81619.com"
                    />
                    <button type="submit" className="secondary-button" disabled={!testInput.trim()}>
                      <Search size={15} />Cek
                    </button>
                  </div>
                  {testResult && (
                    <div
                      className={testResult.blocked ? "error-box" : "success-box"}
                      style={{ marginTop: 10 }}
                    >
                      <strong>{testResult.blocked ? "DIBLOKIR" : "DIIZINKAN"}</strong> ·{" "}
                      {REASON_LABELS[testResult.reason] || testResult.reason} — <code>{testResult.url}</code>
                    </div>
                  )}
                </form>
              </div>
            </section>
          </div>

          {/* Kolom Kanan: Database Komunitas + Ekstensi Chrome */}
          <div style={{ display: "grid", gap: 20 }}>
            <section className="adblock-card">
              <div className="adblock-card-head">
                <div>
                  <h2><RefreshCw size={17} color="var(--accent)" />Database Filter Komunitas</h2>
                  <p>
                    Unduh daftar blokir resmi open-source (disimpan lokal di PC) untuk memblokir puluhan ribu
                    domain iklan, popunder, dan malvertising secara instan.
                  </p>
                </div>
              </div>

              <div className="adblock-source-list">
                {config?.sources.map((src) => (
                  <div className="adblock-source-item" key={src.id}>
                    <div>
                      <strong>{src.name}</strong>
                      <small>{src.description}</small>
                    </div>
                    <div className="adblock-source-count">
                      {src.count > 0 ? `${src.count.toLocaleString("id-ID")} domain` : "Belum diunduh"}
                      <small style={{ fontWeight: 500, color: "var(--muted)" }}>
                        {src.updated_at ? src.updated_at : "Siap sinkron"}
                      </small>
                    </div>
                  </div>
                ))}
              </div>

              {config && (
                <div className="adblock-autosync-box">
                  <label className="adblock-autosync-toggle">
                    <span>
                      <strong>Auto-Sync Filter di Latar Belakang</strong>
                      <small>
                        Otomatis perbarui daftar blokir &amp; ekspor ke ekstensi Chrome saat server aktif.
                        {config.last_auto_sync_at ? ` Terakhir: ${config.last_auto_sync_at}` : ""}
                      </small>
                    </span>
                    <input
                      type="checkbox"
                      checked={Boolean(config.auto_sync)}
                      onChange={(e) => updateToggle("auto_sync", e.target.checked)}
                    />
                  </label>
                  {config.auto_sync && (
                    <div className="adblock-autosync-row">
                      <span>Interval pembaruan:</span>
                      <select
                        className="control select-control"
                        style={{ minHeight: 34, padding: "4px 32px 4px 10px", fontSize: 12, width: "auto" }}
                        value={config.auto_sync_interval_days}
                        onChange={(e) => updateAutoSyncInterval(Number(e.target.value))}
                        aria-label="Interval auto-sync filter AdBlock"
                      >
                        <option value={3}>Setiap 3 hari</option>
                        <option value={7}>Setiap 7 hari</option>
                        <option value={14}>Setiap 14 hari</option>
                        <option value={30}>Setiap 30 hari</option>
                      </select>
                    </div>
                  )}
                </div>
              )}

              <button type="button" className="primary-button" onClick={syncCommunityLists} disabled={syncing}>
                {syncing ? <LoaderCircle size={16} className="spin" /> : <RefreshCw size={16} />}
                {syncing ? "Mengunduh daftar filter…" : "Update Semua Daftar Filter Komunitas"}
              </button>
            </section>

            <section className="adblock-card">
              <div className="adblock-card-head">
                <div>
                  <h2><Puzzle size={17} color="var(--accent)" />Ekstensi Chrome / Edge: MyTools AdBlock</h2>
                  <p>
                    Pasang ekstensi buatan sendiri ini agar <strong>semua tab Chrome harianmu</strong> bebas iklan,
                    bebas popunder, dan punya tombol 1-klik <strong>Unduh Video di MyTools</strong>.
                  </p>
                </div>
              </div>

              {config && (
                <>
                  <div className="adblock-ext-path">
                    <code>{config.extension_path}</code>
                    <button type="button" className="secondary-button" style={{ minHeight: 32, padding: "5px 10px", fontSize: 11.5 }} onClick={copyExtensionPath}>
                      {copiedPath ? <Check size={13} /> : <Copy size={13} />}
                      {copiedPath ? "Tersalin" : "Salin Path"}
                    </button>
                  </div>

                  <button type="button" className="secondary-button" onClick={exportToExtension} disabled={exportingExt}>
                    {exportingExt ? <LoaderCircle size={15} className="spin" /> : <ExternalLink size={15} />}
                    {exportingExt ? "Menyinkronkan aturan…" : "Sinkronkan Aturan Filter ke Ekstensi Chrome"}
                  </button>

                  <div>
                    <strong style={{ display: "block", fontSize: 12, marginBottom: 6 }}>
                      Cara Pasang Sekali di Chrome / Edge (15 detik):
                    </strong>
                    <ol className="adblock-steps">
                      <li>Buka <code>chrome://extensions</code> (atau <code>edge://extensions</code>) di browser harianmu.</li>
                      <li>Aktifkan sakelar <strong>Developer mode</strong> di pojok kanan atas.</li>
                      <li>Klik <strong>Load unpacked</strong>, lalu tempel path folder di atas dan tekan <strong>Select Folder</strong>.</li>
                      <li>Pin ikon <strong>MyTools AdBlock</strong> ke toolbar Chrome — proteksi iklan &amp; anti-popunder langsung aktif!</li>
                    </ol>
                  </div>
                </>
              )}
            </section>

            <section className="adblock-card">
              <div className="adblock-card-head">
                <div>
                  <h2><Smartphone size={17} color="var(--accent)" />Pasang di HP Android (V2.5 Mobile-Ready)</h2>
                  <p>
                    Bawa seluruh proteksi <strong>MyTools AdBlock</strong> ke HP Android-mu — termasuk blokir 24.000+
                    domain iklan, anti-popunder sentuh, <strong>anti-hijack buka aplikasi Shopee / Play Store (<code>intent://</code>)</strong>,
                    dan penghapus overlay jebakan 24 jam tanpa perlu laptop menyala.
                  </p>
                </div>
              </div>

              <div style={{ display: "grid", gap: 8 }}>
                <a
                  className="primary-button"
                  href={API + "/api/adblock/extension/download-zip"}
                  download
                >
                  <ArrowDownToLine size={16} />
                  Unduh Paket Ekstensi HP Android (.zip)
                </a>
                <a
                  className="secondary-button"
                  href={API + "/api/adblock/export-list"}
                  download
                >
                  <ExternalLink size={15} />
                  Ekspor Daftar Domain Blokir (.txt · NextDNS / AdGuard)
                </a>
              </div>

              <div>
                <strong style={{ display: "block", fontSize: 12, marginBottom: 6 }}>
                  Cara Pasang di HP Android (1 menit):
                </strong>
                <ol className="adblock-steps">
                  <li>Klik <strong>Unduh Paket Ekstensi HP Android (.zip)</strong> di atas lalu kirim file <code>.zip</code>-nya ke HP (via kabel USB, WhatsApp, atau Google Drive).</li>
                  <li>Install <strong>Mises Browser</strong> atau <strong>Lemur Browser</strong> di Play Store <em>(Chrome bawaan Android belum mendukung ekstensi)</em>.</li>
                  <li>Buka menu <strong>Extensions</strong> di browser tersebut → aktifkan <strong>Developer mode</strong> → pilih <strong>+ (from .zip/.crx)</strong> → pilih file <code>.zip</code> tadi.</li>
                  <li><em>Bonus proteksi seluruh HP &amp; Chrome bawaan:</em> buka <strong>Pengaturan HP → Koneksi → DNS Pribadi (Private DNS)</strong> lalu isi <code>dns.adguard-dns.com</code>.</li>
                </ol>
              </div>
            </section>
          </div>
        </div>
      </div>
    </StudioShell>
  );
}
