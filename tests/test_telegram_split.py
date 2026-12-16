"""`fetch` and `process` are the two halves of `poll`, usable apart by a host that owns the offset."""
from stubs.fake_telegram import FakeTelegram
from test_telegram_bot import CHAT, channel, offset, rows

from pith.adapters.telegram_bot import RECEIPT


def test_process_handles_given_updates_and_reports_each_one(svc):
    with FakeTelegram() as fake:
        ids = [fake.message(CHAT, "first note"), fake.message(CHAT, "second note")]
        ch = channel(svc, fake)
        seen: list[int] = []
        assert ch.process(ch.fetch(0), seen.append) == 2
        assert len(rows(svc)) == 2 and len(seen) == 2 and seen == sorted(seen)
        assert ids and offset(svc) is None  # the host, not process, owns the offset


def test_process_ignores_chats_it_was_not_given(svc):
    with FakeTelegram() as fake:
        fake.message(CHAT + 1, "someone else")
        ch = channel(svc, fake)
        assert ch.process(ch.fetch(0)) == 0 and rows(svc) == []


def test_receipt_reaction_only_when_asked_for(svc):
    with FakeTelegram() as fake:
        mid = fake.message(CHAT, "keep this")
        channel(svc, fake, receipt_reaction=True).poll()
        assert fake.reactions() == [(CHAT, mid, RECEIPT)]
    with FakeTelegram() as fake:
        fake.message(CHAT, "keep this too")
        channel(svc, fake).poll()
        assert fake.reactions() == []
