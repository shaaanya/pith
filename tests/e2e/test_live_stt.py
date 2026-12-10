"""Live transcription checks on speech synthesised at test time. Skip cleanly without the tools.

The Nano GGUF comes from PITH_TEST_STT_MODEL. Speech needs espeak-ng or macOS `say`; joining the
clips needs ffmpeg.
"""
import os
import shutil
import subprocess

import pytest

from pith.config import load_config
from pith.pipeline import runner
from pith.services import build
from pith.worker import NeedsClarification, Processed

MODEL = os.environ.get("PITH_TEST_STT_MODEL")
GAP = 4  # seconds of silence between the two sentences
SPEAK = shutil.which("espeak-ng") or shutil.which("say")

pytestmark = [
    pytest.mark.live_stt,
    pytest.mark.skipif(not MODEL, reason="PITH_TEST_STT_MODEL missing"),
    pytest.mark.skipif(not (SPEAK and shutil.which("ffmpeg")),
                       reason="espeak-ng (or macOS say) or ffmpeg not installed"),
]


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *map(str, args)], check=True)


@pytest.fixture(name="live")
def live_fixture(tmp_path):
    """Services over a fresh home whose only transcribe backend is the real model."""
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.toml").write_text(
        f"[backends.stt]\ntype = 'transcribe_cpp'\nmodel_path = '{MODEL}'\n", encoding="utf-8")
    return build(load_config(env={"PITH_HOME": str(home)}))


@pytest.fixture(name="talk")
def talk_fixture(tmp_path):
    """Two spoken sentences with GAP seconds of silence between them."""
    parts = []
    for name, sentence in (("a", "The library opens on Tuesday morning."),
                           ("b", "Remember to water the tomato plants.")):
        if SPEAK.endswith("say"):
            parts.append(tmp_path / f"{name}.aiff")
            subprocess.run([SPEAK, "-v", "Samantha", "-o", str(parts[-1]), sentence], check=True)
        else:
            parts.append(tmp_path / f"{name}.wav")
            subprocess.run([SPEAK, "-v", "en-us", "-s", "140", "-w", str(parts[-1]), sentence],
                           check=True)
    out = tmp_path / "talk.wav"
    _ffmpeg("-i", parts[0], "-f", "lavfi", "-t", GAP, "-i", "anullsrc=r=22050:cl=mono",
            "-i", parts[1], "-filter_complex", "[0][1][2]concat=n=3:v=0:a=1", out)
    return out


def _submit(svc, path):
    iid = svc.inbox.submit(adapter="t", file=path.read_bytes(), filename=path.name).id
    return runner.process(svc, iid)


def test_timed_segments_follow_the_spoken_sentences(live, talk, tmp_path):
    """The backend alone: both sentences, and the second one starts after the silence."""
    wav = tmp_path / "talk16.wav"
    _ffmpeg("-i", talk, "-ac", "1", "-ar", "16000", wav)
    first, second = live.registry.first("transcribe").transcribe(wav)
    assert "library" in first.text.lower() and "tuesday" in first.text.lower()
    assert "tomato" in second.text.lower()
    # sentence 1 alone is over 2 s long, so sentence 2 starts after it plus the silence
    assert 2 + GAP < second.start < second.end


@pytest.mark.parametrize("name", ["talk.mp3", "talk.mp4"])
def test_media_file_becomes_a_note_with_a_timed_locator(live, talk, tmp_path, name):
    """Whole pipeline on a compressed audio and a video file, through ffmpeg."""
    clip = tmp_path / name
    video = ["-f", "lavfi", "-i", "color=c=blue:s=320x240:r=5", "-shortest"]
    _ffmpeg("-i", talk, *(video if name.endswith("mp4") else []), clip)
    assert isinstance(_submit(live, clip), Processed)
    text, locator = live.conn.execute("SELECT text, locator FROM segments").fetchone()
    assert "library" in text.lower() and "tomato" in text.lower()
    assert locator.startswith("t=0-")


def test_a_tone_without_speech_asks_for_text(live, tmp_path):
    """A plain tone has no words, so no note is saved."""
    tone = tmp_path / "tone.wav"
    _ffmpeg("-f", "lavfi", "-t", "8", "-i", "sine=f=440:r=16000", tone)
    out = _submit(live, tone)
    assert isinstance(out, NeedsClarification) and "no speech" in out.reason
