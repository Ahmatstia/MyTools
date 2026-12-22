/* MyTools AdBlock V2 — ISOLATED World Cosmetic Cleaner, Scam-Vignette Killer & User-Intent Bridge */
(() => {
  const CSS_RULES = `
    ins.adsbygoogle,
    [id^="div-gpt-ad"],
    [id*="google_ads_iframe"],
    iframe[src*="doubleclick.net"],
    iframe[src*="googlesyndication.com"],
    iframe[src*="exoclick.com"],
    iframe[src*="juicyads.com"],
    iframe[src*="adsterra"],
    iframe[src*="realsrv.com"],
    iframe[src*="magsrv.com"],
    iframe[src*="u-tk.com"],
    iframe[src*="samletfalco"],
    [class*="popunder" i],
    [id*="popunder" i],
    [id*="vignette" i],
    .ad-banner, .ads-banner, .ad-overlay, .video-ads {
      display: none !important;
      visibility: hidden !important;
      pointer-events: none !important;
    }
  `;

  const SCAM_OVERLAY_PHRASES = [
    "click allow",
    "press allow",
    "tap allow",
    "e-captcha",
    "if you are not a robot",
    "confirm you're not a robot",
    "enter the verification code",
    "verification code:",
    "resend code",
    "your device is infected",
    "virus detected",
    "update your browser",
    "enable notifications to",
    "subscribe to continue",
    "continue to video",
  ];

  const REAL_CAPTCHA_SELECTOR =
    'iframe[src*="challenges.cloudflare.com"], iframe[src*="turnstile"], iframe[src*="recaptcha"], iframe[src*="hcaptcha"], .cf-turnstile, .g-recaptcha, .h-captcha';

  let active = true;
  let blockOverlays = true;
  let pendingCount = 0;
  let flushTimer = null;
  let sweepScheduled = false;
  let sweepInterval = null;
  let domObserver = null;

  function isContextAlive() {
    try {
      return Boolean(typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.id);
    } catch {
      return false;
    }
  }

  function teardownOrphaned() {
    active = false;
    if (sweepInterval) {
      clearInterval(sweepInterval);
      sweepInterval = null;
    }
    if (domObserver) {
      try { domObserver.disconnect(); } catch {}
      domObserver = null;
    }
  }

  function safeSendMessage(payload) {
    if (!isContextAlive()) {
      teardownOrphaned();
      return;
    }
    try {
      const p = chrome.runtime.sendMessage(payload);
      if (p && typeof p.catch === "function") p.catch(() => {});
    } catch {
      teardownOrphaned();
    }
  }

  function queueBlocked(n = 1) {
    if (!isContextAlive()) {
      teardownOrphaned();
      return;
    }
    pendingCount += n;
    if (flushTimer) return;
    flushTimer = setTimeout(() => {
      const count = pendingCount;
      pendingCount = 0;
      flushTimer = null;
      if (count > 0) {
        safeSendMessage({ type: "BLOCKED_EVENT", count });
      }
    }, 300);
  }

  window.addEventListener("__mytools_adblock_blocked", () => {
    queueBlocked(1);
  });

  window.addEventListener("__mytools_real_link_click", (ev) => {
    const href = ev?.detail?.href;
    if (href) {
      safeSendMessage({ type: "USER_LINK_CLICK", href });
    }
  });

  function domainMatchesList(host, list) {
    const h = (host || "").toLowerCase().replace(/\.$/, "");
    if (!h || !Array.isArray(list)) return false;
    return list.some((d) => h === d || h.endsWith("." + d));
  }

  function injectCosmeticCss() {
    if (!active || !blockOverlays) return;
    if (document.getElementById("__mytools_ext_adblock_css")) return;
    const style = document.createElement("style");
    style.id = "__mytools_ext_adblock_css";
    style.textContent = CSS_RULES;
    (document.head || document.documentElement).appendChild(style);
  }

  function getElementText(el) {
    let text = (el.innerText || "").trim();
    if (!text && el.shadowRoot) {
      try { text = (el.shadowRoot.textContent || "").trim(); } catch {}
    }
    return text.toLowerCase();
  }

  function isScamAdOverlay(el, style, rect, vw, vh, hasPlayerBehind) {
    if (el.querySelector && el.querySelector(REAL_CAPTCHA_SELECTOR)) return false;
    if (el.shadowRoot && el.shadowRoot.querySelector && el.shadowRoot.querySelector(REAL_CAPTCHA_SELECTOR)) return false;

    const z = parseInt(style.zIndex || "0", 10);
    const text = getElementText(el);
    const covers = rect.width >= vw * 0.6 && rect.height >= vh * 0.6;
    const isMediumOrCard = rect.width >= 180 && rect.height >= 60;
    const hasVideoInside = Boolean(el.querySelector && el.querySelector("video"));

    // 1. Transparent click-hijacking shield (empty text, covering screen)
    const transparent =
      style.opacity === "0" ||
      style.backgroundColor === "rgba(0, 0, 0, 0)" ||
      style.backgroundColor === "transparent";
    if (covers && z >= 50 && transparent && !text) {
      if (el.querySelector && el.querySelector("video, iframe, img.thumbnail, .video-link, button, input")) return false;
      return true;
    }

    // 2. Floating / centered / corner scam & in-page-push popups (ANY card size, e.g. "Click Allow if you are not a robot / E-CAPTCHA")
    if (isMediumOrCard && !hasVideoInside && (z >= 100 || style.position === "fixed")) {
      if (SCAM_OVERLAY_PHRASES.some((phrase) => text.includes(phrase))) {
        return true;
      }
      if (hasPlayerBehind && text.includes("not a robot") && z >= 100) {
        return true;
      }
    }

    // 3. Max z-index floating or fullscreen ad vignette/push container injected directly onto body/html above a video player
    if (
      hasPlayerBehind &&
      !hasVideoInside &&
      style.position === "fixed" &&
      (el.parentElement === document.body || el.parentElement === document.documentElement) &&
      (
        z >= 2000000000 ||
        (z >= 999999 && (el.shadowRoot || el.getAttribute("data-mytools-shadow-host") === "1" || (rect.width < vw * 0.95 && rect.height < vh * 0.95)))
      )
    ) {
      if (!(el.querySelector && el.querySelector("video, #player, #videq_iframe, .video-link"))) {
        return true;
      }
    }

    // 4. Floating or fullscreen fixed ad iframe injected at high z-index (centered card, corner push, or fullscreen vignette)
    if (el.tagName === "IFRAME" && style.position === "fixed" && z >= 9999) {
      const src = (el.getAttribute("src") || "").toLowerCase();
      const isSameSite = Boolean(src.startsWith("/") || (location.hostname && src.includes(location.hostname.toLowerCase())));
      if (
        !src ||
        src === "about:blank" ||
        src.startsWith("blob:") ||
        src.startsWith("data:") ||
        /smart\.php|ymid=|zoneid=|exoclick|adsterra|u-tk\.com|samletfalco|pop|ads/.test(src) ||
        (hasPlayerBehind && !isSameSite && z >= 99999)
      ) {
        return true;
      }
    }

    return false;
  }

  // Listen for child scam-vignette iframes requesting self-removal from parent DOM
  window.addEventListener("message", (ev) => {
    if (!active || !blockOverlays || !ev.data || ev.data.__mytoolsKillFrame !== true) return;
    try {
      for (const frame of document.querySelectorAll("iframe")) {
        if (frame.contentWindow === ev.source) {
          frame.style.setProperty("display", "none", "important");
          frame.style.setProperty("pointer-events", "none", "important");
          try { frame.remove(); } catch {}
          queueBlocked(1);
          break;
        }
      }
    } catch {}
  });

  function checkIfInsideScamIframe() {
    if (window === window.top || !active || !blockOverlays) return false;
    try {
      if (document.querySelector(REAL_CAPTCHA_SELECTOR)) return false;
      if (document.querySelector("video")) return false;
      const bodyText = (document.body?.innerText || "").trim().toLowerCase();
      if (!bodyText || bodyText.length > 1500) return false;
      if (SCAM_OVERLAY_PHRASES.some((phrase) => bodyText.includes(phrase))) {
        document.documentElement.style.setProperty("display", "none", "important");
        try { window.parent.postMessage({ __mytoolsKillFrame: true }, "*"); } catch {}
        queueBlocked(1);
        return true;
      }
    } catch {}
    return false;
  }

  function sweepAdOverlays() {
    sweepScheduled = false;
    if (!active || !blockOverlays) return;
    if (checkIfInsideScamIframe()) return;
    try {
      const vw = window.innerWidth || 1280;
      const vh = window.innerHeight || 720;
      const hasPlayerBehind = Boolean(document.querySelector("video, #player, .video-link, #videq_iframe, .video-content"));
      let removed = 0;
      const seen = new Set();
      const candidates = [];
      for (const child of Array.from(document.documentElement?.children || [])) {
        if (child !== document.head && child !== document.body && !seen.has(child)) {
          seen.add(child);
          candidates.push(child);
        }
      }
      for (const child of Array.from(document.body?.children || [])) {
        if (!seen.has(child)) {
          seen.add(child);
          candidates.push(child);
        }
      }
      for (const node of document.querySelectorAll("div, a, section, span, iframe, aside, dialog")) {
        if (!seen.has(node)) {
          seen.add(node);
          candidates.push(node);
        }
        if (candidates.length >= 900) break;
      }

      for (const el of candidates) {
        if (el.dataset && el.dataset.mytoolsSwept === "1") continue;
        const style = getComputedStyle(el);
        if (style.display === "none") continue;
        if (style.position !== "fixed" && style.position !== "absolute") continue;
        const rect = el.getBoundingClientRect();
        if (rect.width < 120 || rect.height < 50) continue;

        if (isScamAdOverlay(el, style, rect, vw, vh, hasPlayerBehind)) {
          el.dataset.mytoolsSwept = "1";
          el.style.setProperty("pointer-events", "none", "important");
          el.style.setProperty("display", "none", "important");
          el.style.setProperty("visibility", "hidden", "important");
          removed++;
        }
      }
      if (removed > 0) queueBlocked(removed);
    } catch {}
  }

  function scheduleSweep() {
    if (sweepScheduled) return;
    sweepScheduled = true;
    setTimeout(sweepAdOverlays, 90);
  }

  async function init() {
    const host = (location.hostname || "").toLowerCase();
    if (host === "127.0.0.1" || host === "localhost") {
      active = false;
      window.dispatchEvent(new CustomEvent("__mytools_adblock_config", { detail: { active: false, blockPopups: false } }));
      return;
    }

    const stored = await chrome.storage.local.get({
      enabled: true,
      blockPopups: true,
      blockOverlays: true,
      whitelist: [],
    });

    const isWhitelisted = domainMatchesList(host, stored.whitelist);
    active = Boolean(stored.enabled && !isWhitelisted);
    blockOverlays = Boolean(stored.blockOverlays);

    window.dispatchEvent(
      new CustomEvent("__mytools_adblock_config", {
        detail: { active, blockPopups: Boolean(stored.blockPopups) },
      })
    );

    const reportedVideos = new Set();
    const scanDomVideos = () => {
      if (!isContextAlive()) return;
      try {
        for (const el of document.querySelectorAll("video, video source")) {
          const src = el.currentSrc || el.src || el.getAttribute("src") || "";
          if (!src || !/^https?:\/\//i.test(src) || reportedVideos.has(src)) continue;
          reportedVideos.add(src);
          safeSendMessage({
            type: "DOM_VIDEO_DETECTED",
            url: src,
            referer: location.href,
            title: document.title || "",
          });
        }
      } catch {}
    };

    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", scanDomVideos);
    } else {
      scanDomVideos();
    }
    setInterval(() => {
      if (!isContextAlive()) return;
      scanDomVideos();
    }, 3000);

    if (!active) return;

    const startCleaning = () => {
      injectCosmeticCss();
      sweepAdOverlays();
      try {
        domObserver = new MutationObserver(() => scheduleSweep());
        domObserver.observe(document.documentElement, { childList: true, subtree: true });
      } catch {}
    };

    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", startCleaning);
    } else {
      startCleaning();
    }

    sweepInterval = setInterval(() => {
      if (!isContextAlive()) {
        teardownOrphaned();
        return;
      }
      sweepAdOverlays();
    }, 1800);
  }

  init().catch(() => {});
})();
