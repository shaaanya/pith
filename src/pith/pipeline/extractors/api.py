"""Threads, Q&A and repositories through each site's own public API (no keys, no relay).

The HTML of these sites is script-driven and unusable; their public JSON is stable. Every extractor here
falls back to the plain web extractor when the API refuses (403/404/429 quota), answers something we do not
recognise, or the host is not what its URL suggested (a Mastodon-looking path on any other site). A rate limit
is therefore never a retryable error. All requests go through `web.fetch`, so the netguard rules apply."""
from __future__ import annotations

import base64
import binascii
import html as htmllib
import json
import re
from urllib.parse import quote, urlparse

from pith import netguard
from pith.pipeline.extractors import web
from pith.pipeline.extractors.base import Extracted, ExtractCtx, register

MAX_POSTS = 40       # replies kept per thread
MAX_POST_CHARS = 1500
MAX_README = 12000
HN_API = "https://hn.algolia.com/api/v1/items/"
BSKY_API = "https://public.api.bsky.app/xrpc/app.bsky.feed.getPostThread"
SE_API = "https://api.stackexchange.com/2.3/questions/"
GH_API = "https://api.github.com/repos/"
X_OEMBED = "https://publish.twitter.com/oembed"

_PRE = re.compile(r"<pre\b[^>]*>(.*?)</pre>", re.I | re.S)
_BREAK = re.compile(r"</?(?:p|br|li|ul|ol|div|h\d|blockquote)\b[^>]*>", re.I)
_TAG = re.compile(r"<[^>]+>")


def text_of(markup: str | None) -> str:
    """Comment/answer HTML as plain text; <pre> blocks become fenced code kept exactly."""
    out, last = [], 0
    s = markup or ""
    for m in _PRE.finditer(s):
        out.append(_plain(s[last:m.start()]))
        out.append("\n```\n" + htmllib.unescape(_TAG.sub("", m.group(1))).strip("\n") + "\n```\n")
        last = m.end()
    out.append(_plain(s[last:]))
    return re.sub(r"\n{3,}", "\n\n", "".join(out)).strip()


def _plain(s: str) -> str:
    s = htmllib.unescape(_TAG.sub("", _BREAK.sub("\n", s)))
    return "\n".join(re.sub(r"[ \t]+", " ", ln).strip() for ln in s.splitlines()).strip("\n")


def _get(ctx: ExtractCtx, url: str):
    """(parsed JSON, raw bytes) or None when the API does not give a usable answer."""
    try:
        res = web.fetch(url, max_bytes=ctx.cfg.max_fetch_bytes, untrusted=netguard.untrusted(ctx.row),
                        public_only=ctx.cfg.public_only_fetch)
        if res.status >= 400:
            return None
        return json.loads(res.body.decode("utf-8", "replace")), res.body
    except (ValueError, OSError, RuntimeError):
        return None


def _url(ctx: ExtractCtx) -> str:
    return (ctx.row["payload_text"] or "").strip() or ctx.row["canonical_url"] or ""


def _clip(s: str) -> str:
    s = s.strip()
    return s if len(s) <= MAX_POST_CHARS else s[:MAX_POST_CHARS].rsplit(" ", 1)[0] + " ..."


def _done(title, author, url, ct, sections, raw, ctx, **meta):
    sections = [(loc, body) for loc, body in sections if body.strip()]
    return Extracted(title, author, url, ct, "\n\n".join(b for _, b in sections), sections=sections,
                     metadata=meta, original_sha=ctx.blobs.put_bytes(raw))


# ---- threads -----------------------------------------------------------------------------

def _hn(ctx, url, p):
    m = re.search(r"(?:^|&)id=(\d+)", p.query)
    got = m and _get(ctx, HN_API + m.group(1))
    if not got or not isinstance(got[0], dict) or not got[0].get("id"):
        return None
    item, raw = got
    flat: list[tuple[str, str]] = []

    def walk(node, depth):
        for c in node.get("children") or []:
            body = text_of(c.get("text"))
            if body and len(flat) < MAX_POSTS:
                flat.append((c.get("author") or "?", body))
            if depth < 2:
                walk(c, depth + 1)
    walk(item, 0)
    head = f"# {item.get('title') or ''}".strip()
    if item.get("url"):
        head += f"\n{item['url']}"
    if item.get("text"):
        head += "\n\n" + text_of(item["text"])
    sections = [("post", head)] + [(f"comment={i}", f"{a}: {_clip(b)}") for i, (a, b) in enumerate(flat, 1)]
    return _done(item.get("title") or "Hacker News thread", item.get("author"), url, "thread",
                 sections, raw, ctx, site="hn")


def _bsky(ctx, url, p):
    m = re.match(r"^/profile/([^/]+)/post/([A-Za-z0-9]+)", p.path)
    if not m:
        return None
    uri = f"at://{m.group(1)}/app.bsky.feed.post/{m.group(2)}"
    got = _get(ctx, f"{BSKY_API}?uri={quote(uri, safe='')}&depth=6")
    root = got and isinstance(got[0], dict) and got[0].get("thread")
    if not root or not root.get("post"):
        return None
    raw = got[1]
    flat: list[tuple[str, str]] = []

    def walk(node):
        replies = [r for r in node.get("replies") or [] if r.get("post")]
        for r in sorted(replies, key=lambda r: -(r["post"].get("likeCount") or 0)):
            if len(flat) < MAX_POSTS:
                post = r["post"]
                flat.append((post["author"].get("handle", "?"), (post.get("record") or {}).get("text", "")))
            walk(r)
    walk(root)
    post = root["post"]
    who = post["author"].get("handle", "?")
    sections = [("post", f"{who}: {(post.get('record') or {}).get('text', '')}")]
    sections += [(f"reply={i}", f"{a}: {_clip(t)}") for i, (a, t) in enumerate(flat, 1)]
    return _done(f"Post by {who}", who, url, "thread", sections, raw, ctx, site="bluesky")


def _mastodon(ctx, url, p):
    m = re.match(r"^/@[^/]+/(\d+)", p.path)
    if not m:
        return None
    u = urlparse(url)
    base = f"{u.scheme}://{u.netloc}/api/v1/statuses/{m.group(1)}"
    got = _get(ctx, base)
    if not got or not isinstance(got[0], dict) or "content" not in got[0] or "account" not in got[0]:
        return None
    st, raw = got
    more = _get(ctx, base + "/context")
    replies = [r for r in (more[0].get("descendants") if more and isinstance(more[0], dict) else None) or []
               if isinstance(r, dict) and r.get("content")]
    who = st["account"].get("acct", "?")
    sections = [("post", f"{who}: {text_of(st['content'])}")]
    for i, r in enumerate(replies[:MAX_POSTS], 1):
        sections.append((f"reply={i}", f"{r.get('account', {}).get('acct', '?')}: "
                                       f"{_clip(text_of(r['content']))}"))
    return _done(f"Post by {who}", who, url, "thread", sections, raw, ctx, site="mastodon")


def _x(ctx, url, p):
    got = _get(ctx, f"{X_OEMBED}?omit_script=1&url={quote(url, safe='')}")
    if not got or not isinstance(got[0], dict) or not got[0].get("html"):
        return None
    text = text_of(got[0]["html"])
    who = got[0].get("author_name") or "?"
    if len(text) < 10:
        return None
    return _done(f"Post by {who}", who, url, "thread", [("post", f"{who}: {text}")], got[1], ctx, site="x",
                 partial="X replies need a login: only this post was read, paste the thread to include the rest")


@register("thread")
def extract_thread(ctx: ExtractCtx) -> Extracted:
    """HN / Bluesky / X / Mastodon thread -> post + top replies, each attributed; else the plain page."""
    url = _url(ctx)
    p = urlparse(url)
    host = (p.hostname or "").lower().removeprefix("www.")
    pick = (_hn if host == "news.ycombinator.com" else _bsky if host == "bsky.app"
            else _x if host in ("x.com", "twitter.com", "mobile.twitter.com") else _mastodon)
    return pick(ctx, url, p) or web.extract(ctx)


# ---- Q&A ---------------------------------------------------------------------------------

def _site(host: str) -> str:
    """Stack Exchange `site` parameter for a host."""
    host = host.removeprefix("www.")
    if host.endswith(".stackexchange.com"):
        return host[: -len(".stackexchange.com")]
    return host if host == "mathoverflow.net" else host.split(".")[0]


@register("qa")
def extract_qa(ctx: ExtractCtx) -> Extracted:
    """Stack Exchange question + accepted/top answers (code kept verbatim); else the plain page."""
    url = _url(ctx)
    p = urlparse(url)
    m = re.match(r"^/(?:q|questions)/(\d+)", p.path)
    if not m:
        return web.extract(ctx)
    site = _site((p.hostname or "").lower())
    q = _get(ctx, f"{SE_API}{m.group(1)}?site={site}&filter=withbody")
    items = q and isinstance(q[0], dict) and q[0].get("items")
    a = items and _get(ctx, f"{SE_API}{m.group(1)}/answers?site={site}&filter=withbody&sort=votes&pagesize=5")
    answers = a and isinstance(a[0], dict) and a[0].get("items")
    if not items or not answers:
        return web.extract(ctx)
    question = items[0]
    title = htmllib.unescape(question.get("title") or "")
    sections = [("question", f"# {title}\n\n{text_of(question.get('body'))}")]
    ordered = sorted(answers, key=lambda x: (not x.get("is_accepted"), -(x.get("score") or 0)))
    for i, ans in enumerate(ordered, 1):
        tag = "Accepted answer" if ans.get("is_accepted") else f"Answer (score {ans.get('score', 0)})"
        sections.append((f"answer={i}", f"{tag}:\n\n{text_of(ans.get('body'))}"))
    return _done(title, None, url, "qa", sections, q[1] + a[1], ctx, site=site)


# ---- repositories ------------------------------------------------------------------------

@register("repo")
def extract_repo(ctx: ExtractCtx) -> Extracted:
    """GitHub repository -> labelled facts + README; else the plain page."""
    url = _url(ctx)
    parts = [x for x in urlparse(url).path.split("/") if x]
    if len(parts) < 2:
        return web.extract(ctx)
    name = f"{parts[0]}/{parts[1].removesuffix('.git')}"
    got = _get(ctx, GH_API + name)
    if not got or not isinstance(got[0], dict) or not got[0].get("full_name"):
        return web.extract(ctx)
    repo, raw = got
    spdx = (repo.get("license") or {}).get("spdx_id")
    fields = [("Repository", repo["full_name"]), ("Description", repo.get("description")),
              ("Language", repo.get("language")), ("License", None if spdx == "NOASSERTION" else spdx),
              ("Stars", repo.get("stargazers_count")), ("Topics", ", ".join(repo.get("topics") or [])),
              ("Homepage", repo.get("homepage"))]
    fields = [(k, str(v)) for k, v in fields if v not in (None, "")]
    readme = ""
    rd = _get(ctx, GH_API + name + "/readme")
    if rd and isinstance(rd[0], dict) and rd[0].get("encoding") == "base64":
        try:
            readme = base64.b64decode(rd[0].get("content") or "").decode("utf-8", "replace")[:MAX_README]
        except (binascii.Error, ValueError):
            readme = ""
    sections = [("repo", "\n".join(f"{k}: {v}" for k, v in fields)), ("readme", readme.strip())]
    ex = _done(repo["full_name"], (repo.get("owner") or {}).get("login"), url, "repo", sections, raw, ctx,
               site="github")
    ex.metadata["shape"] = "record"
    ex.metadata["structured"] = {"units": [{"type": "field", "text": f"{k}: {v}"} for k, v in fields],
                                 "complete": False, "label": "Repository"}
    return ex
