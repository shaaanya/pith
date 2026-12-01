import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Button, ErrorState } from "@/components/ui";
import { cleanTitle } from "@/lib/format";
import { useLibrary, useSearch } from "@/lib/queries";
import type { DeskGroup } from "@/lib/schemas";
import "./desk.css";

/** Make or edit a group: a name, a line of context, and which notes belong. */
export function GroupEditor({
  group,
  busy,
  onSave,
  onCancel,
}: {
  group?: DeskGroup;
  busy: boolean;
  onSave: (group: DeskGroup) => Promise<void>;
  onCancel: () => void;
}) {
  const [title, setTitle] = useState(group?.title ?? "");
  const [description, setDescription] = useState(group?.description ?? "");
  const [selected, setSelected] = useState(new Set(group?.item_ids ?? []));
  const [query, setQuery] = useState("");
  const [debounced, setDebounced] = useState("");
  const library = useLibrary({}, false);
  const search = useSearch(debounced, {});
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(query.trim()), 250);
    return () => clearTimeout(timer);
  }, [query]);
  const searching = debounced.length > 1;
  const candidates = useMemo(() => {
    const list: { id: string; title: string; type: string }[] = searching
      ? (search.data?.hits ?? []).flatMap((h) =>
          (h.note_id ?? (["note", "summary"].includes(h.kind) ? h.item_id : null))
            ? [{ id: (h.note_id ?? h.item_id)!, title: h.title, type: "note" }]
            : [],
        )
      : (library.data?.pages.flatMap((p) => p.items) ?? []).map((i) => ({ id: i.id, title: i.title, type: i.type ?? i.kind }));
    return [...new Map(list.map((i) => [i.id, i])).values()];
  }, [searching, search.data, library.data]);
  const currentQuery = searching ? search : library;
  const waitingForSearch = query.trim() !== debounced || (searching && (search.isFetching || search.isPlaceholderData));
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!title.trim() || busy) return;
    const item_ids = [
      ...(group?.item_ids ?? []).filter((id) => selected.has(id)),
      ...[...selected].filter((id) => !group?.item_ids.includes(id)),
    ];
    await onSave({
      id: group?.id ?? crypto.randomUUID(),
      title: title.trim(),
      description: description.trim(),
      icon: group?.icon ?? "bookmark",
      focused: group?.focused ?? false,
      created_by: group?.created_by ?? "user",
      item_ids,
      items: group?.items ?? [],
    });
  }
  return (
    <form className="desk-editor" onSubmit={(e) => void submit(e)}>
      <div className="desk-editor-body">
        <label htmlFor="desk-group-name">
          Group name
          <input
            id="desk-group-name"
            data-initial-focus
            required
            maxLength={80}
            autoComplete="off"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            disabled={busy}
          />
        </label>
        <label htmlFor="desk-group-description">
          A little context <span className="desk-muted">(optional)</span>
          <input
            id="desk-group-description"
            maxLength={140}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            disabled={busy}
          />
        </label>
        <fieldset disabled={busy}>
          <legend>Items in this group · {selected.size} selected</legend>
          <p className="desk-muted">Mix any kinds of knowledge. Removing an item here keeps it in your library.</p>
          {selected.size > 0 && (
            <details className="desk-selected">
              <summary>Selected items ({selected.size})</summary>
              {[...selected].map((id) => (
                <label className="desk-membership-row" key={id}>
                  <input type="checkbox" checked onChange={() => setSelected((old) => new Set([...old].filter((x) => x !== id)))} />
                  <span>
                    {group?.items.find((i) => i.id === id)?.title ?? candidates.find((i) => i.id === id)?.title ?? `Saved note ${id}`}
                  </span>
                </label>
              ))}
            </details>
          )}
          <label htmlFor="desk-find-items">
            Find items
            <input
              id="desk-find-items"
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search your saved knowledge"
            />
          </label>
          {currentQuery.isError && <ErrorState error={currentQuery.error} retry={() => void currentQuery.refetch()} />}
          {(currentQuery.isPending || waitingForSearch) && <p className="desk-muted">Loading saved knowledge…</p>}
          <div className="desk-membership-list">
            {(waitingForSearch ? [] : candidates).map((item) => (
              <label className="desk-membership-row" key={item.id}>
                <input
                  type="checkbox"
                  checked={selected.has(item.id)}
                  onChange={(e) =>
                    setSelected((old) => {
                      const next = new Set(old);
                      if (e.target.checked) next.add(item.id);
                      else next.delete(item.id);
                      return next;
                    })
                  }
                />
                <span>
                  {cleanTitle(item.title)}
                  <small>{item.type}</small>
                </span>
              </label>
            ))}
          </div>
          {!currentQuery.isPending && !waitingForSearch && candidates.length === 0 && (
            <p className="desk-muted">
              {searching ? "No matching saved knowledge. Try another word." : "No saved knowledge yet. Save a source to get started."}
            </p>
          )}
          {!searching && library.hasNextPage && (
            <Button disabled={library.isFetchingNextPage} onClick={() => void library.fetchNextPage()}>
              Load more saved knowledge
            </Button>
          )}
          {searching && <p className="desk-muted">Top matching saved notes. Refine your search to find another item.</p>}
        </fieldset>
      </div>
      <footer className="desk-editor-footer">
        <button type="button" className="desk-quiet" onClick={onCancel}>
          Cancel
        </button>
        <button className="desk-primary" type="submit" disabled={!title.trim() || busy}>
          {busy ? "Saving…" : "Save group"}
        </button>
      </footer>
    </form>
  );
}
