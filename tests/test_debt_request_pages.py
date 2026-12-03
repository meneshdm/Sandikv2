"""Borç talebi sayfaları: yetki, CSRF, üye sohbet uçları ve yönetici işlemleri (Flask test istemcisiyle)."""
import re
from datetime import date, timedelta
from decimal import Decimal

import pytest
from pony.orm import db_session, flush

from sandik.app import create_app
from sandik.auth import login_limit
from sandik.debt_request import db as dr_db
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
        dr_db.update_settings(sandik, updated_by=manager, is_enabled=True)
        flush()
        return {"sandik": sandik.id, "manager": manager.id, "a": members[0].web_user_ref.id,
                "b": members[1].web_user_ref.id, "stranger": stranger.id}


def test_member_flow_preview_send_and_cancel(app, world):
    sid = world["sandik"]
    client = _client(app, world["a"])
    token = _token(client, sid)

    status = client.get(f"/sandik/{sid}/borc-iste/durum", base_url=BASE_URL).get_json()
    assert status["enabled"] and Decimal(status["max_amount"]["value"]) == 3000 and status["waiting_request"] is None

    check = _json(client, f"/sandik/{sid}/borc-iste/kontrol", {"amount": "5000"}, token).get_json()
    assert not check["result"] and "en fazla" in check["problems"][0]

    preview = _json(client, f"/sandik/{sid}/borc-iste/tahmin", {"amount": "1500", "needed_date": SOON},
                    token).get_json()
    assert preview["result"] and preview["preview"]["state"] == "ready"
    assert preview["preview"]["estimate"]["kind"] == "now"

    past = _json(client, f"/sandik/{sid}/borc-iste/tahmin",
                 {"amount": "1500", "needed_date": "2000-01-01"}, token).get_json()
    assert past["problems"] == ["Geçmiş bir tarih seçilemez."]

    sent = _json(client, f"/sandik/{sid}/borc-iste/gonder",
                 {"amount": "1500", "needed_date": SOON, "number_of_installment": 5, "note": "<b>x</b>"},
                 token).get_json()
    assert sent["result"] and sent["request"]["queue_number"] == 1
    again = _json(client, f"/sandik/{sid}/borc-iste/gonder",
                  {"amount": "500", "needed_date": SOON, "number_of_installment": 1}, token)
    assert again.status_code == 400

    # Başka üye bu talebi iptal edemez
    other = _client(app, world["b"])
    assert _json(other, f"/sandik/{sid}/borc-iste/{sent['request']['id']}/iptal", {},
                 _token(other, sid)).status_code == 404

    assert _json(client, f"/sandik/{sid}/borc-iste/{sent['request']['id']}/iptal", {}, token).get_json()["result"]
    with db_session:
        assert DebtRequest[sent["request"]["id"]].status == DebtRequest.STATUS.CANCELLED


def test_json_endpoints_need_csrf_and_membership(app, world):
    sid = world["sandik"]
    client = _client(app, world["a"])
    assert _json(client, f"/sandik/{sid}/borc-iste/gonder",
                 {"amount": "500", "needed_date": SOON, "number_of_installment": 1}).status_code == 400

    stranger = _client(app, world["stranger"])
    assert stranger.get(f"/sandik/{sid}/borc-iste/durum", base_url=BASE_URL).status_code == 403
    # Üye yönetici sayfasını göremez
    assert client.get(f"/sandik/{sid}/borc-talepleri", base_url=BASE_URL).status_code in (302, 403)


def test_manager_sees_queue_and_approves(app, world):
    sid = world["sandik"]
    member_client = _client(app, world["a"])
    sent = _json(member_client, f"/sandik/{sid}/borc-iste/gonder",
                 {"amount": "2000", "needed_date": SOON, "number_of_installment": 4, "note": "<script>x</script>"},
                 _token(member_client, sid)).get_json()
    request_id = sent["request"]["id"]

    manager = _client(app, world["manager"])
    page = manager.get(f"/sandik/{sid}/borc-talepleri", base_url=BASE_URL).get_data(as_text=True)
    assert "Borç alma sırası" in page and "Parayı gönderdim, işle" in page
    assert "<script>x</script>" not in page  # not kaçışlanır
    token = re.search(r'<meta name="csrf-token" content="([^"]+)"', page).group(1)

    response = _form(manager, f"/sandik/{sid}/borc-talepleri/{request_id}/ver", token)
    assert response.status_code == 302
    with db_session:
        request = DebtRequest[request_id]
        assert request.status == DebtRequest.STATUS.APPROVED and request.money_transaction_ref is not None
        assert request.member_ref.get_unpaid_debts().count() == 1

        # Para işlemi silinirse (borç geri alındı) talep yeniden beklemeye döner
        transaction_utils.remove_money_transaction(request.money_transaction_ref, removed_by=request.resolved_by_ref)
        flush()
        assert request.status == DebtRequest.STATUS.WAITING and request.money_transaction_ref is None

    response = _form(manager, f"/sandik/{sid}/borc-talepleri/{request_id}/reddet", token, {"reason": "Kasa yok"})
    assert response.status_code == 302
    with db_session:
        assert DebtRequest[request_id].status == DebtRequest.STATUS.REJECTED
        assert DebtRequest[request_id].resolution_note == "Kasa yok"


def test_settings_turn_feature_off(app, world):
    sid = world["sandik"]
    manager = _client(app, world["manager"])
    page = manager.get(f"/sandik/{sid}/borc-talepleri", base_url=BASE_URL).get_data(as_text=True)
    token = re.search(r'<meta name="csrf-token" content="([^"]+)"', page).group(1)
    _form(manager, f"/sandik/{sid}/borc-talepleri/ayarlar", token, {"wait_months": "2"})  # kutu işaretsiz: kapalı

    member = _client(app, world["a"])
    assert member.get(f"/sandik/{sid}/borc-iste/durum", base_url=BASE_URL).get_json()["enabled"] is False
    with db_session:
        from sandik.utils.db_models import Sandik
        settings = Sandik[sid].get_debt_request_settings()
        assert settings.wait_months == 2 and not settings.is_enabled
