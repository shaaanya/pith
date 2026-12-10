"""One transcription in its own process, so model and GPU memory are released when it exits.

`python -m pith.providers.stt_worker <model.gguf> <16 kHz mono 16-bit wav>` prints
{"segments": [[start_seconds, end_seconds, text], ...]}.
"""
import array
import json
import os
import random
import sys
import wave

_PAUSE_MS, _MAX_MS, _END = 1000, 20_000, (".", "?", "!")


def read_pcm(path: str) -> array.array:
    """Float samples of a wav, with exact zeros replaced by one-bit noise.

    The model was trained on dithered features and the runtime applies none: on digital silence it
    invents sentences and repeats them.
    """
    with wave.open(path, "rb") as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (16000, 1, 2):
            raise ValueError("input must be a 16 kHz mono 16-bit wav")
        pcm = array.array("h", w.readframes(w.getnframes()))
    if sys.byteorder == "big":
        pcm.byteswap()
    rng = random.Random(0)
    return array.array("f", ((x or rng.choice((-1, 0, 1))) / 32768 for x in pcm))


def sentences(words) -> list[list]:
    """[start, end, text] per sentence of word timings; a long pause or run also ends a segment."""
    out, buf = [], []
    for word in words:
        if buf and (word.t0_ms - buf[-1].t1_ms > _PAUSE_MS or word.t1_ms - buf[0].t0_ms > _MAX_MS):
            out.append(buf)
            buf = []
        buf.append(word)
        if word.text.strip().endswith(_END):
            out.append(buf)
            buf = []
    out += [buf] if buf else []
    return [[g[0].t0_ms / 1000, g[-1].t1_ms / 1000, " ".join(w.text.strip() for w in g)]
            for g in out]


def main(argv: list[str]) -> None:
    """Transcribe argv = [model, wav] to JSON on stdout."""
    import transcribe_cpp  # pylint: disable=import-outside-toplevel  # loads the native library

    pcm = read_pcm(argv[1])
    if len(pcm) < 1600:  # under 0.1 s holds no words and the runtime rejects the shortest input
        print(json.dumps({"segments": []}))
        return
    with transcribe_cpp.Model(argv[0]) as model, model.session() as session:
        try:
            result = session.run(pcm, language="en", timestamps="word")
        except transcribe_cpp.OutputTruncated as e:  # also the repetition stop
            if e.partial_result is None:
                raise
            result = e.partial_result
        segments = sentences(result.words)
        if not segments and result.text.strip():  # never drop text that came without word timings
            segments = [[0.0, len(pcm) / 16000, result.text.strip()]]
    print(json.dumps({"segments": segments}))


if __name__ == "__main__":
    # The native library logs every GPU kernel to fd 2, which would bury the one error line.
    stderr = os.fdopen(os.dup(2), "w")
    os.dup2(os.open(os.devnull, os.O_WRONLY), 2)
    try:
        main(sys.argv[1:])
    except Exception as e:  # pylint: disable=broad-exception-caught  # one line for the parent
        print(f"{type(e).__name__}: {e}", file=stderr, flush=True)
        sys.exit(1)
