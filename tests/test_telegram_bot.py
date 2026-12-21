"""Receive-only Telegram bot channel, against a local fake of the Bot API."""
import pytest
from stubs.fake_telegram import FakeTelegram

from pith.domain.display import display_title
from pith.pipeline import runner
from pith.worker import Worker
from pith.adapters.telegram_bot import TelegramChannel, load_token
from pith.config import ConfigError, load_config
from pith.domain.models import Candidate
from pith.store import entries, knowledge, state

CHAT = 7


@pytest.fixture(name="fake")
def fake_fixture():
    with FakeTelegram() as f:
        yield f


def channel(svc, fake, **section):
    sec = {"api_base": fake.url, "poll_timeout": 0, "allowed_chat_ids": [CHAT], **section}
    return TelegramChannel(svc, sec, fake.token)


def rows(svc):
    return svc.conn.execute("SELECT * FROM inbox_items ORDER BY external_id").fetchall()


def offset(svc):
    r = svc.conn.execute("SELECT value FROM channel_state WHERE channel='telegram' AND key='offset'")
    r = r.fetchone()
    return int(r[0]) if r else None


def test_bare_url_submits_url_item(svc, fake):
    fake.message(CHAT, "https://example.com/a")
    assert channel(svc, fake).poll() == 1
    (r,) = rows(svc)
    assert r["payload_text"] == "https://example.com/a" and r["kind_hint"] == "url"
    assert r["adapter"] == "telegram"


def test_text_with_urls_one_item_per_url_with_context(svc, fake):
    text = "read https://a.example/x and https://b.example/y."
    mid = fake.message(CHAT, text)
    assert channel(svc, fake).poll() == 2
    rs = rows(svc)
    assert [r["external_id"] for r in rs] == [f"{CHAT}:{mid}:0", f"{CHAT}:{mid}:1"]
    assert {r["payload_text"] for r in rs} == {"https://a.example/x", "https://b.example/y"}
    assert all(r["user_context"] == text for r in rs)


def test_plain_text_is_note(svc, fake):
    mid = fake.message(CHAT, "remember the quokkas")
    assert channel(svc, fake).poll() == 1
    (r,) = rows(svc)
    assert r["payload_text"] == "remember the quokkas" and r["kind_hint"] == "text"
    assert r["external_id"] == f"{CHAT}:{mid}"


def test_document_downloaded_as_file_with_caption_context(svc, fake):
    fake.files["f1"] = b"%PDF-1.4 hello"
    fake.message(CHAT, document={"file_id": "f1", "file_name": "a.pdf",
                                 "mime_type": "application/pdf", "file_size": 14},
                 caption="why I saved it")
    assert channel(svc, fake).poll() == 1
    (r,) = rows(svc)
    assert r["kind_hint"] == "file" and r["original_filename"] == "a.pdf"
    assert r["mime"] == "application/pdf" and r["user_context"] == "why I saved it"
    assert svc.blobs.path(r["blob_sha256"]).read_bytes() == b"%PDF-1.4 hello"


def test_photo_uses_largest_size(svc, fake):
    fake.files["small"], fake.files["big"] = b"s", b"BIGPNG"
    fake.message(CHAT, photo=[{"file_id": "small", "width": 10, "height": 10},
                              {"file_id": "big", "width": 800, "height": 600}])
    assert channel(svc, fake).poll() == 1
    (r,) = rows(svc)
    assert svc.blobs.path(r["blob_sha256"]).read_bytes() == b"BIGPNG"


def test_oversize_file_skipped_and_later_update_still_processed(svc, fake):
    svc.cfg.max_fetch_bytes = 10
    fake.files["big"] = b"x" * 100
    fake.files["nosize"] = b"y" * 50  # no file_size announced: caught while downloading
    fake.message(CHAT, document={"file_id": "big", "file_size": 100})
    fake.message(CHAT, document={"file_id": "nosize"})
    last = fake.message(CHAT, "still here")
    assert channel(svc, fake).poll() == 1
    assert [r["payload_text"] for r in rows(svc)] == ["still here"]
    assert offset(svc) == last + 1


def test_unfetchable_download_skipped_and_later_update_still_processed(svc, fake):
    fake.files["gone"] = b"x"
    fake.broken.add("gone")  # getFile works, the download itself answers 404
    fake.message(CHAT, document={"file_id": "gone", "file_size": 1})
    last = fake.message(CHAT, "next one")
    assert channel(svc, fake).poll() == 1
    assert [r["payload_text"] for r in rows(svc)] == ["next one"] and offset(svc) == last + 1


def test_bad_config_does_not_raise_at_construction(svc, fake):
    ch = TelegramChannel(svc, {"api_base": fake.url, "allowed_chat_ids": 5}, fake.token)
    with pytest.raises(TypeError):
        ch.poll()  # surfaces through run_channel as last_error, never as a dead run


def test_unknown_chat_ignored_and_offset_advances(svc, fake):
    last = fake.message(999, "hello from a stranger")
    assert channel(svc, fake).poll() == 0
    assert rows(svc) == [] and offset(svc) == last + 1


def test_sticker_and_edited_message_ignored_offset_advances(svc, fake):
    fake.message(CHAT, sticker={"file_id": "s"})
    last = fake.queue_update({"edited_message": {"message_id": 1, "chat": {"id": CHAT},
                                                 "text": "edited"}})
    assert channel(svc, fake).poll() == 0
    assert rows(svc) == [] and offset(svc) == last + 1


def test_offset_persisted_and_not_replayed(svc, fake):
    last = fake.message(CHAT, "one")
    ch = channel(svc, fake)
    assert ch.poll() == 1
    assert ch.poll() == 0
    bodies = fake.getupdates_bodies()
    assert bodies[1]["offset"] == last + 1 and len(rows(svc)) == 1
    assert channel(svc, fake).poll() == 0  # a new channel object resumes from stored state


def test_submit_failure_keeps_offset_and_redelivery_is_not_duplicate(svc, fake, monkeypatch):
    first = fake.message(CHAT, "first note")
    fake.message(CHAT, "second note")
    real, calls = svc.inbox.submit, []

    def flaky(**kw):
        calls.append(kw["external_id"])
        if len(calls) == 2:
            raise OSError("disk full")
        return real(**kw)
    monkeypatch.setattr(svc.inbox, "submit", flaky)
    ch = channel(svc, fake)
    with pytest.raises(OSError):
        ch.poll()
    assert offset(svc) == first + 1  # the handled update is confirmed, the failed one is not
    assert ch.poll() == 1
    assert [r["payload_text"] for r in rows(svc)] == ["first note", "second note"]


def test_token_never_in_error(svc, fake):
    ch = channel(svc, fake)
    fake.fail_next(401)
    with pytest.raises(RuntimeError) as e:
        ch.poll()
    assert fake.token not in str(e.value) and "401" in str(e.value)
    dead = TelegramChannel(svc, {"api_base": "http://127.0.0.1:9", "poll_timeout": 0}, fake.token)
    with pytest.raises(RuntimeError) as e:
        dead.poll()
    assert fake.token not in str(e.value)


def test_token_loading(tmp_path):
    cfg = load_config(env={"PITH_HOME": str(tmp_path / "home")})
    with pytest.raises(ValueError, match="telegram_token"):
        load_token(cfg, env={})
    cfg.home.mkdir(parents=True)
    (cfg.home / "telegram_token").write_text("  111:file-token\n")
    assert load_token(cfg, env={}) == "111:file-token"
    assert load_token(cfg, env={"PITH_TELEGRAM_TOKEN": "222:env-token"}) == "222:env-token"


def test_reply_to_a_saved_message_adds_a_note_not_a_new_item(svc, fake):
    mid = fake.message(CHAT, "https://example.com/reel")
    channel(svc, fake).poll()
    fake.message(CHAT, "just the music", reply_to_message={"message_id": mid})
    assert channel(svc, fake).poll() == 1
    (r,) = rows(svc)
    assert r["user_note"] == "just the music" and r["status"] == "pending"


def test_reply_to_a_save_that_needs_clarification_is_the_pasted_fix(svc, fake):
    mid = fake.message(CHAT, "https://www.threads.net/@cook/post/abc")
    channel(svc, fake).poll()
    (r,) = rows(svc)
    svc.inbox.set_status(r["id"], "needs_clarification", "login or rate limit from www.threads.net")
    fake.message(CHAT, "Tomato sauce: tomatoes, butter, onion.",
                 reply_to_message={"message_id": mid})
    assert channel(svc, fake).poll() == 1
    (r,) = rows(svc)
    assert r["status"] == "pending" and r["user_note"] is None
    events = svc.conn.execute(
        "SELECT detail FROM processing_events WHERE inbox_id=? AND stage='clarified'", (r["id"],)
    ).fetchall()
    assert [e["detail"] for e in events] == ["Tomato sauce: tomatoes, butter, onion."]


def test_reply_to_an_unknown_message_is_saved_as_a_normal_note(svc, fake):
    fake.message(CHAT, "remember this", reply_to_message={"message_id": 999})
    assert channel(svc, fake).poll() == 1
    (r,) = rows(svc)
    assert r["payload_text"] == "remember this" and r["kind_hint"] != "url"


def test_reply_with_a_url_is_a_new_save(svc, fake):
    mid = fake.message(CHAT, "https://example.com/a")
    channel(svc, fake).poll()
    fake.message(CHAT, "https://example.com/b", reply_to_message={"message_id": mid})
    channel(svc, fake).poll()
    assert len(rows(svc)) == 2


def test_reply_to_text_with_url_and_context_finds_the_item(svc, fake):
    mid = fake.message(CHAT, "watch https://example.com/c later")
    channel(svc, fake).poll()
    fake.message(CHAT, "the soundtrack", reply_to_message={"message_id": mid})
    channel(svc, fake).poll()
    (r,) = rows(svc)
    assert r["user_note"] == "the soundtrack"


T = 1_765_000_000
REEL = "https://www.instagram.com/reel/abc/"


def by_text(svc):
    return {r["payload_text"]: r for r in rows(svc)}


@pytest.mark.parametrize("comment_first", [True, False])
def test_comment_in_the_same_second_is_the_links_reason(svc, fake, comment_first):
    send = [lambda: fake.message(CHAT, "for the trip", date=T),
            lambda: fake.message(CHAT, REEL, date=T)]
    for s in send if comment_first else send[::-1]:
        s()
    ch = channel(svc, fake)
    assert ch.poll() == 1
    (r,) = rows(svc)
    assert r["payload_text"] == REEL and r["user_context"] == "for the trip"
    assert ch.poll() == 0 and len(rows(svc)) == 1  # nothing is left waiting to flush


def test_comment_in_the_next_batch_joins_a_saved_link(svc, fake):
    fake.message(CHAT, REEL, date=T)
    ch = channel(svc, fake)
    ch.poll()
    fake.message(CHAT, "for the trip", date=T + 1)
    assert ch.poll() == 0
    (r,) = rows(svc)
    assert r["user_context"] == "for the trip" and r["status"] == "pending"


def test_link_in_the_next_batch_claims_a_waiting_comment(svc, fake):
    fake.message(CHAT, "for the trip", date=T)
    ch = channel(svc, fake)
    assert ch.poll() == 0 and rows(svc) == []
    assert fake.getupdates_bodies()[-1]["timeout"] == 0
    fake.message(CHAT, REEL, date=T + 1)
    assert ch.poll() == 1
    (r,) = rows(svc)
    assert r["user_context"] == "for the trip"


def test_waiting_comment_survives_a_restart(svc, fake):
    fake.message(CHAT, "for the trip", date=T)
    channel(svc, fake).poll()
    fake.message(CHAT, REEL, date=T)
    channel(svc, fake).poll()
    (r,) = rows(svc)
    assert r["user_context"] == "for the trip"


def test_two_links_in_one_second_do_not_merge(svc, fake):
    fake.message(CHAT, "https://a.example/x", date=T)
    fake.message(CHAT, "for the trip", date=T)
    fake.message(CHAT, "https://b.example/y", date=T)
    assert channel(svc, fake).poll() == 3
    got = by_text(svc)
    assert got["for the trip"]["kind_hint"] == "text"
    assert got["https://a.example/x"]["user_context"] is None


@pytest.mark.parametrize("gap, text", [(60, "for the trip"), (0, "x" * 301)])
def test_far_apart_or_long_texts_stay_notes(svc, fake, gap, text):
    fake.message(CHAT, REEL, date=T)
    fake.message(CHAT, text, date=T + gap)
    ch = channel(svc, fake)
    ch.poll()
    ch.poll()  # a lone comment waits one cycle, then is saved as a note
    got = by_text(svc)
    assert got[REEL]["user_context"] is None and got[text]["kind_hint"] == "text"


def test_links_never_merge_with_links(svc, fake):
    fake.message(CHAT, REEL, date=T)
    fake.message(CHAT, "https://b.example/y", date=T)
    assert channel(svc, fake).poll() == 2
    assert all(r["user_context"] is None for r in rows(svc))


def test_other_chat_does_not_merge(svc, fake):
    fake.message(CHAT, REEL, date=T)
    fake.message(8, "for the trip", date=T)
    ch = channel(svc, fake, allowed_chat_ids=[CHAT, 8])
    ch.poll()
    ch.poll()
    assert by_text(svc)[REEL]["user_context"] is None and len(rows(svc)) == 2


def test_photo_reply_to_a_stuck_save_attaches_it(svc, fake):
    mid = fake.message(CHAT, "https://www.instagram.com/reel/abc/")
    channel(svc, fake).poll()
    (r,) = rows(svc)
    svc.inbox.set_status(r["id"], "needs_clarification", "login or rate limit from instagram.com")
    fake.files["shot"] = b"\x89PNG screenshot"
    fake.message(CHAT, photo=[{"file_id": "shot", "width": 800, "height": 600}],
                 reply_to_message={"message_id": mid})
    assert channel(svc, fake).poll() == 1
    (r,) = rows(svc)
    assert r["status"] == "pending"
    (detail,) = [e[0] for e in svc.conn.execute(
        "SELECT detail FROM processing_events WHERE inbox_id=? AND stage='attached'", (r["id"],))]
    assert '"filename": "photo.jpg"' in detail


def test_photo_reply_to_a_save_that_is_fine_is_a_new_save(svc, fake):
    mid = fake.message(CHAT, "https://example.com/a")
    channel(svc, fake).poll()
    fake.files["shot"] = b"\x89PNG screenshot"
    fake.message(CHAT, photo=[{"file_id": "shot", "width": 8, "height": 6}],
                 reply_to_message={"message_id": mid})
    assert channel(svc, fake).poll() == 1
    assert len(rows(svc)) == 2


TRIP = "You asked to see this today: Trip ideas."


def _due_note(svc, title="Trip ideas", url="https://x.test/trip"):
    """A note whose reminder date has passed; returns (owner, item id)."""
    sid = knowledge.save_source(svc.conn, url=url, title=title, author=None, platform=None,
                                content_type="web", blob_sha256=None, text_sha256=title,
                                extractor="web")
    iid = knowledge.save_items(svc.conn, sid, [Candidate(kind="note", title=title, body="b",
                               data={})], "m", [])[0]
    state.set_state(svc.conn, sid, remind_at="2026-01-01T08:00:00Z")
    return sid, iid


def _reminded(svc, owner):
    return svc.conn.execute("SELECT reminded_at FROM note_state WHERE owner=?",
                            (owner,)).fetchone()[0]


def test_reminder_is_sent_once_to_the_paired_chat(svc, fake):
    sid, iid = _due_note(svc)
    (e,) = entries.sync(svc.conn, sid, iid, ["Book the train"])
    entries.set_remind(svc.conn, e["id"], "2026-01-02")
    ch = channel(svc, fake, reminders=True)
    ch.poll()
    assert fake.sent() == [
        (CHAT, f"{TRIP}\nhttps://x.test/trip"),
        (CHAT, "You asked to see this today: “Book the train”, from Trip ideas."
               "\nhttps://x.test/trip")]
    assert _reminded(svc, sid)
    ch.reminders.last = None  # a minute later
    ch.poll()
    channel(svc, fake, reminders=True).poll()  # a restart
    assert len(fake.sent()) == 2


def test_no_reminder_when_the_setting_is_off(svc, fake):
    _due_note(svc)
    channel(svc, fake).poll()
    channel(svc, fake, reminders=False).poll()
    assert fake.sent() == []


def test_no_reminder_once_reminded_at_is_set_until_re_dated(svc, fake):
    sid, _ = _due_note(svc)
    svc.conn.execute("UPDATE note_state SET reminded_at='2026-01-01T09:00:00Z' WHERE owner=?",
                     (sid,))
    channel(svc, fake, reminders=True).poll()
    assert fake.sent() == []
    state.set_state(svc.conn, sid, remind_at="2026-01-03")
    channel(svc, fake, reminders=True).poll()
    assert fake.sent() == [(CHAT, f"{TRIP}\nhttps://x.test/trip")]


def test_a_failed_reminder_send_is_tried_again_and_checks_wait_a_minute(svc, fake):
    sid, _ = _due_note(svc, url=None)
    clock = [0.0]
    ch = channel(svc, fake, reminders=True)
    ch.reminders.clock = lambda: clock[0]
    fake.fail_sends = True
    ch.poll()
    assert _reminded(svc, sid) is None
    fake.fail_sends = False
    clock[0] = 30.0
    ch.poll()
    assert len(fake.sent()) == 1
    clock[0] = 61.0
    ch.poll()
    assert fake.sent()[-1] == (CHAT, TRIP) and _reminded(svc, sid)


def test_reminders_setting_must_be_a_boolean(tmp_path):
    (tmp_path / "config.toml").write_text('[channels.telegram]\nreminders = "yes"\n')
    with pytest.raises(ConfigError, match="reminders"):
        load_config(tmp_path / "config.toml")


def test_a_finished_save_is_answered_once_with_its_headline(svc, fake):
    mid = fake.message(CHAT, "Quokkas are small marsupials from Australia. They eat grass on Rottnest Island.")
    bot = channel(svc, fake)
    assert bot.poll() == 1
    assert fake.sent() == []
    w = Worker(svc.conn, svc.inbox, svc.queue, lambda i: runner.process(svc, i))
    while w.run_once():
        pass
    bot.settle()
    bot.settle()
    (title,) = [r[0] for r in svc.conn.execute("SELECT title FROM knowledge_items WHERE kind IN ('note','summary')")]
    assert fake.sent() == [(CHAT, display_title(title))]
    assert [(c, m) for c, m, _ in fake.reactions()] == [(CHAT, mid)]
