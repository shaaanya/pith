# What Pith can do

## Capture: ways to send it something

| Way | What it is | Good for |
|---|---|---|
| Telegram bot | A bot you create yourself; share a link or file to it from any device | Saving from your phone, away from your computer |
| Email | One folder of your own mailbox, read over IMAP with an app password ([setup](getting-started.md#3-save-from-your-phone-or-mailbox)); UNVERIFIED against a real mail server | Keeping messages you move or label into that folder |
| Drop folder | Put a file, `.url`, `.webloc` or a text file of links in `<home>/inbox` | Files, iCloud/Dropbox-synced folders |
| Dashboard | Paste, drop or attach anywhere on the page (press `n`) | Saving from the laptop |
| CLI | `pith submit "<url or text>" --why "..."` or `--file PATH` | Scripts and terminals |
| HTTP endpoint | `POST /v1/inbox` with a token (`pith serve-http`) | [iOS Shortcut](recipes/ios-shortcut.md), your own tools |
| Bookmarklet | Opens the dashboard's save dialog with the current page filled in ([recipe](recipes/bookmarklet.md)) | Saving from the browser on your computer |
| Telegram export | `pith import-telegram result.json` | Backfilling an old chat |

Every way goes through the same single entry point, the inbox, so they all behave alike: the same link or file
sent twice is saved once, plain text is kept each time, and a failed item keeps its original. Details in
[inbox-contract.md](inbox-contract.md). Channels only receive: they never reply in words to what you save. The
Telegram bot can also bring back a note on the day you asked to be reminded, if you turn on `reminders`
([configuration.md](configuration.md#channelsname); UNVERIFIED).

## Read: what it understands

| Input | How |
|---|---|
| Web pages, articles, Reddit threads | Fetched and reduced to the main text (no JavaScript rendering) |
| PDF | Text per page; scanned PDFs are read with tesseract and poppler (first 30 pages) |
| Word, PowerPoint, Excel | Text extraction |
| Images, screenshots | OCR (tesseract; wrapped lines joined, stray marks dropped), or a vision model if you configure one |
| YouTube and other video | Existing captions first; transcription (whisper.cpp) only if there are none. Use a multilingual model with `language = "auto"` for non-English audio |
| Audio and voice notes | Transcription (whisper.cpp) |
| Instagram, Threads, TikTok | Often works without a login. A login wall or rate limit is retried, then the public caption is saved as a note marked partial. Optional: reuse a throwaway account's browser cookies ([configuration.md](configuration.md#instagram-threads-and-tiktok-login-walled-links)) |
| Plain text, code, notes | Stored as written |

What it cannot do yet is listed in [limitations.md](limitations.md). When Pith cannot read something it says so in plain words and asks you for help (paste the transcript,
attach the file) instead of guessing.

## Understand: one note per source

Each source becomes one note that holds the actual information (steps, numbers, names, resources, warnings),
not a description of it. Every statement points back to the part of the source it came from. A fact the
source does not support is dropped; your reason for saving is used only if you wrote one. Topics and entities
are assigned automatically; you can edit, reprocess or delete a note, and edits are versioned.

## Use: find and recall

- **Search**: full-text, plus meaning-based search when an embedding model is configured.
- **Ask**: `pith ask "..."` or the Ask box answers from your notes only, with numbered citations; with no
  answer model it shows the matching excerpts instead. `--shelf`, `--group`, `--topic`, `--kind`, `--since`
  and `--ids` limit it to part of your notes. When the excerpts share almost none of your question's
  words, Pith says so and shows the closest passages instead of writing an answer; sentences it cannot
  match to their cited excerpts get a quiet "check this" note.
  `--since` compares with when Pith made the note (a reprocess counts as making it again), not with
  the date the source was published.
- **Dates**: Pith keeps four dates apart: saved (when you saved it), published and modified (the source's
  own dates, kept only when the source states them, with the precision it gave: year, month or day),
  and retrieved (when Pith last fetched it). An unknown date is shown as "no date known", never replaced
  by the saved date. Ask shows these with each excerpt and tells the answer model they are context only:
  age is shown, but old information is not called wrong because of it.
- **Home and Library**: Home shows what is up next, what you saved recently, your groups and your intentions;
  Library shows everything as groups, shelves or a list. Near-duplicates are linked, never merged or deleted.
- **Digest**: `pith digest` writes a daily summary of what arrived.
- **Export**: `pith export` writes a plain Markdown vault (frontmatter plus body) you can open anywhere.

## Run it your way

- **Models are optional.** With none, a deterministic fallback still stores and searches. Local models
  (Ollama, whisper.cpp, tesseract) and API-key cloud models plug in per task; see [backends.md](backends.md).
- **Local by default.** Text leaves your machine only if you allow remote models, and `pith egress` shows
  exactly what was sent.
- **Yours.** One folder, SQLite plus plain files. `pith backup`, `pith verify` and `pith restore` protect it;
  `pith doctor` checks health.
