"""Real `pith doctor` and a real media submit in an ISOLATED home, with no transcriber configured.

Covers the degradation path only; tests/e2e/test_live_stt.py covers a real transcription.
"""
import os
import subprocess
import sys

from realtools import make_av, needs

def cli(tmp_path, *args):
    """Run the real CLI in a throwaway HOME (the real home is never touched)."""
    home = tmp_path / "h"
    env = {"HOME": str(home), "PATH": os.environ["PATH"],
           "PITH_HOME": str(home / "Pith")}
    return subprocess.run([sys.executable, "-m", "pith.cli", *args], capture_output=True,
                          text=True, timeout=120, check=False, env=env)


def test_doctor_reports_a_missing_model_as_warning_not_failure(tmp_path):
    """Exit 0; the backend line says the model is missing and how to download it."""
    home = tmp_path / "h" / "Pith"
    home.mkdir(parents=True)
    (home / "config.toml").write_text(
        "[backends.stt]\ntype = 'transcribe_cpp'\nmodel_path = '/no/model.gguf'\n",
        encoding="utf-8")
    r = cli(tmp_path, "doctor")
    assert r.returncode == 0
    assert "model file '/no/model.gguf' not found; download it with: uvx" in r.stdout
    assert not (home / "infoparser.db").exists()  # doctor creates nothing


@needs("ffmpeg", "ffprobe")
def test_audio_item_degrades_to_needs_clarification_without_a_transcriber(tmp_path):
    """submit -> worker: the item waits for pasted text; no failure, no invented transcript."""
    clip = make_av(tmp_path / "talk.mp4", seconds=2)
    assert cli(tmp_path, "init").returncode == 0
    assert cli(tmp_path, "submit", "--file", str(clip)).returncode == 0
    assert cli(tmp_path, "worker", "--once").returncode == 0
    out = cli(tmp_path, "inbox").stdout
    assert "needs_clarification" in out
