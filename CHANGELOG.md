# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [0.1.0] – unreleased

The first version of Pith, a personal knowledge base that runs on your own machine. Anything marked
**UNVERIFIED** has not been run against the real service or tool. Some inputs need a separate tool installed:
poppler or pypdf (PDFs), tesseract with poppler (scanned PDFs), tesseract (images), `yt-dlp` (video links) and
a downloaded speech model (transcription).

### Added

#### Saving

- Save from the dashboard (press `n`, or drop a file on the page), from the command line (`pith submit` with a
  link, text or file, and `--why` to record your reason), or from a drop folder.
- Save over HTTP with a token, with a recipe for an [iOS Shortcut](docs/recipes/ios-shortcut.md). The steps in
  the Shortcuts app are UNVERIFIED.
- A [browser bookmarklet](docs/recipes/bookmarklet.md) opens the dashboard's save dialog with the current page
  filled in.
- Telegram: your own bot (the author uses bot capture for real), or an import of a chat export. A short comment
  sent with a link becomes its reason, the bot reacts when a save is processed or fails, and a file sent in reply
  can complete a save that needs one. Comments, reactions, attaching and export import are UNVERIFIED.
- Email: read one folder of your own mailbox over IMAP, off unless you enable it. UNVERIFIED.
- Set up Telegram or email from the dashboard (**Settings → Telegram and email**) or with `pith setup`, with presets
  for Gmail, iCloud Mail and Fastmail, a connection test for email and one-time pairing for Telegram. Changes saved
  in the dashboard apply without a restart. UNVERIFIED against real Telegram and mail servers.
- The same link or file sent twice is saved once. Plain text notes are always kept as written, repeats included.

#### Reading

- Web pages and articles, Reddit threads, Hacker News, Mastodon and Bluesky threads, Stack Exchange questions
  with their top answers, GitHub repositories, and single X posts (paste the replies if you want them).
- PDF (including scanned pages), Word, PowerPoint, Excel and EPUB files, data tables, calendar, contact and
  email files, plain text and code.
- Images and screenshots through OCR, or through a vision model (UNVERIFIED).
- Video and audio: existing captions first, then English transcription with Cohere Transcribe 2 Nano on
  transcribe.cpp (video links through `yt-dlp` into transcription are UNVERIFIED). It replaces the earlier
  `whisper_cpp` backend: change `type` to `transcribe_cpp` and point `model_path` at the new model.
- Instagram, Threads and TikTok links, with an optional browser-cookie setting. UNVERIFIED.
- When something cannot be read, Pith says so and lets you paste the text or attach a file.

#### Notes

- Each processed save becomes a searchable note with a title and a pointer back to its source.
- With a model configured, a note holds the facts from the source, each linked to the passage it came from,
  and statements the source does not support are dropped. The model also assigns topics.
- Notes can be edited, reprocessed and deleted. Earlier versions are kept when a note changes.
- Near-duplicates are listed side by side and never merged or deleted for you.

#### Finding things again

- Full-text search, plus search by meaning when an embedding model is configured. The dashboard keeps loosely
  related results apart from matches.
- Ask answers a question from your saved notes only, with numbered citations, and shows the sources while the
  answer is written. Without an answer model it shows the matching excerpts.

#### Dashboard

- Home, with Up next, Recently saved, your groups and your intentions (Watch, Read, Try and other shelves).
- Library, showing your notes as groups, as shelves or as one list.
- Needs you, for saves that want a paste, a file, another try or removal.
- "Remind me…" brings a note back on the date you choose. The Telegram bot can also send it, if you turn that
  on (UNVERIFIED).
- Light and dark themes, and a read-only offline copy for when the server is not reachable.

#### Models

- Works with no model at all: saving, storing, search and excerpts all work.
- Local or API-key backends can be chosen per task; see [backends](docs/backends.md). Cloud backends are
  UNVERIFIED.
- A Claude, Codex or Google subscription can serve text tasks, through the vendor's CLI in a Docker Sandbox; see
  [backends](docs/backends.md#subscription-models). UNVERIFIED.
- Items saved while the notes model was unavailable are flagged, and run again when it answers.
- A host agent can do the model work instead, using the bundled [skill](skill/SKILL.md).

#### Your data

- One folder of SQLite and plain files. `pith backup`, `pith verify` and `pith restore` protect it.
- `pith export` writes a Markdown vault, `pith digest` writes a daily summary, and `pith doctor` checks health.
- Connectors hand matching saves to a program of your own; see [connectors](docs/connectors.md).
- Remote models are off until you allow them, and `pith egress` shows what was sent.

### Known limitations

What Pith does not do yet is listed in [docs/limitations.md](docs/limitations.md).
