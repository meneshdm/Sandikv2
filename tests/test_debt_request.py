"""Borç talebi (`sandik/debt_request/utils.py`): kurallara uygunluk, sıra ve yöneticiye öneri."""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from pony.orm import db_session, flush

from sandik.debt_request import db as dr_db, forms, utils
from sandik.debt_request.exceptions import DebtRequestIsNotWaiting
from sandik.transaction import utils as transaction_utils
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
    sandik.is_debt_request_enabled = enabled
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
def test_new_member_waiting_period_is_a_rule_and_needed_date_is_checked():
    """"Yeni üye ilk N ay borç alamaz" ayrı bir ayar değil, `{uyelik_ay}` ile yazılmış borç limiti kuralıdır."""
    admin, sandik = setup_sandik()
    factories.make_sandik_rule(sandik=sandik, created_by=admin, type=SandikRule.TYPE.MAX_AMOUNT_OF_DEBT,
                               value_formula="0", condition_formula="{uyelik_ay}<3", order=0)
    new = add_member(sandik, admin, paid=Decimal("1000"), opened=TODAY - timedelta(days=40))
    old = add_member(sandik, admin, paid=Decimal("1000"))

    problems, _ = utils.check_request(new, Decimal("400"), SOON, 1)
    assert problems == [utils.NO_LIMIT_TEXT]
    assert utils.get_member_overview(new)["block_reason"] == utils.NO_LIMIT_TEXT
    assert utils.check_request(old, Decimal("400"), SOON, 1)[0] == []

    problems, _ = utils.check_request(old, Decimal("400"), TODAY - timedelta(days=1), 1)
    assert problems == ["Geçmiş bir tarih seçilemez."]
    problems, _ = utils.check_request(old, Decimal("400"), TODAY + timedelta(days=800), 1)
    assert any("En fazla 24 ay" in p for p in problems)


@db_session
def test_each_waiting_request_is_checked_against_the_limit_on_its_own():
    """Birden çok bekleyen talep olabilir ve her biri limite ayrı ayrı bakar (Muhammed istedi, PR #77): bekleyenlerin
    toplamı limiti geçebilir, çünkü üye her birinin tarihinde o limite ulaşmış olabilir."""
    admin, sandik = setup_sandik()
    member = add_member(sandik, admin, paid=Decimal("1000"))  # limit 3.000
    first = utils.create_request(member, Decimal("2500"), SOON, 5, created_by=member.web_user_ref)
    second = utils.create_request(member, Decimal("3000"), SOON, 5, created_by=member.web_user_ref)
    flush()

    overview = utils.get_member_overview(member)
    assert [r["id"] for r in overview["waiting_requests"]] == [first.id, second.id]
    assert overview["max_amount"] == Decimal("3000") and overview["block_reason"] is None
    # İkinci talebin sırası hesaplanırken ilki verilmiş sayılmaz: ikisi de sırada, ikisi de limitin içinde
    states = {i["request"]: i["state"] for i in utils.build_plan(sandik)["items"]}
    assert utils.ITEM_STATE.OVER_LIMIT not in states.values() and len(states) == 2
    problems, _ = utils.check_request(member, Decimal("3500"), SOON, 5)
    assert problems == ["Kurallara göre şu an en fazla 3.000 ₺ isteyebilirsiniz."]


@db_session
def test_request_over_a_lowered_limit_is_marked_in_the_plan():
    """Talep gönderildikten sonra limit düşerse limiti aşan talep "limit aşıldı" olur, diğeri etkilenmez."""
    admin, sandik = setup_sandik()
    member = add_member(sandik, admin, paid=Decimal("1000"))  # limit 3.000
    add_member(sandik, admin, paid=Decimal("1000"))
    add_member(sandik, admin, paid=Decimal("1000"))  # kasa 3.000
    first = utils.create_request(member, Decimal("2000"), SOON, 5, created_by=member.web_user_ref)
    second = utils.create_request(member, Decimal("1000"), SOON, 5, created_by=member.web_user_ref)
    flush()

    for rule in sandik.sandik_rules_set.filter(lambda r: r.type == SandikRule.TYPE.MAX_AMOUNT_OF_DEBT):
        rule.value_formula = "{hisse_toplam_aidat}*1.5"
    flush()
    items = {i["request"]: i for i in utils.build_plan(sandik)["items"]}
    assert items[first]["state"] == utils.ITEM_STATE.OVER_LIMIT and items[first]["limit"] == Decimal("1500")
    assert items[second]["state"] == utils.ITEM_STATE.READY


@pytest.mark.parametrize("text, expected", [
    ("5000", "5000"), ("5.000", "5000"), ("5.000,50", "5000.50"), ("1,5", "1.5"), ("1500.5", "1500.5"),
    ("1.500.000", "1500000"), (" 5 000 ₺ ", "5000"), ("5000.00", "5000.00"),
    ("beş bin", None), ("5a", None), ("", None), (None, None), ("1,5,0", None), ("-5", None),
])
def test_amount_text_is_read_the_turkish_way(text, expected):
    """"5.000" eskiden 5 diye okunuyordu (PR #77)."""
    value = forms.parse_amount_text(text)
    assert value == (Decimal(expected) if expected is not None else None)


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

    # "Verildi" ayrı bir durum değildir: talebi verildi yapan, bağlı para işlemidir (Muhammed istedi, PR #77)
    assert request.money_transaction_ref == money_transaction
    assert request.is_given() and not request.is_waiting() and request.status_str() == "Verildi"
    debts = list(a.get_unpaid_debts())
    assert len(debts) == 1 and debts[0].amount == Decimal("2000") and debts[0].number_of_installment == 4
    assert sandik.get_final_status() == Decimal("0")
    with pytest.raises(DebtRequestIsNotWaiting):
        utils.approve_request(request, approved_by=admin)

    # Para işlemi silinince (borç geri alındı) Pony bağı boşaltır, talep kendiliğinden yeniden bekler
    transaction_utils.remove_money_transaction(money_transaction, removed_by=admin)
    flush()
    assert request.money_transaction_ref is None and request.is_waiting()
    assert request in dr_db.get_waiting_requests_of_sandik(sandik)


@db_session
def test_member_view_hides_other_members():
    admin, sandik = setup_sandik()
    a = add_member(sandik, admin, paid=Decimal("1000"), opened=LONG_AGO)
    b = add_member(sandik, admin, paid=Decimal("1000"), opened=LONG_AGO + timedelta(days=1))
    utils.create_request(a, Decimal("1500"), SOON, 5, created_by=a.web_user_ref)
    req_b = utils.create_request(b, Decimal("1500"), SOON, 5, created_by=b.web_user_ref)
    utils.approve_request(dr_db.get_waiting_requests_of_member(a).first(), approved_by=admin)
    flush()

    view = utils.describe_request_for_member(req_b)
    assert view["queue_number"] == 1 and view["ahead_count"] == 0
    assert view["state"] == utils.ITEM_STATE.WAITING_CASH  # kasada 500 kaldı
    assert "Üye" not in str(view)  # başka üyenin adı yok
