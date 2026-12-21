# Getting started

You need Python 3.13 and [uv](https://docs.astral.sh/uv/). Everything Pith stores lives in one folder
(`~/Pith` by default, change it with `PITH_HOME`).

## 1. Install and start

```
git clone https://github.com/shaaanya/pith && cd pith
uv tool install --editable .      # installs `pith` (or use `uv run pith` inside the repo)
uv tool update-shell              # only if uv warns that its bin folder is not on your PATH; then open a new terminal
pith init                         # creates the folder; in a terminal it offers the channel setup (step 3)
pith                              # same as `pith run`: worker + dashboard + enabled channels
```

`pith` prints the dashboard address (loopback only, with a token). Open it, press `n` and paste a link or a
note. It works at once with no model: Pith stores and searches the text with a deterministic fallback.

The dashboard keeps a read-only copy of the page and of what you have opened in your browser. If `pith` stops
(or the machine sleeps) you can reload the tab and still read; a banner says it is a saved copy and saving is
paused. This needs the dashboard opened at `http://127.0.0.1:<port>` (browsers only allow it on loopback or
HTTPS) and covers only pages you opened before it went down. Clear site data to remove the copy.

The dashboard opens on **Home**: what is up next, what you saved recently, your groups and your intentions.
**Library** shows everything, by groups, shelves or as a list of notes. In its Groups view, **Organize** puts
notes that are in no group yet into groups (Pith adds groups and never rearranges yours; **Undo Pith's
grouping** reverses it), **New group** lets you pick the notes yourself, **Arrange** changes the order and
**Undo last change** reverses the last change. Removing a group keeps its notes.

To stop the running app from another terminal:

```sh
pith stop
pith stop --home /path/to/Pith       # use the same home as the running instance
pith stop --timeout 120              # allow more time for active work to finish
```

`pith stop` shuts down bare `pith` / `pith run`: its dashboard, worker and enabled channels. It waits
up to 30 seconds and reports success only after those threads finish. If a job takes longer, the
command reports that shutdown is still in progress; it does not kill the job. A repeated stop is safe
and says “not running” when the instance is already stopped. Ctrl-C in the original terminal also
requests clean shutdown. Use the matching `--home` or `--config` for a nondefault home; an explicit
`--home` works even with a broken config file.

Separately launched `pith worker`, `watch`, `dashboard`, `serve-http`, frontend development and prototype
servers remain separate processes; stop them in their own terminals with Ctrl-C. Instances started
with an older version without shutdown metadata need Ctrl-C once, then can use `pith stop` after restart.

### Tools for video links and PDFs

Pith does not install these. Without them such a save shows "Needs you".

- **Video links** (YouTube and other video sites) need `yt-dlp` on your `PATH`, for example
  `uv tool install yt-dlp`, or set `[media] yt_dlp` to where it is.
- **PDFs** need poppler (`pdftotext` on your `PATH`) or pypdf installed with Pith: in the repo folder, run
  `uv tool install --editable . --with pypdf`. Scanned PDFs also need tesseract and poppler.

## 2. Add a model (optional, recommended)

A model is what turns a source into a good note. Pith is tuned for a small local model, `gemma4:e4b` via
[Ollama](https://ollama.com), but any OpenAI-compatible server or an API key works.

- Dashboard: **Settings → Add a local model / Add a cloud (API key) model**, then pick it under
  "What each job uses".
- Or edit `<home>/config.toml` (start from `config.sample.toml`):

```toml
[backends.local]
type = "openai_compat"
locality = "local"
base_url = "http://localhost:11434/v1"
model = "gemma4:e4b"
embed_model = "nomic-embed-text"      # optional: meaning-based search
```

Optional extras: `tesseract` for images (`[backends.ocr]`; see [configuration.md](configuration.md)), and `ffmpeg`
with the speech model for English audio and video without captions (`[backends.stt]`; see
[backends.md](backends.md#transcription)). Cloud backends are refused
until you set `[privacy] allow_remote = true`.

## 3. Save from your phone or mailbox

Both are optional. You use your own Telegram bot and your own mail app password; nothing runs on anyone else's
server. Set them up in either place:

- **Dashboard:** **Settings → Telegram and email** (an empty Home has a **Connect Telegram or email** button).
  With `pith` running, what you save there takes effect without a restart, once the current check ends.
- **Terminal:** `pith setup`, then pick Telegram or Email. If Pith is already running, restart it afterwards
  (`pith stop`, then `pith`).

Channels are checked only while `pith` (the same as `pith run`) is running, not under `pith dashboard` alone.
The author uses Telegram bot capture for real, but these two setup paths have been tested against stand-ins only,
and email has never been run against a real mail server. UNVERIFIED.

### Telegram

1. In Telegram, talk to @BotFather, send `/newbot` and copy the token.
2. Paste the token in the dashboard and press **Connect Telegram**, or paste it into `pith setup` (hidden). It is
   saved to `<home>/telegram_token`, never to `config.toml`.
3. Get a one-time pairing code (**Get a pairing code** in the dashboard; `pith setup` prints one). Open your bot,
   press Start and send the code.
4. Share any link, note, file, photo or voice message to the bot. The item appears in the dashboard's Inbox and
   becomes a note. The bot is meant to react 👍 when the item is processed, then reply with the note's short
   headline, and to react 😢 when it failed or needs input (UNVERIFIED).

### Email

Pith reads one folder of your mailbox over IMAP and changes nothing in it.

1. In your mail account, create that folder (`Pith` unless you choose another name). Pith does not create it.
2. Make an app password; your usual password is not what to use here.
   - [Gmail](https://support.google.com/accounts/answer/185833): needs 2-Step Verification, and may be unavailable
     on work or school accounts or with Advanced Protection.
   - [iCloud Mail](https://support.apple.com/en-us/102654): the IMAP username is usually the part of your address
     before `@`; try the full address if that fails.
   - [Fastmail](https://www.fastmail.help/hc/en-us/articles/360058752854): Basic plans have no IMAP and no app
     passwords.
   - Another provider: you need its IMAP server (TLS) and an app password. Outlook is not offered.
3. In the dashboard, pick the provider, enter the address, app password and folder, press **Test connection**,
   then **Save email**. `pith setup` asks for the same and saves only if the test passes.
4. Move or label a message into the folder. On the first check only the newest 20 messages there are taken.

**Disconnect** in the dashboard turns a channel off and deletes its saved token or password. All keys:
[configuration.md](configuration.md#channelsname).

Without Telegram: an [iOS Shortcut](recipes/ios-shortcut.md) from the phone, or a
[bookmarklet](recipes/bookmarklet.md) in the browser on your computer. Every way to capture:
[capabilities.md](capabilities.md).

## 4. Use it

```
pith submit "https://…" --why "the pricing table"   # --why is optional, and used only as you wrote it
pith search "keywords"
pith ask "what did that video say about …?"          # answers from your notes, with citations
pith inbox                                           # what is waiting or needs your help
pith doctor                                          # health check
pith backup                                          # copy your data; `pith verify` / `pith restore`
```

If something shows "Needs you", Pith could not read it (a login wall, an image with no OCR, a video with no
captions). Add what it asks for in the dashboard, or `pith clarify`, and it continues.
