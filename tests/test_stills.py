"""The stills selector: step pictures versus a cover picture, captions, and the size of what is kept."""
import subprocess

import dataclasses

from pith.config import load_config

from pith.pipeline.extractors import media, stills
from pith.providers.ports import TimedText
from test_media import Transcriber, env, needs_ffmpeg  # noqa: F401  # pylint: disable=unused-import
from test_visual import Ocr, ctx_for, ff, two_scene_video


def speaker_and_steps(tmp_path, audio=False):
    """A static speaker picture (white) that comes back between three different full-screen steps (2 s each)."""
    out = tmp_path / "steps.mp4"
    src = [f"color=c={c}:s=128x96:d=2:r=10" for c in ("white", "red", "green", "blue")]
    order = [0, 1, 0, 2, 0, 3, 0]
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    for i in order:
        cmd += ["-f", "lavfi", "-i", src[i]]
    if audio:
        cmd += ["-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=14"]
    cmd += ["-filter_complex", "".join(f"[{k}:v]" for k in range(len(order))) + f"concat=n={len(order)}:v=1:a=0[v]",
            "-map", "[v]", *(["-map", f"{len(order)}:a"] if audio else []), "-pix_fmt", "yuv420p", str(out)]
    subprocess.run(cmd, check=True)
    return out


def test_a_candidate_moves_to_the_calmest_sample_of_its_slot():
    a, mid, b = [0.1] * 48, [0.5] * 48, [0.9] * 48
    sigs = [a, mid, b, b, b, mid, a, a]  # slot of 8 samples at 3 candidates: each slot picks a held picture
    assert stills._calm(sigs, 1, 4) == 3
    assert stills._calm(sigs, 5, 7) == 7


def test_a_picture_that_keeps_returning_is_the_backdrop_not_a_step():
    speaker = [0.05] * 48
    colours = [[v] * 48 for v in (0.25, 0.4, 0.55, 0.7, 0.85, 1.0)]
    sigs = [x for c in colours for x in ([speaker] * 4 + [c] * 4)]  # 48 samples: 12 candidates, 6 on the speaker
    kind, picks = stills.choose(sigs, 1.0)
    assert kind == "step" and len(picks) == 6 and [p[0] for p in picks] == sorted(p[0] for p in picks)
    assert all(sigs[int(p[0])] != speaker for p in picks)
    assert stills.choose([speaker] * 4 + [colours[0]] * 4, 1.0)[0] == "cover"  # two pictures are not a how-to
    assert len(stills.choose([speaker] * 6, 1.0)[1]) == 1  # one picture: one still


def test_candidates_follow_the_length_of_the_video_up_to_the_cap():
    def pics(n):
        return [[1.0 if (j - i * 11) % 48 < 5 else 0.0 for j in range(48)] for i in range(n)]  # every sample its own picture
    assert len(stills.choose(pics(8), 1.0)[1]) == 3  # short: at least three
    assert len(stills.choose(pics(20), 1.0)[1]) == 8  # under 45 s: one per 2.5 seconds
    assert 10 <= len(stills.choose(pics(60), 1.0)[1]) <= 12  # 45 s and over: one per 3.5 s, capped
    assert len(stills.choose(pics(80), 2.0)[1]) <= stills.MAX_STILLS


def test_caption_prefers_screen_text_the_speech_does_not_say():
    assert stills.caption("2. System Design Primer\nsubtitle words", "now read the primer") == ("2. System Design Primer", "ocr")
    assert stills.caption("squats today", "squats today") == ("squats today", "speech")  # the speech says it already
    assert stills.caption("a 4s\nJIC |", "hold for thirty seconds") == ("hold for thirty seconds", "speech")
    assert stills.caption("", "") == ("", "")
    heard = "pulse to confirm success. don't just say saved"
    assert stills.caption("Ipulsetoconfrm 6)", heard) == (heard, "speech")  # fused, clipped subtitle of the speech
    assert stills.caption("1) pulse toconfirm 6)", heard) == (heard, "speech")
    assert stills.caption("1) Mobility drills 6)|Stage the focus", "ok") == ("1) Mobility drills", "ocr")  # next column cut off


@needs_ffmpeg
def test_steps_over_a_returning_speaker_become_ordered_step_stills(tmp_path):
    timed = [TimedText(2.0, 4.0, "first the red step"), TimedText(6.0, 8.0, "then green")]
    got = stills.select(ff, None, speaker_and_steps(tmp_path), tmp_path / "w", 14.0, timed)
    assert len(got) >= 3 and {s.kind for s in got} == {"step"}
    assert [s.t for s in got] == sorted(s.t for s in got)
    red = next(s for s in got if 2.0 <= s.t <= 4.0)
    assert red.caption == "first the red step" and red.origin == "speech"
    assert all(s.jpeg[:2] == b"\xff\xd8" and len(s.jpeg) <= stills.JPEG_BYTES for s in got)


@needs_ffmpeg
def test_two_pictures_give_one_cover_still_with_an_ocr_caption(tmp_path):
    got = stills.select(ff, Ocr(["Cover title here"]), two_scene_video(tmp_path), tmp_path / "w", 8.0, [])
    assert len(got) == 1 and got[0].kind == "cover" and got[0].caption == "Cover title here"


@needs_ffmpeg
def test_an_unreadable_picture_still_keeps_its_still(tmp_path):
    got = stills.select(ff, Ocr(["x"], broken={0}), two_scene_video(tmp_path), tmp_path / "w", 8.0, [])
    assert len(got) == 1 and got[0].caption == ""


@needs_ffmpeg
def test_a_video_file_note_carries_its_stills_and_a_config_switch_turns_them_off(env, tmp_path):  # noqa: F811  # pylint: disable=redefined-outer-name
    video = speaker_and_steps(tmp_path, audio=True)
    env.cfg = dataclasses.replace(env.cfg, video_stills=True)
    ex = media.extract(ctx_for(env, tmp_path, video, transcribe=Transcriber([TimedText(2.0, 4.0, "the first step")])))
    assert [s.kind for s in ex.stills] == ["step"] * len(ex.stills) and len(ex.stills) >= 3 and any(s.caption == "the first step" for s in ex.stills)
    off = dataclasses.replace(env.cfg, video_stills=False)
    ctx = dataclasses.replace(ctx_for(env, tmp_path, video, transcribe=Transcriber()), cfg=off)
    assert media.extract(ctx).stills == []
    assert load_config(env={"PITH_HOME": str(tmp_path / "h2")}).video_stills is True


@needs_ffmpeg
def test_a_busy_frame_is_shrunk_until_it_fits_the_size_cap(tmp_path, monkeypatch):
    noisy = tmp_path / "noise.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "nullsrc=s=720x1280:d=1:r=5,geq=random(1)*255:128:128",
                    "-pix_fmt", "yuv420p", str(noisy)], check=True)
    monkeypatch.setattr(stills, "JPEG_BYTES", 20_000)
    data = stills._jpeg(ff, noisy, 0.2, tmp_path / "x.jpg")
    assert data is not None and len(data) <= 20_000


@needs_ffmpeg
def test_a_linked_reel_with_no_reported_duration_still_gets_stills(env, tmp_path, monkeypatch):  # noqa: F811  # pylint: disable=redefined-outer-name
    info = tmp_path / "info.json"
    info.write_text('{"id": "r1", "title": "A reel", "uploader": "u", "description": "caption"}')
    monkeypatch.setenv("FAKE_YTDLP_INFO", str(info))
    monkeypatch.setenv("FAKE_YTDLP_VIDEO", str(speaker_and_steps(tmp_path)))
    ctx = media.ExtractCtx({"canonical_url": "https://www.instagram.com/reel/r1/", "blob_sha256": None,
                            "original_filename": None, "payload_text": ""}, None,
                           type("R", (), {"first": lambda self, t: Transcriber() if t == "transcribe" else None})(), env.cfg)
    assert len(media.extract(ctx).stills) >= 3


def test_a_screen_line_shown_on_several_pictures_is_the_video_title_not_a_caption():
    texts = ["10 Design tips for better UI/UX\nPulse to confirm", "10 Design tips for better UI/UX", "Stage the focus"]
    assert stills._banners(texts) == {"10designtipsforbetterui/ux".replace("/", "")}


def test_a_word_fused_by_a_fast_subtitle_is_split_into_words_the_speech_uses():
    vocab = frozenset({"to", "confirm", "the", "same", "element", "expand"})
    assert stills._unfuse("1) pulse toconfirm", vocab) == "1) pulse to confirm"
    assert stills._unfuse("Expandthe sameelement", vocab) == "Expand the same element"
    assert stills._unfuse("kubernetes", vocab) == "kubernetes"
