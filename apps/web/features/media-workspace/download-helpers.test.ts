import test from "node:test";
import assert from "node:assert/strict";
import {
  detectPlatformFromUrl,
  extractHostLabel,
  formatBytes,
  formatCandidateLabel,
  parseBatchDownloadUrls,
} from "./download-helpers";

test("detectPlatformFromUrl identifies major platforms and arbitrary public embeds", () => {
  assert.equal(detectPlatformFromUrl("https://www.youtube.com/watch?v=dQw4w9WgXcQ"), "YouTube");
  assert.equal(detectPlatformFromUrl("https://youtu.be/dQw4w9WgXcQ"), "YouTube");
  assert.equal(detectPlatformFromUrl("https://www.instagram.com/reel/abc123/"), "Instagram");
  assert.equal(detectPlatformFromUrl("https://vt.tiktok.com/ZS12345/"), "TikTok");
  assert.equal(detectPlatformFromUrl("https://x.com/user/status/12345"), "Twitter/X");
  assert.equal(detectPlatformFromUrl("https://mobile.twitter.com/user/status/12345"), "Twitter/X");
  assert.equal(detectPlatformFromUrl("https://serverhoss.com/e/7vin23qc9irl"), "Link umum");
  assert.equal(detectPlatformFromUrl("https://cdn.example.org/videos/master.m3u8"), "Link umum");
});

test("detectPlatformFromUrl rejects non-http, malformed, and local URLs", () => {
  assert.equal(detectPlatformFromUrl(""), null);
  assert.equal(detectPlatformFromUrl("not-a-url"), null);
  assert.equal(detectPlatformFromUrl("javascript:alert(1)"), null);
  assert.equal(detectPlatformFromUrl("file:///C:/video.mp4"), null);
  assert.equal(detectPlatformFromUrl("http://localhost:3000/video.mp4"), null);
  assert.equal(detectPlatformFromUrl("http://mybox.local/video.mp4"), null);
  assert.equal(detectPlatformFromUrl("https://intranet/video.mp4"), null);
});

test("formatBytes formats KB, MB, GB and ignores non-positive numbers", () => {
  assert.equal(formatBytes(0), "");
  assert.equal(formatBytes(-50), "");
  assert.equal(formatBytes(undefined), "");
  assert.equal(formatBytes(512), "512 B");
  assert.equal(formatBytes(850 * 1024), "850 KB");
  assert.equal(formatBytes(42.5 * 1024 * 1024), "42.5 MB");
  assert.equal(formatBytes(1.5 * 1024 * 1024 * 1024), "1.50 GB");
});

test("extractHostLabel strips www prefix cleanly", () => {
  assert.equal(extractHostLabel("https://www.serverhoss.com/e/7vin23qc9irl"), "serverhoss.com");
  assert.equal(extractHostLabel("https://cdn2.streamhost.net/hls/master.m3u8"), "cdn2.streamhost.net");
  assert.equal(extractHostLabel("bad-url"), "");
});

test("formatCandidateLabel combines stream label, file size, and host", () => {
  const label = formatCandidateLabel(
    { url: "https://cdn.streamhost.net/hls/master.m3u8", type: "application/vnd.apple.mpegurl", status: 200 },
    { url: "https://cdn.streamhost.net/hls/master.m3u8", type: "application/vnd.apple.mpegurl", label: "HLS Master (.m3u8)", size: 0 }
  );
  assert.equal(label, "HLS Master (.m3u8) · cdn.streamhost.net");

  const mp4Label = formatCandidateLabel(
    { url: "https://media.example.org/clip_1080p.mp4", type: "video/mp4", status: 200 },
    { url: "https://media.example.org/clip_1080p.mp4", type: "video/mp4", label: "MP4", size: 15.2 * 1024 * 1024 }
  );
  assert.equal(mp4Label, "MP4 · 15.2 MB · media.example.org");
});

test("parseBatchDownloadUrls classifies platforms, skips comments/blanks, and flags duplicates/invalids", () => {
  const input = [
    "# daftar video",
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://www.tiktok.com/@user/video/12345",
    "https://serverhoss.com/e/7vin23qc9irl",
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "bukan-url",
    "http://localhost:3000/bad",
  ].join("\n");

  const parsed = parseBatchDownloadUrls(input);
  assert.equal(parsed.valid.length, 3);
  assert.equal(parsed.duplicates, 1);
  assert.equal(parsed.invalid.length, 2);
  assert.equal(parsed.byPlatform["YouTube"], 1);
  assert.equal(parsed.byPlatform["TikTok"], 1);
  assert.equal(parsed.byPlatform["Link umum"], 1);
});
