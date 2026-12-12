"""Migration 014 over an existing library, and the dates through backup and restore."""
# pylint: disable=missing-function-docstring
import json

from test_backup import load, other
from test_dates import page, save, serve

from pith import backup
from pith.dashboard import api
from pith.services import build
from pith.store.db import migrate


def _roll_back_to_013(conn):
    conn.execute("DROP TABLE source_stills")
    conn.execute("ALTER TABLE sources DROP COLUMN dates_json")
    conn.execute("PRAGMA user_version=13")


def test_014_over_an_existing_library_keeps_every_row_and_leaves_dates_unknown(svc):
    load(svc)
    before = {t: svc.conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
              for t in ("sources", "knowledge_items", "segments", "inbox_items")}
    _roll_back_to_013(svc.conn)
    assert migrate(svc.conn) == 15
    assert migrate(svc.conn) == 15
    after = {t: svc.conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in before}
    assert after == before
    assert svc.conn.execute("SELECT count(*) FROM sources WHERE dates_json IS NOT NULL").fetchone()[0] == 0
    iid = svc.conn.execute("SELECT id FROM knowledge_items WHERE kind IN ('note','summary')").fetchone()[0]
    d = api.item_detail(svc, iid)["dates"]
    assert d["published"] is None and d["modified"] is None and d["age"]["published"] is None


def test_dates_survive_backup_and_restore_and_unknown_stays_unknown(svc, tmp_path, monkeypatch):
    serve(monkeypatch, page('<meta property="article:published_time" content="2019-03-04">'))
    save(svc)
    svc.inbox.submit(adapter="t", text="A plain note with no source dates.")
    out = backup.backup(svc.cfg, tmp_path / "out")
    cfg2 = other(tmp_path)
    backup.restore(out, cfg2.home)
    s2 = build(cfg2)
    rows = lambda s: sorted((r["id"], r["dates_json"]) for r in s.conn.execute("SELECT id, dates_json FROM sources"))  # noqa: E731
    assert rows(svc) == rows(s2)
    stored = [json.loads(d) for _, d in rows(s2) if d]
    assert stored and stored[0]["published"]["value"] == "2019-03-04"


def test_a_013_backup_restores_under_014_and_reads_unknown(svc, tmp_path, monkeypatch):
    serve(monkeypatch, page())
    save(svc)
    _roll_back_to_013(svc.conn)
    out = backup.backup(svc.cfg, tmp_path / "out")
    cfg2 = other(tmp_path)
    backup.restore(out, cfg2.home)
    s2 = build(cfg2)
    assert s2.conn.execute("PRAGMA user_version").fetchone()[0] == 15
    iid = s2.conn.execute("SELECT id FROM knowledge_items WHERE kind IN ('note','summary')").fetchone()[0]
    d = api.item_detail(s2, iid)["dates"]
    assert d["published"] is None and d["modified"] is None
