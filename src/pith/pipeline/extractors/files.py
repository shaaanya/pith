"""Deterministic file types: data tables, calendars, contacts, emails. Code reads the format; for the first
three no model is called (`structured.complete`), and the note's facts are quoted from the stored text so they
pass the normal verification. An email's body still goes to the model, its headers are added as facts."""
from __future__ import annotations

import csv
import email
import email.policy
import io
import json
import re

from pith.domain import dates
from pith.pipeline.extractors.base import Extracted, ExtractCtx, NeedsClarificationError, register
from pith.pipeline.htmltext import extract_main

SAMPLE_ROWS = 5
MAX_COLUMNS = 40
MAX_ITEMS = 100  # events / contacts kept


def _read(ctx: ExtractCtx) -> str:
    row = ctx.row
    sha = row["blob_sha256"]
    if not sha:
        return row["payload_text"] or ""
    path = ctx.blobs.path(sha)
    if path.stat().st_size > ctx.cfg.max_fetch_bytes:
        raise NeedsClarificationError(f"file larger than max_fetch_bytes ({ctx.cfg.max_fetch_bytes})")
    return path.read_bytes().decode("utf-8-sig", errors="replace").replace("\x00", "")


def _out(ctx, ct, title, text, units, label, complete, author=None, sections=None):
    if not text.strip():
        raise NeedsClarificationError("empty file: nothing to extract", pasteable=True)
    meta = {"shape": "record", "structured": {"units": units, "complete": complete, "label": label}}
    return Extracted(title or ctx.row["original_filename"] or label, author, ctx.row["canonical_url"], ct,
                     text, sections=sections, metadata=meta, original_sha=ctx.row["blob_sha256"])


def _field(label: str, value: str) -> dict:
    return {"type": "field", "text": f"{label}: {value}"}


# ---- data -------------------------------------------------------------------------------

def _cell(v) -> str:
    return json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)


def _from_records(recs, fmt):
    cols: list[str] = []
    for r in recs[:200]:
        for k in (r if isinstance(r, dict) else {}):
            if k not in cols and len(cols) < MAX_COLUMNS:
                cols.append(k)
    sample = [[_cell(r.get(c, "")) if isinstance(r, dict) else _cell(r) for c in cols]
              for r in recs[:SAMPLE_ROWS]]
    return cols, sample, len(recs), fmt


def _rows(name: str, raw: str) -> tuple[list[str], list[list], int, str]:
    """(columns, sample rows, total rows, format) for csv/tsv/json/jsonl."""
    ext = (name or "").rsplit(".", 1)[-1].lower()
    if ext in ("jsonl", "ndjson"):
        return _from_records([json.loads(ln) for ln in raw.splitlines() if ln.strip()], "jsonl")
    if ext == "json":
        data = json.loads(raw)
        if isinstance(data, dict):
            cols = list(data)[:MAX_COLUMNS]
            return cols, [[_cell(data[c]) for c in cols]], 1, "json object"
        if isinstance(data, list):
            return _from_records(data, "json array")
        raise ValueError("json scalar")
    delim = "\t" if ext == "tsv" else ","
    if ext != "tsv" and raw[:4096].count("\n") > 1:
        try:
            delim = csv.Sniffer().sniff(raw[:4096], ",;\t|").delimiter
        except csv.Error:
            pass
    rows = [r for r in csv.reader(io.StringIO(raw), delimiter=delim) if any(c.strip() for c in r)]
    if not rows:
        raise ValueError("no rows")
    return ([c.strip() for c in rows[0]][:MAX_COLUMNS], [r[:MAX_COLUMNS] for r in rows[1:1 + SAMPLE_ROWS]],
            len(rows) - 1, "tsv" if ext == "tsv" else "csv")


@register("data")
def extract_data(ctx: ExtractCtx) -> Extracted:
    """csv / tsv / json / jsonl -> format, row count, columns and first rows (no model)."""
    raw = _read(ctx)
    name = ctx.row["original_filename"] or ""
    try:
        cols, sample, total, fmt = _rows(name, raw)
    except (ValueError, csv.Error) as e:
        raise NeedsClarificationError(f"could not read this as a data table ({e}); paste the part you need",
                                      pasteable=True) from e
    lines = [f"Format: {fmt}", f"Rows: {total}", f"Columns: {', '.join(cols)}"]
    units = [_field("Format", fmt), _field("Rows", str(total)), _field("Columns", ", ".join(cols))]
    for i, r in enumerate(sample, 1):
        row = ", ".join(f"{c}={v}" for c, v in zip(cols, r))
        lines.append(f"Row {i}: {row}")
        if i == 1:
            units.append(_field("First row", row))
    return _out(ctx, "data", name, "\n".join(lines), units, "Data file", True)


# ---- calendar / contacts ----------------------------------------------------------------

def _props(raw: str, component: str) -> list[dict[str, str]]:
    """iCalendar/vCard blocks as {NAME: value} (lines unfolded, parameters dropped, first value wins)."""
    text = re.sub(r"\n[ \t]", "", raw.replace("\r\n", "\n"))
    out = []
    for m in re.finditer(rf"BEGIN:{component}\n(.*?)\nEND:{component}", text, re.S | re.I):
        d: dict[str, str] = {}
        for ln in m.group(1).split("\n"):
            name, _, val = ln.partition(":")
            key = name.split(";")[0].upper()
            if key and key not in d and val.strip():
                d[key] = val.replace("\\n", " ").replace("\\,", ",").replace("\\;", ";").strip()
        out.append(d)
    return out


def _when(v: str) -> str:
    m = re.match(r"^(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2}))?", v)
    if not m:
        return v
    y, mo, d, h, mi = m.groups()
    return f"{y}-{mo}-{d}" + (f" {h}:{mi}" if h else "")


_FREQ = {"DAILY": "daily", "WEEKLY": "weekly", "MONTHLY": "monthly", "YEARLY": "yearly"}


def _repeats(rule: str) -> str:
    """RRULE as words ("FREQ=WEEKLY;BYDAY=MO,WE;COUNT=10" -> "repeats weekly on MO, WE, 10 times").
    Not expanded into occurrences."""
    parts = dict(p.split("=", 1) for p in rule.split(";") if "=" in p)
    out = f"repeats {_FREQ.get(parts.get('FREQ', ''), parts.get('FREQ', '').lower() or 'regularly')}"
    if parts.get("INTERVAL", "1") != "1":
        unit = {"DAILY": "days", "WEEKLY": "weeks", "MONTHLY": "months", "YEARLY": "years"}
        out = f"repeats every {parts['INTERVAL']} {unit.get(parts.get('FREQ', ''), 'periods')}"
    if parts.get("BYDAY"):
        out += " on " + parts["BYDAY"].replace(",", ", ")
    if parts.get("COUNT"):
        out += f", {parts['COUNT']} times"
    if parts.get("UNTIL"):
        out += f", until {_when(parts['UNTIL'])}"
    return out


@register("calendar")
def extract_calendar(ctx: ExtractCtx) -> Extracted:
    """.ics -> one line per event: what, when, where (no model)."""
    events = _props(_read(ctx), "VEVENT")[:MAX_ITEMS]
    if not events:
        raise NeedsClarificationError("no events found in this calendar file")
    lines, units = [], []
    for e in events:
        what = e.get("SUMMARY", "Event")
        when = ""
        if e.get("DTSTART"):
            when = _when(e["DTSTART"]) + (f" to {_when(e['DTEND'])}" if e.get("DTEND") else "")
        rule = _repeats(e["RRULE"]) if e.get("RRULE") else ""
        value = " · ".join(x for x in (when, e.get("LOCATION", ""), rule) if x) or "no time given"
        lines.append(f"{what}: {value}" + (f"\n  {e['DESCRIPTION']}" if e.get("DESCRIPTION") else ""))
        units.append(_field(what, value))
    return _out(ctx, "calendar", ctx.row["original_filename"], "\n".join(lines), units, "Calendar", True)


@register("contact")
def extract_contact(ctx: ExtractCtx) -> Extracted:
    """.vcf -> one line per contact: name, organisation, phone, email (no model)."""
    cards = _props(_read(ctx), "VCARD")[:MAX_ITEMS]
    if not cards:
        raise NeedsClarificationError("no contacts found in this file")
    lines, units = [], []
    for c in cards:
        name = c.get("FN") or c.get("N", "").replace(";", " ").strip() or "Contact"
        bits = [c.get(k, "") for k in ("ORG", "TITLE", "TEL", "EMAIL", "URL")]
        value = ", ".join(b.replace(";", " ").strip() for b in bits if b) or "no details"
        lines.append(f"{name}: {value}")
        units.append(_field(name, value))
    return _out(ctx, "contact", ctx.row["original_filename"], "\n".join(lines), units, "Contact", True)


# ---- email ------------------------------------------------------------------------------

@register("email")
def extract_email(ctx: ExtractCtx) -> Extracted:
    """.eml -> headers as facts + the body (the model reads the body)."""
    msg = email.message_from_string(_read(ctx), policy=email.policy.default)
    part = msg.get_body(preferencelist=("plain", "html"))
    body = part.get_content() if part is not None else ""
    if part is not None and part.get_content_type() == "text/html":
        body = extract_main(body, "")[1]
    body = body.replace("\r\n", "\n").strip()
    heads = [(lab, str(msg[lab]).strip()) for lab in ("From", "To", "Date", "Subject") if msg[lab]]
    attach = [p.get_filename() for p in msg.iter_attachments() if p.get_filename()]
    if attach:
        heads.append(("Attachments", ", ".join(attach)))
    if not body and not heads:
        raise NeedsClarificationError("could not read this email")
    head_text = "\n".join(f"{k}: {v}" for k, v in heads)
    units = [_field(k, v) for k, v in heads if k in ("From", "Date", "Subject")]
    ex = _out(ctx, "email", str(msg["Subject"] or "") or None, f"{head_text}\n\n{body}".strip(), units, "Email",
              False, author=str(msg["From"] or "") or None,
              sections=[("headers", head_text), ("body", body)] if body else None)
    ex.metadata["shape"] = None
    ex.metadata["dates"] = dates.pack(dates.make(str(msg["Date"] or ""), "email:Date"))
    return ex
