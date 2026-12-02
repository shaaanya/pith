"""How text is shortened for list rows."""
import pytest

from pith.adapters.telegram_reminders import message
from pith.dashboard.api import _lead
from pith.domain.display import ELLIPSIS, clip, display_title, plain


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


@pytest.mark.parametrize("text, want", [
    ("**Bold** and [a link](https://x.test)", "Bold and a link"),
    ("## A heading with `code`", "A heading with code"),
    ("> quoted __words__", "quoted words"),
    ("![a picture](https://x.test/p.png) after", "after"),
    ("snake_case stays", "snake_case stays"),
])
def test_plain_drops_inline_markdown_and_keeps_the_words(text, want):
    assert plain(text) == want


@pytest.mark.parametrize("title, want", [
    ("**Bold** and [a link](https://x.test)", "Bold and a link"),
    ("https://www.example.com/blog/2026/a-post/?utm_source=x#top", "example.com · blog/2026/a-post"),
    ("https://example.com/", "example.com"),
    ("https://example.com/a/very/long/path/that/goes/on/and/on", "example.com · a/very/long/path/that/goes/o…"),
    ("See https://example.com for more", "See https://example.com for more"),
    (None, ""),
])
def test_display_title_is_plain_and_shows_a_bare_url_as_host_and_path(title, want):
    assert display_title(title) == want


def test_display_title_cuts_long_titles_at_a_word():
    out = display_title("word " * 40, 50)
    assert out.endswith(ELLIPSIS) and out[:-1].split()[-1] == "word"


def test_lead_is_plain_text_cut_at_a_word_boundary():
    body = ("**Why saved:** later\n\n## Steps\n\n- **Knead** the dough with [this method](https://x.test/k)\n"
            "- " + "Rest the dough somewhere warm and covered " * 8)
    lead = _lead(body)
    assert lead.startswith("Knead the dough with this method · Rest the dough")
    assert "**" not in lead and "](" not in lead and "Why saved" not in lead
    assert lead.endswith(ELLIPSIS) and len(lead) <= 220
    assert lead[:-1].split()[-1] in {"Rest", "the", "dough", "somewhere", "warm", "and", "covered"}


def test_lead_of_markup_only_lines_is_none():
    assert _lead("**Why saved:** x\n\n```\n") is None
    assert _lead("- ![](https://x.test/p.png)") is None


def test_telegram_reminder_names_a_note_in_plain_words():
    row = {"kind": "note", "title": "**Bold** and [a link](https://x.test)", "url": None}
    assert message(row) == "You asked to see this today: Bold and a link."
    row = {"kind": "note", "title": "https://example.com/blog/a-post", "url": "https://example.com/blog/a-post"}
    assert message(row).startswith("You asked to see this today: example.com · blog/a-post.\n")
