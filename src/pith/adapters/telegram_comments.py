"""A short text sent with a link in the same second becomes that link's reason.

Telegram has no caption for a link: sharing a reel with "for the trip" arrives as two messages. A
text joins a link only when it has no URL, is at most 300 characters, is in the same chat and its
date is within a second of exactly one link. Two links in that second, or a minute's gap, keep
every message as it is. `pair` is shared by the bot and the export importer; `Waiting` is the
bot's memory across poll cycles.
"""
from __future__ import annotations

import json

MAX_COMMENT = 300
WINDOW = 1
_KEEP_LINKS = 50


def short_text(text) -> bool:
    """True for a non-empty text short enough to be a comment."""
    return isinstance(text, str) and 0 < len(text.strip()) <= MAX_COMMENT


def pair(comments, links) -> tuple[dict, set]:
    """comments, links: (key, chat, seconds) triples.

    Returns ({comment key: link key} for comments near exactly one link, {comment keys near
    several links}). A comment near no link is in neither."""
    links = list(links)
    paired, crowded = {}, set()
    for key, chat, at in comments:
        near = list(dict.fromkeys(k for k, c, t in links if c == chat and abs(t - at) <= WINDOW))
        if len(near) == 1:
            paired[key] = near[0]
        elif near:
            crowded.add(key)
    return paired, crowded


def ref(msg: dict) -> tuple[str, int, int]:
    """(chat:message key, chat id, date) of a Bot API message."""
    chat = msg["chat"]["id"]
    return f"{chat}:{msg['message_id']}", chat, msg["date"]


class Waiting:
    """The bot's comments waiting one poll cycle for their link, and the links saved in the last
    seconds. Both live in channel state, so a restart neither loses a comment nor joins it twice."""

    def __init__(self, state, inbox, adapter: str):
        self.state, self.inbox, self.adapter = state, inbox, adapter
        self._paired, self._texts = {}, {}
        self._earlier, self._handled = set(), set()

    def _load(self, key: str) -> list:
        return json.loads(self.state.get(key) or "[]")

    def _held(self) -> list[dict]:
        return self._load("comments_held")

    def _save_held(self, held: list[dict]) -> None:
        self.state.set("comments_held", json.dumps(held))

    def any_held(self) -> bool:
        """True while a comment waits for its link (the next poll should be short)."""
        return bool(self._held())

    def plan(self, comments: list[dict], links: list[dict]) -> None:
        """Decide, before a batch is handled, which comments join which link.

        comments, links: the batch's comment and link messages, in any order."""
        recent = self._load("recent_links")
        now = {ref(m)[0] for m in links}
        self._earlier = {r[0] for r in recent} - now
        every = {ref(m)[0]: m for m in [*(h["msg"] for h in self._held()), *comments]}
        self._texts = {k: m["text"].strip() for k, m in every.items()}
        paired, crowded = pair([ref(m) for m in every.values()],
                               [*(ref(m) for m in links), *(tuple(r) for r in recent)])
        self._paired = {**paired, **dict.fromkeys(crowded)}
        self._handled = set()

    def take(self, msg: dict) -> bool:
        """Handle a comment of this batch: hold it, or give it to its link. False when it is to be
        saved as a note of its own now (it is not a comment, or several links share its second)."""
        key = f"{msg['chat']['id']}:{msg['message_id']}"
        if key not in self._texts or (key in self._paired and self._paired[key] is None):
            return False
        link = self._paired.get(key)
        if link in self._earlier:
            self._give(link, self._texts[key])
        elif link not in self._handled:
            self._hold(msg)
        return True

    def joined(self, msg: dict) -> list[str]:
        """The comments that are this link's reason."""
        key = ref(msg)[0]
        return [self._texts[c] for c, link in self._paired.items() if link == key]

    def settle(self, msg: dict) -> None:
        """The link was submitted: its comments stop waiting and later ones can still find it."""
        key, chat, at = ref(msg)
        self._handled.add(key)
        gone = {c for c, link in self._paired.items() if link == key}
        self._save_held([h for h in self._held() if ref(h["msg"])[0] not in gone])
        recent = [r for r in self._load("recent_links") if r[0] != key]
        self.state.set("recent_links", json.dumps([*recent, [key, chat, at]][-_KEEP_LINKS:]))

    def finish(self, flush, newest: int | None) -> int:
        """After a batch: comments that already waited a cycle are saved as notes by `flush(msg)`;
        links too old to be claimed are forgotten. Returns how many notes were flushed."""
        n = 0
        for h in self._held():
            if h["age"]:
                flush(h["msg"])
                self._save_held([x for x in self._held() if x["msg"] != h["msg"]])
                n += 1
        self._save_held([{**h, "age": 1} for h in self._held()])
        if newest is not None:
            self.state.set("recent_links", json.dumps(
                [r for r in self._load("recent_links") if r[2] >= newest - WINDOW]))
        return n

    def _hold(self, msg: dict) -> None:
        held = self._held()
        if ref(msg)[0] not in {ref(h["msg"])[0] for h in held}:
            self._save_held([*held, {"msg": msg, "age": 0}])

    def _give(self, link: str, text: str) -> None:
        """Attach a comment to a link saved in an earlier batch (one item per URL)."""
        ids = [self.inbox.find_by_external(self.adapter, link)]
        i = 0
        while iid := self.inbox.find_by_external(self.adapter, f"{link}:{i}"):
            ids.append(iid)
            i += 1
        for iid in dict.fromkeys(x for x in ids if x):
            self.inbox.set_reason(iid, text)
