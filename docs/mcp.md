# Connect an MCP client

`pith mcp` lets an MCP client (an editor, a desktop assistant, another agent) search and read your
saved notes. It runs on your machine over stdio: the client starts it as a subprocess, so nothing
listens on a network port.

It is read-only. The database is opened read-only, no tool saves, edits or deletes anything, and
the server calls no model. Search is keyword search.

## Install and run

The server needs the optional MCP package:

```
uv tool install --editable '.[mcp]'    # from your Pith checkout
pith mcp
```

Pith's own commands work without it. `pith mcp` uses your usual home (`--home` or `PITH_HOME`).
Run any other `pith` command once after upgrading, so the database is current.

Register it in your client as a stdio server. For a client that takes a JSON config:

```json
{ "mcpServers": { "pith": { "command": "pith", "args": ["mcp"] } } }
```

## What the client can do

| Tool | Returns |
|---|---|
| `search` | Keyword matches: title, snippet, source URL, locator (at most 25) |
| `read_note` | One note with its body, units, cited passages, topics, related notes |
| `related` | Notes linked to one note |
| `read_source` | Source text in reading order, by source or note id and a segment range |
| `compare` | Aligned excerpts and number or date differences for 2 to 5 notes |
| `list_shelves`, `list_groups`, `list_topics` | The structure of your notes |

A bad id or range returns `{"error": {"code", "message"}}` with code `not_found`,
`invalid_argument` or `unavailable`. Long text and long lists are cut.

## Limit what the client sees

```
pith mcp --shelf research --topic pricing
pith mcp --group <group id>
```

`--shelf` can be repeated; the options combine. `pith search` takes the same three options. The client then reads only those notes, and the
listing tools are not offered. The limit is set when the server starts: a client cannot widen it.

## While it runs

`pith mcp` keeps a shared lock on your home, like the dashboard and the worker, so those keep
working and the client sees new notes as they are saved. `pith restore` refuses until the server
stops (the client disconnects, or you stop it); a crash frees the lock too.

## What leaves your control

Whatever the client reads becomes visible to the client and to the model behind it. Connecting a
client is your decision to share those notes with it; use `--shelf`, `--group` or `--topic` to share
less. Pith does not send anything itself.
