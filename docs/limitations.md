# Known limitations

What Pith does not do yet, in plain words. Anything marked **UNVERIFIED** has never been run against the real
thing; it is written from the documentation of that tool and may not work.

## Reading the web

- **No JavaScript.** Pages are fetched as plain HTML and reduced to the main text. A page that builds its content
  in the browser (many single-page apps) arrives nearly empty.
- **Paywalls and login walls.** Pith does not log in. When a page looks like a wall ("subscribe to continue",
  "enable JavaScript", "verify you are human") it stops and asks you to paste the text. A paywalled page that still
  ships its article text in its HTML can work.
- **Size.** Pages, files and uploads over `max_fetch_bytes` (50 MB by default) are refused.

## Social video (Instagram, Threads, TikTok)

- Without a login these sites often refuse `yt-dlp`. Pith retries twice, then saves the public caption as a note
  marked partial, or asks you to paste the transcript.
- The cookie option reuses a throwaway account's browser cookies; see
  [configuration.md](configuration.md#instagram-threads-and-tiktok-login-walled-links). It is off by default, it is
  against those sites' terms, and a session can expire at any time. UNVERIFIED against the real sites.
- Reels have no caption track, so they need a transcription backend as well.
- `yt-dlp` follows its own redirects outside Pith's URL checks.

## Models

- The note quality depends on the model. Small local models can miss details or produce shallow notes; Pith drops
  statements the source does not support, but it cannot add what the model missed.
- Cloud backends (`anthropic`, and `openai_compat` pointed at a hosted service) have not been run against the real
  services. UNVERIFIED.
- Vision (describing images and video frames) and reranking are accepted in config for `openai_compat` only.
  UNVERIFIED against a real vision model and a real rerank server ([backends.md](backends.md)).
- Settings detection against a real Ollama or LM Studio is UNVERIFIED.
- Subscription models (Claude, Codex or Google through their own CLI in a Docker Sandbox, which needs `sbx`) are
  tested with a stubbed `sbx` only. UNVERIFIED. They do text tasks only, count as remote (`allow_remote = true`),
  and a sandbox login can expire ([backends.md](backends.md#subscription-models)).
- The `classify` task is accepted but no step uses it yet.

## Transcription and OCR

- **whisper.cpp** was run for real with v1.9.6 built from source on Linux (arm64) and the `ggml-tiny.en` and
  `ggml-base.en` models, on short synthesised English speech in WAV, MP3 and MP4 files. Real recordings, other
  languages, multilingual models and `language = "auto"` are UNVERIFIED. Without it, audio and video with no
  captions stop and ask for a transcript.
- Audio with no speech can still produce invented words: `ggml-base.en` wrote "You" for eight seconds of silence.
  Segments that are only a sound marker such as `[BLANK_AUDIO]` are dropped.
- A timestamp in a citation covers a whole passage, which for a short clip is the entire clip.
- Use a multilingual model with `language = "auto"` for non-English audio.
- **Images** are read with tesseract (or a vision model if you configure one). Handwriting and low-quality photos
  read poorly.
- **Scanned PDFs** are read with tesseract and poppler, and only the first 30 pages. Without both, the item asks
  for help.

## Capture channels

- **Telegram:** the author uses bot capture for real. Comments sent with a link, reactions, reminders, attaching a
  file to a save that needs it, and chat export import are UNVERIFIED. Setting the bot up from the dashboard or with
  the current `pith setup` has been tested against a stand-in for Telegram only.
- **Email** has never been run against a real mail server (tests use fakes). UNVERIFIED. It signs in with an app
  password over IMAP: there is no OAuth sign-in, so no Outlook preset. It reads one folder by checking it every so
  often (no push), changes nothing in the mailbox, and does not create the folder. The folder name, address and
  password must be plain ASCII. The folder instructions for Gmail and iCloud are UNVERIFIED.
- If `PITH_IMAP_PASSWORD` is set before any mailbox is saved, the dashboard cannot finish the first email setup;
  use `pith setup`.
- A running `pith` applies channel changes saved in the dashboard without a restart, once the current check ends.
  After `pith setup` or a hand edit of the config file, restart it.
- Telegram's own limit on bot downloads is 20 MB; larger files are skipped.
- Channels only receive. They do not answer what you save; the Telegram bot only handles pairing, reacts to
  messages and sends the optional reminder.
- Phone capture over HTTP needs the phone to reach your computer; see [configuration.md](configuration.md#http).

## Search and Ask

- Meaning-based search needs an embedding model. Without one, search is full-text only.
- Without an answer model, Ask shows the matching excerpts instead of an answer.
- Ask answers from your notes only. Its checks make sure the cited numbers exist; they do not prove the claim
  matches the source.
- Near-duplicate thresholds for embeddings are UNVERIFIED against real models.

## Security notes

- The dashboard and the HTTP endpoint listen on `127.0.0.1` by default. A non-loopback address is refused unless a
  token is set. There are no user accounts: whoever has the token has everything.
- The dashboard API accepts two secrets, the Telegram bot token and the mail app password (model API keys are
  still never accepted). They are saved to files in the Pith home that only your user can read, and are never sent
  back. If you serve the dashboard beyond `127.0.0.1`, they cross that network unencrypted when you save them.
- Remote models are off until you set `allow_remote = true`. `pith egress` shows what was sent.
- Saved pages and files are untrusted text. Pith delimits them and validates model output, which reduces prompt
  injection but is not proof against it: a hostile page may still sway a model. In host-agent mode the text goes to
  that agent's own model with the same caveat.
- Pith fetches the links you give it. A link from imported chat content, or a redirect from a public site to a
  private address, is refused. A link you submit yourself may point at a private address on purpose, so do not
  paste links you do not trust.
