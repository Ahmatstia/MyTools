"""Ad-free universal media discovery, safe JS unpacking, and stream ranking."""
import base64
import html as html_lib
import re
from urllib.parse import urljoin, urlparse

import requests

DEFAULT_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

# Known ad, popunder, tracker, and redirect-trap domains blocked during sniffing/browsing.
AD_DOMAINS = frozenset({
    "2mdn.net",
    "acscdn.com",
    "ad-maven.com",
    "adcash.com",
    "adcolony.com",
    "addthis.com",
    "adform.net",
    "adkernel.com",
    "admaven.com",
    "adnxs.com",
    "ads-twitter.com",
    "adsafeprotected.com",
    "adservice.google.com",
    "adskeeper.co.uk",
    "adskeeper.com",
    "adspyglass.com",
    "adsterra.com",
    "adsterratech.com",
    "adtrue.com",
    "a-ads.com",
    "amung.us",
    "bebi.com",
    "bet365.com",
    "bidgear.com",
    "bonga.cam",
    "bongacams.com",
    "cedexis.com",
    "chaturbate.com",
    "clickadu.com",
    "clickadilla.com",
    "clickaine.com",
    "clksite.com",
    "cloudflareinsights.com",
    "criteo.com",
    "criteo.net",
    "detikads.com",
    "doubleclick.net",
    "dtscout.com",
    "exdynsrv.com",
    "exoclick.com",
    "exosrv.com",
    "facebook.net",
    "faphouse.com",
    "galaksion.com",
    "google-analytics.com",
    "googleadservices.com",
    "googlesyndication.com",
    "googletagmanager.com",
    "highcpmgate.com",
    "highcpmrevenuegate.com",
    "highperformanceformat.com",
    "hilltopads.net",
    "histats.com",
    "hotjar.com",
    "inpagepush.com",
    "jads.co",
    "juicyads.com",
    "kadam.net",
    "livejasmin.com",
    "magsrv.com",
    "mc.yandex.ru",
    "mgid.com",
    "moatads.com",
    "monetag.com",
    "oclasrv.com",
    "onclickalgo.com",
    "onclickmax.com",
    "onclickperformance.com",
    "onclkds.com",
    "openx.net",
    "outbrain.com",
    "popads.net",
    "popcash.net",
    "popunder.net",
    "profitablecpmrate.com",
    "profitablegate.com",
    "propellerads.com",
    "propellerclick.com",
    "pubmatic.com",
    "pushame.com",
    "pushground.com",
    "pushnami.com",
    "realsrv.com",
    "revcontent.com",
    "richpush.co",
    "rubiconproject.com",
    "scorecardresearch.com",
    "sharethis.com",
    "skimresources.com",
    "smartadserver.com",
    "stripchat.com",
    "syndication.realsrv.com",
    "taboola.com",
    "tapad.com",
    "tawk.to",
    "topcreativeformat.com",
    "trafficfactory.biz",
    "trafficjunky.com",
    "trafficjunky.net",
    "trafficstars.com",
    "tsyndicate.com",
    "twinrdsrv.com",
    "yandex.ru",
    "yadro.ru",
    "zeropark.com",
})

_AD_PATH_RE = re.compile(
    r"(?:^|[/?&._-])(vast|vpaid|preroll|midroll|postroll|popunder|popup|adserver|adsystem|banner[-_]?ad|clicktrack|outstream|doubleclick)(?:[/?&._=-]|$)",
    re.IGNORECASE,
)

_MEDIA_EXT_RE = re.compile(r"\.(m3u8|mp4|webm|m4v|mov)(?:$|[?#&])", re.IGNORECASE)
_SEGMENT_EXT_RE = re.compile(r"\.(ts|m4s|m4f|vtt|srt|ass|ssa|jpg|jpeg|png|gif|webp|svg|ico|css|woff2?|ttf)(?:$|[?#])", re.IGNORECASE)
_URL_CANDIDATE_RE = re.compile(
    r"""(?:https?:)?(?://|\\\/\\\/)[^\s"'`<>()\\]{8,}""",
    re.IGNORECASE,
)
_QUOTED_MEDIA_RE = re.compile(
    r"""["']((?:https?:)?//[^"'<>\s]{6,}?\.(?:m3u8|mp4|webm|m4v|mov)(?:\?[^"'<>\s]*)?)["']""",
    re.IGNORECASE,
)
_CONFIG_FILE_RE = re.compile(
    r"""(?:file|src|source|hls|video_url|stream_url|contentUrl|stream)\s*["']?\s*[:=]\s*["']((?:https?:)?(?://|\\\/\\\/)[^"'<>\s]+)["']""",
    re.IGNORECASE,
)
_B64_CANDIDATE_RE = re.compile(r"""["']([A-Za-z0-9+/=_-]{24,600})["']""")
_IFRAME_RE = re.compile(r"""<iframe\b[^>]*\bsrc\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_VIDEO_SRC_RE = re.compile(r"""<(?:video|source)\b[^>]*\bsrc\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_META_VIDEO_RE = re.compile(
    r"""<meta\b[^>]+(?:property|name)\s*=\s*["'](?:og:video(?::url|:secure_url)?|twitter:player:stream)["'][^>]+content\s*=\s*["']([^"']+)["']""",
    re.IGNORECASE,
)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_OG_TITLE_RE = re.compile(
    r"""<meta\b[^>]+(?:property|name)\s*=\s*["']og:title["'][^>]+content\s*=\s*["']([^"']+)["']""",
    re.IGNORECASE,
)

# Matches Dean Edwards Packer blocks: eval(function(p,a,c,k,e,d){...}('payload',base,count,'words'.split('|')...))
_PACKER_RE = re.compile(
    r"eval\(function\(p,a,c,k,e,[dr]\)\{.*?\}\(\s*(['\"])((?:\\.|(?!\1).)*?)\1\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(['\"])((?:\\.|(?!\5).)*?)\5\.split\(\s*['\"]\|['\"]\s*\)",
    re.DOTALL,
)

_BASE_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


def is_ad_url(url: str) -> bool:
    """Return True if a URL belongs to a known ad, popunder, or tracking network."""
    try:
        parsed = urlparse(str(url or "").strip())
    except ValueError:
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return False
    parts = host.split(".")
    for i in range(len(parts) - 1):
        domain = ".".join(parts[i:])
        if domain in AD_DOMAINS:
            return True
    if any(token in host for token in ("popunder", "popads", "adserver", "adsystem", "clicktrack")):
        return True
    path_and_query = f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path
    if _AD_PATH_RE.search(path_and_query):
        return True
    return False


def sanitize_referer(referer: str | None) -> str | None:
    """Validate an optional HTTP Referer URL so it is safe and public-only."""
    raw = str(referer or "").strip()
    if not raw or "\r" in raw or "\n" in raw:
        return None
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme not in {"http", "https"} or not host or parsed.username or parsed.password:
        return None
    if host == "localhost" or host.endswith((".localhost", ".local")):
        return None
    try:
        import ipaddress
        addr = ipaddress.ip_address(host)
        if not addr.is_global:
            return None
    except ValueError:
        pass
    return parsed.geturl()


def origin_of(url: str | None) -> str | None:
    clean = sanitize_referer(url)
    if not clean:
        return None
    parsed = urlparse(clean)
    return f"{parsed.scheme}://{parsed.netloc}"


def _encode_base(value: int, base: int) -> str:
    if base <= 1 or base > len(_BASE_ALPHABET):
        return str(value)
    if value == 0:
        return "0"
    digits = []
    n = value
    while n > 0:
        n, rem = divmod(n, base)
        digits.append(_BASE_ALPHABET[rem])
    return "".join(reversed(digits))


def _unescape_js_string(value: str) -> str:
    value = value.replace("\\/", "/")
    value = value.replace("\\'", "'").replace('\\"', '"')
    value = value.replace("\\n", "\n").replace("\\r", "\r").replace("\\t", "\t")
    value = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), value)
    return value


def unpack_packer_scripts(text: str) -> list[str]:
    """Safely unpack Dean Edwards p,a,c,k,e,d JavaScript blocks without ever calling eval()."""
    unpacked: list[str] = []
    for match in _PACKER_RE.finditer(text or ""):
        payload = _unescape_js_string(match.group(2))
        try:
            radix = int(match.group(3))
            count = int(match.group(4))
        except ValueError:
            continue
        if radix < 2 or radix > 62 or count <= 0 or count > 20000:
            continue
        symtab = _unescape_js_string(match.group(6)).split("|")
        lookup = {}
        for idx in range(min(count, len(symtab))):
            word = symtab[idx]
            if word:
                lookup[_encode_base(idx, radix)] = word
        decoded = re.sub(r"\b[0-9A-Za-z]+\b", lambda m: lookup.get(m.group(0), m.group(0)), payload)
        unpacked.append(decoded)
    return unpacked


def parse_content_length(raw: str | int | None) -> int:
    try:
        value = int(str(raw or "").strip())
        return value if value > 0 else 0
    except (ValueError, TypeError):
        return 0


def _normalize_candidate_url(raw: str, base_url: str) -> str | None:
    if not raw:
        return None
    cleaned = html_lib.unescape(raw.strip())
    cleaned = cleaned.replace("\\/", "/").replace("\\u0026", "&").replace("\\u003d", "=")
    cleaned = cleaned.rstrip("\\\"'`,;)]}")
    if cleaned.startswith("//"):
        base_scheme = urlparse(base_url).scheme or "https"
        cleaned = f"{base_scheme}:{cleaned}"
    elif cleaned.startswith("/"):
        cleaned = urljoin(base_url, cleaned)
    safe = sanitize_referer(cleaned)
    if not safe:
        return None
    if is_ad_url(safe):
        return None
    return safe


def looks_like_hls_body(body: str | bytes) -> bool:
    if isinstance(body, bytes):
        head = body[:256].lstrip()
        return head.startswith(b"#EXTM3U")
    return body[:256].lstrip().startswith("#EXTM3U")


def is_direct_media_url(url: str) -> bool:
    parsed = urlparse(str(url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    return bool(_MEDIA_EXT_RE.search(parsed.path))


def classify_media_candidate(url: str, content_type: str = "", content_length: int = 0) -> tuple[str, int]:
    """Return a user-friendly label and ranking score (higher is better)."""
    lower_url = url.lower()
    path = urlparse(lower_url).path
    mime = (content_type or "").split(";", 1)[0].strip().lower()

    score = 0
    label = "Video stream"

    if ".m3u8" in path or mime in {"application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl"} or "m3u8" in lower_url:
        score = 95
        label = "HLS (.m3u8)"
        if any(token in lower_url for token in ("master", "playlist", "index", "manifest")):
            score += 18
            label = "HLS Master (.m3u8)"
    elif path.endswith(".mp4") or mime == "video/mp4":
        score = 80
        label = "MP4"
    elif path.endswith(".webm") or mime == "video/webm":
        score = 72
        label = "WebM"
    elif path.endswith((".m4v", ".mov")) or mime.startswith("video/"):
        score = 68
        label = mime.replace("video/", "").upper() if mime.startswith("video/") else "Video"
    elif mime in {"application/octet-stream", "text/plain"}:
        score = 55
        label = "Media stream"

    # Prefer higher resolution hints in URL
    if any(token in lower_url for token in ("2160", "4k")):
        score += 12
    elif any(token in lower_url for token in ("1080", "fhd")):
        score += 10
    elif any(token in lower_url for token in ("720", "hd")):
        score += 6
    elif any(token in lower_url for token in ("360", "240", "low")):
        score -= 5

    # Prefer substantially sized files over tiny thumbnails/previews/bumpers
    if content_length >= 5 * 1024 * 1024:
        score += 14
    elif content_length >= 1 * 1024 * 1024:
        score += 8
    elif 0 < content_length < 150 * 1024 and not label.startswith("HLS"):
        score -= 25

    if any(token in lower_url for token in ("preview", "trailer", "sample", "thumb", "sprite", "poster", "logo", "intro", "bumper")):
        score -= 30

    return label, score


def extract_page_title(html: str) -> str:
    for pattern in (_OG_TITLE_RE, _TITLE_RE):
        match = pattern.search(html or "")
        if match:
            title = re.sub(r"\s+", " ", html_lib.unescape(match.group(1))).strip()
            if title and title.lower() not in {"watch", "video", "embed", "player"}:
                return title[:120]
    return ""


def _decode_base64_urls(text: str) -> list[str]:
    found: list[str] = []
    for match in _B64_CANDIDATE_RE.finditer(text or ""):
        token = match.group(1)
        if len(token) % 4 == 1:
            continue
        padded = token + "=" * (-len(token) % 4)
        for decoder in (base64.b64decode, base64.urlsafe_b64decode):
            try:
                raw = decoder(padded).decode("utf-8", errors="strict")
            except Exception:
                continue
            if raw.startswith(("http://", "https://")) and _MEDIA_EXT_RE.search(raw):
                found.append(raw)
                break
    return found


def extract_media_from_html(html: str, page_url: str) -> tuple[list[dict], list[str], str]:
    """Extract ranked media stream candidates, child embed iframes, and page title from HTML/JS."""
    blobs = [html or ""]
    blobs.extend(unpack_packer_scripts(html or ""))

    seen: dict[str, dict] = {}
    referer = sanitize_referer(page_url)

    def add_candidate(raw_url: str, hint_type: str = ""):
        normalized = _normalize_candidate_url(raw_url, page_url)
        if not normalized:
            return
        parsed = urlparse(normalized)
        if _SEGMENT_EXT_RE.search(parsed.path):
            return
        if not _MEDIA_EXT_RE.search(normalized) and not hint_type:
            return
        label, score = classify_media_candidate(normalized, hint_type)
        existing = seen.get(normalized)
        if existing is None or score > existing["score"]:
            seen[normalized] = {
                "url": normalized,
                "type": hint_type or ("application/vnd.apple.mpegurl" if ".m3u8" in normalized.lower() else "video/mp4"),
                "label": label,
                "score": score,
                "referer": referer,
                "origin": origin_of(referer),
            }

    for blob in blobs:
        for match in _VIDEO_SRC_RE.finditer(blob):
            add_candidate(match.group(1), "video/mp4")
        for match in _META_VIDEO_RE.finditer(blob):
            add_candidate(match.group(1), "video/mp4")
        for match in _QUOTED_MEDIA_RE.finditer(blob):
            add_candidate(match.group(1))
        for match in _CONFIG_FILE_RE.finditer(blob):
            candidate = match.group(1)
            if _MEDIA_EXT_RE.search(candidate) or any(tok in candidate.lower() for tok in ("m3u8", "master", "hls", "video", "stream")):
                add_candidate(candidate)
        for match in _URL_CANDIDATE_RE.finditer(blob):
            raw = match.group(0)
            if _MEDIA_EXT_RE.search(raw):
                add_candidate(raw)
        for decoded_url in _decode_base64_urls(blob):
            add_candidate(decoded_url)

    iframes: list[str] = []
    seen_iframes: set[str] = set()
    for blob in blobs:
        for match in _IFRAME_RE.finditer(blob):
            iframe_url = _normalize_candidate_url(match.group(1), page_url)
            if iframe_url and iframe_url != page_url and iframe_url not in seen_iframes:
                seen_iframes.add(iframe_url)
                iframes.append(iframe_url)

    ranked = sorted(seen.values(), key=lambda item: item["score"], reverse=True)
    return ranked, iframes[:5], extract_page_title(html or "")


def discover_static_candidates(
    url: str,
    proxy_requests: dict[str, str],
    cancel=None,
    max_depth: int = 2,
    timeout: tuple[int, int] = (10, 20),
) -> tuple[list[dict], str]:
    """Fetch page HTML + embedded iframes through public_proxy and extract media streams without a browser."""
    visited: set[str] = set()
    all_candidates: dict[str, dict] = {}
    best_title = ""

    session = requests.Session()
    session.trust_env = False
    session.proxies = proxy_requests
    session.headers.update({
        "User-Agent": DEFAULT_BROWSER_UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
    })

    def crawl(target_url: str, referer: str | None, depth: int):
        nonlocal best_title
        if cancel is not None and cancel.is_set():
            return
        if target_url in visited or depth > max_depth:
            return
        visited.add(target_url)
        headers = {"Referer": referer} if referer else {}
        try:
            response = session.get(target_url, headers=headers, timeout=timeout, allow_redirects=True, stream=True)
        except requests.RequestException:
            return
        with response:
            if not 200 <= response.status_code < 400:
                return
            final_url = response.url or target_url
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            content_length = parse_content_length(response.headers.get("Content-Length"))

            # Check if URL directly serves media or disguised HLS manifest
            if content_type.startswith("video/") or content_type in {"application/vnd.apple.mpegurl", "application/x-mpegurl"}:
                label, score = classify_media_candidate(final_url, content_type, content_length)
                all_candidates[final_url] = {
                    "url": final_url,
                    "type": content_type,
                    "label": label,
                    "score": score + 10,
                    "referer": sanitize_referer(referer or target_url),
                    "origin": origin_of(referer or target_url),
                    "size": content_length,
                }
                return

            # Read up to 1.5 MB of HTML/JS text safely
            chunks = []
            read_bytes = 0
            for chunk in response.iter_content(chunk_size=65536):
                if cancel is not None and cancel.is_set():
                    return
                if not chunk:
                    continue
                chunks.append(chunk)
                read_bytes += len(chunk)
                if read_bytes >= 1_500_000:
                    break
            raw_body = b"".join(chunks)

            if looks_like_hls_body(raw_body):
                label, score = classify_media_candidate(final_url, "application/vnd.apple.mpegurl", len(raw_body))
                all_candidates[final_url] = {
                    "url": final_url,
                    "type": "application/vnd.apple.mpegurl",
                    "label": label,
                    "score": score + 15,
                    "referer": sanitize_referer(referer or target_url),
                    "origin": origin_of(referer or target_url),
                    "size": len(raw_body),
                }
                return

            if "html" not in content_type and "javascript" not in content_type and "text/" not in content_type and content_type:
                return

            text = raw_body.decode("utf-8", errors="replace")
            found, iframes, title = extract_media_from_html(text, final_url)
            if title and not best_title:
                best_title = title
            for item in found:
                prev = all_candidates.get(item["url"])
                if prev is None or item["score"] > prev["score"]:
                    all_candidates[item["url"]] = item

            if depth < max_depth:
                for iframe_url in iframes:
                    if len(visited) >= 8:
                        break
                    crawl(iframe_url, final_url, depth + 1)

    try:
        crawl(url, None, 0)
    finally:
        session.close()

    ranked = sorted(all_candidates.values(), key=lambda item: item["score"], reverse=True)
    return ranked[:15], best_title
