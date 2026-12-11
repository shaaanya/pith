import { useEffect, useRef, type ReactNode } from "react";
import { Input, Select } from "@/components/ui";
import { scopeSentence, type Names, type Scope } from "@/lib/scope";
import { useScopeData } from "@/lib/scope-data";

type Data = ReturnType<typeof useScopeData>;

const known = (value: string, ok: boolean) => (value && !ok ? "" : value);
const PICK = "h-11";

const Field = ({ label, children }: { label: string; children: ReactNode }) => (
  <label className="grid gap-1 text-[13px] text-soft">
    {label}
    {children}
  </label>
);

/**
 * Where Ask looks: one sentence that is always there, a `Narrow` disclosure of native pickers, and one explicit
 * way back to everything. Changing a picker never asks the question again.
 */
export function AskScope({
  scope,
  data,
  problem,
  narrowed,
  open,
  setOpen,
  change,
  widen,
}: {
  scope: Scope;
  data: Data;
  problem: string | null;
  narrowed: boolean;
  open: boolean;
  setOpen: (v: boolean) => void;
  change: (key: "shelf" | "group" | "topic" | "kind" | "since", value: string) => void;
  widen: () => void;
}) {
  const summary = useRef<HTMLElement>(null);
  const box = useRef<HTMLDetailsElement>(null);
  const names: Names = data.names;
  // Escape closes the pickers and returns to their summary; the page's own Escape (leave) must not also fire.
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Escape" || !el.open) return;
      e.stopPropagation();
      el.open = false;
      setOpen(false);
      requestAnimationFrame(() => summary.current?.focus());
    };
    el.addEventListener("keydown", onKey);
    return () => el.removeEventListener("keydown", onKey);
  }, [setOpen]);

  return (
    <div>
      <div className="scope">
        <p className="note" role="status">
          {scopeSentence(scope, names)}
        </p>
        <details
          ref={box}
          open={open}

          onToggle={(e) => setOpen(e.currentTarget.open)}
          className="open:order-last open:basis-full"
        >
          <summary ref={summary} className="link">
            {narrowed ? "Change" : "Narrow"}
          </summary>
          <div className="grid gap-3 py-2 sm:grid-cols-2">
            <Field label="Shelf">
              <Select
                aria-label="Shelf"
                className={PICK}
                value={known(
                  scope.shelf,
                  data.shelves.some((s) => s.id === scope.shelf),
                )}
                onChange={(e) => change("shelf", e.target.value)}
              >
                <option value="">Any shelf</option>
                {data.shelves.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Group">
              <Select
                aria-label="Group"
                className={PICK}
                value={known(
                  scope.group,
                  data.groups.some((g) => g.id === scope.group),
                )}
                onChange={(e) => change("group", e.target.value)}
              >
                <option value="">Any group</option>
                {data.groups.map((g) => (
                  <option key={g.id} value={g.id}>
                    {g.title}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Topic">
              <Select
                aria-label="Topic"
                className={PICK}
                value={known(
                  scope.topic,
                  data.topics.some((t) => t.name === scope.topic),
                )}
                onChange={(e) => change("topic", e.target.value)}
              >
                <option value="">Any topic</option>
                {data.topics.map((t) => (
                  <option key={t.name} value={t.name}>
                    {t.name} ({t.n})
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Kind">
              <Select
                aria-label="Kind"
                className={PICK}
                value={known(scope.kind, scope.kind === "note")}
                onChange={(e) => change("kind", e.target.value)}
              >
                <option value="">Anything</option>
                <option value="note">Notes</option>
              </Select>
            </Field>
            <Field label="Since">
              <Input
                aria-label="Since"
                type="date"
                value={scope.since}
                onChange={(e) => change("since", e.target.value)}
                className="h-11 w-auto"
              />
            </Field>
          </div>
        </details>
        {narrowed && !problem && (
          <button type="button" className="link" onClick={widen}>
            Widen to everything
          </button>
        )}
      </div>
      {problem && (
        <div role="alert" className="mb-4">
          <p className="note" style={{ marginTop: 0 }}>
            {problem}
          </p>
          <div className="scope">
            <button type="button" className="link" onClick={widen}>
              Widen to everything
            </button>
            <button
              type="button"
              className="link"
              onClick={() => {
                setOpen(true);
                requestAnimationFrame(() => box.current?.querySelector("select")?.focus());
              }}
            >
              Choose another scope
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
