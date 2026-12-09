"""A PDF table is indexed as its own passage and inside the page text; search offers it once."""
import shutil

import pytest

from pith.pipeline import runner
from pith.retrieval.search import SearchHit, _without_table_twins, search
from stubs.pdf_builder import build_pdf, lines, table

ROWS = [["Region", "Q1", "Q2", "Q3"], ["North", "1,200", "1,450", "1,610"],
        ["South", "980", "1,020", "1,130"], ["East", "2,300", "2,410", "2,555"]]


def hit(seg, loc, text, source="s1"):
    return SearchHit(None, "t", "", None, loc, None, "segment", 1.0, seg, source, text=text)


def test_page_passage_repeating_a_table_is_dropped_but_other_passages_stay():
    cells = "Region Q1 Q2 Q3 North 1,200 1,450 1,610"
    hits = [hit(1, "page=3", "Region North South East Q1 Q2 Q3 1,200 1,450 1,610"),
            hit(2, "page=3;table=1", cells),
            hit(3, "page=3", "Prose about regional sales that repeats none of those cells."),
            hit(5, "page=3", "Region North Q1 Q2 Q3 1,200 1,450 1,610 " + "and a long paragraph of other words " * 8),
            hit(4, "page=3", "Region North South East Q1 Q2 Q3 1,200 1,450 1,610", source="other")]
    assert [h.segment_id for h in _without_table_twins(hits)] == [2, 3, 5, 4]


def test_without_a_table_hit_nothing_changes():
    hits = [hit(1, "page=3", "a b c"), hit(2, "page=4", "a b c")]
    assert _without_table_twins(hits) == hits


@pytest.mark.skipif(shutil.which("pdftotext") is None, reason="poppler is not installed")
def test_search_returns_the_table_once(svc):
    data = build_pdf([lines(72, 720, ["Sales by region"]) + table(72, 690, ROWS)])
    runner.process(svc, svc.inbox.submit(adapter="t", file=data, filename="t.pdf").id)
    locs = [h.locator for h in search(svc, "North 1,200 Q1", filters={"kind": "segment"})]
    assert locs == ["page=1;table=1"]
