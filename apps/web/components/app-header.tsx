"use client";

import { Menu, Search } from "lucide-react";
import { useEffect, useState } from "react";
import type { ToolCategory } from "@/features/tool-catalog/catalog";
import { ToolCommandDialog } from "@/components/tool-command-dialog";

export type HeaderNavKey = "Beranda" | ToolCategory;

const NAV_LINKS: Array<{ key: HeaderNavKey; label: string; href: string }> = [
  { key: "Beranda", label: "Beranda", href: "/" },
  { key: "Media", label: "Produksi Media", href: "/produksi-media/" },
  { key: "Dokumen", label: "Dokumen", href: "/dokumen/" },
  { key: "Riset & Data", label: "Riset & Data", href: "/riset-data/" },
  { key: "Sistem & Keamanan", label: "Sistem & Keamanan", href: "/sistem-keamanan/" },
];

type Props = {
  activeNav?: HeaderNavKey;
  showSidebarToggle?: boolean;
  onOpenSidebar?: () => void;
  disabled?: boolean;
};

export function AppHeader({
  activeNav = "Beranda",
  showSidebarToggle = false,
  onOpenSidebar,
  disabled = false,
}: Props) {
  const [commandOpen, setCommandOpen] = useState(false);

  useEffect(() => {
    const handleShortcut = (event: KeyboardEvent) => {
      if (disabled) return;
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setCommandOpen((current) => !current);
      }
    };
    window.addEventListener("keydown", handleShortcut);
    return () => window.removeEventListener("keydown", handleShortcut);
  }, [disabled]);
  useEffect(() => { if (disabled) setCommandOpen(false); }, [disabled]);

  return (
    <>
      <header className="app-header">
        <div className="app-header-inner">
          <div className="app-header-left">
            {showSidebarToggle && onOpenSidebar && (
              <button
                type="button"
                className="header-menu-btn"
                onClick={onOpenSidebar}
                aria-label="Buka daftar alat"
              >
                <Menu size={18} />
              </button>
            )}
            <a
              href={disabled ? undefined : "/"}
              aria-disabled={disabled || undefined}
              className="app-brand"
              onClick={(event) => {
                if (disabled) { event.preventDefault(); return; }
              }}
            >
              <span className="app-brand-mark" aria-hidden="true">
                <img src="/logo.png" alt="" width={32} height={32} className="app-brand-logo" />
              </span>
              <span className="app-brand-wordmark">MyTools</span>
            </a>
          </div>

          <nav className="app-header-nav" aria-label="Navigasi utama">
            {NAV_LINKS.map((item) => {
              const isActive = activeNav === item.key;
              return (
                <a
                  key={item.key}
                  href={disabled ? undefined : item.href}
                  aria-disabled={disabled || undefined}
                  className={`app-header-link${isActive ? " is-active" : ""}`}
                  aria-current={isActive ? "page" : undefined}
                  onClick={(event) => {
                    if (disabled) { event.preventDefault(); return; }
                  }}
                >
                  {item.label}
                </a>
              );
            })}
          </nav>

          <div className="app-header-right">
            <button
              type="button"
              className="header-search-btn"
              onClick={() => setCommandOpen(true)}
              aria-label="Cari alat cepat"
              disabled={disabled}
            >
              <Search size={15} aria-hidden="true" />
              <span>Cari alat</span>
              <kbd aria-hidden="true">Ctrl K</kbd>
            </button>
          </div>
        </div>
      </header>

      <ToolCommandDialog
        open={commandOpen}
        onClose={() => setCommandOpen(false)}
      />
    </>
  );
}
