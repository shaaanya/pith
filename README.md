# Pith

[![CI](https://github.com/shaaanya/pith/actions/workflows/ci.yml/badge.svg)](https://github.com/shaaanya/pith/actions/workflows/ci.yml)

A personal knowledge base that runs on your own machine. Save a link, video, article, PDF, screenshot or
voice note, and Pith turns it into one searchable note with the actual facts and a pointer back to the source.
Later you can search for a detail or ask a question and get an answer, with citations, built only from what
you saved.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/dashboard-dark.png">
  <img alt="The Pith dashboard: search or ask box, today's note, shelves of saved notes and kept groups" src="docs/assets/dashboard.png">
</picture>

- **Save from anywhere:** your own Telegram bot, your mailbox, a drop folder, the dashboard, the CLI or HTTP.
- **Reads most things:** web pages, PDFs, Office files, images (OCR), video and audio (captions or transcription).
- **Checks its notes:** a model pulls out the facts, then code drops any fact the source does not support.
- **Stays local:** one folder of SQLite and plain files. No account and no cloud, unless you add a cloud model.
- **Model optional:** runs with no model at all, and is tuned for a small local one (`gemma4:e4b` on Ollama).

## Installation

Requires Python 3.13 and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/shaaanya/pith && cd pith
uv tool install --editable .
pith init
```

If uv warns that its tool folder is not on your `PATH`, run `uv tool update-shell` and open a new terminal.

Video links also need `yt-dlp`, and PDFs need poppler or pypdf; Pith installs neither. See
[Getting started](docs/getting-started.md#tools-for-video-links-and-pdfs).

## Usage

```sh
pith                                           # start the worker, dashboard and channels
pith submit "<url or text>" --why "what I want from it"
pith search "keywords"
pith ask "question about what I saved"
pith stop                                      # shut down cleanly from another terminal
```

`pith` prints the dashboard address. Open it and press `n` to save something.

Set up Telegram or email in the dashboard (**Settings → Telegram and email**) or with `pith setup`. That, and
adding a model, is covered in [Getting started](docs/getting-started.md).

## Documentation

- [Getting started](docs/getting-started.md): install, add a model, save from your phone or mailbox
- Save from your [browser](docs/recipes/bookmarklet.md) or [iPhone](docs/recipes/ios-shortcut.md): a bookmarklet and an iOS Shortcut
- [What Pith can do](docs/capabilities.md): every input it reads and every way to use it
- [MCP](docs/mcp.md): let an editor or assistant search and read your notes, read-only
- [How it works](docs/how-it-works.md): the pipeline from save to answer, and how a note is checked
- [Configuration](docs/configuration.md): all settings (also commented in `config.sample.toml`)
- [Backends](docs/backends.md): models and which task uses which
- [Known limitations](docs/limitations.md): what Pith does not do yet
- [Connectors](docs/connectors.md) and the [inbox contract](docs/inbox-contract.md): sending items in from your own tools

## Development

`uv run pytest -q` runs the Python tests. Setup, the dashboard build and pull requests are covered in
[CONTRIBUTING.md](CONTRIBUTING.md); report security problems as described in [SECURITY.md](SECURITY.md).

## Status

Early (v0.1): one user on one machine. The author uses Telegram bot capture for real. Telegram comments,
reactions, reminders, attaching a file to a stuck save, chat export import and email are UNVERIFIED, and so is
Instagram/TikTok fetching. Transcription is English only (Cohere Transcribe 2 Nano) and has been run on a Mac with Apple silicon;
see [known limitations](docs/limitations.md).

## License

MIT. See [LICENSE](LICENSE).
