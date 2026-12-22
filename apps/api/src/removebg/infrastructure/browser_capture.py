import os
import shutil
import threading
import time
from urllib.parse import urlparse

from playwright.sync_api import Error as PlaywrightError, sync_playwright

from removebg.infrastructure.public_network import public_proxy, resolve_public
from removebg.infrastructure.universal_video import (
    DEFAULT_BROWSER_UA,
    classify_media_candidate,
    is_ad_url,
    looks_like_hls_body,
    origin_of,
    parse_content_length,
    sanitize_referer,
)

# Injected before any page script runs to neutralize popup/popunder traps and ad dialogs.
_AD_SHIELD_INIT_SCRIPT = """
(() => {
  try {
    Object.defineProperty(window, 'open', {
      configurable: true,
      writable: true,
      value: () => null,
    });
    window.alert = () => {};
    window.confirm = () => false;
    window.prompt = () => null;
    document.addEventListener('click', (event) => {
      const target = event.target && event.target.closest ? event.target.closest('a[target="_blank"]') : null;
      if (target) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
    }, true);
  } catch (_) {}
})();
"""

# Removes transparent full-screen click-hijack overlays and triggers player play buttons.
_AUTO_PLAY_SCRIPT = """
() => {
  try {
    const vw = window.innerWidth || 1280;
    const vh = window.innerHeight || 720;
    for (const el of document.querySelectorAll('div, a, section, aside, ins')) {
      const style = window.getComputedStyle(el);
      const z = parseInt(style.zIndex || '0', 10);
      const rect = el.getBoundingClientRect();
      const coversMostly = rect.width > vw * 0.6 && rect.height > vh * 0.6;
      const isOverlay = (style.position === 'fixed' || style.position === 'absolute') && z >= 100 && coversMostly;
      const hasMedia = el.querySelector('video, iframe, .jw-video, .video-js, .plyr');
      if (isOverlay && !hasMedia && (parseFloat(style.opacity || '1') < 0.15 || style.backgroundColor === 'rgba(0, 0, 0, 0)' || el.tagName === 'A')) {
        el.remove();
      }
    }
    const selectors = [
      '.jw-icon-display',
      '.jw-display-icon-container',
      '.vjs-big-play-button',
      '.plyr__control--overlaid',
      'button[aria-label*="play" i]',
      '[class*="play-btn" i]',
      '[class*="playButton" i]',
      '[id*="play" i]',
      'video',
    ];
    for (const selector of selectors) {
      const node = document.querySelector(selector);
      if (node) {
        const rect = node.getBoundingClientRect();
        if (rect.width > 10 && rect.height > 10) {
          node.click();
          if (node.tagName === 'VIDEO' && typeof node.play === 'function') {
            node.muted = true;
            node.play().catch(() => {});
          }
          return true;
        }
      }
    }
  } catch (_) {}
  return false;
}
"""

_DOM_MEDIA_SCRIPT = """
() => {
  const urls = [];
  for (const video of document.querySelectorAll('video')) {
    if (video.currentSrc && /^https?:/i.test(video.currentSrc)) urls.push(video.currentSrc);
    if (video.src && /^https?:/i.test(video.src)) urls.push(video.src);
    for (const source of video.querySelectorAll('source')) {
      if (source.src && /^https?:/i.test(source.src)) urls.push(source.src);
    }
  }
  return urls;
}
"""


def public_http_url_error(url):
    try:
        parsed = urlparse(str(url or ""))
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Masukkan URL website publik dengan alamat HTTP atau HTTPS.")
        resolve_public(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except ValueError as error:
        return str(error)
    return None


def is_public_http_url(url):
    return public_http_url_error(url) is None


def find_chrome():
    for name in ("chrome", "chrome.exe", "msedge", "msedge.exe", "chromium", "chromium-browser"):
        path = shutil.which(name)
        if path:
            return path
    for path in (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ):
        if os.path.isfile(path):
            return path
    return None


def _launch_chromium(playwright, proxy, headless: bool):
    args = [
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-quic",
        "--disable-popup-blocking=false",
        "--disable-blink-features=AutomationControlled",
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
        "--autoplay-policy=no-user-gesture-required",
    ]
    chrome = find_chrome()
    launch_options = {
        "headless": headless,
        "proxy": proxy.browser,
        "args": args,
    }
    if chrome:
        launch_options["executable_path"] = chrome
        try:
            return playwright.chromium.launch(**launch_options)
        except PlaywrightError:
            if not headless:
                raise
            launch_options.pop("executable_path", None)
    try:
        return playwright.chromium.launch(**launch_options)
    except PlaywrightError as error:
        if not chrome:
            raise ValueError("Google Chrome, Microsoft Edge, atau Chromium Playwright tidak ditemukan.") from error
        raise


def _extract_dom_media(page, add_candidate):
    for frame in page.frames:
        try:
            frame_url = frame.url or page.url
            urls = frame.evaluate(_DOM_MEDIA_SCRIPT)
            for media_url in urls or []:
                if is_public_http_url(media_url) and not is_ad_url(media_url):
                    add_candidate(
                        media_url,
                        media_type="video/mp4" if ".m3u8" not in media_url.lower() else "application/vnd.apple.mpegurl",
                        status=200,
                        referer=frame_url,
                        content_length=0,
                    )
        except PlaywrightError:
            continue


def _trigger_auto_play(page):
    for frame in page.frames:
        try:
            frame.evaluate(_AUTO_PLAY_SCRIPT)
        except PlaywrightError:
            continue
    try:
        box = page.viewport_size or {"width": 1280, "height": 720}
        page.mouse.click(box["width"] / 2, box["height"] / 2)
    except PlaywrightError:
        pass


def run_browser_capture(url, session, cancel, mode="interactive"):
    """Capture media streams from an arbitrary web page with built-in ad & popup blocking.

    mode="interactive": opens visible ad-shielded browser so user can click Play / solve challenges.
    mode="auto": runs invisible headless browser with automatic overlay removal & play clicking.
    """
    url_error = public_http_url_error(url)
    if url_error:
        raise ValueError(url_error)
    headless = mode == "auto"
    if not headless and not find_chrome():
        # Fallback to bundled Chromium if available, otherwise raise the familiar Chrome/Edge error.
        pass

    candidates: dict[str, dict] = {}
    candidate_meta: dict[str, dict] = {}
    blocked_ads = 0
    primary_host = (urlparse(url).hostname or "").lower()
    primary_root = ".".join(primary_host.split(".")[-2:]) if "." in primary_host else primary_host
    primary_page = None
    initial_nav_done = False
    first_found_at: float | None = None

    session.setdefault("blocked_ads", 0)
    session.setdefault("candidate_meta", {})
    session.setdefault("page_title", "")
    session.update(
        state="opening",
        message="Memindai halaman secara otomatis (bebas iklan)…" if headless else "Membuka halaman di browser bebas iklan…",
    )

    def sync_session():
        ranked_urls = sorted(
            candidates.keys(),
            key=lambda item_url: candidate_meta.get(item_url, {}).get("score", 0),
            reverse=True,
        )[:20]
        session["candidates"] = [candidates[u] for u in ranked_urls]
        session["candidate_meta"] = {u: candidate_meta[u] for u in ranked_urls if u in candidate_meta}
        session["blocked_ads"] = blocked_ads
        if ranked_urls:
            session["state"] = "found"
            session["message"] = (
                f"{len(ranked_urls)} sumber video ditemukan"
                + (f" · {blocked_ads} iklan & pop-up diblokir." if blocked_ads else ".")
            )

    def add_candidate(media_url: str, media_type: str, status: int, referer: str | None, content_length: int):
        nonlocal first_found_at
        if is_ad_url(media_url):
            return
        label, score = classify_media_candidate(media_url, media_type, content_length)
        clean_ref = sanitize_referer(referer) or sanitize_referer(url)
        existing_meta = candidate_meta.get(media_url)
        if existing_meta is None or score >= existing_meta["score"]:
            candidates[media_url] = {
                "url": media_url,
                "type": media_type or "Media stream",
                "status": status,
            }
            candidate_meta[media_url] = {
                "url": media_url,
                "type": media_type or "Media stream",
                "label": label,
                "score": score,
                "size": content_length,
                "referer": clean_ref,
                "origin": origin_of(clean_ref),
                "user_agent": DEFAULT_BROWSER_UA,
            }
            if first_found_at is None:
                first_found_at = time.monotonic()
            sync_session()

    browser = None
    try:
        with public_proxy() as proxy, sync_playwright() as playwright:
            browser = _launch_chromium(playwright, proxy, headless=headless)
            context = browser.new_context(
                accept_downloads=False,
                service_workers="block",
                user_agent=DEFAULT_BROWSER_UA,
                viewport={"width": 1280, "height": 720},
                locale="id-ID",
            )
            context.add_init_script(_AD_SHIELD_INIT_SCRIPT)

            def protect_and_block_ads(route):
                nonlocal blocked_ads
                request = route.request
                request_url = request.url
                if request_url.startswith(("data:", "blob:", "about:")):
                    route.continue_()
                    return
                if not is_public_http_url(request_url):
                    route.abort()
                    return
                req_host = (urlparse(request_url).hostname or "").lower()
                if is_ad_url(request_url):
                    blocked_ads += 1
                    session["blocked_ads"] = blocked_ads
                    route.abort()
                    return
                # In headless auto mode, block post-load top-level click-hijack redirects to unrelated domains.
                if (
                    headless
                    and initial_nav_done
                    and request.is_navigation_request()
                    and primary_page is not None
                    and request.frame == primary_page.main_frame
                    and req_host
                    and req_host != primary_host
                    and not req_host.endswith("." + primary_root)
                ):
                    blocked_ads += 1
                    session["blocked_ads"] = blocked_ads
                    route.abort()
                    return
                route.continue_()

            context.route("**/*", protect_and_block_ads)

            def inspect_response(response):
                if not 200 <= response.status < 300:
                    return
                resp_url = response.url
                if not resp_url.startswith(("http://", "https://")) or is_ad_url(resp_url):
                    return
                media_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                path = urlparse(resp_url).path.lower()
                content_length = parse_content_length(response.headers.get("content-length"))
                if path.endswith((".mpd", ".ts", ".m4s", ".vtt", ".srt")):
                    return

                is_known_media = (
                    path.endswith((".mp4", ".m3u8", ".webm", ".mov", ".m4v"))
                    or media_type.startswith("video/")
                    or media_type in {"application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl"}
                )

                # Detect disguised HLS playlists served under .txt/.png/.jpg/extensionless URLs.
                is_disguised_hls = False
                if not is_known_media and content_length < 512 * 1024 and (
                    media_type in {"", "text/plain", "application/octet-stream", "binary/octet-stream"}
                    or any(tok in resp_url.lower() for tok in ("m3u8", "master", "playlist", "index-v1", "/hls/"))
                ):
                    try:
                        body = response.body()
                        if looks_like_hls_body(body):
                            is_disguised_hls = True
                            media_type = "application/vnd.apple.mpegurl"
                            content_length = len(body)
                    except PlaywrightError:
                        pass

                if not is_known_media and not is_disguised_hls:
                    return

                try:
                    req_referer = response.request.headers.get("referer")
                except PlaywrightError:
                    req_referer = None
                add_candidate(resp_url, media_type, response.status, req_referer, content_length)

            def on_new_page(new_page):
                nonlocal blocked_ads
                if primary_page is not None and new_page != primary_page:
                    # Instantly kill pop-up / popunder ad tabs!
                    blocked_ads += 1
                    session["blocked_ads"] = blocked_ads
                    try:
                        new_page.close()
                    except PlaywrightError:
                        pass
                    return
                new_page.on("response", inspect_response)

            context.on("page", on_new_page)
            primary_page = context.new_page()
            response = None
            try:
                response = primary_page.goto(url, wait_until="domcontentloaded" if headless else "commit", timeout=20_000)
            except PlaywrightError as error:
                if cancel.is_set():
                    return
                detail = str(error)
                if any(code in detail for code in ("ERR_CONNECTION_TIMED_OUT", "ERR_TUNNEL_CONNECTION_FAILED", "ERR_NAME_NOT_RESOLVED")):
                    raise ValueError(
                        "Situs tidak merespons melalui koneksi saat ini. Pastikan VPN tersambung di Windows dan uji URL sumber di Chrome biasa."
                    ) from error
                if not primary_page.url or primary_page.url == "about:blank":
                    raise ValueError(f"Halaman tidak dapat dibuka: {error}") from error
            if response and response.status >= 400:
                raise ValueError(
                    f"Situs membalas HTTP {response.status}; halaman sumber menolak permintaan atau tautannya sudah tidak berlaku."
                )
            initial_nav_done = True
            loaded_host = (urlparse(primary_page.url or "").hostname or "").lower()
            if loaded_host:
                primary_host = loaded_host
                primary_root = ".".join(loaded_host.split(".")[-2:]) if "." in loaded_host else loaded_host

            try:
                title = primary_page.title()
                if title:
                    session["page_title"] = title[:120]
            except PlaywrightError:
                pass

            if not candidates:
                session.update(
                    state="waiting",
                    message=(
                        "Memicu pemutar video secara otomatis tanpa iklan…"
                        if headless
                        else "Halaman terbuka (iklan & pop-up diblokir). Tekan Play di jendela browser untuk menangkap video."
                    ),
                )

            max_ticks = 36 if headless else 600  # 18s headless vs 5 min interactive
            for tick in range(max_ticks):
                if cancel.is_set():
                    return
                try:
                    if not context.pages or primary_page.is_closed():
                        break
                    if headless and tick in {1, 4, 8, 14}:
                        _trigger_auto_play(primary_page)
                    if tick % 2 == 1:
                        _extract_dom_media(primary_page, add_candidate)
                    # In auto headless mode, stop quickly (~1.5s) once a strong video stream is captured.
                    if headless and first_found_at is not None and (time.monotonic() - first_found_at) >= 1.5:
                        break
                    primary_page.wait_for_timeout(500)
                except PlaywrightError:
                    break

            if not cancel.is_set() and not candidates:
                session.update(
                    state="failed",
                    message=(
                        "Tidak ditemukan aliran video otomatis. Coba tombol 'Buka browser bebas iklan' lalu tekan Play secara manual."
                        if headless
                        else "Tidak ditemukan MP4 atau HLS publik. Situs mungkin memakai DRM atau membutuhkan login."
                    ),
                )
            elif not cancel.is_set():
                sync_session()
    finally:
        if browser:
            try:
                browser.close()
            except PlaywrightError:
                pass


def run_headless_media_sniff(url: str, cancel: threading.Event, progress=None) -> tuple[list[dict], str, int]:
    """Invisibly sniff media streams from an arbitrary URL with ad & popup blocking."""
    session: dict = {}
    if progress:
        progress(0.12, "Memindai aliran video di browser latar belakang (iklan & pop-up diblokir)…")
    run_browser_capture(url, session, cancel, mode="auto")
    if cancel.is_set():
        return [], "", 0
    ranked = [
        session["candidate_meta"][item["url"]]
        for item in session.get("candidates", [])
        if item["url"] in session.get("candidate_meta", {})
    ]
    return ranked, session.get("page_title", ""), int(session.get("blocked_ads", 0))
