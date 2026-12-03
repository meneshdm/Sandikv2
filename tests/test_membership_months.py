"""Sandık kurallarında üyelik süresi (`{uyelik_ay}`).

"Yeni üye ilk 3 ay borç alamaz" gibi bir kural, borç limiti kuralına koşul olarak yazılır:
koşul `{uyelik_ay}<3`, değer `0`. Kural yalnızca borç limitinde bilinir; başka kural türüne yazılırsa
kural eklenirken reddedilir (yoksa ilk borçta hata verirdi).
"""
import re
from datetime import date
from decimal import Decimal

import pytest
from dateutil.relativedelta import relativedelta
from pony.orm import db_session, flush

from sandik.sandik import utils as sandik_utils
from sandik.sandik.exceptions import InvalidRuleFormula
from sandik.utils import period as period_utils, sandik_preferences
from sandik.utils.db_models import SandikRule

from tests import factories


@pytest.mark.parametrize("joined, today, expected", [
    (date(2026, 9, 15), date(2026, 12, 14), 2),
    (date(2026, 9, 15), date(2026, 12, 15), 3),
    (date(2026, 1, 31), date(2026, 2, 27), 0),
    (date(2026, 1, 31), date(2026, 2, 28), 1),  # 31 Ocak + 1 ay = 28 Şubat (ay sonu)
    (date(2024, 12, 3), date(2026, 12, 3), 24),
    (date(2026, 12, 3), date(2026, 12, 3), 0),
    (date(2027, 1, 1), date(2026, 12, 3), 0),  # üyelik tarihi ileride
    (date(1900, 1, 1), date(2026, 12, 3), 1523),  # tarihsiz kayıtlar 1900 ile girilir
])
@db_session
def test_membership_months_counts_completed_months(joined, today, expected):
    wu = factories.make_web_user()
    sandik = factories.make_sandik(created_by=wu)
    member = factories.make_member(sandik=sandik, web_user=wu, created_by=wu, date_of_membership=joined)

    assert member.membership_months(today=today) == expected


def setup_sandik_with_waiting_rule(months_ago):
    """İlk kural yeni üyeye 0 der, ikincisi hisse aidatının 3 katı."""
    wu = factories.make_web_user()
    sandik = factories.make_sandik(created_by=wu, contribution_amount=Decimal("100"))
    factories.make_sandik_rule(sandik=sandik, created_by=wu, type=SandikRule.TYPE.MAX_AMOUNT_OF_DEBT, order=1,
                               condition_formula="{uyelik_ay}<3", value_formula="0")
    factories.make_sandik_rule(sandik=sandik, created_by=wu, type=SandikRule.TYPE.MAX_AMOUNT_OF_DEBT, order=2,
                               value_formula="{hisse_toplam_aidat}*3")
    joined = date.today() - relativedelta(months=months_ago)
    member = factories.make_member(sandik=sandik, web_user=wu, created_by=wu, date_of_membership=joined)
    share = factories.make_share(member=member, created_by=wu)
    factories.pay_contribution_partially(share=share, term=period_utils.current_period(), paid_amount=Decimal("1000"),
                                         created_by=wu, contribution_amount=Decimal("1000"))
    flush()
    return sandik, member


@db_session
def test_new_member_cannot_borrow_while_waiting_rule_holds():
    sandik, member = setup_sandik_with_waiting_rule(months_ago=2)

    assert member.membership_months() == 2
    assert sandik_preferences.remaining_debt_balance(sandik=sandik, whose=member) == Decimal("0")


@db_session
def test_member_borrows_by_the_next_rule_after_waiting_period():
    sandik, member = setup_sandik_with_waiting_rule(months_ago=3)

    assert member.membership_months() == 3
    assert sandik_preferences.remaining_debt_balance(sandik=sandik, whose=member) == Decimal("3000")


@pytest.mark.parametrize("rule_type, condition, value", [
    (SandikRule.TYPE.MAX_AMOUNT_OF_DEBT, "{uyelik_ay}<3", "0"),
    (SandikRule.TYPE.MAX_AMOUNT_OF_DEBT, "", "{hisse_toplam_aidat}*3+{uyelik_ay}"),
    (SandikRule.TYPE.MAX_NUMBER_OF_INSTALLMENT, "{borc-miktari}<=9999", "5"),
    (SandikRule.TYPE.MAX_NUMBER_OF_SHARE, "", "4"),
])
@db_session
def test_variables_allowed_in_the_rule_type_are_accepted(rule_type, condition, value):
    wu = factories.make_web_user()
    sandik = factories.make_sandik(created_by=wu)

    rule = sandik_utils.add_sandik_rule_to_sandik(condition_formula=condition, value_formula=value,
                                                  type=str(rule_type), sandik=sandik, created_by=wu)
    assert rule.value_formula == value


@pytest.mark.parametrize("rule_type, condition, value", [
    (SandikRule.TYPE.MAX_NUMBER_OF_INSTALLMENT, "{uyelik_ay}<3", "1"),
    (SandikRule.TYPE.MAX_NUMBER_OF_SHARE, "{uyelik_ay}<12", "1"),
    (SandikRule.TYPE.MAX_NUMBER_OF_INSTALLMENT, "", "{hisse_toplam_aidat}/1000"),
    (SandikRule.TYPE.MAX_AMOUNT_OF_DEBT, "{borc-miktari}<=5000", "5000"),
])
@db_session
def test_variable_without_a_value_in_the_rule_type_is_rejected(rule_type, condition, value):
    wu = factories.make_web_user()
    sandik = factories.make_sandik(created_by=wu)

    with pytest.raises(InvalidRuleFormula, match="kuralında kullanılamaz"):
        sandik_utils.add_sandik_rule_to_sandik(condition_formula=condition, value_formula=value,
                                               type=str(rule_type), sandik=sandik, created_by=wu)
    assert sandik.sandik_rules_set.count() == 0


@pytest.fixture
def app():
    from sandik.app import create_app
    flask_app = create_app()
    flask_app.config.update(TESTING=True, SECRET_KEY="test")
    flask_app.secret_key = "test"
    return flask_app


def test_add_rule_page_offers_the_variable_and_explains_where_it_can_be_used(app):
    base_url = "https://localhost"
    with db_session:
        manager = factories.make_web_user()
        sandik = factories.make_sandik(created_by=manager)
        flush()
        ids = dict(manager=manager.id, sandik=sandik.id)

    client = app.test_client()
    with client.session_transaction(base_url=base_url) as session:
        session["_user_id"] = str(ids["manager"])
        session["_fresh"] = True
    url = f"/sandik/{ids['sandik']}/sandik-kurali-ekle"
    page = client.get(url, base_url=base_url).get_data(as_text=True)
    assert 'id="uyelik_ay"' in page
    token = re.search(r'<meta name="csrf-token" content="([^"]+)"', page).group(1)

    def post(rule_type, condition_formula, value_formula):
        return client.post(url, base_url=base_url, headers={"Referer": base_url + url}, data={
            "csrf_token": token, "type": str(rule_type), "condition_formula": condition_formula,
            "value_formula": value_formula})

    response = post(SandikRule.TYPE.MAX_NUMBER_OF_INSTALLMENT, "{uyelik_ay}<3", "1")
    assert response.status_code == 200
    assert "kuralında kullanılamaz" in response.get_data(as_text=True)
    with db_session:
        assert SandikRule.select().count() == 0

    assert post(SandikRule.TYPE.MAX_AMOUNT_OF_DEBT, "{uyelik_ay}<3", "0").status_code == 302
    with db_session:
        assert [(r.condition_formula, r.value_formula) for r in SandikRule.select()] == [("{uyelik_ay}<3", "0")]
