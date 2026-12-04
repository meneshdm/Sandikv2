"""Borç talebi sayfaları: yetki, CSRF, üye sohbet uçları ve yönetici işlemleri (Flask test istemcisiyle)."""
import re
from datetime import date, timedelta
from decimal import Decimal

import pytest
from pony.orm import db_session, flush

from sandik.app import create_app
from sandik.auth import login_limit
from sandik.transaction import utils as transaction_utils
from sandik.utils import period as period_utils
from sandik.utils.db_models import DebtRequest, SandikRule

from tests import factories

BASE_URL = "https://localhost"
LONG_AGO = date.today() - timedelta(days=400)
SOON = (date.today() + timedelta(days=7)).isoformat()


@pytest.fixture
def app():
    flask_app = create_app()
    flask_app.config.update(TESTING=True, SECRET_KEY="test")
    flask_app.secret_key = "test"
    login_limit.reset()
    return flask_app


def _client(app, web_user_id):
    client = app.test_client()
    with client.session_transaction(base_url=BASE_URL) as session:
        session["_user_id"] = str(web_user_id)
        session["_fresh"] = True
    return client


def _token(client, sandik_id):
    page = client.get(f"/sandik/{sandik_id}/borc-iste", base_url=BASE_URL).get_data(as_text=True)
    return re.search(r'<meta name="csrf-token" content="([^"]+)"', page).group(1)


def _json(client, url, body, token=None):
    headers = {"Referer": f"{BASE_URL}/ana-sayfa"}
    if token:
        headers["X-CSRFToken"] = token
    return client.post(url, json=body, base_url=BASE_URL, headers=headers)


def _form(client, url, token, data=None):
    data = dict(data or {}, csrf_token=token)
    return client.post(url, data=data, base_url=BASE_URL, headers={"Referer": f"{BASE_URL}/ana-sayfa"})


@pytest.fixture
def world():
    """Yönetici (kurucu), iki üye (her biri 1.000 ödemiş), açık özellik ve bir yabancı."""
    with db_session:
        manager = factories.make_web_user(name="Sandık", surname="Yöneticisi")
        sandik = factories.make_sandik(created_by=manager, contribution_amount=Decimal("250"))
        factories.make_sandik_rule(sandik=sandik, created_by=manager, type=SandikRule.TYPE.MAX_AMOUNT_OF_DEBT,
                                   value_formula="{hisse_toplam_aidat}*3")
        factories.make_sandik_rule(sandik=sandik, created_by=manager, type=SandikRule.TYPE.MAX_NUMBER_OF_INSTALLMENT,
                                   value_formula="10")
        members = []
        for i in range(2):
            member = factories.make_member(sandik=sandik, created_by=manager,
                                           date_of_membership=LONG_AGO + timedelta(days=i))
            share = factories.make_share(member=member, created_by=manager,
                                         date_of_opening=LONG_AGO + timedelta(days=i))
            factories.pay_contribution_partially(share=share, term=period_utils.current_period(),
                                                 paid_amount=Decimal("1000"), created_by=manager,
                                                 contribution_amount=Decimal("1000"))
            members.append(member)
        stranger = factories.make_web_user(name="Yabancı", surname="Kişi")
        sandik.is_debt_request_enabled = True
        flush()
        return {"sandik": sandik.id, "manager": manager.id, "a": members[0].web_user_ref.id,
                "b": members[1].web_user_ref.id, "stranger": stranger.id}


def _api(sid, path):
    return f"/api/sandik/{sid}/borc-talebi/{path}"


def test_member_flow_preview_send_and_cancel(app, world):
    sid = world["sandik"]
    client = _client(app, world["a"])
    token = _token(client, sid)

    status = client.get(_api(sid, "durum"), base_url=BASE_URL).get_json()
    assert status["enabled"] and Decimal(status["max_amount"]["value"]) == 3000 and status["waiting_requests"] == []

    check = _json(client, _api(sid, "kontrol"), {"amount": "5000"}, token).get_json()
    assert not check["result"] and "en fazla" in check["problems"][0]
    # "5.000" artık 5 değil 5.000 diye okunur; harfli tutar reddedilir
    assert _json(client, _api(sid, "kontrol"), {"amount": "2.500"}, token).get_json()["amount"]["value"] == "2500"
    letters = _json(client, _api(sid, "kontrol"), {"amount": "beş bin"}, token).get_json()
    assert not letters["result"] and "rakam" in letters["problems"][0]

    preview = _json(client, _api(sid, "tahmin"), {"amount": "1500", "needed_date": SOON}, token).get_json()
    assert preview["result"] and preview["preview"]["state"] == "ready"
    assert preview["preview"]["estimate"]["kind"] == "now" and preview["max_installments"] == 10

    past = _json(client, _api(sid, "tahmin"), {"amount": "1500", "needed_date": "2000-01-01"}, token).get_json()
    assert past["problems"] == ["Geçmiş bir tarih seçilemez."]

    sent = _json(client, _api(sid, "gonder"),
                 {"amount": "1500", "needed_date": SOON, "number_of_installment": 7, "note": "<b>x</b>"},
                 token).get_json()
    assert sent["result"] and sent["request"]["queue_number"] == 1 and sent["request"]["number_of_installment"] == 7
    # İkinci talep de gönderilebilir ve limite ayrı bakar (PR #77): 1.500 + 3.000 > 3.000 olsa da kabul edilir
    second = _json(client, _api(sid, "gonder"),
                   {"amount": "3.000", "needed_date": SOON, "number_of_installment": 1}, token).get_json()
    assert second["result"]
    too_much = _json(client, _api(sid, "gonder"),
                     {"amount": "3.500", "needed_date": SOON, "number_of_installment": 1}, token)
    assert too_much.status_code == 400 and "en fazla 3.000" in too_much.get_json()["msg"]
    status = client.get(_api(sid, "durum"), base_url=BASE_URL).get_json()
    assert len(status["waiting_requests"]) == 2 and Decimal(status["max_amount"]["value"]) == 3000

    # Başka üye bu talebi iptal edemez
    other = _client(app, world["b"])
    assert _json(other, _api(sid, f"{sent['request']['id']}/iptal"), {}, _token(other, sid)).status_code == 404

    assert _json(client, _api(sid, f"{sent['request']['id']}/iptal"), {}, token).get_json()["result"]
    with db_session:
        assert DebtRequest[sent["request"]["id"]].status == DebtRequest.STATUS.CANCELLED


def test_page_opens_as_chat_and_form_uses_the_same_endpoint(app, world):
    """Sayfa sohbetle açılır; form görünümü `DebtRequestForm` ile çizilir ama sayfaya değil `gonder` ucuna gider
    (Muhammed istedi, PR #77). Uç formu da `DebtRequestForm` ile okur: alan hataları aynıdır."""
    sid = world["sandik"]
    client = _client(app, world["a"])
    page = client.get(f"/sandik/{sid}/borc-iste", base_url=BASE_URL).get_data(as_text=True)
    assert 'id="debt-request-form"' in page and 'data-view="chat"' in page and 'data-view="form"' in page
    for field in ("amount", "needed_date", "number_of_installment", "note"):
        assert f'id="{field}"' in page  # ortak form.html bütün alanları çizer (AmountField metin kutusu olarak)
    assert 'setView("chat")' in page and "localStorage" not in page
    assert "yükümlülük doğurmaz" in page and "doğrudan da borç verebilir" in page
    assert client.post(f"/sandik/{sid}/borc-iste", base_url=BASE_URL).status_code == 405
    token = re.search(r'<meta name="csrf-token" content="([^"]+)"', page).group(1)

    bad = _json(client, _api(sid, "gonder"), {"amount": "iki bin", "needed_date": SOON, "number_of_installment": 3},
                token)
    assert bad.status_code == 400 and "yalnızca rakamlardan" in bad.get_json()["msg"]
    missing = _json(client, _api(sid, "gonder"), {"amount": "2.000", "number_of_installment": 3}, token)
    assert missing.status_code == 400 and missing.get_json()["msg"] == "Lütfen tarih giriniz."
    over = _json(client, _api(sid, "gonder"), {"amount": "2.000", "needed_date": SOON, "number_of_installment": 11},
                 token)
    assert over.status_code == 400 and "en fazla 10 taksit" in over.get_json()["msg"]

    # Tutar yazıldığı gibi gönderilir, sunucu okuduğunu geri söyler
    check = _json(client, _api(sid, "kontrol"), {"amount": "2.000"}, token).get_json()
    assert check["result"] and check["amount"]["text"] == "2.000 ₺"
    ok = _json(client, _api(sid, "gonder"),
               {"amount": "2.000", "needed_date": SOON, "number_of_installment": "3", "note": "Kira"}, token)
    assert ok.get_json()["result"]
    with db_session:
        request = DebtRequest.select().first()
        assert request.amount == Decimal("2000") and request.number_of_installment == 3 and request.note == "Kira"


def test_rules_that_give_no_limit_block_the_request(app, world):
    """"Yeni üye ilk 3 ay borç alamaz" kuralı: üye talep gönderemez, ekran kurallar sayfasına bağlantı verir."""
    sid = world["sandik"]
    with db_session:
        from sandik.utils.db_models import Sandik, WebUser
        factories.make_sandik_rule(sandik=Sandik[sid], created_by=WebUser[world["manager"]], type=SandikRule.TYPE.MAX_AMOUNT_OF_DEBT,
                                   value_formula="0", condition_formula="{uyelik_ay}<1000", order=0)
    client = _client(app, world["a"])
    token = _token(client, sid)
    status = client.get(_api(sid, "durum"), base_url=BASE_URL).get_json()
    assert status["block_reason"] == "Sandık kurallarına göre şu an borç alamıyorsunuz."
    sent = _json(client, _api(sid, "gonder"), {"amount": "100", "needed_date": SOON, "number_of_installment": 1}, token)
    assert sent.status_code == 400 and "borç alamıyorsunuz" in sent.get_json()["msg"]
    # Kurallar sayfası okuma yetkisi ister: yetkisi olmayan üyeye bağlantı verilmez, yöneticiye sorması söylenir
    page = client.get(f"/sandik/{sid}/borc-iste", base_url=BASE_URL).get_data(as_text=True)
    assert "const RULES_URL = null" in page and "yöneticinize sorabilirsiniz" in page


def test_json_endpoints_need_csrf_membership_and_enabled_feature(app, world):
    sid = world["sandik"]
    client = _client(app, world["a"])
    assert _json(client, _api(sid, "gonder"),
                 {"amount": "500", "needed_date": SOON, "number_of_installment": 1}).status_code == 400

    stranger = _client(app, world["stranger"])
    assert stranger.get(_api(sid, "durum"), base_url=BASE_URL).status_code == 403
    # Üye yönetici sayfasını göremez
    assert client.get(f"/sandik/{sid}/borc-talepleri", base_url=BASE_URL).status_code in (302, 403)

    token = _token(client, sid)
    with db_session:
        from sandik.utils.db_models import Sandik
        Sandik[sid].is_debt_request_enabled = False
    assert _json(client, _api(sid, "gonder"),
                 {"amount": "500", "needed_date": SOON, "number_of_installment": 1}, token).status_code == 404


def test_manager_sees_queue_and_approves(app, world):
    sid = world["sandik"]
    member_client = _client(app, world["a"])
    sent = _json(member_client, _api(sid, "gonder"),
                 {"amount": "2000", "needed_date": SOON, "number_of_installment": 4, "note": "<script>x</script>"},
                 _token(member_client, sid)).get_json()
    request_id = sent["request"]["id"]

    manager = _client(app, world["manager"])
    page = manager.get(f"/sandik/{sid}/borc-talepleri", base_url=BASE_URL).get_data(as_text=True)
    assert "Borç alma sırası" in page and "Parayı gönderdim, işle" in page
    assert f'id="reject-form-{request_id}"' in page  # reddetme formu ortak form.html ile
    assert "<script>x</script>" not in page  # not kaçışlanır
    token = re.search(r'<meta name="csrf-token" content="([^"]+)"', page).group(1)

    response = _form(manager, f"/sandik/{sid}/borc-talepleri/{request_id}/ver", token)
    assert response.status_code == 302
    with db_session:
        request = DebtRequest[request_id]
        assert request.is_given() and request.status_str() == "Verildi"
        assert request.member_ref.get_unpaid_debts().count() == 1

        # Para işlemi silinirse (borç geri alındı) bağ boşalır, talep yeniden bekler
        transaction_utils.remove_money_transaction(request.money_transaction_ref, removed_by=request.resolved_by_ref)
        flush()
        assert request.is_waiting() and request.money_transaction_ref is None

    response = _form(manager, f"/sandik/{sid}/borc-talepleri/{request_id}/reddet", token, {"reason": "Kasa yok"})
    assert response.status_code == 302
    with db_session:
        assert DebtRequest[request_id].status == DebtRequest.STATUS.REJECTED
        assert DebtRequest[request_id].resolution_note == "Kasa yok"

    # Başka sandığın talebi bu sandığın adresinden işlenemez
    assert _form(manager, f"/sandik/{sid}/borc-talepleri/999999/ver", token).status_code == 404


def test_feature_is_turned_on_and_off_in_sandik_settings(app, world):
    """Ayar ayrı bir sayfada değil, "Sandık bilgilerini güncelle" formundadır (Muhammed istedi, PR #77)."""
    sid = world["sandik"]
    manager = _client(app, world["manager"])
    page = manager.get(f"/sandik/{sid}/guncelle", base_url=BASE_URL).get_data(as_text=True)
    assert 'name="is_debt_request_enabled"' in page and "borc-talebi-nasil-isler" in page
    token = re.search(r'<meta name="csrf-token" content="([^"]+)"', page).group(1)
    with db_session:
        from sandik.utils.db_models import Sandik
        sandik = Sandik[sid]
        fields = {"name": sandik.name, "contribution_amount": str(sandik.contribution_amount),
                  "detail": sandik.detail or ""}
    assert _form(manager, f"/sandik/{sid}/guncelle", token, fields).status_code == 302  # kutu işaretsiz: kapalı

    member = _client(app, world["a"])
    assert member.get(_api(sid, "durum"), base_url=BASE_URL).get_json()["enabled"] is False
    assert "henüz açılmadı" in member.get(f"/sandik/{sid}/borc-iste", base_url=BASE_URL).get_data(as_text=True)

    _form(manager, f"/sandik/{sid}/guncelle", token, dict(fields, is_debt_request_enabled="y"))
    with db_session:
        assert Sandik[sid].is_debt_request_enabled is True
    # Yönetici sayfasında ayar paneli yoktur, sandık ayarlarına bağlantı vardır
    page = manager.get(f"/sandik/{sid}/borc-talepleri", base_url=BASE_URL).get_data(as_text=True)
    assert f"/sandik/{sid}/guncelle" in page and "debt-request-settings-form" not in page


def test_intro_page_is_public(app):
    page = app.test_client().get("/borc-talebi-nasil-isler", base_url=BASE_URL)
    assert page.status_code == 200 and "Borç talebi nasıl işler?" in page.get_data(as_text=True)
    assert "tahmindir" in page.get_data(as_text=True)
