"""Site bildirimlerinin e-postayla da gönderilmesi (`sandik/utils/notification_email.py`).

- Tercih varsayılan kapalıdır; açık olana bildirim oluşunca e-posta gider, kapalı olana gitmez.
- E-posta yanıt gönderildikten sonra (`call_on_close`) gider; geri alınan bildirimin e-postası gitmez.
- Tercih `/tercihlerim` ve e-postadaki jetonlu sayfadan değiştirilir, diğer tercihlere dokunulmaz.
"""
import re

import pytest
from pony.orm import db_session, rollback

from sandik.app import create_app
from sandik.auth import db as auth_db
from sandik.auth import utils as auth_utils
from sandik.general import db as general_db
from sandik.utils import notification_email
from sandik.utils.db_models import Log, Notification, NotificationEmailPreference, WebUser

from tests import factories

BASE_URL = "https://localhost"


@pytest.fixture
def sent(monkeypatch):
    """Gönderilen e-postalar; SMTP'ye çıkılmaz"""
    outbox = []
    monkeypatch.setenv("SANDIKv2_EMAIL_BOT_EMAIL_ADDRESS", "bot@example.com")
    monkeypatch.setenv("SANDIKv2_EMAIL_BOT_PASSWORD", "x")
    monkeypatch.setenv("SANDIKv2_REMINDER_EMAIL_ENABLED", "1")
    monkeypatch.delenv("SANDIKv2_REMINDER_EMAIL_TEST_ADDRESS", raising=False)
    monkeypatch.setattr(notification_email, "send_all", lambda items: outbox.extend(items))
    return outbox


@pytest.fixture
def app():
    flask_app = create_app()
    flask_app.config.update(TESTING=True, SECRET_KEY="test")
    flask_app.secret_key = "test"
    return flask_app


def _client(app, web_user_id):
    client = app.test_client()
    with client.session_transaction(base_url=BASE_URL) as session:
        session["_user_id"] = str(web_user_id)
        session["_fresh"] = True
    return client


def _csrf_token(client, url):
    page = client.get(url, base_url=BASE_URL).get_data(as_text=True)
    return re.search(r'name="csrf_token" type="hidden" value="([^"]+)"', page).group(1)


def _post(client, url, data, close=True):
    response = client.post(url, data=data, base_url=BASE_URL, headers={"Referer": f"{BASE_URL}/ana-sayfa"})
    if close:
        response.close()  # test istemcisi yanıtı kendiliğinden kapatmaz; e-postalar kapanışta gider
    return response


def _apply_setup(wanting_email):
    """Sandıkta iki üye (biri e-posta istiyor) ve bir başvuran; kimlikler döner"""
    with db_session:
        manager = factories.make_web_user(name="Sandık", surname="Yöneticisi")
        sandik = factories.make_sandik(created_by=manager, name="Mahalle Sandığı")
        factories.make_member_with_share(sandik=sandik, web_user=manager, created_by=manager)
        other = factories.make_web_user(name="Öteki", surname="Üye")
        factories.make_member_with_share(sandik=sandik, web_user=other, created_by=manager)
        if wanting_email:
            auth_db.update_notification_email_preference(web_user=manager, updated_by=manager, enabled=True)
        applicant = factories.make_web_user(name="Ayşe", surname="Başvuran")
        general_db.create_bank_account(created_by=applicant, is_primary=True, web_user_ref=applicant,
                                       title="Hesap", iban="000000000000000000000000")
        return sandik.id, manager.id, other.id, applicant.id


def _apply(app, sandik_id, applicant_id, close=True):
    client = _client(app, applicant_id)
    token = _csrf_token(client, "/sandik/uyelik-basvurusu")
    return _post(client, "/sandik/uyelik-basvurusu", {"csrf_token": token, "sandik": str(sandik_id)}, close=close)


def test_preference_is_off_by_default():
    with db_session:
        web_user = factories.make_web_user()
        assert web_user.wants_notification_email() is False
        web_user.preferences[NotificationEmailPreference.KEY] = "evet"  # elle bozulmuş değer kapalı sayılır
        assert web_user.wants_notification_email() is False


def test_no_email_when_preference_is_off(app, sent):
    sandik_id, manager_id, other_id, applicant_id = _apply_setup(wanting_email=False)
    response = _apply(app, sandik_id, applicant_id)
    assert response.status_code == 302
    with db_session:
        assert Notification.select().count() == 2  # site bildirimleri yine oluşur
    assert sent == []


def test_email_is_sent_to_who_wants_it_after_the_response(app, sent):
    sandik_id, manager_id, other_id, applicant_id = _apply_setup(wanting_email=True)
    response = _apply(app, sandik_id, applicant_id, close=False)
    assert sent == []  # sayfa SMTP'yi beklemez
    response.close()

    assert len(sent) == 1
    item = sent[0]
    with db_session:
        manager = WebUser[manager_id]
        notification = Notification.get(web_user_ref=manager)
        assert item["id"] == notification.id
        assert item["to_address"] == manager.email_address
    assert item["subject"] == "Ayşe Başvuran üyelik başvurusunda bulundu."
    assert "Mahalle Sandığı" in item["html"]
    assert "Merhaba Sandık Yöneticisi" in item["html"]
    # Bildirimin adresi ve tercih bağlantısı mutlaktır (asıl adres)
    assert f'href="https://www.myilmaz.tr/sandikv2/sandik/{sandik_id}' in item["html"]
    assert "https://www.myilmaz.tr/sandikv2/tercih/" in item["html"]


def test_inactive_user_gets_no_email(app, sent):
    sandik_id, manager_id, other_id, applicant_id = _apply_setup(wanting_email=True)
    with db_session:
        WebUser[manager_id].is_active_ = False
    _apply(app, sandik_id, applicant_id)
    assert sent == []


def test_nothing_is_sent_when_email_is_off(app, sent, monkeypatch):
    sandik_id, manager_id, other_id, applicant_id = _apply_setup(wanting_email=True)
    monkeypatch.setenv("SANDIKv2_REMINDER_EMAIL_ENABLED", "0")
    _apply(app, sandik_id, applicant_id)
    assert sent == []


def test_rolled_back_notification_is_not_emailed(app, sent):
    """İstek hata verip bildirimi geri aldıysa e-posta da gitmez"""
    with db_session:
        web_user = factories.make_web_user()
        auth_db.update_notification_email_preference(web_user=web_user, updated_by=web_user, enabled=True)
        web_user_id = web_user.id

    with app.test_request_context("/"):
        with db_session:
            general_db.create_notification(to_web_user=WebUser[web_user_id], title="Geri alınacak", text="x")
            items = list(notification_email.g.get(notification_email._G_KEY))
            rollback()
    assert len(items) == 1
    notification_email.deliver(items)
    assert sent == []

    with app.test_request_context("/"):
        with db_session:
            general_db.create_notification(to_web_user=WebUser[web_user_id], title="Kalacak", text="x")
            items = list(notification_email.g.get(notification_email._G_KEY))
    notification_email.deliver(items)
    assert [i["subject"] for i in sent] == ["Kalacak"]


def test_notification_outside_request_is_not_emailed(sent):
    with db_session:
        web_user = factories.make_web_user()
        auth_db.update_notification_email_preference(web_user=web_user, updated_by=web_user, enabled=True)
        general_db.create_notification(to_web_user=web_user, title="Gece", text="x")
        assert Notification.select().count() == 1


def test_subject_is_one_line(app, sent):
    with db_session:
        web_user = factories.make_web_user()
        auth_db.update_notification_email_preference(web_user=web_user, updated_by=web_user, enabled=True)
        web_user_id = web_user.id
    with app.test_request_context("/"):
        with db_session:
            general_db.create_notification(to_web_user=WebUser[web_user_id], title="Ali\r\nBcc: x@y.com geldi",
                                           text="<b>Sandık</b>")
            item = notification_email.g.get(notification_email._G_KEY)[0]
    assert item["subject"] == "Ali Bcc: x@y.com geldi"
    assert "&lt;b&gt;Sandık&lt;/b&gt;" in item["html"]


def test_preference_page_saves_and_keeps_other_preferences(app):
    with db_session:
        web_user = factories.make_web_user()
        auth_db.update_reminder_preference(web_user=web_user, updated_by=web_user, month_start_day=5,
                                           next_month_day=0)
        web_user_id = web_user.id

    client = _client(app, web_user_id)
    page = client.get("/tercihlerim", base_url=BASE_URL).get_data(as_text=True)
    assert "Site bildirimleri e-postayla da gelsin" in page
    assert not re.search(r'<input[^>]*id="notification_email_enabled"[^>]*checked', page)

    token = _csrf_token(client, "/tercihlerim")
    _post(client, "/tercihlerim", {"csrf_token": token, "month_start_enabled": "y", "month_start_day": "5",
                                   "next_month_day": "25", "notification_email_enabled": "y"})
    with db_session:
        web_user = WebUser[web_user_id]
        assert web_user.wants_notification_email() is True
        assert web_user.get_reminder_days() == (5, 0)
        assert Log.select(lambda l: l.logged_web_user_ref == web_user
                          and NotificationEmailPreference.KEY in l.detail).count() == 1

    page = client.get("/tercihlerim", base_url=BASE_URL).get_data(as_text=True)
    assert re.search(r'<input[^>]*checked[^>]*id="notification_email_enabled"|'
                     r'<input[^>]*id="notification_email_enabled"[^>]*checked', page)

    # İşaret kaldırılınca kapanır
    _post(client, "/tercihlerim", {"csrf_token": token, "month_start_enabled": "y", "month_start_day": "5",
                                   "next_month_day": "25"})
    with db_session:
        assert WebUser[web_user_id].wants_notification_email() is False


def test_token_page_can_turn_it_off(app):
    with db_session:
        web_user = factories.make_web_user()
        auth_db.update_notification_email_preference(web_user=web_user, updated_by=web_user, enabled=True)
        web_user_id = web_user.id
    with app.test_request_context("/"):
        with db_session:
            token = auth_utils.create_reminder_preference_token(WebUser[web_user_id])

    client = app.test_client()
    url = f"/tercih/{token}"
    csrf = _csrf_token(client, url)
    _post(client, url, {"csrf_token": csrf, "month_start_enabled": "y", "month_start_day": "1",
                        "next_month_enabled": "y", "next_month_day": "25"})
    with db_session:
        assert WebUser[web_user_id].wants_notification_email() is False


def test_send_all_uses_one_connection_and_test_address(monkeypatch):
    calls = []

    class FakeSession:
        def __enter__(self):
            return "bot"

        def __exit__(self, *exc):
            calls.append("kapandı")

    def fake_send(bot, to_address, subject, html, trials_remaining):
        if to_address == "hata@example.com":
            raise RuntimeError("SMTP")
        calls.append((to_address, subject, trials_remaining))

    monkeypatch.setattr(notification_email.email_bot, "email_bot_session", FakeSession)
    monkeypatch.setattr(notification_email.email_bot, "send_html_email", fake_send)
    items = [{"id": 1, "to_address": "hata@example.com", "subject": "A", "html": ""},
             {"id": 2, "to_address": "b@example.com", "subject": "B", "html": ""}]

    monkeypatch.delenv("SANDIKv2_REMINDER_EMAIL_TEST_ADDRESS", raising=False)
    notification_email.send_all(items)  # birindeki hata diğerini durdurmaz
    assert calls == [("b@example.com", "B", notification_email.TRIALS_REMAINING), "kapandı"]

    calls.clear()
    monkeypatch.setenv("SANDIKv2_REMINDER_EMAIL_TEST_ADDRESS", "test@example.com")
    notification_email.send_all(items[1:])
    assert calls == [("test@example.com", "[TEST] B", notification_email.TRIALS_REMAINING), "kapandı"]
