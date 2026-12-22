"""Local AdBlock & Anti-Popunder rule engine shared across Safe Browser, Link Umum downloader, and Chrome Extension export."""

from __future__ import annotations

import io
import json
import re
import threading
import time
import zipfile
from pathlib import Path
from urllib.parse import urlparse

import requests

from removebg.config import ROOT
from removebg.infrastructure.public_network import public_proxy

ADBLOCK_DIR = ROOT / "data" / "adblock"
CONFIG_PATH = ADBLOCK_DIR / "config.json"
LISTS_DIR = ADBLOCK_DIR / "lists"
EXTENSION_DIR = ROOT / "extensions" / "mytools-adblock"

# Curated built-in ad, popunder, video-ad, tracker, push-spam, and redirect networks (works 100% offline).
BUILTIN_AD_DOMAINS: frozenset[str] = frozenset({
    # Major display & video ad networks
    "doubleclick.net",
    "googlesyndication.com",
    "googleadservices.com",
    "googletagmanager.com",
    "google-analytics.com",
    "googletagservices.com",
    "adservice.google.com",
    "pagead2.googlesyndication.com",
    "imasdk.googleapis.com",
    "adnxs.com",
    "rubiconproject.com",
    "pubmatic.com",
    "openx.net",
    "criteo.com",
    "criteo.net",
    "casalemedia.com",
    "smartadserver.com",
    "zedo.com",
    "undertone.com",
    "yieldmo.com",
    "tapad.com",
    "taboola.com",
    "outbrain.com",
    "mgid.com",
    "adskeeper.com",
    "adskeeper.co.uk",
    "revcontent.com",
    "pubfuture.com",
    "bidgear.com",
    "a-ads.com",
    "bidvertiser.com",
    "medianet.com",
    "media.net",
    "amazon-adsystem.com",
    "moatads.com",
    "adsafeprotected.com",
    "doubleverify.com",
    "spotxchange.com",
    "springserve.com",
    "brid.tv",
    "vidazoo.com",
    "connatix.com",
    "teads.tv",
    "sharethrough.com",
    "33across.com",
    "triplelift.com",
    "indexww.com",
    "lijit.com",
    "sovrn.com",
    # Popunder, interstitial & video-embed ad networks
    "popads.net",
    "popcash.net",
    "propellerads.com",
    "propellerclick.com",
    "monetag.com",
    "exoclick.com",
    "exosrv.com",
    "realsrv.com",
    "magsrv.com",
    "pemsrv.com",
    "optimizesrv.com",
    "twinrdsrv.com",
    "juicyads.com",
    "adsterra.com",
    "highperformanceformat.com",
    "topcreativeformat.com",
    "profitablegatecpm.com",
    "profitabledisplaynetwork.com",
    "profitablecpmrate.com",
    "effectivegatecpm.com",
    "hilltopads.net",
    "hilltopads.com",
    "clickadu.com",
    "onclicka.com",
    "onclickperformance.com",
    "onclickalgo.com",
    "admaven.com",
    "ad-maven.com",
    "acscdn.com",
    "alwingulla.com",
    "tsyndicate.com",
    "trafficjunky.com",
    "trafficjunky.net",
    "trafficstars.com",
    "trafficfactory.biz",
    "adspyglass.com",
    "plugrush.com",
    "adsco.re",
    "cpx.to",
    "clksite.com",
    "wpadmngr.com",
    "xlirdr.com",
    "rmhfrtnd.com",
    "mnaspm.com",
    "dtscout.com",
    "acint.net",
    "samletfalco.com",
    "betterbannerscloud.com",
    "trackwilltrk.com",
    "mybestmv.com",
    "tubecup.net",
    "metricswpsh.com",
    "baggycurrent.com",
    "pleasingstudio.com",
    "u-tk.com",
    "al5sm.com",
    "tzegilo.com",
    "izcle.com",
    "onclicksuper.com",
    "toponclick.com",
    "superonclick.com",
    "popunderjs.com",
    "popmyads.com",
    "in-page-push.com",
    "stripchat.com",
    "chaturbate.com",
    "bongacams.com",
    "livejasmin.com",
    "camsoda.com",
    "jerkmate.com",
    "ero-advertising.com",
    "adxpansion.com",
    "adnium.com",
    "exdynsrv.com",
    "syndication.exdynsrv.com",
    "go.onclasrv.com",
    "onclasrv.com",
    "deloplen.com",
    "dolohen.com",
    "o333o.com",
    "rtmark.net",
    "pushame.com",
    "propu.sh",
    "gloyah.net",
    "glizauvo.net",
    "phicdn.net",
    "a.adtng.com",
    "adtng.com",
    "bcloudhost.com",
    "whos.amung.us",
    # Trackers, push-notification spam & fingerprinters
    "mc.yandex.ru",
    "connect.facebook.net",
    "histats.com",
    "statcounter.com",
    "amung.us",
    "pushwelcome.com",
    "push-sdk.com",
    "notifpush.com",
    "izooto.com",
    "onesignal.com",
    "quantserve.com",
    "scorecardresearch.com",
    "hotjar.com",
    "clarity.ms",
    "openfpcdn.io",
    "cloudflareinsights.com",
    "newrelic.com",
    "nr-data.net",
    "sentry.io",
    "mixpanel.com",
    "amplitude.com",
    "segment.io",
    "fullstory.com",
    "crazyegg.com",
    "mouseflow.com",
    "luckyorange.com",
})

# Rotating popunder/ad networks often use random hex subdomains + random hex domains (e.g. 738f74658a.c101f81619.com)
RANDOM_HEX_AD_DOMAIN = re.compile(r"^[0-9a-f]{8,}\.[0-9a-f]{8,}\.[a-z]{2,6}$", re.IGNORECASE)

# SmartLink & popunder redirect URL signatures (e.g. u-tk.com/smart.php?link=...&var=...&ymid=...)
SMARTLINK_URL_RE = re.compile(
    r"(?:/(?:smart|afu|pop|popunder|jump|clicktrack)\.php\?|(?:[?&](?:ymid=[0-9a-f-]{16,}|zoneid=\d+&|var_3=\d+_[A-Z]{2}_|clickid=[0-9a-f-]{12,})))",
    re.IGNORECASE,
)

# Essential platforms & shortlinks that community blocklists must NEVER block
PROTECTED_NEVER_BLOCK_DOMAINS: frozenset[str] = frozenset({
    "t.co",
    "x.com",
    "twitter.com",
    "twimg.com",
    "bit.ly",
    "tinyurl.com",
    "s.id",
    "t.me",
    "youtube.com",
    "youtu.be",
    "tiktok.com",
    "instagram.com",
    "google.com",
    "gstatic.com",
    "googleapis.com",
    "github.com",
    "githubusercontent.com",
    "cdnjs.cloudflare.com",
    "jsdelivr.net",
    "unpkg.com",
    "whatsapp.com",
    "telegram.org",
    "discord.com",
    "reddit.com",
    "vimeo.com",
})

# Affiliate redirector domains frequently abused for forced popunder/same-tab hijacks on video sites
AFFILIATE_HIJACK_DOMAINS: frozenset[str] = frozenset({
    "s.shopee.co.id",
    "shope.ee",
    "shp.ee",
    "tracking.shopee.co.id",
    "c.lazada.co.id",
    "s.lazada.co.id",
    "tokopedia.link",
    "invol.co",
    "invle.co",
    "goeco.mobi",
    "ec.shopee.co.id",
})

AFFILIATE_HIJACK_URL_RE = re.compile(
    r"(?:shopee\.co\.id/universal-link|shopee\.co\.id/opaanlp|[?&](?:uls_trackid=|mmp_pid=|gads_t_sig=|aff_short_key=|utm_medium=affiliates))",
    re.IGNORECASE,
)

# Third-party root 24-32 char hex script loaders (e.g. /f2d463b630a7367cbf10ddc14162acf9.js)
HEX_SCRIPT_PATH_RE = re.compile(r"^/[0-9a-f]{24,64}\.js$", re.IGNORECASE)

AD_PATH_PATTERNS = re.compile(
    r"(?:^|/)(?:popunder|pop-?ads?|vast(?:\.xml)?|vpaid|preroll|midroll|adserver|pagead|advert(?:ising)?|banners?|interstitial|clicktrack|outstream)(?:/|\.|$|\?)",
    re.IGNORECASE,
)

DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")

COMMUNITY_SOURCES = {
    "peter_lowe": {
        "name": "Peter Lowe's Ad & Tracking List",
        "description": "Daftar domain iklan & tracker terkurasi dengan false-positive sangat rendah.",
        "url": "https://pgl.yoyo.org/adservers/serverlist.php?hostformat=hosts&showintro=0&mimetype=plaintext",
    },
    "adaway": {
        "name": "AdAway Official Ad Hosts",
        "description": "Daftar host iklan mobile & web populer yang ringan dan bersih.",
        "url": "https://adaway.org/hosts.txt",
    },
    "oisd_small": {
        "name": "OISD Small (Ads, Popups & Trackers)",
        "description": "Filter modern berfokus pada iklan, pop-up, dan pelacak tanpa merusak situs umum.",
        "url": "https://small.oisd.nl/domainswild2",
    },
    "stevenblack": {
        "name": "StevenBlack Adware + Malware",
        "description": "Perlindungan luas puluhan ribu domain adware, popunder, dan malvertising.",
        "url": "https://raw.githubusercontent.com/StevenBlack/hosts/master/hosts",
    },
}

DEFAULT_SETTINGS = {
    "enabled": True,
    "block_ads": True,
    "block_popups": True,
    "block_overlays": True,
    "block_hex_domains": True,
    "auto_sync": True,
    "auto_sync_interval_days": 7,
    "last_auto_sync_at": None,
    "last_auto_sync_ts": 0.0,
    "custom_block": [],
    "whitelist": [],
    "sources": {},
    "stats": {
        "total_blocked_ads": 0,
        "total_blocked_popups": 0,
        "total_sessions": 0,
    },
}


def normalize_domain(value: str) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return ""
    if "://" in text:
        text = urlparse(text).hostname or ""
    else:
        text = text.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].split(":", 1)[0]
    text = text.strip().strip(".")
    if text.startswith("*."):
        text = text[2:]
    if text.startswith("www.") and text.count(".") >= 2:
        text = text[4:]
    if not DOMAIN_RE.match(text):
        return ""
    if text in {"localhost", "localhost.localdomain"} or text.endswith((".localhost", ".local")):
        return ""
    return text


def base_domain(hostname: str) -> str:
    host = (hostname or "").lower().strip(".")
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    if parts[-1] in {"uk", "id", "au", "jp", "br", "tr", "in"} and parts[-2] in {"co", "com", "or", "ac", "go", "net"} and len(parts) >= 3:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def domain_in_set(hostname: str, domain_set: frozenset[str] | set[str]) -> bool:
    if not hostname or not domain_set:
        return False
    host = hostname.lower().strip(".")
    if host in domain_set:
        return True
    idx = host.find(".")
    while idx != -1:
        suffix = host[idx + 1:]
        if suffix in domain_set:
            return True
        idx = host.find(".", idx + 1)
    return False


def parse_blocklist_text(text: str) -> set[str]:
    """Parse hosts, plain domain lists, wildcard lists, and Adblock Plus ||domain^ lines."""
    domains: set[str] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", "!", "//", "[", "@@")):
            continue
        # Strip inline comment
        if "#" in line:
            line = line.split("#", 1)[0].strip()
        if not line:
            continue
        # Adblock Plus format: ||example.com^ or ||example.com^$third-party
        if line.startswith("||"):
            token = line[2:].split("^", 1)[0].split("$", 1)[0].split("/", 1)[0].strip()
            dom = normalize_domain(token)
            if dom:
                domains.add(dom)
            continue
        # Hosts format: 0.0.0.0 example.com or 127.0.0.1 example.com
        parts = line.split()
        if len(parts) >= 2 and parts[0] in {"0.0.0.0", "127.0.0.1", "::", "::1"}:
            for item in parts[1:]:
                dom = normalize_domain(item)
                if dom:
                    domains.add(dom)
            continue
        if len(parts) == 1:
            dom = normalize_domain(parts[0])
            if dom:
                domains.add(dom)
    return domains


class AdBlockEngine:
    def __init__(self, base_dir: Path | None = None):
        self._lock = threading.RLock()
        self._sync_lock = threading.Lock()
        self._base_dir = base_dir or ADBLOCK_DIR
        self._config_path = self._base_dir / "config.json"
        self._lists_dir = self._base_dir / "lists"
        self._config: dict = {}
        self._community_domains: frozenset[str] = frozenset()
        self._custom_block_set: frozenset[str] = frozenset()
        self._whitelist_set: frozenset[str] = frozenset()
        self._loaded = False
        self._auto_sync_timer: threading.Timer | None = None

    def _ensure_loaded(self):
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            self._config = self._read_config()
            self._rebuild_sets_locked()
            self._loaded = True

    def _read_config(self) -> dict:
        merged = json.loads(json.dumps(DEFAULT_SETTINGS))
        if self._config_path.is_file():
            try:
                saved = json.loads(self._config_path.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    for key in ("enabled", "block_ads", "block_popups", "block_overlays", "block_hex_domains", "auto_sync"):
                        if isinstance(saved.get(key), bool):
                            merged[key] = saved[key]
                    if isinstance(saved.get("auto_sync_interval_days"), int):
                        merged["auto_sync_interval_days"] = max(1, min(30, saved["auto_sync_interval_days"]))
                    if isinstance(saved.get("last_auto_sync_at"), str):
                        merged["last_auto_sync_at"] = saved["last_auto_sync_at"]
                    if isinstance(saved.get("last_auto_sync_ts"), (int, float)) and saved["last_auto_sync_ts"] >= 0:
                        merged["last_auto_sync_ts"] = float(saved["last_auto_sync_ts"])
                    if isinstance(saved.get("custom_block"), list):
                        merged["custom_block"] = sorted({d for item in saved["custom_block"] if (d := normalize_domain(item))})
                    if isinstance(saved.get("whitelist"), list):
                        merged["whitelist"] = sorted({d for item in saved["whitelist"] if (d := normalize_domain(item))})
                    if isinstance(saved.get("sources"), dict):
                        merged["sources"] = saved["sources"]
                    if isinstance(saved.get("stats"), dict):
                        for stat_key in ("total_blocked_ads", "total_blocked_popups", "total_sessions"):
                            val = saved["stats"].get(stat_key)
                            if isinstance(val, int) and val >= 0:
                                merged["stats"][stat_key] = val
            except Exception:
                pass
        return merged

    def _save_config_locked(self):
        self._base_dir.mkdir(parents=True, exist_ok=True)
        tmp = self._config_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._config, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self._config_path)

    def _rebuild_sets_locked(self):
        self._custom_block_set = frozenset(self._config.get("custom_block", []))
        self._whitelist_set = frozenset(self._config.get("whitelist", []))
        community: set[str] = set()
        if self._lists_dir.is_dir():
            for path in self._lists_dir.glob("*.txt"):
                try:
                    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                        dom = line.strip()
                        if dom:
                            community.add(dom)
                except OSError:
                    continue
        self._community_domains = frozenset(community)

    def get_public_config(self) -> dict:
        self._ensure_loaded()
        with self._lock:
            sources_info = []
            saved_sources = self._config.get("sources") or {}
            for key, meta in COMMUNITY_SOURCES.items():
                saved = saved_sources.get(key) or {}
                sources_info.append({
                    "id": key,
                    "name": meta["name"],
                    "description": meta["description"],
                    "count": int(saved.get("count") or 0),
                    "updated_at": saved.get("updated_at"),
                })
            combined_count = len(BUILTIN_AD_DOMAINS | self._community_domains | self._custom_block_set)
            interval_days = int(self._config.get("auto_sync_interval_days") or 7)
            last_sync_ts = float(self._config.get("last_auto_sync_ts") or 0.0)
            auto_sync_due = bool(self._config.get("auto_sync", True)) and (
                last_sync_ts <= 0 or (time.time() - last_sync_ts) >= interval_days * 86400
            )
            return {
                "enabled": self._config["enabled"],
                "block_ads": self._config["block_ads"],
                "block_popups": self._config["block_popups"],
                "block_overlays": self._config["block_overlays"],
                "block_hex_domains": self._config["block_hex_domains"],
                "auto_sync": bool(self._config.get("auto_sync", True)),
                "auto_sync_interval_days": interval_days,
                "last_auto_sync_at": self._config.get("last_auto_sync_at"),
                "auto_sync_due": auto_sync_due,
                "custom_block": list(self._config["custom_block"]),
                "whitelist": list(self._config["whitelist"]),
                "builtin_count": len(BUILTIN_AD_DOMAINS),
                "community_count": len(self._community_domains),
                "total_active_domains": combined_count,
                "sources": sources_info,
                "stats": dict(self._config["stats"]),
                "extension_path": str(EXTENSION_DIR),
                "extension_ready": (EXTENSION_DIR / "manifest.json").is_file(),
            }

    def update_config(self, updates: dict) -> dict:
        self._ensure_loaded()
        if not isinstance(updates, dict):
            raise ValueError("Pengaturan AdBlock tidak valid.")
        with self._lock:
            for key in ("enabled", "block_ads", "block_popups", "block_overlays", "block_hex_domains", "auto_sync"):
                if key in updates:
                    self._config[key] = bool(updates[key])
            if "auto_sync_interval_days" in updates:
                try:
                    days = int(updates["auto_sync_interval_days"])
                except (TypeError, ValueError) as error:
                    raise ValueError("Interval auto-sync harus berupa angka hari (1–30).") from error
                self._config["auto_sync_interval_days"] = max(1, min(30, days))
            if "custom_block" in updates:
                if not isinstance(updates["custom_block"], list):
                    raise ValueError("Daftar custom_block harus berupa list domain.")
                cleaned = sorted({d for item in updates["custom_block"][:5000] if (d := normalize_domain(item))})
                self._config["custom_block"] = cleaned
            if "whitelist" in updates:
                if not isinstance(updates["whitelist"], list):
                    raise ValueError("Daftar whitelist harus berupa list domain.")
                cleaned = sorted({d for item in updates["whitelist"][:5000] if (d := normalize_domain(item))})
                self._config["whitelist"] = cleaned
            if "add_block" in updates:
                dom = normalize_domain(updates["add_block"])
                if not dom:
                    raise ValueError("Masukkan nama domain yang valid (contoh: iklan.example.com).")
                self._config["custom_block"] = sorted(set(self._config["custom_block"]) | {dom})
                self._config["whitelist"] = [d for d in self._config["whitelist"] if d != dom]
            if "remove_block" in updates:
                dom = normalize_domain(updates["remove_block"])
                self._config["custom_block"] = [d for d in self._config["custom_block"] if d != dom]
            if "add_whitelist" in updates:
                dom = normalize_domain(updates["add_whitelist"])
                if not dom:
                    raise ValueError("Masukkan nama domain whitelist yang valid.")
                self._config["whitelist"] = sorted(set(self._config["whitelist"]) | {dom})
                self._config["custom_block"] = [d for d in self._config["custom_block"] if d != dom]
            if "remove_whitelist" in updates:
                dom = normalize_domain(updates["remove_whitelist"])
                self._config["whitelist"] = [d for d in self._config["whitelist"] if d != dom]
            self._rebuild_sets_locked()
            self._save_config_locked()
        return self.get_public_config()

    def record_session_stats(self, blocked_ads: int = 0, blocked_popups: int = 0, new_session: bool = False):
        self._ensure_loaded()
        with self._lock:
            stats = self._config["stats"]
            if blocked_ads > 0:
                stats["total_blocked_ads"] = int(stats.get("total_blocked_ads", 0)) + int(blocked_ads)
            if blocked_popups > 0:
                stats["total_blocked_popups"] = int(stats.get("total_blocked_popups", 0)) + int(blocked_popups)
            if new_session:
                stats["total_sessions"] = int(stats.get("total_sessions", 0)) + 1
            try:
                self._save_config_locked()
            except OSError:
                pass

    def should_block_url(self, url: str, page_host: str = "") -> tuple[bool, str]:
        """Evaluate whether a request URL should be blocked and why."""
        self._ensure_loaded()
        parsed = urlparse(str(url or ""))
        host = (parsed.hostname or "").lower().strip(".")
        if not host:
            return False, ""

        with self._lock:
            if not self._config.get("enabled", True):
                return False, ""
            if page_host and domain_in_set(page_host, self._whitelist_set):
                return False, "whitelisted"
            if domain_in_set(host, self._whitelist_set):
                return False, "whitelisted"
            if domain_in_set(host, self._custom_block_set):
                return True, "custom_block"
            if not self._config.get("block_ads", True):
                return False, ""
            if self._config.get("block_hex_domains", True) and RANDOM_HEX_AD_DOMAIN.match(host):
                return True, "hex_ad_domain"
            if SMARTLINK_URL_RE.search(str(url or "")):
                return True, "smartlink_ad"
            if domain_in_set(host, BUILTIN_AD_DOMAINS):
                return True, "builtin_ad_domain"
            if host not in PROTECTED_NEVER_BLOCK_DOMAINS and domain_in_set(host, self._community_domains):
                return True, "community_list"

        page_base = base_domain(page_host) if page_host else ""
        req_base = base_domain(host)
        if page_base and req_base != page_base:
            if domain_in_set(host, AFFILIATE_HIJACK_DOMAINS) or AFFILIATE_HIJACK_URL_RE.search(str(url or "")):
                return True, "affiliate_hijack"
            if HEX_SCRIPT_PATH_RE.match(parsed.path or ""):
                return True, "hex_ad_script"
            if AD_PATH_PATTERNS.search(parsed.path or ""):
                return True, "ad_path_pattern"
        return False, ""

    def sync_community_lists(self, source_ids: list[str] | None = None, *, auto_export: bool = False) -> dict:
        """Download and cache community ad/popunder blocklists through public_proxy."""
        self._ensure_loaded()
        targets = [sid for sid in (source_ids or list(COMMUNITY_SOURCES.keys())) if sid in COMMUNITY_SOURCES]
        if not targets:
            raise ValueError("Pilih minimal satu daftar filter komunitas.")

        if not self._sync_lock.acquire(blocking=False):
            raise ValueError("Sinkronisasi daftar filter sedang berjalan. Tunggu beberapa saat.")
        try:
            self._lists_dir.mkdir(parents=True, exist_ok=True)
            synced = {}
            errors = {}
            with public_proxy() as proxy:
                session = requests.Session()
                session.trust_env = False
                session.proxies = proxy.requests
                session.headers.update({"User-Agent": "MyTools Local AdBlock List Sync"})
                try:
                    for sid in targets:
                        meta = COMMUNITY_SOURCES[sid]
                        try:
                            resp = session.get(meta["url"], timeout=(12, 30))
                            resp.raise_for_status()
                            domains = parse_blocklist_text(resp.text)
                            if not domains:
                                raise ValueError("Daftar kosong atau format tidak dikenali.")
                            out_file = self._lists_dir / f"{sid}.txt"
                            tmp_file = out_file.with_suffix(".tmp")
                            tmp_file.write_text("\n".join(sorted(domains)) + "\n", encoding="utf-8")
                            tmp_file.replace(out_file)
                            synced[sid] = {
                                "count": len(domains),
                                "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                            }
                        except Exception as error:
                            errors[sid] = str(error)
                finally:
                    session.close()

            if not synced and errors:
                first_err = next(iter(errors.values()))
                raise ValueError(f"Gagal memperbarui daftar filter komunitas: {first_err}")

            now_ts = time.time()
            now_str = time.strftime("%Y-%m-%d %H:%M:%S")
            with self._lock:
                self._config.setdefault("sources", {}).update(synced)
                self._config["last_auto_sync_ts"] = now_ts
                self._config["last_auto_sync_at"] = now_str
                self._rebuild_sets_locked()
                self._save_config_locked()

            extension_export = None
            if auto_export and (EXTENSION_DIR / "manifest.json").is_file():
                try:
                    extension_export = self.export_extension_rules()
                except Exception:
                    extension_export = None

            result = self.get_public_config()
            result["sync_errors"] = errors
            if extension_export:
                result["extension_export"] = extension_export
            return result
        finally:
            self._sync_lock.release()

    def is_auto_sync_due(self) -> bool:
        self._ensure_loaded()
        with self._lock:
            if not self._config.get("auto_sync", True):
                return False
            interval_days = max(1, int(self._config.get("auto_sync_interval_days") or 7))
            last_ts = float(self._config.get("last_auto_sync_ts") or 0.0)
            return last_ts <= 0 or (time.time() - last_ts) >= interval_days * 86400

    def run_auto_sync_if_due(self, *, auto_export: bool = True) -> bool:
        if not self.is_auto_sync_due():
            return False
        try:
            self.sync_community_lists(auto_export=auto_export)
            return True
        except Exception:
            return False

    def start_auto_sync_scheduler(self, initial_delay_seconds: float = 20.0, check_interval_seconds: float = 6 * 3600.0):
        """Start a lightweight background daemon scheduler that refreshes community lists when due."""
        def _tick():
            try:
                self.run_auto_sync_if_due(auto_export=True)
            finally:
                with self._lock:
                    timer = threading.Timer(check_interval_seconds, _tick)
                    timer.daemon = True
                    self._auto_sync_timer = timer
                    timer.start()

        with self._lock:
            if self._auto_sync_timer is not None:
                return
            timer = threading.Timer(initial_delay_seconds, _tick)
            timer.daemon = True
            self._auto_sync_timer = timer
            timer.start()

    def export_extension_rules(self, ext_dir: Path | None = None) -> dict:
        """Export current rules (built-in + popup/community + custom + whitelist) to the Chrome MV3 extension."""
        self._ensure_loaded()
        target_dir = ext_dir or EXTENSION_DIR
        rules_dir = target_dir / "rules"
        rules_dir.mkdir(parents=True, exist_ok=True)

        with self._lock:
            whitelist = sorted(self._whitelist_set)
            custom_block = sorted(self._custom_block_set)
            # Prioritize built-in + custom + hagezi_popup + peter_lowe up to 24,000 rules (under Chrome's 30k static limit)
            priority_domains: list[str] = []
            seen: set[str] = set()

            def add_many(items, allow_protected=False):
                for dom in items:
                    if not dom or dom in seen or domain_in_set(dom, self._whitelist_set):
                        continue
                    if not allow_protected and dom in PROTECTED_NEVER_BLOCK_DOMAINS:
                        continue
                    seen.add(dom)
                    priority_domains.append(dom)

            add_many(custom_block, allow_protected=True)
            add_many(sorted(BUILTIN_AD_DOMAINS))
            for sid in ("peter_lowe", "adaway", "oisd_small", "stevenblack"):
                path = self._lists_dir / f"{sid}.txt"
                if path.is_file():
                    try:
                        lines = [line.strip() for line in path.read_text(encoding="utf-8", errors="ignore").splitlines() if line.strip()]
                        add_many(lines)
                    except OSError:
                        pass
                if len(priority_domains) >= 24_000:
                    break
            priority_domains = priority_domains[:24_000]

        rules = []
        rule_id = 1
        # Allow rules (whitelist) get highest priority (priority=10)
        for dom in whitelist[:500]:
            rules.append({
                "id": rule_id,
                "priority": 10,
                "action": {"type": "allowAllRequests"},
                "condition": {
                    "urlFilter": f"||{dom}^",
                    "resourceTypes": ["main_frame", "sub_frame"],
                },
            })
            rule_id += 1

        # Compact RE2 regexFilter rules (strictly under Chrome's 2KB compiled regex memory limit)
        regex_rules = [
            {
                "id": rule_id,
                "priority": 3,
                "action": {"type": "block"},
                "condition": {
                    "regexFilter": "^https?://[0-9a-f]{8,}\\.[0-9a-f]{8,}\\.[a-z]{2,6}/",
                    "isUrlFilterCaseSensitive": False,
                    "resourceTypes": ["main_frame", "sub_frame", "script", "xmlhttprequest", "image", "ping", "other", "websocket"],
                },
            },
            {
                "id": rule_id + 1,
                "priority": 3,
                "action": {"type": "block"},
                "condition": {
                    "regexFilter": "^https?://[^/]+/(smart|afu|pop|popunder|clicktrack)\\.php\\?",
                    "isUrlFilterCaseSensitive": False,
                    "resourceTypes": ["main_frame", "sub_frame", "script", "xmlhttprequest", "other"],
                },
            },
            {
                "id": rule_id + 2,
                "priority": 2,
                "action": {"type": "block"},
                "condition": {
                    "regexFilter": "^https?://[^/]+/[0-9a-f]{12,}\\.js(\\?|$)",
                    "isUrlFilterCaseSensitive": False,
                    "domainType": "thirdParty",
                    "resourceTypes": ["script"],
                },
            },
            {
                "id": rule_id + 3,
                "priority": 2,
                "action": {"type": "block"},
                "condition": {
                    "regexFilter": "^https?://[^/]+/(vast|vpaid|preroll|midroll|popunder)(/|\\.|\\?|$)",
                    "isUrlFilterCaseSensitive": False,
                    "domainType": "thirdParty",
                    "resourceTypes": ["script", "xmlhttprequest", "sub_frame", "media", "other"],
                },
            },
        ]
        rules.extend(regex_rules)
        rule_id += len(regex_rules)

        # Ultra-fast urlFilter rules (0 regex memory) for SmartLink tracking params
        for param_token in ("&ymid=", "?ymid=", "&var_3=", "?var_3=", "&zoneid=", "?zoneid="):
            rules.append({
                "id": rule_id,
                "priority": 3,
                "action": {"type": "block"},
                "condition": {
                    "urlFilter": param_token,
                    "resourceTypes": ["main_frame", "sub_frame", "script", "xmlhttprequest", "other"],
                },
            })
            rule_id += 1

        # Block third-party forced affiliate redirects (Shopee/Lazada/Tokopedia/Involve) from unrelated video/ad sites
        # Normal shopping directly on Shopee/WhatsApp/Google/X stays 100% unaffected.
        affiliate_excluded = [
            "shopee.co.id", "lazada.co.id", "tokopedia.com",
            "x.com", "twitter.com", "t.co", "google.com", "whatsapp.com",
            "telegram.org", "127.0.0.1", "localhost",
        ]
        for aff_pattern in (
            "||shopee.co.id/universal-link",
            "||shopee.co.id/opaanlp",
            "uls_trackid=",
            "mmp_pid=",
            "gads_t_sig=",
            "aff_short_key=",
            "utm_medium=affiliates",
        ):
            rules.append({
                "id": rule_id,
                "priority": 4,
                "action": {"type": "block"},
                "condition": {
                    "urlFilter": aff_pattern,
                    "domainType": "thirdParty",
                    "excludedInitiatorDomains": affiliate_excluded,
                    "resourceTypes": ["main_frame", "sub_frame", "script", "xmlhttprequest", "other"],
                },
            })
            rule_id += 1
        for aff_dom in sorted(AFFILIATE_HIJACK_DOMAINS):
            rules.append({
                "id": rule_id,
                "priority": 4,
                "action": {"type": "block"},
                "condition": {
                    "urlFilter": f"||{aff_dom}^",
                    "domainType": "thirdParty",
                    "excludedInitiatorDomains": affiliate_excluded,
                    "resourceTypes": ["main_frame", "sub_frame", "script", "xmlhttprequest", "other"],
                },
            })
            rule_id += 1

        # Block rules for curated built-in & custom ad/popunder domains (include main_frame so popunder tabs fail fast)
        # General community domains only block subresources (never main_frame) so legitimate links/shortlinks never show "is blocked".
        subresource_types = [
            "script", "xmlhttprequest", "sub_frame", "image",
            "ping", "media", "other", "websocket",
        ]
        strict_ad_set = set(custom_block) | set(BUILTIN_AD_DOMAINS)
        for dom in priority_domains:
            rtypes = (["main_frame"] + subresource_types) if dom in strict_ad_set else subresource_types
            rules.append({
                "id": rule_id,
                "priority": 1,
                "action": {"type": "block"},
                "condition": {
                    "urlFilter": f"||{dom}^",
                    "resourceTypes": rtypes,
                },
            })
            rule_id += 1

        out_path = rules_dir / "ad-rules.json"
        tmp_path = out_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(rules, separators=(",", ":")), encoding="utf-8")
        tmp_path.replace(out_path)

        return {
            "rules_count": len(rules),
            "domains_exported": len(priority_domains),
            "whitelist_count": len(whitelist),
            "output_path": str(out_path),
            "extension_path": str(target_dir),
        }

    def build_extension_zip(self, ext_dir: Path | None = None) -> tuple[bytes, str]:
        """Package the MV3 extension (with latest exported rules) into an Android/Desktop-ready .zip."""
        target_dir = ext_dir or EXTENSION_DIR
        manifest_path = target_dir / "manifest.json"
        if not manifest_path.is_file():
            raise ValueError("Folder ekstensi MyTools AdBlock tidak ditemukan.")
        if ext_dir is None:
            self.export_extension_rules(target_dir)
        version = "2.5.0"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            version = str(manifest.get("version") or version)
        except Exception:
            pass

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for item in sorted(target_dir.rglob("*")):
                if not item.is_file() or item.suffix == ".tmp" or item.name.startswith("."):
                    continue
                rel = item.relative_to(target_dir).as_posix()
                zf.write(item, arcname=rel)
        return buf.getvalue(), f"mytools-adblock-mobile-v{version}.zip"

    def export_blocklist_text(self) -> str:
        """Export curated built-in + user custom domains in AdGuard/NextDNS-compatible text format."""
        self._ensure_loaded()
        with self._lock:
            domains = sorted((BUILTIN_AD_DOMAINS | AFFILIATE_HIJACK_DOMAINS | self._custom_block_set) - self._whitelist_set)
        header = [
            "! Title: MyTools AdBlock Custom & Popunder List",
            f"! Updated: {time.strftime('%Y-%m-%d %H:%M:%S')}",
            f"! Domains: {len(domains)}",
            "!",
        ]
        return "\n".join(header + [f"||{d}^" for d in domains]) + "\n"


adblock_engine = AdBlockEngine()
