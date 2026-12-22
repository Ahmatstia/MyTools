"use client";

import { ArrowLeft, ChevronDown, ChevronRight, Clapperboard, Database, FileText, LayoutGrid, ShieldCheck } from "lucide-react";
import { findTools, TOOL_CATEGORIES, type ToolCategory } from "@/features/tool-catalog/catalog";
import { toolIcon } from "@/features/tool-catalog/catalog-icons";
import { CATEGORIES, studioFeatures, studioOverview, studioForTool } from "@/features/tool-catalog/hierarchy";

export type MediaTool = "video" | "photo" | "transcription" | "download";
export type ActiveToolId =
  | MediaTool
  | "decision-support"
  | "scraping"
  | "image-studio"
  | "pdf-studio"
  | "pdf-editor"
  | "ocr-studio"
  | "audio-studio"
  | "video-studio"
  | "document-scan"
  | "presentation"
  | "privacy-redactor"
  | "adblock"
  | "pc-health";

export function ToolNavigation({ activeTool, activeFeature, category, allNavigation = false, disabled = false, onNavigate }: {
  activeTool?: ActiveToolId;
  activeFeature?: string;
  category?: ToolCategory;
  allNavigation?: boolean;
  disabled?: boolean;
  onNavigate?: () => void;
}) {
  const active = activeFeature ?? ({"image-studio":"image","pdf-studio":"pdf","decision-support":"analysis","document-scan":"scan","ocr-studio":"ocr"} as Record<string,string>)[activeTool ?? ""] ?? activeTool ?? (category ? `category-${category}` : undefined);
  const studio = !allNavigation ? studioForTool(active ?? "") : undefined;
  function item(id: string, title: string, href: string, hasChildren = false, categoryLink = false) {
    const current = active === id;
    const Icon = categoryLink || title.startsWith("Ringkasan ") ? LayoutGrid : toolIcon(id);
    return <a key={id} className={`tool-nav-item${hasChildren ? " tool-nav-parent" : ""}${categoryLink ? " tool-nav-category-link" : ""}${current ? " active" : ""}`} aria-label={title} aria-current={current ? "page" : undefined} href={disabled ? undefined : href} aria-disabled={disabled || undefined} onClick={event => { onNavigate?.(); if (current && event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) event.preventDefault(); }}>
      <span className="tool-nav-icon" aria-hidden="true"><Icon size={17} strokeWidth={1.8}/></span>
      <span className="tool-nav-text">{title}</span>
      {hasChildren && <ChevronRight size={16} className="tool-nav-forward" aria-hidden="true"/>}
    </a>;
  }
  if (studio) {
    const overview = studioOverview(studio);
    const children = studioFeatures(studio);
    const Icon = toolIcon(overview.id);
    return <nav className="tool-navigation" aria-label={`Fitur ${overview.title}`}>
      <a className="tool-nav-back" href={disabled ? undefined : CATEGORIES[overview.category].href} aria-disabled={disabled || undefined} onClick={onNavigate}><ArrowLeft size={15} aria-hidden="true"/>Ganti studio</a>
      {/* Native details can be toggled before React hydrates the open attribute. */}
      <details className="tool-nav-studio" open suppressHydrationWarning>
        <summary className="tool-nav-studio-heading"><span className="tool-nav-studio-icon" aria-hidden="true"><Icon size={21} strokeWidth={1.7}/></span><span className="tool-nav-copy"><span className="tool-nav-meta">{CATEGORIES[overview.category].title}</span><span className="tool-nav-studio-title">{overview.title}</span></span><ChevronDown size={16} className="tool-nav-chevron" aria-hidden="true"/></summary>
        <div className="tool-nav-feature-tree">
          {item(overview.id, `Ringkasan ${overview.title}`, overview.href)}
          {children.map(tool => item(tool.id, tool.title, tool.href))}
        </div>
      </details>
    </nav>;
  }
  const groups = allNavigation ? TOOL_CATEGORIES : [category ?? "Media"];
  return <nav className="tool-navigation" aria-label={allNavigation ? "Semua kategori dan alat" : `Alat ${CATEGORIES[category ?? "Media"].title}`}>
    {groups.map(group => {
      const Icon = group === "Media" ? Clapperboard : group === "Dokumen" ? FileText : group === "Riset & Data" ? Database : ShieldCheck;
      const roots = findTools("", group);
      return <details key={group} className="tool-nav-group" open suppressHydrationWarning>
        <summary className="tool-nav-group-label"><Icon size={16} aria-hidden="true"/><span>{CATEGORIES[group].title}</span><ChevronDown size={15} className="tool-nav-chevron" aria-hidden="true"/></summary>
        <div className="tool-nav-items">
          {item(`category-${group}`, `Semua ${CATEGORIES[group].title}`, CATEGORIES[group].href, false, true)}
          {roots.map(tool => item(tool.id, tool.title, tool.href, !!tool.studio && !!tool.overview))}
        </div>
      </details>;
    })}
  </nav>;
}
