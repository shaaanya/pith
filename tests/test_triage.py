"""Triage: the closed label set, the fall-backs (no shape, never an exception) and the config flag."""
import json

import pytest

from pith.config import ConfigError, load_config
from pith.domain.models import SegmentIn
from pith.pipeline import shapes, triage
from pith.providers.heuristic import HeuristicBackend
from pith.providers.ports import Capabilities, GenResult, ProviderError
from pith.providers.registry import Registry

SEGS = [SegmentIn(0, "Run docker pull postgres:16, then docker run -d postgres:16.", "char=0-60")]


class Fake:
    locality, type = "local", "fake"

    def __init__(self, replies):
        self.name, self.replies, self.calls = "f", list(replies), []
        self.capabilities = Capabilities(text=True, context_window=8192)

    def generate(self, messages, *, json_schema=None, max_tokens=None):
        self.calls.append(messages)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return GenResult(r if isinstance(r, str) else json.dumps(r), "m", "f")


def _heuristic():
    h = HeuristicBackend()
    h.type = "heuristic"
    return h


def reg(fake, task="classify"):
    return Registry({"f": fake, "heuristic": _heuristic()}, {}, {task: ["f"]}, False)


def test_classify_returns_label_confidence_and_backend():
    fake = Fake([{"type": "procedure", "confidence": "high"}])
    assert triage.classify(reg(fake), SEGS, title="Postgres", kind="web") == ("procedure", "high", "f:m")
    sent = fake.calls[0]
    assert sent[0]["role"] == "system" and "procedure" in sent[0]["content"]
    assert "TITLE: Postgres" in sent[1]["content"] and "docker pull" in sent[1]["content"]


def test_a_markdown_fenced_reply_is_accepted():
    fake = Fake(['```json\n{"type": "Report", "confidence": "low"}\n```'])
    assert triage.classify(reg(fake), SEGS)[:2] == ("report", "low")  # case-insensitive


def test_a_label_outside_the_set_is_unknown_and_has_no_shape():
    fake = Fake([{"type": "tutorial", "confidence": "high"}])
    label = triage.classify(reg(fake), SEGS)[0]
    assert label == "unknown" and triage.shape_for(label) is None


def test_an_unusable_reply_after_the_retry_gives_none():
    assert triage.classify(reg(Fake([{"nope": 1}, {"nope": 2}])), SEGS) is None


def test_a_provider_error_gives_none_not_an_exception():
    assert triage.classify(reg(Fake([ProviderError("down")])), SEGS) is None


def test_only_the_heuristic_backend_gives_none():
    assert triage.classify(Registry({"heuristic": _heuristic()}, {}, {}, False), SEGS) is None


def test_the_model_sees_only_the_start_of_a_long_source():
    long = [SegmentIn(0, "a" * 9000 + "TAILMARK", "char=0-9008")]
    fake = Fake([{"type": "reference", "confidence": "high"}])
    triage.classify(reg(fake), long)
    assert "TAILMARK" not in fake.calls[0][1]["content"]


@pytest.mark.parametrize("ct,text,expected", [
    ("data", "a,b\n1,2", False), ("calendar", "BEGIN:VEVENT", False), ("contact", "BEGIN:VCARD", False),
    ("note", "buy milk", False), ("note", "x" * 500, True), ("web", "short", True), ("video", "x", True)])
def test_wanted(ct, text, expected):
    assert triage.wanted(ct, [SegmentIn(0, text, "l")]) is expected


def test_every_label_but_unknown_has_a_shape_and_every_shape_exists():
    for label in triage.TYPES:
        shape = triage.shape_for(label)
        assert (shape is None) == (label == "unknown")
        assert shape is None or shape in shapes.SHAPES


def test_the_new_shapes_add_rules_and_keep_the_units_layout():
    for name in ("procedure", "reference", "report", "argument", "collection", "code"):
        assert shapes.prompt_rules(name) and shapes.layout_of(name) == "units"


def test_the_config_flag_defaults_off_and_must_be_a_bool(tmp_path):
    on = tmp_path / "on.toml"
    on.write_text("[pipeline]\ntriage = true\n")
    assert load_config(on, {"PITH_HOME": str(tmp_path)}).triage is True
    assert load_config(None, {"PITH_HOME": str(tmp_path / "none")}).triage is False
    bad = tmp_path / "bad.toml"
    bad.write_text('[pipeline]\ntriage = "yes"\n')
    with pytest.raises(ConfigError):
        load_config(bad, {"PITH_HOME": str(tmp_path)})
