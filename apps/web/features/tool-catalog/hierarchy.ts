import { TOOL_CATALOG, type StudioId, type ToolCategory } from "./catalog";

export const CATEGORIES: Record<ToolCategory, { title: string; href: string }> = {
  Media: { title: "Produksi Media", href: "/produksi-media/" },
  Dokumen: { title: "Dokumen", href: "/dokumen/" },
  "Riset & Data": { title: "Riset & Data", href: "/riset-data/" },
  "Sistem & Keamanan": { title: "Sistem & Keamanan", href: "/sistem-keamanan/" },
};
export const STUDIO_OVERVIEWS: Record<StudioId, string> = { video: "video-studio", image: "image", audio: "audio-studio", pdf: "pdf", presentation: "presentation" };
export function studioOverview(studio: StudioId) { return TOOL_CATALOG.find(tool => tool.id === STUDIO_OVERVIEWS[studio])!; }
export function studioFeatures(studio: StudioId) { return TOOL_CATALOG.filter(tool => tool.studio === studio && !tool.overview).sort((a, b) => (a.order ?? 99) - (b.order ?? 99)); }
export function featureById(id: string) { return TOOL_CATALOG.find(tool => tool.id === id); }
export function studioForTool(id: string): StudioId | undefined {
  return featureById(id)?.studio ?? ({ "image-studio": "image", "pdf-studio": "pdf" } as const)[id as "image-studio" | "pdf-studio"];
}
export function mediaHref(kind: string) { return featureById(kind === "subtitle" ? "video-subtitle" : kind)?.href ?? "/"; }
export function operationHref(studio: "video" | "audio" | "pdf", operation: string) { return featureById(`${studio}-${operation}`)?.href; }
