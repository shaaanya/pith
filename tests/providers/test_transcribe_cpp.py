"""transcribe.cpp backend against a fake worker, plus the worker's own audio and segment logic."""
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from pith.providers.ports import ProviderError, TimedText
from pith.providers.registry import Registry
from pith.providers.stt_worker import read_pcm, sentences
from pith.providers.transcribe_cpp import TranscribeCppBackend

FAKE = [sys.executable, str(Path(__file__).parent.parent / "stubs" / "fake_stt.py")]


@pytest.fixture(name="backend")
def backend_fixture(tmp_path):
    """A backend over a placeholder model and the fake worker."""
    (tmp_path / "m.gguf").write_bytes(b"x")
    b = TranscribeCppBackend("s", tmp_path / "m.gguf")
    b.worker = FAKE
    return b


def _wav(path, samples=b"\0\0" * 8, rate=16000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples)
    return path


def test_worker_json_becomes_timed_segments(backend, tmp_path):
    """The port contract: timed segments, whatever language the caller asks for."""
    assert backend.capabilities.transcribe and backend.locality == "local"
    wav = _wav(tmp_path / "a.wav")
    assert backend.transcribe(wav) == [TimedText(0.0, 2.5, "Hello there."),
                                       TimedText(2.5, 5.0, "General Kenobi.")]
    assert backend.transcribe(wav, "de")


def test_failures_are_provider_errors(backend, tmp_path):
    """Bad exit, junk output, missing audio and missing model."""
    with pytest.raises(ProviderError, match="boom"):
        backend.transcribe(_wav(tmp_path / "fail.wav"))
    with pytest.raises(ProviderError, match="unparseable"):
        backend.transcribe(_wav(tmp_path / "junk.wav"))
    with pytest.raises(ProviderError, match="audio file not found"):
        backend.transcribe(tmp_path / "missing.wav")
    with pytest.raises(ProviderError, match="model file not found"):
        TranscribeCppBackend("s", "/no/model").transcribe(_wav(tmp_path / "a.wav"))


def test_registry_spec(make_cfg):
    """Built from a spec; a missing model_path and the removed whisper type are rejected."""
    r = Registry.from_config(make_cfg({"s": {"type": "transcribe_cpp", "model_path": "m"}},
                                      {"transcribe": ["s"]}))
    assert r.first("transcribe").name == "s"
    with pytest.raises(ValueError, match="'s'"):
        Registry.from_config(make_cfg({"s": {"type": "transcribe_cpp"}}))
    with pytest.raises(ValueError, match="'whisper_cpp' was removed.*hf download"):
        Registry.from_config(make_cfg({"s": {"type": "whisper_cpp", "model_path": "m"}}))


def test_digital_silence_is_dithered_and_speech_is_untouched(tmp_path):
    """Exact zeros get at most one bit of noise; other samples keep their value."""
    pcm = read_pcm(str(_wav(tmp_path / "a.wav", b"\0\0" * 200 + b"\0\x40")))
    assert any(pcm[:200]) and max(map(abs, pcm[:200])) <= 1 / 32768
    assert pcm[200] == 0.5
    with pytest.raises(ValueError, match="16 kHz"):
        read_pcm(str(_wav(tmp_path / "b.wav", rate=8000)))


def test_words_are_grouped_by_sentence_pause_and_length():
    """A full stop, a pause over a second or a run over 20 s ends a segment."""
    def word(a, b, text):
        return SimpleNamespace(t0_ms=a, t1_ms=b, text=text)

    got = sentences([word(0, 400, "One."), word(500, 900, "two"), word(3000, 3500, "three"),
                     word(3500, 23100, "four")])
    assert got == [[0.0, 0.4, "One."], [0.5, 0.9, "two"], [3.0, 3.5, "three"], [3.5, 23.1, "four"]]
    assert not sentences([])
