"""A reply that was valid JSON but is rejected later by the pipeline is not replayed by the next
attempt; valid replies and intermediate results keep replaying, and call accounting stays exact."""
# pylint: disable=missing-function-docstring,missing-class-docstring,too-few-public-methods,unused-argument
import dataclasses
import json

import pytest
from test_job_memo import _in_job

from pith import memo
from pith.domain.models import SegmentIn
from pith.pipeline import distill, note, runner
from pith.providers.heuristic import HeuristicBackend
from pith.providers.ports import Capabilities, GenResult, Usage
from pith.providers.registry import Registry
from pith.worker import Worker

TEXT = ("Rust ownership prevents data races at compile time. Borrowing lets code read without "
        "owning.\n\nLifetimes describe how long references stay valid in a program.")
GOOD_UNIT = "Ownership prevents data races at compile time."
LIFE_UNIT = "Lifetimes describe how long references stay valid."
BAD_UNIT = "Quantum zebras invent 99 widgets nightly."


class Scripted:
    """Answers by a function of the first user message; counts every real call."""
    locality, type, name, model = "local", "fake", "scripted", "s-1"

    def __init__(self, reply, window=8192):
        self.reply, self.calls = reply, 0
        self.capabilities = Capabilities(text=True, context_window=window)

    def generate(self, messages, *, json_schema=None, max_tokens=None):
        self.calls += 1
        return GenResult(json.dumps(self.reply(messages[1]["content"], self.calls)), "s-1",
                         "scripted", Usage(1, 1))


def _registry(backend):
    h = HeuristicBackend()
    h.type = "heuristic"
    return Registry({"scripted": backend, "heuristic": h}, {}, {"distill": ["scripted"]}, False)


@pytest.fixture(autouse=True)
def reject_bad(monkeypatch):
    """normalize refuses any object that mentions BAD: a valid-schema reply the pipeline rejects."""
    real = distill.normalize

    def normalize(obj, *a, **k):
        if "BAD" in json.dumps(obj):
            raise TypeError("rejected")
        return real(obj, *a, **k)
    monkeypatch.setattr(distill, "normalize", normalize)


def _rows(svc):
    return svc.conn.execute("SELECT count(*) FROM job_memo").fetchone()[0]


def _distill(svc, backend):
    segs = [SegmentIn(0, TEXT, "p1")]
    return _in_job(svc, lambda: distill.distill(
        _registry(backend), segs, profile="generic", title="", user_context="", fallback=False))


def test_a_reply_normalize_rejects_is_asked_again_next_attempt(svc):
    b = Scripted(lambda _m, n: {"summary": "BAD" if n == 1 else "fine"})
    with pytest.raises(distill.WaitingForAI):
        _distill(svc, b)
    assert b.calls == 1 and _rows(svc) == 0
    cands, _ = _distill(svc, b)
    assert b.calls == 2 and cands[0].body == "fine"


def _two_batches():
    a = "Ownership prevents data races at compile time. " * 8
    c = "Lifetimes describe how long references stay valid in a program. " * 6
    return [SegmentIn(0, a, "p1"), SegmentIn(1, c, "p2")]


def _note(svc, backend):
    return _in_job(svc, lambda: note.build(_registry(backend), _two_batches(), fallback=False))


def _units(text):
    return {"units": [{"type": "fact", "text": text}]}


def _unit_reply(bad_first):
    def reply(msg, n):
        text = GOOD_UNIT if "Ownership" in msg else LIFE_UNIT
        if "Lifetimes" in msg and n <= bad_first:
            text = BAD_UNIT
        return _units(text)
    return reply


def test_a_note_whose_units_all_fail_verify_is_asked_again(svc):
    b = Scripted(lambda _m, n: _units(BAD_UNIT if n == 1 else GOOD_UNIT))
    segs = [SegmentIn(0, TEXT, "p1")]
    assert _in_job(svc, lambda: note.build(_registry(b), segs, fallback=False)) is None
    assert b.calls == 1 and _rows(svc) == 0
    assert _in_job(svc, lambda: note.build(_registry(b), segs, fallback=False)) is not None
    assert b.calls == 2


def test_only_the_batch_whose_units_all_failed_is_dropped(svc):
    b = Scripted(_unit_reply(bad_first=2), window=1)
    cands, _ = _note(svc, b)  # batch 1 kept, batch 2 all dropped: the note is made from batch 1
    assert b.calls == 2 and _rows(svc) == 1
    cands, _ = _note(svc, b)
    assert b.calls == 3  # batch 1 replayed, batch 2 asked again
    assert cands[0].data["stats"]["calls"] == 1 and cands[0].data["stats"]["replayed"] == 1


def _map_reduce(bad_batch=None, bad_reduce=False):
    def reply(msg, n):
        if msg.startswith("Combine"):
            return {"summary": "BAD" if bad_reduce else "combined"}
        i = "A" if "alpha" in msg else "B" if "beta" in msg else "C"
        return {"summary": f"sum {i}", "insights": [
            {"text": "BAD" if bad_batch == i and n <= 3 else f"point {i}"}]}
    return reply


def _batches():
    return [SegmentIn(i, f"{w} " * 65, "p") for i, w in enumerate(("alpha", "beta", "gamma"))]


def _mr(svc, backend):
    return _in_job(svc, lambda: distill.distill(
        _registry(backend), _batches(), profile="generic", title="", user_context="",
        fallback=False))


def test_a_rejected_reduce_reply_drops_only_the_reduce_row(svc):
    bad = {"on": True}

    def reply(msg, n):
        return _map_reduce(bad_reduce=bad["on"])(msg, n)
    b = Scripted(reply, window=300)
    with pytest.raises(distill.WaitingForAI):
        _mr(svc, b)
    assert b.calls == 4 and _rows(svc) == 3
    bad["on"] = False
    cands, _ = _mr(svc, b)
    assert b.calls == 5 and cands[0].body == "combined"


def test_a_rejected_batch_drops_only_that_batch_row(svc):
    b = Scripted(_map_reduce(bad_batch="B"), window=300)
    with pytest.raises(distill.WaitingForAI):
        _mr(svc, b)
    assert b.calls == 4 and _rows(svc) == 3  # batches A and C and the reduce stay
    cands, _ = _mr(svc, b)
    assert b.calls == 5 and cands


def test_unrelated_rows_survive(svc, tmp_path):
    other = Scripted(lambda _m, _n: {"summary": "x"})
    other.name = "other"
    keep = [memo.key_of("embed", other, "text"), memo.key_of("generate", other, "place", None, 40)]
    svc.conn.executemany("INSERT INTO job_memo VALUES ('job-1', ?, '1', '2999-01-01T00:00:00Z')",
                         [(k,) for k in keep])
    svc.conn.execute(
        "INSERT INTO job_memo VALUES ('job-2', 'generate:z', '1', '2999-01-01T00:00:00Z')")
    b = Scripted(lambda _m, _n: {"summary": "BAD"})
    with pytest.raises(distill.WaitingForAI):
        _distill(svc, b)
    got = {r[0] for r in svc.conn.execute("SELECT key FROM job_memo")}
    assert set(keep) <= got and "generate:z" in got and len(got) == 3


def test_discarding_an_absent_key_or_outside_a_job_is_a_no_op(svc):
    memo.discard_keys(["generate:none"])
    with memo.scope(svc.conn):
        memo.discard_keys(["generate:none"])
    _in_job(svc, lambda: memo.discard_keys(["generate:none"]))
    assert _rows(svc) == 0


def test_a_rejection_in_one_backend_keeps_the_other_backends_rows(svc):
    first = Scripted(lambda _m, _n: {"summary": "BAD"})
    second = Scripted(lambda _m, _n: {"summary": "fine"})
    second.name = "second"
    h = HeuristicBackend()
    h.type = "heuristic"
    reg = Registry({"scripted": first, "second": second, "heuristic": h}, {},
                   {"distill": ["scripted", "second"]}, False)
    segs = [SegmentIn(0, TEXT, "p1")]
    def run():
        return distill.distill(reg, segs, profile="generic", title="", user_context="",
                               fallback=False)
    _in_job(svc, run)
    assert _rows(svc) == 1
    _in_job(svc, run)
    assert (first.calls, second.calls) == (2, 1)  # only the rejected backend asks again


def test_an_accepted_and_used_reply_is_never_discarded(svc):
    b = Scripted(lambda _m, _n: {"summary": "fine"})
    _distill(svc, b)
    assert _rows(svc) == 1


@pytest.fixture(name="never_valid")
def never_valid_fixture(svc):
    def reply(msg, _n):
        if "Extract EVERY" in msg or "<source>" in msg:
            return {"units": [{"type": "fact", "text": BAD_UNIT}], "summary": "BAD"}
        return {"summary": "BAD"}
    b = Scripted(reply)
    svc.registry = _registry(b)
    svc.cfg = dataclasses.replace(svc.cfg, heuristic_fallback=False)
    return b


def test_an_always_rejected_model_has_constant_calls_per_attempt(svc, never_valid):
    iid = svc.inbox.submit(adapter="t", text=TEXT).id
    svc.conn.execute("UPDATE jobs SET max_attempts=3")
    worker = Worker(svc.conn, svc.inbox, svc.queue, lambda i: runner.process(svc, i))
    per_attempt = []
    for _ in range(3):
        before = never_valid.calls
        assert worker.run_once()
        per_attempt.append(never_valid.calls - before)
        svc.conn.execute("UPDATE jobs SET run_after=NULL")
    assert not worker.run_once()
    status = svc.conn.execute("SELECT status FROM inbox_items WHERE id=?", (iid,)).fetchone()[0]
    assert status == "failed"
    assert per_attempt == [2, 2, 2] and never_valid.calls == 6 and _rows(svc) == 0


def test_stats_count_real_calls_and_replays_exactly(svc):
    invalid_once = []

    def reply(msg, _n):
        if "Ownership" in msg and not invalid_once:
            invalid_once.append(1)
            return {"nope": 1}  # first ask is invalid: its repair is a second real call
        return _unit_reply(0)(msg, 1)
    b = Scripted(reply, window=1)
    for expect_calls, expect_replayed in ((3, 0), (1, 1), (0, 2)):
        before = b.calls
        cands, _ = _note(svc, b)
        stats = cands[0].data["stats"]
        assert b.calls - before == stats["calls"] == expect_calls
        assert stats["replayed"] == expect_replayed
