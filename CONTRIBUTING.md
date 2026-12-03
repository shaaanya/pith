# Contributing

## Setup

You need Python 3.13 and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/shaaanya/pith && cd pith
uv sync
uv run pytest -q                  # Python tests
```

Some tests use `ffmpeg`, `pdftotext` (poppler) and `tesseract` and are skipped when those are missing.
Install them to run the same tests as CI.

## Dashboard

The dashboard source is in `frontend/`. You need Node and [pnpm](https://pnpm.io/) (the version is pinned in
`frontend/package.json`).

```sh
cd frontend
pnpm install
pnpm test                                         # unit tests
pnpm typecheck
pnpm lint
pnpm build
pnpm exec playwright install --with-deps chromium  # once, before the end-to-end tests
pnpm e2e                                          # builds, then runs Playwright; needs ffmpeg
```

`pnpm build` writes `src/pith/dashboard/static/index.html`. That file is committed so a Python-only install
needs no Node. After any change under `frontend/`, rebuild and commit it with your change; CI fails when it is
stale. Do not edit it by hand.

For live work, run `pith` and then `pnpm dev`, which proxies `/api` to it. Set `PITH_URL` and `PITH_TOKEN` to
the address and token that `pith` printed.

## Pull requests

- Keep them small: one change per pull request.
- Use [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, `test:` …).
- Add or update a test for any change in behaviour. User-visible dashboard changes get an end-to-end spec.
- Use made-up data in tests and fixtures: no real account names, share links, chat IDs or tokens.
- Security problems go through [SECURITY.md](SECURITY.md), not a pull request.
