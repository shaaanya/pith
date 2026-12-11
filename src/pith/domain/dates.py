"""Dates a source states about itself: published and modified, kept apart from when Pith saved it.

A date is `{"value": ISO text, "precision": "year"|"month"|"day", "source": tag}`. `value` is cut to
its precision ("2019", "2019-03", "2019-03-04"), so a year is never shown as a day. Anything that does
not parse as a real calendar date, lies in the future or is a known default (1970-01-01) is dropped:
an unknown date stays unknown, and no text from a page ever reaches a prompt except as digits.
"""
import datetime as dt
import email.utils
import json
import re

PRECISIONS = ("year", "month", "day")
_ISO = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2})(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?)?)?$")
_COMPACT = re.compile(r"^(\d{4})(\d{2})(\d{2})$")  # yt-dlp upload_date
_PDF = re.compile(r"^D:(\d{4})(?:(\d{2})(?:(\d{2}))?)?")  # PDF date string, trailing time ignored
_MIN_YEAR = 1000
_EPOCH_DEFAULT = "1970-01-01"
DYNAMIC_WINDOW_DAYS = 1  # a Last-Modified this close to the fetch is the server's clock, not the page's


def _today(now: dt.datetime | None) -> dt.date:
    return (now or dt.datetime.now(dt.UTC)).date()


def _build(y, m, d, now) -> tuple[str, str] | None:
    """(value, precision) for year/month/day parts (m and d may be None), else None."""
    try:
        year = int(y)
        month = int(m) if m is not None else None
        day = int(d) if d is not None else None
        probe = dt.date(year, 1 if month is None else month, 1 if day is None else day)
    except (TypeError, ValueError):
        return None
    if year < _MIN_YEAR or probe > _today(now) + dt.timedelta(days=1):
        return None
    if day is not None:
        value, precision = probe.isoformat(), "day"
    elif month is not None:
        value, precision = f"{year:04d}-{month:02d}", "month"
    else:
        value, precision = f"{year:04d}", "year"
    return None if value == _EPOCH_DEFAULT else (value, precision)


def parse(raw, now: dt.datetime | None = None) -> tuple[str, str] | None:
    """(value, precision) from an ISO date or datetime, YYYYMMDD, a PDF date, an RFC 2822 date, a
    datetime or an epoch number; None when it is not a real date."""
    if isinstance(raw, dt.datetime):
        return _build(raw.year, raw.month, raw.day, now)
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        try:
            t = dt.datetime.fromtimestamp(raw, dt.UTC)
        except (OverflowError, OSError, ValueError):
            return None
        return _build(t.year, t.month, t.day, now)
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    for pat in (_ISO, _COMPACT, _PDF):
        m = pat.match(s)
        if m:
            return _build(*m.groups(), now)
    try:
        t = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        return None
    return _build(t.year, t.month, t.day, now)


def make(raw, source: str, now: dt.datetime | None = None) -> dict | None:
    """One stored date, or None when `raw` is not a real date. `source` names where it was read."""
    got = parse(raw, now)
    return {"value": got[0], "precision": got[1], "source": source} if got else None


def pack(published: dict | None = None, modified: dict | None = None) -> dict | None:
    """The `dates` mapping an extractor reports; None when it knows neither."""
    out = {k: v for k, v in (("published", published), ("modified", modified)) if v}
    return out or None


def dumps(dates: dict | None) -> str | None:
    """Column text for `sources.dates_json`; None (NULL) when nothing is known."""
    return json.dumps(dates, sort_keys=True) if dates else None


def loads(text: str | None) -> dict:
    """The stored mapping with only well-formed entries; {} when absent or damaged."""
    try:
        raw = json.loads(text) if text else {}
    except ValueError:
        return {}
    out = {}
    for k in ("published", "modified"):
        d = raw.get(k) if isinstance(raw, dict) else None
        got = parse(d.get("value")) if isinstance(d, dict) else None
        if got:  # value and precision come from the parse, never from the stored text
            out[k] = {"value": got[0], "precision": got[1],
                      "source": re.sub(r"[^\w:.-]", "", str(d.get("source") or ""))[:40]}
    return out


def http_modified(raw: str | None, now: dt.datetime | None = None) -> dict | None:
    """A Last-Modified header as a modified date, unless it is within a day of the fetch: servers
    answer dynamic pages with their own clock, which says nothing about the page."""
    got = parse(raw, now)
    if not got or got[1] != "day":
        return None
    if _today(now) - dt.date.fromisoformat(got[0]) <= dt.timedelta(days=DYNAMIC_WINDOW_DAYS):
        return None
    return {"value": got[0], "precision": "day", "source": "http_last_modified"}


def _start(value: str, precision: str) -> dt.date:
    y, m, d = (value.split("-") + ["1", "1"])[:3]
    return dt.date(int(y), int(m), int(d))


def ago(value: str, precision: str, now: dt.datetime | None = None) -> str:
    """Plain age: 'today', '5 days ago', '9 months ago', 'about 7 years ago' (year-only dates are
    approximate). No judgement about whether the age matters."""
    days = (_today(now) - _start(value, precision)).days
    if days < 0:
        return "date is after today"
    if precision == "year":
        years = _today(now).year - int(value)
        return "this year" if years == 0 else f"about {years} year{'s' * (years != 1)} ago"
    if days == 0:
        return "today"
    if days < 60:
        return f"{days} day{'s' * (days != 1)} ago"
    months = days // 30
    if months < 24:
        return f"{months} months ago"
    return f"{days // 365} years ago"
