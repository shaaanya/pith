"""config.sample.toml parses, loads, and builds a registry (placeholders are never contacted)."""
from pathlib import Path

from pith.config import load_config
from pith.providers.registry import Registry

SAMPLE = Path(__file__).parent.parent / "config.sample.toml"


def test_sample_loads_and_builds(tmp_path):
    """The sample is a valid config: defaults are safe and the routes resolve."""
    cfg = load_config(SAMPLE, env={"PITH_HOME": str(tmp_path / "home")})
    assert cfg.allow_remote is False
    assert cfg.http_bind == "127.0.0.1"
    assert set(cfg.backends) >= {"local", "heuristic"}
    reg = Registry.from_config(cfg)
    assert [b.type for b in reg.chain("distill")] == ["openai_compat", "heuristic"]
    assert not any(b.locality == "remote" for b in reg.chain("distill"))


def test_sample_connector_block_loads_when_uncommented(tmp_path):
    """The commented [[connector]] example is a valid connector."""
    text = SAMPLE.read_text(encoding="utf-8")
    block = text[text.index("# [[connector]]"):].split("\n\n")[0]
    path = tmp_path / "c.toml"
    path.write_text("\n".join(ln[2:] if ln.startswith("# ") else ln for ln in block.splitlines()),
                    encoding="utf-8")
    cfg = load_config(path, env={"PITH_HOME": str(tmp_path / "home")})
    assert [c["name"] for c in cfg.connectors] == ["job-search"]
