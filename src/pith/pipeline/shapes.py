"""Shapes: what a saved thing IS, which decides the extra extraction rules and the note layout.

A shape is NOT a legacy "profile" (`schemas.SCHEMAS`, used by the summary/insights distiller and host
mode). The note pipeline (`note.build`) takes a shape; no shape means exactly the generic prompt and layout
it has always had.

One table per concern, so adding a content type is one entry here plus its extractor:
- `TYPE_LABEL`: how the dashboard names a content type ("Read as: Discussion").
- `TYPE_SHAPE`: the shape a content type is read with by default.
- `url_type`: which URLs are a special type (checked by `detect`, before the generic `web`).
- `SHAPES`: per-shape prompt rules (kept to a few lines: a small model drops long rule lists) and layout."""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import ParseResult


@dataclass(frozen=True)
class Shape:
    """Extra extraction rules, the layout of the finished note, and its dashboard label."""

    label: str
    rules: str = ""
    layout: str = "units"  # units | recipe | record


_FIELDS = ("Put key attributes in field units written exactly 'Label: value'. Use only values the "
           "text states.\n")

SHAPES: dict[str, Shape] = {
    "recipe": Shape("Recipe", (
        "This is a recipe. Put each ingredient WITH its quantity in an ingredient unit. Put the "
        "cooking actions in order as step units. Put servings, prep time, cook time and "
        "temperatures in field units written 'Label: value'. Keep every quantity exactly.\n"),
        "recipe"),
    "record": Shape("Record", (
        "This describes one thing (a job, product, place, event, book, film or tool). " + _FIELDS +
        "Typical labels: Role, Company, Location, Pay, Stack, Deadline, Price, Address, Date, "
        "Language, License. Add facts or steps only if the text gives them.\n"), "record"),
    "thread": Shape("Discussion", (
        "This is a discussion. Write one claim unit per distinct point and start it with who made "
        "it ('alice: ...'). Put answers and recommendations first. Skip jokes, greetings and "
        "agreement that adds nothing.\n")),
    "qa": Shape("Q&A", (
        "This is a question with answers. The first unit is a fact stating the question. Then one "
        "step or claim per answer, saying whether it was accepted. Copy commands and code "
        "exactly.\n")),
    "paper": Shape("Paper", (
        "This is a research paper. Findings (with their numbers) are claim units; method, dataset "
        "and sample size are fact units; stated limitations are warning units.\n")),
}

# Shapes picked by triage (pipeline/triage.py) for sources no extractor or URL already typed. Rules stay short:
# a small model drops long rule lists. `research`, `discussion` and `record` reuse the shapes above.
SHAPES.update({
    "procedure": Shape("How-to", (
        "This is a how-to. Put the actions in order as step units, each with its exact command, setting "
        "or quantity. Keep every command, flag, file and setting name exactly as written. Put cautions as "
        "warning units and tools or materials needed as resource units.\n")),
    "reference": Shape("Reference", (
        "This is reference material. Put definitions in definition units and specific values, limits, "
        "defaults and names in fact units. Copy code and commands exactly.\n")),
    "report": Shape("Report", (
        "This reports something that happened or was announced. Put who, what, when, where and how much "
        "in fact units that name the actor and keep every number. Put what named people said in claim "
        "units that start with who said it. Put anything unconfirmed, alleged or disputed in a warning "
        "unit and say who alleges or disputes it.\n")),
    "argument": Shape("Opinion", (
        "This is an opinion, review or analysis. Put the author's main position first as a claim unit, "
        "then each reason as a claim unit. Keep verdicts and recommendations. Put caveats as warning "
        "units.\n")),
    "collection": Shape("List", (
        "This is a list of named things. Put each item in its own resource unit: its exact name, then a "
        "few words on what it is. Keep the source order and add no items the text does not name.\n")),
    "code": Shape("Code", (
        "This is code or a command. The code itself is kept exactly as written elsewhere; write one fact "
        "unit saying what it does and one for each setting or flag that matters.\n")),
})
TRIAGE_SHAPE = {"procedure": "procedure", "reference": "reference", "report": "report",
                "argument": "argument", "collection": "collection", "code": "code",
                "research": "paper", "discussion": "thread", "record": "record"}  # unknown: generic

TYPE_SHAPE = {"thread": "thread", "qa": "qa", "repo": "record", "calendar": "record",
              "contact": "record"}

API_TYPES = ("thread", "qa", "repo")  # read through a site API; fall back to a web page

TYPE_LABEL = {
    "web": "Web page", "video": "Video", "audio": "Audio", "pdf": "PDF", "image": "Image",
    "document": "Document", "text": "Text", "code": "Code", "note": "Note",
    "thread": "Discussion", "qa": "Q&A", "repo": "Repository", "data": "Data file",
    "calendar": "Calendar", "contact": "Contact", "email": "Email",
}


def prompt_rules(shape: str | None) -> str:
    """The extra prompt text for a shape ("" for none or an unknown name: today's prompt)."""
    s = SHAPES.get(shape or "")
    return s.rules if s else ""


def layout_of(shape: str | None) -> str:
    """Note layout for a shape."""
    s = SHAPES.get(shape or "")
    return s.layout if s else "units"


def read_as(content_type: str, label: str | None = None) -> str:
    """The label the dashboard shows for how an item was read: the extractor's own label (a
    recipe page says "Recipe"), else the content type's."""
    return label or TYPE_LABEL.get(content_type, content_type.title())


# ---- URL types ---------------------------------------------------------------------------

_HN = re.compile(r"^/item$")
_BSKY = re.compile(r"^/profile/[^/]+/post/[A-Za-z0-9]+/?$")
_MASTODON = re.compile(r"^/@[^/]+/\d{6,}/?$")
_X = re.compile(r"^/[^/]+/status/\d+")
_SE = re.compile(r"^/(?:q|questions)/\d+")
_GH = re.compile(r"^/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/?$")
_GH_RESERVED = {"about", "pricing", "features", "login", "join", "topics", "marketplace", "settings",
                "explore", "sponsors", "orgs", "users", "enterprise", "collections", "trending"}
SE_HOSTS = ("stackoverflow.com", "serverfault.com", "superuser.com", "askubuntu.com",
            "mathoverflow.net", "stackexchange.com")


def _host_is(host: str, *names: str) -> bool:
    return any(host == n or host.endswith("." + n) for n in names)


def url_type(url: ParseResult) -> str | None:
    """A special content type for a URL (discussion, Q&A, repository), else None (plain web)."""
    host = (url.hostname or "").lower().removeprefix("www.")
    path = url.path
    if host == "news.ycombinator.com" and _HN.match(path) and "id=" in url.query:
        return "thread"
    if host == "bsky.app" and _BSKY.match(path):
        return "thread"
    if host in ("x.com", "twitter.com", "mobile.twitter.com") and _X.match(path):
        return "thread"
    if _MASTODON.match(path):
        return "thread"  # any instance; the extractor probes the API and falls back to the page
    if _host_is(host, *SE_HOSTS) and _SE.match(path):
        return "qa"
    if host == "github.com" and _GH.match(path) and path.strip("/").split("/")[0] not in _GH_RESERVED:
        return "repo"
    return None
