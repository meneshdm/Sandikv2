"""Borç talebi (`sandik/debt_request/utils.py`): kurallara uygunluk, sıra ve yöneticiye öneri."""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from pony.orm import db_session, flush

from sandik.debt_request import db as dr_db, utils
from sandik.debt_request.exceptions import DebtRequestIsNotWaiting, InvalidDebtRequest
from sandik.utils import period as period_utils
from sandik.utils.db_models import DebtRequest, SandikRule

from tests import factories

TODAY = date.today()
SOON = TODAY + timedelta(days=7)
LONG_AGO = TODAY - timedelta(days=400)


def setup_sandik(enabled=True):
    admin = factories.make_web_user()
    sandik = factories.make_sandik(created_by=admin, contribution_amount=Decimal("250"))
    factories.make_sandik_rule(sandik=sandik, created_by=admin, type=SandikRule.TYPE.MAX_AMOUNT_OF_DEBT,
                               value_formula="{hisse_toplam_aidat}*3")
    factories.make_sandik_rule(sandik=sandik, created_by=admin, type=SandikRule.TYPE.MAX_NUMBER_OF_INSTALLMENT,
                               value_formula="5", condition_formula="{borc-miktari}<2500", order=1)
    factories.make_sandik_rule(sandik=sandik, created_by=admin, type=SandikRule.TYPE.MAX_NUMBER_OF_INSTALLMENT,
                               value_formula="10", order=2)
    if enabled:
        dr_db.update_settings(sandik, updated_by=admin, is_enabled=True)
    return admin, sandik


def add_member(sandik, admin, paid, opened=LONG_AGO):
    member = factories.make_member(sandik=sandik, created_by=admin, date_of_membership=opened)
    share = factories.make_share(member=member, created_by=admin, date_of_opening=opened)
    if paid:
        factories.pay_contribution_partially(share=share, term=period_utils.current_period(), paid_amount=paid,
                                             created_by=admin, contribution_amount=paid)
    flush()
    return member


@db_session
def test_feature_is_off_until_enabled():
    admin, sandik = setup_sandik(enabled=False)
    member = add_member(sandik, admin, paid=Decimal("1000"))

    problems, _ = utils.check_request(member, Decimal("500"), SOON, 5)
    assert problems == ["Bu sandıkta borç talebi özelliği açık değil."]


@db_session
def test_limit_and_installment_rules_are_checked():
    admin, sandik = setup_sandik()
    member = add_member(sandik, admin, paid=Decimal("1000"))  # limit 3.000

    problems, info = utils.check_request(member, Decimal("2000"), SOON, 5)
    assert problems == [] and info["max_amount"] == Decimal("3000") and info["max_installments"] == 5

    problems, _ = utils.check_request(member, Decimal("3500"), SOON, 5)
    assert any("en fazla" in p for p in problems)

    problems, _ = utils.check_request(member, Decimal("2000"), SOON, 6)
    assert any("en fazla 5 taksit" in p for p in problems)


@db_session
def test_new_member_waiting_period_and_needed_date():
    admin, sandik = setup_sandik()
    new = add_member(sandik, admin, paid=Decimal("1000"), opened=TODAY - timedelta(days=40))
    old = add_member(sandik, admin, paid=Decimal("1000"))

    problems, _ = utils.check_request(new, Decimal("400"), SOON, 1)
    assert problems == ["Yeni üyeler ilk 3 ay borç alamıyor."]

    problems, _ = utils.check_request(old, Decimal("400"), TODAY - timedelta(days=1), 1)
    assert problems == ["Geçmiş bir tarih seçilemez."]
    problems, _ = utils.check_request(old, Decimal("400"), TODAY + timedelta(days=800), 1)
    assert any("En fazla 24 ay" in p for p in problems)


@db_session
def test_only_one_waiting_request_per_member():
    admin, sandik = setup_sandik()
    member = add_member(sandik, admin, paid=Decimal("1000"))
    utils.create_request(member, Decimal("500"), SOON, 5, created_by=member.web_user_ref)

    with pytest.raises(InvalidDebtRequest):
        utils.create_request(member, Decimal("500"), SOON, 5, created_by=member.web_user_ref)


@db_session
def test_queue_uses_official_priority_only_among_requesters():
    """Resmi sırada üstte olan ama talep etmeyen üye kimseyi bekletmez."""
    admin, sandik = setup_sandik()
    add_member(sandik, admin, paid=Decimal("1000"), opened=LONG_AGO)
    b = add_member(sandik, admin, paid=Decimal("1000"), opened=LONG_AGO + timedelta(days=1))
    c = add_member(sandik, admin, paid=Decimal("1000"), opened=LONG_AGO + timedelta(days=2))
    # Kasada 3.000 var. A talep etmiyor; önce C, sonra B ister.
    req_c = utils.create_request(c, Decimal("2000"), SOON, 5, created_by=c.web_user_ref)
    req_b = utils.create_request(b, Decimal("2000"), SOON, 5, created_by=b.web_user_ref)
    flush()

    plan = utils.build_plan(sandik)
    assert plan["cash"] == Decimal("3000")
    assert [i["request"] for i in plan["items"]] == [req_b, req_c]  # B resmi sırada önde
    assert plan["items"][0]["state"] == utils.ITEM_STATE.READY
    assert plan["items"][1]["state"] == utils.ITEM_STATE.WAITING_CASH
    assert plan["items"][1]["ahead_amount"] == Decimal("2000")
    assert [i["priority_number"] for i in plan["items"]] == [2, 3] and plan["priority_total"] == 3


@db_session
def test_smaller_request_cannot_jump_a_waiting_one():
    admin, sandik = setup_sandik()
    a = add_member(sandik, admin, paid=Decimal("1000"), opened=LONG_AGO)
    b = add_member(sandik, admin, paid=Decimal("1000"), opened=LONG_AGO + timedelta(days=1))
    # Kasa 2.000. A 3.000 ister (yetmez), B 1.000 ister: A'yı geçemez.
    utils.create_request(a, Decimal("3000"), SOON, 10, created_by=a.web_user_ref)
    req_b = utils.create_request(b, Decimal("1000"), SOON, 5, created_by=b.web_user_ref)
    flush()

    states = {i["request"]: i["state"] for i in utils.build_plan(sandik)["items"]}
    assert states[req_b] == utils.ITEM_STATE.WAITING_CASH


@db_session
def test_forecast_counts_future_contributions_and_installments():
    admin, sandik = setup_sandik()
    a = add_member(sandik, admin, paid=Decimal("1000"))  # aylık 250 aidat
    add_member(sandik, admin, paid=Decimal("1000"))
    utils.approve_request(utils.create_request(a, Decimal("1000"), SOON, 2, created_by=a.web_user_ref),
                          approved_by=admin)  # 2 x 500 taksit, gelecek aydan başlar
    flush()

    forecast = dict(utils.cash_forecast(sandik, months=4))
    p0, p1, p2, p3 = utils.forecast_periods(4)
    cash = sandik.get_final_status()  # 1.000
    # Bu ayın aidatları ödendi (factories ödenmiş aidat açar); sonraki aylarda 2 x 250 aidat + taksit
    assert forecast[p0] == cash
    assert forecast[p1] == cash + 500 + 500
    assert forecast[p2] == cash + 1000 + 1000
    assert forecast[p3] == cash + 1000 + 1000 + 500


@db_session
def test_estimate_tells_when_money_will_be_there():
    admin, sandik = setup_sandik()
    a = add_member(sandik, admin, paid=Decimal("1000"), opened=LONG_AGO)
    b = add_member(sandik, admin, paid=Decimal("1000"), opened=LONG_AGO + timedelta(days=1))
    # Kasa 2.000; her ay 500 aidat girer. A 2.000 alır (hazır), B 1.500 ister: 3 ay sonra birikir.
    req_a = utils.create_request(a, Decimal("2000"), SOON, 5, created_by=a.web_user_ref)
    req_b = utils.create_request(b, Decimal("1500"), SOON, 5, created_by=b.web_user_ref)
    flush()

    items = {i["request"]: i for i in utils.build_plan(sandik)["items"]}
    assert items[req_a]["estimate"]["kind"] == "now"
    estimate = items[req_b]["estimate"]
    assert estimate["kind"] == "period" and estimate["period"] == utils.forecast_periods(4)[3]
    assert estimate["on_time"] is False  # 1 hafta sonrasına istemişti

    late_ok = utils.preview_for_member(b, Decimal("1500"), TODAY + timedelta(days=200))
    assert late_ok["queue_number"] == 3 and late_ok["estimate"]["on_time"] is True  # hipotetik ikinci talep


@db_session
def test_approve_writes_the_debt_and_closes_the_request():
    admin, sandik = setup_sandik()
    a = add_member(sandik, admin, paid=Decimal("1000"))
    add_member(sandik, admin, paid=Decimal("1000"))
    request = utils.create_request(a, Decimal("2000"), SOON, 4, created_by=a.web_user_ref)
    flush()

    money_transaction = utils.approve_request(request, approved_by=admin)
    flush()

    assert request.status == DebtRequest.STATUS.APPROVED
    assert request.money_transaction_ref == money_transaction
    debts = list(a.get_unpaid_debts())
    assert len(debts) == 1 and debts[0].amount == Decimal("2000") and debts[0].number_of_installment == 4
    assert sandik.get_final_status() == Decimal("0")
    with pytest.raises(DebtRequestIsNotWaiting):
        utils.approve_request(request, approved_by=admin)


@db_session
def test_member_view_hides_other_members():
    admin, sandik = setup_sandik()
    a = add_member(sandik, admin, paid=Decimal("1000"), opened=LONG_AGO)
    b = add_member(sandik, admin, paid=Decimal("1000"), opened=LONG_AGO + timedelta(days=1))
    utils.create_request(a, Decimal("1500"), SOON, 5, created_by=a.web_user_ref)
    req_b = utils.create_request(b, Decimal("1500"), SOON, 5, created_by=b.web_user_ref)
    utils.approve_request(dr_db.get_waiting_request_of_member(a), approved_by=admin)
    flush()

    view = utils.describe_request_for_member(req_b)
    assert view["queue_number"] == 1 and view["ahead_count"] == 0
    assert view["state"] == utils.ITEM_STATE.WAITING_CASH  # kasada 500 kaldı
    assert "Üye" not in str(view)  # başka üyenin adı yok
