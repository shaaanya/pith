"""Triage: one short model call that names what kind of content a source is, so extraction can use the
matching shape (shapes.py) instead of one prompt for everything.

Design and measurements: docs/specs/2026-11-23-pipeline-design.md (local). Rules that hold here:
- The label set is closed. A label outside it, an unusable reply or a failed call means "no shape": the
  generic prompt, exactly what the pipeline did before triage existed.
- The call sees only the title, the source kind and the start of the text, never the whole source.
- The model's own confidence is returned but not trusted: on the eval it said "high" for most wrong labels.
- Uses the `classify` task, so a user can route it to a smaller model; by default every task uses the one model."""
from __future__ import annotations

from pith.providers.ports import ProviderError

from . import shapes
from .distill import _ask, _msgs

TYPES = ("procedure", "reference", "report", "argument", "discussion", "research", "collection", "record",
         "code", "unknown")
HEAD_CHARS = 1500

DEFS = """Types (what the reader wants from the content):
- procedure: steps to do something again (tutorial, how-to, recipe, setup guide). e.g. "How to deploy with Docker", "Lentil soup recipe"
- reference: facts to look up later (docs page, wiki, explainer, definitions). e.g. "HTTP status codes explained", "Python datetime docs"
- report: what happened or was announced (news, announcements, product or tool launches, release notes). e.g. "City council approves bike lanes", "v2.1 release notes"
- argument: a position and the reasons for it (opinion, essay, review, analysis). e.g. "Why I quit microservices", "Review of the new laptop"
- discussion: what several people said (thread, Q&A, comments, interview, podcast). e.g. "Reddit thread on best budget monitors"
- research: a paper, study or abstract that proposes a method or reports an experiment, with its data and results. e.g. "A study of sleep and memory"
- collection: a list of named things (top-N list, roundup, resources, roadmap, a list of lessons or features). e.g. "10 free design tools", "Books to read in 2026"
- record: one thing described by fields (product, job posting, place, event, person). e.g. "Senior Python developer job, salary, location", "Restaurant: address, hours"
- code: a code snippet, config or command. e.g. "a bash one-liner", "nginx config"
- unknown: none of the above fits: too little content, boilerplate (cookie banner, login wall, navigation), or only hashtags and calls to action.
Ignore promotional calls to action (like 'comment X to get the guide'); type the actual content."""

SYSTEM = ("Classify saved content into exactly one type.\n" + DEFS + "\n\nReply with ONLY JSON: "
          '{"type": one of ' + str(list(TYPES)) + ', "confidence": "high"|"medium"|"low"}')
SCHEMA = {"type": "object", "required": ["type"],
          "properties": {"type": {"type": "string", "minLength": 1}, "confidence": {"type": "string"}}}


def user_message(segments, title="", kind="") -> str:
    """What the model sees: kind, title and the start of the text (the author's description counts as text)."""
    text = "\n\n".join(s.text for s in segments)[:HEAD_CHARS]
    return f"SOURCE KIND: {kind}\nTITLE: {title}\nCONTENT (start):\n{text}"


def classify(registry, segments, *, title="", kind=""):
    """(label, confidence, "backend:model") or None when no model backend can run or every call fails.
    A label outside TYPES comes back as "unknown"."""
    for backend in registry.chain("classify"):
        if getattr(backend, "type", "") == "heuristic":
            continue
        try:
            obj, res = _ask(backend, _msgs(SYSTEM, user_message(segments, title, kind)), SCHEMA)
        except ProviderError:
            continue
        if obj is None:
            continue
        label = str(obj.get("type", "")).strip().lower()
        by = f"{backend.name}:{getattr(res, 'model', '')}" if res else backend.name
        return (label if label in TYPES else "unknown"), str(obj.get("confidence", "")), by
    return None


def wanted(content_type, segments) -> bool:
    """False for sources that are never typed by a model: data files, calendar and contact items (no model
    reads them) and short plain notes (kept as written)."""
    if content_type in ("data", "calendar", "contact"):
        return False
    return not (content_type == "note" and sum(len(s.text) for s in segments) < 400)


def shape_for(label: str | None) -> str | None:
    """The shape a triage label is read with (None: the generic prompt)."""
    return shapes.TRIAGE_SHAPE.get(label or "")
