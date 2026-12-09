"""A PDF page that held pictures or scanned text the extractor could not read is stated in the note."""
import json
import shutil

import pytest

from pith.pipeline import runner
from pith.pipeline.extractors import pdf
from pith.pipeline.extractors.base import ExtractCtx
from pith.pipeline.page_limits import unread_line, unread_pages
from stubs.pdf_builder import build_pdf, lines, with_picture
from pith.providers.heuristic import HeuristicBackend
from pith.providers.ports import Capabilities, GenResult
from pith.providers.registry import Registry

needs_poppler = pytest.mark.skipif(shutil.which("pdftotext") is None, reason="poppler is not installed")
PROSE = ["The committee reviewed the annual budget for the regional offices in detail.",
         "Travel costs fell while training costs rose over the same reporting period."]
CAPTION = ["Figure 3: Accuracy of the model against the number of exemplars on five benchmarks."]


class Model:  # pylint: disable=too-few-public-methods  # scripted note model quoting the PDF prose
    locality, type, name = "local", "fake", "f"
    capabilities = Capabilities(text=True, context_window=8192)

    def generate(self, messages, *, json_schema=None, max_tokens=None):  # pylint: disable=unused-argument
        """A reply whose units restate the prose of the test PDF."""
        return GenResult(json.dumps({"context": "Budget review.", "gaps": [], "entities": [],
                                     "units": [{"type": "fact", "text": t.rstrip(".")} for t in PROSE]}), "m", "f")


def extract(svc, data):
    iid = svc.inbox.submit(adapter="t", file=data, filename="t.pdf").id
    return pdf.extract(ExtractCtx(svc.inbox.get(iid), svc.blobs, svc.registry, svc.cfg)), iid


def test_line_names_pages_once_in_calm_words():
    assert unread_line([4]) == "Page 4 may hold pictures or scanned text that were not read"
    assert unread_line([4, 7]) == "Pages 4 and 7 may hold pictures or scanned text that were not read"
    assert unread_line([2, 4, 7]).startswith("Pages 2, 4 and 7 may hold")
    assert unread_line([3, 4, 5, 6, 9]).startswith("Pages 3 to 6 and 9 may hold")
    assert unread_line([]) is None


def test_pages_covered_by_ocr_or_vision_are_not_listed():
    meta = {"low_text_pages": [2, 3], "image_heavy_pages": [3, 5]}
    assert unread_pages(meta, [("page=1", "x")]) == [2, 3, 5]
    assert unread_pages(meta, [("page=3;ocr", "x"), ("page=5;vision", "y")]) == [2]
    assert unread_pages({}, [("page=1", "x")]) == []


@needs_poppler
def test_low_text_and_image_heavy_pages_are_listed(svc):
    data = build_pdf([lines(72, 720, PROSE), lines(72, 720, ["7"]), lines(72, 720, PROSE)])
    ex, _ = extract(svc, data)
    assert runner._limits(ex, "pdf") == [  # pylint: disable=protected-access
        "Page 2 may hold pictures or scanned text that were not read"]
    fig, _ = extract(svc, with_picture(CAPTION, 468, 400))
    assert runner._limits(fig, "pdf") == [  # pylint: disable=protected-access
        "Page 1 may hold pictures or scanned text that were not read"]


@needs_poppler
def test_clean_pdf_has_no_line(svc):
    ex, _ = extract(svc, build_pdf([lines(72, 720, PROSE), lines(72, 720, PROSE)]))
    assert not [ln for ln in runner._limits(ex, "pdf") if "may hold" in ln]  # pylint: disable=protected-access


@needs_poppler
def test_the_note_says_it_once_and_no_segment_carries_it(svc):
    heuristic = HeuristicBackend()
    heuristic.type = "heuristic"
    svc.registry = Registry({"f": Model(), "heuristic": heuristic}, {}, {"distill": ["f"]}, False)
    data = build_pdf([lines(72, 720, PROSE), lines(72, 720, ["7"]), lines(72, 720, PROSE)])
    iid = svc.inbox.submit(adapter="t", file=data, filename="t.pdf").id
    runner.process(svc, iid)
    sid = svc.inbox.get(iid)["source_id"]
    note = svc.conn.execute("SELECT body, data_json FROM knowledge_items WHERE source_id=? AND kind='note'",
                            (sid,)).fetchone()
    assert note["body"].count("Page 2 may hold pictures or scanned text that were not read") == 1
    assert json.loads(note["data_json"])
    assert not svc.conn.execute("SELECT 1 FROM segments WHERE text LIKE '%may hold pictures%'").fetchone()


@needs_poppler
def test_without_a_model_the_item_still_says_it(svc):
    data = build_pdf([lines(72, 720, PROSE), lines(72, 720, ["7"]), lines(72, 720, PROSE)])
    iid = svc.inbox.submit(adapter="t", file=data, filename="t.pdf").id
    runner.process(svc, iid)
    sid = svc.inbox.get(iid)["source_id"]
    bodies = [r["body"] for r in svc.conn.execute(
        "SELECT body FROM knowledge_items WHERE source_id=?", (sid,))]
    assert sum(b.count("Page 2 may hold pictures or scanned text that were not read") for b in bodies) == 1
    assert not svc.conn.execute("SELECT 1 FROM segments WHERE text LIKE '%may hold pictures%'").fetchone()
