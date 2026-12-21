import { ChevronRight, Search } from "lucide-react";
import { useEffect, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router";

/** Shared page parts from mock B: the trail is the title, a visible finder, doors, a plain-text switch. */
export type Crumb = { label: string; to: string };

/**
 * The trail IS the page title ("Home / Library / Try"): ancestors are muted links, the current page is the h1.
 * `small` is for a note, whose own title is the article heading: only the ancestors show, as a quiet trail.
 */
export function Crumbs({ trail, title, small = false, sub }: { trail: Crumb[]; title?: string; small?: boolean; sub?: ReactNode }) {
  useEffect(() => {
    if (title) document.title = `${title} · Pith`;
  }, [title]);
  return (
    <>
      <nav className={`crumbs${small ? "" : " ct"}`} aria-label="Breadcrumbs">
        <ol>
          {trail.map((c) => (
            <li key={c.to + c.label}>
              <Link to={c.to}>
                <span>{c.label}</span>
              </Link>
            </li>
          ))}
          {!small && title && (
            <li>
              <h1 id="page-title" tabIndex={-1} aria-current="page">
                {title}
              </h1>
            </li>
          )}
        </ol>
      </nav>
      {sub && <p className="sub">{sub}</p>}
    </>
  );
}

/** The one search box: Home, Search and Ask all use it. */
export function Finder({
  value,
  onChange,
  onSubmit,
  label,
  placeholder,
  busy,
  action,
}: {
  value: string;
  onChange: (v: string) => void;
  onSubmit: (v: string) => void;
  label: string;
  placeholder: string;
  busy?: boolean;
  /** A visible submit button, where Enter alone is not obvious. */
  action?: string;
}) {
  return (
    <form
      className="find"
      role="search"
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        onSubmit(value.trim());
      }}
    >
      <Search size={20} aria-hidden />
      <input
        id="finder"
        type="search"
        name="q"
        aria-label={label}
        aria-busy={busy}
        placeholder={placeholder}
        value={value}
        autoComplete="off"
        onChange={(e) => onChange(e.target.value)}
      />
      {action ? <button type="submit">{action}</button> : <kbd aria-hidden>/</kbd>}
    </form>
  );
}

/** A soft card that leads somewhere. */
export function Door({
  to,
  icon,
  title,
  desc,
  meta,
  tone,
}: {
  to: string;
  icon?: ReactNode;
  title: string;
  desc?: string;
  meta?: string;
  tone?: "needs";
}) {
  return (
    <Link className={`dd${tone ? ` ${tone}` : ""}`} to={to}>
      {icon && <span className="ico">{icon}</span>}
      <span style={{ minWidth: 0 }}>
        <span className="dt">{title}</span>
        {desc && <p>{desc}</p>}
        {meta && <em>{meta}</em>}
      </span>
      <ChevronRight className="chev" size={18} aria-hidden />
    </Link>
  );
}

/** A titled block of a settings-like page. The title can take focus when a link lands on it. */
export const Section = ({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) => (
  <section className="mt-10 border-t border-hair pt-6">
    <h2 tabIndex={-1} className="font-serif text-[22px] leading-tight font-normal">
      {title}
    </h2>
    {hint && <p className="mt-0.5 mb-4 max-w-[60ch] text-[13.5px] text-mut">{hint}</p>}
    {children}
  </section>
);
