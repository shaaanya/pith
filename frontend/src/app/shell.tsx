import { Home, Inbox, Plus, Settings, TriangleAlert } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate, useRouteError } from "react-router";
import { DeskDialog } from "@/components/desk-dialog";
import { TooltipProvider } from "@/components/overlay";
import { Button, EmptyState } from "@/components/ui";
import { ApiError, offlineStore } from "@/lib/api";
import { useHotkeys } from "@/lib/hotkeys";
import { setFocusMode, useFocusMode } from "@/lib/focus";
import { useAppState, useCapabilities } from "@/lib/queries";
import { Tour } from "@/features/tour/tour";
import { startTour } from "@/features/tour/use-tour";
import { CaptureProvider, useCapture } from "./capture";
import "@/v5-shell.css";
import "@/pith.css";
import "@/kept.css";

const SHORTCUTS: [string, string][] = [
  ["n", "Save a link, text or file"],
  ["/  or  ⌘K", "Search and ask"],
  ["g h", "Home"],
  ["g l", "All saves"],
  ["g s", "Shelves"],
  ["g i", "Inbox"],
  ["g ,", "Settings"],
  ["j / k", "Next / previous in a list"],
  ["Enter", "Open the selected note"],
  ["x", "Select the focused row (All saves)"],
  ["e", "Edit the open note"],
  ["c", "Copy the open note as Markdown"],
  ["Esc", "Back / close / leave Focus"],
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
  const focus = useFocusMode();
  const toggleFocus = () => {
    setFocusMode(!focus);
    if (loc.pathname !== "/") nav("/");
  };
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
    // A dialog that took this Escape (Radix marks it handled) must not also leave Focus.
    Escape: (event) => {
      if (focus && !event.defaultPrevented && !document.querySelector('[role="dialog"], dialog[open]')) setFocusMode(false);
    },
  });
  useEffect(() => {
    const main = document.getElementById("main");
    if (main && !main.contains(document.activeElement)) main.focus({ preventScroll: true });
  }, [loc.pathname]);
  const blocked = (state.data?.backends ?? []).find((backend) => backend.blocked_reason);
  const linkClass = ({ isActive }: { isActive: boolean }) => `v5-shell-nav-link${isActive ? " current" : ""}`;
  const tabClass = ({ isActive }: { isActive: boolean }) => `v5-shell-tab${isActive ? " current" : ""}`;
  const count = attention > 0 ? attention : working;
  const countLabel = attention > 0 ? `${attention} need you` : `${working} being read`;
  // Focus is a way of seeing Home; any other page keeps the usual frame.
  const focusing = focus && loc.pathname === "/";
  return (
    <div className={`v5-shell${focusing ? " focusing" : ""}`}>
      <a href="#main" className="v5-shell-skip">
        Skip to content
      </a>
      <aside className="v5-shell-sidebar" aria-label="Primary">
        {!focusing && (
          <>
            <span className="v5-shell-brand">Pith</span>
            <button type="button" className="v5-shell-save" data-tour="save" onClick={open}>
              <Plus size={18} aria-hidden />
              Save
            </button>
            <nav className="v5-shell-nav" aria-label="Main navigation">
              <NavLink to="/" end className={linkClass}>
                <Home size={18} aria-hidden />
                Home
              </NavLink>
              <NavLink to="/inbox" className={linkClass} data-tour="inbox">
                <Inbox size={18} aria-hidden />
                Inbox
                {count > 0 && (
                  <span className="v5-shell-count" aria-label={countLabel}>
                    {count}
                  </span>
                )}
              </NavLink>
              <div className="last">
                {blocked && (
                  <Link to="/settings" className="v5-shell-nav-link">
                    <TriangleAlert size={18} aria-hidden />
                    Model unavailable
                  </Link>
                )}
                <NavLink to="/settings" className={linkClass}>
                  <Settings size={18} aria-hidden />
                  Settings
                </NavLink>
                <button type="button" className="v5-shell-nav-link quiet" onClick={() => setHelp(true)}>
                  Keyboard shortcuts
                </button>
              </div>
            </nav>
          </>
        )}
        <button type="button" className="v5-focus" role="switch" aria-checked={focus} onClick={toggleFocus}>
          Focus
          <i aria-hidden />
        </button>
      </aside>
      <div className="v5-shell-content">
        <main id="main" tabIndex={-1} className="v5-shell-main">
          <div data-tour="home" className={loc.pathname === "/" && !focusing ? "v5-shell-col wide" : "v5-shell-col"}>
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
      {!focusing && (
        <nav className="v5-shell-tabs" aria-label="Primary">
          <NavLink to="/" end className={tabClass}>
            <Home size={20} aria-hidden />
            Home
          </NavLink>
          <NavLink to="/inbox" className={tabClass} data-tour="inbox">
            <Inbox size={20} aria-hidden />
            Inbox
            {count > 0 && (
              <span className="v5-shell-count" aria-hidden>
                {count}
              </span>
            )}
          </NavLink>
          <NavLink to="/settings" className={tabClass}>
            <Settings size={20} aria-hidden />
            Settings
          </NavLink>
        </nav>
      )}
      <Tour />
      {help && (
        <DeskDialog title="Keyboard shortcuts" onClose={() => setHelp(false)}>
          <div className="v5-dialog-body">
            {caps.hosted && (
              <p className="mb-3">
                <Button
                  size="sm"
                  onClick={() => {
                    setHelp(false);
                    startTour();
                  }}
                >
                  Take the tour
                </Button>
              </p>
            )}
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
