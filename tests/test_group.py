"""Auto-created Home groups: code clusters, the model only names, user arrangement is never disturbed."""
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from pith.dashboard.server import make_server
from pith.domain.models import Candidate
from pith.pipeline import group as grouping
from pith.providers.ports import GenResult
from pith.retrieval import vectors
from pith.store import desk, knowledge, shelves
from test_dashboard import Client
from test_desk import group as user_group

DIM = 16


class Emb:  # pylint: disable=too-few-public-methods  # the port has one method
    """Embedder stub: only its model id matters (vectors are stored directly)."""

    name, locality = "syn", "local"

    def embed(self, texts):
        """Port method; unused because tests store vectors themselves."""
        return SimpleNamespace(model_id="syn", vectors=[[1.0] + [0.0] * (DIM - 1)] * len(texts))


class Namer:  # pylint: disable=too-few-public-methods  # the port has one method
    """Text backend stub answering with a fixed line."""

    type, name = "fake", "fake"

    def __init__(self, answer, locality="local"):
        self.answer, self.locality, self.prompts = answer, locality, []

    def generate(self, messages, **_):
        """Record the prompt, answer the fixed line."""
        self.prompts.append(messages)
        return GenResult(self.answer, "fake-1", "fake")


def vec(axis, noise=0.0, seed=0):
    """A unit vector near basis `axis`."""
    v = np.zeros(DIM, dtype=np.float32)
    v[axis] = 1.0
    v += np.random.default_rng(seed).normal(0, noise, DIM).astype(np.float32)
    return v / np.linalg.norm(v)


def add(svc, title, axis=None, seed=0, shelf=None, topic=None, by="test"):
    """A note, optionally with a vector near `axis`, a shelf and a top topic."""
    (iid,) = knowledge.save_items(svc.conn, None, [Candidate(kind="note", title=title, body="Text")],
                                  by, [])
    if axis is not None:
        vectors.put(svc.conn, "item", [iid], "syn", [vec(axis, 0.05, seed)])
    if shelf:
        shelves.set_placement(svc.conn, iid, shelf, "model", "t")
    if topic:
        svc.conn.execute("INSERT OR IGNORE INTO topics(id,name) VALUES (?,?)", (topic, topic))
        svc.conn.execute("INSERT INTO item_topics(item_id, topic_id) VALUES (?,?)", (iid, topic))
    return iid


@pytest.fixture(name="embed")
def embed_fixture(svc, use_embedder):
    """Route the embed task to the stub."""
    return use_embedder(svc, Emb())


def route_namer(svc, monkeypatch, namer):
    """Make `namer` the only text backend."""
    monkeypatch.setattr(svc.registry, "chain", lambda task: [namer] if task == "distill" else [])


def by_origin(d):
    """{group id: created_by}."""
    return {g["id"]: g["created_by"] for g in d["groups"]}


def test_cluster_is_pure_and_drops_small_groups():
    """Three tight topics come out as three clusters; two strays and a pair stay out."""
    rows = [vec(a, 0.05, i) for a in (0, 1, 2) for i in range(4)]
    rows += [vec(3, 0.05, 1), vec(4, 0.05, 2), vec(5, 0.05, 1), vec(5, 0.05, 2)]
    got = sorted(sorted(c) for c in grouping.cluster(np.vstack(rows)))
    assert got == [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9, 10, 11]]


def test_organize_makes_groups_named_by_the_model_and_membership_by_code(svc, embed, monkeypatch):
    """Clusters become model-named groups; a bad icon falls back; singletons stay loose."""
    a = [add(svc, f"Postgres tip {i}", 0, i) for i in range(4)]
    b = [add(svc, f"Sourdough {i}", 1, i) for i in range(3)]
    lone = add(svc, "Lonely", 7)
    namer = Namer("**Cooking & baking** | Bread and starter notes | spatula")
    route_namer(svc, monkeypatch, namer)
    out = grouping.organize(svc)
    assert (out["created"], out["added"], out["skipped"]) == (2, 0, False)
    groups = out["desk"]["groups"]
    assert sorted(len(g["item_ids"]) for g in groups) == [3, 4]
    assert {tuple(sorted(g["item_ids"])) for g in groups} == {tuple(sorted(a)), tuple(sorted(b))}
    assert all(g["title"] == "Cooking & baking" and g["icon"] == "bookmark" and g["created_by"] == "model"
               for g in groups)
    assert lone not in {i for g in groups for i in g["item_ids"]}
    assert "Postgres tip" in str(namer.prompts[0]) or "Sourdough" in str(namer.prompts[0])


def test_remote_model_never_sees_titles_of_a_verbatim_note(svc, embed, monkeypatch):
    """Same rule as shelf placement: a cluster holding a verbatim note is named by rules, not a remote model;
    an ordinary cluster may use it and the run reports the egress."""
    for i in range(3):
        add(svc, f"typed by hand {i}", 0, i, topic="diary", by="verbatim")
    for i in range(3):
        add(svc, f"article {i}", 1, i, topic="news")
    namer = Namer("News digest | Articles | book", locality="remote")
    route_namer(svc, monkeypatch, namer)
    out = grouping.organize(svc)
    by_title = {g["title"]: g["created_by"] for g in out["desk"]["groups"]}
    assert by_title == {"Diary": "rule", "News digest": "model"}
    assert len(namer.prompts) == 1 and "typed by hand" not in str(namer.prompts)
    assert out["egress"] == ["fake"]


def test_no_model_names_groups_by_rule(svc, embed):
    """No text backend: groups are still made, named after the top topic, marked 'rule'."""
    for i in range(3):
        add(svc, f"Rust note {i}", 2, i, shelf="try", topic="rust")
    out = grouping.organize(svc)
    (g,) = out["desk"]["groups"]
    assert (g["title"], g["created_by"], g["icon"]) == ("Rust", "rule", "terminal")


def test_no_embedder_falls_back_to_shelf_and_topic(svc, use_embedder):
    """Without embeddings: same shelf + same top topic, at least MIN_SIZE."""
    use_embedder(svc, None)
    for i in range(3):
        add(svc, f"Kube {i}", shelf="try", topic="kubernetes")
    add(svc, "Kube other shelf", shelf="read", topic="kubernetes")
    add(svc, "No topic")
    out = grouping.organize(svc)
    (g,) = out["desk"]["groups"]
    assert g["title"] == "Kubernetes" and len(g["item_ids"]) == 3


def test_mixed_vectors_and_topics(svc, embed):
    """Notes with no vector still group by topic while vectored notes cluster by meaning."""
    for i in range(3):
        add(svc, f"vec {i}", 0, i)
    for i in range(3):
        add(svc, f"plain {i}", shelf="read", topic="essays")
    assert grouping.organize(svc)["created"] == 2


def test_embedder_down_still_organizes(svc, use_embedder):
    """A failing embedder means no vectors, never an error."""
    class Down:  # pylint: disable=too-few-public-methods  # stub
        """Embedder that always fails."""

        def embed(self, _):
            """Port method."""
            raise RuntimeError("ollama down")
    use_embedder(svc, Down())
    for i in range(3):
        add(svc, f"n{i}", shelf="try", topic="x")
    assert grouping.organize(svc)["created"] == 1


def test_user_groups_are_never_touched_and_auto_groups_only_grow(svc, embed):
    """A loose note near a user group stays loose; near an auto group it is appended; order is kept."""
    mine = [add(svc, f"mine {i}", 3, i) for i in range(3)]
    desk.replace(svc.conn, {"revision": 0, "groups": [user_group("mine", mine)]})
    members = [add(svc, f"auto {i}", 0, i) for i in range(3)]
    grouping.organize(svc)
    near_user, near_auto = add(svc, "near mine", 3, 9), add(svc, "near auto", 0, 9)
    out = grouping.organize(svc)
    by_id = {g["id"]: g for g in out["desk"]["groups"]}
    assert by_id["mine"]["item_ids"] == mine and by_id["mine"]["created_by"] == "user"
    auto = next(g for g in by_id.values() if g["created_by"] != "user")
    assert auto["item_ids"] == members + [near_auto]
    assert near_user not in {i for g in by_id.values() for i in g["item_ids"]}
    assert out["added"] == 1 and out["created"] == 0


def test_stable_when_one_note_is_added(svc, embed):
    """Adding one note changes no existing group id, title or membership order."""
    for a in (0, 1):
        for i in range(3):
            add(svc, f"t{a}-{i}", a, i)
    before = grouping.organize(svc)["desk"]
    add(svc, "one more", 0, 8)
    after = grouping.organize(svc)["desk"]
    assert [(g["id"], g["title"]) for g in before["groups"]] == [(g["id"], g["title"]) for g in after["groups"]]
    for old, new in zip(before["groups"], after["groups"]):
        assert new["item_ids"][:len(old["item_ids"])] == old["item_ids"]


def test_stale_revision_writes_nothing(svc, embed):
    """If the desk changed after the snapshot, Pith's write is refused whole."""
    for i in range(3):
        add(svc, f"n{i}", 0, i)
    snap = desk.read(svc.conn)
    desk.replace(svc.conn, {"revision": 0, "groups": [user_group("x")]})
    with pytest.raises(desk.ConflictError):
        desk.apply_auto(svc.conn, snap, [], {}, 0)
    assert [g["id"] for g in desk.read(svc.conn)["groups"]] == ["x"]


def test_user_edit_flips_origin_but_moving_does_not(svc, embed):
    """Rename/membership change -> user; reordering groups or focusing keeps Pith's."""
    for a in (0, 1):
        for i in range(3):
            add(svc, f"t{a}-{i}", a, i)
    d = grouping.organize(svc)["desk"]
    g1, g2 = d["groups"]
    plain = [desk.plain(g) for g in d["groups"]]
    moved = desk.replace(svc.conn, {"revision": d["revision"], "groups": [plain[1], {**plain[0], "focused": True}]})
    assert by_origin(moved) == {g1["id"]: g1["created_by"], g2["id"]: g2["created_by"]}
    plain = [desk.plain(g) for g in moved["groups"]]
    plain[0] = {**plain[0], "title": "Mine now"}
    renamed = desk.replace(svc.conn, {"revision": moved["revision"], "groups": plain})
    assert by_origin(renamed)[plain[0]["id"]] == "user" and by_origin(renamed)[plain[1]["id"]] != "user"


def test_undo_auto_restores_the_desk_exactly(svc, embed):
    """One undo returns the pre-run groups, with origins; any later change makes it unavailable."""
    mine = [add(svc, f"m{i}", 3, i) for i in range(3)]
    d0 = desk.replace(svc.conn, {"revision": 0, "groups": [user_group("mine", mine)]})
    for i in range(3):
        add(svc, f"a{i}", 0, i)
    ran = grouping.organize(svc)["desk"]
    assert ran["can_undo_auto"] and len(ran["groups"]) == 2
    back = desk.undo_auto(svc.conn, ran["revision"], grouping.loose_count(svc.conn))
    assert [(g["id"], g["item_ids"], g["created_by"]) for g in back["groups"]] == [
        (g["id"], g["item_ids"], g["created_by"]) for g in d0["groups"]]
    assert back["can_undo_auto"] is False
    ran = grouping.organize(svc)["desk"]
    desk.replace(svc.conn, {"revision": ran["revision"], "groups": [desk.plain(g) for g in ran["groups"]]})
    assert desk.read(svc.conn)["can_undo_auto"] is False


def test_auto_trigger_waits_for_a_batch_and_does_not_repeat(svc, embed):
    """No run below AUTO_BATCH loose notes; after a run that found nothing, no re-run until more arrive."""
    for i in range(4):
        add(svc, f"far {i}", i, i)  # four unrelated notes: nothing clusters
    grouping.maybe_organize(svc)
    assert desk.read(svc.conn)["revision"] == 0
    add(svc, "far 5", 5)
    grouping.maybe_organize(svc)  # runs, finds nothing, remembers 5
    for i in range(3):
        add(svc, f"close {i}", 6, i)
    grouping.maybe_organize(svc)  # 8 loose < 5 + 5: waits
    assert desk.read(svc.conn)["groups"] == []
    for i in range(2):
        add(svc, f"close b{i}", 6, 5 + i)
    grouping.maybe_organize(svc)  # 10 loose: runs
    assert len(desk.read(svc.conn)["groups"]) == 1


def test_baseline_follows_the_loose_count_down(svc, embed):
    """Notes the user filed themselves lower the baseline, so automatic runs keep working."""
    ids = [add(svc, f"far {i}", i, i) for i in range(6)]
    grouping.maybe_organize(svc)  # nothing clusters; baseline = 6
    desk.replace(svc.conn, {"revision": 0, "groups": [user_group("mine", ids)]})  # loose is now 0
    add(svc, "next note", 8)
    grouping.maybe_organize(svc)  # 1 loose < baseline 6: baseline drops to 1
    for i in range(5):
        add(svc, f"close {i}", 9, i)  # 6 loose = 1 + 5: runs (it would wait for 11 without the fix)
    grouping.maybe_organize(svc)
    assert len(desk.read(svc.conn)["groups"]) == 2


def test_naming_is_validated():
    """Unusable answers are rejected; long descriptions are cut; unknown icons fall back."""
    assert grouping.parse_name("") is None
    assert grouping.parse_name("just a title") is None
    assert grouping.parse_name("x" * 81 + " | d | book") is None
    assert grouping.parse_name("Rust | " + "d" * 200 + " | BOOK") == ("Rust", "d" * 140, "book")
    assert grouping.parse_name("Rust | d | nope")[2] == "bookmark"


def test_http_organize_and_undo_and_patch_echo(svc, embed):
    """The route returns the new desk; the client may echo created_by back in PATCH; undo works."""
    for i in range(3):
        add(svc, f"n{i}", 0, i)
    srv = make_server(svc, port=0, token="t0ken")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = Client(srv, "t0ken")
        st, out, _ = c.req("POST", "/api/desk/organize", {})
        assert st == 200 and out["created"] == 1
        d = out["desk"]
        st, saved, _ = c.req("PATCH", "/api/desk", {"revision": d["revision"], "groups": [
            {k: v for k, v in g.items() if k != "items"} for g in d["groups"]]})
        assert st == 200 and saved["groups"][0]["created_by"] == "rule"  # echoed key accepted, unchanged
        # the whole GET body can be sent back as is (read-only can_undo_auto is ignored)
        again = c.req("PATCH", "/api/desk", {**saved, "groups": [
            {k: v for k, v in g.items() if k != "items"} for g in saved["groups"]]})
        assert again[0] == 200
        assert c.req("POST", "/api/desk/undo-auto", {"revision": saved["revision"]})[0] == 409
        for i in range(3):
            add(svc, f"m{i}", 3, i)
        st, out, _ = c.req("POST", "/api/desk/organize", {})
        assert out["created"] == 1
        st, undone, _ = c.req("POST", "/api/desk/undo-auto", {"revision": out["desk"]["revision"]})
        assert st == 200 and undone["can_undo_auto"] is False
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_pending_connector_job_does_not_block_the_auto_trigger(svc, embed):
    """`busy` counts note jobs only: a slow plugin must not stop automatic grouping."""
    from pith.store import deliveries
    for i in range(5):
        add(svc, f"far {i}", i, i)
    me = svc.inbox.submit(adapter="cli", text="the note being processed").id
    svc.conn.execute("UPDATE jobs SET state='running' WHERE inbox_id=?", (me,))
    other = svc.inbox.submit(adapter="cli", text="another note").id
    svc.conn.execute("DELETE FROM jobs WHERE inbox_id=?", (other,))
    did = deliveries.create(svc.conn, inbox_id=other, connector="c", event="submitted", dedupe_key="k")
    svc.queue.enqueue_delivery(other, did, 1)
    grouping.maybe_organize(svc)
    assert svc.conn.execute("SELECT auto_loose FROM desk_state WHERE singleton=1").fetchone()[0] == 5


def test_deleting_notes_keeps_the_desk_consistent(svc, embed):
    """Deleting drops the notes from their groups, dissolves an auto group left empty, keeps a
    user group (even empty), and the dissolve moves the revision so a stale save is refused."""
    from pith.dashboard import api  # pylint: disable=import-outside-toplevel
    mine = [add(svc, f"mine {i}", 3, i) for i in range(3)]
    desk.replace(svc.conn, {"revision": 0, "groups": [user_group("mine", mine)]})
    auto = [add(svc, f"auto {i}", 0, i) for i in range(4)]
    grouping.organize(svc)
    api.item_delete(svc, auto[0])
    marks = ",".join("?" * len(auto))
    assert svc.conn.execute(f"SELECT COUNT(*) FROM desk_group_items WHERE item_id IN ({marks})",
                            auto).fetchone()[0] == 3
    before = desk.read(svc.conn)["revision"]
    for i in auto[1:]:
        api.item_delete(svc, i)
    after = desk.read(svc.conn)
    assert [g["id"] for g in after["groups"]] == ["mine"] and after["revision"] > before
    assert svc.conn.execute("SELECT COUNT(*) FROM desk_group_items").fetchone()[0] == 3
    for i in mine:
        api.item_delete(svc, i)
    kept = desk.read(svc.conn)["groups"]
    assert [(g["id"], g["item_ids"]) for g in kept] == [("mine", [])]


def test_deleting_again_or_deleting_unrelated_notes_changes_no_group(svc, embed):
    """A repeated delete is refused without touching the desk, and deleting a note outside every
    group leaves groups and the revision exactly as they were."""
    from pith.dashboard import api  # pylint: disable=import-outside-toplevel
    members = [add(svc, f"keep {i}", 0, i) for i in range(4)]
    grouping.organize(svc)
    loose = add(svc, "loose note", 5, 0)
    state = desk.read(svc.conn)
    api.item_delete(svc, loose)
    with pytest.raises(KeyError):
        api.item_delete(svc, loose)
    knowledge.delete_item(svc.conn, loose)
    after = desk.read(svc.conn)
    assert (after["groups"], after["revision"]) == (state["groups"], state["revision"])
    assert sorted(i for g in state["groups"] for i in g["item_ids"]) == sorted(members)


def test_reprocessing_that_leaves_an_auto_group_empty_dissolves_it(svc, embed):
    """The same rule holds when a note is replaced rather than deleted: with no replacement the
    group Pith made goes and the revision moves; a replacement keeps the group."""
    notes = [add(svc, f"auto {i}", 0, i) for i in range(4)]
    grouping.organize(svc)
    gid = desk.read(svc.conn)["groups"][0]["id"]
    desk.rebind(svc.conn, notes[:2], notes[2])
    assert desk.read(svc.conn)["groups"][0]["item_ids"] == notes[2:]
    before = desk.read(svc.conn)["revision"]
    desk.rebind(svc.conn, notes[2:], None)
    after = desk.read(svc.conn)
    assert gid not in [g["id"] for g in after["groups"]] and after["revision"] > before


def test_a_group_the_user_edited_survives_losing_every_note(svc, embed):
    """Renaming a group Pith made hands it to the user, so emptying it later keeps it."""
    from pith.dashboard import api  # pylint: disable=import-outside-toplevel
    notes = [add(svc, f"auto {i}", 0, i) for i in range(4)]
    grouping.organize(svc)
    snap = desk.read(svc.conn)
    keys = ("id", "title", "description", "icon", "focused", "item_ids")
    groups = [{k: g[k] for k in keys} for g in snap["groups"]]
    groups[0]["title"] = "My name"
    desk.replace(svc.conn, {"revision": snap["revision"], "groups": groups})
    for i in notes:
        api.item_delete(svc, i)
    assert [(g["title"], g["item_ids"]) for g in desk.read(svc.conn)["groups"]] == [("My name", [])]
