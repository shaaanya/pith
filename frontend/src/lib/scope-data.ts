import { ApiError } from "@/lib/api";
import { cleanTitle } from "@/lib/format";
import { useDesk, useItem, useShelves, useTopics } from "@/lib/queries";
import type { Names, Scope } from "@/lib/scope";

/** What the scope's ids resolve to, plus the lists the pickers offer. `names.x === null` means the thing is gone. */
export function useScopeData(scope: Scope) {
  const shelves = useShelves();
  const desk = useDesk();
  const topics = useTopics();
  const note = useItem(scope.ids.length === 1 ? (scope.ids[0] ?? "") : "");

  const gone = note.error instanceof ApiError && note.error.status === 404;
  const names: Names = {
    shelf: !scope.shelf || !shelves.data ? undefined : (shelves.data.shelves.find((s) => s.id === scope.shelf)?.name ?? null),
    group: !scope.group || !desk.data ? undefined : (desk.data.groups.find((g) => g.id === scope.group)?.title ?? null),
    topic: !scope.topic || !topics.data ? undefined : topics.data.some((t) => t.name === scope.topic) || null,
    note: gone ? null : note.data ? cleanTitle(note.data.title) : undefined,
  };
  const checking =
    (!!scope.shelf && shelves.isPending) ||
    (!!scope.group && desk.isPending) ||
    (!!scope.topic && topics.isPending) ||
    (scope.ids.length === 1 && note.isPending);
  return { names, checking, shelves: shelves.data?.shelves ?? [], groups: desk.data?.groups ?? [], topics: topics.data ?? [] };
}
