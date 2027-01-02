"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { ModelStatusPill, useAIStatus } from "@/components/AIStatusProvider";
import { useAuth } from "@/components/AuthProvider";
import { Button } from "@/components/Button";
import { Icon, type IconName } from "@/components/Icon";
import { Logo } from "@/components/Logo";
import { APIError, resetDemo } from "@/lib/api";
import { clearSelection } from "@/lib/leadSelection";

const NAV: { href: string; label: string; icon: IconName; also?: string[] }[] = [
  { href: "/", label: "Today", icon: "home" },
  { href: "/leads", label: "Leads", icon: "inbox" },
  { href: "/assistant", label: "Assistant", icon: "sparkles" },
  { href: "/imports", label: "Imports", icon: "upload", also: ["/batches", "/upload"] },
  { href: "/metrics", label: "Insights", icon: "chart" },
  { href: "/settings", label: "Settings", icon: "settings", also: ["/seller-profile"] },
];

function isActive(pathname: string, item: (typeof NAV)[number]): boolean {
  if (item.href === "/") return pathname === "/";
  return [item.href, ...(item.also ?? [])].some((p) => pathname === p || pathname.startsWith(`${p}/`));
}

function DemoBanner({ expiresAt, onReset }: { expiresAt: string; onReset: () => void }) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const expiry = new Date(expiresAt);
  const banner = useRef<HTMLElement>(null);
  const previous = useRef(confirming);
  useEffect(() => {
    if (confirming !== previous.current) banner.current?.querySelector("button")?.focus();
    previous.current = confirming;
  }, [confirming]);
  async function reset() {
    setBusy(true);
    setError(null);
    try {
      await resetDemo();
      clearSelection();
      setConfirming(false);
      onReset();
    } catch (e) {
      setError(e instanceof APIError && e.status === 409
        ? "A background job is still running. Wait for it to finish, then try again."
        : "We couldn’t reset your demo. Please try again.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <section aria-label="Demo session" ref={banner}
      onKeyDown={(event) => {
        if (event.key === "Escape" && confirming && !busy) {
          setConfirming(false);
          setError(null);
        }
      }} className="mb-6 rounded-xl border border-brand-200 bg-brand-50 px-4 py-3 text-sm text-brand-900">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <strong>Private demo</strong>
            {Number.isFinite(expiry.getTime()) && (
              <span className="text-xs">Session ends <time dateTime={expiresAt}>
                {expiry.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}
              </time></span>
            )}
          </div>
          <p className="mt-0.5 text-xs leading-5">Fictional leads only. All Slack handoffs are simulated. Nothing is emailed.</p>
        </div>
        {!confirming && (
          <Button variant="secondary" size="sm" icon="refresh" onClick={() => setConfirming(true)}>Reset demo</Button>
        )}
      </div>
      {confirming && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-brand-200 pt-3">
          <p role="alert">Reset this demo? This removes your changes and restores the 10 sample leads.</p>
          <div className="flex gap-2">
            <Button variant="secondary" size="sm" disabled={busy} onClick={() => { setConfirming(false); setError(null); }}>Cancel</Button>
            <Button variant="danger" size="sm" loading={busy} onClick={() => void reset()}>Confirm reset</Button>
          </div>
          {error && <p role="alert" className="w-full text-red-700">{error}</p>}
        </div>
      )}
    </section>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() ?? "/";
  const router = useRouter();
  const { session, signOut, signOutError } = useAuth();
  const { status } = useAIStatus();
  const [menuOpen, setMenuOpen] = useState(false);
  const [demoVersion, setDemoVersion] = useState(0);
  const menuButton = useRef<HTMLButtonElement>(null);
  const guest = session?.role === "guest";

  useEffect(() => setMenuOpen(false), [pathname]);
  useEffect(() => {
    if (!menuOpen) return;
    function close(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setMenuOpen(false);
        menuButton.current?.focus();
      }
    }
    document.addEventListener("keydown", close);
    return () => document.removeEventListener("keydown", close);
  }, [menuOpen]);

  if (pathname === "/login") {
    return (
      <main className="flex min-h-dvh flex-col justify-center px-4 py-8 sm:px-8">
        <div className="mx-auto mb-6 flex items-center justify-center gap-2.5">
          <Logo />
          <span className="text-xl font-semibold tracking-tight text-slate-900">GTMFlow</span>
        </div>
        <div className="w-full">{children}</div>
      </main>
    );
  }

  const sidebar = (
    <nav aria-label="Main" className="flex h-full flex-col gap-1 px-3 py-4">
      <Link href="/" className="mb-6 flex items-center gap-2.5 px-2">
        <Logo className="h-7 w-7" />
        <span className="text-base font-semibold tracking-tight text-slate-900">GTMFlow</span>
      </Link>
      {NAV.map((item) => {
        const active = isActive(pathname, item);
        return (
          <Link
            key={item.href}
            href={item.href}
            aria-current={active ? "page" : undefined}
            onClick={() => setMenuOpen(false)}
            className={`flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
              active ? "bg-brand-50 text-brand-700" : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
            }`}
          >
            <Icon name={guest && item.href === "/imports" ? "layers" : item.icon} className="h-4 w-4" />
            {guest && item.href === "/imports" ? "Sample data" : item.label}
          </Link>
        );
      })}
      <div className="mt-auto space-y-3 border-t border-slate-200 px-2 pt-4">
        <Link href="/settings" className="block rounded-md hover:bg-slate-50" aria-label="Drafting model status">
          <div className="text-xs font-medium uppercase tracking-wide text-slate-600">Drafting model</div>
          <ModelStatusPill status={status} />
        </Link>
        {session && (
          <div className="flex items-center justify-between gap-2" aria-label="Signed in">
            {session.role === "guest" ? (
              <span className="rounded-full bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-800 ring-1 ring-amber-200">
                Guest
              </span>
            ) : (
              <span className="truncate text-xs text-slate-600" title={session.username}>
                {session.username}
                {session.role === "viewer" ? " (read-only)" : ""}
              </span>
            )}
            <button
              type="button"
              className="rounded-md px-2 py-1 text-xs font-medium text-slate-600 hover:bg-slate-100"
              onClick={() => { clearSelection(); void signOut(); }}
            >
              Sign out
            </button>
          </div>
        )}
        {signOutError && <p role="alert" className="text-xs text-red-700">{signOutError}</p>}
      </div>
    </nav>
  );

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[15rem_minmax(0,1fr)]">
      <a href="#main-content" className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:rounded-md focus:bg-white focus:p-3 focus:text-brand-800">
        Skip to content
      </a>
      <aside className="hidden border-r border-slate-200 bg-white lg:block">
        <div className="sticky top-0 h-dvh overflow-y-auto">{sidebar}</div>
      </aside>
      <div className="flex items-center justify-between border-b border-slate-200 bg-white px-4 py-3 lg:hidden">
        <Link href="/" className="flex items-center gap-2">
          <Logo className="h-7 w-7" />
          <span className="font-semibold text-slate-900">GTMFlow</span>
        </Link>
        <button type="button" ref={menuButton} aria-controls={menuOpen ? "mobile-navigation" : undefined}
          aria-label={menuOpen ? "Close menu" : "Open menu"} aria-expanded={menuOpen}
          className="rounded-md p-3 text-slate-600 hover:bg-slate-100" onClick={() => setMenuOpen((open) => !open)}>
          <Icon name="menu" className="h-5 w-5" />
        </button>
      </div>
      {menuOpen && <div id="mobile-navigation" className="border-b border-slate-200 bg-white lg:hidden">{sidebar}</div>}
      <main tabIndex={-1} id="main-content" className="mx-auto w-full min-w-0 max-w-6xl px-4 py-6 sm:px-6 lg:px-10 lg:py-8">
        {guest && <DemoBanner expiresAt={session.expires_at} onReset={() => {
          // Today loads its inbox on mount. Refreshing the router alone
          // preserves client state, including the previous demo's lead IDs.
          if (pathname === "/") setDemoVersion((v) => v + 1);
          else router.replace("/");
          setMenuOpen(false);
        }} />}
        <div key={demoVersion}>{children}</div>
      </main>
    </div>
  );
}
