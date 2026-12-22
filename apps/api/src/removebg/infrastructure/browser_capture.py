import os
import re
import shutil
import threading
import time
from urllib.parse import urlparse

from playwright.sync_api import Error as PlaywrightError, sync_playwright

from removebg.infrastructure.adblock_engine import (
    AD_PATH_PATTERNS,
    BUILTIN_AD_DOMAINS,
    RANDOM_HEX_AD_DOMAIN,
    adblock_engine,
    base_domain,
)
from removebg.infrastructure.public_network import public_proxy, resolve_public

AD_DOMAIN_SUFFIXES = tuple(sorted(BUILTIN_AD_DOMAINS))

AD_VIDEO_KEYWORDS = (
    "preroll",
    "midroll",
    "doubleclick",
    "googlesyndication",
    "exoclick",
    "trafficjunky",
    "vast",
    "adserver",
    "/ads/",
    "advert",
)

POPUP_BLOCK_INIT_SCRIPT = r"""
(() => {
  const SMARTLINK_RE = /(?:\/(?:smart|afu|pop|popunder|jump|clicktrack)\.php\?|[?&](?:ymid=[0-9a-f-]{16,}|zoneid=\d+&|var_3=\d+_[A-Z]{2}_|clickid=[0-9a-f-]{12,}))/i;
  const noopOpen = function() { return null; };
  try {
    Object.defineProperty(window, 'open', {
      configurable: true,
      writable: true,
      value: noopOpen
    });
  } catch (e) {}
  try {
    const desc = Object.getOwnPropertyDescriptor(HTMLIFrameElement.prototype, 'contentWindow');
    if (desc && typeof desc.get === 'function') {
      Object.defineProperty(HTMLIFrameElement.prototype, 'contentWindow', {
        configurable: true,
        get: function() {
          const w = desc.get.call(this);
          if (w) {
            try { Object.defineProperty(w, 'open', { configurable: true, writable: true, value: noopOpen }); } catch (e) {}
          }
          return w;
        }
      });
    }
  } catch (e) {}
  try {
    const origSubmit = HTMLFormElement.prototype.submit;
    HTMLFormElement.prototype.submit = function() {
      const target = (this.getAttribute('target') || '').toLowerCase();
      const action = this.getAttribute('action') || '';
      if (SMARTLINK_RE.test(action) || (target === '_blank' && /^https?:/i.test(action))) {
        try { if (SMARTLINK_RE.test(action) || new URL(action).hostname !== location.hostname) return; } catch (e) { return; }
      }
      return origSubmit.apply(this, arguments);
    };
  } catch (e) {}
  try {
    window.alert = function() {};
    window.confirm = function() { return false; };
    window.prompt = function() { return null; };
  } catch (e) {}
  try {
    const origClick = HTMLElement.prototype.click;
    HTMLElement.prototype.click = function() {
      if (this && this.tagName === 'A') {
        const target = (this.getAttribute('target') || '').toLowerCase();
        const href = this.getAttribute('href') || '';
        if (SMARTLINK_RE.test(href) || (target === '_blank' && /^https?:/i.test(href))) {
          try {
            if (SMARTLINK_RE.test(href) || new URL(href).hostname !== location.hostname) return;
          } catch (e) { return; }
        }
      }
      return origClick.apply(this, arguments);
    };
  } catch (e) {}
  try {
    const origDispatch = EventTarget.prototype.dispatchEvent;
    EventTarget.prototype.dispatchEvent = function(ev) {
      if (ev && ev.type === 'click' && this && this.tagName === 'A') {
        const target = (this.getAttribute('target') || '').toLowerCase();
        const href = this.getAttribute('href') || '';
        if (SMARTLINK_RE.test(href) || (target === '_blank' && /^https?:/i.test(href))) {
          try {
            if (SMARTLINK_RE.test(href) || new URL(href).hostname !== location.hostname) return false;
          } catch (e) { return false; }
        }
      }
      return origDispatch.apply(this, arguments);
    };
  } catch (e) {}
  try {
    document.addEventListener('click', function(ev) {
      const a = ev.target && ev.target.closest ? ev.target.closest('a[href]') : null;
      if (a && a.href && /^https?:/i.test(a.href)) {
        const isBlank = (a.getAttribute('target') || '').toLowerCase() === '_blank';
        try {
          if (SMARTLINK_RE.test(a.href) || (isBlank && new URL(a.href).hostname !== location.hostname)) {
            ev.preventDefault();
            ev.stopImmediatePropagation();
          }
        } catch (e) {}
      }
    }, true);
  } catch (e) {}
})();
"""

PLAY_TRIGGER_SELECTORS = (
    ".video-link",
    ".vjs-big-play-button",
    ".jw-icon-display",
    ".jw-display-icon-container",
    ".plyr__control--overlaid",
    ".fp-play",
    ".play-button",
    ".play-btn",
    ".btn-play",
    "#play-button",
    "#btn-play",
    "[data-action='play']",
    "button[aria-label*='play' i]",
    "[role='button'][aria-label*='play' i]",
    "button[title*='play' i]",
    "button[class*='play' i]",
    "[class*='play-icon' i]",
    "video",
)

CAPTCHA_MARKERS = (
    "challenges.cloudflare.com",
    "cf-turnstile",
    "g-recaptcha",
    "h-captcha",
    "hcaptcha.com",
    "recaptcha/api",
)

CAPTCHA_TITLES = (
    "just a moment",
    "attention required",
    "verify you are human",
    "ddos-guard",
    "access denied",
)


COSMETIC_AND_OVERLAY_CLEANER_SCRIPT = """
(() => {
  const CSS_TEXT = `
    ins.adsbygoogle,
    [id^="div-gpt-ad"],
    [id*="google_ads_iframe"],
    iframe[src*="doubleclick.net"],
    iframe[src*="googlesyndication.com"],
    iframe[src*="exoclick.com"],
    iframe[src*="juicyads.com"],
    iframe[src*="adsterra"],
    iframe[src*="u-tk.com"],
    iframe[src*="samletfalco"],
    [class*="popunder" i],
    [id*="popunder" i],
    [id*="vignette" i],
    .ad-banner, .ads-banner, .ad-overlay, .video-ads, .ytp-ad-module {
      display: none !important;
      visibility: hidden !important;
      pointer-events: none !important;
    }
  `;
  const SCAM_PHRASES = [
    'click allow',
    'press allow',
    'tap allow',
    'e-captcha',
    'if you are not a robot',
    'confirm you\'re not a robot',
    'enter the verification code',
    'resend code',
    'your device is infected',
    'virus detected',
    'update your browser',
    'enable notifications to',
    'subscribe to continue',
  ];
  const REAL_CAPTCHA = 'iframe[src*="challenges.cloudflare.com"], iframe[src*="turnstile"], iframe[src*="recaptcha"], iframe[src*="hcaptcha"], .cf-turnstile, .g-recaptcha, .h-captcha';
  function injectStyle() {
    if (document.getElementById('__mytools_adblock_css')) return;
    const style = document.createElement('style');
    style.id = '__mytools_adblock_css';
    style.textContent = CSS_TEXT;
    (document.head || document.documentElement).appendChild(style);
  }
  function sweepOverlays() {
    try {
      const vw = window.innerWidth || 1280;
      const vh = window.innerHeight || 720;
      const hasPlayer = Boolean(document.querySelector('video, #player, .video-link, #videq_iframe, .video-content'));
      for (const el of document.querySelectorAll('div, a, section, span, iframe, aside')) {
        if (el.querySelector && el.querySelector(REAL_CAPTCHA)) continue;
        const style = getComputedStyle(el);
        if (style.display === 'none') continue;
        if (style.position !== 'fixed' && style.position !== 'absolute') continue;
        const z = parseInt(style.zIndex || '0', 10);
        const rect = el.getBoundingClientRect();
        if (rect.width < 120 || rect.height < 50) continue;
        const covers = rect.width >= vw * 0.6 && rect.height >= vh * 0.6;
        let text = (el.innerText || '').trim();
        if (!text && el.shadowRoot) { try { text = (el.shadowRoot.textContent || '').trim(); } catch (e) {} }
        text = text.toLowerCase();
        const transparent = style.opacity === '0' || style.backgroundColor === 'rgba(0, 0, 0, 0)' || style.backgroundColor === 'transparent';
        if (covers && z >= 50 && transparent && !text) {
          if (el.querySelector && el.querySelector('video, iframe, img.thumbnail, .video-link, button')) continue;
          el.style.setProperty('pointer-events', 'none', 'important');
          el.style.setProperty('display', 'none', 'important');
          continue;
        }
        const hasVideo = Boolean(el.querySelector && el.querySelector('video'));
        if (!hasVideo && (z >= 100 || style.position === 'fixed')) {
          if (SCAM_PHRASES.some(p => text.includes(p)) || (hasPlayer && text.includes('not a robot') && z >= 100)) {
            el.style.setProperty('pointer-events', 'none', 'important');
            el.style.setProperty('display', 'none', 'important');
            continue;
          }
          if (hasPlayer && style.position === 'fixed' && z >= 999999 && (el.parentElement === document.body || el.parentElement === document.documentElement)) {
            if (!(el.querySelector && el.querySelector('video, #player, #videq_iframe, .video-link'))) {
              el.style.setProperty('pointer-events', 'none', 'important');
              el.style.setProperty('display', 'none', 'important');
            }
          }
        }
      }
    } catch (e) {}
  }
  try {
    if (typeof Notification !== 'undefined') {
      Notification.requestPermission = () => Promise.resolve('denied');
    }
  } catch (e) {}
  function start() {
    injectStyle();
    sweepOverlays();
    try {
      new MutationObserver(() => setTimeout(sweepOverlays, 80)).observe(document.documentElement, { childList: true, subtree: true });
    } catch (e) {}
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start);
  } else {
    start();
  }
  setInterval(sweepOverlays, 1800);
})();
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


def is_ad_or_tracker_url(url: str, page_host: str = "") -> bool:
    blocked, _ = adblock_engine.should_block_url(url, page_host)
    return blocked


def is_likely_ad_video(url: str, size_bytes: int | None = None) -> bool:
    lower = str(url or "").lower()
    if any(keyword in lower for keyword in AD_VIDEO_KEYWORDS):
        return True
    return False


def _parse_total_size(headers: dict) -> int | None:
    content_range = headers.get("content-range") or ""
    match = re.search(r"/(\d+)\s*$", content_range)
    if match:
        return int(match.group(1))
    content_length = headers.get("content-length") or ""
    if content_length.isdigit():
        return int(content_length)
    return None


def _format_size(size_bytes: int | None) -> str:
    if not size_bytes or size_bytes <= 0:
        return ""
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.0f} KB"
    return f"{size_bytes} B"


def _classify_hls_body(body: bytes):
    text = body[:4096].decode("utf-8", errors="ignore")
    if not text.lstrip().startswith("#EXTM3U"):
        return None
    drm = bool(re.search(r"METHOD=SAMPLE-AES|com\.widevine|com\.apple\.streamingkeydelivery|com\.microsoft\.playready", text, re.I))
    if "#EXT-X-STREAM-INF" in text:
        return {"kind": "hls_master", "label": "HLS Stream · Master", "score": 100, "drm": drm}
    if "#EXTINF" in text or "#EXT-X-TARGETDURATION" in text:
        return {"kind": "hls_media", "label": "HLS Stream", "score": 88, "drm": drm}
    return {"kind": "hls", "label": "HLS Playlist", "score": 82, "drm": drm}


def _score_direct_video(media_type: str, path: str, size_bytes: int | None) -> tuple[str, int]:
    ext = "MP4"
    if ".webm" in path or "webm" in media_type:
        ext = "WebM"
    elif ".mov" in path or "quicktime" in media_type:
        ext = "MOV"
    size_str = _format_size(size_bytes)
    label = f"Video {ext}" + (f" · {size_str}" if size_str else "")
    if size_bytes is not None:
        if size_bytes >= 5 * 1024 * 1024:
            return label, 95
        if size_bytes >= 1 * 1024 * 1024:
            return label, 86
        if size_bytes >= 250 * 1024:
            return label, 70
        if size_bytes >= 120 * 1024:
            return label, 35
        return label, 15
    return label, 72


def sanitize_download_headers(headers: dict | None) -> dict[str, str]:
    if not isinstance(headers, dict):
        return {}
    allowed = {
        "referer": "Referer",
        "origin": "Origin",
        "user-agent": "User-Agent",
        "cookie": "Cookie",
        "accept-language": "Accept-Language",
    }
    cleaned = {}
    for key, value in headers.items():
        canon = allowed.get(str(key).lower().strip())
        if not canon or not value:
            continue
        text = str(value).strip()
        if "\r" in text or "\n" in text:
            continue
        cleaned[canon] = text
    return cleaned


def _extract_request_headers(response, context, fallback_referer: str) -> dict[str, str]:
    raw = {}
    try:
        raw = response.request.all_headers() or {}
    except Exception:
        try:
            raw = response.request.headers or {}
        except Exception:
            raw = {}
    lower = {str(k).lower(): str(v) for k, v in raw.items() if v}
    headers = {}
    if lower.get("referer"):
        headers["Referer"] = lower["referer"]
    elif fallback_referer:
        headers["Referer"] = fallback_referer
    if lower.get("origin"):
        headers["Origin"] = lower["origin"]
    if lower.get("user-agent"):
        headers["User-Agent"] = lower["user-agent"]
    if lower.get("cookie"):
        headers["Cookie"] = lower["cookie"]
    else:
        try:
            cookies = context.cookies([response.url])
            if cookies:
                headers["Cookie"] = "; ".join(f"{c['name']}={c['value']}" for c in cookies if c.get("name"))
        except Exception:
            pass
    return sanitize_download_headers(headers)


def find_chrome():
    for name in ("chrome", "chrome.exe", "msedge", "msedge.exe"):
        path = shutil.which(name)
        if path:
            return path
    for path in (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ):
        if os.path.isfile(path):
            return path
    return None


def _detect_captcha_or_block(page) -> str | None:
    try:
        title = (page.title() or "").strip().lower()
    except Exception:
        title = ""
    if any(marker in title for marker in CAPTCHA_TITLES):
        return "Halaman meminta verifikasi keamanan / CAPTCHA. Gunakan tombol 'Buka halaman & deteksi video' untuk membukanya langsung."
    try:
        has_challenge = page.evaluate(
            """(markers) => {
                const html = (document.documentElement && document.documentElement.innerHTML || '').slice(0, 20000).toLowerCase();
                for (const m of markers) {
                    if (html.includes(m)) {
                        const el = document.querySelector('iframe[src*="turnstile"], iframe[src*="recaptcha"], iframe[src*="hcaptcha"], .cf-turnstile, .g-recaptcha, .h-captcha');
                        if (el) {
                            const rect = el.getBoundingClientRect();
                            if (rect.width > 10 && rect.height > 10) return m;
                        }
                    }
                }
                return null;
            }""",
            list(CAPTCHA_MARKERS),
        )
        if has_challenge:
            return "Halaman dilindungi CAPTCHA / verifikasi manusia. Gunakan tombol 'Buka halaman & deteksi video' jika ingin membukanya secara manual."
    except Exception:
        pass
    return None


def _dismiss_transparent_ad_overlays(frame):
    try:
        frame.evaluate(
            """() => {
                const vw = window.innerWidth || 1280;
                const vh = window.innerHeight || 720;
                for (const el of document.querySelectorAll('div, a, section, span')) {
                    if (el.querySelector && el.querySelector('video, iframe, img.thumbnail, .video-link')) continue;
                    const style = getComputedStyle(el);
                    if (style.position !== 'fixed' && style.position !== 'absolute') continue;
                    const z = parseInt(style.zIndex || '0', 10);
                    if (z < 50) continue;
                    const rect = el.getBoundingClientRect();
                    const coversScreen = rect.width >= vw * 0.65 && rect.height >= vh * 0.65;
                    const transparent = style.opacity === '0' || style.backgroundColor === 'rgba(0, 0, 0, 0)' || style.backgroundColor === 'transparent';
                    if (coversScreen && transparent && !el.innerText.trim()) {
                        el.style.pointerEvents = 'none';
                        el.style.display = 'none';
                    }
                }
            }"""
        )
    except Exception:
        pass


def _frame_depth(frame) -> int:
    depth = 0
    cur = frame
    while getattr(cur, "parent_frame", None) is not None:
        depth += 1
        cur = cur.parent_frame
    return depth


def _is_visible_player_frame(frame) -> bool:
    if frame.parent_frame is None:
        return True
    try:
        # Fast non-blocking check inside the frame itself instead of frame_element() (which can block 30s)
        dims = frame.evaluate("() => ({w: window.innerWidth || 0, h: window.innerHeight || 0})")
        return bool(dims and dims.get("w", 0) >= 150 and dims.get("h", 0) >= 100)
    except Exception:
        return False


def _trigger_playback_on_page(page):
    """Gently trigger playback, prioritizing the deepest visible player iframe first."""
    candidate_frames = []
    try:
        for f in page.frames:
            if f == page.main_frame:
                candidate_frames.append(f)
            elif f.url and f.url.startswith(("http://", "https://")) and _is_visible_player_frame(f):
                candidate_frames.append(f)
    except Exception:
        candidate_frames = [page.main_frame]

    # Deepest nested visible iframe first (multi-layer embed players nest iframes inside click-wrappers)
    candidate_frames.sort(key=_frame_depth, reverse=True)

    for frame in candidate_frames:
        _dismiss_transparent_ad_overlays(frame)
        # 1. Programmatically ask any <video> element to play (muted first so autoplay succeeds)
        try:
            frame.evaluate(
                """() => {
                    for (const v of document.querySelectorAll('video')) {
                        try {
                            v.muted = true;
                            const p = v.play();
                            if (p && p.catch) p.catch(() => {});
                        } catch (e) {}
                    }
                }"""
            )
        except Exception:
            pass
        # 2. Click known play buttons / thumbnail wrappers inside this frame
        for selector in PLAY_TRIGGER_SELECTORS:
            try:
                loc = frame.locator(selector).first
                if loc.is_visible(timeout=250):
                    loc.click(timeout=1200, force=True)
                    return True
            except Exception:
                continue

        # 3. If this is a deep child iframe with no matching selector, dispatch click on its center via JS
        if frame != page.main_frame:
            try:
                clicked = frame.evaluate(
                    """() => {
                        const x = Math.floor((window.innerWidth || 640) / 2);
                        const y = Math.floor((window.innerHeight || 360) / 2);
                        const el = document.elementFromPoint(x, y);
                        if (el) { el.click(); return true; }
                        return false;
                    }"""
                )
                if clicked:
                    return True
            except Exception:
                pass

    # 4. Fallback: click center of viewport
    try:
        vp = page.viewport_size or {"width": 1280, "height": 720}
        page.mouse.click(vp["width"] / 2, vp["height"] / 2)
        return True
    except Exception:
        return False


def _collect_dom_video_urls(page) -> list[tuple[str, str]]:
    found = []
    frames = []
    try:
        frames = list(page.frames)
    except Exception:
        pass
    for frame in frames:
        try:
            urls = frame.evaluate(
                """() => {
                    const out = [];
                    for (const el of document.querySelectorAll('video, video source')) {
                        const src = el.currentSrc || el.src || el.getAttribute('src');
                        if (src && /^https?:/i.test(src)) out.push(src);
                    }
                    return out;
                }"""
            )
            referer = frame.url or page.url or ""
            for u in urls or []:
                found.append((u, referer))
        except Exception:
            continue
    return found


def _make_sniffer(context, candidates: dict, candidate_headers: dict, state_box: dict, on_update=None):
    def inspect_response(response):
        try:
            if not 200 <= response.status < 300:
                return
            url = response.url
            if not url or not url.startswith(("http://", "https://")):
                return
            if is_ad_or_tracker_url(url, state_box.get("page_host", "")):
                return

            headers = {str(k).lower(): str(v) for k, v in (response.headers or {}).items()}
            media_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
            path = urlparse(url).path.lower()
            size_bytes = _parse_total_size(headers)

            # Skip MPEG-DASH DRM manifests and individual HLS TS segments
            if path.endswith((".mpd", ".ts", ".m4s", ".vtt", ".srt", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".woff", ".woff2", ".ico")):
                if not (path.endswith(".txt") or path.endswith(".png")):
                    return
            if media_type == "video/mp2t":
                return

            # Never treat HTML/JS/CSS/image pages with fake .mp4/.m3u8 extensions as actual media streams
            is_non_media_doc = media_type in {
                "text/html", "application/xhtml+xml", "text/javascript",
                "application/javascript", "application/x-javascript",
            } or media_type.startswith("font/")

            is_hls_hint = (
                not is_non_media_doc
                and (
                    path.endswith(".m3u8")
                    or media_type in {"application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl", "application/mpegurl"}
                )
            )
            is_video_hint = (
                not is_non_media_doc
                and not media_type.startswith(("image/", "text/"))
                and (
                    path.endswith((".mp4", ".webm", ".mov", ".m4v"))
                    or media_type.startswith("video/")
                )
            )

            label = ""
            score = 0
            drm = False

            if is_hls_hint:
                hls_info = None
                if response.status == 200 and size_bytes is not None and 0 < size_bytes <= 256 * 1024:
                    try:
                        hls_info = _classify_hls_body(response.body())
                    except Exception:
                        hls_info = None
                if hls_info:
                    label = hls_info["label"]
                    score = hls_info["score"]
                    drm = hls_info["drm"]
                else:
                    label = "HLS Stream · Master" if "master" in path else "HLS Stream"
                    score = 96 if "master" in path else 86
            elif is_video_hint:
                if is_likely_ad_video(url, size_bytes):
                    return
                label, score = _score_direct_video(media_type, path, size_bytes)
            else:
                # Masked/extensionless HLS check (only when URL hints playlist & bounded Content-Length so we never block on streams)
                res_type = ""
                try:
                    res_type = response.request.resource_type
                except Exception:
                    pass
                peekable_type = media_type in {
                    "", "text/plain", "application/octet-stream", "binary/octet-stream",
                    "image/png", "text/css",
                }
                looks_like_manifest = bool(re.search(r"master|playlist|index|manifest|hls|m3u|chunklist|stream", url, re.I))
                if (
                    response.status == 200
                    and peekable_type
                    and looks_like_manifest
                    and res_type in {"xhr", "fetch", "other"}
                    and size_bytes is not None
                    and 20 <= size_bytes <= 256 * 1024
                ):
                    try:
                        body = response.body()
                    except Exception:
                        body = b""
                    hls_info = _classify_hls_body(body) if body else None
                    if not hls_info:
                        return
                    label = hls_info["label"]
                    score = hls_info["score"]
                    drm = hls_info["drm"]
                else:
                    return

            if drm:
                state_box["drm_detected"] = True
                return

            fallback_ref = ""
            try:
                fallback_ref = response.frame.url or ""
            except Exception:
                pass
            if not fallback_ref:
                fallback_ref = state_box.get("page_url", "")

            req_headers = _extract_request_headers(response, context, fallback_ref)
            existing = candidates.get(url)
            if existing and existing["score"] >= score and (existing.get("size") or 0) >= (size_bytes or 0):
                return

            public_type = (
                (media_type if "mpegurl" in media_type else "application/vnd.apple.mpegurl")
                if (is_hls_hint or (not is_video_hint and label.startswith("HLS")))
                else (media_type or label or "Media stream")
            )
            candidates[url] = {
                "url": url,
                "type": public_type,
                "label": label or public_type,
                "status": response.status,
                "score": score,
                "size": size_bytes or 0,
            }
            candidate_headers[url] = req_headers
            if on_update:
                on_update()
        except Exception:
            return

    return inspect_response


def _sorted_public_candidates(candidates: dict) -> list[dict]:
    ranked = sorted(
        candidates.values(),
        key=lambda item: (item.get("score", 0), item.get("size", 0)),
        reverse=True,
    )
    return [
        {
            "url": item["url"],
            "type": item["type"],
            "status": item["status"],
        }
        for item in ranked[:20]
    ]


def _record_blocked_entry(state_box: dict, domain: str, reason: str, is_popup: bool = False):
    if is_popup:
        state_box["blocked_popups"] = state_box.get("blocked_popups", 0) + 1
    else:
        state_box["blocked_ads"] = state_box.get("blocked_ads", 0) + 1
    host = (domain or "popup").lower().strip(".")
    counts = state_box.setdefault("blocked_counts", {})
    item = counts.get(host)
    if item:
        item["count"] += 1
        item["reason"] = reason
    elif len(counts) < 200:
        counts[host] = {"domain": host, "reason": reason, "count": 1}


def _top_blocked_entries(state_box: dict, limit: int = 30) -> list[dict]:
    counts = state_box.get("blocked_counts") or {}
    return sorted(counts.values(), key=lambda x: (-x["count"], x["domain"]))[:limit]


def _setup_adblock_and_security(context, page, initial_url: str, state_box: dict, on_ad_blocked=None, close_all_popups: bool = True):
    cfg = adblock_engine.get_public_config()
    block_popups = bool(cfg.get("enabled", True) and cfg.get("block_popups", True))
    block_overlays = bool(cfg.get("enabled", True) and cfg.get("block_overlays", True))

    initial_host = (urlparse(initial_url).hostname or "").lower()
    initial_base = base_domain(initial_host)
    state_box["page_host"] = initial_host
    state_box["page_url"] = initial_url
    state_box["blocked_ads"] = 0
    state_box["blocked_popups"] = 0
    state_box["blocked_counts"] = {}
    state_box["initial_loaded"] = False

    if block_popups:
        context.add_init_script(POPUP_BLOCK_INIT_SCRIPT)
    if block_overlays:
        context.add_init_script(COSMETIC_AND_OVERLAY_CLEANER_SCRIPT)

    def handle_new_page(new_page):
        if new_page == page:
            return
        if not block_popups:
            return
        if close_all_popups:
            popup_host = (urlparse(new_page.url or "").hostname or "popup-tab").lower()
            _record_blocked_entry(state_box, popup_host, "popup_tab", is_popup=True)
            if on_ad_blocked:
                on_ad_blocked()
            try:
                new_page.close()
            except Exception:
                pass
            return
        # Interactive mode: close cross-domain popup ad tabs immediately, allow same-site pages
        try:
            popup_url = new_page.url or ""
            popup_host = (urlparse(popup_url).hostname or "").lower()
            cur_base = base_domain(state_box.get("page_host", initial_host)) or initial_base
            if not popup_url or popup_url == "about:blank" or (popup_host and base_domain(popup_host) != cur_base):
                _record_blocked_entry(state_box, popup_host or "popup-tab", "popup_tab", is_popup=True)
                if on_ad_blocked:
                    on_ad_blocked()
                new_page.close()
        except Exception:
            pass

    context.on("page", handle_new_page)
    public_host_cache: dict[tuple[str, int], bool] = {}

    def is_public_cached(req_url: str) -> bool:
        parsed = urlparse(str(req_url or ""))
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            return False
        key = (parsed.hostname.lower(), parsed.port or (443 if parsed.scheme == "https" else 80))
        cached = public_host_cache.get(key)
        if cached is not None:
            return cached
        allowed = is_public_http_url(req_url)
        public_host_cache[key] = allowed
        return allowed

    def protect_and_filter(route):
        req = route.request
        request_url = req.url
        if request_url.startswith(("data:", "blob:", "about:")):
            route.continue_()
            return
        blocked, reason = adblock_engine.should_block_url(request_url, state_box.get("page_host", initial_host))
        if blocked:
            req_host = (urlparse(request_url).hostname or "").lower()
            _record_blocked_entry(state_box, req_host, reason, is_popup=False)
            if on_ad_blocked:
                on_ad_blocked()
            route.abort("blockedbyclient")
            return
        if not is_public_cached(request_url):
            route.abort()
            return
        # Prevent top-level hijacking redirects to unrelated ad domains after initial page load
        if block_popups and state_box.get("initial_loaded") and req.is_navigation_request():
            try:
                if req.frame == page.main_frame:
                    dest_host = (urlparse(request_url).hostname or "").lower()
                    cur_base = base_domain(state_box.get("page_host", initial_host))
                    if dest_host and cur_base and base_domain(dest_host) != cur_base:
                        _record_blocked_entry(state_box, dest_host, "hijack_redirect", is_popup=True)
                        if on_ad_blocked:
                            on_ad_blocked()
                        route.abort("blockedbyclient")
                        return
            except Exception:
                pass
        route.continue_()

    context.route("**/*", protect_and_filter)


def extract_media_from_page(url: str, progress, cancel: threading.Event) -> dict:
    """Headless, ad-blocked automatic media stream extractor for generic video/embed pages."""
    url_error = public_http_url_error(url)
    if url_error:
        raise ValueError(url_error)
    chrome = find_chrome()
    if not chrome:
        raise ValueError("Google Chrome atau Microsoft Edge tidak ditemukan untuk ekstraksi otomatis.")

    candidates = {}
    candidate_headers = {}
    state_box = {"drm_detected": False}
    browser = None
    try:
        progress(0.05, "Membuka halaman di browser headless bebas iklan…")
        with public_proxy() as proxy, sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=chrome,
                headless=True,
                proxy=proxy.browser,
                args=[
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-quic",
                    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                    "--autoplay-policy=no-user-gesture-required",
                    "--mute-audio",
                ],
            )
            context = browser.new_context(
                accept_downloads=False,
                service_workers="block",
                viewport={"width": 1280, "height": 720},
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            )
            page = context.new_page()
            _setup_adblock_and_security(context, page, url, state_box, close_all_popups=True)
            page.on("response", _make_sniffer(context, candidates, candidate_headers, state_box))

            if cancel.is_set():
                raise ValueError("Proses dibatalkan.")

            response = None
            try:
                response = page.goto(url, wait_until="domcontentloaded", timeout=25_000)
            except PlaywrightError as error:
                if cancel.is_set():
                    raise ValueError("Proses dibatalkan.") from error
                detail = str(error)
                if any(code in detail for code in ("ERR_CONNECTION_TIMED_OUT", "ERR_TUNNEL_CONNECTION_FAILED", "ERR_NAME_NOT_RESOLVED")):
                    raise ValueError(
                        "Situs tidak merespons melalui koneksi saat ini. Periksa koneksi/VPN dan pastikan halaman dapat dibuka."
                    ) from error
                if not page.url or page.url == "about:blank":
                    raise ValueError(f"Halaman tidak dapat dibuka: {error}") from error

            if response and response.status >= 400:
                raise ValueError(f"Situs membalas HTTP {response.status}; tautan mungkin kadaluwarsa atau menolak akses.")

            # Allow brief initial JS/meta redirects (e.g., t.co / shortlink -> real embed host)
            # before locking cross-origin main-frame hijack protection.
            for _ in range(6):
                if cancel.is_set():
                    raise ValueError("Proses dibatalkan.")
                if any(c.get("score", 0) >= 80 for c in candidates.values()):
                    break
                page.wait_for_timeout(250)

            state_box["initial_loaded"] = True
            state_box["page_url"] = page.url or url
            state_box["page_host"] = (urlparse(state_box["page_url"]).hostname or "").lower()

            page_title = ""
            try:
                page_title = (page.title() or "").strip()
            except Exception:
                pass

            # Check for CAPTCHA/verification gate without bypassing it
            captcha_err = _detect_captcha_or_block(page)
            if captcha_err:
                raise ValueError(captcha_err)

            # Trigger play up to 5 times if stream hasn't started yet (multi-layer embed hosts nest 2-3 click wrappers)
            for attempt in range(1, 6):
                if cancel.is_set():
                    raise ValueError("Proses dibatalkan.")
                if any(c.get("score", 0) >= 75 for c in candidates.values()):
                    break
                blocked = state_box.get("blocked_ads", 0)
                ad_note = f" ({blocked} iklan/pop-up diblokir)" if blocked else ""
                progress(0.08 + attempt * 0.02, f"Memicu pemutar video secara otomatis ({attempt}/5){ad_note}…")
                _trigger_playback_on_page(page)

                # Wait up to 4 seconds per click for iframe + video network request to fire
                for _ in range(16):
                    if cancel.is_set():
                        raise ValueError("Proses dibatalkan.")
                    if any(c.get("score", 0) >= 75 for c in candidates.values()):
                        break
                    page.wait_for_timeout(250)

                # Check DOM <video src> directly as fallback (e.g. if browser cached or hadn't requested yet)
                if not candidates:
                    for dom_url, dom_ref in _collect_dom_video_urls(page):
                        if is_public_http_url(dom_url) and not is_ad_or_tracker_url(dom_url, state_box["page_host"]):
                            candidates[dom_url] = {
                                "url": dom_url,
                                "type": "Video DOM",
                                "status": 200,
                                "score": 74,
                                "size": 0,
                            }
                            candidate_headers[dom_url] = sanitize_download_headers({
                                "Referer": dom_ref or state_box["page_url"],
                                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                            })

            # Brief settle window after first stream to catch master playlist if it arrives right after
            if candidates and not cancel.is_set():
                for _ in range(5):
                    if cancel.is_set():
                        raise ValueError("Proses dibatalkan.")
                    if any(c.get("score", 0) >= 95 for c in candidates.values()):
                        break
                    page.wait_for_timeout(250)

            if not page_title:
                try:
                    page_title = (page.title() or "").strip()
                except Exception:
                    pass

            ranked = _sorted_public_candidates(candidates)
            if not ranked:
                if state_box.get("drm_detected"):
                    raise ValueError("Video ini dilindungi DRM terenkripsi sehingga tidak dapat diunduh.")
                raise ValueError(
                    "Stream video tidak terdeteksi otomatis. Coba klik tombol 'Buka halaman & deteksi video' "
                    "untuk menekan Play secara manual di browser bebas iklan."
                )

            best = ranked[0]
            total_blocked_ads = state_box.get("blocked_ads", 0)
            total_blocked_popups = state_box.get("blocked_popups", 0)
            adblock_engine.record_session_stats(
                blocked_ads=total_blocked_ads,
                blocked_popups=total_blocked_popups,
                new_session=True,
            )
            return {
                "url": best["url"],
                "type": (candidates.get(best["url"]) or {}).get("label") or best["type"],
                "headers": candidate_headers.get(best["url"], {}),
                "candidate_headers": dict(candidate_headers),
                "candidate_meta": _build_candidate_meta(candidates, candidate_headers),
                "title": page_title,
                "blocked_ads": total_blocked_ads + total_blocked_popups,
                "candidates": ranked,
            }
    finally:
        if browser:
            try:
                browser.close()
            except PlaywrightError:
                pass


def run_safe_browser(url: str, session: dict, cancel: threading.Event):
    """Interactive AdBlock & Safe Video Browser with live telemetry and passive media detection."""
    url_error = public_http_url_error(url)
    if url_error:
        raise ValueError(url_error)
    chrome = find_chrome()
    if not chrome:
        raise ValueError("Google Chrome atau Microsoft Edge tidak ditemukan.")

    candidates = {}
    candidate_headers = {}
    state_box = {"drm_detected": False}
    session.update(
        state="opening",
        message="Membuka browser aman bebas iklan…",
        blocked_ads=0,
        blocked_popups=0,
        recent_blocked=[],
        current_url=url,
        page_title="",
        candidates=[],
    )
    session.setdefault("candidate_headers", {})
    browser = None
    try:
        with public_proxy() as proxy, sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=chrome,
                headless=False,
                proxy=proxy.browser,
                args=[
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-quic",
                    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                ],
            )
            context = browser.new_context(
                accept_downloads=False,
                service_workers="block",
                viewport=None,
            )
            page = context.new_page()

            def sync_session():
                session["blocked_ads"] = state_box.get("blocked_ads", 0)
                session["blocked_popups"] = state_box.get("blocked_popups", 0)
                session["recent_blocked"] = _top_blocked_entries(state_box)
                if candidates:
                    session["candidates"] = _sorted_public_candidates(candidates)
                    session["candidate_headers"] = dict(candidate_headers)

            _setup_adblock_and_security(
                context, page, url, state_box,
                on_ad_blocked=sync_session,
                close_all_popups=False,
            )
            sniffer = _make_sniffer(context, candidates, candidate_headers, state_box, on_update=sync_session)
            page.on("response", sniffer)
            context.on("page", lambda extra_page: extra_page.on("response", sniffer))

            response = None
            try:
                response = page.goto(url, wait_until="domcontentloaded", timeout=25_000)
            except PlaywrightError as error:
                if cancel.is_set():
                    return
                detail = str(error)
                if any(code in detail for code in ("ERR_CONNECTION_TIMED_OUT", "ERR_TUNNEL_CONNECTION_FAILED", "ERR_NAME_NOT_RESOLVED")):
                    raise ValueError(
                        "Situs tidak merespons melalui koneksi saat ini. Periksa koneksi/VPN dan pastikan tautan benar."
                    ) from error
                if not page.url or page.url == "about:blank":
                    raise ValueError(f"Halaman tidak dapat dibuka: {error}") from error

            if response and response.status >= 400:
                raise ValueError(f"Situs membalas HTTP {response.status}; halaman menolak permintaan atau tautan tidak berlaku.")

            # Brief settle for initial shortlink redirects (e.g. t.co -> real site)
            for _ in range(4):
                if cancel.is_set():
                    return
                page.wait_for_timeout(250)

            state_box["initial_loaded"] = True
            state_box["page_url"] = page.url or url
            state_box["page_host"] = (urlparse(state_box["page_url"]).hostname or "").lower()
            session["current_url"] = state_box["page_url"]
            try:
                session["page_title"] = (page.title() or "").strip()
            except Exception:
                pass
            sync_session()
            session.update(
                state="active",
                message="Browser aman aktif — iklan, pop-up, dan overlay pengganggu diblokir otomatis.",
            )

            # Stay alive while user watches/browses (up to 4 hours or until browser closed / cancelled)
            for _ in range(28_800):
                if cancel.is_set():
                    break
                try:
                    if not context.pages:
                        break
                    active_page = context.pages[0]
                    cur_url = active_page.url or ""
                    if cur_url.startswith(("http://", "https://")):
                        session["current_url"] = cur_url
                    try:
                        title = (active_page.title() or "").strip()
                        if title:
                            session["page_title"] = title
                    except Exception:
                        pass
                    sync_session()
                    active_page.wait_for_timeout(500)
                except PlaywrightError:
                    break

            sync_session()
            if not cancel.is_set():
                session.update(state="closed", message="Sesi browser aman telah ditutup.")
    finally:
        adblock_engine.record_session_stats(
            blocked_ads=state_box.get("blocked_ads", 0),
            blocked_popups=state_box.get("blocked_popups", 0),
            new_session=True,
        )
        if browser:
            try:
                browser.close()
            except PlaywrightError:
                pass


def run_headless_media_sniff(url: str, cancel: threading.Event, progress=None):
    """Run headless ad-free media extraction and return (candidates, title, blocked_ads)."""
    cb = progress if callable(progress) else (lambda *_args: None)
    extracted = extract_media_from_page(url, cb, cancel)
    all_headers = extracted.get("candidate_headers") or {}
    all_meta = extracted.get("candidate_meta") or {}
    default_headers = extracted.get("headers") or {}
    default_referer = default_headers.get("Referer")
    ranked = []
    for item in extracted.get("candidates") or []:
        u = item["url"]
        item_headers = all_headers.get(u) or (default_headers if u == extracted.get("url") else {})
        item_meta = all_meta.get(u) or {}
        ranked.append({
            "url": u,
            "type": item.get("type") or "Media stream",
            "label": item_meta.get("label") or item.get("type") or "Media stream",
            "size": item_meta.get("size") or 0,
            "referer": item_meta.get("referer") or item_headers.get("Referer") or default_referer,
            "headers": item_headers or None,
        })
    if not ranked and extracted.get("url"):
        ranked.append({
            "url": extracted["url"],
            "type": extracted.get("type") or "Media stream",
            "label": extracted.get("type") or "Media stream",
            "size": 0,
            "referer": default_referer,
            "headers": default_headers,
        })
    return ranked, extracted.get("title") or "", int(extracted.get("blocked_ads") or 0)


def _build_candidate_meta(candidates_map: dict, candidate_headers: dict) -> dict:
    meta = {}
    for item in candidates_map.values():
        u = item["url"]
        hdrs = candidate_headers.get(u) or {}
        meta[u] = {
            "url": u,
            "type": item.get("type") or "Media stream",
            "label": item.get("label") or item.get("type") or "Media stream",
            "score": item.get("score", 0),
            "size": item.get("size", 0),
            "referer": hdrs.get("Referer"),
        }
    return meta


def run_browser_capture(url, session, cancel, mode="interactive"):
    url_error = public_http_url_error(url)
    if url_error:
        raise ValueError(url_error)
    session.setdefault("candidate_headers", {})
    session.setdefault("candidate_meta", {})

    if mode == "auto":
        session.update(
            state="opening",
            message="Memindai sumber video otomatis tanpa iklan…",
            blocked_ads=0,
        )
        def on_progress(_val, msg):
            session["message"] = str(msg)
        extracted = extract_media_from_page(url, on_progress, cancel)
        if cancel.is_set():
            return
        ranked = extracted.get("candidates") or []
        best_url = extracted.get("url")
        hdrs = extracted.get("candidate_headers") or ({best_url: extracted.get("headers") or {}} if best_url else {})
        meta = extracted.get("candidate_meta") or _build_candidate_meta({item["url"]: item for item in ranked}, hdrs)
        blocked = int(extracted.get("blocked_ads") or 0)
        session["candidates"] = ranked
        session["candidate_headers"] = hdrs
        session["candidate_meta"] = meta
        session["blocked_ads"] = blocked
        session["page_title"] = extracted.get("title") or ""
        session["state"] = "found"
        ad_note = f" · {blocked} iklan & pop-up diblokir." if blocked else "."
        session["message"] = f"{len(ranked)} sumber video ditemukan{ad_note}"
        return

    chrome = find_chrome()
    if not chrome:
        raise ValueError("Google Chrome atau Microsoft Edge tidak ditemukan.")

    candidates = {}
    candidate_headers = {}
    state_box = {"drm_detected": False}
    session.update(
        state="opening",
        message="Membuka halaman di browser bebas iklan…",
        blocked_ads=0,
    )
    browser = None
    try:
        with public_proxy() as proxy, sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=chrome,
                headless=False,
                proxy=proxy.browser,
                args=[
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-quic",
                    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                ],
            )
            context = browser.new_context(accept_downloads=False, service_workers="block")
            page = context.new_page()

            def sync_session():
                session["blocked_ads"] = state_box.get("blocked_ads", 0) + state_box.get("blocked_popups", 0)
                if candidates:
                    ranked = _sorted_public_candidates(candidates)
                    session["candidates"] = ranked
                    session["candidate_headers"] = dict(candidate_headers)
                    session["candidate_meta"] = _build_candidate_meta(candidates, candidate_headers)
                    session["state"] = "found"
                    blocked = session["blocked_ads"]
                    ad_note = f" ({blocked} iklan/pop-up diblokir)" if blocked else ""
                    session["message"] = f"Sumber video ditemukan{ad_note}. Pilih sumber terbaik untuk langsung mengunduh."

            _setup_adblock_and_security(
                context, page, url, state_box,
                on_ad_blocked=sync_session,
                close_all_popups=False,
            )
            sniffer = _make_sniffer(context, candidates, candidate_headers, state_box, on_update=sync_session)
            page.on("response", sniffer)
            context.on("page", lambda extra_page: extra_page.on("response", sniffer))

            response = None
            try:
                response = page.goto(url, wait_until="commit", timeout=20_000)
            except PlaywrightError as error:
                if cancel.is_set():
                    return
                detail = str(error)
                if any(code in detail for code in ("ERR_CONNECTION_TIMED_OUT", "ERR_TUNNEL_CONNECTION_FAILED", "ERR_NAME_NOT_RESOLVED")):
                    raise ValueError(
                        "Situs tidak merespons melalui koneksi saat ini. Pastikan VPN/koneksi aktif dan uji URL sumber di Chrome biasa."
                    ) from error
                if not page.url or page.url == "about:blank":
                    raise ValueError(f"Halaman tidak dapat dibuka: {error}") from error
            if response and response.status >= 400:
                raise ValueError(
                    f"Situs membalas HTTP {response.status}; halaman sumber menolak permintaan atau tautannya sudah tidak berlaku."
                )

            state_box["initial_loaded"] = True
            state_box["page_url"] = page.url or url
            state_box["page_host"] = (urlparse(state_box["page_url"]).hostname or "").lower()

            try:
                session["page_title"] = (page.title() or "").strip()
            except Exception:
                pass

            if not candidates:
                session.update(
                    state="waiting",
                    message="Halaman terbuka dengan pemblokir iklan & pop-up aktif. Tekan Play di jendela browser untuk menangkap video.",
                )

            for _ in range(600):
                if cancel.is_set():
                    return
                try:
                    if not context.pages:
                        break
                    if not session.get("page_title"):
                        try:
                            session["page_title"] = (context.pages[0].title() or "").strip()
                        except Exception:
                            pass
                    context.pages[0].wait_for_timeout(500)
                except PlaywrightError:
                    break
            if not cancel.is_set() and not candidates:
                if state_box.get("drm_detected"):
                    session.update(
                        state="failed",
                        message="Video dilindungi DRM terenkripsi sehingga tidak dapat diunduh.",
                    )
                else:
                    session.update(
                        state="failed",
                        message="Tidak ditemukan MP4 atau HLS publik. Situs mungkin memakai pemutar/format yang tidak didukung atau membutuhkan akses khusus.",
                    )
            elif not cancel.is_set():
                sync_session()
                session["state"] = "found"
    finally:
        if browser:
            try:
                browser.close()
            except PlaywrightError:
                pass
