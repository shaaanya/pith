"""Video/audio extraction, captions first.

URL: yt-dlp metadata + existing (manual or auto) subtitles -> timed text, nothing downloaded. Only
when there are no captions AND a `transcribe` backend is configured is audio downloaded and
transcribed. Local files go straight to the transcriber after ffmpeg -> 16 kHz mono wav. Frames
that show something new (see `visual.py`) are read by the `ocr` backend; text the speech lacks becomes
`t=<s>;ocr` sections. They also go to a `describe` (vision) backend when one is configured and the
transcript is < 200 chars.

The URL is passed to yt-dlp and cited exactly as submitted (the canonical form is only the dedupe
key); when yt-dlp reports a `webpage_url` that is cited instead. Checked against real yt-dlp
(generic extractor, loopback): it echoes a direct URL back unchanged and reports the target of a
redirect; other extractors are UNVERIFIED.

Captions: the video's own language when it is not English (never translated by code), else English; when none exists
the item falls back to transcription (or asks for clarification). Instagram/TikTok extraction
usually needs cookies/login and is rate-limited; on such a failure we raise
NeedsClarificationError carrying the page caption (og:description) if reachable. That path is
tested only against a fake yt-dlp -- real Instagram/TikTok behaviour is UNVERIFIED here.
The default tests use stub transcribers; tests/e2e/test_live_stt.py runs the real model.
All subprocess calls use argument lists (no shell), timeouts, and the URL after `--`.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from pith import memo, netguard, procs
from pith.domain import dates
from pith.domain.display import submitted_url

from pith.pipeline.extractors import stills as stills_mod, visual, web
from pith.pipeline.extractors.base import (
    Extracted,
    ExtractCtx,
    NeedsClarificationError,
    RateLimited,
    register,
)
from pith.pipeline.extractors.vtt import parse_vtt
from pith.providers.ports import TimedText

INFO_TIMEOUT = 60  # seconds; module-level so tests can shorten
DOWNLOAD_TIMEOUT = 900
FFMPEG_TIMEOUT = 600
MAX_FRAMES, SHORT_TRANSCRIPT = 8, 200
MAX_STILLS_SECONDS = 180  # only short videos (reels, shorts) are downloaded just for stills
MAX_VISUAL_SECONDS = 1800  # a linked video longer than this is not downloaded just for its frames
NO_TRANSCRIBER = "no captions and no transcription backend"
_SOCIAL = ("instagram.com", "threads.net", "threads.com", "tiktok.com")
_clock, _sleep = time.monotonic, time.sleep  # module-level so tests can replace them
_last: dict[str, float] = {}  # cookie host -> when its last logged-in fetch was allowed to start
_last_lock = threading.Lock()
_LOGIN = re.compile(
    r"login|log in|sign in|cookies|rate.?limit|private|not available|empty media|requires? auth",
    re.I,
)
# A login wall or rate limit is retried by the job queue this many times (attempts are 1-based) before
# the public caption is kept as a thin note. A reel that is gone or private is not retried.
RATE_LIMIT_RETRIES = 2
_GONE = re.compile(r"not available|unavailable|private|deleted|removed|404|does not exist", re.I)
# some transcribers mark music as [Music], [BLANK_AUDIO], (upbeat music) or note symbols
_NON_SPEECH = re.compile(r"\[[^\]]*\]|\([^)]*\)|[♪♫\s]")
_OG = re.compile(
    r'<meta[^>]+(?:property|name)=["\'](?:og:)?description["\'][^>]+content=["\']([^"\']*)', re.I
)


def _throttle(host: str, gap: float) -> None:
    """Space logged-in fetches to one host `gap` seconds apart: a human-like pace is what keeps
    the account behind the browser session from being flagged."""
    with _last_lock:
        now = _clock()
        start = max(now, _last.get(host, now - gap) + gap)
        _last[host] = start
    if start > now:
        _sleep(start - now)


_KEEP = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy",
         "all_proxy", "no_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR", "TMPDIR")
_PROFILE_ENV = ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "USER")  # cookies


def _run(cmd: list[str], timeout: float, what: str, profile: bool = False) -> procs.ProcResult:
    """Run a media tool in a minimal environment; `profile` adds the login variables a browser cookie
    read needs."""
    try:
        return procs.run(cmd, timeout=timeout, keep=_KEEP + (_PROFILE_ENV if profile else ()))
    except FileNotFoundError:
        raise NeedsClarificationError(
            f"{what} not found ({cmd[0]}); install it or set its path in config"
        ) from None
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{what} timed out after {timeout}s") from None


class MediaToolError(RuntimeError):
    """yt-dlp exited non-zero; the message is its (trimmed) stderr."""


class YtDlp:
    """Thin yt-dlp wrapper: argument lists only, URL after `--`."""

    def __init__(self, binary: str = "yt-dlp", max_bytes: int | None = None,
                 cookies: str | None = None):
        self.binary, self.max_bytes = binary, max_bytes
        # cookies: a validated --cookies-from-browser value (config rejects anything flag-like)
        self.auth = ["--cookies-from-browser", cookies, "--sleep-requests", "1"] if cookies else []
        self.size = ["--max-filesize", str(max_bytes)] if max_bytes else []

    def _ok(self, cmd, timeout):
        r = _run(cmd, timeout, "yt-dlp", bool(self.auth))
        if r.returncode != 0:
            raise MediaToolError((r.stderr or r.stdout or "yt-dlp failed").strip()[-500:])
        return r

    def _found(self, tmpdir, pattern, r, optional=False) -> Path:
        files = sorted(Path(tmpdir).glob(pattern))
        if files:
            return files[0]
        if "larger than max-filesize" in r.stdout:  # real yt-dlp skips the file and exits 0
            msg = f"media larger than max_fetch_bytes ({self.max_bytes})"
            raise MediaToolError(msg) if optional else NeedsClarificationError(msg)
        raise MediaToolError("yt-dlp produced no file")

    @staticmethod
    def caption_langs(info: dict) -> list[str]:
        """yt-dlp `--sub-langs` values to try, best first. The video's own language comes first when it
        is not English: YouTube offers machine-translated English auto-captions for almost every video,
        so asking for English first would return a translation, not what was said. Never `all`: with
        auto-captions that is ~150 tracks. Keys are like `de-DE-<hash>` (uploaded) and `de-orig` (auto)."""
        lang = str(info.get("language") or "").split("-")[0].lower()
        if not lang or lang == "en":
            return ["en.*,en"]
        subs, auto = info.get("subtitles") or {}, info.get("automatic_captions") or {}
        own = f"{lang}.*,{lang}" if any(k.split("-")[0] == lang for k in subs) else (
            f"{lang}-orig" if f"{lang}-orig" in auto else f"{lang}.*,{lang}")
        return [own, "en.*,en"]

    def info_and_subs(self, url: str, tmpdir: Path) -> tuple[dict, Path | None]:
        """Metadata plus one caption file (the video's own language, else English); nothing else downloaded.
        `info["_caption_lang"]` says which language the caption is in."""
        base = [self.binary, "--no-playlist", "--no-warnings", *self.auth]
        out = self._ok([*base, "--dump-json", "--", url], INFO_TIMEOUT).stdout.strip()
        if not out:
            raise MediaToolError("yt-dlp returned no metadata")
        info = json.loads(out.splitlines()[0])
        for langs in self.caption_langs(info):
            try:
                self._ok(
                    [
                        *base,
                        "--skip-download",
                        "--write-subs",
                        "--write-auto-subs",
                        "--sub-langs",
                        langs,
                        "--sub-format",
                        "vtt",
                        "-o",
                        str(Path(tmpdir) / "sub.%(ext)s"),
                        "--",
                        url,
                    ],
                    INFO_TIMEOUT,
                )
            except MediaToolError as e:  # e.g. 429 on the subtitle fetch: fall back to transcription
                info["_subs_error"] = str(e)
                break
            vtts = sorted(Path(tmpdir).glob("sub*.vtt"), key=lambda p: (len(p.name), p.name))
            if vtts:
                info["_caption_lang"] = langs.split(",")[0].split(".")[0].split("-")[0]
                return info, vtts[0]
        return info, None

    def download_audio(self, url: str, tmpdir: Path) -> Path:
        """Download the audio track for transcription."""
        r = self._ok(
            [
                self.binary,
                "--no-playlist",
                "--no-warnings",
                *self.auth,
                *self.size,
                "-x",
                "--audio-format",
                "wav",
                "-o",
                str(Path(tmpdir) / "audio.%(ext)s"),
                "--",
                url,
            ],
            DOWNLOAD_TIMEOUT,
        )
        return self._found(tmpdir, "audio.*", r)

    def download_video(self, url: str, tmpdir: Path) -> Path:
        """Download the video for frame description."""
        r = self._ok(
            [
                self.binary,
                "--no-playlist",
                "--no-warnings",
                *self.auth,
                *self.size,
                "-f",
                "worst[height>=360][ext=mp4]/worst[height>=360]/worst",
                "-o",
                str(Path(tmpdir) / "video.%(ext)s"),
                "--",
                url,
            ],
            DOWNLOAD_TIMEOUT,
        )
        return self._found(tmpdir, "video.*", r, optional=True)


def _ffmpeg(cfg, args: list[str]) -> None:
    r = _run([cfg.ffmpeg_binary, "-y", "-loglevel", "error", *args], FFMPEG_TIMEOUT, "ffmpeg")
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {r.stderr.strip()[-300:]}")


def _caption_from_page(url: str, untrusted: bool = False) -> str | None:
    try:
        res = web.fetch(url, max_bytes=2_000_000, timeout=10, untrusted=untrusted)
        m = _OG.search(res.body.decode("utf-8", "replace"))
        return re.sub(r"\s+", " ", m.group(1)).strip() or None if m else None
    except Exception:  # pylint: disable=broad-exception-caught  # best effort only
        return None


def _public_caption(url: str, info: dict | None, untrusted: bool = False) -> str | None:
    return (
        (info or {}).get("description")
        or (info or {}).get("title")
        or (_caption_from_page(url, True) if untrusted else _caption_from_page(url))
    )


def _saved(row) -> bool:
    try:
        return bool(row["source_id"])
    except (KeyError, IndexError, TypeError):
        return False


def _unreachable(ctx, url: str, err: str, info: dict | None, cookies: str | None) -> Extracted:
    """Login wall or rate limit: retry later, then keep the public caption, else ask for a paste."""
    try:
        attempts = int(ctx.row["attempts"])
    except (KeyError, IndexError, TypeError, ValueError):
        attempts = RATE_LIMIT_RETRIES + 1  # unknown: treat as the last attempt
    host = (urlparse(url).hostname or url).removeprefix("www.")
    if attempts <= RATE_LIMIT_RETRIES and not _GONE.search(err.replace(url, "")):
        raise RateLimited(f"login wall or rate limit from {host}; will retry")
    untrusted = netguard.untrusted(ctx.row)
    caption = _public_caption(url, info, untrusted)
    # not with cookies (the useful news is "your session expired"), and never over a reel that is
    # already saved: reprocessing must not replace its transcript with the caption
    if caption and not cookies and not _saved(ctx.row):
        return Extracted(
            (info or {}).get("title"), (info or {}).get("uploader"), url, "video", caption,
            metadata={"partial": "caption only: the video could not be fetched",
                      "dates": _upload_dates(info or {})},
        )
    raise _login_clarification(url, err, info, untrusted, cookies)


def _login_clarification(
    url: str, err: str, info: dict | None, untrusted: bool = False, cookies: str | None = None
) -> NeedsClarificationError:
    caption = _public_caption(url, info, untrusted)
    where = url.split("/")[2] if "//" in url else url
    msg = f"login or rate limit from {where}; paste the transcript or text"
    if cookies:
        msg += (f". Fetched with your browser session ({cookies}), which may have expired: log in "
                f"again in that browser profile. yt-dlp said: {err.replace(url, '<url>')[:200]}")
    if caption:
        msg += f". Caption found: {caption[:300]}"
    return NeedsClarificationError(msg, pasteable=True)


def _ff(cfg):
    """ffmpeg runner for the visual funnel (raw video output stays bytes)."""
    def run(args: list[str], timeout: float):
        try:
            return procs.run([cfg.ffmpeg_binary, "-y", *args], timeout=timeout, keep=_KEEP,
                             text="rawvideo" not in args)
        except FileNotFoundError:
            raise NeedsClarificationError(
                f"ffmpeg not found ({cfg.ffmpeg_binary}); install it or set its path in config") from None
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"ffmpeg timed out after {timeout}s") from None
    return run


def _describe_frames(vision, frames: list[Path]) -> str:
    """One vision reading of the kept frames; empty when the model gave nothing."""
    return (memo.describe(vision, frames, "Describe what is shown in these video frames, including any "
                          "visible text.", max_tokens=1000) or "").strip()


def _add_visual(ctx, video: Path, tmp: Path, timed: list[TimedText], duration: float | None = None):
    """Optional step, never loses `timed`: on-screen text the speech lacks (OCR sections located
    `t=<s>;ocr`) and, with a vision backend and a short transcript, one description of the kept frames
    as its own `t=0;vision` section, apart from speech. Returns (timed, sections, error_or_None)."""
    ocr, vision = ctx.registry.first("ocr"), ctx.registry.first("describe")
    describe = vision is not None and sum(len(t.text) for t in timed) < SHORT_TRANSCRIPT
    if ocr is None and not describe:
        return timed, [], None
    try:
        found = visual.find(_ff(ctx.cfg), ocr, video, Path(tmp) / "frames", duration,
                            " ".join(t.text for t in timed))
    except Exception as e:  # pylint: disable=broad-exception-caught  # frames are best effort
        return timed, [], f"{type(e).__name__}: {getattr(e, 'reason', e)}"
    if not describe or not found.frames:
        return timed, found.sections, None
    frames = [f for _, f in found.frames[:MAX_FRAMES]]
    try:
        desc = _describe_frames(vision, frames)
        return timed, [*found.sections, ("t=0;vision", desc)] if desc else found.sections, None
    except Exception as e:  # pylint: disable=broad-exception-caught  # the description is optional
        return timed, found.sections, f"{type(e).__name__}: {getattr(e, 'reason', e)}"


def _stills(ctx, video: Path, tmp: Path, timed: list[TimedText], duration: float | None):
    """The pictures worth keeping from the video (see `stills.py`); returns (stills, error_or_None).
    Best effort: a failure here never loses the transcript."""
    try:
        return stills_mod.select(_ff(ctx.cfg), ctx.registry.first("ocr"), video, Path(tmp) / "stills",
                                 duration, timed), None
    except Exception as e:  # pylint: disable=broad-exception-caught  # stills are optional
        return [], f"stills: {type(e).__name__}: {getattr(e, 'reason', e)}"


def _wav16(cfg, src: Path, tmp: Path) -> Path:
    wav = Path(tmp) / "audio16k.wav"
    _ffmpeg(cfg, ["-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(wav)])
    return wav


def _transcribe(ctx, src: Path, tmp: Path) -> list[TimedText]:
    """Spoken segments only: a segment that is nothing but a sound marker is dropped."""
    timed = ctx.registry.first("transcribe").transcribe(_wav16(ctx.cfg, src, tmp), None)
    return [t for t in timed if _NON_SPEECH.sub("", t.text)]


@register("video", "audio")
def extract(ctx: ExtractCtx) -> Extracted:
    """URL via yt-dlp, or a local audio/video file via ffmpeg and the transcriber."""
    row, cfg = ctx.row, ctx.cfg
    url = submitted_url(row)
    tmp = Path(tempfile.mkdtemp(prefix="pith-media-"))
    try:
        if url:
            return _from_url(ctx, url, tmp)
        sha = row["blob_sha256"]
        if not sha:
            raise NeedsClarificationError("media item has neither URL nor file")
        path = ctx.blobs.path(sha)
        if path.stat().st_size > cfg.max_fetch_bytes:
            raise NeedsClarificationError(
                f"media file larger than max_fetch_bytes ({cfg.max_fetch_bytes})"
            )
        has_video, has_audio, duration = _streams(cfg, path)
        timed: list[TimedText] = []
        if has_audio:
            if ctx.registry.first("transcribe") is None:
                raise NeedsClarificationError(NO_TRANSCRIBER)
            timed = _transcribe(ctx, path, tmp)
        elif not (has_video and (ctx.registry.first("describe") or ctx.registry.first("ocr"))):
            raise NeedsClarificationError("media has no audio track to transcribe")
        ferr, sections, kept = None, [], []
        if has_video:
            timed, sections, ferr = _add_visual(ctx, path, tmp, timed, duration)
            if cfg.video_stills:
                kept, serr = _stills(ctx, path, tmp, timed, duration)
                ferr = ferr or serr
        return _result(
            row["original_filename"] or "Media file",
            None,
            None,
            "video" if has_video else "audio",
            timed,
            sha,
            ferr,
            sections=sections,
            stills=kept,
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _streams(cfg, path: Path) -> tuple[bool, bool, float | None]:
    # ffmpeg -i prints stream info to stderr and exits 1 without an output file (expected).
    r = _run([cfg.ffmpeg_binary, "-hide_banner", "-i", str(path)], 60, "ffmpeg")
    video = bool(re.search(r"Stream #.*Video:", r.stderr)) and "attached pic" not in r.stderr
    audio = bool(re.search(r"Stream #.*Audio:", r.stderr))
    if not (video or audio):
        raise NeedsClarificationError("file has no audio or video stream ffmpeg can read")
    m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr)
    return video, audio, (int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else None)


# pylint: disable-next=too-many-arguments,too-many-positional-arguments  # Extracted fields
def _upload_dates(info: dict) -> dict | None:
    """Published and modified dates yt-dlp reports for the video, None for each it does not know."""
    return dates.pack(dates.make(info.get("upload_date"), "yt-dlp:upload_date")
                      or dates.make(info.get("release_date"), "yt-dlp:release_date"),
                      dates.make(info.get("modified_date"), "yt-dlp:modified_date"))


def _result(title, author, url, ctype, timed, sha=None, frames_error=None,
            description=None, sections=None, upload=None, stills=None) -> Extracted:
    timed = [t for t in timed if t.text.strip()]
    if not timed and not sections:
        raise NeedsClarificationError("no speech or text could be extracted from the media")
    meta = {"frames_error": frames_error} if frames_error else {}
    if description:
        meta["description"] = description
    if upload:
        meta["dates"] = upload
    return Extracted(
        title,
        author,
        url,
        ctype,
        " ".join([*(t.text for t in timed), *(body for _, body in sections or [])]),
        timed=timed,
        sections=sections or None,
        original_sha=sha,
        metadata=meta,
        stills=stills or [],
    )


def _from_url(ctx: ExtractCtx, url: str, tmp: Path) -> Extracted:
    if ctx.cfg.public_only_fetch:
        # yt-dlp resolves, redirects and honours proxies on its own, so the pinning guarantee
        # cannot hold for it
        raise NeedsClarificationError(
            "video links are not fetched when public-only fetching is on; paste the text instead")
    if netguard.untrusted(ctx.row):
        # yt-dlp follows its own redirects outside the guard (a documented limitation): only hand
        # it a URL whose host resolves to public addresses.
        netguard.check_url(url, allow_private=False)
    host = (urlparse(url).hostname or "").removeprefix("www.")
    cookie_host = next((d for d in ctx.cfg.cookie_domains if host == d or host.endswith("." + d)),
                       None)
    cookies = ctx.cfg.cookies_from_browser if cookie_host else None
    yt = YtDlp(ctx.cfg.yt_dlp_binary, ctx.cfg.max_fetch_bytes, cookies)
    if cookies:
        _throttle(cookie_host, ctx.cfg.cookie_gap_seconds)
    social = any(host == h or host.endswith("." + h) for h in _SOCIAL)
    info: dict = {}
    try:
        info, subs = yt.info_and_subs(url, tmp)
        timed = parse_vtt(subs.read_text("utf-8", "replace")) if subs else []
        if not timed:
            if ctx.registry.first("transcribe") is None:
                raise NeedsClarificationError(NO_TRANSCRIBER)
            audio = yt.download_audio(url, tmp)
            timed = _transcribe(ctx, audio, tmp)
        ferr, sections, kept, length = None, [], [], info.get("duration")
        describe = ctx.registry.first("describe") and sum(len(t.text) for t in timed) < SHORT_TRANSCRIPT
        screen = ctx.registry.first("ocr") is not None and (length is None or length <= MAX_VISUAL_SECONDS)
        want = ctx.cfg.video_stills and (length is None or length <= MAX_STILLS_SECONDS)
        if describe or screen or want:
            try:
                video = yt.download_video(url, tmp)
                length = length or _streams(ctx.cfg, video)[2]  # reels report no duration; the file knows
                timed, sections, ferr = _add_visual(ctx, video, tmp, timed, length)
                if want and length is not None and length <= MAX_STILLS_SECONDS:
                    kept, serr = _stills(ctx, video, tmp, timed, length)
                    ferr = ferr or serr
            except (
                MediaToolError,
                RuntimeError,
            ) as e:  # download failure/timeout: frames are optional
                ferr = f"{type(e).__name__}: {e}"
    except MediaToolError as e:
        if social:  # reels: retry, then keep the public caption
            return _unreachable(ctx, url, str(e), info, cookies)
        if _LOGIN.search(str(e).replace(url, "")):  # yt-dlp may echo the URL
            raise _login_clarification(url, str(e), info, netguard.untrusted(ctx.row),
                                       cookies) from e
        raise RuntimeError(f"yt-dlp: {e}") from e
    ctype = "audio" if info.get("vcodec") == "none" else "video"
    cited = info.get("webpage_url") or url  # what yt-dlp says served it, else as submitted
    caption = (info.get("description") or "").strip()
    if caption and not any(_NON_SPEECH.sub("", t.text) for t in timed):  # music-only reel: the caption is all there is
        return Extracted(info.get("title"), info.get("uploader"), cited, ctype, caption,
                         metadata={"partial": "caption only: no speech in the audio",
                                   "dates": _upload_dates(info)}, stills=kept)
    return _result(info.get("title"), info.get("uploader"), cited, ctype, timed, frames_error=ferr,
                   description=info.get("description"), sections=sections, upload=_upload_dates(info),
                   stills=kept)
