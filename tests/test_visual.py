"""The deterministic visual funnel: new pictures, OCR novelty, caps, and locators for the sections."""
import subprocess

import pytest

from pith import procs
from pith.pipeline import runner
from pith.pipeline.extractors import media, visual
from pith.pipeline.extractors.base import ExtractCtx
from pith.providers.ports import TimedText
from test_media import Reg, Transcriber, Vision, env, needs_ffmpeg  # noqa: F401  # pylint: disable=unused-import


def ff(args, timeout):
    return procs.run(["ffmpeg", "-y", *args], timeout=timeout, keep=("PATH",), text="rawvideo" not in args)


class Ocr:
    """Reads the text assigned to a frame by its order; fails for the frame numbers in `broken`."""

    def __init__(self, texts, broken=()):
        self.texts, self.broken, self.seen = list(texts), set(broken), 0

    def read(self, image):
        i, self.seen = self.seen, self.seen + 1
        if i in self.broken:
            raise RuntimeError("unreadable")
        return self.texts[min(i, len(self.texts) - 1)]


def two_scene_video(tmp_path, seconds=4, audio=False):
    """Black for `seconds`, then white; a silent audio track when `audio`."""
    out = tmp_path / ("two_a.mp4" if audio else "two.mp4")
    tone = ["-f", "lavfi", "-i", f"anullsrc=r=16000:cl=mono:d={2 * seconds}"] if audio else []
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", f"color=c=black:s=128x96:d={seconds}:r=5",
                    "-f", "lavfi", "-i", f"color=c=white:s=128x96:d={seconds}:r=5", *tone,
                    "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]",
                    *(["-map", "2:a"] if audio else []), "-pix_fmt", "yuv420p", str(out)], check=True)
    return out


@needs_ffmpeg
def test_a_new_picture_is_a_candidate_and_an_unchanged_one_is_not(tmp_path):
    found = visual.candidates(ff, two_scene_video(tmp_path), tmp_path / "f", 8.0)
    assert [t for t, _ in found] == [0.0, 4.0]
    assert all(p.exists() for _, p in found)


@needs_ffmpeg
def test_candidates_are_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(visual, "MAX_FRAMES", 1)
    assert len(visual.candidates(ff, two_scene_video(tmp_path), tmp_path / "f", 8.0)) == 1


def test_text_the_speech_already_says_is_not_repeated():
    spoken = visual._words("we will talk about the revenue growth this quarter")  # pylint: disable=protected-access
    assert visual.novel_text("revenue growth this quarter", spoken) == ""
    assert visual.novel_text("revenue grew 42 percent", spoken) == "revenue grew 42 percent"
    assert visual.novel_text("ok", spoken) == ""


@needs_ffmpeg
def test_ocr_sections_are_located_by_second_and_skip_repeats_and_failures(tmp_path):
    video = two_scene_video(tmp_path)
    ocr = Ocr(["kubernetes restart policy always", "kubernetes restart policy always"])
    got = visual.find(ff, ocr, video, tmp_path / "f", 8.0, "spoken words only")
    assert got.sections == [("t=0;ocr", "kubernetes restart policy always")]
    assert got.ocr_calls == 2
    skip = visual.find(ff, Ocr(["unreadable", "install with pip install pith"], broken={0}), video,
                       tmp_path / "g", 8.0, "")
    assert [loc for loc, _ in skip.sections] == ["t=4;ocr"]


def test_noisy_copies_and_a_spent_budget_are_skipped(tmp_path):
    frames = [(float(i), tmp_path / f"{i}.jpg") for i in range(4)]
    ocr = Ocr(["Grundlagen des Editierens Beobachtungsliste wikipedia", "Grundlagen des Edltierens Beobachtungsliste wlkipedia",
               "totally different content about databases and indexes", "more new words about caching layers here"])
    got, _ = visual.ocr_sections(ocr, frames, "")
    assert [loc for loc, _ in got] == ["t=0;ocr", "t=2;ocr", "t=3;ocr"]
    ticks = iter([0, 0, 100, 100, 100])
    late, calls = visual.ocr_sections(Ocr(["alpha bravo charlie delta"] * 4), frames, "", clock=lambda: next(ticks))
    assert calls == 1 and len(late) == 1


@needs_ffmpeg
def test_ocr_reads_are_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(visual, "MAX_OCR", 1)
    ocr = Ocr(["alpha bravo charlie delta echo"])
    got = visual.find(ff, ocr, two_scene_video(tmp_path), tmp_path / "f", 8.0, "")
    assert ocr.seen == 1 and got.ocr_calls == 1


def ctx_for(env, tmp_path, video, **reg):  # noqa: F811  # pylint: disable=redefined-outer-name
    from pith.store.blobs import BlobStore  # pylint: disable=import-outside-toplevel
    blobs = BlobStore(tmp_path / "blobs")
    row = {"canonical_url": None, "blob_sha256": blobs.put_file(video), "original_filename": video.name,
           "payload_text": None}
    return ExtractCtx(row, blobs, Reg(**reg), env.cfg)


def test_pieces_of_pages_documents_and_plain_text_are_unchanged():
    from pith.pipeline.chunk import chunk_text, chunk_timed
    from pith.pipeline.extractors.base import Extracted
    sections = [("page 1", "first page words"), ("page 2", "second page words")]
    pdf = Extracted("t", None, None, "pdf", "x", sections=sections)
    assert runner._pieces(pdf) == [("first page words", "page 1"), ("second page words", "page 2")]  # pylint: disable=protected-access
    web = Extracted("t", None, None, "web", "plain body text")
    assert runner._pieces(web) == chunk_text("plain body text")  # pylint: disable=protected-access
    timed = [TimedText(0.0, 2.0, "spoken line")]
    audio = Extracted("t", None, None, "audio", "spoken line", timed=timed)
    assert runner._pieces(audio) == chunk_timed(timed)  # pylint: disable=protected-access


@needs_ffmpeg
def test_screen_text_reaches_the_pieces_beside_the_transcript(env, tmp_path):  # noqa: F811  # pylint: disable=redefined-outer-name
    t = Transcriber([TimedText(0.0, 4.0, "a long enough spoken line about something else entirely " * 6)])
    ex = media.extract(ctx_for(env, tmp_path, two_scene_video(tmp_path, audio=True),
                               ocr=Ocr(["slide one retention policy"]), transcribe=t))
    assert ex.sections == [("t=0;ocr", "slide one retention policy")]
    pieces = runner._pieces(ex)  # pylint: disable=protected-access
    assert ("slide one retention policy", "t=0;ocr") in pieces
    assert any(loc.startswith("t=0-") for _, loc in pieces) and "retention policy" in ex.text
    assert not any("not analysed" in m for m in runner._limits(ex, "video"))  # pylint: disable=protected-access


@needs_ffmpeg
def test_silent_video_with_only_ocr_yields_text_and_without_ocr_still_asks(env, tmp_path):  # noqa: F811  # pylint: disable=redefined-outer-name
    video = two_scene_video(tmp_path)
    ex = media.extract(ctx_for(env, tmp_path, video, ocr=Ocr(["quarterly revenue grew 42 percent"])))
    assert ex.sections and not ex.timed
    with pytest.raises(Exception, match="no audio track"):
        media.extract(ctx_for(env, tmp_path, video))


@needs_ffmpeg
def test_ocr_and_vision_together_keep_both_kinds_apart(env, tmp_path):  # noqa: F811  # pylint: disable=redefined-outer-name
    v = Vision()
    ex = media.extract(ctx_for(env, tmp_path, two_scene_video(tmp_path),
                               ocr=Ocr(["gradient descent update rule"]), describe=v))
    assert any(loc == "t=0;vision" for loc, _ in ex.sections) and not any("[visual]" in t.text for t in ex.timed) and v.calls


@needs_ffmpeg
def test_ocr_failure_costs_nothing_but_the_sections(env, tmp_path):  # noqa: F811  # pylint: disable=redefined-outer-name
    ex = media.extract(ctx_for(env, tmp_path, two_scene_video(tmp_path, audio=True), ocr=Ocr([""], broken={0, 1}),
                               transcribe=Transcriber()))
    assert ex.timed and not ex.sections
