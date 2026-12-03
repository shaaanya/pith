# Pith

[![CI](https://github.com/shaaanya/pith/actions/workflows/ci.yml/badge.svg)](https://github.com/shaaanya/pith/actions/workflows/ci.yml)

A personal knowledge base that runs on your own machine. Save a link, video, article, PDF, screenshot or
voice note, and Pith turns it into one searchable note with the actual facts and a pointer back to the source.
Later you can search for a detail or ask a question and get an answer, with citations, built only from what
you saved.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/dashboard-dark.png">
  <img alt="The Pith dashboard: an Up next note, recently saved notes, groups and intentions" src="docs/assets/dashboard.png">
</picture>

- **Save from anywhere:** your own Telegram bot, a drop folder, the dashboard, the CLI or HTTP.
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

## Usage

```sh
pith                                           # start the worker, dashboard and channels
pith submit "<url or text>" --why "what I want from it"
pith search "keywords"
pith ask "question about what I saved"
pith stop                                      # shut down cleanly from another terminal
```

`pith` prints the dashboard address. Open it and press `n` to save something.

To add a model or set up the Telegram bot, see [Getting started](docs/getting-started.md).

## Documentation

- [Getting started](docs/getting-started.md): install, add a model, save from your phone
- Save from your [browser](docs/recipes/bookmarklet.md) or [iPhone](docs/recipes/ios-shortcut.md): a bookmarklet and an iOS Shortcut
- [What Pith can do](docs/capabilities.md): every input it reads and every way to use it
- [How it works](docs/how-it-works.md): the pipeline from save to answer, and how a note is checked
- [Configuration](docs/configuration.md): all settings (also commented in `config.sample.toml`)
- [Backends](docs/backends.md): models and which task uses which
- [Known limitations](docs/limitations.md): what Pith does not do yet
- [Connectors](docs/connectors.md) and the [inbox contract](docs/inbox-contract.md): sending items in from your own tools

## Development

```sh
uv run pytest -q                               # Python tests
cd frontend && pnpm install && pnpm test       # dashboard tests (pnpm e2e for end-to-end)
```

The dashboard source is in `frontend/`. `pnpm build` writes `src/pith/dashboard/static/index.html`, which is
committed so a Python-only install needs no Node. Do not edit that file by hand. For live work, `pnpm dev`
proxies `/api` to a running `pith` (set `PITH_URL` and `PITH_TOKEN`).

## Status

Early (v0.1): one user on one machine. Instagram/TikTok fetching and whisper transcription have not yet
been checked against the real services.

## License

MIT. See [LICENSE](LICENSE).
