"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";

type AppAction =
  | { label: string; href: string }
  | { label: string; onClick: () => void };

type AppShellProps = {
  action: AppAction;
  children: ReactNode;
  sidebarContent?: ReactNode;
  demoMode?: boolean;
};

const destinations = [
  { href: "/dashboard", label: "Dashboard", icon: "dashboard" },
  { href: "/", label: "AI Chat", icon: "chat" },
  { href: "/library", label: "Document Library", icon: "library" },
] as const;

const demoDestinations = [
  { ...destinations[0], href: "/demo/dashboard" },
  { ...destinations[1], href: "/demo" },
  { ...destinations[2], href: "/demo/library" },
];

export function AppIcon({ name }: { name: (typeof destinations)[number]["icon"] }) {
  if (name === "dashboard") {
    return <svg aria-hidden="true" viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.6"><rect x="3.5" y="3.5" width="5" height="5" rx="1" /><rect x="11.5" y="3.5" width="5" height="5" rx="1" /><rect x="3.5" y="11.5" width="5" height="5" rx="1" /><rect x="11.5" y="11.5" width="5" height="5" rx="1" /></svg>;
  }
  if (name === "chat") {
    return <svg aria-hidden="true" viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.6"><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3h7A2.5 2.5 0 0 1 16 5.5v5a2.5 2.5 0 0 1-2.5 2.5H9l-3.5 3v-3.1A2.5 2.5 0 0 1 4 10.5v-5Z" strokeLinecap="round" strokeLinejoin="round" /><path d="M7 7.5h6M7 10h3" strokeLinecap="round" /></svg>;
  }
  return <svg aria-hidden="true" viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.6"><path d="M4 5.5A1.5 1.5 0 0 1 5.5 4H16v11.5A1.5 1.5 0 0 0 14.5 14H4V5.5Z" strokeLinecap="round" strokeLinejoin="round" /><path d="M4 14V16h10.5A1.5 1.5 0 0 0 16 14.5" strokeLinecap="round" /></svg>;
}

function PlusIcon() {
  return <svg aria-hidden="true" viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.8"><path d="M10 4v12M4 10h12" strokeLinecap="round" /></svg>;
}

function Brand() {
  return <div className="flex items-center gap-3 px-1"><span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-accent text-sm font-bold text-app-bg">EI</span><div className="min-w-0"><p className="truncate text-sm font-semibold tracking-wide text-text-primary">Engineering Hub</p><p className="truncate text-xs text-text-secondary">AI research workspace</p></div></div>;
}

function Action({ action, mobile = false, closeNavigation }: { action: AppAction; mobile?: boolean; closeNavigation: () => void }) {
  const className = "mt-7 flex w-full items-center justify-center gap-2 rounded-xl bg-accent px-4 py-3 text-sm font-semibold text-app-bg shadow-lg shadow-orange-950/20 transition-colors hover:bg-accent-soft";
  if ("href" in action) {
    return <Link href={action.href} onClick={mobile ? closeNavigation : undefined} className={className}><PlusIcon />{action.label}</Link>;
  }
  return <button type="button" onClick={() => { action.onClick(); if (mobile) closeNavigation(); }} className={className}><PlusIcon />{action.label}</button>;
}

export default function AppShell({ action, children, sidebarContent, demoMode = false }: AppShellProps) {
  const pathname = usePathname();
  const [mobileNavigationForPath, setMobileNavigationForPath] = useState<string | null>(null);
  const mobileNavigationOpen = mobileNavigationForPath === pathname;
  const triggerRef = useRef<HTMLButtonElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const previousPathnameRef = useRef(pathname);

  const closeNavigation = useCallback((restoreFocus = true) => {
    setMobileNavigationForPath(null);
    if (restoreFocus) requestAnimationFrame(() => triggerRef.current?.focus());
  }, []);

  useEffect(() => {
    if (previousPathnameRef.current === pathname) return;
    previousPathnameRef.current = pathname;
    const frame = requestAnimationFrame(() => setMobileNavigationForPath(null));
    return () => cancelAnimationFrame(frame);
  }, [pathname]);

  useEffect(() => {
    if (!mobileNavigationOpen) return;
    closeRef.current?.focus();
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        closeNavigation();
        return;
      }
      if (event.key !== "Tab") return;

      const dialog = closeRef.current?.closest("[role='dialog']");
      const focusable = dialog ? Array.from(dialog.querySelectorAll<HTMLElement>("button, a[href]")) : [];
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      document.body.style.overflow = previousOverflow;
    };
  }, [closeNavigation, mobileNavigationOpen]);

  const primaryNavigation = (mobile: boolean) => (
    <nav aria-label={mobile ? "Mobile primary navigation" : "Primary navigation"} className="mt-5 space-y-1">
      {(demoMode ? demoDestinations : destinations).map(({ href, label, icon }) => {
        const active = pathname === href;
        return <Link key={href} href={href} aria-current={active ? "page" : undefined} onClick={mobile ? () => closeNavigation(false) : undefined} className={`flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium transition-colors ${active ? "bg-surface-elevated text-text-primary ring-1 ring-border" : "text-text-secondary hover:bg-surface-elevated hover:text-text-primary"}`}>
          <AppIcon name={icon} /><span>{label}</span>{active && <span className="ml-auto h-1.5 w-1.5 rounded-full bg-accent" aria-hidden="true" />}
        </Link>;
      })}
    </nav>
  );

  return <div className="mx-auto flex min-h-screen w-full max-w-7xl gap-6 bg-app-bg px-5 py-6 text-text-primary sm:px-8 sm:py-8">
    <aside className="sticky top-8 hidden h-[calc(100vh-4rem)] w-64 shrink-0 flex-col border-r border-border pr-5 md:flex">
      <Brand />
      <Action action={action} closeNavigation={() => undefined} />
      {primaryNavigation(false)}
      {sidebarContent}
    </aside>
    <div className="flex min-h-[calc(100vh-3rem)] min-w-0 flex-1 flex-col sm:min-h-[calc(100vh-4rem)]">
      <header className="mb-5 flex items-center justify-between gap-4 border-b border-border pb-5 md:hidden">
        <Brand />
        <button ref={triggerRef} type="button" aria-controls="app-mobile-navigation" aria-expanded={mobileNavigationOpen} aria-label="Open navigation" onClick={() => setMobileNavigationForPath(pathname)} className="rounded-lg border border-border bg-surface px-3 py-2 text-sm font-medium text-text-primary hover:bg-surface-elevated">Menu</button>
      </header>
      {children}
    </div>
    {mobileNavigationOpen && <div className="fixed inset-0 z-50 md:hidden">
      <button type="button" aria-label="Close navigation" className="absolute inset-0 bg-black/60" onClick={() => closeNavigation()} />
      <aside id="app-mobile-navigation" role="dialog" aria-modal="true" aria-labelledby="app-mobile-navigation-title" className="relative flex h-full w-[min(22rem,85vw)] flex-col overflow-y-auto border-r border-border bg-surface p-5 shadow-xl">
        <h2 id="app-mobile-navigation-title" className="sr-only">Navigation</h2>
        <div className="flex items-center justify-between gap-4"><Brand /><button ref={closeRef} type="button" aria-label="Close navigation" onClick={() => closeNavigation()} className="rounded-lg border border-border px-3 py-2 text-sm text-text-primary hover:bg-surface-elevated">Close</button></div>
        <Action action={action} mobile closeNavigation={() => closeNavigation()} />
        {primaryNavigation(true)}
        <div onClick={(event) => {
          if (event.target instanceof Element && event.target.closest("[data-close-navigation]")) closeNavigation();
        }}>
          {sidebarContent}
        </div>
      </aside>
    </div>}
  </div>;
}
