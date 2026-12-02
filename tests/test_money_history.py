"""`sandik/sandik/utils.py` -> sandıktaki paranın geçmişi (`/sandik/<id>/para-gecmisi`) için testler.

En önemli kural: bugünle biten noktadaki kasa değeri sandık detayındaki "Son durum"la
(`Sandik.get_final_status`) birebir aynıdır; üyelerdeki borç da verilen borç - ödenen taksittir.
"""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from pony.orm import db_session, flush

from sandik.app import create_app

from sandik.general import utils as general_utils
from sandik.sandik import utils as sandik_utils
from sandik.transaction import db as transaction_db
from sandik.utils import period as period_utils
from sandik.utils.db_models import MoneyTransaction

from tests import factories


def _selection(**args):
    return general_utils.parse_history_selection({"dilim": "ay", "aralik": "12ay", **args})


def _unpaid_debts(sandik):
    return sandik.sum_of_debts() - sandik.sum_of_paid_installments()


@db_session
def test_todays_value_equals_the_final_status():
    wu = factories.make_web_user()
    sandik = factories.make_sandik(created_by=wu)
    share = factories.make_member_with_share(sandik=sandik, web_user=wu, created_by=wu)
    member = share.member_ref

    # Aidat kısmen ödenmiş, fazlası işleme konmadan duruyor; gelecek ayın aidatı önceden ödenmiş.
    factories.pay_contribution_partially(share=share, term=period_utils.previous_period(), paid_amount=Decimal("130"),
                                         created_by=wu)
    future = factories.make_contribution(share=share, term=period_utils.next_period(), created_by=wu)
    prepaid = factories.make_money_transaction(member=member, amount=Decimal("1000"), created_by=wu)
    factories.make_sub_receipt(money_transaction=prepaid, amount=Decimal("40"), created_by=wu, contribution_ref=future)
    # 600 TL borç, 3 taksit; ilk taksit kısmen ödenmiş.
    debt = factories.make_debt(share=share, amount=Decimal("600"), created_by=wu, number_of_installment=3)
    installment = min(debt.installments_set, key=lambda i: i.term)
    factories.make_sub_receipt(money_transaction=prepaid, amount=Decimal("50"), created_by=wu,
                               installment_ref=installment)
    # İşleme konmamış paranın 5 TL'si üyeye geri verilmiş.
    refund = factories.make_money_transaction(member=member, amount=Decimal("5"), created_by=wu,
                                              type=MoneyTransaction.TYPE.EXPENSE)
    transaction_db.create_retracted(amount=Decimal("5"), untreated_money_transaction=prepaid, money_transaction=refund,
                                    created_by=wu)
    flush()

    history = sandik_utils.get_money_history(sandik, _selection())

    assert history["points"][-1] == date.today()
    assert history["cash"][-1] == sandik.get_final_status() == Decimal("1130") - Decimal("600") - Decimal("5")
    assert history["debt"][-1] == _unpaid_debts(sandik) == Decimal("550")
    assert history["total"][-1] == history["cash"][-1] + history["debt"][-1]
    assert history["chart"]["cash"][-1] == str(history["cash"][-1])


@db_session
def test_a_removed_members_money_is_counted_while_it_was_in_the_sandik():
    wu = factories.make_web_user()
    sandik = factories.make_sandik(created_by=wu)
    staying = factories.make_member_with_share(sandik=sandik, created_by=wu)
    leaving = factories.make_member_with_share(sandik=sandik, created_by=wu)
    three_months_ago = period_utils.period_to_date(period_utils.previous_period(3))

    for share in (staying, leaving):
        contribution = factories.make_contribution(share=share, term=period_utils.previous_period(3), created_by=wu,
                                                   amount=Decimal("200"))
        mt = factories.make_money_transaction(member=share.member_ref, amount=Decimal("250"), created_by=wu,
                                              date=three_months_ago)
        factories.make_sub_receipt(money_transaction=mt, amount=Decimal("200"), created_by=wu,
                                   contribution_ref=contribution)
    flush()
    sandik_utils.remove_member_from_sandik(member=leaving.member_ref, removed_by=wu)
    flush()

    history = sandik_utils.get_money_history(sandik, _selection())

    assert not leaving.member_ref.is_active
    assert history["cash"][-1] == sandik.get_final_status() == Decimal("250")
    # Üç ay önceki ayın sonunda ikisinin de parası sandıktaydı
    index = history["points"].index(general_utils.last_day_of_month(three_months_ago))
    assert history["cash"][index] == Decimal("500")
    assert history["cash"][index - 1] == 0


@db_session
def test_debt_is_counted_from_its_date_and_installments_from_their_payment():
    wu = factories.make_web_user()
    sandik = factories.make_sandik(created_by=wu)
    share = factories.make_member_with_share(sandik=sandik, created_by=wu)
    member = share.member_ref
    two_months_ago = period_utils.period_to_date(period_utils.previous_period(2))

    factories.make_money_transaction(member=member, amount=Decimal("1000"), created_by=wu,
                                               date=two_months_ago)
    loan = factories.make_money_transaction(member=member, amount=Decimal("300"), created_by=wu, date=two_months_ago,
                                            type=MoneyTransaction.TYPE.EXPENSE)
    debt = factories.make_debt(share=share, amount=Decimal("300"), created_by=wu, number_of_installment=3,
                               money_transaction=loan)
    payment = factories.make_money_transaction(member=member, amount=Decimal("100"), created_by=wu,
                                               date=date.today() - timedelta(days=1))
    factories.make_sub_receipt(money_transaction=payment, amount=Decimal("100"), created_by=wu,
                               installment_ref=min(debt.installments_set, key=lambda i: i.term))
    flush()

    history = sandik_utils.get_money_history(sandik, _selection(dilim="gun", aralik="12ay"))
    index = history["points"].index(two_months_ago)

    assert history["cash"][index - 1] == 0 and history["debt"][index - 1] == 0
    assert history["cash"][index] == Decimal("700")
    assert history["debt"][index] == Decimal("300")
    assert history["total"][index] == Decimal("1000")
    assert history["cash"][-1] == sandik.get_final_status() == Decimal("800")
    assert history["debt"][-1] == _unpaid_debts(sandik) == Decimal("200")
    # Günlük dilimde tablo yalnızca değişen günleri (ve aralığın uçlarını) listeler
    listed = [history["points"][i] for i in history["row_indexes"]]
    assert listed == [date.today(), date.today() - timedelta(days=1), two_months_ago, history["points"][0]]


@db_session
def test_future_dated_transactions_count_today_and_undated_ones_from_the_first_real_day():
    wu = factories.make_web_user()
    sandik = factories.make_sandik(created_by=wu)
    member = factories.make_member_with_share(sandik=sandik, created_by=wu).member_ref
    first_real_day = period_utils.period_to_date(period_utils.previous_period(5)) + timedelta(days=9)

    factories.make_money_transaction(member=member, amount=Decimal("70"), created_by=wu, date=date(1900, 1, 1))
    factories.make_money_transaction(member=member, amount=Decimal("30"), created_by=wu, date=first_real_day)
    factories.make_money_transaction(member=member, amount=Decimal("5"), created_by=wu,
                                     date=date.today() + timedelta(days=20))
    flush()

    history = sandik_utils.get_money_history(sandik, _selection(aralik="tumu"))

    assert history["undated_count"] == 1
    # "Tümü" 1900'den değil ilk gerçek hareketin ayından başlar
    assert history["start_date"] == first_real_day.replace(day=1)
    assert history["cash"][0] == Decimal("100")
    assert history["cash"][-1] == sandik.get_final_status() == Decimal("105")


@db_session
def test_custom_range_and_empty_sandik():
    wu = factories.make_web_user()
    sandik = factories.make_sandik(created_by=wu)
    start, end = period_utils.previous_period(4), period_utils.previous_period(2)

    history = sandik_utils.get_money_history(sandik, _selection(baslangic=end, bitis=start, dilim="ay"))

    assert history["start_date"] == period_utils.period_to_date(start)
    assert history["points"] == [general_utils.last_day_of_month(period_utils.period_to_date(p))
                                 for p in (start, period_utils.previous_period(3), end)]
    assert history["cash"] == [0, 0, 0]
    assert history["cash_change"] == [None, 0, 0]


# --- Sayfa ---

@pytest.fixture
def app():
    flask_app = create_app()
    flask_app.config.update(TESTING=True, WTF_CSRF_ENABLED=False, SECRET_KEY="test")
    flask_app.secret_key = "test"
    return flask_app


def _client_for(app, web_user_id):
    client = app.test_client()
    with client.session_transaction() as session:
        session["_user_id"] = str(web_user_id)
        session["_fresh"] = True
    return client


def test_page_is_shown_to_members_and_remembers_the_selection(app):
    with db_session:
        wu = factories.make_web_user()
        outsider = factories.make_web_user()
        sandik = factories.make_sandik(created_by=wu)
        member = factories.make_member_with_share(sandik=sandik, web_user=wu, created_by=wu).member_ref
        factories.make_money_transaction(member=member, amount=Decimal("1250"), created_by=wu)
        flush()
        ids = wu.id, outsider.id, sandik.id

    client = _client_for(app, ids[0])
    url = f"/sandik/{ids[2]}/para-gecmisi"
    response = client.get(url + "?aralik=3yil&dilim=hafta")
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Sandıktaki para" in html and "1.250" in html
    assert "history_chart.js" in html
    assert f"Path={url}" in response.headers["Set-Cookie"]
    # Parametresiz açılınca son seçim kullanılır
    html = client.get(url).get_data(as_text=True)
    assert '<option value="hafta" selected>' in html
    # Sandık detayından ve sol menüden bağlantı
    assert url in client.get(f"/sandik/{ids[2]}/detay").get_data(as_text=True)

    assert _client_for(app, ids[1]).get(url).status_code == 403


def test_debt_history_page_still_renders_with_the_shared_chart_code(app):
    with db_session:
        wu = factories.make_web_user()
        sandik = factories.make_sandik(created_by=wu)
        factories.make_member_with_share(sandik=sandik, web_user=wu, created_by=wu)
        flush()
        wu_id = wu.id

    html = _client_for(app, wu_id).get("/borc-gecmisi").get_data(as_text=True)
    assert "HistoryChart.TimeAxis" in html and "history_chart.js" in html
