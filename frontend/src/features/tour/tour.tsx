import { ArrowDown, ArrowUp } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router";
import { Button } from "@/components/ui";
import { useHostedChannels } from "@/lib/hosted-channels";
import { useAppState, useCapabilities } from "@/lib/queries";
import { STEPS } from "./steps";
import { TelegramGuide } from "./telegram-guide";
import { endTour, goTo, startTour, tourDone, useTour } from "./use-tour";
import "./tour.css";

const PAD = 6;

/** The visible element a step points at; hidden ones (a layout without the sidebar) do not count. */
function find(target: string): HTMLElement | null {
  const all = document.querySelectorAll<HTMLElement>(`[data-tour="${target}"]`);
  return [...all].find((el) => el.getClientRects().length > 0) ?? null;
}

/** First-run tour. Starts by itself once for a hosted account with nothing saved; replay from Help. */
export function Tour() {
  const { open, index } = useTour();
  const caps = useCapabilities();
  const state = useAppState();
  const nav = useNavigate();
  useEffect(() => {
    if (open) nav("/");
  }, [open, nav]);
  const telegram = useHostedChannels(caps.hosted && caps.shows("channels") && open).data?.channels.find((c) => c.id === "telegram");
  const phone = !!telegram?.available;
  const steps = useMemo(() => STEPS.filter((s) => !s.needs || phone), [phone]);
  const empty = state.data ? Object.values(state.data.counts).reduce((a, b) => a + b, 0) === 0 : false;

  useEffect(() => {
    if (caps.hosted && empty && !open && !tourDone() && !document.querySelector("dialog[open], [role=dialog]")) startTour();
  }, [caps.hosted, empty, open]);

  if (!open || index >= steps.length) return null;
  return <Card steps={steps} index={index} />;
}

function Card({ steps, index }: { steps: typeof STEPS; index: number }) {
  const step = steps[index]!;
  const dir = useRef(1);
  const card = useRef<HTMLDivElement>(null);
  const [rect, setRect] = useState<DOMRect | null>(null);
  const last = index === steps.length - 1;
  const move = useCallback(
    (to: number) => {
      dir.current = to >= index ? 1 : -1;
      if (to >= steps.length) endTour();
      else if (to >= 0) goTo(to);
    },
    [index, steps.length],
  );

  useEffect(() => {
    const root = document.getElementById("root");
    const back = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    root?.setAttribute("inert", "");
    return () => {
      root?.removeAttribute("inert");
      back?.focus();
    };
  }, []);

  useLayoutEffect(() => {
    if (!step.target) return setRect(null);
    const el = find(step.target);
    if (!el) return move(index + dir.current);
    el.scrollIntoView({ block: "nearest" });
    let frame = 0;
    const measure = () => {
      const r = el.getBoundingClientRect();
      setRect((old) => (old && old.top === r.top && old.left === r.left && old.width === r.width && old.height === r.height ? old : r));
      frame = requestAnimationFrame(measure);
    };
    measure();
    return () => cancelAnimationFrame(frame);
  }, [step.target, index, move]);

  useEffect(() => card.current?.focus(), [index]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") endTour();
      else if (e.key === "ArrowRight" && !last) move(index + 1);
      else if (e.key === "ArrowLeft" && index > 0) move(index - 1);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [index, last, move]);

  const below = !rect || rect.top + rect.height / 2 < window.innerHeight * 0.6;
  const left = rect ? Math.min(Math.max(12, rect.left), Math.max(12, window.innerWidth - 352)) : undefined;
  const big = !!rect && rect.height > window.innerHeight * 0.6;
  const pos = !rect
    ? { top: "50%", left: "50%", transform: "translate(-50%,-50%)" }
    : big
      ? { bottom: 16, left: "50%", transform: "translateX(-50%)" }
      : below
        ? { top: rect.bottom + PAD + 22, left }
        : { bottom: window.innerHeight - rect.top + PAD + 22, left };
  const Arrow = below ? ArrowUp : ArrowDown;

  return createPortal(
    <div className="fixed inset-0 z-[60]">
      {rect ? (
        <div
          aria-hidden
          className="pointer-events-none fixed rounded-lg shadow-[0_0_0_9999px_rgba(0,0,0,0.5)] outline-2 outline-acc"
          style={{
            top: Math.max(0, rect.top - PAD),
            left: Math.max(0, rect.left - PAD),
            width: rect.width + PAD * 2,
            height: Math.min(rect.height + PAD * 2, window.innerHeight),
          }}
        />
      ) : (
        <div aria-hidden className="fixed inset-0 bg-black/50" />
      )}
      <div
        ref={card}
        role="dialog"
        aria-modal="true"
        aria-labelledby="tour-title"
        tabIndex={-1}
        className="fixed w-[min(22rem,calc(100vw-1.5rem))] rounded-xl border border-line bg-paper p-4 shadow-2xl outline-none"
        style={pos}
      >
        {rect && !big && (
          <Arrow
            aria-hidden
            key={index}
            className="tour-arrow absolute size-5 text-ink"
            style={
              {
                [below ? "top" : "bottom"]: -22,
                left: Math.min(Math.max(12, rect.left + rect.width / 2 - (left ?? 0) - 10), 320),
                "--d": below ? 1 : -1,
              } as React.CSSProperties
            }
          />
        )}
        <p className="text-[12px] text-mut">
          {index + 1} of {steps.length}
        </p>
        <h2 id="tour-title" className="mt-0.5 text-[16px] font-semibold">
          {step.title}
        </h2>
        <div className="mt-1 text-[14px] text-soft">
          <p>{step.body}</p>
          {step.id === "phone" && (
            <div className="mt-3 text-ink">
              <TelegramGuide />
            </div>
          )}
        </div>
        <div className="mt-4 flex items-center justify-between gap-2">
          <Button variant="ghost" size="sm" onClick={endTour}>
            Skip
          </Button>
          <div className="flex gap-2">
            {index > 0 && (
              <Button size="sm" onClick={() => move(index - 1)}>
                Back
              </Button>
            )}
            <Button variant="primary" size="sm" onClick={() => move(index + 1)}>
              {last ? "Done" : "Next"}
            </Button>
          </div>
        </div>
      </div>
    </div>,
    document.body,
  );
}
