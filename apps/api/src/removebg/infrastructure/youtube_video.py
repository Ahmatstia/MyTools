import base64
import ipaddress
import threading
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import imageio_ffmpeg
import requests
from yt_dlp import YoutubeDL

from removebg.domain import Cancelled
from removebg.infrastructure.browser_capture import run_headless_media_sniff, sanitize_download_headers
from removebg.infrastructure.public_network import public_proxy
from removebg.infrastructure.universal_video import (
    DEFAULT_BROWSER_UA,
    discover_static_candidates,
    is_direct_media_url,
    origin_of,
    parse_content_length,
    sanitize_referer,
)

class UniversalExtractionError(ValueError):
    """Raised after multi-stage universal extraction (including headless browser) has already failed."""


MAX_DIRECT_STREAM_BYTES = 4 * 1024 * 1024 * 1024

FORMATS = {
    "Terbaik": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best",
    "1080p": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080][ext=mp4]/best[height<=1080]",
    "720p": "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[height<=720]",
    "Audio": "bestaudio/best",
}


PLATFORMS = {
    "YouTube": ("youtube.com", "youtu.be"),
    "Instagram": ("instagram.com",),
    "TikTok": ("tiktok.com",),
    "Twitter/X": ("twitter.com", "x.com"),
}


def platform_url(value, platform):
    parsed = urlparse(str(value or "").strip())
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if platform == "Link umum":
        if parsed.scheme not in {"http", "https"} or not host or parsed.username or parsed.password:
            raise ValueError("Masukkan URL video publik dengan alamat http:// atau https:// yang valid.")
        try:
            parsed.port
        except ValueError as error:
            raise ValueError("Port URL tidak valid.") from error
        if host == "localhost" or host.endswith((".localhost", ".local")):
            raise ValueError("Link umum hanya menerima alamat website publik.")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            raise ValueError("Link umum hanya menerima alamat IP publik.")
        proxy_origin = next((item for key, item in parse_qsl(parsed.query, keep_blank_values=True) if key == "__cpo"), None)
        if address is not None and proxy_origin:
            try:
                padding = "=" * (-len(proxy_origin) % 4)
                origin = urlparse(base64.urlsafe_b64decode(proxy_origin + padding).decode("utf-8"))
                origin_host = (origin.hostname or "").lower().removeprefix("www.")
                try:
                    origin_address = ipaddress.ip_address(origin_host)
                except ValueError:
                    origin_address = None
                if (
                    origin.scheme not in {"http", "https"}
                    or not origin.hostname
                    or origin.username
                    or origin.password
                    or origin.path not in {"", "/"}
                    or origin.query
                    or origin.fragment
                    or origin_host == "localhost"
                    or origin_host.endswith((".localhost", ".local"))
                    or (origin_address is not None and not origin_address.is_global)
                ):
                    return parsed.geturl()
                origin.port
            except (ValueError, UnicodeDecodeError):
                return parsed.geturl()
            source_query = [(key, item) for key, item in parse_qsl(parsed.query, keep_blank_values=True) if key != "__cpo"]
            return urlunparse((origin.scheme, origin.netloc, parsed.path, parsed.params, urlencode(source_query), parsed.fragment))
        return parsed.geturl()

    hosts = PLATFORMS.get(platform)
    if not hosts or parsed.scheme not in {"http", "https"} or not any(host == domain or host.endswith("." + domain) for domain in hosts):
        supported = ", ".join((*PLATFORMS, "Link umum"))
        raise ValueError(f"Masukkan URL {platform} yang valid. Platform yang didukung: {supported}.")
    return parsed.geturl()


def download_video(
    url,
    platform,
    quality,
    folder: Path,
    progress,
    cancel: threading.Event,
    http_headers=None,
    fallback_title=None,
    referer: str | None = None,
):
    with public_proxy() as proxy:
        return _download_video(
            url, platform, quality, folder, progress, cancel, proxy,
            http_headers=http_headers, fallback_title=fallback_title, referer=referer,
        )


def _find_downloaded_file(folder: Path) -> Path | None:
    files = [
        path
        for path in folder.glob("video.*")
        if path.is_file() and path.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".mp3", ".m4a"}
    ]
    return files[0] if files else None


def _clear_work_files(folder: Path):
    for path in folder.glob("video.*"):
        if path.is_file():
            path.unlink(missing_ok=True)


def _build_ytdlp_options(
    platform,
    quality,
    folder: Path,
    progress,
    cancel: threading.Event,
    proxy_url: str,
    http_headers=None,
    referer: str | None = None,
):
    def report_download(state):
        if cancel.is_set():
            raise Cancelled("Proses dibatalkan.")
        if state.get("status") == "downloading":
            total = state.get("total_bytes") or state.get("total_bytes_estimate") or 0
            fraction = state.get("downloaded_bytes", 0) / total if total else 0
            progress(min(0.95, 0.2 + fraction * 0.75 if platform == "Link umum" else fraction), f"Mengunduh video {platform}…")

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    options = {
        "proxy": proxy_url,
        "hls_prefer_native": True,
        # Unhandled streaming protocols must not fall back to direct FFmpeg network access.
        "external_downloader_args": {"ffmpeg_i": ["-protocol_whitelist", "data"]},
        "format": FORMATS.get(quality, FORMATS["Terbaik"]),
        "outtmpl": str(folder / "video.%(ext)s"),
        "merge_output_format": "mp4",
        "ffmpeg_location": ffmpeg_exe,
        "noplaylist": True,
        "windowsfilenames": True,
        "quiet": True,
        "no_warnings": True,
        "js_runtimes": {"node": {}},
        "socket_timeout": 30,
        "retries": 3,
        "progress_hooks": [report_download],
    }

    cleaned_headers = sanitize_download_headers(http_headers)
    if platform == "Link umum" or cleaned_headers or referer:
        headers = {"User-Agent": DEFAULT_BROWSER_UA, **cleaned_headers}
        clean_ref = sanitize_referer(referer or headers.get("Referer"))
        if clean_ref:
            headers["Referer"] = clean_ref
            if "Origin" not in headers:
                ref_origin = origin_of(clean_ref)
                if ref_origin:
                    headers["Origin"] = ref_origin
        options["http_headers"] = headers

    if quality == "Audio":
        options["format"] = "bestaudio/best"
        options.pop("merge_output_format", None)
        options["postprocessors"] = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }]
    return options


def _download_direct_stream(
    media_url: str,
    referer: str | None,
    folder: Path,
    progress,
    cancel: threading.Event,
    proxy,
    http_headers=None,
) -> Path | None:
    """Fallback direct HTTP download through public_proxy for raw/extensionless MP4/WebM links that yt-dlp rejects."""
    clean_url = platform_url(media_url, "Link umum")
    headers = {"User-Agent": DEFAULT_BROWSER_UA, **sanitize_download_headers(http_headers)}
    clean_ref = sanitize_referer(referer or headers.get("Referer"))
    if clean_ref:
        headers["Referer"] = clean_ref
        if "Origin" not in headers:
            ref_origin = origin_of(clean_ref)
            if ref_origin:
                headers["Origin"] = ref_origin
    session = requests.Session()
    session.trust_env = False
    session.proxies = proxy.requests
    try:
        with session.get(clean_url, headers=headers, stream=True, timeout=(15, 45), allow_redirects=True) as response:
            response.raise_for_status()
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type and ("html" in content_type or "javascript" in content_type):
                return None
            ext_map = {
                "video/mp4": ".mp4",
                "video/webm": ".webm",
                "video/quicktime": ".mov",
                "video/x-m4v": ".m4v",
                "video/x-matroska": ".mkv",
                "application/octet-stream": ".mp4",
            }
            ext = ext_map.get(content_type)
            if not ext and content_type.startswith("video/"):
                ext = ".mp4"
            if not ext:
                path_lower = urlparse(response.url or clean_url).path.lower()
                for candidate_ext in (".mp4", ".webm", ".mov", ".m4v"):
                    if path_lower.endswith(candidate_ext):
                        ext = candidate_ext
                        break
            if not ext:
                return None
            total = parse_content_length(response.headers.get("Content-Length"))
            if total > MAX_DIRECT_STREAM_BYTES:
                return None
            target = folder / f"video{ext}"
            received = 0
            with target.open("wb") as handle:
                for chunk in response.iter_content(chunk_size=256 * 1024):
                    if cancel.is_set():
                        raise Cancelled("Proses dibatalkan.")
                    if not chunk:
                        continue
                    received += len(chunk)
                    if received > MAX_DIRECT_STREAM_BYTES:
                        target.unlink(missing_ok=True)
                        return None
                    handle.write(chunk)
                    fraction = received / total if total else 0
                    progress(min(0.95, 0.25 + fraction * 0.7), "Mengunduh aliran video langsung…")
            if received <= 0:
                target.unlink(missing_ok=True)
                return None
            return target
    except Cancelled:
        raise
    except requests.RequestException:
        return None
    finally:
        session.close()


def _try_candidate_list(candidates: list[dict], quality: str, folder: Path, progress, cancel: threading.Event, proxy, fallback_title: str):
    last_error = None
    for index, candidate in enumerate(candidates[:5], 1):
        if cancel.is_set():
            raise Cancelled("Proses dibatalkan.")
        candidate_url = candidate["url"]
        candidate_ref = candidate.get("referer")
        candidate_headers = candidate.get("headers")
        label = candidate.get("label") or candidate.get("type") or "stream"
        progress(0.2, f"Mengunduh sumber {label} ({index}/{min(len(candidates), 5)})…")
        _clear_work_files(folder)
        options = _build_ytdlp_options(
            "Link umum", quality, folder, progress, cancel, proxy.url,
            http_headers=candidate_headers, referer=candidate_ref,
        )
        try:
            with YoutubeDL(options) as downloader:
                info = downloader.extract_info(platform_url(candidate_url, "Link umum"), download=True)
            downloaded = _find_downloaded_file(folder)
            if downloaded:
                title = (info or {}).get("title") or fallback_title or "Video"
                if title.lower() in {"master", "index", "playlist", "video"} and fallback_title:
                    title = fallback_title
                return downloaded, title
        except Cancelled:
            raise
        except Exception as error:
            last_error = error
            if ".m3u8" not in candidate_url.lower() and "mpegurl" not in (candidate.get("type") or "").lower():
                direct_file = _download_direct_stream(
                    candidate_url, candidate_ref, folder, progress, cancel, proxy, http_headers=candidate_headers,
                )
                if direct_file:
                    return direct_file, fallback_title or "Video"
    if last_error:
        raise last_error
    return None


def _download_video(
    url,
    platform,
    quality,
    folder,
    progress,
    cancel,
    proxy,
    http_headers=None,
    fallback_title=None,
    referer: str | None = None,
):
    folder.mkdir(parents=True, exist_ok=True)
    clean_url = platform_url(url, platform)
    proxy_url = proxy.url if hasattr(proxy, "url") else str(proxy)
    options = _build_ytdlp_options(
        platform, quality, folder, progress, cancel, proxy_url,
        http_headers=http_headers, referer=referer,
    )
    try:
        with YoutubeDL(options) as downloader:
            info = downloader.extract_info(clean_url, download=True)
    except Cancelled:
        raise
    except Exception as error:
        if platform == "YouTube":
            message = str(error).lower()
            if "sign in" not in message or "bot" not in message:
                raise ValueError(f"Gagal mengunduh video {platform}: {error}") from error
            progress(0, "YouTube menolak jalur standar; mencoba mode tanpa login (resolusi bisa terbatas)…")
            retry_options = {**options, "extractor_args": {"youtube": {"player_client": ["android"]}}}
            try:
                with YoutubeDL(retry_options) as downloader:
                    info = downloader.extract_info(clean_url, download=True)
            except Cancelled:
                raise
            except Exception as retry_error:
                raise ValueError(f"Gagal mengunduh video {platform}: {retry_error}") from retry_error
        elif platform == "Link umum":
            if quality != "Audio" and hasattr(proxy, "requests"):
                direct_file = _download_direct_stream(
                    clean_url, referer, folder, progress, cancel, proxy, http_headers=http_headers,
                )
                if direct_file:
                    return direct_file, fallback_title or "Video Link umum"
            if not http_headers:
                return _download_universal_fallback(clean_url, referer, quality, folder, progress, cancel, proxy, error)
            raise ValueError(f"Gagal mengunduh video {platform}: {error}") from error
        else:
            raise ValueError(f"Gagal mengunduh video {platform}: {error}") from error

    downloaded = _find_downloaded_file(folder)
    if not downloaded:
        raise ValueError("File video tidak ditemukan setelah proses unduh.")
    return downloaded, fallback_title or (info or {}).get("title") or f"Video {platform}"


def _download_universal_fallback(clean_url, referer, quality, folder: Path, progress, cancel: threading.Event, proxy, initial_error):
    """Multi-stage ad-free extractor for arbitrary video embed pages (e.g. serverhoss.com/e/...)."""
    if cancel.is_set():
        raise Cancelled("Proses dibatalkan.")

    # Direct file fallback first if URL already looks like a direct media file.
    if is_direct_media_url(clean_url) and ".m3u8" not in clean_url.lower():
        direct_file = _download_direct_stream(clean_url, referer, folder, progress, cancel, proxy)
        if direct_file:
            return direct_file, "Video Link umum"

    # Stage 2: Fast ad-free HTML + safe Dean Edwards JS unpacker + embed iframe discovery.
    progress(0.06, "Membongkar halaman pemutar tanpa iklan…")
    static_candidates, page_title = discover_static_candidates(clean_url, proxy.requests, cancel=cancel)
    if cancel.is_set():
        raise Cancelled("Proses dibatalkan.")
    if static_candidates:
        try:
            result = _try_candidate_list(static_candidates, quality, folder, progress, cancel, proxy, page_title)
            if result:
                return result
        except Cancelled:
            raise
        except Exception:
            pass

    # Stage 3: Invisible ad-shielded headless browser sniffing (blocks popups/ads, auto-clicks play).
    try:
        sniffed_candidates, browser_title, blocked_ads = run_headless_media_sniff(clean_url, cancel, progress=progress)
    except Cancelled:
        raise
    except Exception as sniff_error:
        raise UniversalExtractionError(
            "Gagal menemukan video otomatis dari tautan ini. "
            f"Coba gunakan 'Browser bebas iklan' lalu tekan Play. ({sniff_error})"
        ) from initial_error

    if cancel.is_set():
        raise Cancelled("Proses dibatalkan.")
    if sniffed_candidates:
        if blocked_ads:
            progress(0.18, f"Sumber ditemukan ({blocked_ads} iklan & pop-up diblokir). Mulai mengunduh…")
        try:
            result = _try_candidate_list(
                sniffed_candidates, quality, folder, progress, cancel, proxy, browser_title or page_title,
            )
            if result:
                return result
        except Cancelled:
            raise
        except Exception as candidate_error:
            raise UniversalExtractionError(
                f"Aliran video terdeteksi tetapi gagal diunduh ({candidate_error}). "
                "Coba gunakan 'Pindai otomatis' atau 'Browser bebas iklan' untuk memilih sumber lain."
            ) from candidate_error

    raise UniversalExtractionError(
        "Tidak ditemukan aliran video publik dari tautan ini. "
        "Gunakan 'Browser bebas iklan', tekan Play pada video, lalu pilih sumber yang terdeteksi."
    ) from initial_error
