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
    "enter the verification code",
    "resend code",
    "click allow to continue",
    "press allow to watch",
    "click allow to watch",
    "your device is infected",
    "virus detected",
    "update your browser to watch",
    "continue to video",
  ];

  const REAL_CAPTCHA_SELECTOR =
    'iframe[src*="challenges.cloudflare.com"], iframe[src*="turnstile"], iframe[src*="recaptcha"], iframe[src*="hcaptcha"], .cf-turnstile, .g-recaptcha, .h-captcha';

  let active = true;
  let blockOverlays = true;
  let pendingCount = 0;
  let flushTimer = null;
  let sweepScheduled = false;

  function queueBlocked(n = 1) {
    pendingCount += n;
    if (flushTimer) return;
    flushTimer = setTimeout(() => {
      const count = pendingCount;
      pendingCount = 0;
      flushTimer = null;
      if (count > 0) {
        chrome.runtime.sendMessage({ type: "BLOCKED_EVENT", count }).catch(() => {});
      }
    }, 300);
  }

  window.addEventListener("__mytools_adblock_blocked", () => {
    queueBlocked(1);
  });

  window.addEventListener("__mytools_real_link_click", (ev) => {
    const href = ev?.detail?.href;
    if (href) {
      chrome.runtime.sendMessage({ type: "USER_LINK_CLICK", href }).catch(() => {});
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

  function isScamAdOverlay(el, style, rect, vw, vh) {
    if (el.querySelector && el.querySelector(REAL_CAPTCHA_SELECTOR)) return false;
    const covers = rect.width >= vw * 0.65 && rect.height >= vh * 0.65;
    if (!covers) return false;

    const z = parseInt(style.zIndex || "0", 10);
    const text = (el.innerText || "").trim().toLowerCase();

    // 1. Transparent click-hijacking shield (empty text, covering screen)
    const transparent =
      style.opacity === "0" ||
      style.backgroundColor === "rgba(0, 0, 0, 0)" ||
      style.backgroundColor === "transparent";
    if (z >= 50 && transparent && !text) {
      if (el.querySelector && el.querySelector("video, iframe, img.thumbnail, .video-link, button, input")) return false;
      return true;
    }

    // 2. Opaque fake interstitial/vignette scam overlay injected on top of pages (e.g. Monetag fake "Confirm you're not a robot / Enter the verification code / Resend code")
    if (z >= 9999 && style.position === "fixed" && !(el.querySelector && el.querySelector("video"))) {
      if (SCAM_OVERLAY_PHRASES.some((phrase) => text.includes(phrase))) {
        return true;
      }
      // Fake "confirm you're not a robot" overlay without any genuine captcha widget on a video/embed page
      const hasPlayerBehind = Boolean(document.querySelector("video, #player, .video-link, #videq_iframe, .video-content"));
      if (hasPlayerBehind && text.includes("not a robot") && z >= 100000) {
        return true;
      }
    }

    // 3. Fullscreen fixed blank/ad iframe injected at max z-index
    if (el.tagName === "IFRAME" && style.position === "fixed" && z >= 999999) {
      const src = (el.getAttribute("src") || "").toLowerCase();
      if (!src || src === "about:blank" || /smart\.php|ymid=|zoneid=|exoclick|adsterra|u-tk\.com|samletfalco/.test(src)) {
        return true;
      }
    }

    return false;
  }

  function sweepAdOverlays() {
    sweepScheduled = false;
    if (!active || !blockOverlays) return;
    try {
      const vw = window.innerWidth || 1280;
      const vh = window.innerHeight || 720;
      let removed = 0;
      const nodes = document.querySelectorAll("div, a, section, span, iframe, aside");
      for (let i = 0; i < nodes.length && i < 800; i++) {
        const el = nodes[i];
        if (el.dataset && el.dataset.mytoolsSwept === "1") continue;
        const style = getComputedStyle(el);
        if (style.display === "none") continue;
        if (style.position !== "fixed" && style.position !== "absolute") continue;
        const rect = el.getBoundingClientRect();
        if (rect.width < 120 || rect.height < 120) continue;

        if (isScamAdOverlay(el, style, rect, vw, vh)) {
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

    if (!active) return;

    const startCleaning = () => {
      injectCosmeticCss();
      sweepAdOverlays();
      try {
        const obs = new MutationObserver(() => scheduleSweep());
        obs.observe(document.documentElement, { childList: true, subtree: true });
      } catch {}
    };

    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", startCleaning);
    } else {
      startCleaning();
    }

    setInterval(sweepAdOverlays, 1800);
  }

  init().catch(() => {});
})();
