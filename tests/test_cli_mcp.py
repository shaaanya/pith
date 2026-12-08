"""`pith mcp`: argument handling and failures that need no SDK."""
import sys

import pytest
from test_access import QUERY, scopes, world_fixture  # noqa: F401  (fixture)

from pith import cli
from pith.mcp_tools import make_tools
from pith.readonly import open_readonly


def run(*argv):
    return cli.main(["mcp", *argv])


def test_mcp_flags_are_parsed():
    a = cli.build_parser().parse_args(["mcp", "--shelf", "a", "--shelf", "b", "--group", "g",
                                       "--topic", "t"])
    assert (a.shelf, a.group, a.topic) == (["a", "b"], "g", "t")


def test_missing_home_exits_without_creating_it(tmp_path):
    home = tmp_path / "none"
    with pytest.raises(SystemExit, match="no Pith database"):
        run("--home", str(home))
    assert not home.exists()


def test_unknown_shelf_exits(svc):
    with pytest.raises(SystemExit, match="nope"):
        run("--home", str(svc.cfg.home), "--shelf", "nope")


def test_missing_sdk_gives_install_hint(svc, monkeypatch):
    monkeypatch.setitem(sys.modules, "pith.mcp_server", None)
    with pytest.raises(SystemExit, match=r"\.\[mcp\]"):
        run("--home", str(svc.cfg.home))


def test_cli_search_and_mcp_search_return_the_same_hits_for_each_scope(svc, world, capsys):
    flags = {"shelf": ["--shelf", world["shelf"]], "group": ["--group", "g1"],
             "topic": ["--topic", "pricing"]}
    ro = open_readonly(svc.cfg)
    for name, scope in scopes(world).items():
        if name not in flags:
            continue
        cli.main(["search", "--mode", "fts", "--home", str(svc.cfg.home), *flags[name],
                  *QUERY.split()])
        lines = capsys.readouterr().out.splitlines()
        cli_ids = [ln.split()[0] for ln in lines if ln.startswith("    ")]
        mcp_ids = [h["id"] for h in make_tools(ro, scope)["search"](QUERY)["hits"]]
        assert cli_ids == mcp_ids and mcp_ids, name
        assert set(mcp_ids) <= world["rivals_set"], name


def test_cli_search_unknown_scope_exits(svc):
    with pytest.raises(SystemExit, match="nope"):
        cli.main(["search", "x", "--home", str(svc.cfg.home), "--group", "nope"])
