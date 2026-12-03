"""Veritabanındaki e-posta kuyruğu (`sandik/utils/email_queue.py`).

- Kuyruğa yazma isteğin veritabanı işlemindedir: geri alınırsa e-posta da yok olur.
- Boşaltma sırası gelenleri tek bağlantıyla, beklemeden (`trials_remaining=0`) gönderir; sınır ve süre aşılmaz.
- Gönderilemeyen artan aralıklarla yeniden denenir, hakkı bitince "gönderilemedi" olur.
- Yanıttan sonra web işçisi boşaltır; e-posta eklemeyen istekler de süreç başına dakikada bir bakar.
"""
from datetime import datetime, timedelta

import pytest
from flask import Flask
from pony.orm import db_session, rollback

from sandik.bot import email_bot
from sandik.utils import clock, email_queue
from sandik.utils.db_models import EmailQueue

STATUS = EmailQueue.STATUS


def _enqueue(*addresses, **kwargs):
    with db_session:
        return [email_queue.enqueue(to_address=a, subject=f"Konu {a}", html="<p>x</p>", source="test", **kwargs).id
                for a in addresses]


def test_nothing_is_queued_when_email_is_off(monkeypatch):
    monkeypatch.delenv("SANDIKv2_EMAIL_BOT_EMAIL_ADDRESS", raising=False)
    with db_session:
        assert email_queue.enqueue("a@example.com", "Konu", "<p>x</p>") is None
        assert EmailQueue.select().count() == 0


def test_valve_closed_nothing_is_queued_or_sent(smtp, monkeypatch):
    _enqueue("a@example.com")
    monkeypatch.setenv("SANDIKv2_REMINDER_EMAIL_ENABLED", "0")
    with db_session:
        assert email_queue.enqueue("b@example.com", "Konu", "<p>x</p>") is None
    assert email_queue.drain() == {"sent": 0, "retry": 0, "failed": 0}
    assert smtp.outbox == []
    with db_session:
        assert EmailQueue.get().status == STATUS.PENDING  # valf açılınca gider


def test_enqueue_is_part_of_the_transaction(smtp):
    with db_session:
        email_queue.enqueue("a@example.com", "Satır\r\nBcc: x@y.com", "<p>x</p>")
        rollback()
    with db_session:
        assert EmailQueue.select().count() == 0
        item = email_queue.enqueue("a@example.com", "Satır\r\nBcc: x@y.com", "<p>x</p>")
    with db_session:
        item = EmailQueue[item.id]
        assert item.subject == "Satır Bcc: x@y.com"  # başlık tek satır
        assert item.status == STATUS.PENDING and item.attempts == 0


def test_drain_sends_with_one_connection_without_waiting(smtp):
    ids = _enqueue("a@example.com", "b@example.com")
    assert email_queue.drain() == {"sent": 2, "retry": 0, "failed": 0}
    assert [m["to_address"] for m in smtp.outbox] == ["a@example.com", "b@example.com"]
    assert {m["trials_remaining"] for m in smtp.outbox} == {0}
    assert len(smtp.bots) == 1 and smtp.bots[0].disconnected
    with db_session:
        for item_id in ids:
            item = EmailQueue[item_id]
            assert item.status == STATUS.SENT and item.sent_time and item.attempts == 1

    assert email_queue.drain() == {"sent": 0, "retry": 0, "failed": 0}  # ikinci kez gitmez
    assert len(smtp.outbox) == 2
    assert len(smtp.bots) == 1  # gönderilecek bir şey yokken bağlantı açılmaz


def test_drain_respects_item_limit(smtp):
    _enqueue(*[f"u{i}@example.com" for i in range(7)])
    assert email_queue.drain(max_items=5)["sent"] == 5
    assert email_queue.drain(max_items=5)["sent"] == 2


def test_drain_respects_time_budget(smtp):
    _enqueue("a@example.com", "b@example.com")
    assert email_queue.drain(time_budget=0)["sent"] == 0
    assert smtp.outbox == []


def test_test_address_is_applied_at_send_time(smtp, monkeypatch):
    _enqueue("a@example.com")
    monkeypatch.setenv("SANDIKv2_REMINDER_EMAIL_TEST_ADDRESS", "test@example.com")
    email_queue.drain()
    assert [(m["to_address"], m["subject"]) for m in smtp.outbox] == [("test@example.com", "[TEST] Konu a@example.com")]


def test_failed_email_is_retried_later_and_others_go(smtp):
    bad_id, good_id = _enqueue("hata@example.com", "b@example.com")
    smtp.fail_for.add("hata@example.com")
    before = datetime.now()
    assert email_queue.drain() == {"sent": 1, "retry": 1, "failed": 0}
    with db_session:
        bad = EmailQueue[bad_id]
        assert bad.status == STATUS.PENDING and bad.attempts == 1
        assert "SMTP reddetti" in bad.last_error
        assert bad.next_try_time >= before + email_queue.RETRY_DELAYS[0]
        assert EmailQueue[good_id].status == STATUS.SENT

    assert email_queue.drain()["retry"] == 0  # vakti gelmeden denenmez

    smtp.fail_for.clear()
    with db_session:
        EmailQueue[bad_id].next_try_time = datetime.now()
    assert email_queue.drain()["sent"] == 1
    with db_session:
        assert EmailQueue[bad_id].status == STATUS.SENT and EmailQueue[bad_id].attempts == 2


def test_email_fails_after_max_attempts(smtp, capsys):
    item_id, = _enqueue("hata@example.com")
    smtp.fail_for.add("hata@example.com")
    for attempt in range(1, email_queue.MAX_ATTEMPTS + 1):
        with db_session:
            EmailQueue[item_id].next_try_time = datetime.now()
        result = email_queue.drain()
        expected = "failed" if attempt == email_queue.MAX_ATTEMPTS else "retry"
        assert result[expected] == 1
    with db_session:
        item = EmailQueue[item_id]
        assert item.status == STATUS.FAILED and item.attempts == email_queue.MAX_ATTEMPTS
    assert "deneme hakkı bitti" in capsys.readouterr().err
    assert email_queue.drain() == {"sent": 0, "retry": 0, "failed": 0}


def test_connection_error_stops_the_drain(smtp):
    ids = _enqueue("a@example.com", "b@example.com")
    smtp.connect_error = ConnectionError("sunucuya ulaşılamadı")
    assert email_queue.drain() == {"sent": 0, "retry": 1, "failed": 0}
    with db_session:
        assert EmailQueue[ids[0]].attempts == 1
        assert EmailQueue[ids[1]].attempts == 0  # ikincisi hiç denenmedi, hakkı yanmadı


def test_stale_sending_row_is_released(smtp):
    item_id, = _enqueue("a@example.com")
    with db_session:  # gönderirken öldürülen işçi
        item = EmailQueue[item_id]
        item.status, item.attempts = STATUS.SENDING, 1
        item.claimed_time = datetime.now() - timedelta(minutes=5)
    assert email_queue.drain()["sent"] == 0  # yeni alınmış olabilir, dokunulmaz

    with db_session:
        EmailQueue[item_id].claimed_time = datetime.now() - email_queue.STALE_SENDING - timedelta(minutes=1)
    assert email_queue.drain()["sent"] == 1
    with db_session:
        assert EmailQueue[item_id].attempts == 2


def test_cleanup_removes_old_rows(smtp):
    sent_id, failed_id, pending_id, fresh_id = _enqueue("a@x.com", "b@x.com", "c@x.com", "d@x.com")
    long_ago = datetime.now() - timedelta(days=40)
    with db_session:
        EmailQueue[sent_id].set(status=STATUS.SENT, sent_time=long_ago)
        EmailQueue[failed_id].set(status=STATUS.FAILED, creation_time=long_ago)
        EmailQueue[pending_id].set(creation_time=long_ago)  # gönderilmemiş olan silinmez
        EmailQueue[fresh_id].set(status=STATUS.SENT, sent_time=datetime.now())
    assert email_queue.cleanup() == 2
    with db_session:
        assert {e.id for e in EmailQueue.select()} == {pending_id, fresh_id}


def test_send_email_does_not_sleep_when_no_trial_is_left(monkeypatch):
    """Web işçisi gönderen reddettiğinde 60 sn beklememeli"""
    import smtplib

    slept = []
    monkeypatch.setattr(email_bot, "sleep", slept.append)
    monkeypatch.setattr(email_bot.SenderRefused, "__init__", lambda self, *a, **k: Exception.__init__(self))
    monkeypatch.setattr(email_bot.RepetitionsAreOver, "__init__", lambda self, *a, **k: Exception.__init__(self))

    class Server:
        def sendmail(self, *args):
            raise smtplib.SMTPSenderRefused(550, b"hayir", "bot@example.com")

    bot = email_bot.EmailBot.__new__(email_bot.EmailBot)
    bot.server = Server()
    bot.sender = type("Sender", (), {"email_address": "bot@example.com"})()
    with pytest.raises(email_bot.RepetitionsAreOver):
        bot.send_email(to_addresses="a@example.com", msg=type("Msg", (), {"as_string": lambda self: ""})(),
                       trials_remaining=0)
    assert slept == []


@pytest.fixture
def web_app():
    """Kuyruğun web kancalarını sınamak için küçük bir Flask uygulaması"""
    app = Flask(__name__)
    email_queue.install(app)

    @app.route("/ekle")
    def add():
        with db_session:
            email_queue.enqueue("a@example.com", "Konu", "<p>x</p>")
        return "<p>tamam</p>"

    @app.route("/sayfa")
    def page():
        return "<p>sayfa</p>"

    @app.route("/api")
    def api():
        return {"ok": True}

    return app


def test_queue_is_drained_after_the_response(smtp, web_app):
    client = web_app.test_client()
    response = client.get("/ekle")
    assert smtp.outbox == []  # yanıt gidene kadar gönderilmez
    response.close()
    assert [m["to_address"] for m in smtp.outbox] == ["a@example.com"]


def test_pages_drain_due_rows_at_most_once_a_minute(smtp, web_app, monkeypatch):
    _enqueue("a@example.com")
    client = web_app.test_client()
    client.get("/api").close()  # HTML olmayan yanıtlar bakmaz
    assert smtp.outbox == []

    client.get("/sayfa").close()
    assert len(smtp.outbox) == 1

    _enqueue("b@example.com")
    client.get("/sayfa").close()  # bir dakika dolmadı
    assert len(smtp.outbox) == 1

    monkeypatch.setattr(email_queue, "_last_check", 0.0)
    client.get("/sayfa").close()
    assert len(smtp.outbox) == 2


def test_clock_step_drains_and_cleans(smtp, capsys):
    _enqueue("a@example.com")
    assert clock.main(["--kuyruk", "--kuru"]) == 0
    assert smtp.outbox == []
    assert "1 e-posta sırada" in capsys.readouterr().out

    assert clock.main(["--kuyruk"]) == 0
    assert len(smtp.outbox) == 1
    assert "1 gönderildi" in capsys.readouterr().out
