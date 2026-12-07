import { BookOpen, Home, Inbox, PanelLeftClose, PanelLeftOpen, Plus, Search, Settings, TriangleAlert } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate, useRouteError } from "react-router";
import { DeskDialog } from "@/components/desk-dialog";
import { TooltipProvider } from "@/components/overlay";
import { Button, EmptyState } from "@/components/ui";
import { ApiError, offlineStore } from "@/lib/api";
import { useHotkeys } from "@/lib/hotkeys";
import { useAppState, useCapabilities } from "@/lib/queries";
import { CaptureProvider, useCapture } from "./capture";
import "@/v5-shell.css";
import "@/pith.css";

const SHORTCUTS: [string, string][] = [
  ["n", "Save a link, text or file"],
  ["/  or  ⌘K", "Search and ask"],
  ["g h", "Home"],
  ["g l", "Library"],
  ["g s", "Shelves"],
  ["g i", "Needs you"],
  ["g ,", "Settings"],
  ["j / k", "Next / previous in a list"],
  ["Enter", "Open the selected note"],
  ["x", "Select the focused row (Library)"],
  ["e", "Edit the open note"],
  ["c", "Copy the open note as Markdown"],
  ["Esc", "Back / close"],
  ["?", "Show this list"],
];

export function Shell() {
  return (
    <TooltipProvider>
      <CaptureProvider>
        <Frame />
      </CaptureProvider>
    </TooltipProvider>
  );
}

function Frame() {
  const nav = useNavigate();
  const loc = useLocation();
  const { open } = useCapture();
  const [help, setHelp] = useState(false);
  const [slim, setSlim] = useState(() => localStorage.getItem("pith.menu") === "slim");
  const toggleSlim = () =>
    setSlim((v) => {
      localStorage.setItem("pith.menu", v ? "full" : "slim");
      return !v;
    });
  const state = useAppState();
  const caps = useCapabilities();
  const offline = useSyncExternalStore(offlineStore.subscribe, offlineStore.get);
  const attention = (state.data?.counts.failed ?? 0) + (state.data?.counts.needs_clarification ?? 0);
  const working = (state.data?.counts.pending ?? 0) + (state.data?.counts.processing ?? 0) + (state.data?.counts.new ?? 0);
  const qc = useQueryClient();
  const was = useRef(0);
  useEffect(() => {
    if (was.current > 0 && working === 0) {
      void qc.invalidateQueries({ queryKey: ["library"] });
      void qc.invalidateQueries({ queryKey: ["desk"] });
    }
    was.current = working;
  }, [working, qc]);
  useHotkeys({
    n: (event) => {
      event.preventDefault();
      open();
    },
    "/": (event) => {
      event.preventDefault();
      nav("/search?focus=1");
    },
    "mod+k": (event) => {
      event.preventDefault();
      nav("/search?focus=1");
    },
    "?": () => setHelp(true),
    "g h": () => nav("/"),
    "g s": () => nav("/library?by=shelves"),
    "g l": () => nav("/library"),
    "g i": () => nav("/inbox"),
    "g ,": () => nav("/settings"),
  });
  useEffect(() => {
    const main = document.getElementById("main");
    if (main && !main.contains(document.activeElement)) main.focus({ preventScroll: true });
  }, [loc.pathname]);
  const blocked = (state.data?.backends ?? []).find((backend) => backend.blocked_reason);
  const inLibrary = loc.pathname === "/library" || loc.pathname.startsWith("/shelf/") || loc.pathname.startsWith("/group/");
  const linkClass = ({ isActive }: { isActive: boolean }) => `v5-shell-nav-link${isActive ? " current" : ""}`;
  const needsLabel = attention > 0 ? "Needs you" : "Inbox";
  const needsCount = attention > 0 ? attention : working;
  return (
    <div className="v5-shell">
      <a href="#main" className="v5-shell-skip">
        Skip to content
      </a>
      <div className={`v5-shell-panel${slim ? " slim" : ""}`}>
        <aside className="v5-shell-sidebar" aria-label="Primary">
          <div className="v5-shell-brand">
            <span className="lbl">Pith</span>
            <button
              type="button"
              className="v5-shell-fold"
              onClick={toggleSlim}
              aria-label={slim ? "Expand menu" : "Collapse menu"}
              aria-expanded={!slim}
            >
              {slim ? <PanelLeftOpen size={18} aria-hidden /> : <PanelLeftClose size={18} aria-hidden />}
            </button>
          </div>
          <button type="button" className="v5-shell-save" onClick={open} aria-label="Save">
            <Plus size={17} aria-hidden />
            <span className="lbl">Save</span>
          </button>
          <nav className="v5-shell-nav" aria-label="Main navigation">
            <NavLink to="/" end className={linkClass} title="Home">
              <Home size={18} aria-hidden />
              <span className="lbl">Home</span>
            </NavLink>
            <NavLink to="/library" className={({ isActive }) => linkClass({ isActive: isActive || inLibrary })} title="Library">
              <BookOpen size={18} aria-hidden />
              <span className="lbl">Library</span>
            </NavLink>
            <NavLink to="/search" className={linkClass} title="Search & Ask">
              <Search size={18} aria-hidden />
              <span className="lbl">Search &amp; Ask</span>
            </NavLink>
            <NavLink to="/inbox" className={linkClass} title={needsLabel}>
              <Inbox size={18} aria-hidden />
              <span className="lbl">{needsLabel}</span>
              {needsCount > 0 && (
                <span className="v5-shell-count" aria-label={attention > 0 ? `${attention} need you` : `${working} being read`}>
                  {needsCount}
                </span>
              )}
            </NavLink>
          </nav>
          <div className="v5-shell-bottom">
            {blocked && (
              <Link to="/settings" className="v5-shell-nav-link">
                <TriangleAlert size={18} aria-hidden />
                <span className="lbl">Model unavailable</span>
              </Link>
            )}
            <NavLink to="/settings" className={linkClass} title="Settings">
              <Settings size={18} aria-hidden />
              <span className="lbl">Settings</span>
            </NavLink>
            <button type="button" className="v5-shell-nav-link quiet" onClick={() => setHelp(true)}>
              <span className="lbl">Keyboard shortcuts</span>
            </button>
          </div>
        </aside>
        <div className="v5-shell-content">
          <main id="main" tabIndex={-1} className="v5-shell-main">
            <div className={loc.pathname === "/" ? "v5-shell-col wide" : "v5-shell-col"}>
              {offline && (
                <p role="status" className="v5-shell-offline">
                  Pith is not running. Showing your last saved copy. Saving and editing are paused.
                </p>
              )}
              {(caps.ai.paused || caps.ai.quota || caps.ai.message) && (
                <p role="status" className="v5-shell-offline" data-testid="ai-banner">
                  {caps.ai.paused ? (caps.ai.message ?? "AI is paused. Saving, reading and search still work.") : (caps.ai.message ?? "")}
                  {caps.ai.quota && ` ${caps.ai.quota.used} of ${caps.ai.quota.limit} AI notes used.`}
                </p>
              )}
              <Outlet />
            </div>
          </main>
        </div>
      </div>
      <nav className="v5-shell-tabs" aria-label="Primary">
        <NavLink to="/" end className={({ isActive }) => `v5-shell-tab${isActive ? " current" : ""}`}>
          <Home size={20} aria-hidden />
          Home
        </NavLink>
        <NavLink to="/library" className={({ isActive }) => `v5-shell-tab${isActive || inLibrary ? " current" : ""}`}>
          <BookOpen size={20} aria-hidden />
          Library
        </NavLink>
        <NavLink to="/search" className={({ isActive }) => `v5-shell-tab${isActive ? " current" : ""}`}>
          <Search size={20} aria-hidden />
          Search
        </NavLink>
        <button type="button" className="v5-shell-tab" onClick={open}>
          <Plus size={20} aria-hidden />
          Save
        </button>
        <NavLink to="/inbox" className={({ isActive }) => `v5-shell-tab${isActive ? " current" : ""}`}>
          <Inbox size={20} aria-hidden />
          {needsLabel}
          {needsCount > 0 && (
            <span className="v5-shell-count" aria-hidden>
              {needsCount}
            </span>
          )}
        </NavLink>
        <NavLink to="/settings" className={({ isActive }) => `v5-shell-tab${isActive ? " current" : ""}`}>
          <Settings size={20} aria-hidden />
          Settings
        </NavLink>
      </nav>
      {help && (
        <DeskDialog title="Keyboard shortcuts" onClose={() => setHelp(false)}>
          <div className="v5-dialog-body">
            <dl className="grid grid-cols-[auto_1fr] gap-x-5 gap-y-2 text-[14px]">
              {SHORTCUTS.map(([key, description]) => (
                <div key={key} className="contents">
                  <dt className="font-mono text-[12.5px] text-soft">{key}</dt>
                  <dd>{description}</dd>
                </div>
              ))}
            </dl>
          </div>
        </DeskDialog>
      )}
    </div>
  );
}

export function RouteError() {
  const error = useRouteError();
  const message = error instanceof ApiError ? error.message : error instanceof Error ? error.message : "Something went wrong.";
  return (
    <div className="p-6">
      <EmptyState title="This page could not load" action={<Button onClick={() => (location.hash = "#/")}>Go to Home</Button>}>
        {message}
      </EmptyState>
    </div>
  );
}
