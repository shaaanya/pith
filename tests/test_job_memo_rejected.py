"""A reply the pipeline rejects is not memoised: a retry of the job asks the model again,
while validated replies keep replaying."""
# pylint: disable=missing-function-docstring,missing-class-docstring,too-few-public-methods,unused-argument
import dataclasses
import json

import pytest
from test_job_memo import _in_job

from pith import memo
from pith.pipeline import distill, group, place, runner
from pith.providers.heuristic import HeuristicBackend
from pith.providers.ports import Capabilities, GenResult, Usage
from pith.providers.registry import Registry
from pith.worker import Worker

SCHEMA = {"type": "object", "required": ["summary"], "properties": {"summary": {"type": "string"}}}
MSGS = [{"role": "user", "content": "distil this"}]
VALID = json.dumps({"summary": "fine"})
INVALID = json.dumps({"ok": True})
TEXT = ("Rust ownership prevents data races at compile time. Borrowing lets code read without "
        "owning.\n\nLifetimes describe how long references stay valid in a program.")


class Scripted:
    """Replies from a script, then `rest` forever; counts every real call."""
    locality, type, name, model = "local", "fake", "scripted", "s-1"
    capabilities = Capabilities(text=True, context_window=8192)

    def __init__(self, script, rest=INVALID):
        self.script, self.rest, self.calls = list(script), rest, 0

    def generate(self, messages, *, json_schema=None, max_tokens=None):
        self.calls += 1
        text = self.script.pop(0) if self.script else self.rest
        return GenResult(text, "s-1", "scripted", Usage(1, 1))


def _rows(svc):
    return svc.conn.execute("SELECT count(*) FROM job_memo").fetchone()[0]


def _ask(backend):
    return distill._ask(backend, MSGS, SCHEMA)  # pylint: disable=protected-access


def test_attempt_two_after_invalid_replies_calls_the_model_again(svc):
    b = Scripted([INVALID, INVALID, VALID])
    assert _in_job(svc, lambda: _ask(b)) == (None, None)
    assert b.calls == 2 and _rows(svc) == 0
    obj, _ = _in_job(svc, lambda: _ask(b))
    assert obj == {"summary": "fine"} and b.calls == 3


def test_a_valid_reply_still_replays_on_the_next_in_job(svc):
    b = Scripted([VALID])
    _in_job(svc, lambda: _ask(b))
    obj, res = _in_job(svc, lambda: _ask(b))
    assert b.calls == 1 and obj == {"summary": "fine"} and res.usage == Usage(1, 1)
    assert _rows(svc) == 1


def test_the_repair_turn_still_works_within_one_in_job(svc):
    b = Scripted([INVALID, VALID])
    obj, _ = _in_job(svc, lambda: _ask(b))
    assert obj == {"summary": "fine"} and b.calls == 2
    assert _rows(svc) == 1  # only the accepted repair reply is kept


def test_outside_a_job_discard_does_nothing(svc):
    svc.conn.execute("INSERT INTO job_memo VALUES ('job-1', ?, '1', '2999-01-01T00:00:00Z')",
                     (memo.key_of("generate", Scripted([]), MSGS, SCHEMA, None),))
    memo.discard(Scripted([]), MSGS, json_schema=SCHEMA)
    with memo.scope(svc.conn):
        memo.discard(Scripted([]), MSGS, json_schema=SCHEMA)
    assert _rows(svc) == 1
    _in_job(svc, lambda: memo.discard(Scripted([]), MSGS, json_schema=SCHEMA))
    assert _rows(svc) == 0


def test_place_and_group_drop_a_reply_they_cannot_use(svc):
    shelves = [{"id": "read", "name": "Read", "blurb": "things to read"}]
    b = Scripted([], rest="no idea")
    assert _in_job(svc, lambda: place.ask(b, "t", "body", "", "", shelves)) is None
    assert _in_job(svc, lambda: group._name(b, ["a", "b"])) is None  # pylint: disable=protected-access
    assert _rows(svc) == 0
    _in_job(svc, lambda: place.ask(b, "t", "body", "", "", shelves))
    assert b.calls == 3


@pytest.fixture(name="never_valid")
def never_valid_fixture(svc):
    b = Scripted([])
    h = HeuristicBackend()
    h.type = "heuristic"
    svc.registry = Registry({"scripted": b, "heuristic": h}, {}, {"distill": ["scripted"]}, False)
    svc.cfg = dataclasses.replace(svc.cfg, heuristic_fallback=False)
    return b


def test_an_always_invalid_model_fails_after_max_attempts_with_bounded_calls(svc, never_valid):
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
    # each attempt asks afresh (no replay): note + distill, 2 calls each (reply + repair)
    assert per_attempt == [4, 4, 4] and never_valid.calls == 12
    assert _rows(svc) == 0
