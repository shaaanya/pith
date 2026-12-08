"""A note unit that a PDF table supports gets source-text evidence that points at the table passage.
Runs once the evidence records exist (they are a separate change); skipped until then."""
import json
import shutil

import pytest

pytest.importorskip("pith.pipeline.evidence")
from pith.dashboard import api  # noqa: E402  pylint: disable=wrong-import-position
from pith.pipeline import evidence, runner  # noqa: E402  pylint: disable=wrong-import-position
from pith.providers.heuristic import HeuristicBackend  # noqa: E402  pylint: disable=wrong-import-position
from pith.providers.registry import Registry  # noqa: E402  pylint: disable=wrong-import-position
from stubs.pdf_builder import build_pdf, lines, table  # noqa: E402  pylint: disable=wrong-import-position
from test_note_e2e import Fake  # noqa: E402  pylint: disable=wrong-import-position

pytestmark = pytest.mark.skipif(shutil.which("pdftotext") is None, reason="poppler is not installed")
ROWS = [["Region", "Q1", "Q2", "Q3"], ["North", "1,200", "1,450", "1,610"],
        ["South", "980", "1,020", "1,130"], ["East", "2,300", "2,410", "2,555"]]
CLAIM = "North 1,200 1,450 1,610"


def _note(svc, monkeypatch):
    fake = Fake()
    monkeypatch.setattr("test_note_e2e.REPLY", {"context": "Regional sales by quarter.", "gaps": [],
                                                 "units": [{"type": "fact", "text": CLAIM}], "entities": []})
    h = HeuristicBackend()
    h.type = "heuristic"
    svc.registry = Registry({"f": fake, "heuristic": h}, {}, {"distill": ["f"]}, False)
    data = build_pdf([lines(72, 720, ["Sales by region"]) + table(72, 690, ROWS)])
    runner.process(svc, svc.inbox.submit(adapter="t", file=data, filename="sales.pdf").id)
    return svc.conn.execute("SELECT * FROM knowledge_items WHERE kind='note'").fetchone()


def test_unit_backed_by_a_table_cites_the_table_passage_as_source_text(svc, monkeypatch):
    note = _note(svc, monkeypatch)
    (unit,) = json.loads(note["data_json"])["units"]
    rec = unit["records"][0]
    assert (rec["origin"], rec["relation"], rec["locator"]) == ("source_text", "quotation", "page=1;table=1")
    seg = svc.conn.execute("SELECT idx, locator, text FROM segments WHERE source_id=? AND idx=?",
                           (note["source_id"], rec["idx"])).fetchone()
    assert seg["locator"] == rec["locator"] and "North" in seg["text"][slice(*rec["span"])]
    detail = api.item_detail(svc, note["id"])["note"]["units"][0]
    assert detail["locator"] and detail["locator"].startswith("page=1")
    assert detail["evidence"]["state"] == "source_backed"
    assert detail["evidence"]["entries"][0]["quote"]


def test_table_passage_change_makes_the_record_stale(svc, monkeypatch):
    note = _note(svc, monkeypatch)
    svc.conn.execute("UPDATE segments SET text = text || ' x' WHERE source_id=? AND locator LIKE '%table=%'",
                     (note["source_id"],))
    entry = api.item_detail(svc, note["id"])["note"]["units"][0]["evidence"]["entries"][0]
    assert entry["stale"] and entry["relation"] == "unverified"


def test_origin_of_a_table_locator_is_source_text():
    assert evidence.origin_of("page=12;table=2", "pdf") == "source_text"
