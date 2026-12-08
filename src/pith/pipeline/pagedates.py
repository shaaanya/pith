"""Published and modified dates a web page declares about itself: meta tags first, then JSON-LD.

A page with several different dates in its structured data (a listing, a page of reviews) gives no
date from it: only a date that can be tied to the page is kept."""
from pith.domain import dates

# in order of preference; htmltext.DATE_META must list every name used here
_PUBLISHED_META = ("article:published_time", "og:article:published_time", "citation_publication_date",
                   "citation_date", "dc.date.issued", "dcterms.issued")
_MODIFIED_META = ("article:modified_time", "og:article:modified_time", "og:updated_time")
_WORK_TYPES = {"webpage", "recipe", "videoobject", "book", "movie", "creativework", "course",
               "dataset", "report"}


def _is_work(entity: dict) -> bool:
    """Types that describe the page's own content (an article, a recipe), not a review or comment."""
    kinds = entity.get("@type")
    kinds = kinds if isinstance(kinds, list) else [kinds]
    return any(isinstance(k, str) and (k.lower() in _WORK_TYPES or k.lower().endswith(("article", "posting")))
               for k in kinds)


def _from_meta(meta: dict, names, now) -> dict | None:
    for name in names:
        got = dates.make(meta.get(name), f"meta:{name}", now)
        if got:
            return got
    return None


def _from_ld(entities: list[dict], key: str, now) -> dict | None:
    found = {}
    for e in entities:
        if _is_work(e) and e.get(key):
            got = dates.make(e[key], f"json-ld:{key}", now)
            if got:
                found[got["value"]] = got
    return next(iter(found.values())) if len(found) == 1 else None


def from_page(meta: dict, entities: list[dict], now=None) -> dict | None:
    """`dates.pack` of the page's published and modified dates, None when it declares neither."""
    return dates.pack(
        _from_meta(meta, _PUBLISHED_META, now) or _from_ld(entities, "datePublished", now),
        _from_meta(meta, _MODIFIED_META, now) or _from_ld(entities, "dateModified", now))
