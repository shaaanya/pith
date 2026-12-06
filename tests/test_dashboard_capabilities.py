"""GET /api/capabilities: local defaults, config overrides, bad values ignored."""
import tomllib

from pith.config import load_config
from pith.dashboard.capabilities import FEATURES, view
from pith.dashboard.routes import ROUTES


def _cfg(tmp_path, toml: str):
    f = tmp_path / "config.toml"
    f.write_text(toml, encoding="utf-8")
    return load_config(f, env={"PITH_HOME": str(tmp_path)})


def test_local_defaults_enable_everything(tmp_path):
    """No config: not hosted, no demo, every feature on, AI not paused."""
    got = view(_cfg(tmp_path, ""))
    assert got == {"hosted": False, "demo": False, "features": dict.fromkeys(FEATURES, True),
                   "ai": {"paused": False, "message": None, "quota": None}}


def test_config_overrides(tmp_path):
    """A host turns features off and shows a paused banner with a quota."""
    got = view(_cfg(tmp_path, '[capabilities]\nhosted = true\n[capabilities.features]\n'
                    'channels = false\n[capabilities.ai]\npaused = true\n'
                    'message = "AI is resting."\n[capabilities.ai.quota]\nused = 3\nlimit = 10\n'))
    assert got["hosted"] is True and got["features"]["channels"] is False
    assert got["features"]["models"] is True
    assert got["ai"] == {"paused": True, "message": "AI is resting.",
                         "quota": {"used": 3, "limit": 10}}


def test_bad_values_are_ignored(tmp_path):
    """Wrong types and unknown keys fall back to defaults."""
    got = view(_cfg(tmp_path, '[capabilities]\nhosted = "yes"\n[capabilities.features]\n'
                    'channels = "no"\nbogus = false\n[capabilities.ai]\npaused = 1\n'
                    '[capabilities.ai.quota]\nused = -1\nlimit = true\n'))
    assert got["hosted"] is False and got["features"] == dict.fromkeys(FEATURES, True)
    assert got["ai"] == {"paused": False, "message": None, "quota": None}


def test_route_is_listed_and_served(client):
    """The route is in ROUTES and answers JSON with the defaults."""
    assert "capabilities.get" in {r.id for r in ROUTES}
    status, body, _ = client.req("GET", "/api/capabilities")
    assert status == 200 and body["hosted"] is False and body["features"]["channels"] is True


def test_settings_save_keeps_the_table(tmp_path):
    """Saving settings from the dashboard keeps a host's [capabilities] table."""
    from pith import settings  # pylint: disable=import-outside-toplevel
    cfg = _cfg(tmp_path, '[capabilities]\nhosted = true\n')
    new = settings.save(cfg, {"backends": {}, "tasks": {}, "allow_remote": False})
    assert tomllib.loads((tmp_path / "config.toml").read_text())["capabilities"]["hosted"] is True
    assert new.capabilities["hosted"] is True
