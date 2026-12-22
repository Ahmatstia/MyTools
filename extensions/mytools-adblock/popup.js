/* MyTools AdBlock — Popup UI Controller */

let currentData = null;

async function refreshPopup() {
  const res = await chrome.runtime.sendMessage({ type: "GET_POPUP_DATA" });
  if (!res || !res.ok) return;
  currentData = res;

  const { state, host, tabBlocked, isWhitelisted, tabUrl } = res;
  document.getElementById("host-label").textContent = host || "Halaman browser lokal";
  document.getElementById("tab-count").textContent = String(tabBlocked || 0);
  document.getElementById("total-count").textContent = Number(state.totalBlocked || 0).toLocaleString("id-ID");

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
  dlBtn.disabled = !/^https?:/i.test(tabUrl || "");
}

async function sendUpdate(payload, reloadTab = false) {
  await chrome.runtime.sendMessage({ type: "UPDATE_SETTINGS", ...payload });
  await refreshPopup();
  if (reloadTab && currentData?.tabId >= 0) {
    chrome.tabs.reload(currentData.tabId).catch(() => {});
  }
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
  await sendUpdate({ addCustomBlock: val });
  input.value = "";
  msg.textContent = `Domain "${val}" ditambahkan ke daftar blokir.`;
  setTimeout(() => { msg.textContent = ""; }, 2600);
});

document.getElementById("btn-download-mytools").addEventListener("click", () => {
  const url = currentData?.tabUrl || "";
  if (!/^https?:/i.test(url)) return;
  const target = `http://127.0.0.1:7860/unduh-media/?url=${encodeURIComponent(url)}&platform=${encodeURIComponent("Link umum")}`;
  chrome.tabs.create({ url: target });
});

document.getElementById("btn-open-dashboard").addEventListener("click", () => {
  const url = currentData?.tabUrl || "";
  const query = /^https?:/i.test(url) ? `?url=${encodeURIComponent(url)}` : "";
  chrome.tabs.create({ url: `http://127.0.0.1:7860/adblock/${query}` });
});

refreshPopup().catch(() => {});
