"""How text is shortened for list rows."""
import pytest

from pith.domain.display import ELLIPSIS, clip


@pytest.mark.parametrize("text, limit, want", [
    ("short", 10, "short"),
    ("  padded  ", 10, "padded"),
    ("hello world this is long", 12, "hello world" + ELLIPSIS),
    ("one two three", 8, "one two" + ELLIPSIS),
    ("a · b · c d e f", 9, "a · b" + ELLIPSIS),
    ("abcdefghijklmnop", 8, "abcdefg" + ELLIPSIS),
])
def test_clip_cuts_at_a_word_boundary(text, limit, want):
    assert clip(text, limit) == want
    assert len(clip(text, limit)) <= limit


def test_clip_never_ends_mid_word():
    text = "Quokkas are small marsupials from Australia that live on Rottnest Island"
    for limit in range(len("Quokkas") + 1, len(text)):
        out = clip(text, limit)
        assert out.endswith(ELLIPSIS) and out[:-1].split()[-1] in text.split()
