"""Local MCP tools: read-only boundary, scope, structured errors and caps. No SDK needed."""
# pylint: disable=redefined-outer-name,unused-import,unused-argument
import sqlite3

import pytest
from test_access import QUERY, world_fixture  # noqa: F401  (fixture)

from pith import access
from pith.access import Scope
from pith.config import load_config
from pith.mcp_tools import MAX_HITS, MAX_ITEMS, MAX_TEXT, _cap, make_tools
from pith.readonly import ReadOnlyError, open_readonly

READ_ONLY_TOOLS = {"search", "read_note", "related", "read_source", "compare",
                   "list_shelves", "list_groups", "list_topics"}


@pytest.fixture(name="ro")
def ro_fixture(svc, world):
    """A read-only view of the same home the world fixture filled."""
    view = open_readonly(svc.cfg)
    yield view
    view.conn.close()


def dump(conn):
    return list(conn.iterdump())


def sample_calls(w):
    nash, rivals = w["nash"][0], w["rivals"][0]
    return {"search": {"query": QUERY}, "read_note": {"item_id": nash},
            "related": {"item_id": nash}, "read_source": {"ident": nash},
            "compare": {"item_ids": [nash, rivals]}, "list_shelves": {},
            "list_groups": {}, "list_topics": {}}


def test_unscoped_tools_are_exactly_the_read_only_set(ro):
    assert set(make_tools(ro)) == READ_ONLY_TOOLS


def test_scoped_server_hides_the_listing_tools(ro, world):
    assert set(make_tools(ro, Scope(shelves=(world["shelf"],)))) == {
        "search", "read_note", "related", "read_source", "compare"}


def test_calling_every_tool_leaves_the_database_unchanged(svc, ro, world):
    before = dump(svc.conn)
    for name, args in sample_calls(world).items():
        out = make_tools(ro)[name](**args)
        assert "error" not in out, (name, out)
    assert dump(svc.conn) == before


def test_read_only_connection_refuses_writes(ro):
    for sql in ("INSERT INTO desk_groups(id,title,position) VALUES ('x','x',9)",
                "DELETE FROM knowledge_items", "UPDATE knowledge_items SET title='x'",
                "CREATE TABLE evil(a)", "PRAGMA user_version=99"):
        with pytest.raises(sqlite3.OperationalError):
            ro.conn.execute(sql)


def test_read_only_view_refuses_the_services_that_write_or_call_models(ro):
    with pytest.raises(PermissionError):
        ro.queue.enqueue_delivery("i", "d", 3)
    with pytest.raises(PermissionError):
        ro.inbox.submit(adapter="t", text="hello")
    with pytest.raises(PermissionError):
        ro.registry.generators("answer")
    assert ro.registry.first("embed") is None and ro.registry.first("rerank") is None


def test_search_needs_no_model_and_returns_hits(ro, world):
    out = make_tools(ro)["search"](QUERY)
    assert {h["id"] for h in out["hits"]} & set(world["nash"])


def test_tool_search_matches_access_search_for_every_scope(ro, world):
    from test_access import scopes  # pylint: disable=import-outside-toplevel
    for name, scope in scopes(world).items():
        got = [h["id"] for h in make_tools(ro, scope)["search"](QUERY)["hits"]]
        want = [h.item_id for h in access.search(ro, QUERY, scope, mode="fts").hits]
        assert got == want and got, name
        assert set(got) <= world["rivals_set"], name


def test_scoped_tools_refuse_out_of_scope_items(ro, world):
    tools = make_tools(ro, Scope(shelves=(world["shelf"],)))
    nash, rivals = world["nash"][0], world["rivals"][0]
    for out in (tools["read_note"](nash), tools["related"](nash), tools["read_source"](nash),
                tools["compare"]([nash, rivals])):
        assert out["error"]["code"] == "not_found"
    assert "error" not in tools["read_note"](rivals)
    assert "error" not in tools["read_source"](rivals)


def test_scoped_server_does_not_name_out_of_scope_neighbours(svc, ro, world):
    nash, rivals = world["nash"][0], world["rivals"][0]
    svc.conn.execute("INSERT INTO relations(item_a,item_b,type,score) VALUES (?,?,'similar',0.9)",
                     (rivals, nash))
    wide = make_tools(ro)
    assert nash in {r["id"] for r in wide["read_note"](rivals)["related"]}
    assert nash in {r["id"] for r in wide["related"](rivals)["related"]}
    tools = make_tools(ro, Scope(shelves=(world["shelf"],)))
    assert nash not in {r["id"] for r in tools["read_note"](rivals)["related"]}
    assert nash not in {r["id"] for r in tools["related"](rivals)["related"]}


def test_scoped_read_source_checks_the_source_id_too(svc, ro, world):
    src = {i: svc.conn.execute("SELECT source_id FROM knowledge_items WHERE id=?",
                               (world[i][0],)).fetchone()[0] for i in ("nash", "rivals")}
    tools = make_tools(ro, Scope(shelves=(world["shelf"],)))
    assert tools["read_source"](src["nash"])["error"]["code"] == "not_found"
    assert "error" not in tools["read_source"](src["rivals"])


def test_bad_arguments_give_structured_errors(ro, world):
    tools = make_tools(ro)
    assert tools["read_note"]("nope")["error"]["code"] == "not_found"
    assert tools["read_source"]("nope")["error"]["code"] == "not_found"
    assert tools["read_source"](world["nash"][0], 5, 5)["error"]["code"] == "invalid_argument"
    assert tools["compare"](["only-one"])["error"]["code"] == "invalid_argument"
    assert tools["compare"](["a", "b"])["error"]["code"] == "not_found"


def test_search_limit_is_clamped(ro, monkeypatch):
    seen = []

    def fake(_svc, _query, _scope, limit, mode):
        seen.append((limit, mode))
        return access.SearchResult([])

    monkeypatch.setattr(access, "search", fake)
    tools = make_tools(ro)
    tools["search"]("x", limit=10_000)
    tools["search"]("x", limit=0)
    assert seen == [(MAX_HITS, "fts"), (1, "fts")]


def test_results_are_size_capped():
    big = {"text": "x" * (MAX_TEXT * 3), "rows": list(range(MAX_ITEMS * 2))}
    out = _cap(big)
    assert len(out["text"]) < MAX_TEXT + 50 and len(out["rows"]) == MAX_ITEMS


def test_open_readonly_never_creates_a_missing_home(tmp_path):
    cfg = load_config(env={"PITH_HOME": str(tmp_path / "nothing")})
    with pytest.raises(ReadOnlyError):
        open_readonly(cfg)
    assert not (tmp_path / "nothing").exists()


def test_open_readonly_refuses_an_unmigrated_database(tmp_path):
    home = tmp_path / "old"
    home.mkdir()
    cfg = load_config(env={"PITH_HOME": str(home)})
    sqlite3.connect(cfg.db_path).close()
    with pytest.raises(ReadOnlyError, match="update"):
        open_readonly(cfg)


def test_read_only_open_works_with_no_other_connection_alive(svc, world):
    svc.conn.close()
    view = open_readonly(svc.cfg)
    tools = make_tools(view)
    assert tools["search"](QUERY)["hits"]
    assert "error" not in tools["read_note"](world["nash"][0])
    assert "error" not in tools["list_groups"]()
    view.conn.close()
