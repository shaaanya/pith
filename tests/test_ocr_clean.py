from pith.pipeline.ocr_clean import clean_ocr


def test_joins_wrapped_lines():
    assert clean_ocr("the quick brown fox jumps\nover the lazy dog") == "the quick brown fox jumps over the lazy dog"


def test_keeps_separate_messages_apart():
    raw = "Anna: see you at 5\nBob: ok sounds good\nAnna: bring the docs"
    assert clean_ocr(raw) == raw


def test_rejoins_hyphenated_words():
    assert clean_ocr("this is an inter-\nnational story") == "this is an international story"


def test_drops_noise_lines_only():
    assert clean_ocr("Real text here\n|\n~~\n.\nMore text") == "Real text here\nMore text"


def test_keeps_numbers_and_short_words():
    assert clean_ocr("Total\n$5\nno") == "Total\n$5\nno"


def test_collapses_blank_runs_and_trailing_space():
    assert clean_ocr("one   \n\n\n\n\ntwo") == "one\n\ntwo"


def test_image_extractor_cleans_ocr_text_but_not_vision_text(tmp_path):
    from types import SimpleNamespace
    from pith.pipeline.extractors import image
    from pith.pipeline.extractors.base import ExtractCtx

    img = tmp_path / "s.png"
    img.write_bytes(b"x")
    blobs = SimpleNamespace(path=lambda sha: img)
    row = {"blob_sha256": "abc", "original_filename": "s.png", "canonical_url": None}

    class Ocr:
        def read(self, path):
            return "the quick brown fox\njumps over\n|\nthe dog"

    class Vision:
        def describe(self, paths, prompt):
            return "the quick brown fox\njumps over"

    reg = lambda **kw: SimpleNamespace(first=lambda cap: kw.get(cap))  # noqa: E731
    out = image.extract(ExtractCtx(row, blobs, reg(ocr=Ocr()), None))
    assert out.text == "the quick brown fox jumps over the dog"
    out = image.extract(ExtractCtx(row, blobs, reg(describe=Vision()), None))
    assert out.text == "the quick brown fox\njumps over"  # vision output is left as written
