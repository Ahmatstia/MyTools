"""Local yt-dlp version checker and safe in-venv updater."""
from __future__ import annotations

import importlib
import importlib.metadata
import shutil
import subprocess
import sys
import threading
import time

import requests

from removebg.infrastructure.public_network import public_proxy

PYPI_YTDLP_URL = "https://pypi.org/pypi/yt-dlp/json"
REMOTE_CHECK_TTL_SECONDS = 15 * 60

_lock = threading.Lock()
_update_lock = threading.Lock()
_state: dict = {
    "updating": False,
    "latest_version": None,
    "last_checked_ts": 0.0,
    "last_checked_at": None,
    "last_updated_at": None,
    "last_error": None,
    "restart_recommended": False,
    "loaded_version": None,
}


def _parse_version_tuple(raw: str | None) -> tuple[int, ...]:
    if not raw:
        return ()
    parts: list[int] = []
    for token in str(raw).strip().replace("-", ".").split("."):
        digits = "".join(ch for ch in token if ch.isdigit())
        if digits:
            parts.append(int(digits))
        else:
            break
    return tuple(parts)


def get_installed_version() -> str:
    """Return the currently installed yt-dlp distribution version."""
    try:
        return importlib.metadata.version("yt-dlp")
    except Exception:
        pass
    try:
        import yt_dlp.version

        return str(getattr(yt_dlp.version, "__version__", "") or "unknown")
    except Exception:
        return "unknown"


def _get_loaded_version() -> str:
    try:
        import yt_dlp.version

        return str(getattr(yt_dlp.version, "__version__", "") or "unknown")
    except Exception:
        return get_installed_version()


def _fetch_latest_version_from_pypi() -> str:
    with public_proxy() as proxy:
        session = requests.Session()
        session.trust_env = False
        session.proxies = proxy.requests
        session.headers.update({"User-Agent": "MyTools Local yt-dlp Version Check"})
        try:
            resp = session.get(PYPI_YTDLP_URL, timeout=(8, 12))
            resp.raise_for_status()
            payload = resp.json()
            version = str(((payload or {}).get("info") or {}).get("version") or "").strip()
            if not version:
                raise ValueError("Versi terbaru yt-dlp tidak ditemukan di PyPI.")
            return version
        finally:
            session.close()


def _is_newer(latest: str | None, installed: str | None) -> bool:
    if not latest or not installed or installed == "unknown":
        return False
    lt = _parse_version_tuple(latest)
    it = _parse_version_tuple(installed)
    if lt and it:
        return lt > it
    return latest.strip() != installed.strip()


def get_ytdlp_status(check_remote: bool = False, force_remote: bool = False) -> dict:
    installed = get_installed_version()
    loaded = _get_loaded_version()
    remote_error = None

    with _lock:
        if _state["loaded_version"] is None:
            _state["loaded_version"] = loaded
        should_check = check_remote and (
            force_remote
            or not _state["latest_version"]
            or (time.time() - float(_state["last_checked_ts"] or 0.0) >= REMOTE_CHECK_TTL_SECONDS)
        )

    if should_check:
        try:
            latest = _fetch_latest_version_from_pypi()
            with _lock:
                _state["latest_version"] = latest
                _state["last_checked_ts"] = time.time()
                _state["last_checked_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                _state["last_error"] = None
        except Exception as error:
            remote_error = str(error)
            with _lock:
                _state["last_error"] = remote_error

    with _lock:
        latest = _state["latest_version"]
        update_available = _is_newer(latest, installed)
        restart_recommended = bool(_state["restart_recommended"]) or (
            loaded != "unknown" and installed != "unknown" and loaded != installed
        )
        return {
            "installed_version": installed,
            "loaded_version": loaded,
            "latest_version": latest,
            "update_available": update_available,
            "updating": bool(_state["updating"]),
            "last_checked_at": _state["last_checked_at"],
            "last_updated_at": _state["last_updated_at"],
            "last_error": remote_error or _state["last_error"],
            "restart_recommended": restart_recommended,
        }


def update_ytdlp() -> dict:
    """Safely upgrade yt-dlp inside the current Python virtual environment."""
    if not _update_lock.acquire(blocking=False):
        raise ValueError("Pembaruan yt-dlp sedang berjalan. Tunggu beberapa saat hingga selesai.")

    previous_version = get_installed_version()
    with _lock:
        _state["updating"] = True
        _state["last_error"] = None

    try:
        uv_exe = shutil.which("uv")
        has_pip = False
        try:
            importlib.import_module("pip")
            has_pip = True
        except Exception:
            has_pip = False

        if has_pip:
            cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "--no-input", "yt-dlp"]
        elif uv_exe:
            cmd = [uv_exe, "pip", "install", "--python", sys.executable, "--upgrade", "yt-dlp"]
        else:
            cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "--no-input", "yt-dlp"]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip().splitlines()
            tail = detail[-1] if detail else f"pip keluar dengan kode {proc.returncode}"
            raise ValueError(f"Gagal memperbarui yt-dlp: {tail}")

        # Refresh importlib metadata caches so the newly installed version is visible immediately
        importlib.invalidate_caches()
        new_version = get_installed_version()
        if new_version == previous_version:
            # Double-check in a fresh subprocess in case cached metadata held the old version
            probe = subprocess.run(
                [sys.executable, "-c", "import yt_dlp.version as v; print(v.__version__)"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if probe.returncode == 0 and probe.stdout.strip():
                new_version = probe.stdout.strip()

        upgraded = new_version != previous_version
        now_str = time.strftime("%Y-%m-%d %H:%M:%S")
        with _lock:
            _state["latest_version"] = new_version
            _state["last_checked_ts"] = time.time()
            _state["last_checked_at"] = now_str
            _state["last_updated_at"] = now_str
            _state["last_error"] = None
            if upgraded:
                _state["restart_recommended"] = True

        status = get_ytdlp_status(check_remote=False)
        status["previous_version"] = previous_version
        status["installed_version"] = new_version
        status["upgraded"] = upgraded
        status["message"] = (
            f"yt-dlp berhasil diperbarui dari {previous_version} ke {new_version}."
            if upgraded
            else f"yt-dlp sudah menggunakan versi terbaru ({new_version})."
        )
        return status
    except subprocess.TimeoutExpired as error:
        with _lock:
            _state["last_error"] = "Proses update yt-dlp melebihi batas waktu (180 detik)."
        raise ValueError("Proses update yt-dlp melebihi batas waktu. Periksa koneksi internet lalu coba lagi.") from error
    except ValueError as error:
        with _lock:
            _state["last_error"] = str(error)
        raise
    except Exception as error:
        with _lock:
            _state["last_error"] = str(error)
        raise ValueError(f"Gagal memperbarui yt-dlp: {error}") from error
    finally:
        with _lock:
            _state["updating"] = False
        _update_lock.release()
