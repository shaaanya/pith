"""Auto-created Home groups.

Notes that sit in no Home group ("loose") are clustered in CODE (embedding similarity, else shared shelf
and topic); the model only NAMES a cluster and never decides who is in it. Pith only ever adds: new groups
after the existing ones, new members at the end of groups it made itself. It never reorders, never removes
a note, never touches a group the user made or edited (`created_by = 'user'`). The write is revision-checked
and undoable in one step (`desk.undo_auto`).

Thresholds are cosine values for the embedding model in use; they are constants in one place because
models differ. Calibrated on nomic-embed-text with eval/notes/run_group_eval.py: notes on the same topic
sit near 0.57 cosine (median), different topics near 0.42; LINK 0.55 gave pure clusters, 0.50 started
merging topics, 0.45 merged nearly everything. Re-run it when the embedding model changes."""
from __future__ import annotations

import sys
from collections import Counter

import numpy as np

from pith.ids import new_id
from pith.providers.ports import ProviderError
from pith.retrieval import index, vectors
from pith.store import desk as desk_store

MIN_SIZE = 3          # fewest notes that make a group
LINK = 0.55           # merge two clusters while their average cosine is at least this
ATTACH = 0.68         # a loose note joins an auto group when it is this close to its centroid
MAX_NEW = 10          # new groups per run (naming is a model call each)
MAX_LOOSE = 1500      # newest loose notes considered; ponytail: O(n^2) clustering, ANN beyond this
AUTO_BATCH = 5        # automatic run after this many more loose notes than the last run left
TITLES = 8            # note titles shown to the model per group
SHELF_ICON = {"try": "terminal", "read": "book", "reference": "layers", "other": "bookmark",
              "watch": "compass", "listen": "compass", "play": "compass", "visit": "compass"}

_LOOSE = (" FROM knowledge_items k WHERE k.kind IN ('note','summary') AND k.deleted_at IS NULL"
          " AND k.id NOT IN (SELECT item_id FROM desk_group_items)"
          " AND NOT (k.kind='summary' AND EXISTS (SELECT 1 FROM knowledge_items n WHERE"
          " n.source_id=k.source_id AND n.kind='note' AND n.deleted_at IS NULL))")


def loose_count(conn) -> int:
    """How many live notes are in no group."""
    return conn.execute("SELECT COUNT(*)" + _LOOSE).fetchone()[0]


def cluster(mat: np.ndarray, min_size: int = MIN_SIZE, link: float = LINK) -> list[list[int]]:
    """Row indexes of unit vectors grouped by average-link agglomeration; clusters below `min_size`
    are dropped. Average cosine of two clusters = (sum_a . sum_b) / (|a| |b|)."""
    n = len(mat)
    if n < min_size:
        return []
    sums, size = mat.astype(np.float64).copy(), np.ones(n)
    members: list[list[int] | None] = [[i] for i in range(n)]
    sim = (sums @ sums.T)
    np.fill_diagonal(sim, -np.inf)
    while True:
        flat = int(np.argmax(sim))
        i, j = divmod(flat, n)
        if sim[i, j] < link:
            break
        sums[i] += sums[j]
        size[i] += size[j]
        members[i] += members[j]  # type: ignore[operator]
        members[j] = None
        sim[j, :] = sim[:, j] = -np.inf
        row = (sums @ sums[i]) / (size * size[i])
        row[[k for k in range(n) if members[k] is None]] = -np.inf
        row[i] = -np.inf
        sim[i, :] = sim[:, i] = row
    return [m for m in members if m and len(m) >= min_size]


def _top_topics(conn, ids: list[str]) -> dict[str, str]:
    """Each note's most widely used topic (ties by name): the label a rule-made group gets."""
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    best: dict[str, tuple] = {}
    for r in conn.execute(
            "SELECT it.item_id, t.name, (SELECT COUNT(*) FROM item_topics x WHERE x.topic_id=t.id) AS n"
            f" FROM item_topics it JOIN topics t ON t.id=it.topic_id WHERE it.item_id IN ({marks})", ids):
        key = (-r["n"], r["name"])
        if r["item_id"] not in best or key < best[r["item_id"]]:
            best[r["item_id"]] = key
    return {k: v[1] for k, v in best.items()}


def _prompt(titles: list[str]) -> list[dict]:
    lines = "\n".join(f"- {t}" for t in titles)
    return [{"role": "system", "content": (
        "You name a group of saved notes so the person can find it again. Answer on one line:\n"
        "<title, 2 to 4 words> | <what the group is, one short sentence> | <icon>\n"
        f"icon is one of: {', '.join(sorted(desk_store.ICONS))}.")},
        {"role": "user", "content": f"Notes in the group:\n{lines}"}]


def parse_name(text: str) -> tuple[str, str, str] | None:
    """(title, description, icon) from the model's one line, or None when it is unusable."""
    line = next((ln for ln in (text or "").splitlines() if ln.strip()), "")
    parts = [p.strip().strip("*\"'`") for p in line.split("|")]
    if len(parts) < 2 or not parts[0] or len(parts[0]) > 80:
        return None
    icon = parts[2].lower() if len(parts) > 2 else ""
    return parts[0], parts[1][:140], icon if icon in desk_store.ICONS else "bookmark"


def _name(backend, titles: list[str]) -> tuple[str, str, str, str] | None:
    if backend is None:
        return None
    try:
        got = parse_name(backend.generate(_prompt(titles[:TITLES]), max_tokens=60).text)
    except ProviderError:
        return None
    return (*got, "model") if got else None


def _rule_name(topic: str | None, shelf: str, shelf_names: dict[str, str], n: int) -> tuple:
    title = (topic or shelf_names.get(shelf) or shelf).strip()
    title = title[:1].upper() + title[1:]
    desc = f"{n} notes about {topic}" if topic else f"{n} notes from your {title} shelf"
    return title[:80], desc[:140], SHELF_ICON.get(shelf, "bookmark"), "rule"


def _vectors(s) -> dict[str, np.ndarray]:
    mid = index.active_model_id(s)
    if mid is None:
        return {}
    ids, mat = vectors.load(s.conn, mid, "item")
    return dict(zip(ids, mat))


def _centroid(vs) -> np.ndarray | None:
    if not vs:
        return None
    c = np.sum(vs, axis=0)
    n = float(np.linalg.norm(c))
    return c / n if n else None


def _attach(groups, origins, loose_ids, vec) -> dict[str, list[str]]:
    """Loose notes close to a group Pith made -> {group id: [note ids]} (appended at the end)."""
    cents = {}
    for g in groups:
        if origins[g["id"]] != "user":
            c = _centroid([vec[i] for i in g["item_ids"] if i in vec])
            if c is not None:
                cents[g["id"]] = c
    if not cents:
        return {}
    gids = list(cents)
    cmat = np.vstack([cents[g] for g in gids])
    out: dict[str, list[str]] = {}
    for iid in loose_ids:
        if iid in vec:
            sims = cmat @ vec[iid]
            k = int(np.argmax(sims))
            if sims[k] >= ATTACH:
                out.setdefault(gids[k], []).append(iid)
    return out


def _clusters(s, loose, vec) -> list[dict]:
    """Clusters of loose notes: embedding clusters for notes with a vector, shelf+topic for the rest."""
    conn = s.conn
    shelf = {r["id"]: r["shelf_id"] or "other" for r in loose}
    topic = _top_topics(conn, [r["id"] for r in loose])
    out = []
    with_vec = [r["id"] for r in loose if r["id"] in vec]
    if with_vec:
        for idx in cluster(np.vstack([vec[i] for i in with_vec])):
            out.append([with_vec[k] for k in idx])
    by_key: dict[tuple, list[str]] = {}
    for r in loose:
        if r["id"] not in vec and r["id"] in topic:
            by_key.setdefault((shelf[r["id"]], topic[r["id"]]), []).append(r["id"])
    out += [ids for ids in by_key.values() if len(ids) >= MIN_SIZE]
    out.sort(key=len, reverse=True)
    return [{"ids": ids,
             "topic": (Counter(topic[i] for i in ids if i in topic).most_common(1) or [(None, 0)])[0][0],
             "shelf": Counter(shelf[i] for i in ids).most_common(1)[0][0]} for ids in out]


def organize(s) -> dict:
    """One auto run. -> {"desk", "created", "added", "skipped", "egress"}. `skipped` = the desk changed under
    us (nothing written); `egress` names a remote model that was shown note titles. No model, no embeddings, no problem: it degrades to rules."""
    conn = s.conn
    snap = desk_store.read(conn)
    loose = conn.execute("SELECT k.id, k.title, k.shelf_id, k.extracted_by" + _LOOSE
                         + " ORDER BY k.created_at DESC LIMIT ?", (MAX_LOOSE,)).fetchall()
    total = loose_count(conn)
    vec = _vectors(s)
    groups = [desk_store.plain(g) for g in snap["groups"]]
    origins = {g["id"]: g["created_by"] for g in snap["groups"]}
    attached = _attach(groups, origins, [r["id"] for r in loose], vec)
    taken = {i for ids in attached.values() for i in ids}
    rest = [r for r in loose if r["id"] not in taken]
    titles = {r["id"]: r["title"] or "Untitled" for r in loose}
    shelf_names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM shelves")}
    room = min(MAX_NEW, desk_store.MAX_GROUPS - len(groups))
    backend = next((b for b in s.registry.chain("distill") if getattr(b, "type", "") != "heuristic"), None)
    local = getattr(backend, "locality", "local") == "local"
    verbatim = {r["id"] for r in loose if r["extracted_by"] == "verbatim"}
    egress: list[str] = []
    new = []
    for c in _clusters(s, rest, vec)[:max(room, 0)]:
        # same rule as shelf placement: a note kept verbatim never leaves the machine, so a remote model
        # does not get to see the titles of a cluster that contains one
        use = backend if local or not verbatim & set(c["ids"]) else None
        named = _name(use, [titles[i] for i in c["ids"]])
        if named and not local and backend.name not in egress:
            egress.append(backend.name)
        title, desc, icon, by = named or _rule_name(c["topic"], c["shelf"], shelf_names, len(c["ids"]))
        new.append({"id": f"auto-{new_id()}", "title": title, "description": desc, "icon": icon,
                    "focused": False, "item_ids": c["ids"]})
        origins[new[-1]["id"]] = by
        taken.update(c["ids"])
    if not attached and not new:
        desk_store.mark_checked(conn, total)
        return {"desk": snap, "created": 0, "added": 0, "skipped": False, "egress": egress}
    for g in groups:
        g["item_ids"] = g["item_ids"] + attached.get(g["id"], [])
    try:
        desk = desk_store.apply_auto(conn, snap, groups + new, origins, total - len(taken))
    except desk_store.ConflictError:
        return {"desk": desk_store.read(conn), "created": 0, "added": 0, "skipped": True, "egress": egress}
    return {"desk": desk, "created": len(new), "added": sum(len(v) for v in attached.values()),
            "skipped": False, "egress": egress}


def maybe_organize(s) -> None:
    """Automatic trigger, called after a note finishes processing. Runs once the queue is idle and
    AUTO_BATCH more loose notes exist than the last run left. Never raises."""
    try:
        busy = s.conn.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('pending','running')"
                              " AND kind='process'").fetchone()[0]  # a slow connector is not note work
        last = s.conn.execute("SELECT auto_loose FROM desk_state WHERE singleton=1").fetchone()[0]
        loose = loose_count(s.conn)
        if loose < last:  # the user filed notes themselves: the baseline follows the loose count down
            desk_store.mark_checked(s.conn, loose)
            last = loose
        if busy <= 1 and loose >= last + AUTO_BATCH:
            organize(s)
    except Exception as e:  # pylint: disable=broad-exception-caught  # grouping is optional
        print(f"auto-group: {type(e).__name__}: {e}", file=sys.stderr)
