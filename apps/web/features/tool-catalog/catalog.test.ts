import test from "node:test";
import assert from "node:assert/strict";
import { findTools, normalizeSearch, TOOL_CATALOG, TOOL_CATEGORIES } from "./catalog";

test("catalog contains all categories and valid trailing-slash routes", () => {
  assert.deepEqual(TOOL_CATEGORIES, ["Media", "Dokumen", "Riset & Data", "Sistem & Keamanan"]);
  assert.ok(TOOL_CATALOG.length >= 17);
  for (const tool of TOOL_CATALOG) {
    assert.ok(TOOL_CATEGORIES.includes(tool.category), `invalid category on ${tool.id}`);
    const pathPart = tool.href.split("?")[0].split("#")[0];
    assert.ok(pathPart.endsWith("/"), `route should use trailing slash: ${tool.href}`);
  }
});

test("normalizeSearch removes accents, punctuation, and joins size units", () => {
  assert.equal(normalizeSearch("Foto 500 KB!"), "foto 500kb");
  assert.equal(normalizeSearch("  PDF   Studio — Kompres "), "pdf studio kompres");
});

test("findTools filters by category and ignores Indonesian filler words", () => {
  const allDokumen = findTools("", "Dokumen");
  assert.ok(allDokumen.length > 0);
  assert.ok(allDokumen.every((t) => t.category === "Dokumen"));

  const cpnsResults = findTools("saya mau kecilkan foto 500 kb untuk cpns", "Semua");
  assert.ok(cpnsResults.some((t) => t.id === "photo-size"));

  const shopeeResults = findTools("ulasan shopee", "Riset & Data");
  assert.ok(shopeeResults.some((t) => t.id === "scraping"));

  const sysTools = findTools("", "Sistem & Keamanan");
  assert.ok(sysTools.some((t) => t.id === "adblock"));
  assert.ok(sysTools.some((t) => t.id === "pc-health"));
});
