import { BookOpen, Bookmark, Compass, Database, Layers, Terminal } from "lucide-react";
import { useRef, useState, useSyncExternalStore } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router";
import { DeskDialog } from "@/components/desk-dialog";
import { Crumbs, Door } from "@/components/page";
import { ErrorState, Skeleton } from "@/components/ui";
import { useToast } from "@/components/toast";
import { ApiError, offlineStore } from "@/lib/api";
import { cleanTitle, when } from "@/lib/format";
import { useDesk, useOrganizeDesk, useSaveDesk, useUndoAutoDesk } from "@/lib/queries";
import type { Desk as DeskData, DeskGroup } from "@/lib/schemas";
import { GroupEditor } from "./group-editor";
import "./desk.css";

/** What a save needs: the revision it was read at and the groups to write. */
type DeskState = Pick<DeskData, "revision" | "groups">;

export const groupIcons: Record<string, typeof Bookmark> = {
  bookmark: Bookmark,
  database: Database,
  terminal: Terminal,
  book: BookOpen,
  compass: Compass,
  layers: Layers,
};

/** Groups are saved with the revision they were read at; this is the one place that writes them. */
function useDeskActions() {
  const desk = useDesk();
  const save = useSaveDesk();
  const autoOrganize = useOrganizeDesk();
  const autoUndo = useUndoAutoDesk();
  const offline = useSyncExternalStore(offlineStore.subscribe, offlineStore.get);
  const toast = useToast();
  const [undo, setUndo] = useState<DeskState | null>(null);
  const saving = useRef(false);
  const conflict = save.error instanceof ApiError && save.error.status === 409;

  async function organize(next: DeskGroup[], announcement: string, keepUndo = true, base: DeskState | undefined = desk.data) {
    if (!base || saving.current) return false;
    saving.current = true;
    try {
      const result = await save.mutateAsync({ revision: base.revision, groups: next });
      setUndo(keepUndo ? { revision: result.revision, groups: base.groups } : null);
      toast(announcement);
      return true;
    } catch {
      return false;
    } finally {
      saving.current = false;
    }
  }
  async function organizeNew() {
    if (saving.current) return;
    saving.current = true;
    try {
      const r = await autoOrganize.mutateAsync();
      setUndo(null); // Pith's own undo takes over
      toast(
        r.skipped
          ? "The desk changed while organizing. Try again."
          : r.created + r.added === 0
            ? "Nothing new to organize."
            : [
                r.created ? `${r.created} new ${r.created === 1 ? "group" : "groups"}` : "",
                r.added ? `${r.added} ${r.added === 1 ? "note" : "notes"} added to existing groups` : "",
              ]
                .filter(Boolean)
                .join(", ") + ".",
      );
    } catch (e) {
      toast(e instanceof Error ? e.message : "Could not organize your groups.");
    } finally {
      saving.current = false;
    }
  }
  async function undoOrganize() {
    if (!desk.data || saving.current) return;
    saving.current = true;
    try {
      await autoUndo.mutateAsync(desk.data.revision);
      toast("Pith's grouping undone.");
    } catch (e) {
      toast(e instanceof Error ? e.message : "Could not undo.");
      void desk.refetch();
    } finally {
      saving.current = false;
    }
  }
  return { desk, save, autoOrganize, autoUndo, offline, undo, setUndo, conflict, organize, organizeNew, undoOrganize };
}
type Actions = ReturnType<typeof useDeskActions>;

function SaveError({ a, onReload }: { a: Actions; onReload: () => void }) {
  if (!a.save.isError) return null;
  return (
    <div role="alert" className="desk-error">
      <p>{a.save.error instanceof Error ? a.save.error.message : "Could not save your groups."}</p>
      {a.conflict && <p>Your changes have not been saved. Load the latest groups, then apply them again.</p>}
      {a.conflict && (
        <button className="desk-quiet" onClick={onReload}>
          Load latest groups
        </button>
      )}
    </div>
  );
}

function EditorDialog({ group, a, onClose, opener }: { group?: DeskGroup; a: Actions; onClose: () => void; opener: HTMLElement | null }) {
  const base = useRef(a.desk.data).current;
  async function saveGroup(g: DeskGroup) {
    if (!base) return;
    const next = base.groups.some((x) => x.id === g.id) ? base.groups.map((x) => (x.id === g.id ? g : x)) : [...base.groups, g];
    if (await a.organize(next, `${g.title} saved.`, true, base)) onClose();
  }
  return (
    <DeskDialog title={group ? "Edit group" : "New group"} opener={opener} onClose={onClose}>
      <SaveError
        a={a}
        onReload={() => {
          onClose();
          a.setUndo(null);
          a.save.reset();
          void a.desk.refetch();
        }}
      />
      <GroupEditor group={group} busy={a.save.isPending || a.conflict} onSave={saveGroup} onCancel={onClose} />
    </DeskDialog>
  );
}

const noteCount = (n: number) => `${n} ${n === 1 ? "note" : "notes"}`;

/** Library → Groups: every group as a door. New group, Organize and Arrange are quiet text, not a toolbar. */
export function GroupsView() {
  const a = useDeskActions();
  const [editing, setEditing] = useState<{ group?: DeskGroup } | null>(null);
  const [arranging, setArranging] = useState(false);
  const opener = useRef<HTMLElement | null>(null);
  if (a.desk.isPending) return <Skeleton className="mt-6 h-24 w-full" />;
  if (a.desk.isError) return <ErrorState error={a.desk.error} retry={() => void a.desk.refetch()} />;
  const groups = a.desk.data?.groups ?? [];
  const loose = a.desk.data?.loose_count ?? 0;
  function move(group: DeskGroup, direction: -1 | 1) {
    const next = [...groups];
    const i = next.findIndex((g) => g.id === group.id);
    const j = i + direction;
    if (i < 0 || j < 0 || j >= next.length) return;
    [next[i], next[j]] = [next[j]!, next[i]!];
    void a.organize(next, `${group.title} moved ${direction < 0 ? "up" : "down"}.`);
  }
  return (
    <>
      <SaveError a={a} onReload={() => (a.save.reset(), void a.desk.refetch())} />
      {groups.length === 0 ? (
        <p className="sub">Make a group around a question, a weekend, or something you are exploring.</p>
      ) : (
        <div className="mt-6">
          {groups.map((g, i) => {
            const Icon = groupIcons[g.icon] ?? Bookmark;
            return (
              <div key={g.id}>
                <Door
                  to={`/group/${g.id}`}
                  icon={<Icon size={22} aria-hidden />}
                  title={g.title}
                  desc={g.description || undefined}
                  meta={`${noteCount(g.items.length)}${g.created_by !== "user" ? " · grouped by Pith" : ""}`}
                />
                {arranging && (
                  <div className="qa" style={{ marginTop: -4, marginBottom: 12 }}>
                    <button type="button" disabled={a.save.isPending || i === 0} aria-label={`Move ${g.title} up`} onClick={() => move(g, -1)}>
                      Move up
                    </button>
                    <button
                      type="button"
                      disabled={a.save.isPending || i === groups.length - 1}
                      aria-label={`Move ${g.title} down`}
                      onClick={() => move(g, 1)}
                    >
                      Move down
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
      {loose > 0 && groups.length > 0 && (
        <p className="sub" data-testid="loose-count">
          {noteCount(loose)} {loose === 1 ? "is" : "are"} in no group yet.
        </p>
      )}
      <div className="qa">
        <button
          type="button"
          onClick={(e) => {
            opener.current = e.currentTarget;
            setEditing({});
          }}
        >
          New group
        </button>
        <button type="button" disabled={a.autoOrganize.isPending || a.save.isPending || a.offline} onClick={() => void a.organizeNew()}>
          {a.autoOrganize.isPending ? "Organizing…" : "Organize"}
        </button>
        {groups.length > 1 && (
          <button type="button" aria-pressed={arranging} onClick={() => setArranging((v) => !v)}>
            {arranging ? "Finish arranging" : "Arrange"}
          </button>
        )}
        {a.desk.data?.can_undo_auto && !a.undo && (
          <button type="button" disabled={a.autoUndo.isPending || a.offline} onClick={() => void a.undoOrganize()}>
            Undo Pith&apos;s grouping
          </button>
        )}
        {a.undo && (
          <button
            type="button"
            disabled={a.save.isPending || a.conflict}
            onClick={() => void a.organize(a.undo!.groups, "Last change undone.", false, a.undo!)}
          >
            Undo last change
          </button>
        )}
      </div>
      {editing && <EditorDialog group={editing.group} a={a} opener={opener.current} onClose={() => setEditing(null)} />}
    </>
  );
}

const FIRST = 5;

/** One group: its notes as quiet rows, five at a time. Edit, keep on Home, and remove sit below, in plain words. */
export function GroupPage() {
  const { id } = useParams();
  const nav = useNavigate();
  const a = useDeskActions();
  const [shown, setShown] = useState(FIRST);
  const [editing, setEditing] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const opener = useRef<HTMLElement | null>(null);
  if (a.desk.isPending) return <Skeleton className="h-10 w-72" />;
  if (a.desk.isError) return <ErrorState error={a.desk.error} retry={() => void a.desk.refetch()} />;
  const group = a.desk.data?.groups.find((g) => g.id === id);
  if (!group) return <Navigate to="/library" replace />;
  const base = a.desk.data!;
  const trail = [
    { label: "Home", to: "/" },
    { label: group.title, to: `/group/${group.id}` },
  ];
  const left = group.items.length - shown;
  return (
    <>
      <Crumbs trail={[{ label: "Home", to: "/" }]} title={group.title} sub={group.description || undefined} />
      <SaveError a={a} onReload={() => (a.save.reset(), void a.desk.refetch())} />
      {group.items.length === 0 ? (
        <p className="sub mt-6">Nothing in this group yet.</p>
      ) : (
        <div className="rows">
          {group.items.slice(0, shown).map((item) => (
            <div className="row" key={item.id}>
              <Link className="grow" to={`/note/${item.id}`} state={{ trail }}>
                <h3>{cleanTitle(item.title)}</h3>
                <div className="m">
                  {item.type ?? item.kind} · {when(item.created_at)}
                </div>
              </Link>
            </div>
          ))}
        </div>
      )}
      {left > 0 && (
        <button type="button" className="link" onClick={() => setShown((n) => n + 10)}>
          {left} more
        </button>
      )}
      {shown > FIRST && left <= 0 && (
        <button type="button" className="link" onClick={() => setShown(FIRST)}>
          Show fewer
        </button>
      )}
      <div className="qa">
        <button
          type="button"
          onClick={(e) => {
            opener.current = e.currentTarget;
            setEditing(true);
          }}
        >
          Edit group
        </button>
        <button
          type="button"
          disabled={a.save.isPending || a.conflict}
          onClick={() =>
            void a.organize(
              base.groups.map((g) => (g.id === group.id ? { ...g, focused: !g.focused } : g)),
              `${group.title} ${group.focused ? "no longer kept" : "kept"} on Home.`,
            )
          }
        >
          {group.focused ? "Stop keeping on Home" : "Keep on Home"}
        </button>
        <Link to={`/search?mode=ask&group=${encodeURIComponent(group.id)}&focus=1`}>Ask about this group</Link>
        <button type="button" onClick={() => setConfirm(true)}>
          Remove group
        </button>
      </div>
      {confirm && (
        <div className="focus" style={{ marginTop: 16 }} role="group" aria-label="Remove this group?">
          <p className="why" style={{ marginTop: 0 }}>
            Remove “{group.title}”? Its notes stay in your library.
          </p>
          <div className="acts" style={{ marginTop: 16 }}>
            <button
              type="button"
              className="btn"
              disabled={a.save.isPending || a.conflict}
              onClick={() =>
                void a
                  .organize(
                    base.groups.filter((g) => g.id !== group.id),
                    `${group.title} removed. Its notes are still in your library.`,
                    false,
                  )
                  .then((ok) => ok && nav("/library", { replace: true }))
              }
            >
              Remove group
            </button>
            <button type="button" className="btn ghost" onClick={() => setConfirm(false)}>
              Keep it
            </button>
          </div>
        </div>
      )}
      {editing && <EditorDialog group={group} a={a} opener={opener.current} onClose={() => setEditing(false)} />}
    </>
  );
}
