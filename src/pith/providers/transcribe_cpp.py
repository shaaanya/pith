"""English transcription with Cohere Transcribe 2 Nano on transcribe.cpp (Metal on Apple silicon).

Each call runs `stt_worker` in its own process. Input must be a 16 kHz mono wav; the caller converts
(the media extractor already does, via ffmpeg).

Spec keys: type = "transcribe_cpp"; model_path (required, the GGUF file); timeout (seconds, 3600).
The model is English only, so a per-call `language` is ignored.
"""
import json
import sys
from pathlib import Path

from .ports import Capabilities, ProviderError, TimedText, run_cli

MODEL_FILE = "cohere-transcribe-2.0-nano-Q4_K_M.gguf"
DOWNLOAD = ("uvx --from huggingface_hub hf download handy-computer/cohere-transcribe-2.0-nano-gguf "
            f"{MODEL_FILE} --revision e964315c3683c5c767418452ccce0819f455ac11 "
            "--local-dir ~/.cache/pith")


class TranscribeCppBackend:
    """Transcription backend that runs the bundled transcribe.cpp worker."""

    locality = "local"
    capabilities = Capabilities(transcribe=True)

    def __init__(self, name, model_path, timeout=3600):
        self.name, self.timeout = name, timeout
        self.model_path = str(Path(model_path).expanduser().resolve())  # the worker runs elsewhere
        self.worker = [sys.executable, "-I", "-m", "pith.providers.stt_worker"]

    @classmethod
    def from_spec(cls, name, spec):
        """Build from a `[backends.<name>]` spec (model_path required)."""
        return cls(name, spec["model_path"], spec.get("timeout", 3600))

    def transcribe(self, path: Path, language: str | None = None) -> list[TimedText]:  # pylint: disable=unused-argument  # port signature
        """Timed sentences of a 16 kHz mono wav; ProviderError on any failure."""
        path = Path(path).resolve()
        if not path.is_file():
            raise ProviderError(f"{self.name}: audio file not found: {path}")
        if not Path(self.model_path).is_file():
            raise ProviderError(f"{self.name}: model file not found: {self.model_path}")
        out = run_cli(self.name, [*self.worker, self.model_path, str(path)], self.timeout).stdout
        try:
            return [TimedText(float(a), float(b), str(text))
                    for a, b, text in json.loads(out)["segments"]]
        except (ValueError, KeyError, TypeError) as e:
            raise ProviderError(
                f"{self.name}: unparseable worker output ({type(e).__name__}: {e})") from e
