import json
import io
import logging
import os
import re
import secrets
import shutil
import socket
import stat
import threading
import time
import uuid
import webbrowser
from pathlib import Path
from urllib.parse import urlparse

import torch
import uvicorn
from fastapi import Request, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from removebg.application.pdf_studio import MAX_PDF_BYTES, prepare_pdf_upload, run_pdf_studio, validate_pdf_job
from removebg.application.pdf_editor import MAX_SIGNATURE_BYTES, font_config, font_path, prepare_editor_upload, render_editor_page, run_pdf_editor, validate_pdf_editor_job
from removebg.application.document_scanner import prepare_scan_upload, render_scan, run_document_scan, validate_scan_job
from removebg.application.presentation_studio import inspect_recording_upload, run_presentation_studio, validate_presentation_job
from removebg.application.ocr_studio import run_ocr_studio, validate_ocr_job
from removebg.application.audio_studio import MAX_AUDIO_BYTES, inspect_audio_upload, run_audio_studio, validate_audio_job
from removebg.application.video_studio import MAX_VIDEO_STUDIO_BYTES, inspect_video_studio_upload, run_video_studio, validate_video_studio_job
from removebg.application.subtitles import generate_subtitles, export_subtitles, language_name, validate_document, subtitle_config, subtitle_font, srt_text, inspect_subtitle_upload
from removebg.application.service import run_photo, run_video, safe_name
from removebg.infrastructure import shopee_session
from removebg.application.shopee_scraping import run_shopee_scrape
from removebg.application.transcription import run_file_transcription, run_youtube_transcription
from removebg.application.youtube_download import run_instagram_photo_download, run_tiktok_photo_download, run_tiktok_video_download, run_video_download
from removebg.config import OUTPUTS, PORT, ROOT, prepare_dirs
from removebg.domain import Cancelled
from removebg.infrastructure.media import inspect_video, read_photo
from removebg.infrastructure.adblock_engine import adblock_engine
from removebg.infrastructure.browser_capture import run_browser_capture, run_safe_browser, sanitize_download_headers
from removebg.infrastructure import pc_health, ytdlp_updater
from removebg.modules.decision_support.presentation.router import router as decision_support_router

logger = logging.getLogger(__name__)
WEB_OUT = ROOT / "apps" / "web" / "out"
UPLOAD_DIR = OUTPUTS / "uploads"
MAX_UPLOAD_BYTES = 20 * 1024**3
MAX_VIDEO_BATCH = 10
MAX_DOWNLOAD_BATCH = 20
UPLOAD_TYPES = {
    "subtitle": {".mp4", ".mov", ".mkv", ".avi", ".webm"},
    "presentation": {".webm"},
    "document-scan": {".png", ".jpg", ".jpeg", ".webp"},
    "pdf-editor": {".pdf", ".png"},
    "video-studio": {".mp4", ".mov", ".mkv", ".avi", ".webm"},
    "audio": {".mp4", ".mov", ".mkv", ".avi", ".webm", ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"},
    "ocr": {".pdf", ".png", ".jpg", ".jpeg", ".webp"},
    "pdf": {".pdf", ".png", ".jpg", ".jpeg", ".webp"},
    "video": {".mp4", ".mov", ".mkv", ".avi", ".webm"},
    "photo": {".png", ".jpg", ".jpeg", ".webp"},
    "transcription": {".mp4", ".mov", ".mkv", ".avi", ".webm", ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"},
}
jobs = {}
uploads = {}
writing_uploads = set()
next_upload_sweep = 0.0
media_captures = {}
safe_browsers = {}
state_lock = threading.Lock()
scan_preview_lock = threading.Lock()
work_lock = threading.Lock()
JOB_STORE = OUTPUTS.parent / "jobs.json"
JOB_RETENTION_SECONDS = 7 * 24 * 60 * 60
app = FastAPI(title="RemoveBG Local API", docs_url=None, redoc_url=None)
app.include_router(decision_support_router)
SESSION_TOKEN = secrets.token_urlsafe(32)
DEV_ORIGINS = {"http://127.0.0.1:3000", "http://localhost:3000"}
EXTENSION_ORIGIN_RE = re.compile(r"^chrome-extension://[a-p]{32}$")
EXTENSION_ALLOWED_PATHS = {
    "/api/health",
    "/api/session-token",
    "/api/jobs",
    "/api/adblock/config",
    "/api/adblock/extension/export",
}


@app.middleware("http")
async def protect_local_api(request: Request, call_next):
    host = request.headers.get("host", "").lower()
    if not re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?", host):
        return JSONResponse({"detail": "Host lokal tidak valid."}, status_code=403)
    origin = request.headers.get("origin")
    is_allowed_extension = bool(
        origin
        and EXTENSION_ORIGIN_RE.fullmatch(origin)
        and request.method in {"GET", "POST", "OPTIONS"}
        and (request.url.path in EXTENSION_ALLOWED_PATHS or request.url.path.startswith("/api/jobs/"))
    )
    if origin and origin not in DEV_ORIGINS and origin != f"{request.url.scheme}://{host}" and not is_allowed_extension:
        return JSONResponse({"detail": "Asal permintaan tidak diizinkan."}, status_code=403)
    if request.url.path.startswith("/api/") and request.method not in {"GET", "HEAD", "OPTIONS"}:
        token = request.headers.get("x-mytools-token", "").encode()
        if not secrets.compare_digest(token, SESSION_TOKEN.encode()):
            return JSONResponse({"detail": "Token sesi lokal tidak valid."}, status_code=403)
    return await call_next(request)


@app.get("/api/session-token")
def session_token():
    return JSONResponse({"token": SESSION_TOKEN}, headers={"Cache-Control": "no-store"})


app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(DEV_ORIGINS),
    allow_origin_regex=r"^chrome-extension://[a-p]{32}$",
    allow_methods=["*"],
    allow_headers=["Content-Type", "X-MyTools-Token"],
)


def public_job(job):
    result = {key: job[key] for key in (
        "id", "kind", "state", "progress", "message", "result", "error", "logs",
        "created_at", "started_at", "finished_at", "progress_updated_at",
    )}
    result["logs"] = [{key: value for key, value in log.items() if key != "_at"} for log in job["logs"]]
    if job.get("source_job_id"):
        result["source_job_id"] = job["source_job_id"]
    return result


def save_jobs_locked(*, required=False):
    snapshot = []
    for job in jobs.values():
        snapshot.append({
            key: job[key] for key in (
                "id", "kind", "state", "progress", "message", "result", "error",
                "created_at", "started_at", "finished_at", "progress_updated_at", "logs",
            )
        } | {"files": {
            key: {**item, "path": str(item["path"])} for key, item in job["files"].items()
        }, "corrections": job.get("corrections"), "source_job_id": job.get("source_job_id")})
    temporary = JOB_STORE.with_suffix(".tmp")
    try:
        JOB_STORE.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        temporary.replace(JOB_STORE)
    except OSError:
        logger.exception("Unable to persist job history")
        if required:
            raise


def remove_job_files(job):
    root = OUTPUTS.resolve()
    parents = set()
    for item in job.get("files", {}).values():
        path = Path(item["path"]).resolve()
        if path == root or root not in path.parents:
            continue
        path.unlink(missing_ok=True)
        parents.update(path.parents)
    for folder in sorted(parents, key=lambda path: len(path.parts), reverse=True):
        if folder == root or root not in folder.parents:
            continue
        try:
            folder.rmdir()
        except OSError:
            pass


def restore_jobs():
    if not JOB_STORE.is_file():
        return
    now = time.time()
    root = OUTPUTS.resolve()
    restored = {}
    try:
        stored = json.loads(JOB_STORE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.exception("Unable to read persisted job history")
        return
    for job in stored:
        age_anchor = job.get("finished_at") or job.get("created_at", now)
        if now - age_anchor > JOB_RETENTION_SECONDS:
            remove_job_files(job)
            continue
        files = {}
        for key, item in job.get("files", {}).items():
            path = Path(item["path"]).resolve()
            if root in path.parents and path.is_file():
                files[key] = {**item, "path": path}
        if job.get("state") in {"queued", "running"}:
            job.update(
                state="failed", message="Backend dimulai ulang; pekerjaan ini tidak dapat dilanjutkan otomatis.",
                error="Proses terhenti saat backend dimulai ulang.", finished_at=now,
            )
            job.setdefault("logs", []).append({
                "time": time.strftime("%H:%M:%S"), "progress": round(job.get("progress", 0) * 100),
                "message": job["message"], "_at": now,
            })
        job["files"] = files
        if isinstance(job.get("result"), dict):
            job["result"]["files"] = {
                key: value for key, value in job["result"].get("files", {}).items() if key in files
            }
        job["cancel"] = threading.Event()
        job.setdefault("corrections", None)
        restored[job["id"]] = job
    with state_lock:
        jobs.clear()
        jobs.update(restored)
        save_jobs_locked()


def append_job_log(job, message, progress):
    now = time.time()
    logs = job["logs"]
    last = logs[-1] if logs else None
    changed_stage = last is None or message != last["message"]
    noisy_frame_update = message[:1].isdigit() and " frame · " in message
    milestone = last is not None and abs(progress - last["progress"] / 100) >= 0.05
    elapsed = last is not None and now - last["_at"] >= 5
    if last is None or (changed_stage and not noisy_frame_update) or milestone or (elapsed and noisy_frame_update):
        logs.append({
            "time": time.strftime("%H:%M:%S"),
            "progress": round(progress * 100),
            "message": message,
            "_at": now,
        })
        del logs[:-100]
        return True
    return False


def save_upload(upload_id, kind, path, filename):
    try:
        if kind == "video":
            info, image = inspect_video(path)
            details = {
                "width": info.width,
                "height": info.height,
                "duration": info.duration,
                "fps": float(info.rate),
                "has_audio": info.has_audio,
            }
        else:
            image = read_photo(path)
            details = {"width": image.shape[1], "height": image.shape[0]}
        from PIL import Image

        preview = Image.fromarray(image)
        preview.thumbnail((900, 900), Image.Resampling.LANCZOS)
        preview_path = UPLOAD_DIR / f"{upload_id}.preview.webp"
        preview.save(preview_path, "WEBP", quality=84, method=4)
        uploads[upload_id] = {"kind": kind, "path": path, "filename": filename, "preview": preview_path, "details": details}
        return details
    except BaseException:
        path.unlink(missing_ok=True)
        raise


@app.get("/api/health")
def health():
    gpu = torch.cuda.get_device_name(0) if torch.cuda.is_available() else None
    return {"ok": True, "gpu": gpu}


@app.get("/api/languages")
def languages():
    from transformers.models.whisper.tokenization_whisper import LANGUAGES

    return {"languages": ["Auto", *sorted(LANGUAGES.values())]}


@app.get("/api/subtitles/config")
def subtitles_config():
    return subtitle_config()


@app.get("/api/subtitles/font")
def subtitles_font():
    try:
        path, _ = subtitle_font()
    except ValueError as error:
        raise HTTPException(503, str(error)) from error
    return FileResponse(path, media_type="font/ttf")


@app.post("/api/uploads")
async def create_upload(file: UploadFile = File(...), kind: str = Form(...)):
    if kind not in UPLOAD_TYPES:
        raise HTTPException(400, "Jenis file tidak didukung.")
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in UPLOAD_TYPES[kind]:
        raise HTTPException(400, "Format file tidak didukung.")
    prepare_dirs()
    upload_id = uuid.uuid4().hex
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    path = UPLOAD_DIR / f"{upload_id}{suffix}"
    total = 0
    with state_lock:
        writing_uploads.add(upload_id)
    try:
        with path.open("wb") as target:
            while chunk := await file.read(1024 * 1024):
                total += len(chunk)
                maximum = (MAX_SIGNATURE_BYTES if suffix == ".png" else MAX_PDF_BYTES) if kind == "pdf-editor" else MAX_PDF_BYTES if kind in {"pdf", "ocr", "document-scan"} else MAX_AUDIO_BYTES if kind == "audio" else MAX_VIDEO_STUDIO_BYTES if kind in {"video-studio", "presentation", "subtitle"} else MAX_UPLOAD_BYTES
                if total > maximum:
                    if kind == "pdf-editor":
                        raise HTTPException(413, "PNG tanda tangan maksimal 5 MB; PDF maksimal 25 MB.")
                    raise HTTPException(413, "Ukuran file maksimal 25 MB." if kind in {"pdf", "ocr", "document-scan"} else "Ukuran file maksimal 500 MB." if kind in {"audio", "video-studio", "presentation", "subtitle"} else "Ukuran file maksimal 20 GB.")
                target.write(chunk)
        if kind in {"pdf", "ocr", "pdf-editor", "document-scan"}:
            preview_path = UPLOAD_DIR / f"{upload_id}.preview.webp"
            prepare = prepare_scan_upload if kind == "document-scan" else prepare_editor_upload if kind == "pdf-editor" else prepare_pdf_upload
            details = await run_in_threadpool(prepare, path, preview_path)
            uploads[upload_id] = {"kind": kind, "path": path, "preview": preview_path, "filename": Path(file.filename).name, "details": details}
        elif kind in {"audio", "video-studio", "presentation", "subtitle"}:
            inspect = inspect_subtitle_upload if kind == "subtitle" else inspect_recording_upload if kind == "presentation" else inspect_audio_upload if kind == "audio" else inspect_video_studio_upload
            details = await run_in_threadpool(inspect, path)
            if kind == "subtitle" and not details["has_audio"]:
                raise ValueError("Video ini tidak memiliki audio. Pilih video dengan ucapan.")
            uploads[upload_id] = {"kind": kind, "path": path, "preview": path, "filename": Path(file.filename).name, "details": details}
        elif kind == "transcription":
            details = {"size": total}
            uploads[upload_id] = {"kind": kind, "path": path, "preview": None, "filename": file.filename, "details": details}
        else:
            details = save_upload(upload_id, kind, path, Path(file.filename).name)
        return {"id": upload_id, "kind": kind, "filename": file.filename, "details": details,
                "preview_url": f"/api/uploads/{upload_id}/preview" if kind != "transcription" else None}
    except HTTPException:
        path.unlink(missing_ok=True)
        raise
    except Exception as error:
        path.unlink(missing_ok=True)
        raise HTTPException(400, str(error)) from error
    finally:
        with state_lock:
            writing_uploads.discard(upload_id)
        await file.close()


@app.get("/api/uploads/{upload_id}/preview")
def upload_preview(upload_id: str):
    item = uploads.get(upload_id)
    if not item or not item.get("preview") or not item["preview"].is_file():
        raise HTTPException(404, "Pratinjau sudah tidak tersedia.")
    return FileResponse(item["preview"], media_type=None if item["kind"] in {"audio", "video-studio", "presentation"} else "image/webp")


@app.get("/api/pdf-editor/config")
def editor_configuration():
    return font_config()


@app.post("/api/uploads/{upload_id}/scan-preview")
def scan_preview(upload_id: str, options: dict):
    with scan_preview_lock:
        with state_lock:
            item = uploads.get(upload_id)
            if not item or item["kind"] != "document-scan" or not item["path"].is_file():
                raise HTTPException(404, "Foto scan tidak tersedia. Pilih ulang foto.")
            details = dict(item["details"])
            source = io.BytesIO(item["path"].read_bytes())
        try:
            with source, render_scan(source, options, details, preview=True) as image:
                stream = io.BytesIO(); image.save(stream, "PNG")
                return Response(stream.getvalue(), media_type="image/png", headers={"Cache-Control": "no-store"})
        except ValueError as error:
            raise HTTPException(400, str(error)) from error


@app.get("/api/pdf-editor/font")
def editor_font():
    return FileResponse(font_path(), media_type="font/ttf", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/uploads/{upload_id}/editor-page/{number}")
def editor_page(upload_id: str, number: int):
    item = uploads.get(upload_id)
    if not item or item["kind"] != "pdf-editor" or item["details"]["format"] != "pdf" or not 1 <= number <= item["details"]["pages"]:
        raise HTTPException(404, "Halaman/sumber editor tidak tersedia. Pilih ulang PDF.")
    try:
        data = render_editor_page(item["path"], number - 1)
    except (ValueError, OSError) as error:
        raise HTTPException(400, "Pratinjau halaman belum dapat dibuat. Pilih ulang PDF.") from error
    return Response(data, media_type="image/png", headers={"Cache-Control": "no-store"})


def release_upload(upload_id, *, worker=False):
    with state_lock:
        item = uploads.get(upload_id)
        if item and item.get("in_use") and not worker:
            raise HTTPException(409, "File sedang digunakan oleh pekerjaan.")
        uploads.pop(upload_id, None)
    if item:
        item["path"].unlink(missing_ok=True)
        if item.get("preview"):
            item["preview"].unlink(missing_ok=True)


def expire_uploads(*, startup=False):
    global next_upload_sweep
    with state_lock:
        now = time.time()
        if not startup and now < next_upload_sweep:
            return
        next_upload_sweep = now + 3600
        if not UPLOAD_DIR.is_dir():
            return
        if any(getattr(folder.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
               or folder.is_symlink() for folder in (UPLOAD_DIR, UPLOAD_DIR.parent, UPLOAD_DIR.parent.parent)):
            return
        cutoff = now - 24 * 3600
        extensions = set.union(*UPLOAD_TYPES.values()) | {".webp"}
        for path in UPLOAD_DIR.iterdir():
            uid = path.name.removesuffix(".preview.webp") if path.name.endswith(".preview.webp") else path.stem
            if (uid in writing_uploads or uploads.get(uid, {}).get("in_use")
                    or not re.fullmatch("[a-f0-9]{32}", uid) or path.suffix not in extensions):
                continue
            try:
                unclaimed_at_restart = startup and uid not in uploads
                if (not path.is_symlink() and path.is_file()
                        and (unclaimed_at_restart or path.stat().st_mtime < cutoff)):
                    path.unlink()
                    uploads.pop(uid, None)
            except OSError:
                logger.warning("Staged upload cleanup deferred")


@app.delete("/api/uploads/{upload_id}")
def delete_upload(upload_id: str):
    release_upload(upload_id)
    return {"ok": True}


def register_file(job, key, path, filename, inline=False):
    job["files"][key] = {"path": Path(path), "filename": filename, "inline": inline}
    return {"url": f"/api/jobs/{job['id']}/files/{key}", "filename": filename}


def _detect_download_platform(url: str, requested: str | None = None) -> str:
    valid = {"YouTube", "Instagram", "TikTok", "Twitter/X", "Link umum"}
    if requested in valid:
        return requested
    host = (urlparse(str(url or "").strip()).hostname or "").lower().removeprefix("www.")
    if host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com"):
        return "YouTube"
    if host == "instagram.com" or host.endswith(".instagram.com"):
        return "Instagram"
    if host == "tiktok.com" or host.endswith(".tiktok.com"):
        return "TikTok"
    if host in {"twitter.com", "x.com"} or host.endswith((".twitter.com", ".x.com")):
        return "Twitter/X"
    return "Link umum"


def _execute_single_download(job, payload: dict, progress, cancel, key_prefix: str = ""):
    url = str(payload.get("url", "")).strip()
    platform = _detect_download_platform(url, payload.get("platform"))
    result_key = f"{key_prefix}result"
    if platform == "TikTok" and "/photo/" in url.lower():
        result = run_tiktok_photo_download(url, payload.get("name", ""), progress, cancel)
        files = {
            f"{key_prefix}image_{index}": register_file(job, f"{key_prefix}image_{index}", image["path"], image["filename"], inline=True)
            for index, image in enumerate(result["images"], 1)
        }
        return files, {"title": result["title"], "images": len(result["images"])}
    if platform == "TikTok":
        result = run_tiktok_video_download(url, payload.get("name", ""), progress, cancel)
        files = {result_key: register_file(job, result_key, result["path"], Path(result["path"]).name, inline=True)}
        return files, {"title": result["title"], "size": result["size"]}
    if platform == "Instagram" and "/p/" in url.lower():
        photo_error = None
        try:
            result = run_instagram_photo_download(url, payload.get("name", ""), progress, cancel)
        except Cancelled:
            raise
        except Exception as error:
            photo_error = error
            result = None
        if result:
            files = {
                f"{key_prefix}image_{index}": register_file(job, f"{key_prefix}image_{index}", image["path"], image["filename"], inline=True)
                for index, image in enumerate(result["images"], 1)
            }
            return files, {
                "title": result["title"],
                "images": len(result["images"]),
                "notice": result.get("notice"),
            }
        try:
            result = run_video_download(
                url, platform, payload.get("quality", "Terbaik"), payload.get("name", ""), progress, cancel,
            )
        except Exception as video_error:
            if photo_error:
                photo_message = str(photo_error).lower()
                if "no video" in str(video_error).lower() and any(
                    text in photo_message for text in ("login", "tanpa login", "akses publik")
                ):
                    raise ValueError(
                        "Instagram tidak membuka foto posting ini melalui akses publik tanpa login. "
                        "Jalur video tidak berlaku karena posting tersebut tidak berisi video."
                    ) from video_error
                raise ValueError(f"Gagal mengambil media Instagram. Foto: {photo_error} Video: {video_error}") from video_error
            raise
        files = {result_key: register_file(job, result_key, result["path"], Path(result["path"]).name, inline=True)}
        return files, {"title": result["title"], "size": result["size"]}

    captured_headers = sanitize_download_headers(payload.get("http_headers")) or None
    title_hint = None
    capture_blocked_ads = 0
    capture_id = str(payload.get("capture_id") or "").strip()
    if platform == "Link umum" and capture_id:
        cap = media_captures.get(capture_id) or safe_browsers.get(capture_id)
        if cap:
            cap_hdrs = (cap.get("candidate_headers") or {}).get(url)
            if cap_hdrs:
                captured_headers = cap_hdrs
            title_hint = cap.get("page_title") or None
            capture_blocked_ads = int(cap.get("blocked_ads") or 0) + int(cap.get("blocked_popups") or 0)
    result = run_video_download(
        url,
        platform,
        payload.get("quality", "Terbaik"),
        payload.get("name", ""),
        progress,
        cancel,
        http_headers=captured_headers,
        title_hint=title_hint,
        blocked_ads=capture_blocked_ads,
        referer=payload.get("referer"),
    )
    files = {result_key: register_file(job, result_key, result["path"], Path(result["path"]).name, inline=True)}
    metadata = {"title": result["title"], "size": result["size"]}
    if result.get("blocked_ads"):
        metadata["blocked_ads"] = result["blocked_ads"]
    return files, metadata


def run_job(job, payload):
    cancel = job["cancel"]

    def progress(value, message):
        with state_lock:
            val = max(job["progress"], min(float(value), 1))
            msg = str(message)
            job.update(progress=val, message=msg, progress_updated_at=time.time())
            if append_job_log(job, msg, val):
                save_jobs_locked()

    try:
        while not work_lock.acquire(timeout=0.25):
            if cancel.is_set():
                raise Cancelled("Proses dibatalkan.")
            progress(0.01, "Menunggu pekerjaan lain selesai…")
        try:
            if cancel.is_set():
                raise Cancelled("Proses dibatalkan.")
            with state_lock:
                job.update(state="running", started_at=time.time())
                append_job_log(job, "Worker mulai menjalankan pekerjaan.", job["progress"])
                save_jobs_locked()
            kind = payload["kind"]
            final_state, final_message = "completed", "Selesai."
            video_items = []
            if kind == "video" and payload.get("upload_ids"):
                for upload_id in payload["upload_ids"]:
                    item = uploads.get(str(upload_id))
                    if not item or item["kind"] != "video":
                        raise ValueError("Salah satu file video batch sudah tidak tersedia. Pilih ulang file tersebut.")
                    video_items.append((str(upload_id), item))
            if kind in UPLOAD_TYPES and payload.get("upload_id"):
                item = uploads.get(str(payload.get("upload_id", "")))
                if not item or item["kind"] != kind:
                    raise ValueError("File sumber tidak ditemukan. Unggah kembali file.")
                source = item["path"]
            if kind == "video":
                if video_items:
                    files, batch_results = {}, []
                    count = len(video_items)
                    output_names = payload.get("output_names", [])
                    used_names = set()
                    for index, (upload_id, item) in enumerate(video_items, 1):
                        filename = item.get("filename") or Path(item["path"]).name
                        requested_name = output_names[index - 1] if isinstance(output_names, list) and index <= len(output_names) else ""
                        output_name = safe_name(str(requested_name).strip(), f"{Path(filename).stem}-hasil")
                        base_name, suffix = output_name, 2
                        while output_name.casefold() in used_names:
                            output_name = f"{base_name}-{suffix}"
                            suffix += 1
                        used_names.add(output_name.casefold())
                        def item_progress(value, message):
                            progress(((index - 1) + min(max(float(value), 0), 1)) / count,
                                     f"[{index}/{count}] {filename}: {message}")
                        if cancel.is_set():
                            raise Cancelled("Batch video dibatalkan.")
                        try:
                            result, preview, report = run_video(
                                str(item["path"]), payload.get("mode", "Manusia"), payload.get("quality", "Detail"),
                                payload.get("points", []), payload.get("export", "transparent"), False,
                                cancel, item_progress, output_name=output_name,
                            )
                            result_key, preview_key = f"result_{index}", f"preview_{index}"
                            files[result_key] = register_file(job, result_key, result, Path(result).name, inline=True)
                            files[preview_key] = register_file(job, preview_key, preview, Path(preview).name, inline=True)
                            batch_results.append({"filename": filename, "status": "completed", "result_key": result_key, "preview_key": preview_key, "report": report})
                            with state_lock:
                                job["result"] = {"items": batch_results.copy(), "files": files.copy()}
                                save_jobs_locked()
                        except Cancelled:
                            raise
                        except Exception as error:
                            batch_results.append({"filename": filename, "status": "failed", "error": str(error)})
                            item_progress(1, f"Gagal: {error}")
                        finally:
                            release_upload(upload_id, worker=True)
                    metadata = {"items": batch_results}
                    succeeded = sum(item["status"] == "completed" for item in batch_results)
                    if succeeded < count:
                        final_state = "partial" if succeeded else "failed"
                        final_message = f"{succeeded}/{count} video berhasil diproses."
                else:
                    progress(0.02, "Memuat model dan memproses video…")
                    result, preview, report = run_video(
                        str(source), payload.get("mode", "Manusia"), payload.get("quality", "Detail"),
                        payload.get("points", []), payload.get("export", "transparent"), False,
                        cancel, progress, output_name=payload.get("name"),
                    )
                    files = {
                        "result": register_file(job, "result", result, Path(result).name, inline=True),
                        "preview": register_file(job, "preview", preview, Path(preview).name, inline=True),
                    }
                    metadata = {"report": report}
            elif kind == "photo":
                progress(0.02, "Memuat model dan menghapus latar foto…")
                result = run_photo(
                    str(source), payload.get("mode", "Manusia"), "Detail",
                    payload.get("points", []), output_name=payload.get("name"),
                    cancel=cancel, progress=progress,
                )
                if cancel.is_set():
                    Path(result).unlink(missing_ok=True)
                    Path(result).parent.rmdir()
                    raise Cancelled("Proses dibatalkan.")
                files = {"result": register_file(job, "result", result, Path(result).name, inline=True)}
                metadata = {}
            elif kind == "transcription":
                if payload.get("upload_id"):
                    result = run_file_transcription(
                        source, item.get("filename") or Path(source).name,
                        payload.get("language", "Auto"), payload.get("name", ""), progress, cancel,
                    )
                else:
                    result = run_youtube_transcription(
                        payload.get("url", ""), payload.get("language", "Auto"), payload.get("name", ""),
                        progress, cancel,
                    )
                files = {
                    key: register_file(job, key, result[key], Path(result[key]).name)
                    for key in ("txt", "srt", "vtt", "json")
                }
                metadata = {key: result[key] for key in ("text", "title", "words", "sentences")}
                metadata["source_type"] = "file" if payload.get("upload_id") else "youtube"
            elif kind == "download":
                if isinstance(payload.get("urls"), list):
                    entries = payload["urls"]
                    count = len(entries)
                    batch_results = []
                    files = {}
                    for index, raw_entry in enumerate(entries, 1):
                        if cancel.is_set():
                            final_state = "cancelled"
                            final_message = f"Dibatalkan ({len([i for i in batch_results if i['status'] == 'completed'])}/{count} selesai)."
                            break
                        entry = raw_entry if isinstance(raw_entry, dict) else {"url": str(raw_entry)}
                        entry_url = str(entry.get("url", "")).strip()
                        entry_platform = _detect_download_platform(entry_url, entry.get("platform"))
                        entry_payload = {
                            "url": entry_url,
                            "platform": entry_platform,
                            "quality": entry.get("quality") or payload.get("quality", "Terbaik"),
                            "name": entry.get("name", ""),
                            "referer": entry.get("referer"),
                            "capture_id": entry.get("capture_id"),
                            "http_headers": entry.get("http_headers"),
                        }
                        item_progress = lambda fraction, message, i=index, total=count, p=entry_platform: progress(
                            ((i - 1) + max(0.0, min(1.0, float(fraction)))) / total,
                            f"[{i}/{total} · {p}] {message}",
                        )
                        item_progress(0.01, f"Memulai unduhan {entry_url[:64]}…")
                        try:
                            item_files, item_meta = _execute_single_download(
                                job, entry_payload, item_progress, cancel, key_prefix=f"item_{index}_",
                            )
                            files.update(item_files)
                            result_key = f"item_{index}_result" if f"item_{index}_result" in item_files else None
                            image_keys = [k for k in item_files if k.startswith(f"item_{index}_image_")]
                            batch_results.append({
                                "index": index,
                                "url": entry_url,
                                "platform": entry_platform,
                                "title": item_meta.get("title") or entry_url,
                                "status": "completed",
                                **({"result_key": result_key} if result_key else {}),
                                **({"image_keys": image_keys, "images": len(image_keys)} if image_keys else {}),
                                **({"size": item_meta["size"]} if item_meta.get("size") else {}),
                                **({"blocked_ads": item_meta["blocked_ads"]} if item_meta.get("blocked_ads") else {}),
                                **({"notice": item_meta["notice"]} if item_meta.get("notice") else {}),
                            })
                            item_progress(1, f"Selesai: {item_meta.get('title') or entry_url}")
                        except Cancelled:
                            final_state = "cancelled"
                            final_message = f"Dibatalkan ({len([i for i in batch_results if i['status'] == 'completed'])}/{count} selesai)."
                            break
                        except Exception as error:
                            batch_results.append({
                                "index": index,
                                "url": entry_url,
                                "platform": entry_platform,
                                "title": entry_url,
                                "status": "failed",
                                "error": str(error),
                            })
                            item_progress(1, f"Gagal: {error}")
                    succeeded = sum(1 for item in batch_results if item["status"] == "completed")
                    metadata = {
                        "batch": True,
                        "total": count,
                        "succeeded": succeeded,
                        "items": batch_results,
                    }
                    if final_state != "cancelled":
                        if succeeded == count:
                            final_message = f"Semua {count} tautan berhasil diunduh."
                        elif succeeded > 0:
                            final_state = "partial"
                            final_message = f"{succeeded}/{count} tautan berhasil diunduh."
                        else:
                            final_state = "failed"
                            final_message = f"0/{count} tautan berhasil diunduh."
                else:
                    files, metadata = _execute_single_download(job, payload, progress, cancel)
            elif kind == "subtitle":
                if payload["operation"] == "transcribe":
                    result = generate_subtitles(item, payload["language"], cancel, progress)
                else:
                    parent = jobs[job["source_job_id"]]
                    source_item = {"path": parent["files"]["source"]["path"], "filename": parent["result"]["source_name"]}
                    result = export_subtitles(source_item, payload["document"], parent["id"], cancel, progress)
                outputs = result.pop("files")
                files = {key: register_file(job, key, path, path.name, key in {"source", "result"}) for key, path in outputs.items()}
                metadata = result
            elif kind in {"audio", "video-studio"}:
                result = (run_audio_studio if kind == "audio" else run_video_studio)(item, payload, cancel, progress)
                result_path = result.pop("path")
                files = {"result": register_file(job, "result", result_path, result_path.name, True)}
                metadata = result
            elif kind == "presentation":
                result = run_presentation_studio([uploads[uid] for uid in payload["upload_ids"]],payload,cancel,progress)
                path = result.pop("path")
                files = {"result": register_file(job,"result",path,path.name,True)}
                metadata = result
            elif kind == "ocr":
                result = run_ocr_studio(item, payload, cancel, progress)
                output_files = result.pop("files")
                files = {key: register_file(job, key, path, path.name, key.startswith("page_")) for key, path in output_files.items()}
                metadata = result
            elif kind in {"pdf-editor", "document-scan"}:
                worker = run_document_scan if kind == "document-scan" else run_pdf_editor
                result = worker([uploads[uid] for uid in payload["upload_ids"]], payload, cancel, progress)
                path, preview = result.pop("path"), result.pop("preview")
                files = {"result": register_file(job, "result", path, path.name),
                         "preview": register_file(job, "preview", preview, preview.name, True)}
                metadata = result
            elif kind == "pdf":
                sources = [uploads[uid] for uid in payload["upload_ids"]]
                result = run_pdf_studio(sources, payload, cancel, progress)
                result_path = Path(result.pop("path"))
                preview_path = result.pop("preview")
                files = {"result": register_file(job, "result", result_path, result_path.name)}
                if preview_path:
                    files["preview"] = register_file(job, "preview", preview_path, "preview.png", True)
                metadata = result
            elif kind == "scraping":
                url = str(payload.get("url", ""))
                result = run_shopee_scrape(
                    url=url,
                    max_reviews=int(payload.get("limit", 50)),
                    star_filter=int(payload.get("star", 0)),
                    with_media_only=bool(payload.get("media_only", False)),
                    with_comment_only=bool(payload.get("comment_only", False)),
                    cookies=str(payload.get("cookie", "")),
                    use_browser=bool(payload.get("use_browser", False)),
                    output_name=payload.get("name", ""),
                    progress=progress,
                    cancel=cancel,
                )
                files = {
                    "csv": register_file(job, "csv", result["path_csv"], Path(result["path_csv"]).name),
                    "json": register_file(job, "json", result["path_json"], Path(result["path_json"]).name),
                }
                metadata = {
                    "title": result["title"],
                    "total": result["total_reviews"],
                    "preview_rows": result.get("preview_rows", []),
                    "complete": result.get("complete", True),
                    "all_reviews": result.get("all_reviews", False),
                    "stop_reason": result.get("stop_reason", ""),
                }
                if not metadata["complete"]:
                    final_state = "partial"
                final_message = result.get("message") or final_message
            else:
                raise ValueError("Jenis pekerjaan tidak dikenal.")
            with state_lock:
                job["result"] = {**metadata, "files": files}
                job["state"] = final_state
                if final_state == "failed":
                    job["error"] = final_message
                job["progress"] = 1
                job["message"] = final_message
                job["finished_at"] = time.time()
                append_job_log(job, final_message, 1)
                save_jobs_locked()
        finally:
            work_lock.release()
    except Cancelled as error:
        with state_lock:
            job["state"] = "cancelled"
            job["message"] = str(error) or "Proses dibatalkan."
            job["finished_at"] = time.time()
            append_job_log(job, job["message"], job.get("progress", 0))
            save_jobs_locked()
    except Exception as error:
        logger.exception("Local processing job failed")
        with state_lock:
            job["state"] = "failed"
            job["error"] = str(error)
            job["message"] = "Proses gagal."
            job["finished_at"] = time.time()
            append_job_log(job, f"Gagal: {error}", job.get("progress", 0))
            save_jobs_locked()
    finally:
        for uid in job.get("upload_ids", []):
            release_upload(uid, worker=True)


@app.delete("/api/shopee/session")
def forget_shopee_session():
    with state_lock:
        shopee_session.COOKIES_FILE.unlink(missing_ok=True)
    return {"ok": True}


@app.post("/api/jobs")
def create_job(payload: str = Form(...)):
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as error:
        raise HTTPException(400, "Data pekerjaan tidak valid.") from error
    if not isinstance(data, dict):
        raise HTTPException(400, "Data pekerjaan harus berupa objek.")
    kind = data.get("kind")
    if not isinstance(kind, str) or kind not in {"video", "photo", "transcription", "download", "scraping", "pdf", "ocr", "audio", "video-studio", "pdf-editor", "document-scan", "presentation", "subtitle"}:
        raise HTTPException(400, "Jenis pekerjaan tidak dikenal.")
    if "upload_ids" in data and kind not in {"video", "pdf", "pdf-editor", "document-scan", "presentation"}:
        raise HTTPException(400, "Batch unggahan hanya tersedia untuk pemrosesan video.")
    if kind == "video" and "upload_ids" in data:
        upload_ids = data["upload_ids"]
        if not isinstance(upload_ids, list) or not 1 <= len(upload_ids) <= MAX_VIDEO_BATCH or len(set(map(str, upload_ids))) != len(upload_ids):
            raise HTTPException(400, f"Pilih 1–{MAX_VIDEO_BATCH} video untuk satu batch.")
        if any(not uploads.get(str(upload_id)) or uploads[str(upload_id)]["kind"] != "video" for upload_id in upload_ids):
            raise HTTPException(404, "Salah satu file video batch sudah tidak tersedia. Unggah ulang file tersebut.")
        output_names = data.get("output_names")
        if output_names is not None and (not isinstance(output_names, list) or len(output_names) != len(upload_ids) or any(not isinstance(name, str) for name in output_names)):
            raise HTTPException(400, "Nama hasil harus tersedia untuk setiap video batch.")
    elif kind in {"video", "photo"} and not data.get("upload_id"):
        raise HTTPException(400, "Pilih file terlebih dahulu.")
    if kind == "transcription" and data.get("upload_id"):
        source_upload = uploads.get(str(data["upload_id"]))
        if not source_upload or source_upload["kind"] != "transcription":
            raise HTTPException(404, "File audio/video tidak tersedia. Unggah kembali file tersebut.")
    if kind == "scraping" and not str(data.get("url", "")).strip():
        raise HTTPException(400, "Masukkan tautan terlebih dahulu.")
    if kind == "download":
        if "urls" in data:
            raw_urls = data.get("urls")
            if not isinstance(raw_urls, list) or not 1 <= len(raw_urls) <= MAX_DOWNLOAD_BATCH:
                raise HTTPException(400, f"Batch unduhan menerima 1–{MAX_DOWNLOAD_BATCH} tautan.")
            normalized_urls = []
            for entry in raw_urls:
                item_dict = entry if isinstance(entry, dict) else {"url": str(entry or "")}
                clean_item_url = str(item_dict.get("url", "")).strip()
                if not clean_item_url or not clean_item_url.lower().startswith(("http://", "https://")):
                    raise HTTPException(400, "Semua baris dalam batch harus berupa URL http:// atau https:// yang valid.")
                normalized_urls.append({
                    "url": clean_item_url,
                    "platform": item_dict.get("platform"),
                    "name": str(item_dict.get("name") or "").strip(),
                    "referer": item_dict.get("referer"),
                    "quality": item_dict.get("quality"),
                })
            data["urls"] = normalized_urls
        elif not str(data.get("url", "")).strip():
            raise HTTPException(400, "Masukkan tautan terlebih dahulu.")
    if kind == "transcription" and not data.get("upload_id") and not str(data.get("url", "")).strip():
        raise HTTPException(400, "Masukkan tautan YouTube atau pilih file audio/video.")
    job_id = uuid.uuid4().hex
    job = {
        "id": job_id,
        "kind": kind,
        "state": "queued",
        "progress": 0,
        "message": "Menyiapkan pekerjaan…",
        "result": None,
        "error": None,
        "cancel": threading.Event(),
        "files": {},
        "corrections": None,
        "created_at": time.time(),
        "started_at": None,
        "finished_at": None,
        "progress_updated_at": time.time(),
        "logs": [
            {
                "time": time.strftime("%H:%M:%S"),
                "progress": 0,
                "message": "Menyiapkan pekerjaan…",
                "_at": time.time(),
            }
        ],
    }
    with state_lock:
        if kind == "subtitle":
            operation = data.get("operation")
            if operation == "transcribe":
                uid = data.get("upload_id")
                if not isinstance(uid, str) or uid not in uploads or uploads[uid]["kind"] != kind:
                    raise HTTPException(404, "Pilih ulang video untuk membuat subtitle.")
                if data.get("source_job_id"):
                    raise HTTPException(400, "Sumber subtitle tidak valid.")
                try:
                    data["language"] = language_name(data.get("language", "Auto"))
                except ValueError as error:
                    raise HTTPException(400, str(error)) from error
            elif operation == "export":
                parent_id = data.get("source_job_id")
                parent = jobs.get(parent_id) if isinstance(parent_id, str) else None
                if not parent or parent["kind"] != kind or parent["state"] != "completed" or (parent.get("result") or {}).get("operation") != "transcribe":
                    raise HTTPException(404, "Sumber subtitle tidak tersedia. Buka kembali pekerjaan pembuatan subtitle.")
                source_file = parent["files"].get("source")
                if not source_file or not Path(source_file["path"]).is_file():
                    raise HTTPException(404, "Video sumber sudah tidak tersedia. Pilih ulang video.")
                if data.get("upload_id"):
                    raise HTTPException(400, "Ekspor memakai video pekerjaan subtitle, bukan unggahan baru.")
                try:
                    data["document"] = validate_document(data.get("document"), parent["result"]["duration"])
                except ValueError as error:
                    raise HTTPException(400, str(error)) from error
                if not subtitle_config()["burn_available"]:
                    raise HTTPException(503, subtitle_config()["message"])
                job["source_job_id"] = parent_id
            else:
                raise HTTPException(400, "Pilih pembuatan atau ekspor subtitle.")
        if kind == "presentation":
            ids = data.get("upload_ids")
            if not isinstance(ids,list) or not 1 <= len(ids) <= 2 or any(not isinstance(uid,str) for uid in ids) or len(set(ids))!=len(ids) or data.get("upload_id"):
                raise HTTPException(400,"Pilih rekaman utama dan opsional satu webcam.")
            if any(uid not in uploads or uploads[uid]["kind"]!=kind for uid in ids):
                raise HTTPException(404,"Rekaman sementara tidak tersedia. Coba lagi dari cadangan browser.")
            try:
                validate_presentation_job(data,[uploads[uid] for uid in ids])
            except ValueError as error:
                raise HTTPException(400,str(error)) from error
        if kind == "document-scan":
            ids = data.get("upload_ids")
            if not isinstance(ids, list) or not 1 <= len(ids) <= 10 or any(not isinstance(uid, str) for uid in ids) or len(set(ids)) != len(ids) or data.get("upload_id"):
                raise HTTPException(400, "Pilih 1–10 foto dokumen yang berbeda.")
            if any(uid not in uploads or uploads[uid]["kind"] != kind for uid in ids):
                raise HTTPException(404, "Foto dokumen tidak tersedia. Pilih ulang foto.")
            try:
                validate_scan_job(data, [uploads[uid] for uid in ids])
            except ValueError as error:
                raise HTTPException(400, str(error)) from error
        if kind == "pdf-editor":
            ids = data.get("upload_ids")
            if not isinstance(ids, list) or not 1 <= len(ids) <= 2 or any(not isinstance(uid, str) for uid in ids) or len(set(ids)) != len(ids) or data.get("upload_id"):
                raise HTTPException(400, "Pilih satu PDF dan opsional satu PNG tanda tangan.")
            if any(uid not in uploads or uploads[uid]["kind"] != kind for uid in ids):
                raise HTTPException(404, "Sumber editor tidak tersedia. Pilih ulang file.")
            try:
                validate_pdf_editor_job(data, [uploads[uid] for uid in ids])
            except ValueError as error:
                raise HTTPException(400, str(error)) from error
        if kind in {"audio", "video-studio"}:
            uid = data.get("upload_id")
            if not isinstance(uid, str) or uid not in uploads or uploads[uid]["kind"] != kind:
                raise HTTPException(404, "Pilih ulang file untuk Audio/Video Studio.")
            try:
                (validate_audio_job if kind == "audio" else validate_video_studio_job)(data, uploads[uid])
            except ValueError as error:
                raise HTTPException(400, str(error)) from error
        if kind == "ocr":
            uid = data.get("upload_id")
            if not isinstance(uid, str) or uid not in uploads or uploads[uid]["kind"] != "ocr":
                raise HTTPException(404, "Pilih ulang gambar/PDF untuk OCR.")
            try:
                validate_ocr_job(data, uploads[uid])
            except ValueError as error:
                raise HTTPException(400, str(error)) from error
        if kind == "pdf":
            ids = data.get("upload_ids")
            if not isinstance(ids, list) or not 1 <= len(ids) <= 10 or any(not isinstance(uid, str) for uid in ids) or len(set(ids)) != len(ids) or data.get("upload_id"):
                raise HTTPException(400, "Pilih 1–10 file PDF/gambar yang berbeda.")
            if any(uid not in uploads or uploads[uid]["kind"] != "pdf" for uid in ids):
                raise HTTPException(404, "File PDF/gambar sudah tidak tersedia. Pilih ulang file.")
            try:
                validate_pdf_job(data, [uploads[uid] for uid in ids])
            except ValueError as error:
                raise HTTPException(400, str(error)) from error
        if kind == "scraping" and data.get("use_saved_cookie") is True:
            if data.get("cookie", "").strip():
                shopee_session.save_cookie_string(data["cookie"])
            else:
                data["cookie"] = shopee_session.get_saved_cookie_string()
        ids = list(data.get("upload_ids", []))
        if data.get("upload_id"):
            ids.append(data["upload_id"])
        if any(not isinstance(uid, str) or uid not in uploads or uploads[uid]["kind"] != kind for uid in ids):
            raise HTTPException(404, "File sumber tidak tersedia.")
        if kind == "video" and data.get("export") in {"mp4_green", "mp4_black"}:
            for uid in ids:
                details = uploads[uid]["details"]
                if details["width"] % 2 or details["height"] % 2:
                    raise HTTPException(400, "MP4 membutuhkan dimensi genap. Pilih MOV atau MKV untuk file ini.")
        if any(uploads[uid].get("in_use") for uid in ids):
            raise HTTPException(409, "File sedang digunakan oleh pekerjaan lain.")
        for uid in ids:
            uploads[uid]["in_use"] = True
        job["upload_ids"] = ids
        jobs[job_id] = job
        save_jobs_locked()
    threading.Thread(target=run_job, args=(job, data), daemon=True).start()
    return public_job(job)


@app.get("/api/jobs")
def list_jobs():
    expire_uploads()
    with state_lock:
        now = time.time()
        expired = [
            item for item in jobs.values()
            if item["state"] not in {"queued", "running"}
            and now - (item.get("finished_at") or item["created_at"]) > JOB_RETENTION_SECONDS
            and not job_is_source(item["id"])
        ]
        if expired:
            for item in expired:
                remove_job_files(item)
                jobs.pop(item["id"], None)
            save_jobs_locked()
        ordered = sorted(jobs.values(), key=lambda item: item["created_at"])
        active = [item for item in ordered if item["state"] in {"queued", "running"}]
        finished = [item for item in ordered if item["state"] not in {"queued", "running"}][-12:]
        visible = sorted([*active, *finished], key=lambda item: item["created_at"], reverse=True)
        return {
            "jobs": [
                {
                    "id": item["id"], "kind": item["kind"], "state": item["state"],
                    "progress": item["progress"], "message": item["message"],
                    "created_at": item["created_at"], "started_at": item["started_at"],
                    "finished_at": item["finished_at"],
                }
                for item in visible
            ]
        }


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Pekerjaan tidak ditemukan.")
    return public_job(job)


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    with state_lock:
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(404, "Pekerjaan tidak ditemukan.")
        if job["state"] in {"queued", "running"}:
            job["cancel"].set()
    return {"ok": True}


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str):
    with state_lock:
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(404, "Pekerjaan tidak ditemukan.")
        if job["state"] in {"queued", "running"}:
            raise HTTPException(409, "Pekerjaan yang sedang berjalan tidak dapat dihapus.")
        if job_is_source(job_id):
            raise HTTPException(409, "Video sumber masih dipakai oleh ekspor subtitle. Tunggu selesai atau batalkan ekspor dahulu.")
        remove_job_files(job)
        del jobs[job_id]
        save_jobs_locked()
    return {"ok": True}


def job_is_source(job_id):
    return any(item.get("source_job_id") == job_id and item["state"] in {"queued", "running"} for item in jobs.values())


def subtitle_job(job_id):
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Pekerjaan subtitle tidak ditemukan.")
    if job["kind"] != "subtitle" or job["state"] != "completed" or job["result"].get("operation") != "transcribe":
        raise HTTPException(409, "Editor tersedia setelah pembuatan subtitle selesai.")
    return job


@app.get("/api/jobs/{job_id}/subtitle-document")
def get_subtitle_document(job_id: str):
    with state_lock:
        job = subtitle_job(job_id)
        return job.get("corrections") or job["result"]["document"]


@app.put("/api/jobs/{job_id}/subtitle-document")
def save_subtitle_document(job_id: str, payload: dict):
    with state_lock:
        job = subtitle_job(job_id)
        try:
            document = validate_document(payload, job["result"]["duration"])
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        previous = job.get("corrections")
        job["corrections"] = document
        try:
            save_jobs_locked(required=True)
        except OSError as error:
            job["corrections"] = previous
            raise HTTPException(507, "Koreksi belum tersimpan. Periksa ruang dan izin disk; draf tetap ada di halaman ini.") from error
        return document


@app.get("/api/jobs/{job_id}/subtitle-srt")
def download_subtitle_srt(job_id: str):
    with state_lock:
        job = subtitle_job(job_id)
        document = job.get("corrections") or job["result"]["document"]
        return Response(srt_text(document), media_type="text/plain; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="subtitle.srt"', "Cache-Control": "no-store"})


@app.get("/api/jobs/{job_id}/transcript-corrections")
def get_transcript_corrections(job_id: str):
    return get_corrections(job_id, "transcription")


@app.get("/api/jobs/{job_id}/ocr-corrections")
def get_ocr_corrections(job_id: str):
    return get_corrections(job_id, "ocr")


def get_corrections(job_id, kind):
    with state_lock:
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(404, "Pekerjaan tidak ditemukan.")
        if job["kind"] != kind or job["state"] != "completed":
            raise HTTPException(409, "Koreksi tersedia setelah pekerjaan yang sesuai selesai.")
        return {"texts": job.get("corrections")}


@app.put("/api/jobs/{job_id}/transcript-corrections")
def save_transcript_corrections(job_id: str, payload: dict):
    return save_corrections(job_id, payload, "transcription")


@app.put("/api/jobs/{job_id}/ocr-corrections")
def save_ocr_corrections(job_id: str, payload: dict):
    return save_corrections(job_id, payload, "ocr")


def save_corrections(job_id, payload, kind):
    with state_lock:
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(404, "Pekerjaan tidak ditemukan.")
        if job["kind"] != kind or job["state"] != "completed":
            raise HTTPException(409, "Koreksi hanya tersedia untuk pekerjaan yang sesuai dan sudah selesai.")
        texts = payload.get("texts")
        expected = (job.get("result") or {}).get("pages" if kind == "ocr" else "sentences")
        if not isinstance(texts, list) or len(texts) != expected or not all(isinstance(text, str) for text in texts):
            raise HTTPException(400, "Daftar koreksi tidak sesuai dengan jumlah bagian hasil.")
        if any(len(text) > (200_000 if kind == "ocr" else 20_000) for text in texts) or sum(map(len, texts)) > 2_000_000:
            raise HTTPException(413, "Ukuran koreksi terlalu besar.")
        previous = job.get("corrections")
        job["corrections"] = texts
        try:
            save_jobs_locked(required=True)
        except OSError as error:
            job["corrections"] = previous
            raise HTTPException(507, "Koreksi belum tersimpan. Periksa ruang dan izin disk.") from error
    return {"ok": True}


def run_media_capture(capture_id, url, mode="auto"):
    capture = media_captures[capture_id]
    try:
        run_browser_capture(url, capture, capture["cancel"], mode=mode)
    except Exception as error:
        logger.info("Generic media capture failed: %s", error)
        capture.update(state="failed", message=str(error))


def public_media_capture(capture):
    return {key: value for key, value in capture.items() if key not in {"cancel", "candidate_headers"}}


@app.post("/api/media-captures")
def create_media_capture(url: str = Form(...), mode: str = Form("auto")):
    from removebg.infrastructure.youtube_video import platform_url

    try:
        clean_url = platform_url(url, "Link umum")
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    capture_mode = "interactive" if mode == "interactive" else "auto"
    capture_id = uuid.uuid4().hex
    capture = {
        "id": capture_id,
        "mode": capture_mode,
        "state": "queued",
        "message": (
            "Memindai sumber video otomatis tanpa iklan…"
            if capture_mode == "auto"
            else "Menyiapkan browser bebas iklan…"
        ),
        "candidates": [],
        "candidate_headers": {},
        "candidate_meta": {},
        "blocked_ads": 0,
        "page_title": "",
        "cancel": threading.Event(),
    }
    media_captures[capture_id] = capture
    threading.Thread(target=run_media_capture, args=(capture_id, clean_url, capture_mode), daemon=True).start()
    return public_media_capture(capture)


@app.get("/api/media-captures/{capture_id}")
def get_media_capture(capture_id: str):
    capture = media_captures.get(capture_id)
    if not capture:
        raise HTTPException(status_code=404, detail="Sesi deteksi tidak ditemukan.")
    return public_media_capture(capture)


@app.delete("/api/media-captures/{capture_id}")
def stop_media_capture(capture_id: str):
    capture = media_captures.get(capture_id)
    if capture:
        capture["cancel"].set()
        capture.update(state="cancelled", message="Sesi browser ditutup.")
    return {"ok": True}


def run_safe_browser_task(session_id: str, url: str):
    session = safe_browsers[session_id]
    try:
        run_safe_browser(url, session, session["cancel"])
    except Exception as error:
        logger.info("Safe browser session failed: %s", error)
        session.update(state="failed", message=str(error))


@app.get("/api/adblock/config")
def get_adblock_config():
    return adblock_engine.get_public_config()


@app.post("/api/adblock/config")
async def update_adblock_config(request: Request):
    try:
        body = await request.json()
    except Exception as error:
        raise HTTPException(400, "Data pengaturan AdBlock tidak valid.") from error
    try:
        return adblock_engine.update_config(body)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@app.get("/api/system/ytdlp")
async def get_ytdlp_info(check: bool = False, force: bool = False):
    return await run_in_threadpool(ytdlp_updater.get_ytdlp_status, check, force)


@app.post("/api/system/ytdlp/update")
async def run_ytdlp_update():
    try:
        return await run_in_threadpool(ytdlp_updater.update_ytdlp)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@app.get("/api/pc-health/overview")
async def get_pc_health_overview(force: bool = False, snapshot: bool = False):
    return await run_in_threadpool(pc_health.get_full_health_overview, force, snapshot)


@app.get("/api/pc-health/live")
async def get_pc_health_live():
    return await run_in_threadpool(pc_health.get_live_telemetry)


@app.get("/api/pc-health/alerts")
async def get_pc_health_alerts():
    return await run_in_threadpool(pc_health.get_active_alerts)


@app.post("/api/pc-health/fix-pcie-aspm")
async def fix_pc_health_pcie_aspm():
    try:
        return await run_in_threadpool(pc_health.set_pcie_aspm_ac_off)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@app.post("/api/pc-health/clean-cache")
async def clean_pc_health_cache():
    with state_lock:
        active_paths = {
            Path(item["path"])
            for job in jobs.values()
            if job.get("state") in {"queued", "running"}
            for item in (job.get("files") or {}).values()
            if item.get("path")
        }
        active_paths.update(
            Path(u["path"]) for u in uploads.values() if u.get("in_use") and u.get("path")
        )
    return await run_in_threadpool(pc_health.clean_mytools_cache, active_paths)


@app.get("/api/pc-health/report")
async def download_pc_health_report(format: str = "md"):
    overview = await run_in_threadpool(pc_health.get_full_health_overview, False, False)
    if format == "json":
        return Response(
            json.dumps(overview, ensure_ascii=False, indent=2),
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="mytools-kesehatan-pc.json"',
                "Cache-Control": "no-store",
            },
        )
    md = pc_health.format_health_report_markdown(overview)
    return Response(
        md,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="mytools-kesehatan-pc.md"',
            "Cache-Control": "no-store",
        },
    )


@app.post("/api/adblock/lists/sync")
async def sync_adblock_lists(request: Request):
    source_ids = None
    try:
        raw = await request.body()
        if raw.strip():
            body = json.loads(raw)
            if isinstance(body, dict) and isinstance(body.get("sources"), list):
                source_ids = [str(s) for s in body["sources"]]
    except Exception:
        pass
    try:
        return await run_in_threadpool(adblock_engine.sync_community_lists, source_ids, auto_export=True)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@app.post("/api/adblock/test-url")
async def test_adblock_url(request: Request):
    try:
        body = await request.json()
    except Exception as error:
        raise HTTPException(400, "Format permintaan tidak valid.") from error
    test_url = str((body or {}).get("url") or "").strip()
    page_host = str((body or {}).get("page_host") or "").strip()
    if not test_url:
        raise HTTPException(400, "Masukkan URL atau domain yang ingin diuji.")
    if "://" not in test_url:
        test_url = "https://" + test_url
    blocked, reason = adblock_engine.should_block_url(test_url, page_host)
    return {"url": test_url, "blocked": blocked, "reason": reason or "allowed"}


@app.post("/api/adblock/extension/export")
def export_adblock_extension():
    try:
        return adblock_engine.export_extension_rules()
    except Exception as error:
        raise HTTPException(500, f"Gagal mengekspor aturan ekstensi: {error}") from error


@app.get("/api/adblock/extension/download-zip")
async def download_adblock_extension_zip():
    try:
        zip_bytes, filename = await run_in_threadpool(adblock_engine.build_extension_zip)
    except ValueError as error:
        raise HTTPException(404, str(error)) from error
    except Exception as error:
        raise HTTPException(500, f"Gagal membuat paket ZIP ekstensi: {error}") from error
    return Response(
        zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@app.get("/api/adblock/export-list")
def export_adblock_domain_list():
    text = adblock_engine.export_blocklist_text()
    return Response(
        text,
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="mytools-adblock-domains.txt"',
            "Cache-Control": "no-store",
        },
    )


@app.post("/api/adblock/browser")
def create_safe_browser(url: str = Form(...)):
    from removebg.infrastructure.youtube_video import platform_url

    try:
        clean_url = platform_url(url, "Link umum")
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    session_id = uuid.uuid4().hex
    session = {
        "id": session_id,
        "state": "queued",
        "message": "Menyiapkan browser aman bebas iklan…",
        "current_url": clean_url,
        "page_title": "",
        "blocked_ads": 0,
        "blocked_popups": 0,
        "recent_blocked": [],
        "candidates": [],
        "candidate_headers": {},
        "cancel": threading.Event(),
    }
    safe_browsers[session_id] = session
    threading.Thread(target=run_safe_browser_task, args=(session_id, clean_url), daemon=True).start()
    return public_media_capture(session)


@app.get("/api/adblock/browser/{session_id}")
def get_safe_browser(session_id: str):
    session = safe_browsers.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Sesi browser aman tidak ditemukan.")
    return public_media_capture(session)


@app.delete("/api/adblock/browser/{session_id}")
def stop_safe_browser(session_id: str):
    session = safe_browsers.get(session_id)
    if session:
        session["cancel"].set()
        session.update(state="closed", message="Sesi browser aman ditutup.")
    return {"ok": True}


@app.get("/api/jobs/{job_id}/files/{file_key}")
def job_file(job_id: str, file_key: str, download: bool = False):
    job = jobs.get(job_id)
    item = job["files"].get(file_key) if job else None
    if not item or not item["path"].is_file():
        raise HTTPException(404, "File hasil tidak ditemukan.")
    return FileResponse(
        item["path"],
        filename=None if item["inline"] and not download else item["filename"],
        content_disposition_type="attachment" if download or not item["inline"] else "inline",
    )


if WEB_OUT.is_dir():
    app.mount("/", StaticFiles(directory=WEB_OUT, html=True), name="web")


def main():
    port = PORT
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", port))
        prepare_dirs()
        restore_jobs()
        expire_uploads(startup=True)
        adblock_engine.start_auto_sync_scheduler()
        log_path = ROOT / "data" / "app.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(level=logging.INFO, filename=log_path, encoding="utf-8")
        if os.environ.get("MYTOOLS_OPEN_BROWSER") != "0":
            threading.Timer(1.5, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
        uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[listener])


if __name__ == "__main__":
    main()
