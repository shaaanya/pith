"""A page's own structured data (schema.org JSON-LD), read in code.

Most recipe, job, product, event, book/film and place pages publish exact data for search engines:
quantities, times, pay, dates. Reading it is deterministic and free; a small model on the visible text is the
fallback, not the first choice. This module turns an entity into labelled text (`render`, stored as its own
segment so every value is citable and searchable) and into note units (`units`) that still pass the normal
`note.verify` against that segment.

`json_ld(html)` never raises: bad JSON is skipped. Entities nested in `@graph` or lists are flattened and a
`@type` list is honoured."""
from __future__ import annotations

import html as htmllib
import json
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

_SCRIPT = re.compile(r'<script\b[^>]*type\s*=\s*["\']application/ld\+json["\'][^>]*>(.*?)</script>',
                     re.I | re.S)
_TAG = re.compile(r"<[^>]+>")
_ISO = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$", re.I)
MAX_ENTITIES = 50


def _clean(s: str) -> str:
    s = htmllib.unescape(_TAG.sub(" ", s))
    return re.sub(r"\s+", " ", s).strip()


def json_ld(html: str) -> list[dict]:
    """Every JSON-LD entity in the page (flattened out of @graph and arrays)."""
    out: list[dict] = []

    def walk(node):
        if isinstance(node, list):
            for x in node:
                walk(x)
        elif isinstance(node, dict):
            if "@graph" in node:
                walk(node["@graph"])
            if node.get("@type"):
                out.append(node)

    for m in _SCRIPT.finditer(html or ""):
        try:
            walk(json.loads(m.group(1).strip()))
        except ValueError:
            continue
        if len(out) >= MAX_ENTITIES:
            break
    return out[:MAX_ENTITIES]


_VOID = {"meta", "link", "img", "br", "hr", "input", "source", "area", "base", "col", "embed", "wbr"}


class _Microdata(HTMLParser):
    """schema.org microdata (itemscope / itemtype / itemprop) as the same dicts JSON-LD gives."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.entities: list[dict] = []
        self.stack: list[list] = []  # [tag, scope dict | None, itemprop | None, text parts, attrs]

    def _parent(self):
        return next((f[1] for f in reversed(self.stack) if f[1] is not None), None)

    @staticmethod
    def _put(scope: dict, prop: str, value):
        if value in ("", None):
            return
        old = scope.get(prop)
        scope[prop] = value if old is None else [*(old if isinstance(old, list) else [old]), value]

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        prop = a.get("itemprop")
        scope = None
        if "itemscope" in a:
            scope = {"@type": (a.get("itemtype") or "Thing").rsplit("/", 1)[-1]}
        if tag in _VOID:
            parent = self._parent()
            if prop and parent is not None:
                self._put(parent, prop, a.get("content") or a.get("href") or a.get("src") or "")
            return
        if scope is not None and prop is None and self._parent() is None:
            self.entities.append(scope)
        self.stack.append([tag, scope, prop, [], a])

    def handle_data(self, data):
        for f in self.stack:
            if f[2] and f[1] is None:
                f[3].append(data)

    def handle_endtag(self, tag):
        i = next((k for k in range(len(self.stack) - 1, -1, -1) if self.stack[k][0] == tag), None)
        if i is None:
            return
        _, scope, prop, parts, a = self.stack[i]
        del self.stack[i:]
        parent = self._parent()
        if prop and parent is not None:
            value = scope if scope is not None else (a.get("content") or a.get("datetime")
                                                     or _clean(" ".join(parts)))
            self._put(parent, prop, value)


def microdata(html: str) -> list[dict]:
    """Every microdata entity in the page (never raises; a broken page yields what was read so far)."""
    p = _Microdata()
    try:
        p.feed(html or "")
    except Exception:  # pylint: disable=broad-exception-caught  # html.parser can raise on odd input
        pass
    return [e for e in p.entities if len(e) > 1][:MAX_ENTITIES]


def _types(e: dict) -> set[str]:
    t = e.get("@type")
    return {x.rsplit("/", 1)[-1] for x in (t if isinstance(t, list) else [t]) if isinstance(x, str)}


def _s(v) -> str:
    """A schema.org value as plain text: strings, {name|text|@value}, lists, numbers."""
    if v is None or isinstance(v, bool):
        return ""
    if isinstance(v, (int, float)):
        return f"{v:g}"
    if isinstance(v, str):
        return _clean(v)
    if isinstance(v, list):
        return ", ".join(x for x in (_s(i) for i in v) if x)
    if isinstance(v, dict):
        for k in ("name", "text", "@value", "value", "headline"):
            if k in v:
                return _s(v[k])
    return ""


def duration(v) -> str:
    """ISO 8601 duration ("PT1H30M") as "1 h 30 min"; anything else unchanged."""
    s = _s(v)
    m = _ISO.match(s)
    if not m or not any(m.groups()):
        return s
    d, h, mi, sec = (int(x) if x else 0 for x in m.groups())
    parts = [f"{d} d" if d else "", f"{h} h" if h else "", f"{mi} min" if mi else "",
             f"{sec} s" if sec else ""]
    return " ".join(p for p in parts if p)


def _address(a) -> str:
    if isinstance(a, dict):
        bits = [_s(a.get(k)) for k in ("streetAddress", "addressLocality", "addressRegion",
                                       "postalCode", "addressCountry")]
        return ", ".join(b for b in bits if b)
    return _s(a)


def _salary(b) -> str:
    if not isinstance(b, dict):
        return _s(b)
    v = b.get("value")
    cur = _s(b.get("currency"))
    if isinstance(v, dict):
        lo, hi, one, unit = (_s(v.get(k)) for k in ("minValue", "maxValue", "value", "unitText"))
        amount = f"{lo} to {hi}" if lo and hi else (lo or hi or one)
        return " ".join(x for x in (amount, cur, f"per {unit.lower()}" if unit else "") if x)
    return " ".join(x for x in (_s(v), cur) if x)


def _steps(v) -> list[str]:
    """Recipe instructions: strings, HowToStep, HowToSection (nested)."""
    out: list[str] = []
    if isinstance(v, str):
        parts = [p for p in re.split(r"\n+|(?<=\.)\s+(?=[A-Z])", v) if p.strip()]
        return [_clean(p) for p in parts]
    for x in v if isinstance(v, list) else [v]:
        if isinstance(x, str):
            out.append(_clean(x))
        elif isinstance(x, dict):
            if "itemListElement" in x:
                out += _steps(x["itemListElement"])
            elif (t := _s(x.get("text")) or _s(x.get("name"))):
                out.append(t)
    return [s for s in out if s]


@dataclass
class Record:
    """One entity ready for the note: label, shape, fields (Label, value), list items and any body text."""

    kind: str                       # recipe | job | product | event | book | movie | place | course | software | article
    label: str                      # "Recipe", "Job posting" ... shown as "Read as"
    shape: str                      # recipe | record | "" for an article
    name: str = ""
    fields: list[tuple[str, str]] = field(default_factory=list)
    ingredients: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    body: str = ""                  # articleBody / description (long text the model may read)

    def complete(self) -> bool:
        """Enough to write the whole note without a model."""
        if self.kind == "recipe":
            return len(self.ingredients) >= 2 and len(self.steps) >= 2
        return self.shape == "record" and len(self.fields) >= 3 and len(self.body) <= 600


def _add(fields, label, value):
    if value:
        fields.append((label, value))


def _recipe(e):
    r = Record("recipe", "Recipe", "recipe", _s(e.get("name")))
    _add(r.fields, "Servings", _s(e.get("recipeYield")))
    for lab, k in (("Prep time", "prepTime"), ("Cook time", "cookTime"), ("Total time", "totalTime")):
        _add(r.fields, lab, duration(e.get(k)))
    _add(r.fields, "Category", _s(e.get("recipeCategory")))
    _add(r.fields, "Cuisine", _s(e.get("recipeCuisine")))
    nutrition = e.get("nutrition")
    _add(r.fields, "Calories", _s(nutrition.get("calories")) if isinstance(nutrition, dict) else "")
    _add(r.fields, "Author", _s(e.get("author")))
    r.ingredients = [i for i in (_s(x) for x in e.get("recipeIngredient") or []) if i]
    r.steps = _steps(e.get("recipeInstructions") or [])
    return r


def _first(v):
    return v[0] if isinstance(v, list) and v else v


def _job(e):
    r = Record("job", "Job posting", "record", _s(e.get("title")))
    _add(r.fields, "Role", _s(e.get("title")))
    _add(r.fields, "Company", _s(e.get("hiringOrganization")))
    place = _first(e.get("jobLocation"))
    loc = _address(place.get("address")) if isinstance(place, dict) else ""
    if "TELECOMMUTE" in _s(e.get("jobLocationType")).upper():
        loc = f"Remote, {loc}" if loc else "Remote"
    _add(r.fields, "Location", loc)
    _add(r.fields, "Pay", _salary(e.get("baseSalary")))
    _add(r.fields, "Type", _s(e.get("employmentType")))
    _add(r.fields, "Posted", _s(e.get("datePosted")))
    _add(r.fields, "Deadline", _s(e.get("validThrough")))
    _add(r.fields, "Skills", _s(e.get("skills")))
    r.body = _s(e.get("description"))
    return r


def _product(e):
    r = Record("product", "Product", "record", _s(e.get("name")))
    _add(r.fields, "Name", _s(e.get("name")))
    _add(r.fields, "Brand", _s(e.get("brand")))
    offer = _first(e.get("offers"))
    if isinstance(offer, dict):
        price = " ".join(x for x in (_s(offer.get("price") or offer.get("lowPrice")),
                                     _s(offer.get("priceCurrency"))) if x)
        _add(r.fields, "Price", price)
        _add(r.fields, "Availability", _s(offer.get("availability")).rsplit("/", 1)[-1])
    rating = e.get("aggregateRating")
    if isinstance(rating, dict):
        _add(r.fields, "Rating", " of 5 from ".join(
            x for x in (_s(rating.get("ratingValue")),
                        _s(rating.get("reviewCount") or rating.get("ratingCount"))) if x))
    r.body = _s(e.get("description"))
    return r


def _event(e):
    r = Record("event", "Event", "record", _s(e.get("name")))
    _add(r.fields, "Event", _s(e.get("name")))
    _add(r.fields, "Starts", _s(e.get("startDate")))
    _add(r.fields, "Ends", _s(e.get("endDate")))
    loc = _first(e.get("location"))
    if isinstance(loc, dict):
        _add(r.fields, "Where", ", ".join(x for x in (_s(loc.get("name")), _address(loc.get("address")))
                                          if x))
    else:
        _add(r.fields, "Where", _s(loc))
    _add(r.fields, "Organizer", _s(e.get("organizer")))
    r.body = _s(e.get("description"))
    return r


def _creative(kind, label):
    def build(e):
        r = Record(kind, label, "record", _s(e.get("name")))
        _add(r.fields, "Title", _s(e.get("name")))
        _add(r.fields, "Author" if kind == "book" else "Director",
             _s(e.get("author") if kind == "book" else e.get("director")))
        _add(r.fields, "Published", _s(e.get("datePublished") or e.get("dateCreated")))
        _add(r.fields, "Genre", _s(e.get("genre")))
        _add(r.fields, "Pages", _s(e.get("numberOfPages")))
        _add(r.fields, "Length", duration(e.get("duration")))
        _add(r.fields, "ISBN", _s(e.get("isbn")))
        if kind == "movie":
            cast = e.get("actor")
            _add(r.fields, "Cast", ", ".join(_s(a) for a in cast[:6]) if isinstance(cast, list)
                 else _s(cast))
        r.body = _s(e.get("description"))
        return r
    return build


def _place(e):
    r = Record("place", "Place", "record", _s(e.get("name")))
    _add(r.fields, "Name", _s(e.get("name")))
    _add(r.fields, "Address", _address(e.get("address")))
    _add(r.fields, "Phone", _s(e.get("telephone")))
    _add(r.fields, "Hours", _s(e.get("openingHours")))
    _add(r.fields, "Price range", _s(e.get("priceRange")))
    _add(r.fields, "Cuisine", _s(e.get("servesCuisine")))
    r.body = _s(e.get("description"))
    return r


def _course(e):
    r = Record("course", "Course", "record", _s(e.get("name")))
    _add(r.fields, "Course", _s(e.get("name")))
    _add(r.fields, "Provider", _s(e.get("provider")))
    r.body = _s(e.get("description"))
    return r


def _software(e):
    r = Record("software", "Software", "record", _s(e.get("name")))
    _add(r.fields, "Name", _s(e.get("name")))
    _add(r.fields, "Category", _s(e.get("applicationCategory")))
    _add(r.fields, "Platform", _s(e.get("operatingSystem")))
    _add(r.fields, "Language", _s(e.get("programmingLanguage")))
    _add(r.fields, "Repository", _s(e.get("codeRepository")))
    offer = _first(e.get("offers"))
    if isinstance(offer, dict):
        _add(r.fields, "Price", " ".join(x for x in (_s(offer.get("price")),
                                                     _s(offer.get("priceCurrency"))) if x))
    r.body = _s(e.get("description"))
    return r


def _article(e):
    r = Record("article", "Article", "", _s(e.get("headline") or e.get("name")))
    r.body = _s(e.get("articleBody"))
    return r


_BUILDERS = [
    ({"Recipe"}, _recipe), ({"JobPosting"}, _job), ({"Product"}, _product),
    ({"Event"}, _event), ({"Book"}, _creative("book", "Book")),
    ({"Movie", "TVSeries"}, _creative("movie", "Film or show")),
    ({"LocalBusiness", "Restaurant", "Place", "CafeOrCoffeeShop", "Hotel", "TouristAttraction",
      "FoodEstablishment", "Store"}, _place),
    ({"Course"}, _course),
    ({"SoftwareApplication", "SoftwareSourceCode", "MobileApplication", "WebApplication"}, _software),
    ({"Article", "NewsArticle", "BlogPosting", "TechArticle", "Report"}, _article),
]


def best_record(entities: list[dict]) -> Record | None:
    """The most useful recognised entity: records and recipes first, an article only for its body."""
    found: list[Record] = []
    for e in entities:
        t = _types(e)
        for kinds, build in _BUILDERS:
            if t & kinds:
                found.append(build(e))
                break
    ranked = [r for r in found if r.kind != "article"] or found
    ranked = [r for r in ranked if r.fields or r.ingredients or r.steps or r.body]
    return max(ranked, key=lambda r: (len(r.fields) + len(r.ingredients) + len(r.steps),
                                      len(r.body)), default=None)


def render(r: Record) -> str:
    """The entity as plain labelled text: this is what gets stored and cited."""
    lines = [f"{r.label}: {r.name}"] if r.name and r.kind != "article" else []
    lines += [f"{lab}: {val}" for lab, val in r.fields]
    if r.ingredients:
        lines += ["Ingredients:"] + [f"- {i}" for i in r.ingredients]
    if r.steps:
        lines += ["Steps:"] + [f"{n}. {s}" for n, s in enumerate(r.steps, 1)]
    if r.body and r.kind != "article":
        lines.append(f"Description: {r.body}")
    return "\n".join(lines)


def units(r: Record) -> list[dict]:
    """Note units from the entity (their text is quoted from `render`'s output)."""
    out = [{"type": "field", "text": f"{lab}: {val}"} for lab, val in r.fields]
    out += [{"type": "ingredient", "text": i} for i in r.ingredients]
    out += [{"type": "step", "text": s} for s in r.steps]
    return out
