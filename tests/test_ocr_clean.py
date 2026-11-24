from pith.pipeline.ocr_clean import clean_ocr


def test_joins_wrapped_lines():
    assert clean_ocr("the quick brown fox jumps over the lazy\ndog and runs away") == "the quick brown fox jumps over the lazy dog and runs away"


def test_keeps_separate_messages_apart():
    raw = "Anna: see you at 5\nBob: ok sounds good\nAnna: bring the docs"
    assert clean_ocr(raw) == raw


def test_rejoins_hyphenated_words():
    assert clean_ocr("this long wrapped line talks about inter-\nnational stories") == "this long wrapped line talks about international stories"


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
            return "the quick brown fox jumps over the lazy\ndog\n|\nand more"

    class Vision:
        def describe(self, paths, prompt):
            return "the quick brown fox jumps over the lazy\ndog"

    reg = lambda **kw: SimpleNamespace(first=lambda cap: kw.get(cap))  # noqa: E731
    out = image.extract(ExtractCtx(row, blobs, reg(ocr=Ocr()), None))
    assert out.text == "the quick brown fox jumps over the lazy dog and more"
    out = image.extract(ExtractCtx(row, blobs, reg(describe=Vision()), None))
    assert out.text == "the quick brown fox jumps over the lazy\ndog"  # vision output is left as written


def test_indented_code_lines_are_not_joined():
    raw = "    return x\nif a:\nfor i in range(3):\n    total += i\nprint(total)"
    assert clean_ocr(raw) == raw


def test_short_lowercase_list_items_stay_separate():
    assert clean_ocr("apples\nbananas\ncherries") == "apples\nbananas\ncherries"
    assert clean_ocr("- eggs\nbread\nbutter") == "- eggs\nbread\nbutter"


def test_emoji_only_line_is_kept_but_pipes_are_dropped():
    assert clean_ocr("nice one\n\U0001F44D\n|\nthanks") == "nice one\n\U0001F44D\nthanks"


def test_short_hyphenated_line_is_not_glued():
    assert clean_ocr("well-\nknown") == "well-\nknown"
