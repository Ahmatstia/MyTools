"use client";

import {
  ArrowDownToLine, Check, ExternalLink, FileText, Layers, Link2,
  LoaderCircle, Monitor, MousePointer2, RefreshCw, ScanSearch,
  ShieldCheck, Terminal, Upload, WandSparkles, X,
} from "lucide-react";
import { ChangeEvent, FormEvent, MouseEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useClientReady } from "@/components/use-draft-warning";
import { StudioShell } from "@/components/studio-shell";
import { type MediaTool } from "@/components/tool-navigation";
import { TerminalProcessingView } from "@/components/terminal-processing-view";
import { TranscriptWorkspace } from "@/components/transcript-workspace";
import { API, apiFetch, mutationToken } from "@/local-api";
import {
  MAX_DOWNLOAD_BATCH,
  type CandidateMeta,
  type DownloadPlatform,
  detectPlatformFromUrl,
  formatBytes,
  formatCandidateLabel,
  parseBatchDownloadUrls,
} from "./download-helpers";

type Feature = MediaTool;
type Point = { x: number; y: number; keep: boolean };
type Uploaded = {
  id: string;
  kind: string;
  filename: string;
  preview_url: string;
  details: { width: number; height: number; duration?: number; fps?: number; has_audio?: boolean };
};
type VideoBatchUpload = Uploaded & { outputName: string };
type TranscriptionUpload = { id?: string; filename: string; size: number; previewUrl: string; mediaType: "audio" | "video" };
type FileResult = { url: string; filename: string };
type VideoBatchResult = { filename: string; status: "completed" | "failed"; result_key?: string; preview_key?: string; error?: string; report?: { frames: number; processed_seconds: number } };
type DownloadBatchResult = {
  index: number;
  url: string;
  platform: DownloadPlatform | string;
  title: string;
  status: "completed" | "failed";
  result_key?: string;
  image_keys?: string[];
  images?: number;
  size?: number;
  blocked_ads?: number;
  notice?: string;
  error?: string;
};
type YtdlpStatus = {
  installed_version: string;
  loaded_version?: string;
  latest_version?: string | null;
  update_available: boolean;
  updating: boolean;
  last_checked_at?: string | null;
  last_updated_at?: string | null;
  last_error?: string | null;
  restart_recommended?: boolean;
  message?: string;
};
type Job = {
  id: string;
  kind: Feature;
  state: "queued" | "running" | "partial" | "completed" | "failed" | "cancelled";
  progress: number;
  message: string;
  error?: string | null;
  logs?: Array<{ time: string; progress: number; message: string }>;
  created_at?: number;
  started_at?: number | null;
  finished_at?: number | null;
  progress_updated_at?: number;
  result?: {
    title?: string; text?: string; words?: number; sentences?: number; size?: number; images?: number; blocked_ads?: number; notice?: string; source_type?: "file" | "youtube";
    batch?: boolean;
    total?: number;
    succeeded?: number;
    report?: { frames: number; processed_seconds: number };
    items?: Array<VideoBatchResult | DownloadBatchResult>;
    files: Record<string, FileResult>;
  } | null;
};
type MediaCapture = {
  id: string;
  mode?: "auto" | "interactive";
  state: string;
  message: string;
  blocked_ads?: number;
  page_title?: string;
  candidates: { url: string; type: string; status: number; size?: number }[];
  candidate_meta?: Record<string, CandidateMeta>;
};

const MAX_VIDEO_BATCH = 10;
const FEATURES: { id: Feature; label: string }[] = [
  { id: "video", label: "Hapus latar video" },
  { id: "photo", label: "Hapus latar foto" },
  { id: "transcription", label: "Transkripsi" },
  { id: "download", label: "Unduh media" },
];
const EXPORTS = [
  { value: "transparent", label: "Transparan · MOV" },
  { value: "mp4_green", label: "Layar hijau · MP4" },
  { value: "mp4_black", label: "Layar hitam · MP4" },
  { value: "mask", label: "Mask · MKV" },
];

async function responseJson(response: Response) {
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || "Permintaan gagal. Coba lagi.");
  return body;
}
function fileUrl(file?: FileResult, download = false) {
  return file ? API + file.url + (download ? "?download=1" : "") : "";
}
function formatTime(seconds: number) {
  return Math.floor(seconds / 60) + ":" + String(Math.floor(seconds % 60)).padStart(2, "0");
}

async function uploadMediaFile(file: File, kind: string, onProgress: (loaded: number, total: number) => void) {
  const form = new FormData();
  form.append("file", file);
  form.append("kind", kind);
  const token = await mutationToken();
  return new Promise<Uploaded>((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", API + "/api/uploads");
    request.setRequestHeader("X-MyTools-Token", token);
    request.upload.onprogress = (event) => { if (event.lengthComputable) onProgress(event.loaded, event.total); };
    request.onload = () => {
      let body: { detail?: string } & Partial<Uploaded> = {};
      try { body = JSON.parse(request.responseText); } catch { }
      if (request.status < 200 || request.status >= 300) reject(new Error(body.detail || "Gagal mengunggah file."));
      else resolve(body as Uploaded);
    };
    request.onerror = () => reject(new Error("Koneksi terputus saat mengunggah file."));
    request.send(form);
  });
}

export default function MediaWorkspacePage({ initialTool }: { initialTool: MediaTool }) {
  const replacementInput = useRef<HTMLInputElement>(null);
  const restoreVersion = useRef(0);
  const feature: Feature = initialTool;
  const [languages, setLanguages] = useState<string[]>(["Auto"]);
  const [uploaded, setUploaded] = useState<Uploaded | null>(null);
  const [videoBatchUploads, setVideoBatchUploads] = useState<VideoBatchUpload[]>([]);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [uploadElapsed, setUploadElapsed] = useState(0);
  const [mode, setMode] = useState("Manusia");
  const [quality, setQuality] = useState("Detail");
  const [exportKind, setExportKind] = useState("transparent");
  const [pointKind, setPointKind] = useState(true);
  const [points, setPoints] = useState<Point[]>([]);
  const [name, setName] = useState("");
  const [youtubeUrl, setYoutubeUrl] = useState("");
  const [transcriptionSource, setTranscriptionSource] = useState<"youtube" | "file">("youtube");
  const [transcriptionUpload, setTranscriptionUpload] = useState<TranscriptionUpload | null>(null);
  const [language, setLanguage] = useState("Auto");
  const [platform, setPlatform] = useState<DownloadPlatform>("YouTube");
  const [downloadMode, setDownloadMode] = useState<"single" | "batch">("single");
  const [batchUrlsText, setBatchUrlsText] = useState("");
  const [autoDetectedPlatform, setAutoDetectedPlatform] = useState<DownloadPlatform | null>(null);
  const [downloadUrl, setDownloadUrl] = useState("");
  const [capturedReferer, setCapturedReferer] = useState<string | null>(null);
  const [downloadQuality, setDownloadQuality] = useState("Terbaik");
  const [ytdlp, setYtdlp] = useState<YtdlpStatus | null>(null);
  const [checkingYtdlp, setCheckingYtdlp] = useState(false);
  const [updatingYtdlp, setUpdatingYtdlp] = useState(false);
  const [ytdlpNotice, setYtdlpNotice] = useState("");
  const [job, setJob] = useState<Job | null>(null);
  const [working, setBusy] = useState(false);
  const ready = useClientReady();
  const busy = !ready || working;
  const [error, setError] = useState("");
  const [showResult, setShowResult] = useState(false);
  const [capturedSource, setCapturedSource] = useState<{ captureId: string; url: string } | null>(null);
  const [mediaCapture, setMediaCapture] = useState<MediaCapture | null>(null);
  const [captureElapsed, setCaptureElapsed] = useState(0);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (initialTool === "download") {
      const requestedUrl = params.get("url");
      const requestedPlatform = params.get("platform");
      const requestedCapture = params.get("capture_id");
      const requestedReferer = params.get("referer");
      const requestedName = params.get("name");
      const validPlatforms: DownloadPlatform[] = ["YouTube", "Instagram", "TikTok", "Twitter/X", "Link umum"];
      if (requestedPlatform && validPlatforms.includes(requestedPlatform as DownloadPlatform)) {
        setPlatform(requestedPlatform as DownloadPlatform);
      } else if (requestedUrl) {
        setPlatform(detectPlatformFromUrl(requestedUrl) || "Link umum");
      }
      if (requestedUrl) {
        setDownloadUrl(requestedUrl);
        if (requestedCapture) {
          setCapturedSource({ captureId: requestedCapture, url: requestedUrl });
        }
        if (requestedReferer) {
          setCapturedReferer(requestedReferer);
        }
      }
      if (requestedName) setName(requestedName);
      apiFetch(API + "/api/system/ytdlp", { cache: "no-store" })
        .then(responseJson)
        .then((status: YtdlpStatus) => setYtdlp(status))
        .catch(() => {});
    }
    const requestedJob = params.get("job");
    if (requestedJob) {
      const current = ++restoreVersion.current;
      apiFetch(API + "/api/jobs/" + encodeURIComponent(requestedJob), { cache: "no-store" }).then(responseJson).then((restored: Job) => {
        if (current !== restoreVersion.current) return;
        if (restored.kind !== initialTool) throw new Error("Pekerjaan ini berasal dari alat lain.");
        if (FEATURES.some((item) => item.id === restored.kind)) {
          setJob(restored);
          setShowResult(false);
        }
      }).catch(() => { if (current === restoreVersion.current) setError("Pekerjaan ini sudah tidak tersedia. Mungkin server lokal telah dimulai ulang."); });
    }
    apiFetch(API + "/api/languages").then(responseJson).then((data) => setLanguages(data.languages)).catch(() => {});
    return () => { restoreVersion.current++; };
  }, []);

  useEffect(() => {
    if (!job || ["completed", "partial", "failed", "cancelled"].includes(job.state)) return;
    let active = true;
    let timer: number;
    let consecutiveErrors = 0;
    const poll = async () => {
      try {
        const response = await apiFetch(API + "/api/jobs/" + job.id, { cache: "no-store" });
        consecutiveErrors = 0;
        if (response.status === 404) {
          if (active) setJob((current) => current?.id === job.id ? { ...current, state: "failed", error: "Pekerjaan tidak lagi tersedia di backend." } : current);
          return;
        }
        const snapshot: Job = await responseJson(response);
        if (!active) return;
        setJob((current) => current?.id === job.id ? snapshot : current);
        if (["queued", "running"].includes(snapshot.state)) timer = window.setTimeout(poll, 800);
      } catch {
        consecutiveErrors += 1;
        if (!active) return;
        if (consecutiveErrors >= 6) {
          setJob((current) => current?.id === job.id
            ? { ...current, state: "failed", error: "Koneksi ke server lokal terputus. Tutup lalu buka kembali MyTools, kemudian coba lagi." }
            : current);
          return;
        }
        timer = window.setTimeout(poll, 1500);
      }
    };
    poll();
    return () => { active = false; window.clearTimeout(timer); };
  }, [job?.id, job?.state]);

  useEffect(() => {
    if (job?.kind === "transcription" && ["completed", "partial", "failed", "cancelled"].includes(job.state)) {
      setTranscriptionUpload((file) => file?.id ? { ...file, id: undefined } : file);
    }
  }, [job?.id, job?.kind, job?.state]);

  useEffect(() => {
    if (job?.kind === "transcription" && job.result?.source_type) {
      setTranscriptionSource(job.result.source_type);
    }
  }, [job?.id, job?.kind, job?.result?.source_type]);

  useEffect(() => {
    const previewUrl = transcriptionUpload?.previewUrl;
    return () => { if (previewUrl) URL.revokeObjectURL(previewUrl); };
  }, [transcriptionUpload?.previewUrl]);

  useEffect(() => {
    if (!uploading) { setUploadElapsed(0); return; }
    const startedAt = Date.now();
    const updateElapsed = () => setUploadElapsed(Math.floor((Date.now() - startedAt) / 1000));
    updateElapsed();
    const timer = window.setInterval(updateElapsed, 1000);
    return () => window.clearInterval(timer);
  }, [uploading]);

  useEffect(() => {
    const captureId = mediaCapture?.id;
    if (!captureId) return;
    let active = true;
    const poll = async () => {
      try {
        const current: MediaCapture = await responseJson(await apiFetch(API + "/api/media-captures/" + captureId, { cache: "no-store" }));
        if (active) setMediaCapture(current);
      } catch { }
    };
    const timer = window.setInterval(poll, 1000);
    return () => { active = false; window.clearInterval(timer); };
  }, [mediaCapture?.id]);

  useEffect(() => {
    if (!mediaCapture) { setCaptureElapsed(0); return; }
    const startedAt = Date.now();
    const updateElapsed = () => setCaptureElapsed(Math.floor((Date.now() - startedAt) / 1000));
    updateElapsed();
    const timer = window.setInterval(updateElapsed, 1000);
    return () => window.clearInterval(timer);
  }, [mediaCapture?.id]);

  async function uploadFile(event: ChangeEvent<HTMLInputElement>, addToVideoBatch = false) {
    const files = Array.from(event.target.files ?? []);
    if (!files.length || busy || uploading || currentJobActive) return;
    const batchMode = feature === "video" && (addToVideoBatch || files.length > 1 || videoBatchUploads.length > 0);
    if (batchMode) {
      const existing: VideoBatchUpload[] = addToVideoBatch && uploaded
        ? [{ ...uploaded, outputName: `${uploaded.filename.replace(/\.[^.]+$/, "")}-hasil` }]
        : videoBatchUploads;
      if (existing.length + files.length > MAX_VIDEO_BATCH) {
        setError(`Satu batch maksimal ${MAX_VIDEO_BATCH} video. Proses beberapa batch jika videonya lebih banyak.`);
        event.target.value = "";
        return;
      }
      setError(""); setJob(null); setShowResult(false); setUploading(true); setUploadProgress(0);
      const totalBytes = files.reduce((sum, file) => sum + file.size, 0);
      const added: VideoBatchUpload[] = [];
      let completedBytes = 0;
      try {
        for (const file of files) {
          const item = await uploadMediaFile(file, "video", (loaded, total) => {
            setUploadProgress(totalBytes ? (completedBytes + loaded / total * file.size) / totalBytes : 0);
          });
          added.push({ ...item, outputName: `${item.filename.replace(/\.[^.]+$/, "")}-hasil` });
          completedBytes += file.size;
        }
        setVideoBatchUploads([...existing, ...added]);
        if (uploaded) {
          if (!addToVideoBatch) discardUpload(uploaded.id);
          setUploaded(null);
        }
        setMode("Manusia"); setPoints([]); setName("");
      } catch (reason) {
        added.forEach((item) => discardUpload(item.id));
        setError(reason instanceof Error ? reason.message : "Gagal mengunggah video batch.");
      } finally {
        setUploading(false); setUploadProgress(null); event.target.value = "";
      }
      return;
    }

    const file = files[0];
    const kind = feature === "photo" ? "photo" : feature === "transcription" ? "transcription" : "video";
    setError(""); setJob(null); setUploading(true); setUploadProgress(0);
    try {
      const data = await uploadMediaFile(file, kind, (loaded, total) => setUploadProgress(loaded / total));
      setPoints([]);
      if (feature === "transcription") {
        if (transcriptionUpload?.id) discardUpload(transcriptionUpload.id);
        setTranscriptionUpload({
          id: data.id,
          filename: file.name,
          size: file.size,
          previewUrl: URL.createObjectURL(file),
          mediaType: /\.(mp4|mov|mkv|avi|webm)$/i.test(file.name) ? "video" : "audio",
        });
        setName(file.name.replace(/\.[^.]+$/, ""));
      } else {
        if (uploaded) discardUpload(uploaded.id);
        setUploaded(data);
        setName(file.name.replace(/\.[^.]+$/, "-hasil"));
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Gagal mengunggah file.");
    } finally {
      setUploading(false);
      setUploadProgress(null);
      event.target.value = "";
    }
  }

  function discardUpload(id: string) {
    apiFetch(API + "/api/uploads/" + id, { method: "DELETE" }).catch(() => {});
  }

  function removeBatchVideo(id: string) {
    discardUpload(id);
    setVideoBatchUploads((items) => items.filter((item) => item.id !== id));
  }

  function addPoint(event: MouseEvent<HTMLDivElement>) {
    if (mode !== "Objek umum" || !uploaded) return;
    const rect = event.currentTarget.getBoundingClientRect();
    setPoints((old) => [...old, {
      x: Math.max(0, Math.min(uploaded.details.width - 1, Math.round((event.clientX - rect.left) / rect.width * uploaded.details.width))),
      y: Math.max(0, Math.min(uploaded.details.height - 1, Math.round((event.clientY - rect.top) / rect.height * uploaded.details.height))),
      keep: pointKind,
    }]);
  }

  async function submitJobPayload(payload: Record<string, unknown>) {
    setError(""); setJob(null); setShowResult(false);
    setBusy(true);
    try {
      const form = new FormData(); form.append("payload", JSON.stringify(payload));
      const created: Job = await responseJson(await apiFetch(API + "/api/jobs", { method: "POST", body: form }));
      setJob(created);
      window.history.replaceState(null, "", window.location.pathname + "?job=" + encodeURIComponent(created.id));
      if (feature === "video" && videoBatchUploads.length > 0) setVideoBatchUploads([]);
      if (uploaded && (feature === "video" || feature === "photo")) setUploaded(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Proses gagal.");
    } finally {
      setBusy(false);
    }
  }

  async function startJob(event: FormEvent) {
    event.preventDefault();
    let payload: Record<string, unknown>;
    if (feature === "video" && videoBatchUploads.length > 0) {
      payload = { kind: "video", upload_ids: videoBatchUploads.map((item) => item.id), output_names: videoBatchUploads.map((item) => item.outputName), mode: "Manusia", quality, export: exportKind, points: [] };
    } else if (feature === "video" || feature === "photo") {
      if (!uploaded) { setError("Pilih file terlebih dahulu."); return; }
      payload = {
        kind: feature, upload_id: uploaded.id, mode,
        ...(feature === "video" ? { quality: quality, export: exportKind } : {}),
        points: points.map((point) => [point.x, point.y, point.keep ? 1 : 0]), name,
      };
    } else if (feature === "transcription") {
      if (transcriptionSource === "file") {
        if (!transcriptionUpload?.id) { setError("Pilih file audio atau video terlebih dahulu."); return; }
        payload = { kind: feature, upload_id: transcriptionUpload.id, language, name };
      } else {
        payload = { kind: feature, url: youtubeUrl, language, name };
      }
    } else if (downloadMode === "batch") {
      if (batchSummary.valid.length === 0) {
        setError("Tempel minimal satu tautan http:// atau https:// yang valid (satu per baris).");
        return;
      }
      if (batchSummary.valid.length > MAX_DOWNLOAD_BATCH) {
        setError(`Maksimal ${MAX_DOWNLOAD_BATCH} tautan per batch (saat ini ${batchSummary.valid.length} tautan).`);
        return;
      }
      payload = {
        kind: "download",
        urls: batchSummary.valid.map((entry) => ({ url: entry.url, platform: entry.platform })),
        quality: downloadQuality,
      };
    } else {
      const resolvedPlatform = detectPlatformFromUrl(downloadUrl) ?? platform;
      if (resolvedPlatform !== platform) {
        setPlatform(resolvedPlatform);
        setAutoDetectedPlatform(resolvedPlatform);
      }
      payload = {
        kind: "download",
        url: downloadUrl,
        platform: resolvedPlatform,
        quality: downloadQuality,
        name,
        ...(resolvedPlatform === "Link umum" && capturedReferer ? { referer: capturedReferer } : {}),
        ...(resolvedPlatform === "Link umum" && capturedSource && capturedSource.url === downloadUrl
          ? { capture_id: capturedSource.captureId }
          : {}),
      };
    }
    await submitJobPayload(payload);
  }

  const batchSummary = useMemo(() => parseBatchDownloadUrls(batchUrlsText), [batchUrlsText]);

  async function checkYtdlpUpdate() {
    setCheckingYtdlp(true);
    setYtdlpNotice("");
    try {
      const status: YtdlpStatus = await responseJson(
        await apiFetch(API + "/api/system/ytdlp?check=1&force=1", { cache: "no-store" })
      );
      setYtdlp(status);
      if (status.last_error) {
        setYtdlpNotice(`Gagal cek versi terbaru: ${status.last_error}`);
      } else if (status.update_available && status.latest_version) {
        setYtdlpNotice(`Versi baru tersedia: ${status.latest_version} (terpasang ${status.installed_version}).`);
      } else {
        setYtdlpNotice(`yt-dlp sudah versi terbaru (${status.installed_version}).`);
      }
    } catch (reason) {
      setYtdlpNotice(reason instanceof Error ? reason.message : "Gagal memeriksa pembaruan yt-dlp.");
    } finally {
      setCheckingYtdlp(false);
    }
  }

  async function runYtdlpUpdate() {
    setUpdatingYtdlp(true);
    setYtdlpNotice("Mengunduh & memasang pembaruan yt-dlp…");
    try {
      const status: YtdlpStatus = await responseJson(
        await apiFetch(API + "/api/system/ytdlp/update", { method: "POST" })
      );
      setYtdlp(status);
      setYtdlpNotice(
        (status.message || `yt-dlp diperbarui ke ${status.installed_version}.`) +
          (status.restart_recommended ? " Restart server lokal bila perlu agar modul baru aktif penuh." : "")
      );
    } catch (reason) {
      setYtdlpNotice(reason instanceof Error ? reason.message : "Gagal memperbarui yt-dlp.");
    } finally {
      setUpdatingYtdlp(false);
    }
  }

  function downloadAllBatchFiles(items: DownloadBatchResult[], filesMap: Record<string, FileResult>) {
    const targets: FileResult[] = [];
    for (const item of items) {
      if (item.status !== "completed") continue;
      if (item.result_key && filesMap[item.result_key]) targets.push(filesMap[item.result_key]);
      if (item.image_keys) {
        for (const k of item.image_keys) {
          if (filesMap[k]) targets.push(filesMap[k]);
        }
      }
    }
    targets.forEach((file, idx) => {
      window.setTimeout(() => {
        const anchor = document.createElement("a");
        anchor.href = fileUrl(file, true);
        anchor.download = file.filename;
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
      }, idx * 350);
    });
  }

  function handleDownloadUrlChange(nextUrl: string) {
    setDownloadUrl(nextUrl);
    setCapturedReferer(null);
    if (capturedSource && capturedSource.url !== nextUrl) setCapturedSource(null);
    const detected = detectPlatformFromUrl(nextUrl);
    if (detected) {
      if (detected !== platform) {
        if (mediaCapture) apiFetch(API + "/api/media-captures/" + mediaCapture.id, { method: "DELETE" }).catch(() => {});
        setMediaCapture(null);
        setPlatform(detected);
      }
      setAutoDetectedPlatform(detected);
    } else {
      setAutoDetectedPlatform(null);
    }
  }

  async function cancelJob() {
    if (job) await apiFetch(API + "/api/jobs/" + job.id + "/cancel", { method: "POST" }).catch(() => {});
  }

  function closeMediaCapture() {
    if (mediaCapture) apiFetch(API + "/api/media-captures/" + mediaCapture.id, { method: "DELETE" }).catch(() => {});
    setMediaCapture(null);
  }

  async function openMediaCapture(captureMode: "auto" | "interactive") {
    setError(""); setJob(null); setCapturedSource(null);
    if (mediaCapture) apiFetch(API + "/api/media-captures/" + mediaCapture.id, { method: "DELETE" }).catch(() => {});
    try {
      const form = new FormData();
      form.append("url", downloadUrl);
      form.append("mode", captureMode);
      const capture: MediaCapture = await responseJson(await apiFetch(API + "/api/media-captures", { method: "POST", body: form }));
      setMediaCapture(capture);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Gagal memindai halaman video.");
    }
  }

  function useCapturedMedia(url: string, referer?: string | null, suggestedTitle?: string) {
    const captureId = mediaCapture?.id;
    closeMediaCapture();
    if (captureId) setCapturedSource({ captureId, url });
    setDownloadUrl(url);
    setPlatform("Link umum");
    setCapturedReferer(referer ?? null);
    if (!name.trim() && suggestedTitle?.trim()) setName(suggestedTitle.trim());
    setError("");
  }

  async function startDownloadWithSource(url: string, referer?: string | null, suggestedTitle?: string) {
    const captureId = mediaCapture?.id;
    const cleanName = name.trim() || suggestedTitle?.trim() || "";
    closeMediaCapture();
    if (captureId) setCapturedSource({ captureId, url });
    setDownloadUrl(url);
    setPlatform("Link umum");
    setCapturedReferer(referer ?? null);
    if (!name.trim() && cleanName) setName(cleanName);
    await submitJobPayload({
      kind: "download",
      url,
      platform: "Link umum",
      quality: downloadQuality,
      name: cleanName,
      ...(referer ? { referer } : {}),
      ...(captureId ? { capture_id: captureId } : {}),
    });
  }
  const currentFeature = FEATURES.find((item) => item.id === feature)!;
  const markTranscriptionFileSource = useCallback(() => setTranscriptionSource("file"), []);
  const jobResult = job?.kind === feature && (job.state === "completed" || (["partial", "failed", "cancelled"].includes(job.state) && Boolean(job.result?.items?.length))) ? job.result : null;
  const currentJobActive = job?.kind === feature && (job.state === "queued" || job.state === "running");
  const files = jobResult?.files;

  useEffect(() => {
    const locked = busy || uploading || currentJobActive || !!uploaded || videoBatchUploads.length > 0 || !!transcriptionUpload || !!mediaCapture;
    if (!locked) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [busy, uploading, currentJobActive, uploaded, videoBatchUploads, transcriptionUpload, mediaCapture]);


  return (
    <StudioShell
      activeTool={feature}
      category="Media"
      title={currentFeature.label}
      description={featureDescription(feature)}
      navDisabled={busy || uploading || currentJobActive}
    >
      <section className="panel" id="media-workspace" tabIndex={-1} aria-label="Alat media aktif">
        <form onSubmit={startJob} className="panel-body">
          <div className="form-column">
            {(feature === "video" || feature === "photo") && <>
              <div className="field">
                <label className="field-label">File sumber</label>
                {feature === "video" && videoBatchUploads.length > 0 ? <div>
                  <div className="video-batch-list">{videoBatchUploads.map((item) => <div className="video-batch-item" key={item.id}>
                    <img src={API + item.preview_url} alt="" />
                    <span><b>{item.filename}</b><small>{item.details.width} × {item.details.height}{item.details.duration ? ` · ${formatTime(item.details.duration)}` : ""}</small><input className="control video-batch-name" aria-label={`Nama hasil untuk ${item.filename}`} value={item.outputName} onChange={(event) => setVideoBatchUploads((items) => items.map((video) => video.id === item.id ? { ...video, outputName: event.target.value } : video))} /></span>
                    <button type="button" className="text-button" onClick={() => removeBatchVideo(item.id)} disabled={busy || currentJobActive}>Hapus</button>
                  </div>)}</div>
                  <div className="preview-caption"><span>{videoBatchUploads.length} video · akan diproses berurutan</span><button type="button" className="text-button" onClick={() => { videoBatchUploads.forEach((item) => discardUpload(item.id)); setVideoBatchUploads([]); }}>Kosongkan</button></div>
                  <label className="secondary-button video-batch-add"><Upload size={14} />Tambahkan video<input type="file" accept=".mp4,.mov,.mkv,.avi,.webm" multiple disabled={uploading || busy || currentJobActive} onChange={(event) => uploadFile(event, true)} /></label>
                </div> : uploaded ? <div>
                  <div className={"source-preview " + (mode === "Objek umum" ? "interactive" : "")} style={{ width: "min(100%, " + (420 * uploaded.details.width / uploaded.details.height) + "px)", aspectRatio: uploaded.details.width + " / " + uploaded.details.height }} onClick={addPoint}>
                    <img src={API + uploaded.preview_url} alt="Pratinjau sumber" />
                    {points.map((point, index) => <span key={index} className={"point-marker " + (point.keep ? "keep" : "remove")} style={{ left: (point.x / uploaded.details.width * 100) + "%", top: (point.y / uploaded.details.height * 100) + "%" }} />)}
                  </div>
                  <div className="preview-caption">
                    <span>{uploaded.filename} · {uploaded.details.width} × {uploaded.details.height}{uploaded.details.duration ? " · " + formatTime(uploaded.details.duration) : " · Foto"}</span>
                    <button type="button" className="text-button" disabled={busy || uploading || currentJobActive} onClick={() => replacementInput.current?.click()}>Ganti file</button>
                    <input hidden type="file" ref={replacementInput} accept={feature === "photo" ? ".png,.jpg,.jpeg,.webp" : ".mp4,.mov,.mkv,.avi,.webm"} onChange={uploadFile} />
                  </div>
                  {feature === "video" && <label className="secondary-button video-batch-add"><Upload size={14} />Tambahkan video ke batch<input type="file" accept=".mp4,.mov,.mkv,.avi,.webm" multiple disabled={uploading || busy || currentJobActive} onChange={(event) => uploadFile(event, true)} /></label>}
                </div> : <label className="upload-box">
                  <input type="file" accept={feature === "photo" ? ".png,.jpg,.jpeg,.webp" : ".mp4,.mov,.mkv,.avi,.webm"} multiple={feature === "video"} disabled={uploading || busy || currentJobActive} onChange={uploadFile} />
                  {uploading ? <LoaderCircle className="spin" size={22} color="var(--accent)" /> : <Upload size={22} color="var(--accent)" />}
                  <span className="upload-title">{uploading ? "Menyiapkan pratinjau…" : feature === "video" ? "Pilih satu atau beberapa video" : "Pilih file dari komputer"}</span>
                  <span className="upload-subtitle">{feature === "photo" ? "PNG, JPG, WEBP · Maks. 40 MP" : "MP4, MOV, MKV, AVI, WEBM · Maks. 15 menit per video · Maks. 10 video per batch"}</span>
                </label>}
              </div>
              <div className="field">
                <label className="field-label">Mode subjek</label>
                <div className="choice-row">{["Manusia", "Objek umum"].map((value) => <label className="choice" key={value}><input type="radio" checked={mode === value} disabled={feature === "video" && videoBatchUploads.length > 0 && value === "Objek umum"} onChange={() => setMode(value)} />{value === "Manusia" ? "Manusia otomatis" : "Objek dengan titik"}</label>)}</div>
                {feature === "video" && videoBatchUploads.length > 0 && <p className="field-hint">Batch memakai mode Manusia otomatis untuk semua klip. Mode objek manual tetap tersedia untuk video satu per satu.</p>}
                {mode === "Objek umum" && <p className="field-hint"><MousePointer2 size={12} style={{ verticalAlign: "-2px" }} /> {feature === "photo" ? "Klik objek yang ingin dipertahankan pada foto sumber." : "Klik objek pada frame pertama. Titik hijau menyimpan, titik merah menghapus."}</p>}
              </div>
              {mode === "Objek umum" && uploaded && <div className="field"><div className="choice-row">
                <button type="button" className={"choice-button " + (pointKind ? "selected" : "")} onClick={() => setPointKind(true)}>● Titik simpan</button>
                <button type="button" className={"choice-button " + (!pointKind ? "selected remove" : "")} onClick={() => setPointKind(false)}>● Titik hapus</button>
                <button type="button" className="text-button" onClick={() => setPoints([])}>Bersihkan titik{points.length ? " (" + points.length + ")" : ""}</button>
              </div></div>}
              {!(feature === "video" && videoBatchUploads.length > 0) && <div className="field"><label className="field-label" htmlFor="output-name">Nama hasil</label><input id="output-name" className="control" value={name} onChange={(event) => setName(event.target.value)} placeholder="otomatis dari nama file" /></div>}
              {feature === "video" && <>
                <div className="field"><label className="field-label">Kualitas pemrosesan</label><div className="choice-row">{["Detail", "Cepat"].map((value) => <label className="choice" key={value}><input type="radio" checked={quality === value} onChange={() => setQuality(value)} />{value}</label>)}</div></div>
                <div className="field"><label className="field-label" htmlFor="export-kind">Format hasil</label><select id="export-kind" className="control select-control" value={exportKind} onChange={(event) => setExportKind(event.target.value)}>{EXPORTS.map((item) => <option value={item.value} key={item.value}>{item.label}</option>)}</select></div>
              </>}
            </>}

            {feature === "transcription" && <>
              <div className="field"><label className="field-label" htmlFor="transcription-source">Sumber transkrip</label><select id="transcription-source" className="control select-control" value={transcriptionSource} disabled={busy || currentJobActive} onChange={(event) => { const next = event.target.value as "youtube" | "file"; if (next === "youtube" && transcriptionUpload) { if (transcriptionUpload.id) discardUpload(transcriptionUpload.id); setTranscriptionUpload(null); } setTranscriptionSource(next); }}><option value="youtube">Tautan YouTube</option><option value="file">File audio atau video</option></select></div>
              {transcriptionSource === "youtube" ? <div className="field"><label className="field-label" htmlFor="youtube-url">Tautan video YouTube</label><input id="youtube-url" className="control" type="url" value={youtubeUrl} onChange={(event) => setYoutubeUrl(event.target.value)} placeholder="https://www.youtube.com/watch?v=…" /><p className="field-hint">Audio diproses dengan Whisper multilingual. Video tidak disimpan oleh fitur ini.</p></div> : <div className="field"><label className="field-label">File audio atau video</label><label className="upload-box"><input type="file" accept=".mp4,.mov,.mkv,.avi,.webm,.mp3,.wav,.m4a,.aac,.flac,.ogg,.opus,.wma" disabled={uploading || busy || currentJobActive} onChange={uploadFile} /><Upload size={22} color="var(--accent)" /><span className="upload-title">{uploading ? "Mengunggah file…" : transcriptionUpload?.id ? transcriptionUpload.filename : transcriptionUpload ? `Pilih ulang: ${transcriptionUpload.filename}` : "Pilih file dari komputer"}</span><span className="upload-subtitle">MP4, MOV, MKV, AVI, WEBM · MP3, WAV, M4A, AAC, FLAC, OGG, OPUS, WMA{transcriptionUpload ? ` · ${(transcriptionUpload.size / 1048576).toFixed(1)} MB` : ""}</span></label><p className="field-hint">Untuk TikTok, Instagram, atau situs lain, unduh videonya di alat Unduh media lalu pilih file di sini. File sumber dihapus setelah proses selesai.</p></div>}
              <div className="field"><label className="field-label" htmlFor="language">Bahasa ucapan</label><input id="language" className="control" list="language-list" value={language} onChange={(event) => setLanguage(event.target.value)} placeholder="Cari bahasa atau pilih Auto" /><datalist id="language-list">{languages.map((item) => <option value={item} key={item} />)}</datalist><p className="field-hint">Auto mendeteksi bahasa. Pilih bahasa tertentu bila sudah diketahui.</p></div>
              <div className="field"><label className="field-label" htmlFor="transcript-name">Nama file hasil (opsional)</label><input id="transcript-name" className="control" value={name} onChange={(event) => setName(event.target.value)} placeholder="otomatis dari judul video" /></div>
            </>}

            {feature === "download" && <>
              <div className="field">
                <label className="field-label">Mode unduhan</label>
                <div className="download-mode-tabs" role="tablist" aria-label="Pilih mode unduhan">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={downloadMode === "single"}
                    className={"download-mode-tab " + (downloadMode === "single" ? "active" : "")}
                    disabled={busy || currentJobActive}
                    onClick={() => { setDownloadMode("single"); setError(""); }}
                  >
                    <Link2 size={14} />Satu tautan
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={downloadMode === "batch"}
                    className={"download-mode-tab " + (downloadMode === "batch" ? "active" : "")}
                    disabled={busy || currentJobActive}
                    onClick={() => { closeMediaCapture(); setDownloadMode("batch"); setError(""); }}
                  >
                    <Layers size={14} />Unduh massal (Batch)
                  </button>
                </div>
              </div>

              {downloadMode === "batch" ? (
                <>
                  <div className="field">
                    <label className="field-label" htmlFor="batch-download-urls">Daftar tautan (1 URL per baris · maks. {MAX_DOWNLOAD_BATCH})</label>
                    <textarea
                      id="batch-download-urls"
                      className="control batch-textarea"
                      rows={6}
                      value={batchUrlsText}
                      onChange={(event) => setBatchUrlsText(event.target.value)}
                      placeholder={"https://www.youtube.com/watch?v=…\nhttps://www.tiktok.com/@user/video/…\nhttps://serverhoss.com/e/…"}
                    />
                    <div className="batch-summary-bar" aria-live="polite">
                      {batchSummary.valid.length > 0 ? (
                        <>
                          <span className="batch-count-ok">
                            <Check size={13} />{batchSummary.valid.length} tautan valid
                          </span>
                          {Object.entries(batchSummary.byPlatform).map(([plat, count]) => (
                            <span className="batch-platform-pill" key={plat}>{plat}: {count}</span>
                          ))}
                          {batchSummary.duplicates > 0 && (
                            <span className="batch-warn-pill">{batchSummary.duplicates} duplikat diabaikan</span>
                          )}
                        </>
                      ) : (
                        <span className="field-hint" style={{ margin: 0 }}>
                          Campur tautan YouTube, TikTok, Instagram, Twitter/X, dan Link umum sekaligus — platform dideteksi otomatis per baris.
                        </span>
                      )}
                      {batchSummary.invalid.length > 0 && (
                        <span className="batch-err-pill">{batchSummary.invalid.length} baris bukan URL publik</span>
                      )}
                    </div>
                  </div>
                  <div className="field">
                    <label className="field-label">Kualitas (untuk YouTube, Twitter/X &amp; Link umum)</label>
                    <div className="choice-row">
                      {["Terbaik", "1080p", "720p"].map((value) => (
                        <label className="choice" key={value}>
                          <input type="radio" checked={downloadQuality === value} onChange={() => setDownloadQuality(value)} />
                          {value}
                        </label>
                      ))}
                    </div>
                  </div>
                </>
              ) : (
                <>
                  <div className="field">
                    <label className="field-label" htmlFor="platform">Platform</label>
                    <select
                      id="platform"
                      className="control select-control"
                      value={platform}
                      onChange={(event) => {
                        closeMediaCapture();
                        setCapturedReferer(null);
                        setCapturedSource(null);
                        setAutoDetectedPlatform(null);
                        setPlatform(event.target.value as DownloadPlatform);
                      }}
                    >
                      {(["YouTube", "Instagram", "TikTok", "Twitter/X", "Link umum"] as DownloadPlatform[]).map((item) => (
                        <option key={item} value={item}>{item}</option>
                      ))}
                    </select>
                  </div>
                  <div className="field">
                    <label className="field-label" htmlFor="download-url">Tautan video atau posting foto</label>
                    <input
                      id="download-url"
                      className="control"
                      type="url"
                      value={downloadUrl}
                      onChange={(event) => handleDownloadUrlChange(event.target.value)}
                      placeholder={
                        platform === "Instagram"
                          ? "Tempel tautan posting atau reel Instagram"
                          : platform === "TikTok"
                          ? "Tempel tautan video atau foto TikTok"
                          : platform === "Link umum"
                          ? "Tempel tautan halaman/embed video apa saja, misalnya https://serverhoss.com/e/…"
                          : "Tempel tautan video apa saja (platform terdeteksi otomatis)"
                      }
                    />
                    {autoDetectedPlatform && (
                      <p className="capture-detected-hint" role="status">
                        <ShieldCheck size={14} />
                        <span>
                          Terdeteksi: <strong>{autoDetectedPlatform}</strong>
                          {autoDetectedPlatform === "Link umum" ? " · mode bebas iklan & pop-up aktif" : ""}
                        </span>
                      </p>
                    )}
                    <p className="field-hint">
                      {platform === "Instagram"
                        ? "Posting foto dan carousel ditampilkan per foto; tautan reel/video tetap diunduh sebagai video."
                        : platform === "TikTok"
                        ? "Posting foto ditampilkan per foto. Video memakai TikWM tanpa login, lalu diubah ke H.264 MP4 agar kompatibel di Windows. URL publik video dikirim ke TikWM."
                        : platform === "Link umum"
                        ? "Tempel tautan halaman/embed video publik apa saja. Sistem otomatis membongkar pemutar, memblokir iklan & pop-up, lalu mengunduh aliran video bersih tanpa perlu membuka situsnya."
                        : "Tempel tautan video publik. Jika kamu menempel tautan embed atau situs lain, platform otomatis beralih ke Link umum."}
                    </p>
                    {platform === "Link umum" && (
                      <>
                        <div className="capture-actions">
                          <button
                            type="button"
                            className="secondary-button"
                            onClick={() => openMediaCapture("auto")}
                            disabled={!downloadUrl.trim() || busy || currentJobActive}
                            title="Pindai sumber video di latar belakang tanpa iklan dan pop-up"
                          >
                            <ScanSearch size={15} />
                            Pindai otomatis
                          </button>
                          <button
                            type="button"
                            className="secondary-button"
                            onClick={() => openMediaCapture("interactive")}
                            disabled={!downloadUrl.trim() || busy || currentJobActive}
                            title="Buka halaman di browser dengan pemblokir iklan dan pop-up untuk menekan Play secara manual"
                          >
                            <ExternalLink size={15} />
                            Browser bebas iklan
                          </button>
                        </div>
                        {mediaCapture && (
                          <div className="capture-panel" aria-live="polite">
                            <div className="capture-panel-head">
                              <p className="field-hint">{mediaCapture.message}</p>
                              {!["failed", "cancelled"].includes(mediaCapture.state) && (
                                <button type="button" className="text-button" onClick={closeMediaCapture}>
                                  {mediaCapture.mode === "auto" ? "Hentikan" : "Tutup browser"}
                                </button>
                              )}
                            </div>
                            {Boolean(mediaCapture.blocked_ads && mediaCapture.blocked_ads > 0) && (
                              <div className="capture-shield-note">
                                <ShieldCheck size={14} />
                                <span>{mediaCapture.blocked_ads} iklan &amp; pop-up diblokir otomatis</span>
                              </div>
                            )}
                            {mediaCapture.candidates.map((candidate) => {
                              const meta = mediaCapture.candidate_meta?.[candidate.url];
                              const ref = meta?.referer || downloadUrl.trim() || null;
                              return (
                                <div className="capture-candidate" key={candidate.url}>
                                  <span className="capture-candidate-label">
                                    {formatCandidateLabel(candidate, meta)}
                                  </span>
                                  <div className="capture-candidate-actions">
                                    <button
                                      type="button"
                                      className="text-button capture-download-btn"
                                      disabled={busy || currentJobActive}
                                      onClick={() => startDownloadWithSource(candidate.url, ref, mediaCapture.page_title)}
                                    >
                                      Unduh sumber ini
                                    </button>
                                    <button
                                      type="button"
                                      className="text-button"
                                      onClick={() => useCapturedMedia(candidate.url, ref, mediaCapture.page_title)}
                                    >
                                      Pilih URL
                                    </button>
                                  </div>
                                  <code>{candidate.url}</code>
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </>
                    )}
                  </div>
                  {platform !== "TikTok" && <div className="field"><label className="field-label">Kualitas</label><div className="choice-row">{["Terbaik", "1080p", "720p"].map((value) => <label className="choice" key={value}><input type="radio" checked={downloadQuality === value} onChange={() => setDownloadQuality(value)} />{value}</label>)}</div></div>}
                  <div className="field"><label className="field-label" htmlFor="download-name">Nama file (opsional)</label><input id="download-name" className="control" value={name} onChange={(event) => setName(event.target.value)} placeholder="otomatis dari judul video" /></div>
                </>
              )}
            </>}

            <div className="button-row">
              <button
                className="primary-button"
                type="submit"
                disabled={
                  busy ||
                  currentJobActive ||
                  uploading ||
                  (feature === "video" && !uploaded && videoBatchUploads.length === 0) ||
                  (feature === "photo" && !uploaded) ||
                  (feature === "transcription" && transcriptionSource === "file" && !transcriptionUpload?.id) ||
                  (feature === "download" && downloadMode === "batch" && batchSummary.valid.length === 0)
                }
              >
                {busy || currentJobActive
                  ? <><LoaderCircle size={16} className="spin" /> Sedang diproses</>
                  : <><WandSparkles size={16} />{feature === "download" && downloadMode === "batch" ? `Unduh ${batchSummary.valid.length || ""} Tautan`.trim() : featureAction(feature)}</>}
              </button>
              {currentJobActive && <button className="danger-button" type="button" onClick={cancelJob} aria-label="Batalkan proses"><X size={16} /></button>}
            </div>
            {error && job?.state !== "failed" && <div className="error-box" role="alert">{error}</div>}
            {showResult && jobResult && <div className="success-box"><Check size={14} style={{ verticalAlign: "-3px", marginRight: 5 }} />{job?.state === "cancelled" ? "Dibatalkan · hasil sebagian" : job?.state === "failed" ? "Gagal" : job?.state === "partial" ? "Sebagian selesai" : "Selesai"}{jobResult.items ? ` · ${jobResult.items.filter((item) => item.status === "completed").length}/${jobResult.items.length} ${feature === "download" ? "tautan" : "video"} berhasil` : jobResult.title ? " · " + jobResult.title : ""}{jobResult.words ? " · " + jobResult.words + " kata" : ""}{jobResult.images ? " · " + jobResult.images + " foto" : ""}{jobResult.blocked_ads ? " · " + jobResult.blocked_ads + " iklan diblokir" : ""}</div>}
            {showResult && jobResult?.notice && <p className="field-hint">{jobResult.notice}</p>}
            {feature === "download" && ytdlp && (
              <div className="ytdlp-bar">
                <div className="ytdlp-meta">
                  <strong>Engine yt-dlp · {ytdlp.installed_version}</strong>
                  <span>
                    {ytdlp.update_available && ytdlp.latest_version
                      ? `Tersedia versi ${ytdlp.latest_version}`
                      : ytdlp.last_checked_at
                      ? `Dicek ${ytdlp.last_checked_at}`
                      : "Jaga engine tetap baru untuk YouTube & situs embed"}
                  </span>
                </div>
                <div className="ytdlp-actions">
                  <button
                    type="button"
                    className="secondary-button ytdlp-btn"
                    onClick={checkYtdlpUpdate}
                    disabled={checkingYtdlp || updatingYtdlp}
                  >
                    {checkingYtdlp ? <LoaderCircle size={13} className="spin" /> : <RefreshCw size={13} />}
                    Cek update
                  </button>
                  <button
                    type="button"
                    className={(ytdlp.update_available ? "primary-button" : "secondary-button") + " ytdlp-btn"}
                    onClick={runYtdlpUpdate}
                    disabled={updatingYtdlp || checkingYtdlp}
                  >
                    {updatingYtdlp ? <LoaderCircle size={13} className="spin" /> : <ArrowDownToLine size={13} />}
                    {updatingYtdlp ? "Memperbarui…" : "Perbarui"}
                  </button>
                </div>
                {ytdlpNotice && <p className="ytdlp-notice">{ytdlpNotice}</p>}
              </div>
            )}
            <div className="privacy-note"><ShieldCheck size={15} />Hasil dan riwayat disimpan sementara di cache lokal maksimal 7 hari. Simpan salinan file hanya dengan menekan tombol unduh.</div>
          </div>

          <div className="result-column">
            <div className="result-heading">
              <h3>Pratinjau &amp; hasil</h3>
              <span className="result-meta">
                {jobResult && showResult
                  ? (job?.state === "failed" ? "Rincian kegagalan" : "Siap disimpan")
                  : uploading
                  ? "Menyiapkan pratinjau media"
                  : feature === "download" && mediaCapture
                  ? "Deteksi halaman aktif"
                  : busy || (job && job.kind === feature && !showResult)
                  ? "Konsol pemrosesan aktif"
                  : "Hasil akan muncul di sini"}
              </span>
            </div>

            {uploading ? (
              <div className="media-capture-status" role="status" aria-live="polite">
                <div className="media-capture-icon"><LoaderCircle size={22} className="spin" /></div>
                <b>{uploadProgress !== null && uploadProgress < 1 ? "Mengunggah file" : "Menyiapkan pratinjau media"}</b>
                <p>{uploadProgress !== null && uploadProgress < 1 ? `${Math.round(uploadProgress * 100)}% file terkirim` : "File terkirim. Backend sedang membaca media dan membuat pratinjau."}</p>
                <span>Waktu berjalan · {String(Math.floor(uploadElapsed / 60)).padStart(2, "0")}:{String(uploadElapsed % 60).padStart(2, "0")}</span>
                <div className={`processing-track ${uploadProgress === null || uploadProgress >= 1 ? "is-indeterminate" : ""}`}><span style={uploadProgress !== null && uploadProgress < 1 ? { width: `${uploadProgress * 100}%` } : undefined} /></div>
              </div>
            ) : busy || (job && job.kind === feature && !showResult) ? (
              <TerminalProcessingView
                job={job}
                busy={busy}
                featureTitle={currentFeature.label}
                hasPartialResult={Boolean(job?.result?.items?.length)}
                onViewResult={() => setShowResult(true)}
                onCancel={cancelJob}
              />
            ) : feature === "download" && mediaCapture ? (
              <div className="media-capture-status" role="status" aria-live="polite">
                <div className="media-capture-icon">
                  {["failed", "cancelled"].includes(mediaCapture.state)
                    ? <X size={22} />
                    : mediaCapture.state === "found"
                    ? <Check size={22} />
                    : mediaCapture.state === "waiting" && mediaCapture.mode !== "auto"
                    ? <Monitor size={22} />
                    : <LoaderCircle size={22} className="spin" />}
                </div>
                <b>
                  {mediaCapture.state === "found"
                    ? "Sumber video bersih ditemukan"
                    : mediaCapture.state === "failed"
                    ? "Sumber tidak dapat ditemukan otomatis"
                    : mediaCapture.mode === "auto"
                    ? "Memindai sumber video bebas iklan"
                    : mediaCapture.state === "waiting"
                    ? "Browser bebas iklan aktif"
                    : "Membuka browser bebas iklan"}
                </b>
                <p>{mediaCapture.message}</p>
                {Boolean(mediaCapture.blocked_ads && mediaCapture.blocked_ads > 0) && (
                  <div className="capture-shield-note">
                    <ShieldCheck size={14} />
                    <span>{mediaCapture.blocked_ads} iklan &amp; pop-up diblokir</span>
                  </div>
                )}
                <span>
                  {mediaCapture.state === "found"
                    ? "Klik Unduh sumber ini di sebelah kiri untuk langsung menyimpan video."
                    : mediaCapture.mode === "auto"
                    ? "Menghapus overlay jebakan dan memicu pemutar di latar belakang…"
                    : mediaCapture.state === "waiting"
                    ? "Tekan Play di jendela browser yang terbuka (pop-up otomatis diblokir)."
                    : "Menunggu respons website…"} · {String(Math.floor(captureElapsed / 60)).padStart(2, "0")}:{String(captureElapsed % 60).padStart(2, "0")}
                </span>
                {!["found", "failed", "cancelled"].includes(mediaCapture.state) && (mediaCapture.mode === "auto" || mediaCapture.state !== "waiting") && (
                  <div className="processing-track is-indeterminate"><span /></div>
                )}
              </div>
            ) : showResult && jobResult ? (
              <div>
                <div className="result-nav-bar">
                  <div className="result-status-pill">
                    <Check size={14} strokeWidth={3} />
                    <span>{job?.state === "failed" ? "Rincian kegagalan" : job?.state !== "completed" ? "Hasil sebagian tersedia" : "Hasil siap ditampilkan"}</span>
                  </div>
                  <button
                    type="button"
                    className="btn-show-terminal"
                    onClick={() => setShowResult(false)}
                    title="Kembali ke tampilan terminal log"
                  >
                    <Terminal size={13} />
                    <span>Lihat Log Terminal</span>
                  </button>
                </div>

                {feature === "video" && jobResult.items ? (
                  <div className="video-batch-results">{(jobResult.items as VideoBatchResult[]).map((item, index) => <article className="video-batch-result" key={`${item.filename}-${index}`}>
                    <b>{item.filename}</b>
                    {item.status === "completed" ? <>
                      {item.preview_key && files?.[item.preview_key] && <video className="preview-video" src={fileUrl(files[item.preview_key])} controls playsInline preload="metadata" />}
                      {item.result_key && <FileDownload file={files?.[item.result_key]} />}
                    </> : <p className="error-box">Gagal diproses: {item.error || "Kesalahan tidak diketahui."}</p>}
                  </article>)}</div>
                ) : feature === "download" && jobResult.batch && jobResult.items && files ? (
                  <div className="batch-download-results">
                    {(jobResult.items as DownloadBatchResult[]).some((item) => item.status === "completed") && (
                      <div className="batch-download-toolbar">
                        <span>
                          <strong>{(jobResult.items as DownloadBatchResult[]).filter((item) => item.status === "completed").length}</strong>
                          {" / "}
                          {jobResult.items.length} tautan berhasil diunduh
                        </span>
                        <button
                          type="button"
                          className="secondary-button"
                          onClick={() => downloadAllBatchFiles(jobResult.items as DownloadBatchResult[], files)}
                        >
                          <ArrowDownToLine size={15} />Unduh Semua File
                        </button>
                      </div>
                    )}
                    {(jobResult.items as DownloadBatchResult[]).map((item) => (
                      <article className={"batch-download-card " + (item.status === "failed" ? "is-failed" : "")} key={`${item.index}-${item.url}`}>
                        <div className="batch-download-card-head">
                          <div>
                            <span className="batch-platform-pill">{item.platform}</span>
                            {item.size ? <span className="result-meta" style={{ marginLeft: 8 }}>{formatBytes(item.size)}</span> : null}
                            {item.blocked_ads ? <span className="batch-platform-pill" style={{ marginLeft: 6 }}>{item.blocked_ads} iklan diblokir</span> : null}
                            <h4>{item.index}. {item.title || item.url}</h4>
                          </div>
                        </div>
                        {item.status === "completed" ? (
                          <>
                            {item.result_key && files[item.result_key] && (
                              <>
                                <video className="preview-video" src={fileUrl(files[item.result_key])} controls playsInline preload="metadata" />
                                <FileDownload file={files[item.result_key]} />
                              </>
                            )}
                            {item.image_keys && item.image_keys.length > 0 && (
                              <div className="photo-gallery">
                                {item.image_keys.map((imgKey, idx) => files[imgKey] ? (
                                  <article className="photo-card" key={imgKey}>
                                    <img className="preview-image" src={fileUrl(files[imgKey])} alt={`Foto ${idx + 1}`} />
                                    <div className="photo-card-footer">
                                      <span>Foto {idx + 1}</span>
                                      <a className="secondary-button" href={fileUrl(files[imgKey], true)}><ArrowDownToLine size={15} />Unduh</a>
                                    </div>
                                  </article>
                                ) : null)}
                              </div>
                            )}
                          </>
                        ) : (
                          <p className="error-box" style={{ margin: 0 }}>Gagal: {item.error || "Kesalahan tidak diketahui."}</p>
                        )}
                      </article>
                    ))}
                  </div>
                ) : feature === "video" && files?.preview ? (
                  <>
                    <video className="preview-video" src={fileUrl(files.preview)} controls playsInline preload="metadata" />
                    <FileDownload file={files.result} />
                    <p className="field-hint">Pratinjau hanya menampilkan 5 detik pertama. File lengkap dapat disimpan lewat tombol di atas.</p>
                  </>
                ) : feature === "photo" && files?.result ? (
                  <>
                    <img className="preview-image" src={fileUrl(files.result)} alt="Hasil foto tanpa latar" />
                    <FileDownload file={files.result} />
                    {job?.id && <a className="secondary-button" href={`/image-studio/resize/?photo_job=${encodeURIComponent(job.id)}`}><WandSparkles size={15} />Resize di Image Studio</a>}
                  </>
                ) : feature === "download" && files?.result ? (
                  <>
                    <video className="preview-video" src={fileUrl(files.result)} controls playsInline preload="metadata" />
                    <div className="result-meta result-size">{jobResult?.size ? (jobResult.size / 1048576).toFixed(1) + " MB" : ""}</div>
                    <FileDownload file={files.result} />
                  </>
                ) : feature === "download" && files && jobResult?.images ? (
                  <div className="photo-gallery">
                    {Object.entries(files).map(([key, file], index) => (
                      <article className="photo-card" key={key}>
                        <img className="preview-image" src={fileUrl(file)} alt={`Foto ${index + 1}`} />
                        <div className="photo-card-footer">
                          <span>Foto {index + 1}</span>
                          <a className="secondary-button" href={fileUrl(file, true)}><ArrowDownToLine size={15} />Unduh</a>
                        </div>
                      </article>
                    ))}
                  </div>
                ) : feature === "transcription" && jobResult?.text ? (
                  <>
                    <TranscriptWorkspace jobId={job?.id ?? ""} jsonUrl={files?.json?.url} initialText={jobResult.text} filename={files?.txt?.filename?.replace(/\.txt$/i, "-koreksi.txt")} mediaUrl={transcriptionSource === "file" ? transcriptionUpload?.previewUrl : undefined} mediaType={transcriptionUpload?.mediaType} onLocalSourceDetected={markTranscriptionFileSource} />
                    <p className="field-hint">File asli dari model:</p>
                    <div className="file-links">
                      {["txt", "srt", "vtt", "json"].map((key) => (
                        <a className="file-link" href={fileUrl(files?.[key], true)} key={key}>
                          <FileText size={14} />{key === "json" ? "JSON timestamp kata" : `${key.toUpperCase()} asli`}
                        </a>
                      ))}
                    </div>
                  </>
                ) : null}
              </div>
            ) : (
              <div className="empty-preview">
                <div>
                  <Monitor size={25} />
                  <div>Pilih file atau masukkan tautan di sebelah kiri.<br />Pratinjau dan hasil akan tampil di area ini.</div>
                </div>
              </div>
            )}
          </div>
        </form>
      </section>
    </StudioShell>
  );
}

function FileDownload({ file }: { file?: FileResult }) {
  if (!file) return null;
  return <div className="result-download"><div className="file-result"><FileText size={16} /><span>{file.filename}</span></div><a className="secondary-button" href={fileUrl(file, true)}><ArrowDownToLine size={15} />Simpan file</a></div>;
}

function featureDescription(feature: Feature) {
  return {
    video: "Hilangkan latar video dengan model lokal. Pilih manusia atau tandai objek yang ingin dipertahankan.",
    photo: "Buat foto transparan. Pilih deteksi manusia atau tandai objek secara manual.",
    transcription: "Transkripsikan audio YouTube atau file audio/video dengan teks multilingual dan timestamp per kata.",
    download: "Unduh video dari YouTube, Instagram, TikTok, Twitter/X, atau tautan umum/embed mana pun secara bersih tanpa gangguan iklan dan pop-up.",
  }[feature];
}
function featureAction(feature: Feature) {
  return { video: "Proses video", photo: "Hapus latar", transcription: "Buat transkrip", download: "Unduh media" }[feature];
}
