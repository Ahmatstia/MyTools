/* MyTools AdBlock V2.4 — Popup UI Controller (Live Video Sniffer + 1-Click MyTools Bridge) */

const MYTOOLS_BASE = "http://127.0.0.1:7860";
let currentData = null;

function showDownloadStatus(text, isError = false, openUrl = "") {
  const box = document.getElementById("download-status");
  box.hidden = false;
  box.className = "download-status" + (isError ? " error" : "");
  box.innerHTML = "";
  const msgSpan = document.createElement("span");
  msgSpan.textContent = text;
  box.appendChild(msgSpan);
  if (openUrl) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "status-link";
    btn.textContent = "Lihat Progres";
    btn.addEventListener("click", () => chrome.tabs.create({ url: openUrl }));
    box.appendChild(btn);
  }
}

async function triggerDirectDownload({ url, platform, referer, name, buttonEl }) {
  if (!/^https?:/i.test(url || "")) return;
  const originalText = buttonEl ? buttonEl.textContent : "";
  if (buttonEl) {
    buttonEl.disabled = true;
    buttonEl.textContent = "Mengirim…";
  }
  try {
    const res = await chrome.runtime.sendMessage({
      type: "DOWNLOAD_IN_MYTOOLS",
      url,
      platform,
      referer,
      name,
    });
    if (res && res.ok) {
      if (buttonEl) buttonEl.textContent = "✓ Berjalan";
      showDownloadStatus("Unduhan dimulai di MyTools!", false, res.openUrl);
    } else if (res && res.offline) {
      if (buttonEl) {
        buttonEl.disabled = false;
        buttonEl.textContent = originalText;
      }
      showDownloadStatus("MyTools offline — jalankan MyTools.exe dulu.", true);
    } else {
      if (buttonEl) {
        buttonEl.disabled = false;
        buttonEl.textContent = originalText;
      }
      showDownloadStatus(res?.error || "Gagal memulai unduhan di MyTools.", true);
    }
  } catch (err) {
    if (buttonEl) {
      buttonEl.disabled = false;
      buttonEl.textContent = originalText;
    }
    showDownloadStatus("Gagal terhubung ke MyTools lokal.", true);
  }
}

function renderDetectedVideos(videos, tabUrl, tabTitle) {
  const section = document.getElementById("detected-section");
  const list = document.getElementById("video-list");
  const countEl = document.getElementById("detected-count");
  list.innerHTML = "";

  if (!Array.isArray(videos) || videos.length === 0) {
    section.hidden = true;
    return;
  }

  section.hidden = false;
  countEl.textContent = String(videos.length);

  for (const vid of videos.slice(0, 4)) {
    const row = document.createElement("div");
    row.className = "video-item";

    const meta = document.createElement("div");
    meta.className = "video-meta";
    const title = document.createElement("strong");
    title.textContent = vid.label || "Stream Video";
    const sub = document.createElement("span");
    sub.textContent = `${vid.host || ""} · ${vid.url}`;
    sub.title = vid.url;
    meta.appendChild(title);
    meta.appendChild(sub);

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn-video-dl";
    btn.textContent = "⬇ Unduh";
    btn.addEventListener("click", () => {
      triggerDirectDownload({
        url: vid.url,
        platform: "Link umum",
        referer: vid.referer || tabUrl || "",
        name: (tabTitle || "").slice(0, 80),
        buttonEl: btn,
      });
    });

    row.appendChild(meta);
    row.appendChild(btn);
    list.appendChild(row);
  }
}

async function refreshPopup() {
  const res = await chrome.runtime.sendMessage({ type: "GET_POPUP_DATA" });
  if (!res || !res.ok) return;
  currentData = res;

  const { state, host, tabBlocked, isWhitelisted, tabUrl, tabTitle, videos, mytools, detectedPlatform } = res;
  document.getElementById("host-label").textContent = host || "Halaman browser lokal";
  document.getElementById("tab-count").textContent = String(tabBlocked || 0);
  document.getElementById("total-count").textContent = Number(state.totalBlocked || 0).toLocaleString("id-ID");

  const pill = document.getElementById("backend-pill");
  const pillText = document.getElementById("backend-text");
  if (mytools?.online) {
    pill.className = "backend-pill online";
    pillText.textContent = "MyTools Aktif";
  } else {
    pill.className = "backend-pill offline";
    pillText.textContent = "MyTools Offline";
  }

  document.getElementById("toggle-enabled").checked = Boolean(state.enabled);
  document.getElementById("toggle-ads").checked = Boolean(state.blockAds);
  document.getElementById("toggle-popups").checked = Boolean(state.blockPopups);
  document.getElementById("toggle-overlays").checked = Boolean(state.blockOverlays);

  const powerBtn = document.getElementById("site-power-btn");
  const powerText = document.getElementById("power-text");
  const paused = !state.enabled || isWhitelisted;
  powerBtn.classList.toggle("paused", paused);
  powerBtn.disabled = !host;

  if (!state.enabled) {
    powerText.textContent = "AdBlock Dijeda Secara Global";
  } else if (!host) {
    powerText.textContent = "Halaman Internal Browser";
  } else if (isWhitelisted) {
    powerText.textContent = `Dijeda di ${host} (Klik untuk Aktifkan)`;
  } else {
    powerText.textContent = `Proteksi Aktif di ${host}`;
  }

  const dlBtn = document.getElementById("btn-download-mytools");
  const isHttp = /^https?:/i.test(tabUrl || "") && host !== "127.0.0.1" && host !== "localhost";
  dlBtn.disabled = !isHttp;
  dlBtn.textContent = isHttp
    ? `⬇ Unduh ${detectedPlatform || "Video"} Ini di MyTools (1-Klik)`
    : "⬇ Unduh Halaman Ini di MyTools";

  const blockCurBtn = document.getElementById("btn-block-current");
  if (isHttp && host) {
    blockCurBtn.hidden = false;
    blockCurBtn.textContent = `⛔ Blokir Domain "${host}" Permanen`;
  } else {
    blockCurBtn.hidden = true;
  }

  renderDetectedVideos(videos || [], tabUrl, tabTitle);
}

async function sendUpdate(payload, reloadTab = false) {
  const res = await chrome.runtime.sendMessage({ type: "UPDATE_SETTINGS", ...payload });
  await refreshPopup();
  if (reloadTab && currentData?.tabId >= 0) {
    chrome.tabs.reload(currentData.tabId).catch(() => {});
  }
  return res;
}

document.getElementById("toggle-enabled").addEventListener("change", (e) => {
  sendUpdate({ patch: { enabled: e.target.checked } }, true);
});
document.getElementById("toggle-ads").addEventListener("change", (e) => {
  sendUpdate({ patch: { blockAds: e.target.checked } });
});
document.getElementById("toggle-popups").addEventListener("change", (e) => {
  sendUpdate({ patch: { blockPopups: e.target.checked } });
});
document.getElementById("toggle-overlays").addEventListener("change", (e) => {
  sendUpdate({ patch: { blockOverlays: e.target.checked } });
});

document.getElementById("site-power-btn").addEventListener("click", () => {
  if (!currentData?.host) return;
  if (!currentData.state.enabled) {
    sendUpdate({ patch: { enabled: true } }, true);
  } else {
    sendUpdate({ toggleWhitelistHost: currentData.host }, true);
  }
});

document.getElementById("custom-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = document.getElementById("custom-input");
  const msg = document.getElementById("custom-msg");
  const val = input.value.trim();
  if (!val) return;
  const res = await sendUpdate({ addCustomBlock: val });
  input.value = "";
  const syncNote = res?.syncedToMyTools ? " & disinkronkan ke MyTools." : ".";
  msg.textContent = `Domain "${val}" diblokir${syncNote}`;
  setTimeout(() => { msg.textContent = ""; }, 3000);
});

document.getElementById("btn-block-current").addEventListener("click", async () => {
  if (!currentData?.host) return;
  const host = currentData.host;
  const msg = document.getElementById("custom-msg");
  const res = await sendUpdate({ addCustomBlock: host }, true);
  const syncNote = res?.syncedToMyTools ? " & disinkronkan ke MyTools." : ".";
  msg.textContent = `Domain "${host}" diblokir permanen${syncNote}`;
  setTimeout(() => { msg.textContent = ""; }, 3200);
});

document.getElementById("btn-download-mytools").addEventListener("click", (e) => {
  const url = currentData?.tabUrl || "";
  if (!/^https?:/i.test(url)) return;
  if (currentData?.mytools?.online) {
    triggerDirectDownload({
      url,
      platform: currentData?.detectedPlatform || "Link umum",
      referer: url,
      name: (currentData?.tabTitle || "").slice(0, 80),
      buttonEl: e.currentTarget,
    });
  } else {
    const plat = currentData?.detectedPlatform || "Link umum";
    const target = `${MYTOOLS_BASE}/unduh-media/?url=${encodeURIComponent(url)}&platform=${encodeURIComponent(plat)}`;
    chrome.tabs.create({ url: target });
  }
});

document.getElementById("btn-open-downloader").addEventListener("click", () => {
  const url = currentData?.tabUrl || "";
  const isHttp = /^https?:/i.test(url) && currentData?.host !== "127.0.0.1" && currentData?.host !== "localhost";
  const query = isHttp
    ? `?url=${encodeURIComponent(url)}&platform=${encodeURIComponent(currentData?.detectedPlatform || "Link umum")}`
    : "";
  chrome.tabs.create({ url: `${MYTOOLS_BASE}/unduh-media/${query}` });
});

document.getElementById("btn-open-dashboard").addEventListener("click", () => {
  const url = currentData?.tabUrl || "";
  const isHttp = /^https?:/i.test(url) && currentData?.host !== "127.0.0.1" && currentData?.host !== "localhost";
  const query = isHttp ? `?url=${encodeURIComponent(url)}` : "";
  chrome.tabs.create({ url: `${MYTOOLS_BASE}/adblock/${query}` });
});

refreshPopup().catch(() => {});
