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


def test_shots_split_on_a_cut_and_on_slow_drift():
    flat = [0.2] * 48
    assert stills.shots([flat, flat, [0.8] * 48, [0.8] * 48]) == [[0, 1], [2, 3]]
    drift = [[0.2 + 0.05 * i] * 48 for i in range(6)]  # each step is small, the whole is not
    assert len(stills.shots(drift)) > 1
    assert stills.shots([]) == []


def test_a_picture_that_keeps_returning_is_the_backdrop_not_a_step():
    speaker, a, b, c = ([v] * 48 for v in (0.1, 0.4, 0.6, 0.9))
    sigs = [speaker] * 2 + [a] * 2 + [speaker] * 2 + [b] * 2 + [speaker] * 2 + [c] * 2 + [speaker] * 2
    kind, picks = stills.choose(sigs, 1.0)
    assert kind == "step" and [round(p[0]) for p in picks] == [3, 7, 11]
    assert stills.choose([speaker] * 4 + [a] * 4, 1.0)[0] == "cover"  # two pictures are not a how-to
    assert stills.choose([speaker] * 6, 1.0)[1][0][0] == 3  # one picture: its middle


def test_single_sample_blips_are_ignored_when_sampling_is_dense():
    a, blip, b = [0.1] * 48, [0.5] * 48, [0.9] * 48
    kind, picks = stills.choose([a, a, blip, b, b], 0.4)
    assert kind == "cover" and len(picks) == 1


def test_caption_prefers_screen_text_the_speech_does_not_say():
    assert stills.caption("2. System Design Primer\nsubtitle words", "now read the primer") == ("2. System Design Primer", "ocr")
    assert stills.caption("squats today", "squats today") == ("squats today", "speech")  # the speech says it already
    assert stills.caption("a 4s\nJIC |", "hold for thirty seconds") == ("hold for thirty seconds", "speech")
    assert stills.caption("", "") == ("", "")


@needs_ffmpeg
def test_steps_over_a_returning_speaker_become_ordered_step_stills(tmp_path):
    timed = [TimedText(2.0, 4.0, "first the red step"), TimedText(6.0, 8.0, "then green")]
    got = stills.select(ff, None, speaker_and_steps(tmp_path), tmp_path / "w", 14.0, timed)
    assert [s.kind for s in got] == ["step"] * 3
    assert [round(s.t) for s in got] == [3, 7, 11]
    assert got[0].caption == "first the red step" and got[0].origin == "speech" and got[2].caption == ""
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
    assert [s.kind for s in ex.stills] == ["step"] * 3 and ex.stills[0].caption == "the first step"
    off = dataclasses.replace(env.cfg, video_stills=False)
    ctx = dataclasses.replace(ctx_for(env, tmp_path, video, transcribe=Transcriber()), cfg=off)
    assert media.extract(ctx).stills == []
    assert load_config(env={"PITH_HOME": str(tmp_path / "h2")}).video_stills is False  # off unless opted in
