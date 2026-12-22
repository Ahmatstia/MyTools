/* MyTools AdBlock V2.4 — Background Service Worker (Popup Terminator, Live Video Sniffer & 1-Click MyTools Bridge) */

const MYTOOLS_API = "http://127.0.0.1:7860";

const DEFAULT_STATE = {
  enabled: true,
  blockAds: true,
  blockPopups: true,
  blockOverlays: true,
  blockHexDomains: true,
  whitelist: [],
  customBlock: [],
  totalBlocked: 0,
};

const RANDOM_HEX_DOMAIN = /^[0-9a-f]{8,}\.[0-9a-f]{8,}\.[a-z]{2,6}$/i;
const POPUP_AD_PATTERNS = /(?:u-tk\.com|al5sm\.com|tzegilo\.com|izcle\.com|popads|popcash|propeller|monetag|exoclick|exosrv|realsrv|magsrv|juicyads|adsterra|hilltopads|clickadu|onclicka|onclicksuper|toponclick|superonclick|admaven|acscdn|tsyndicate|trafficjunky|trafficstars|adspyglass|plugrush|samletfalco|tubecup|baggycurrent|pleasingstudio|stripchat|chaturbate|bongacams|jerkmate|profitablegatecpm|highperformanceformat|topcreativeformat|doubleclick|googlesyndication)/i;
const SMARTLINK_URL_RE = /(?:\/(?:smart|afu|pop|popunder|jump|clicktrack)\.php\?|[?&](?:ymid=[0-9a-f-]{16,}|zoneid=\d+&|var_3=\d+_[A-Z]{2}_|clickid=[0-9a-f-]{12,}))/i;
const AFFILIATE_HIJACK_DOMAINS = new Set([
  "s.shopee.co.id", "shope.ee", "shp.ee", "tracking.shopee.co.id", "ec.shopee.co.id",
  "c.lazada.co.id", "s.lazada.co.id", "tokopedia.link", "invol.co", "invle.co", "goeco.mobi",
]);
const AFFILIATE_HIJACK_URL_RE = /(?:shopee\.co\.id\/(?:universal-link|opaanlp)|play\.google\.com\/store\/apps|[?&](?:uls_trackid=|mmp_pid=|gads_t_sig=|aff_short_key=|utm_medium=affiliates))/i;
const ANDROID_INTENT_SCHEME_RE = /^(?:intent|market|shopee|shopeeid|lazada|tokopedia|blibli):\/\//i;
const ECOMMERCE_HIJACK_BASES = new Set(["shopee.co.id", "lazada.co.id"]);
const AD_PATH_RE = /(?:^|\/)(?:popunder|pop-?ads?|clicktrack|interstitial|adserver|pagead|smart\.php|afu\.php)(?:\/|\.|$|\?)/i;

// Trusted link hubs & OAuth providers where legitimate new tabs/popups are expected
const TRUSTED_OPENER_BASES = new Set([
  "x.com", "twitter.com", "t.co", "google.com", "bing.com", "duckduckgo.com",
  "youtube.com", "youtu.be", "github.com", "gitlab.com", "reddit.com",
  "facebook.com", "instagram.com", "whatsapp.com", "telegram.org", "discord.com",
  "notion.so", "linkedin.com", "shopee.co.id", "tokopedia.com", "lazada.co.id", "stackoverflow.com",
  "chatgpt.com", "claude.ai", "gemini.google.com", "127.0.0.1", "localhost",
]);

const TRUSTED_AUTH_DESTS = new Set([
  "accounts.google.com", "appleid.apple.com", "login.microsoftonline.com",
  "github.com", "x.com", "twitter.com", "facebook.com",
  "127.0.0.1", "localhost",
]);

function normalizeDomain(raw) {
  let text = String(raw || "").trim().toLowerCase();
  if (!text) return "";
  try {
    if (text.includes("://")) text = new URL(text).hostname;
    else text = text.split("/")[0].split("?")[0].split(":")[0];
  } catch {
    return "";
  }
  text = text.replace(/^\*\./, "").replace(/^www\./, "").replace(/\.$/, "");
  return /^[a-z0-9-]+(?:\.[a-z0-9-]+)+$/.test(text) ? text : "";
}

function baseDomain(host) {
  const parts = (host || "").toLowerCase().replace(/\.$/, "").split(".");
  if (parts.length <= 2) return parts.join(".");
  const last = parts[parts.length - 1];
  const prev = parts[parts.length - 2];
  if (["id", "uk", "au", "jp", "br", "in"].includes(last) && ["co", "com", "or", "ac", "go", "net"].includes(prev)) {
    return parts.slice(-3).join(".");
  }
  return parts.slice(-2).join(".");
}

function domainMatchesList(host, list) {
  const h = (host || "").toLowerCase().replace(/\.$/, "");
  if (!h || !Array.isArray(list)) return false;
  return list.some((d) => h === d || h.endsWith("." + d));
}

function detectPlatformFromUrl(rawUrl) {
  try {
    const parsed = new URL(rawUrl || "");
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "Link umum";
    const host = parsed.hostname.toLowerCase().replace(/^www\./, "");
    if (host === "youtu.be" || host === "youtube.com" || host.endsWith(".youtube.com")) return "YouTube";
    if (host === "instagram.com" || host.endsWith(".instagram.com")) return "Instagram";
    if (host === "tiktok.com" || host.endsWith(".tiktok.com")) return "TikTok";
    if (host === "twitter.com" || host === "x.com" || host.endsWith(".twitter.com") || host.endsWith(".x.com")) return "Twitter/X";
    return "Link umum";
  } catch {
    return "Link umum";
  }
}

function formatBytesShort(bytes) {
  const n = Number(bytes || 0);
  if (!Number.isFinite(n) || n <= 0) return "";
  if (n >= 1024 * 1024 * 1024) return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  if (n >= 1024) return `${Math.round(n / 1024)} KB`;
  return `${Math.round(n)} B`;
}

async function fetchWithTimeout(url, options = {}, timeoutMs = 2200) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

async function checkMyToolsBackend() {
  try {
    const resp = await fetchWithTimeout(`${MYTOOLS_API}/api/health`, { cache: "no-store" }, 1600);
    if (!resp.ok) return { online: false, gpu: null };
    const data = await resp.json().catch(() => ({}));
    return { online: Boolean(data && data.ok), gpu: data?.gpu || null };
  } catch {
    return { online: false, gpu: null };
  }
}

async function getMyToolsSessionToken() {
  const resp = await fetchWithTimeout(`${MYTOOLS_API}/api/session-token`, { cache: "no-store" }, 2000);
  if (!resp.ok) throw new Error("Gagal mengambil token sesi MyTools.");
  const data = await resp.json();
  if (!data?.token) throw new Error("Token sesi MyTools tidak tersedia.");
  return data.token;
}

async function sendDownloadToMyTools({ url, platform, referer, name }) {
  try {
    const token = await getMyToolsSessionToken();
    const resolvedPlatform = platform || detectPlatformFromUrl(url);
    const payload = {
      kind: "download",
      url,
      platform: resolvedPlatform,
      quality: "Terbaik",
      name: (name || "").trim(),
      ...(resolvedPlatform === "Link umum" && referer ? { referer } : {}),
    };
    const form = new FormData();
    form.append("payload", JSON.stringify(payload));
    const resp = await fetchWithTimeout(
      `${MYTOOLS_API}/api/jobs`,
      {
        method: "POST",
        headers: { "X-MyTools-Token": token },
        body: form,
      },
      6000
    );
    const body = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      return { ok: false, offline: false, error: body.detail || `Server membalas HTTP ${resp.status}.` };
    }
    return {
      ok: true,
      jobId: body.id,
      openUrl: `${MYTOOLS_API}/unduh-media/?job=${encodeURIComponent(body.id)}`,
    };
  } catch (err) {
    const offline = err?.name === "AbortError" || /Failed to fetch|NetworkError/i.test(String(err?.message || err));
    return {
      ok: false,
      offline,
      error: offline ? "Server lokal MyTools belum aktif. Buka MyTools.exe terlebih dahulu." : String(err?.message || err),
    };
  }
}

async function syncRuleToMyTools(updates) {
  try {
    const token = await getMyToolsSessionToken();
    const resp = await fetchWithTimeout(
      `${MYTOOLS_API}/api/adblock/config`,
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-MyTools-Token": token,
        },
        body: JSON.stringify(updates),
      },
      2500
    );
    return resp.ok;
  } catch {
    return false;
  }
}

async function getTabVideos(tabId) {
  if (typeof tabId !== "number" || tabId < 0) return [];
  const key = "videos_" + tabId;
  const data = await chrome.storage.session.get({ [key]: [] });
  return Array.isArray(data[key]) ? data[key] : [];
}

async function recordTabVideo(tabId, candidate) {
  if (typeof tabId !== "number" || tabId < 0 || !candidate?.url) return;
  const key = "videos_" + tabId;
  const list = await getTabVideos(tabId);
  const idx = list.findIndex((item) => item.url === candidate.url);
  if (idx >= 0) {
    const prev = list[idx];
    list[idx] = {
      ...prev,
      ...candidate,
      score: Math.max(prev.score || 0, candidate.score || 0),
      size: Math.max(prev.size || 0, candidate.size || 0),
    };
  } else {
    list.push(candidate);
  }
  list.sort((a, b) => (b.score || 0) - (a.score || 0) || (b.size || 0) - (a.size || 0) || (b.at || 0) - (a.at || 0));
  await chrome.storage.session.set({ [key]: list.slice(0, 12) });
}

function parseContentSize(headers) {
  let contentRange = "";
  let contentLength = "";
  for (const h of headers || []) {
    const name = String(h.name || "").toLowerCase();
    if (name === "content-range") contentRange = String(h.value || "");
    else if (name === "content-length") contentLength = String(h.value || "");
  }
  const rangeMatch = /\/(\d+)\s*$/.exec(contentRange);
  if (rangeMatch) return Number(rangeMatch[1]) || 0;
  if (/^\d+$/.test(contentLength.trim())) return Number(contentLength.trim()) || 0;
  return 0;
}

function isMediaAdUrl(url, host) {
  if (!host || host === "127.0.0.1" || host === "localhost") return true;
  if (RANDOM_HEX_DOMAIN.test(host) || POPUP_AD_PATTERNS.test(host) || AFFILIATE_HIJACK_DOMAINS.has(host)) return true;
  if (SMARTLINK_URL_RE.test(url) || AD_PATH_RE.test(url)) return true;
  if (/(?:preroll|midroll|vast|vpaid|advideo|doubleclick|googlesyndication)/i.test(url)) return true;
  return false;
}

if (chrome.webRequest?.onHeadersReceived) {
  chrome.webRequest.onHeadersReceived.addListener(
    (details) => {
      try {
        if (details.tabId < 0 || details.statusCode < 200 || details.statusCode >= 300) return;
        const url = details.url || "";
        if (!/^https?:\/\//i.test(url)) return;
        const parsed = new URL(url);
        const host = parsed.hostname.toLowerCase();
        if (isMediaAdUrl(url, host)) return;

        const path = parsed.pathname.toLowerCase();
        if (/\.(?:ts|m4s|vtt|srt|mpd|jpg|jpeg|png|webp|gif|svg|css|js|woff2?|ico|json)$/.test(path)) return;

        let contentType = "";
        for (const h of details.responseHeaders || []) {
          if (String(h.name || "").toLowerCase() === "content-type") {
            contentType = String(h.value || "").split(";")[0].trim().toLowerCase();
            break;
          }
        }
        if (
          contentType === "text/html" ||
          contentType === "application/xhtml+xml" ||
          contentType.includes("javascript") ||
          contentType.startsWith("image/") ||
          contentType.startsWith("font/") ||
          contentType === "video/mp2t"
        ) {
          return;
        }

        const size = parseContentSize(details.responseHeaders);
        const isHls =
          path.endsWith(".m3u8") ||
          contentType === "application/vnd.apple.mpegurl" ||
          contentType === "application/x-mpegurl" ||
          contentType === "audio/mpegurl" ||
          contentType === "application/mpegurl";
        const isDirectVideo =
          !isHls &&
          (contentType.startsWith("video/") || /\.(?:mp4|webm|mov|m4v)$/.test(path));

        if (!isHls && !isDirectVideo) return;
        if (isDirectVideo && size > 0 && size < 80 * 1024) return;

        let label = "Video";
        let score = 72;
        if (isHls) {
          const isMaster = /master|index|playlist/i.test(path);
          label = isMaster ? "HLS Master (.m3u8)" : "HLS Stream (.m3u8)";
          score = isMaster ? 100 : 88;
        } else {
          const ext = path.endsWith(".webm") || contentType.includes("webm")
            ? "WebM"
            : path.endsWith(".mov") || contentType.includes("quicktime")
            ? "MOV"
            : "MP4";
          const sizeTxt = formatBytesShort(size);
          label = sizeTxt ? `${ext} · ${sizeTxt}` : ext;
          score = size >= 5 * 1024 * 1024 ? 95 : size >= 1024 * 1024 ? 86 : 74;
        }

        const referer = details.documentUrl || details.initiator || "";
        recordTabVideo(details.tabId, {
          url,
          host: host.replace(/^www\./, ""),
          type: isHls ? "application/vnd.apple.mpegurl" : contentType || "video/mp4",
          label,
          size,
          score,
          referer: /^https?:\/\//i.test(referer) ? referer : "",
          at: Date.now(),
        }).catch(() => {});
      } catch {}
    },
    { urls: ["http://*/*", "https://*/*"], types: ["media", "xmlhttprequest", "other", "object"] },
    ["responseHeaders"]
  );
}

async function getState() {
  const stored = await chrome.storage.local.get(DEFAULT_STATE);
  return { ...DEFAULT_STATE, ...stored };
}

async function getTabCount(tabId) {
  const key = "tab_" + tabId;
  const data = await chrome.storage.session.get({ [key]: 0 });
  return Number(data[key] || 0);
}

async function incrementBlocked(tabId, delta = 1) {
  const amount = Math.max(1, Number(delta) || 1);
  const state = await getState();
  const totalBlocked = (Number(state.totalBlocked) || 0) + amount;
  await chrome.storage.local.set({ totalBlocked });

  if (typeof tabId === "number" && tabId >= 0) {
    const key = "tab_" + tabId;
    const prev = await getTabCount(tabId);
    const next = prev + amount;
    await chrome.storage.session.set({ [key]: next });
    await updateBadge(tabId, next, state);
  }
}

async function updateBadge(tabId, count, stateOverride) {
  if (typeof tabId !== "number" || tabId < 0) return;
  try {
    const state = stateOverride || (await getState());
    const tab = await chrome.tabs.get(tabId).catch(() => null);
    const host = tab && tab.url && /^https?:/i.test(tab.url) ? new URL(tab.url).hostname.toLowerCase() : "";
    const paused = !state.enabled || (host && domainMatchesList(host, state.whitelist));

    if (paused) {
      await chrome.action.setBadgeText({ tabId, text: "OFF" });
      await chrome.action.setBadgeBackgroundColor({ tabId, color: "#64748b" });
      return;
    }
    const c = typeof count === "number" ? count : await getTabCount(tabId);
    const label = c > 999 ? "999+" : c > 0 ? String(c) : "";
    await chrome.action.setBadgeText({ tabId, text: label });
    await chrome.action.setBadgeBackgroundColor({ tabId, color: "#0d9488" });
  } catch {}
}

async function syncDnrRules() {
  const state = await getState();
  const enableStatic = Boolean(state.enabled && state.blockAds);
  try {
    await chrome.declarativeNetRequest.updateEnabledRulesets({
      enableRulesetIds: enableStatic ? ["mytools_ads"] : [],
      disableRulesetIds: enableStatic ? [] : ["mytools_ads"],
    });
  } catch {}

  const existing = await chrome.declarativeNetRequest.getDynamicRules();
  const removeRuleIds = existing.map((r) => r.id);
  const addRules = [];
  let nextId = 100000;

  if (state.enabled) {
    for (const dom of (state.whitelist || []).slice(0, 200)) {
      const clean = normalizeDomain(dom);
      if (!clean) continue;
      addRules.push({
        id: nextId++,
        priority: 10,
        action: { type: "allowAllRequests" },
        condition: {
          urlFilter: `||${clean}^`,
          resourceTypes: ["main_frame", "sub_frame"],
        },
      });
    }
    if (state.blockAds) {
      for (const dom of (state.customBlock || []).slice(0, 500)) {
        const clean = normalizeDomain(dom);
        if (!clean || domainMatchesList(clean, state.whitelist)) continue;
        addRules.push({
          id: nextId++,
          priority: 5,
          action: { type: "block" },
          condition: {
            urlFilter: `||${clean}^`,
            resourceTypes: ["main_frame", "script", "xmlhttprequest", "sub_frame", "image", "ping", "media", "other", "websocket"],
          },
        });
      }
    }
  }

  await chrome.declarativeNetRequest.updateDynamicRules({ removeRuleIds, addRules });
}

// Live network block counter from DeclarativeNetRequest rules
if (chrome.declarativeNetRequest?.onRuleMatchedDebug) {
  chrome.declarativeNetRequest.onRuleMatchedDebug.addListener((info) => {
    if (info?.rule?.rulesetId === "mytools_ads" || (info?.rule?.ruleId >= 100000 && info?.rule?.ruleId < 200000)) {
      const tabId = typeof info?.request?.tabId === "number" ? info.request.tabId : -1;
      incrementBlocked(tabId, 1).catch(() => {});
    }
  });
}

chrome.runtime.onInstalled.addListener(async () => {
  const cur = await chrome.storage.local.get(null);
  await chrome.storage.local.set({ ...DEFAULT_STATE, ...cur });
  await syncDnrRules();
});

chrome.runtime.onStartup.addListener(() => {
  syncDnrRules().catch(() => {});
});

// Track recent genuine visible link clicks & last good URL per tab (for same-tab hijack recovery)
const recentRealLinks = new Map(); // tabId -> { destHost, at }
const openerMap = new Map();       // spawnedTabId -> { openerId, createdAt }
const lastGoodTabUrl = new Map();  // tabId -> { url, host, base, at }
const restoreCooldown = new Map(); // tabId -> timestamp (avoid redirect loop)

function isAffiliateOrShopeeHijack(url, destHost, fromBase) {
  const destBase = baseDomain(destHost);
  if (!fromBase || fromBase === destBase || TRUSTED_OPENER_BASES.has(fromBase)) return false;
  if (AFFILIATE_HIJACK_DOMAINS.has(destHost) || AFFILIATE_HIJACK_URL_RE.test(url || "")) return true;
  if (ECOMMERCE_HIJACK_BASES.has(destBase)) return true;
  return false;
}

function wasGenuineUserLink(openerId, destHost) {
  const rec = recentRealLinks.get(openerId);
  if (!rec) return false;
  if (Date.now() - rec.at > 3000) {
    recentRealLinks.delete(openerId);
    return false;
  }
  if (!destHost) return true;
  return baseDomain(rec.destHost) === baseDomain(destHost);
}

async function refocusTab(tabId) {
  if (typeof tabId !== "number" || tabId < 0) return;
  try {
    const tab = await chrome.tabs.get(tabId);
    if (tab && tab.windowId != null) {
      await chrome.tabs.update(tabId, { active: true });
      await chrome.windows.update(tab.windowId, { focused: true });
    }
  } catch {}
}

async function evaluateAndKillPopupTab(tabId, url, openerId, title = "") {
  const state = await getState();
  if (!state.enabled || !state.blockPopups) return false;

  const openerTab = typeof openerId === "number" ? await chrome.tabs.get(openerId).catch(() => null) : null;
  const openerUrl = openerTab?.url || "";
  const openerHost = /^https?:/i.test(openerUrl) ? new URL(openerUrl).hostname.toLowerCase() : "";
  const openerBase = baseDomain(openerHost);

  // Never interfere if opener site is whitelisted or is MyTools local
  if (openerHost && (domainMatchesList(openerHost, state.whitelist) || openerHost === "127.0.0.1" || openerHost === "localhost")) {
    return false;
  }

  let destHost = "";
  let destPath = "";
  if (url && /^https?:/i.test(url)) {
    try {
      const parsed = new URL(url);
      destHost = parsed.hostname.toLowerCase();
      destPath = parsed.pathname || "";
    } catch {}
  }

  if (destHost && (domainMatchesList(destHost, state.whitelist) || TRUSTED_AUTH_DESTS.has(destHost))) {
    return false;
  }

  const destBase = baseDomain(destHost);
  const crossSite = Boolean(openerBase && destBase && openerBase !== destBase);

  // Rule A: Known ad/popunder domain, hex domain, SmartLink URL, Android intent/Shopee hijack, or custom blocked domain -> ALWAYS KILL
  const isKnownAdUrl =
    (url && ANDROID_INTENT_SCHEME_RE.test(url)) ||
    (url && SMARTLINK_URL_RE.test(url)) ||
    (destHost && state.blockHexDomains && RANDOM_HEX_DOMAIN.test(destHost)) ||
    (destHost && POPUP_AD_PATTERNS.test(destHost)) ||
    (destHost && domainMatchesList(destHost, state.customBlock)) ||
    (destHost && isAffiliateOrShopeeHijack(url, destHost, openerBase)) ||
    (crossSite && AD_PATH_RE.test(destPath));

  // Rule B: Unsolicited cross-site popup from non-link-hub site (e.g. serverhoss.com -> ANY unknown ad domain)
  const isRedirectTitle = /^(redirect|loading|adv|ad)\b/i.test((title || "").trim());
  const isTrustedHub = TRUSTED_OPENER_BASES.has(openerBase) || TRUSTED_OPENER_BASES.has(openerHost);
  const isUnsolicitedPopup =
    crossSite &&
    !isTrustedHub &&
    !wasGenuineUserLink(openerId, destHost);

  if (isKnownAdUrl || isUnsolicitedPopup || (crossSite && isRedirectTitle && !isTrustedHub)) {
    openerMap.delete(tabId);
    await chrome.tabs.remove(tabId).catch(() => {});
    await incrementBlocked(openerId, 1);
    await refocusTab(openerId);
    return true;
  }
  return false;
}

// 1. Catch popup targets BEFORE the tab even finishes opening
if (chrome.webNavigation?.onCreatedNavigationTarget) {
  chrome.webNavigation.onCreatedNavigationTarget.addListener(async (details) => {
    if (typeof details.tabId === "number" && typeof details.sourceTabId === "number") {
      openerMap.set(details.tabId, { openerId: details.sourceTabId, createdAt: Date.now() });
      setTimeout(() => openerMap.delete(details.tabId), 20000);
      await evaluateAndKillPopupTab(details.tabId, details.url || "", details.sourceTabId);
    }
  });
}

// 2. Catch brand-new popup WINDOWS (guarded for Android Chromium browsers without chrome.windows)
if (chrome.windows?.onCreated) {
  chrome.windows.onCreated.addListener(async (win) => {
    if (!win || win.type !== "popup" || typeof win.id !== "number") return;
    const state = await getState();
    if (!state.enabled || !state.blockPopups) return;

    try {
      const normalTabs = await chrome.tabs.query({ active: true, windowType: "normal" });
      const opener = normalTabs[0];
      const openerHost = opener?.url && /^https?:/i.test(opener.url) ? new URL(opener.url).hostname.toLowerCase() : "";
      const openerBase = baseDomain(openerHost);

      if (!openerHost || openerHost === "127.0.0.1" || openerHost === "localhost" || domainMatchesList(openerHost, state.whitelist)) {
        return;
      }

      const popupTabs = await chrome.tabs.query({ windowId: win.id });
      const popupUrl = popupTabs[0]?.pendingUrl || popupTabs[0]?.url || "";
      let popupHost = "";
      try {
        if (/^https?:/i.test(popupUrl)) popupHost = new URL(popupUrl).hostname.toLowerCase();
      } catch {}

      if (popupHost && (TRUSTED_AUTH_DESTS.has(popupHost) || baseDomain(popupHost) === openerBase || domainMatchesList(popupHost, state.whitelist))) {
        return;
      }

      const isKnownAd =
        (popupUrl && (SMARTLINK_URL_RE.test(popupUrl) || ANDROID_INTENT_SCHEME_RE.test(popupUrl))) ||
        (popupHost && (RANDOM_HEX_DOMAIN.test(popupHost) || POPUP_AD_PATTERNS.test(popupHost)));

      if (isKnownAd || !TRUSTED_OPENER_BASES.has(openerBase)) {
        await chrome.windows.remove(win.id).catch(() => {});
        if (opener?.id >= 0) {
          await incrementBlocked(opener.id, 1);
          await refocusTab(opener.id);
        }
      }
    } catch {}
  });
}

// 3. Catch tabs created via target=_blank or form submit
chrome.tabs.onCreated.addListener(async (tab) => {
  if (typeof tab.id === "number" && typeof tab.openerTabId === "number") {
    openerMap.set(tab.id, { openerId: tab.openerTabId, createdAt: Date.now() });
    setTimeout(() => openerMap.delete(tab.id), 20000);
    const initialUrl = tab.pendingUrl || tab.url || "";
    if (initialUrl && /^https?:/i.test(initialUrl)) {
      await evaluateAndKillPopupTab(tab.id, initialUrl, tab.openerTabId, tab.title || "");
    }
  }
});

// 4. Catch SAME-TAB forced redirects to Shopee/Lazada/SmartLink/Ad domains (e.g. location.href = 'https://s.shopee.co.id/...')
if (chrome.webNavigation?.onBeforeNavigate) {
  chrome.webNavigation.onBeforeNavigate.addListener(async (details) => {
    if (details.frameId !== 0 || typeof details.tabId !== "number") return;
    const url = details.url || "";
    const isIntent = ANDROID_INTENT_SCHEME_RE.test(url);
    if (!isIntent && !/^https?:/i.test(url)) return;

    const state = await getState();
    if (!state.enabled || !state.blockPopups) return;

    const prev = lastGoodTabUrl.get(details.tabId);
    if (!prev || !prev.base || TRUSTED_OPENER_BASES.has(prev.base) || domainMatchesList(prev.host, state.whitelist)) {
      return;
    }

    if (isIntent) {
      const lastRestore = restoreCooldown.get(details.tabId) || 0;
      if (Date.now() - lastRestore >= 1500) {
        restoreCooldown.set(details.tabId, Date.now());
        await incrementBlocked(details.tabId, 1);
        await chrome.tabs.update(details.tabId, { url: prev.url }).catch(() => {});
      }
      return;
    }

    let destHost = "";
    try { destHost = new URL(url).hostname.toLowerCase(); } catch { return; }
    if (!destHost || baseDomain(destHost) === prev.base || domainMatchesList(destHost, state.whitelist)) {
      return;
    }

    // Check if the current video/embed tab is being hijacked in-place to Shopee/Lazada/Affiliate/SmartLink/Ad
    const isHijack =
      isAffiliateOrShopeeHijack(url, destHost, prev.base) ||
      SMARTLINK_URL_RE.test(url) ||
      (state.blockHexDomains && RANDOM_HEX_DOMAIN.test(destHost)) ||
      POPUP_AD_PATTERNS.test(destHost);

    if (isHijack && !wasGenuineUserLink(details.tabId, destHost)) {
      const lastRestore = restoreCooldown.get(details.tabId) || 0;
      if (Date.now() - lastRestore < 1500) return;
      restoreCooldown.set(details.tabId, Date.now());
      await incrementBlocked(details.tabId, 1);
      // Immediately snap the tab right back to the video page
      await chrome.tabs.update(details.tabId, { url: prev.url }).catch(() => {});
    }
  });
}

// 5. Catch late-redirecting popup tabs & track last known good URL of each tab
chrome.tabs.onUpdated.addListener(async (tabId, changeInfo, tab) => {
  if (changeInfo.status === "loading" && changeInfo.url) {
    await chrome.storage.session.set({ ["tab_" + tabId]: 0, ["videos_" + tabId]: [] });
    updateBadge(tabId, 0);
  }

  const url = changeInfo.url || tab.pendingUrl || tab.url || "";
  const title = changeInfo.title || tab.title || "";

  const meta = openerMap.get(tabId);
  if (meta && url && /^https?:/i.test(url)) {
    const killed = await evaluateAndKillPopupTab(tabId, url, meta.openerId, title);
    if (killed) return;
  }

  // Record stable non-ad URL as lastGoodTabUrl so same-tab Shopee hijacks can be snapped back
  if (url && /^https?:/i.test(url) && !SMARTLINK_URL_RE.test(url)) {
    try {
      const host = new URL(url).hostname.toLowerCase();
      const base = baseDomain(host);
      const prev = lastGoodTabUrl.get(tabId);
      const isBadRedirect =
        (prev && isAffiliateOrShopeeHijack(url, host, prev.base)) ||
        RANDOM_HEX_DOMAIN.test(host) ||
        POPUP_AD_PATTERNS.test(host);

      if (isBadRedirect && prev && !wasGenuineUserLink(tabId, host)) {
        const state = await getState();
        if (state.enabled && state.blockPopups && !domainMatchesList(prev.host, state.whitelist)) {
          const lastRestore = restoreCooldown.get(tabId) || 0;
          if (Date.now() - lastRestore >= 1500) {
            restoreCooldown.set(tabId, Date.now());
            await incrementBlocked(tabId, 1);
            await chrome.tabs.update(tabId, { url: prev.url }).catch(() => {});
            return;
          }
        }
      } else if (!isBadRedirect && !AFFILIATE_HIJACK_DOMAINS.has(host)) {
        lastGoodTabUrl.set(tabId, { url, host, base, at: Date.now() });
      }
    } catch {}
  }
});

chrome.tabs.onRemoved.addListener((tabId) => {
  openerMap.delete(tabId);
  recentRealLinks.delete(tabId);
  lastGoodTabUrl.delete(tabId);
  restoreCooldown.delete(tabId);
  chrome.storage.session.remove(["tab_" + tabId, "videos_" + tabId]).catch(() => {});
});

chrome.tabs.onActivated.addListener(({ tabId }) => {
  updateBadge(tabId);
});

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  (async () => {
    if (!msg || typeof msg !== "object") {
      sendResponse({ ok: false });
      return;
    }

    if (msg.type === "USER_LINK_CLICK") {
      const tabId = sender.tab ? sender.tab.id : -1;
      if (tabId >= 0 && msg.href) {
        try {
          const destHost = new URL(msg.href).hostname.toLowerCase();
          recentRealLinks.set(tabId, { destHost, at: Date.now() });
        } catch {}
      }
      sendResponse({ ok: true });
      return;
    }

    if (msg.type === "BLOCKED_EVENT") {
      const tabId = sender.tab ? sender.tab.id : -1;
      await incrementBlocked(tabId, msg.count || 1);
      sendResponse({ ok: true });
      return;
    }

    if (msg.type === "DOM_VIDEO_DETECTED") {
      const tabId = sender.tab ? sender.tab.id : -1;
      const rawUrl = String(msg.url || "");
      if (tabId >= 0 && /^https?:\/\//i.test(rawUrl)) {
        try {
          const parsed = new URL(rawUrl);
          const host = parsed.hostname.toLowerCase();
          if (!isMediaAdUrl(rawUrl, host)) {
            const path = parsed.pathname.toLowerCase();
            const isHls = path.endsWith(".m3u8");
            await recordTabVideo(tabId, {
              url: rawUrl,
              host: host.replace(/^www\./, ""),
              type: isHls ? "application/vnd.apple.mpegurl" : "video/mp4",
              label: isHls ? "HLS (.m3u8)" : "Video DOM",
              size: 0,
              score: isHls ? 86 : 75,
              referer: /^https?:\/\//i.test(msg.referer || "") ? msg.referer : "",
              at: Date.now(),
            });
          }
        } catch {}
      }
      sendResponse({ ok: true });
      return;
    }

    if (msg.type === "DOWNLOAD_IN_MYTOOLS") {
      const result = await sendDownloadToMyTools({
        url: String(msg.url || ""),
        platform: msg.platform || undefined,
        referer: msg.referer || "",
        name: msg.name || "",
      });
      sendResponse(result);
      return;
    }

    if (msg.type === "GET_POPUP_DATA") {
      const [state, [activeTab], mytools] = await Promise.all([
        getState(),
        chrome.tabs.query({ active: true, currentWindow: true }),
        checkMyToolsBackend(),
      ]);
      const tabId = activeTab ? activeTab.id : -1;
      const tabUrl = activeTab && activeTab.url ? activeTab.url : "";
      const tabTitle = activeTab && activeTab.title ? activeTab.title : "";
      let host = "";
      try {
        if (/^https?:/i.test(tabUrl)) host = new URL(tabUrl).hostname.toLowerCase().replace(/^www\./, "");
      } catch {}
      const [tabBlocked, videos] = tabId >= 0
        ? await Promise.all([getTabCount(tabId), getTabVideos(tabId)])
        : [0, []];
      const isWhitelisted = host ? domainMatchesList(host, state.whitelist) : false;
      sendResponse({
        ok: true,
        state,
        tabId,
        tabUrl,
        tabTitle,
        host,
        detectedPlatform: detectPlatformFromUrl(tabUrl),
        tabBlocked,
        isWhitelisted,
        videos: videos.slice(0, 5),
        mytools,
      });
      return;
    }

    if (msg.type === "UPDATE_SETTINGS") {
      const cur = await getState();
      const next = { ...cur };
      const mytoolsSyncPayload = {};
      for (const k of ["enabled", "blockAds", "blockPopups", "blockOverlays", "blockHexDomains"]) {
        if (typeof msg.patch?.[k] === "boolean") next[k] = msg.patch[k];
      }
      if (msg.toggleWhitelistHost) {
        const clean = normalizeDomain(msg.toggleWhitelistHost);
        if (clean) {
          const exists = next.whitelist.includes(clean);
          next.whitelist = exists
            ? next.whitelist.filter((d) => d !== clean)
            : [...new Set([...next.whitelist, clean])].sort();
          mytoolsSyncPayload[exists ? "remove_whitelist" : "add_whitelist"] = clean;
        }
      }
      if (msg.addCustomBlock) {
        const clean = normalizeDomain(msg.addCustomBlock);
        if (clean) {
          next.customBlock = [...new Set([...next.customBlock, clean])].sort();
          next.whitelist = next.whitelist.filter((d) => d !== clean);
          mytoolsSyncPayload.add_block = clean;
        }
      }
      if (msg.removeCustomBlock) {
        const clean = normalizeDomain(msg.removeCustomBlock);
        next.customBlock = next.customBlock.filter((d) => d !== clean);
        if (clean) mytoolsSyncPayload.remove_block = clean;
      }
      await chrome.storage.local.set(next);
      await syncDnrRules();
      let syncedToMyTools = false;
      if (Object.keys(mytoolsSyncPayload).length > 0) {
        syncedToMyTools = await syncRuleToMyTools(mytoolsSyncPayload);
      }
      const [activeTab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (activeTab?.id >= 0) await updateBadge(activeTab.id, undefined, next);
      sendResponse({ ok: true, state: next, syncedToMyTools });
      return;
    }

    sendResponse({ ok: false });
  })();
  return true;
});
