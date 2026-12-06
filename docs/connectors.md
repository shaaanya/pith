# Connectors

A connector hands what you send to Pith to a program of your own, and records whether the hand-off worked.
Pith does not read, summarise or save a routed item, and it does not look inside your program. It is how you
plug a workflow in (a job-search pipeline, a script, a webhook) without Pith knowing anything about it.

Built: **phase 1**, hand-off on submit. Not built: enrichment (a plugin adding facts to a note, such as naming
the song in a reel), observers (run a program and also keep the item), and hooks other than `submitted`.

## Configure one

```toml
[[connector]]
name     = "job-search"
match    = { prefix = "job:" }                      # all keys must hold
command  = ["/path/to/script", "{text}"]            # an argv list, never a shell string
timeout  = 900                                      # seconds (default 900)
attempts = 1                                        # default 1: no automatic retry
adapters = ["telegram", "cli", "dashboard", "http"] # default; imap, telegram_export, fs are opt-in
```

Send `job: https://example.com/jobs/42` from any allowed channel. Pith stores a record of the hand-off, runs
your command, and shows `routed:job-search:done` (or `failed` with the reason) in `pith inbox`.

| `match` key | Holds when |
|---|---|
| `prefix` | The text, or the words you sent with a link, starts with it (case-insensitive, whole first word). The rest is the payload. Use a sigil such as `job:`; a bare `job` would catch any note that starts with the word. A prefix with nothing after it is a normal note. |
| `url` | A glob on the link's host and path, for example `example.com/jobs/*`. |
| `platform`, `kind` | Equal to what Pith worked out (`github`; `url`, `text` or `file`). |
| `predicate` | `"my_pkg.mod:func"`: your function takes the event and returns true or false. |

The first connector in the file that matches wins. A message in Telegram is split into its links first, so
`job: <link>` reaches Pith as the link plus your words; the prefix is read from your words.

## What your program receives

The command gets `{text}`, `{url}` and `{id}` replaced inside each argument (plain text replacement, never
through a shell), the environment variables `PITH_DELIVERY_ID` and `PITH_CONNECTOR`, and this JSON on stdin. The program runs with a
minimal environment (`PATH`, `LANG`, a temporary `HOME` and working directory): none of your other variables, API keys
included, reach it. List the ones it needs in `env = ["NAME", ...]` on the connector (add `"HOME"` for the real home).
A program that writes more than 8 MB to stdout or stderr is stopped and the delivery fails:

```json
{"v": 1, "event": "submitted", "delivery_id": "01M...", "connector": "job-search",
 "adapter": "telegram", "platform": "unknown", "kind": "url",
 "text": "https://example.com/jobs/42", "url": "https://example.com/jobs/42",
 "user_context": "job: https://example.com/jobs/42", "file": null,
 "submitted_at": "2026-11-25T10:00:00Z"}
```

`file` is the absolute path of the stored original for a file you sent. Ignore fields you do not know.
Exit 0 means done; anything else is a failure, and the last line of stderr is kept as the reason. Your program
may print one JSON object instead: `{"v":1,"status":"ok|failed","detail":"...","data":{...}}`. It can fail a run
that exited 0; it cannot hide a bad exit code. Output is cut to 500 characters; a run past `timeout` is killed with
everything it started.

Delivery is at least once. `delivery_id` is stable across retries, so a program that must not run twice can
remember it. `pith retry <id>` (or Retry in the dashboard) runs a routed item again on purpose; sending the same
link again does nothing unless the first run failed.

## Safety

- **Text other people write never starts a command.** Items split out of a link list, zip or email are never
  routed, and `imap`, `telegram_export` and `fs` only route when the connector lists them in `adapters`.
- **Your program receives whatever you send.** If it is `claude -p "/skill {text}"`, the text is input to a model.
  Pith cannot sanitise that: what the skill may do is set by the skill's own permissions.
- **Try the command by hand first.** `claude -p` loads your Claude hooks and plugins and denies tools that need
  approval unless you give it a permission setting. Run the exact command in a terminal, find the flags it needs,
  and put exactly those in `command`.
- No network is opened by Pith for a connector. A program that uses the network is outside Pith's privacy rules.

## Your own transport

`type = "command"` is the only built-in. Your own is a class with two members, named by `module:Class`:

```toml
[[connector]]
name = "mine"
type = "my_pkg.mod:MyTransport"
match = { url = "example.com/*" }
```

```python
class MyTransport:
    @classmethod
    def from_spec(cls, spec: dict): ...          # spec is the connector table; raise ConfigError if bad
    def deliver(self, env) -> "Delivery": ...    # env: pith.connectors.ports.Envelope
```

Return `Delivery("ok" | "failed", detail, data)`. The module must be importable by the process running Pith.
Selectors extend the same way through `predicate`.

## Where it lives

`src/pith/connectors/`: `ports.py` (the types), `router.py` (matching), `registry.py` (transport lookup),
`command.py`, `deliver.py` (the worker that runs deliveries). `Inbox.submit` asks the router; a match stores a
`routed` inbox row, a `deliveries` row and a job of kind `connector`. `pith run` starts a separate thread for those
jobs, so a slow program never delays notes. The dashboard has no connector surface yet, and its lists leave routed
rows out; use `pith inbox`.
