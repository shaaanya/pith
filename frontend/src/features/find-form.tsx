import { useEffect, useRef } from "react";

/** The one finder box, shared by Search and Ask. `focusNow` pulls focus in once (a link asked for it). */
export function FindForm({
  mode,
  value,
  onChange,
  onSubmit,
  onCtrlEnter,
  focusNow,
}: {
  mode: "search" | "ask";
  value: string;
  onChange: (v: string) => void;
  onSubmit: () => void;
  onCtrlEnter?: () => void;
  focusNow: boolean;
}) {
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (focusNow) input.current?.focus();
  }, [focusNow]);

  return (
    <form
      role="search"
      className="find"
      style={{ marginBottom: 20 }}
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit();
      }}
    >
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" aria-hidden>
        <circle cx="11" cy="11" r="6" />
        <path d="M20 20l-4.5-4.5" />
      </svg>
      <input
        ref={input}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => {
          if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && onCtrlEnter) {
            e.preventDefault();
            onCtrlEnter();
          }
        }}
        type="search"
        enterKeyHint={mode === "ask" ? "send" : "search"}
        autoComplete="off"
        aria-label={mode === "ask" ? "Ask your saves" : "Search your saves"}
        placeholder={mode === "ask" ? "Ask a question about what you saved" : "Search a word, a tool, a number"}
      />
      <kbd aria-hidden>/</kbd>
    </form>
  );
}
