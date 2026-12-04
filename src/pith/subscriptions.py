"""Subscription models: a vendor's own CLI run as a `cli` backend inside a Docker Sandbox.

The dashboard names a vendor and a model; the command is always written here, from the built-in
table or from `[subscriptions.<name>]` tables in the user's config file. In a definition, `command`
is the CLI call inside the sandbox with `{model}` where the model goes, `setup` lists the one-time
shell commands, and `prompt_via` / `context_window` are as for a `cli` backend. The sandbox is
always `pith-<name>`."""
import re

_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}")  # no leading "-": never read as a flag
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,23}")
_KEYS = {"command", "setup", "prompt_via", "context_window"}
_CONTEXT = 32000  # tokens; the cli default would split long sources into extra metered calls

# Tools and the user's own CLI settings are switched off so a model only answers.
BUILTIN = {
    "claude": {
        "command": ["claude", "-p", "--model", "{model}", "--safe-mode", "--effort", "low",
                    "--tools", "", "--no-session-persistence"],
        "setup": ["sbx create --name pith-claude claude", "sbx run --name pith-claude"],
    },
    "codex": {
        "command": ["codex", "exec", "-m", "{model}", "-c", "model_reasoning_effort=low",
                    "--sandbox", "read-only", "--ephemeral", "--skip-git-repo-check",
                    "--color", "never", "--ignore-user-config", "--ignore-rules"],
        "setup": ["sbx create --name pith-codex codex",
                  "sbx exec -it pith-codex codex login --device-auth"],
    },
    "antigravity": {  # Google
        "command": ["agy", "--model", "{model}", "--effort", "low", "--mode", "default",
                    "--disable-slash-commands", "-p"],
        "setup": ['sbx create --name pith-antigravity "docker.io/sbx/antigravity:latest"',
                  "sbx run --name pith-antigravity"],
        "prompt_via": "arg",
        "context_window": 16000,  # the prompt is one argument, and Linux caps its size
    },
}


def check(name: str, d) -> dict:
    """A `[subscriptions.<name>]` table, validated; ValueError says what is wrong."""
    where = f"subscriptions.{name}"
    if not _NAME.fullmatch(name):
        raise ValueError(f"{where}: name it with lower-case letters, digits and - (max 24)")
    if not isinstance(d, dict):
        raise ValueError(f"{where} must be a table")
    if extra := sorted(set(d) - _KEYS):
        raise ValueError(f"{where}: unknown keys {', '.join(extra)}")
    for key in ("command", "setup"):
        v = d.get(key, [])
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            raise ValueError(f"{where}.{key} must be a list of strings")
    if not any("{model}" in x for x in d.get("command", [])):
        raise ValueError(f"{where}.command must contain {{model}}, so a model is always chosen")
    if d.get("prompt_via", "stdin") not in ("stdin", "arg"):
        raise ValueError(f'{where}.prompt_via must be "stdin" or "arg"')
    window = d.get("context_window", _CONTEXT)
    if type(window) is not int or window < 1000:  # pylint: disable=unidiomatic-typecheck  # a bool is not a size
        raise ValueError(f"{where}.context_window must be an integer >= 1000")
    return d


def sub_spec(kind, model, custom: dict | None = None) -> dict:
    """Server-authored cli spec for vendor `kind`, with `custom` definitions added to the built-in
    ones. Always remote (the text goes to the vendor), so allow_remote applies. ValueError on an
    unknown vendor or a missing or bad model."""
    table = BUILTIN | (custom or {})
    if not isinstance(kind, str) or kind not in table:
        raise ValueError(f"subscription {kind!r} is not supported (known: {sorted(table)})")
    model = model.strip() if isinstance(model, str) else ""
    if not _MODEL.fullmatch(model):
        raise ValueError(f"{kind}: choose a model (letters, digits, . _ : / -)")
    d = table[kind]
    command = ["sbx", "exec", "-i", "--no-progress", f"pith-{kind}",
               *(x.replace("{model}", model) for x in d["command"])]
    return {"type": "cli", "subscription": kind, "locality": "remote", "timeout": 300,
            "context_window": d.get("context_window", _CONTEXT),
            "prompt_via": d.get("prompt_via", "stdin"), "model": model, "command": command}
