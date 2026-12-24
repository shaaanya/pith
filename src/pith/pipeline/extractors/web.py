"""Web page and Reddit extractor: fetches the URL as submitted, caps size, refuses odd schemes."""

from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlparse, urlunparse

from pith import netguard
from pith.domain import dates
from pith.pipeline import parsers
from pith.pipeline.extractors import netopen
from pith.pipeline.extractors import pagekind
from pith.pipeline.extractors.base import (
    EXTRACTORS,
    Extracted,
    ExtractCtx,
    NeedsClarificationError,
    RateLimited,
    register,
)
from pith.pipeline.parse_html import decode, parse_html  # pylint: disable=unused-import
from pith.pipeline.parse_limits import ParseLimits
from pith.providers.ports import ProviderError

LIMITS = ParseLimits()
FETCH_TIMEOUT = 20  # seconds per socket operation; module-level so tests can shorten it
FETCH_DEADLINE = 120  # seconds for the whole fetch, so a server trickling bytes cannot hold it
_UA = "Mozilla/5.0 (compatible; Pith/0.1; +local personal knowledge tool)"
_REDDIT_PATH = re.compile(r"^/r/[^/]+/comments/")
REDDIT_HOSTS = ("reddit.com",)  # module-level so tests can point it at the fixture server
PASTE = "login or paywall; paste the text"
WALL_STATUSES = (401, 402, 403, 429, 451)


@dataclass
class FetchResult:
    """A capped HTTP response plus the URL that finally served it."""

    status: int
    content_type: str
    body: bytes
    final_url: str
    last_modified: str | None = None


def _read_capped(resp, max_bytes: int) -> bytes:
    announced = resp.headers.get("Content-Length")
    if announced and announced.isdigit() and int(announced) > max_bytes:
        raise NeedsClarificationError(f"response larger than max_fetch_bytes ({max_bytes})")
    body = resp.read(max_bytes + 1)  # never buffers more than cap+1
    if len(body) > max_bytes:
        raise NeedsClarificationError(f"response larger than max_fetch_bytes ({max_bytes})")
    return body


def fetch(url: str, *, max_bytes: int, timeout: float | None = None,
          untrusted: bool = False, public_only: bool = False) -> FetchResult:
    """GET url (http/https only); the body is capped at max_bytes.

    untrusted (imported chat content): public addresses only. Otherwise a private target is
    allowed only when the submitted URL itself is private. Every redirect hop and the connected
    peer are re-checked, so a public host can never bounce the fetch into private space.
    public_only is stricter still: untrusted, environment proxies ignored, and the connection goes
    to the one validated address, so DNS rebinding between check and connect cannot succeed.
    """
    if urlparse(url).scheme not in ("http", "https"):
        raise ValueError(f"unsupported URL scheme: {url!r} (only http/https)")
    allow_private = not (untrusted or public_only) and netguard.private_target(url)
    policy = netopen.Policy(allow_private, pinned=public_only)
    if public_only:
        policy.addresses(netguard.url_host(url))
    else:
        netguard.check_url(url, allow_private=allow_private)
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "*/*"})
    timer = threading.Timer(FETCH_DEADLINE, policy.abort)
    timer.daemon = True
    timer.start()
    try:
        res = _get(netopen.opener(policy), req, url, max_bytes, timeout or FETCH_TIMEOUT)
    except Exception as e:
        if policy.expired:
            raise TimeoutError(f"fetch took longer than {FETCH_DEADLINE} s") from e
        raise
    finally:
        timer.cancel()
    if policy.expired:  # a cut connection can look like a short, complete body
        raise TimeoutError(f"fetch took longer than {FETCH_DEADLINE} s")
    return res


def _get(opener, req, url: str, max_bytes: int, timeout: float) -> FetchResult:
    try:
        resp = opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:  # non-2xx: still hand back status + capped body
        if 300 <= e.code < 400:  # unfollowed redirect (disallowed scheme or loop)
            raise RuntimeError(
                f"redirect refused (HTTP {e.code}) from {url}: {e.headers.get('Location')}"
            ) from e
        with e:
            return FetchResult(
                e.code, e.headers.get("Content-Type", ""), _read_capped(e, max_bytes), url
            )
    with resp:
        return FetchResult(
            resp.status,
            resp.headers.get("Content-Type", ""),
            _read_capped(resp, max_bytes),
            resp.geturl(),
            resp.headers.get("Last-Modified"),
        )


def _decode(res: FetchResult) -> str:
    m = re.search(r"charset=([\w-]+)", res.content_type)
    return decode(res.body, m.group(1) if m else None)


def _with_http_dates(metadata: dict, res: FetchResult) -> dict:
    """The page's metadata, with the Last-Modified header as its modified date when the page declares none."""
    found = metadata.get("dates") or {}
    if "modified" in found:
        return metadata
    header = dates.http_modified(res.last_modified)
    return {**metadata, "dates": dates.pack(found.get("published"), header)} if header else metadata


def _reddit(url: str, ctx: ExtractCtx) -> Extracted:
    p = urlparse(url)
    jurl = urlunparse(p._replace(path=p.path.rstrip("/") + ".json", query="", fragment=""))
    res = fetch(jurl, max_bytes=ctx.cfg.max_fetch_bytes, untrusted=netguard.untrusted(ctx.row),
                public_only=ctx.cfg.public_only_fetch)
    _check_status(res)
    data = json.loads(_decode(res))
    post = data[0]["data"]["children"][0]["data"]
    comments = [
        c["data"]
        for c in data[1]["data"]["children"]
        if c.get("kind", "t1") == "t1" and c["data"].get("body")
    ]
    comments.sort(key=lambda c: c.get("score", 0), reverse=True)
    title = post.get("title", "")
    sections = [("post", f"# {title}\n\n{post.get('selftext', '')}".strip())]
    sections += [(f"comment={i}", c["body"].strip()) for i, c in enumerate(comments[:10], 1)]
    return Extracted(
        title,
        post.get("author"),
        url,
        "web",
        "\n\n".join(t for _, t in sections),
        sections=sections,
        metadata={"subreddit": post.get("subreddit"),
                  "dates": dates.pack(dates.make(post.get("created_utc"), "reddit:created_utc"),
                                      dates.make(post.get("edited"), "reddit:edited"))},
        original_sha=ctx.blobs.put_bytes(res.body),
    )


def _check_status(res: FetchResult) -> None:
    if res.status in (401, 402, 403, 451):
        raise NeedsClarificationError(f"HTTP {res.status}: {PASTE}", pasteable=True)
    if res.status >= 400:
        raise RuntimeError(f"HTTP {res.status} fetching {res.final_url}")


@register("web")
def extract(ctx: ExtractCtx) -> Extracted:
    """Fetch the URL exactly as submitted; cite the URL that actually served the content.

    canonical_url is only the dedupe key and is never fetched or shown.
    """
    url = (ctx.row["payload_text"] or "").strip() or ctx.row["canonical_url"]
    if not url:
        raise NeedsClarificationError("web item has no URL")
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if _REDDIT_PATH.match(p.path) and any(
        host == h or host.endswith("." + h) for h in REDDIT_HOSTS
    ):
        return _reddit(url, ctx)
    res = fetch(url, max_bytes=ctx.cfg.max_fetch_bytes, untrusted=netguard.untrusted(ctx.row),
                public_only=ctx.cfg.public_only_fetch)
    if res.status in WALL_STATUSES:
        return _media(ctx, "video", NeedsClarificationError(f"HTTP {res.status}: {PASTE}", pasteable=True))
    _check_status(res)
    ct = res.content_type.split(";")[0].strip().lower()
    if ct == "application/pdf":
        raise NeedsClarificationError("URL serves a PDF; download it and submit the file")
    if ct.startswith(("video/", "audio/")):
        return _media(ctx, ct.split("/")[0])
    if ct and not (ct.startswith("text/") or ct in ("application/xhtml+xml", "application/xml")):
        raise NeedsClarificationError(
            f"URL serves {ct}, not a web page; download it and submit the file instead"
        )
    sha = ctx.blobs.put_bytes(res.body)
    m = re.search(r"charset=([\w-]+)", res.content_type)
    page = parsers.html(res.body, res.final_url, LIMITS, m.group(1) if m else None)
    if page.walled:
        return _media(ctx, "video", NeedsClarificationError(PASTE, pasteable=True))
    if pagekind.declares_video(res.body):
        try:
            return _media(ctx, "video")
        except RateLimited:
            raise
        except Exception:  # pylint: disable=broad-exception-caught  # the page's own text still reads
            pass
    return Extracted(
        page.title,
        page.author,
        res.final_url,
        "web",
        page.text,
        sections=page.sections,
        metadata=_with_http_dates(page.metadata, res),
        original_sha=sha,
    )


def _media(ctx: ExtractCtx, kind: str, unreadable: NeedsClarificationError | None = None) -> Extracted:
    """Hand the already-fetched URL to the media reader for `kind`. `unreadable` is the answer when
    the page itself gave nothing and the reader has nothing to add (none registered, it does not
    recognise the URL, or its tool is not installed); its own pasteable clarifications, rate limits
    and model failures still pass through, so a job the model could not serve is retried."""
    reader = EXTRACTORS.get(kind)
    if reader is None:
        raise unreadable or NeedsClarificationError(f"no extractor available for content type '{kind}'")
    try:
        return reader(ctx)
    except NeedsClarificationError as e:
        if unreadable is None or e.pasteable:
            raise
        raise unreadable from e
    except (RateLimited, ProviderError):
        raise
    except Exception as e:  # pylint: disable=broad-exception-caught  # a probe of an unreadable page
        if unreadable is None:
            raise
        raise unreadable from e
