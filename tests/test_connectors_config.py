"""[[connector]] tables are validated at load; every error is a ConfigError."""
import pytest

from pith.config import ConfigError, load_config


def _load(tmp_path, toml):
    path = tmp_path / "c.toml"
    path.write_text(toml, encoding="utf-8")
    return load_config(path, env={"PITH_HOME": str(tmp_path / "h")})


GOOD = '[[connector]]\nname = "job"\nmatch = { prefix = "job:" }\ncommand = ["echo", "{text}"]\n'


def test_connectors_default_empty(tmp_path):
    assert _load(tmp_path, "").connectors == []


def test_valid_connector_loads_with_defaults(tmp_path):
    (c,) = _load(tmp_path, GOOD).connectors
    assert c["name"] == "job" and c["on"] == "submitted" and c["consume"] is True
    assert c["type"] == "command" and c["attempts"] == 1 and c["timeout"] == 900


@pytest.mark.parametrize("bad", [
    '[[connector]]\nmatch = { prefix = "j:" }\ncommand = ["x"]\n',                      # no name
    GOOD + GOOD,                                                                        # duplicate
    GOOD.replace('name = "job"', 'name = "job"\non = "saved"'),
    GOOD.replace('name = "job"', 'name = "job"\nconsume = false'),
    GOOD.replace('prefix = "job:"', 'prefix = ""'),
    GOOD.replace('name = "job"', 'name = "job"\nadapters = ["smtp"]'),
    GOOD.replace('name = "job"', 'name = "job"\nattempts = 0'),
    GOOD.replace('name = "job"', 'name = "job"\ntimeout = 0'),
    GOOD.replace('match = { prefix = "job:" }', 'match = "job:"'),
    GOOD.replace('prefix = "job:"', 'subject = "x"'),
    GOOD.replace('["echo", "{text}"]', '"echo {text}"'),
])
def test_bad_connector_is_a_config_error(tmp_path, bad):
    with pytest.raises(ConfigError):
        _load(tmp_path, bad)
