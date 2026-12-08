"""Mechanical answer check: invented figures, dates, quotes and flipped negation are flagged."""
# pylint: disable=missing-function-docstring
from types import SimpleNamespace

import pytest
from test_ask import Gen, route
from test_ask import loaded_fixture  # noqa: F401  # pylint: disable=unused-import  # the `loaded` fixture

from pith.retrieval.ask import ask
from pith.retrieval.faithful import MATCHED, UNVERIFIED, check

EXCERPT = SimpleNamespace(n=1, text=(
    "SQLite 1.0 was released on August 17, 2000. The library is not a client-server database. "
    'Its author calls it "a self-contained engine". Version 3.0 added 2 new file formats.'))


def one(sentence):
    """The single check entry for an answer that is one cited sentence."""
    out = check(sentence, [EXCERPT])
    assert len(out) == 1
    return out[0]


@pytest.mark.parametrize("sentence", [
    "SQLite 1.0 was released in August 2000 [1].",
    "SQLite 1.0 was released on 2000-08-17 [1].",
    "The library is not a client-server database [1].",
    'The author calls it "a self-contained engine" [1].',
    "Version 3.0 added 2 file formats [1].",
])
def test_supported_sentences_are_mechanically_matched(sentence):
    r = one(sentence)
    assert r["status"] == MATCHED and r["reasons"] == [] and r["note"] is None and r["cites"] == [1]


@pytest.mark.parametrize("sentence, reason", [
    ("Version 3.0 added 7 new file formats [1].", "7"),
    ("SQLite 1.0 was released on August 18, 2000 [1].", "2000-08-18"),
    ("SQLite 1.0 was released in 1999 [1].", "1999"),
    ("The library is a client-server database [1].", "negation differs"),
    ('The author calls it "a distributed cluster" [1].', "quotation not found"),
    ("Penguins migrate across glaciers every winter [1].", "few of its words"),
])
def test_unsupported_sentences_are_unverified_with_a_quiet_note(sentence, reason):
    r = one(sentence)
    assert r["status"] == UNVERIFIED and any(reason in x for x in r["reasons"])
    assert r["note"] == "check this against [1]" and r["text"] == sentence.replace(" [1]", "")


def test_an_uncited_sentence_is_unverified_not_removed():
    r = one("SQLite 1.0 was released in August 2000.")
    assert r["status"] == UNVERIFIED and r["cites"] == [] and r["reasons"] == ["no citation"]


def test_ask_attaches_the_check_without_changing_the_answer(loaded):
    route(loaded, Gen("Firms reach a Nash equilibrium [1]. They number 4242 [1]."))
    a = ask(loaded, "oligopoly equilibrium")
    assert a.interpretation == "Firms reach a Nash equilibrium [1]. They number 4242 [1]."
    assert [v["status"] for v in a.verification] == [MATCHED, UNVERIFIED]
    assert "4242" in a.verification[1]["reasons"][0]
    assert "verification" in a.to_dict()


def test_a_discarded_answer_has_no_check(loaded):
    route(loaded, Gen("Ungrounded claim."))
    assert not ask(loaded, "oligopoly equilibrium").verification
