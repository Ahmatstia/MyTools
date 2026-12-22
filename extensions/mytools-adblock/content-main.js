/* MyTools AdBlock V2.5 — MAIN World Anti-Popunder, Android App-Hijack (intent://), Touch & Click Shield */
(() => {
  if (window.__mytoolsAdblockMainInstalled) return;
  window.__mytoolsAdblockMainInstalled = true;

  let shieldActive = true;
  let blockPopups = true;

  const RANDOM_HEX_HOST = /^[0-9a-f]{8,}\.[0-9a-f]{8,}\.[a-z]{2,6}$/i;
  const SMARTLINK_RE = /(?:\/(?:smart|afu|pop|popunder|jump|clicktrack)\.php\?|[?&](?:ymid=[0-9a-f-]{16,}|zoneid=\d+&|var_3=\d+_[A-Z]{2}_|clickid=[0-9a-f-]{12,}))/i;
  const ANDROID_APP_HIJACK_RE = /^(?:intent|market|shopee|shopeeid|lazada|tokopedia|blibli|akulaku|bukalapak):\/\//i;
  const AFFILIATE_HIJACK_RE = /(?:^https?:\/\/(?:[a-z0-9-]+\.)?(?:s\.shopee\.co\.id|shope\.ee|shp\.ee|tracking\.shopee\.co\.id|c\.lazada\.co\.id|s\.lazada\.co\.id|tokopedia\.link|invol\.co|invle\.co|goeco\.mobi|play\.google\.com\/store\/apps)(?:\/|$|\?)|shopee\.co\.id\/(?:universal-link|opaanlp)|[?&](?:uls_trackid=|mmp_pid=|gads_t_sig=|aff_short_key=|utm_medium=affiliates))/i;
  const TRUSTED_LINK_HUBS = new Set(["x.com", "twitter.com", "google.com", "play.google.com", "shopee.co.id", "lazada.co.id", "tokopedia.com", "whatsapp.com", "telegram.org", "127.0.0.1", "localhost"]);

  function notifyBlocked(kind) {
    try {
      window.dispatchEvent(new CustomEvent("__mytools_adblock_blocked", { detail: { kind } }));
    } catch {}
  }

  function notifyRealLinkClick(href) {
    try {
      window.dispatchEvent(new CustomEvent("__mytools_real_link_click", { detail: { href } }));
    } catch {}
  }

  window.addEventListener("__mytools_adblock_config", (ev) => {
    const cfg = ev && ev.detail;
    if (!cfg) return;
    shieldActive = Boolean(cfg.active);
    blockPopups = Boolean(cfg.blockPopups);
  });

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

  function isSameSiteUrl(rawUrl) {
    if (!rawUrl || rawUrl === "about:blank") return false;
    try {
      const target = new URL(rawUrl, location.href);
      return baseDomain(target.hostname) === baseDomain(location.hostname);
    } catch {
      return false;
    }
  }

  function isSuspiciousAdUrl(rawUrl) {
    if (!rawUrl) return false;
    const s = String(rawUrl).trim();
    if (SMARTLINK_RE.test(s)) return true;
    const curBase = baseDomain(location.hostname);
    if (!TRUSTED_LINK_HUBS.has(curBase) && !TRUSTED_LINK_HUBS.has(location.hostname.toLowerCase())) {
      if (ANDROID_APP_HIJACK_RE.test(s)) return true;
      if (AFFILIATE_HIJACK_RE.test(s)) return true;
      try {
        const destBase = baseDomain(new URL(s, location.href).hostname);
        if ((destBase === "shopee.co.id" || destBase === "lazada.co.id") && curBase !== destBase) return true;
      } catch {}
    }
    try {
      const target = new URL(s, location.href);
      if (RANDOM_HEX_HOST.test(target.hostname)) return true;
    } catch {}
    return false;
  }

  function makeSafeOpen(origFn) {
    return function (url, target, features) {
      if (shieldActive && blockPopups) {
        const urlStr = String(url || "");
        if (!urlStr || urlStr === "about:blank" || isSuspiciousAdUrl(urlStr) || !isSameSiteUrl(urlStr)) {
          notifyBlocked("window_open");
          return null;
        }
      }
      return origFn.apply(this, arguments);
    };
  }

  // 1. Lock window.open on current window
  try {
    const origOpen = window.open;
    Object.defineProperty(window, "open", {
      configurable: true,
      writable: true,
      value: makeSafeOpen(origOpen),
    });
  } catch {}

  // 2. Defeat blank-iframe popunder bypass: iframe.contentWindow.open(...)
  try {
    const desc = Object.getOwnPropertyDescriptor(HTMLIFrameElement.prototype, "contentWindow");
    if (desc && typeof desc.get === "function") {
      Object.defineProperty(HTMLIFrameElement.prototype, "contentWindow", {
        configurable: true,
        get: function () {
          const win = desc.get.call(this);
          if (win && shieldActive && blockPopups) {
            try {
              if (!win.__mytoolsOpenPatched && typeof win.open === "function") {
                const subOrig = win.open;
                Object.defineProperty(win, "open", {
                  configurable: true,
                  writable: true,
                  value: makeSafeOpen(subOrig),
                });
                win.__mytoolsOpenPatched = true;
              }
            } catch {}
          }
          return win;
        },
      });
    }
  } catch {}

  // 3. Defeat hidden <form target="_blank" action="https://ad.com"> popunder bypass
  try {
    const origSubmit = HTMLFormElement.prototype.submit;
    HTMLFormElement.prototype.submit = function () {
      if (shieldActive && blockPopups) {
        const tgt = (this.getAttribute("target") || "").toLowerCase();
        const action = this.getAttribute("action") || "";
        if (isSuspiciousAdUrl(action) || (tgt === "_blank" && action && !isSameSiteUrl(action))) {
          notifyBlocked("form_popunder");
          return;
        }
      }
      return origSubmit.apply(this, arguments);
    };
    if (typeof HTMLFormElement.prototype.requestSubmit === "function") {
      const origReqSubmit = HTMLFormElement.prototype.requestSubmit;
      HTMLFormElement.prototype.requestSubmit = function () {
        if (shieldActive && blockPopups) {
          const tgt = (this.getAttribute("target") || "").toLowerCase();
          const action = this.getAttribute("action") || "";
          if (isSuspiciousAdUrl(action) || (tgt === "_blank" && action && !isSameSiteUrl(action))) {
            notifyBlocked("form_popunder");
            return;
          }
        }
        return origReqSubmit.apply(this, arguments);
      };
    }
  } catch {}

  // 4. Intercept programmatic HTMLElement.prototype.click on external _blank anchors
  try {
    const origClick = HTMLElement.prototype.click;
    HTMLElement.prototype.click = function () {
      if (shieldActive && blockPopups && this && this.tagName === "A") {
        const tgt = (this.getAttribute("target") || "").toLowerCase();
        const href = this.getAttribute("href") || "";
        if (isSuspiciousAdUrl(href) || (tgt === "_blank" && /^https?:/i.test(href) && !isSameSiteUrl(href))) {
          notifyBlocked("synthetic_anchor");
          return;
        }
      }
      return origClick.apply(this, arguments);
    };
  } catch {}

  // 5. Intercept dispatchEvent(new MouseEvent("click")) on external _blank anchors
  try {
    const origDispatch = EventTarget.prototype.dispatchEvent;
    EventTarget.prototype.dispatchEvent = function (ev) {
      if (shieldActive && blockPopups && ev && ev.type === "click" && this && this.tagName === "A") {
        const tgt = (this.getAttribute("target") || "").toLowerCase();
        const href = this.getAttribute("href") || "";
        if (isSuspiciousAdUrl(href) || (tgt === "_blank" && /^https?:/i.test(href) && !isSameSiteUrl(href))) {
          notifyBlocked("dispatch_anchor");
          return false;
        }
      }
      return origDispatch.apply(this, arguments);
    };
  } catch {}

  // 6. Capture-phase click guard: block invisible hijack anchors & SmartLink anchors, while recording genuine user link clicks
  function isHijackAnchor(a) {
    try {
      const style = getComputedStyle(a);
      if (style.opacity === "0") return true;
      const rect = a.getBoundingClientRect();
      const vw = window.innerWidth || 1280;
      const vh = window.innerHeight || 720;
      const huge = rect.width >= vw * 0.45 && rect.height >= vh * 0.45;
      const hasContent = Boolean((a.innerText || "").trim() || a.querySelector("img, svg, video"));
      if (huge && !hasContent) return true;
      if ((style.position === "fixed" || style.position === "absolute") && parseInt(style.zIndex || "0", 10) >= 100 && !hasContent) {
        return true;
      }
    } catch {}
    return false;
  }

  function handleClickCapture(ev) {
    if (!shieldActive || !blockPopups) return;
    const target = ev.target;
    const anchor = target && target.closest ? target.closest("a[href]") : null;
    if (!anchor) return;
    const rawAttr = anchor.getAttribute("href") || "";
    const href = anchor.href || rawAttr;
    if (ANDROID_APP_HIJACK_RE.test(rawAttr) || ANDROID_APP_HIJACK_RE.test(href)) {
      if (isSuspiciousAdUrl(rawAttr) || isSuspiciousAdUrl(href)) {
        ev.preventDefault();
        ev.stopImmediatePropagation();
        notifyBlocked("android_intent_hijack");
        return;
      }
    }
    if (!/^https?:/i.test(href)) return;

    const isBlank = (anchor.getAttribute("target") || "").toLowerCase() === "_blank";
    if (isSuspiciousAdUrl(href) || isHijackAnchor(anchor) || (!ev.isTrusted && isBlank && !isSameSiteUrl(href))) {
      ev.preventDefault();
      ev.stopImmediatePropagation();
      notifyBlocked("click_hijack");
      return;
    }

    // Legitimate visible link clicked by a real human -> inform background so strict popup guard allows it
    if (ev.isTrusted) {
      notifyRealLinkClick(href);
    }
  }

  window.addEventListener("click", handleClickCapture, true);
  window.addEventListener("auxclick", handleClickCapture, true);
  window.addEventListener("touchend", handleClickCapture, true);

  // 6b. Defeat direct location.assign / location.replace hijacks to Shopee/Android intent:// schemes
  try {
    const origAssign = Location.prototype.assign;
    Location.prototype.assign = function (url) {
      if (shieldActive && blockPopups && isSuspiciousAdUrl(url)) {
        notifyBlocked("location_hijack");
        return;
      }
      return origAssign.apply(this, arguments);
    };
    const origReplace = Location.prototype.replace;
    Location.prototype.replace = function (url) {
      if (shieldActive && blockPopups && isSuspiciousAdUrl(url)) {
        notifyBlocked("location_hijack");
        return;
      }
      return origReplace.apply(this, arguments);
    };
  } catch {}

  // 7. Expose closed shadow roots of injected ad widgets so cosmetic cleaner can inspect scam text
  try {
    const origAttachShadow = Element.prototype.attachShadow;
    if (typeof origAttachShadow === "function") {
      Element.prototype.attachShadow = function (init) {
        if (shieldActive && init && init.mode === "closed") {
          const tag = (this.tagName || "").toLowerCase();
          // Keep standard built-in/custom UI unaffected, only inspect generic div/span/aside ad hosts
          if (tag === "div" || tag === "span" || tag === "aside" || tag === "section") {
            try {
              this.setAttribute("data-mytools-shadow-host", "1");
              return origAttachShadow.call(this, { ...init, mode: "open" });
            } catch {}
          }
        }
        return origAttachShadow.apply(this, arguments);
      };
    }
  } catch {}

  // 8. Block notification permission spam
  try {
    if (typeof Notification !== "undefined") {
      const origReq = Notification.requestPermission;
      Notification.requestPermission = function () {
        if (shieldActive && blockPopups) {
          notifyBlocked("notification_spam");
          return Promise.resolve("denied");
        }
        return origReq ? origReq.apply(this, arguments) : Promise.resolve("denied");
      };
    }
  } catch {}
})();
