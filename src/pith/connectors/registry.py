"""Transport registry: config `type` -> "module:Class", imported lazily (same idiom as providers)."""
import importlib

from pith.config import ConfigError

from .ports import Transport

TYPES = {"command": "pith.connectors.command:CommandTransport"}


def build_transport(spec: dict) -> Transport:
    """The transport for a connector table. A `type` holding ":" is the user's own `module:Class`."""
    target = TYPES.get(spec["type"], spec["type"])
    if ":" not in target:
        raise ConfigError(f"connector {spec['name']}: unknown type {spec['type']!r}")
    module, _, attr = target.partition(":")
    try:
        cls = getattr(importlib.import_module(module), attr)
    except (ImportError, AttributeError) as e:
        raise ConfigError(f"connector {spec['name']}: cannot load {target}: {e}") from e
    return cls.from_spec(spec)
