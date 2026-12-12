import dataclasses
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from pith.config import load_config
from pith.pipeline import runner
from pith.pipeline.extractors import media, web
from pith.pipeline.extractors.base import ExtractCtx, NeedsClarificationError
from pith.pipeline.extractors.vtt import parse_vtt
from pith.providers.ports import ProviderError, TimedText
from pith.worker import Failed, NeedsClarification, Processed

FIX = Path(__file__).parent / "fixtures"
FAKE = str(Path(__file__).parent / "stubs" / "fake_ytdlp.py")
HAVE_FFMPEG = shutil.which("ffmpeg") is not None
needs_ffmpeg = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg not installed")


class Reg:
    def __init__(self, **tasks):
        self.tasks = tasks

    def first(self, task):
        return self.tasks.get(task)


class Transcriber:
    def __init__(self, items=None):
        self.calls, self.items = [], items or [TimedText(0.0, 4.5, "spoken words here"), TimedText(4.5, 9.0, "more talk")]

    def transcribe(self, path, language=None):
        self.calls.append(Path(path))
        assert Path(path).exists()
        return self.items


class Vision:
    def __init__(self):
        self.calls = []

    def describe(self, images, prompt, **_):
        self.calls.append(list(images))
        return "a test pattern"


@pytest.fixture
def env(tmp_path, monkeypatch):
    log = tmp_path / "ytdlp.log"
    monkeypatch.setenv("FAKE_YTDLP_LOG", str(log))
    monkeypatch.delenv("FAKE_YTDLP_MODE", raising=False)
    cfg = load_config(env={"PITH_HOME": str(tmp_path / "home"), "PITH_YT_DLP": FAKE})
    dirs = []
    real = tempfile.mkdtemp
    monkeypatch.setattr(tempfile, "mkdtemp", lambda *a, **k: dirs.append(real(*a, **k)) or dirs[-1])

    def calls():
        return [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []
    return SimpleNamespace(cfg=cfg, dirs=dirs, calls=calls)


def url_ctx(env, url="https://www.youtube.com/watch?v=vid123", **reg):
    row = {"canonical_url": url, "blob_sha256": None, "original_filename": None, "payload_text": url}
    return ExtractCtx(row, None, Reg(**reg), env.cfg)


def test_parse_vtt_dedupes_rolling_captions_and_timestamps():
    got = parse_vtt((FIX / "sample.en.vtt").read_text())
    assert [(t.start, t.end, t.text) for t in got] == [
        (0.0, 2.0, "hello and welcome to the channel"),
        (2.01, 4.0, "today we talk about search & ranking"),
        (4.01, 6.0, "and embedding models"),
    ]
    assert parse_vtt("") == [] and parse_vtt("WEBVTT\n\n") == []
    assert parse_vtt("WEBVTT\n\n01:02.500 --> 01:04,000\nshort form\n")[0].start == 62.5


def test_media_uses_captions_without_downloading(env):
    env.cfg = dataclasses.replace(env.cfg, video_stills=False)  # stills need the video; nothing else here does
    ex = media.extract(url_ctx(env))
    assert ex.content_type == "video" and ex.title == "Search and ranking 101" and ex.author == "Some Channel"
    assert [t.text for t in ex.timed][0] == "hello and welcome to the channel" and "ranking" in ex.text
    assert all("-x" not in c and "-f" not in c for c in env.calls())
    assert all(c[-2] == "--" for c in env.calls())  # URL only after --
    assert env.dirs and not any(Path(d).exists() for d in env.dirs)


@needs_ffmpeg
def test_media_falls_back_to_transcriber(env, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "nocaptions")
    tr = Transcriber()
    ex = media.extract(url_ctx(env, transcribe=tr))
    assert [t.text for t in ex.timed] == ["spoken words here", "more talk"]
    assert any("-x" in c for c in env.calls())
    assert tr.calls and not any(Path(d).exists() for d in env.dirs)
    from pith.pipeline.chunk import chunk_timed
    assert chunk_timed(ex.timed)[0][1] == "t=0-9"


def test_media_no_captions_no_transcriber_needs_clarification(env, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "nocaptions")
    with pytest.raises(NeedsClarificationError, match="no captions and no transcription backend"):
        media.extract(url_ctx(env))
    assert not any("-x" in c for c in env.calls())  # nothing downloaded just to fail
    assert not any(Path(d).exists() for d in env.dirs)


@needs_ffmpeg
@pytest.mark.parametrize("exc", [RuntimeError("boom"), KeyboardInterrupt()])
def test_media_tempdir_removed_on_error(env, monkeypatch, exc):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "nocaptions")

    class Bad:
        def transcribe(self, path, language=None):
            raise exc
    with pytest.raises(type(exc)):
        media.extract(url_ctx(env, transcribe=Bad()))
    assert env.dirs and not any(Path(d).exists() for d in env.dirs)


@pytest.mark.parametrize("url", ["https://www.instagram.com/reel/abc/", "https://www.tiktok.com/@u/video/1"])
def test_login_failure_keeps_the_caption_as_a_partial_note(env, monkeypatch, url):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "login")
    monkeypatch.setattr(web, "fetch", lambda u, **k: web.FetchResult(
        200, "text/html", b'<html><head><meta property="og:description" content="cool reel caption #fun">'
                          b'</head></html>', u))
    out = media.extract(url_ctx(env, url=url))  # no attempts on the row: treated as the last attempt
    assert "cool reel caption" in out.text and "caption only" in out.metadata["partial"]
    assert not any(Path(d).exists() for d in env.dirs)


def test_login_failure_survives_unreachable_page(env, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "login")
    monkeypatch.setattr(web, "fetch", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    with pytest.raises(NeedsClarificationError):
        media.extract(url_ctx(env, url="https://www.instagram.com/reel/abc/"))


def test_other_failure_is_plain_error_and_timeout(env, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "fail")
    with pytest.raises(RuntimeError, match="404"):
        media.extract(url_ctx(env))
    monkeypatch.setenv("FAKE_YTDLP_MODE", "hang")
    monkeypatch.setattr(media, "INFO_TIMEOUT", 0.5)
    with pytest.raises(RuntimeError, match="timed out"):
        media.extract(url_ctx(env))
    assert not any(Path(d).exists() for d in env.dirs)


def test_missing_binary_needs_clarification(env):
    env.cfg.yt_dlp_binary = "/nonexistent/yt-dlp"
    with pytest.raises(NeedsClarificationError, match="yt-dlp"):
        media.extract(url_ctx(env))


def test_runner_end_to_end_url_captions(env, svc, monkeypatch):
    svc.cfg.yt_dlp_binary = FAKE
    iid = svc.inbox.submit(adapter="t", text="https://www.youtube.com/watch?v=vid123").id
    assert isinstance(runner.process(svc, iid), Processed)
    assert svc.inbox.get(iid)["content_type"] == "video"
    assert [r["locator"] for r in svc.conn.execute("SELECT locator FROM segments")] == ["description", "t=0-6"]


# ---- local files (real ffmpeg) ----
def make_media(tmp_path, kind):
    out = tmp_path / ("clip.wav" if kind == "wav" else f"{kind}.mp4")
    args = {"wav": ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "1"],
            "mp4": ["-f", "lavfi", "-i", "testsrc=size=64x48:rate=5", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
                    "-t", "7", "-pix_fmt", "yuv420p"],
            "silent": ["-f", "lavfi", "-i", "testsrc=size=64x48:rate=5", "-t", "7", "-pix_fmt", "yuv420p"]}[kind]
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args, str(out)], check=True)
    return out


def file_ctx(env, tmp_path, path, **reg):
    from pith.store.blobs import BlobStore
    blobs = BlobStore(tmp_path / "blobs")
    sha = blobs.put_file(path)
    row = {"canonical_url": None, "blob_sha256": sha, "original_filename": path.name, "payload_text": None}
    return ExtractCtx(row, blobs, Reg(**reg), env.cfg)


@needs_ffmpeg
def test_local_wav_is_converted_to_16k_mono_for_transcriber(env, tmp_path):
    seen = {}

    class Probe(Transcriber):
        def transcribe(self, path, language=None):
            seen["info"] = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "stream=sample_rate,channels", "-of", "csv=p=0", str(path)],
                capture_output=True, text=True).stdout.strip() if shutil.which("ffprobe") else "16000,1"
            return super().transcribe(path, language)
    ex = media.extract(file_ctx(env, tmp_path, make_media(tmp_path, "wav"), transcribe=Probe()))
    assert seen["info"] == "16000,1" and ex.content_type == "audio" and ex.timed
    assert not any(Path(d).exists() for d in env.dirs)


@needs_ffmpeg
def test_local_file_without_transcriber_needs_clarification(env, tmp_path):
    with pytest.raises(NeedsClarificationError, match="no transcription backend"):
        media.extract(file_ctx(env, tmp_path, make_media(tmp_path, "wav")))


@needs_ffmpeg
def test_frames_only_with_vision_and_short_transcript(env, tmp_path):
    mp4 = make_media(tmp_path, "mp4")
    v = Vision()
    ex = media.extract(file_ctx(env, tmp_path, mp4, transcribe=Transcriber(), describe=v))
    assert len(v.calls) == 1 and 2 <= len(v.calls[0]) <= 3  # 7s at fps=1/3 -> frames at 0,3,6
    assert any("a test pattern" in b for _, b in ex.sections) and ex.content_type == "video"
    # long transcript: no frames
    v2 = Vision()
    long = Transcriber([TimedText(0, 5, "x" * 250)])
    media.extract(file_ctx(env, tmp_path, mp4, transcribe=long, describe=v2))
    assert v2.calls == []
    # no vision backend: no frames, still fine
    media.extract(file_ctx(env, tmp_path, mp4, transcribe=Transcriber()))
    assert not any(Path(d).exists() for d in env.dirs)


@needs_ffmpeg
def test_local_audio_with_only_non_speech_markers_needs_clarification(env, tmp_path):  # pylint: disable=redefined-outer-name
    """A file that is only sound markers asks for text; markers are dropped beside real speech."""
    markers = Transcriber([TimedText(0.0, 5.0, "[BLANK_AUDIO]"),
                           TimedText(5.0, 7.0, "(phone ringing)")])
    with pytest.raises(NeedsClarificationError, match="no speech"):
        media.extract(file_ctx(env, tmp_path, make_media(tmp_path, "wav"), transcribe=markers))
    markers.items.append(TimedText(7.0, 9.0, "hello (laughs) there"))
    ex = media.extract(file_ctx(env, tmp_path, make_media(tmp_path, "wav"), transcribe=markers))
    assert ex.text == "hello (laughs) there"


@needs_ffmpeg
def test_silent_video_uses_frames_without_transcriber_or_needs_clarification(env, tmp_path):
    mp4 = make_media(tmp_path, "silent")
    v = Vision()
    ex = media.extract(file_ctx(env, tmp_path, mp4, describe=v))
    assert v.calls and "a test pattern" in ex.text
    with pytest.raises(NeedsClarificationError, match="no audio track"):
        media.extract(file_ctx(env, tmp_path, mp4))


@needs_ffmpeg
def test_url_video_download_for_frames(env, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "nocaptions")
    monkeypatch.setenv("FAKE_YTDLP_VIDEO", str(make_media(tmp_path, "mp4")))
    v = Vision()
    ex = media.extract(url_ctx(env, transcribe=Transcriber(), describe=v))
    assert v.calls and any("a test pattern" in b for _, b in ex.sections)
    assert not any(Path(d).exists() for d in env.dirs)


def test_ffmpeg_missing_needs_clarification(env, tmp_path):
    p = tmp_path / "a.wav"
    p.write_bytes(b"RIFFxxxxWAVE")
    env.cfg.ffmpeg_binary = "/nonexistent/ffmpeg"
    with pytest.raises(NeedsClarificationError, match="ffmpeg"):
        media.extract(file_ctx(env, tmp_path, p, transcribe=Transcriber()))


# ---- fix round 1 ----
class FlakyVision(Vision):
    def describe(self, images, prompt, **_):
        raise ProviderError("vision down")


@needs_ffmpeg
def test_flaky_vision_keeps_captions_and_records_error(env, svc, monkeypatch):
    ex = media.extract(url_ctx(env, describe=FlakyVision()))  # short captions + vision configured
    assert "ranking" in ex.text and ex.timed
    # no video downloaded by fake in captions mode -> still contained
    assert "frames_error" in ex.metadata
    assert not any(Path(d).exists() for d in env.dirs)


@needs_ffmpeg
def test_local_vision_failure_keeps_transcript(env, tmp_path):
    ex = media.extract(file_ctx(env, tmp_path, make_media(tmp_path, "mp4"), transcribe=Transcriber(),
                                describe=FlakyVision()))
    assert ex.text.startswith("spoken words") and "ProviderError" in ex.metadata["frames_error"]
    assert not any(Path(d).exists() for d in env.dirs)


@needs_ffmpeg
def test_ffmpeg_frame_failure_contained(env, tmp_path, monkeypatch):
    monkeypatch.setattr(media.visual, "find", lambda *a: (_ for _ in ()).throw(RuntimeError("ffmpeg failed: x")))
    ex = media.extract(file_ctx(env, tmp_path, make_media(tmp_path, "mp4"), transcribe=Transcriber(),
                                describe=Vision()))
    assert ex.timed and "ffmpeg failed" in ex.metadata["frames_error"]


@needs_ffmpeg
def test_visual_reading_is_its_own_vision_section_apart_from_speech(env, tmp_path):
    from pith.pipeline.chunk import chunk_timed
    ex = media.extract(file_ctx(env, tmp_path, make_media(tmp_path, "silent"), describe=Vision()))
    assert not ex.timed and ex.sections == [("t=0;vision", "a test pattern")]
    assert runner._pieces(ex) == [("a test pattern", "t=0;vision")]  # pylint: disable=protected-access
    ex2 = media.extract(file_ctx(env, tmp_path, make_media(tmp_path, "mp4"), transcribe=Transcriber(), describe=Vision()))
    assert {t.text for t in ex2.timed} == {"spoken words here", "more talk"}
    assert ("t=0;vision", "a test pattern") in ex2.sections
    assert chunk_timed(ex2.timed)[0][1] == "t=0-9"


@needs_ffmpeg
def test_subtitle_fetch_failure_falls_back_to_transcription(env, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "subfail")
    ex = media.extract(url_ctx(env, transcribe=Transcriber()))
    assert ex.timed[0].text == "spoken words here" and ex.title == "Search and ranking 101"
    monkeypatch.setattr(media, "_caption_from_page", lambda u: None)
    with pytest.raises(NeedsClarificationError, match="no transcription"):
        media.extract(url_ctx(env))


def test_social_host_match_is_exact(env, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "fail")
    with pytest.raises(RuntimeError):  # 404 on a lookalike host is a plain error, not a login clarification
        media.extract(url_ctx(env, url="https://notinstagram.com/reel/abc"))


def test_empty_dump_json_clean_error(env, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "emptyjson")
    with pytest.raises(RuntimeError, match="no metadata"):
        media.extract(url_ctx(env))


@needs_ffmpeg
def test_max_filesize_flag_and_local_size_cap(env, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "nocaptions")
    media.extract(url_ctx(env, transcribe=Transcriber()))
    dl = [c for c in env.calls() if "-x" in c][0]
    assert dl[dl.index("--max-filesize") + 1] == str(env.cfg.max_fetch_bytes)
    p = tmp_path / "a.wav"
    p.write_bytes(b"RIFFxxxxWAVE" * 10)
    env.cfg.max_fetch_bytes = 5
    with pytest.raises(NeedsClarificationError, match="max_fetch_bytes"):
        media.extract(file_ctx(env, tmp_path, p, transcribe=Transcriber()))


def test_dash_url_is_after_double_dash(env):
    media.extract(url_ctx(env, url="--exec=touch /tmp/pwned"))
    assert env.calls() and all(c[-2:] == ["--", "--exec=touch /tmp/pwned"] for c in env.calls())


def test_vtt_hours_and_empty_cue():
    got = parse_vtt("WEBVTT\n\n01:02:03.500 --> 01:02:05.000\nhour cue\n\n"
                    "01:02:05.000 --> 01:02:06.000\n\n01:02:06.000 --> 01:02:07.000\n<c></c>\n")
    assert [(t.start, t.end, t.text) for t in got] == [(3723.5, 3725.0, "hour cue")]


def test_login_clarification_is_pasteable_because_it_invites_pasting():
    e = media._login_clarification("https://www.instagram.com/reel/x/", "login", {"title": "t"})
    assert "paste" in e.reason and e.pasteable is True


def _info(tmp_path, **extra):
    p = tmp_path / "info.json"
    p.write_text(json.dumps({"id": "v2", "title": "Новости", "uploader": "Канал", "duration": 6, **extra}))
    return str(p)


def test_caption_langs_prefer_the_videos_own_language_over_translated_english():
    from pith.pipeline.extractors.media import YtDlp
    langs = YtDlp.caption_langs
    assert langs({}) == ["en.*,en"] and langs({"language": "en-US"}) == ["en.*,en"]
    # real yt-dlp keys: uploaded tracks carry a hash suffix, auto-captions have `<lang>-orig`
    assert langs({"language": "de-DE", "subtitles": {"de-DE-A98L2PYZtXg": []}}) == ["de.*,de", "en.*,en"]
    assert langs({"language": "ru", "automatic_captions": {"ru-orig": [], "en": []}}) == ["ru-orig", "en.*,en"]


def test_non_english_video_uses_its_own_captions_and_never_asks_for_all(env, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_YTDLP_INFO", _info(tmp_path, language="ru", automatic_captions={"ru-orig": [], "en": []}))
    ex = media.extract(url_ctx(env))
    sub_calls = [c for c in env.calls() if "--sub-langs" in c]
    assert sub_calls[0][sub_calls[0].index("--sub-langs") + 1] == "ru-orig" and len(sub_calls) == 1
    assert ex.timed and not any("all" in c for c in sub_calls)


def test_falls_back_to_english_when_the_original_language_has_no_captions(env, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_YTDLP_INFO", _info(tmp_path, language="ru"))
    monkeypatch.setenv("FAKE_YTDLP_SUBS", "en")
    ex = media.extract(url_ctx(env))
    asked = [c[c.index("--sub-langs") + 1] for c in env.calls() if "--sub-langs" in c]
    assert asked == ["ru.*,ru", "en.*,en"] and ex.timed


REEL = "https://www.instagram.com/reel/abc/"
OG_PAGE = (b'<html><head><meta property="og:description" content="cool reel caption #fun">'
           b'</head></html>')


def _page(monkeypatch, body=OG_PAGE):
    monkeypatch.setattr(web, "fetch", lambda u, **k: web.FetchResult(200, "text/html", body, u))


def _at(env, attempts):
    ctx = url_ctx(env, url=REEL)
    ctx.row["attempts"] = attempts
    return ctx


def test_rate_limited_early_attempt_raises_retryable(env, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "login")
    _page(monkeypatch)
    with pytest.raises(RuntimeError, match="will retry") as e:
        media.extract(_at(env, 1))
    assert not isinstance(e.value, NeedsClarificationError)


def test_rate_limited_last_attempt_with_caption_returns_caption_only_note(env, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "login")
    _page(monkeypatch)
    out = media.extract(_at(env, media.RATE_LIMIT_RETRIES + 1))
    assert out.content_type == "video" and "cool reel caption" in out.text
    assert "video could not be fetched" in out.metadata["partial"]


def test_rate_limited_last_attempt_without_caption_asks_for_paste(env, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "login")
    monkeypatch.setattr(web, "fetch", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
    with pytest.raises(NeedsClarificationError) as e:
        media.extract(_at(env, media.RATE_LIMIT_RETRIES + 1))
    assert e.value.pasteable


def test_not_available_skips_retries(env, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "gone")
    _page(monkeypatch)
    out = media.extract(_at(env, 1))  # first attempt, but the reel is gone: no point retrying
    assert "cool reel caption" in out.text and "video could not be fetched" in out.metadata["partial"]


def test_partial_extraction_is_stated_in_the_note_limits():
    from pith.pipeline import runner
    from pith.pipeline.extractors.base import Extracted
    ex = Extracted(None, None, REEL, "video", "cool reel caption",
                   metadata={"partial": "caption only: the video could not be fetched"})
    assert runner._limits(ex, "video") == ["caption only: the video could not be fetched"]


def test_music_only_reel_keeps_its_caption(env, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "nocaptions")
    out = media.extract(url_ctx(env, transcribe=Transcriber(items=[TimedText(0.0, 1.0, "  ")])))  # no speech found
    assert out.text == "A talk about search." and out.content_type == "video"
    assert "no speech" in out.metadata["partial"]


def test_no_speech_and_no_caption_still_asks(env, monkeypatch, tmp_path):
    import json
    info = tmp_path / "info.json"
    info.write_text(json.dumps({"id": "v", "title": "", "uploader": "u", "description": "", "vcodec": "avc1"}))
    monkeypatch.setenv("FAKE_YTDLP_MODE", "nocaptions")
    monkeypatch.setenv("FAKE_YTDLP_INFO", str(info))
    with pytest.raises(NeedsClarificationError):
        media.extract(url_ctx(env, transcribe=Transcriber(items=[TimedText(0.0, 1.0, "  ")])))


def test_final_attempt_never_replaces_an_already_saved_reel_with_its_caption(env, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "login")
    _page(monkeypatch)
    ctx = _at(env, media.RATE_LIMIT_RETRIES + 1)
    ctx.row["source_id"] = "already-saved"
    with pytest.raises(NeedsClarificationError):
        media.extract(ctx)


def test_login_wall_on_a_non_social_host_is_a_clarification_not_a_junk_note(env, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "login")
    monkeypatch.setattr(web, "fetch", lambda u, **k: web.FetchResult(
        200, "text/html", b'<meta name="description" content="Enjoy the videos and music you love">', u))
    ctx = url_ctx(env)  # youtube
    ctx.row["attempts"] = 1
    with pytest.raises(NeedsClarificationError):
        media.extract(ctx)  # not RuntimeError: nothing to retry, and no boilerplate note


@pytest.mark.parametrize("text", ["[BLANK_AUDIO]", "♪ ♪", "[Music]", "(upbeat music)"])
def test_non_speech_marker_output_counts_as_no_speech(env, monkeypatch, text):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "nocaptions")
    out = media.extract(url_ctx(env, transcribe=Transcriber(items=[TimedText(0.0, 5.0, text)])))
    assert out.text == "A talk about search." and "no speech" in out.metadata["partial"]


def test_pasted_transcript_beats_a_retry_on_a_rate_limited_reel(svc, env, monkeypatch):
    from pith.pipeline import runner
    monkeypatch.setenv("FAKE_YTDLP_MODE", "login")
    svc.cfg.yt_dlp_binary = FAKE
    iid = svc.inbox.submit(adapter="t", text=REEL).id
    runner._stage(svc.conn, iid, "clarified", 0, "my pasted transcript about pooling")
    ex, _ = runner._extract(svc, svc.inbox.get(iid), "video")
    assert ex.text == "my pasted transcript about pooling"
