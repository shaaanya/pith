"""`--shelf` accepts a comma list and repeated flags alike, for search, ask and mcp."""
import argparse

from pith import cli


def _ns(**kw):
    base = dict(shelf=None, group=None, topic=None)
    return argparse.Namespace(**{**base, **kw})


def test_shelf_comma_and_repeat_agree():
    assert cli._scope(_ns(shelf=["a,b"])) == cli._scope(_ns(shelf=["a", "b"]))
    assert cli._scope(_ns(shelf=["a,b"])).shelves == ("a", "b")


def test_no_flags_is_unscoped_and_extra_flags_pass_through():
    assert cli._scope(_ns()) is None
    s = cli._scope(_ns(kind="note", since="2020-01-01", ids="x,y"))
    assert (s.kind, s.since, s.item_ids) == ("note", "2020-01-01", ("x", "y"))
