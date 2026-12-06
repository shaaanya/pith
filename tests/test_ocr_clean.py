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
        def describe(self, paths, prompt, **_):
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


def test_wrapped_link_is_glued_back():
    raw = "https://github.com/recastnavigation/\nrecastnavigation\nhttps://github.com/a/b"
    assert clean_ocr(raw) == "https://github.com/recastnavigation/recastnavigation\nhttps://github.com/a/b"


def test_link_wrapped_mid_word_is_glued_without_a_space():
    raw = "https://github.com/ConfettiFX/The-F\norge\nhttps://github.com/zeux/meshoptimi\nzer\nReply"
    assert clean_ocr(raw) == ("https://github.com/ConfettiFX/The-Forge\n"
                              "https://github.com/zeux/meshoptimizer\nReply")


def test_link_continued_on_a_line_that_starts_with_a_dash():
    assert clean_ocr("https://github.com/RodZill4/material\n-maker") == "https://github.com/RodZill4/material-maker"


def test_vision_cross_checks_ocr_links():
    from pith.domain.models import SegmentIn
    from pith.pipeline.note import missing_links
    segs = [SegmentIn(0, "https://github.com/jrouwe/JoltPhysic\nhttps://github.com/a/same", "ocr"),
            SegmentIn(1, "A list of repos.\nhttps://github.com/jrouwe/JoltPhysics\n"
                         "https://github.com/a/same\nhttps://example.org/only-vision", "vision")]
    lim = []
    got = [u["text"] for u in missing_links([], segs, lim)]
    # OCR spelling wins over a near-miss vision spelling; the vision-only link is added; both flagged
    assert got == ["https://github.com/jrouwe/JoltPhysic", "https://github.com/a/same",
                   "https://example.org/only-vision"]
    assert len(lim) == 2 and "JoltPhysics" in lim[0] and "only-vision" in lim[1]


def test_image_without_a_model_still_keeps_every_link():
    from types import SimpleNamespace
    from pith.domain.models import SegmentIn
    from pith.pipeline import note
    reg = SimpleNamespace(chain=lambda task: [])
    segs = [SegmentIn(0, "https://github.com/a/b\nhttps://github.com/c/d", "char=0-9")]
    cands, by = note.build(reg, segs, title="", kind="image")
    assert by == "links:regex"
    assert [c.body for c in cands if c.kind == "unit"] == ["https://github.com/a/b", "https://github.com/c/d"]
    assert note.build(reg, [SegmentIn(0, "no links here", "char=0-9")], title="", kind="image") is None


def test_generic_filename_is_not_a_title():
    from pith.pipeline.note import real_title
    for n in ("photo.jpg", "IMG_1234.PNG", "Screenshot 2026-01-02 at 9.41.png", "image (3).jpeg"):
        assert real_title(n) == ""
    assert real_title("forge-links.png") == "forge-links.png"


def test_missing_links_adds_every_link_no_unit_has():
    from pith.domain.models import SegmentIn
    from pith.pipeline.note import missing_links
    segs = [SegmentIn(0, "https://github.com/a/The-Forge 1)\nhttps://github.com/b/c.\nhttps://github.com/d/e", "char=0-9")]
    got = missing_links([{"text": "https://github.com/a/The-Forge"}], segs)
    assert [u["text"] for u in got] == ["https://github.com/b/c", "https://github.com/d/e"]


def test_image_extractor_adds_vision_brief_beside_ocr(tmp_path):
    from types import SimpleNamespace
    from pith.pipeline.extractors import image
    from pith.pipeline.extractors.base import ExtractCtx
    img = tmp_path / "p.jpg"
    img.write_bytes(b"x")
    row = {"blob_sha256": "abc", "original_filename": "photo.jpg", "canonical_url": None}
    ocr = SimpleNamespace(read=lambda p: "hello world")
    vis = SimpleNamespace(describe=lambda ps, pr, **_: "A chat comment listing links.")
    reg = SimpleNamespace(first=lambda cap: {"ocr": ocr, "describe": vis}.get(cap))
    out = image.extract(ExtractCtx(row, SimpleNamespace(path=lambda s: img), reg, None))
    assert out.title is None and out.text == "hello world"
    assert out.sections == [("ocr", "hello world"), ("vision", "A chat comment listing links.")]
