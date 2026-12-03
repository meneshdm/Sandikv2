"""Sandık yedeği: Excel/SQL içeriği (`sandik/backup/sandik_backup.py`), tercih, e-posta
(`sandik/utils/sandik_backup_email.py`) ve sayfalar (`/sandik/<id>/yedek`). Duyurusu: `test_announcement.py`."""
import io
import re
import sqlite3
from datetime import date, timedelta
from decimal import Decimal

import pytest
from openpyxl import load_workbook
from pony.orm import db_session, flush

from sandik.auth import db as auth_db
from sandik.backup import sandik_backup
from sandik.sandik import db as sandik_db
from sandik.sandik.utils import get_members_financial_summary
from sandik.utils import period as period_utils
from sandik.utils import sandik_backup_email
from sandik.utils.db_models import Sandik, SandikBackupPreference, WebUser, MoneyTransaction

from tests import factories

BASE_URL = "https://localhost"


class Recorder:
    def __init__(self, fail_for=None):
        self.sent = []
        self.fail_for = fail_for or set()

    def __call__(self, to_address, subject, html, attachments=None):
        if to_address in self.fail_for:
            raise RuntimeError("smtp patladı")
        self.sent.append({"to": to_address, "subject": subject, "html": html, "attachments": attachments})


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SANDIKv2_REMINDER_EMAIL_SLEEP_SECONDS", "0")
    monkeypatch.delenv("SANDIKv2_REMINDER_EMAIL_TEST_ADDRESS", raising=False)


def _sandik(type=Sandik.TYPE.CLASSIC):
    """Başkan + sayman (yazma) + iki üye: aidat (kısmen ödenmiş), borç (bir taksiti ödenmiş), iade."""
    manager = factories.make_web_user(name="Başkan", surname="Yılmaz")
    sandik = factories.make_sandik(created_by=manager, name="Aile Sandığı", type=type)
    writer = factories.make_web_user(name="Sayman", surname="Kaya")
    sandik_db.create_sandik_authority(created_by=manager, name="Sayman", can_write=True, sandik_ref=sandik,
                                      web_users_set=writer)

    zeynep = factories.make_web_user(name="Zeynep", surname="Çelik", phone_number="5551112233")
    ahmet = factories.make_web_user(name="Ahmet", surname="Öz")
    share_z = factories.make_member_with_share(sandik=sandik, web_user=zeynep, created_by=manager)
    share_a = factories.make_member_with_share(sandik=sandik, web_user=ahmet, created_by=manager)
    term = period_utils.current_period()
    factories.pay_contribution_partially(share=share_z, term=term, paid_amount=Decimal("1500"), created_by=manager)
    factories.pay_contribution_partially(share=share_a, term=term, paid_amount=Decimal("40"), created_by=manager)
    debt = factories.make_debt(share=share_z, amount=Decimal("600"), created_by=manager, number_of_installment=3)
    first = sorted(debt.installments_set, key=lambda i: i.term)[0]
    mt = factories.make_money_transaction(member=share_z.member_ref, amount=Decimal("200"), created_by=manager)
    factories.make_sub_receipt(money_transaction=mt, amount=Decimal("200"), created_by=manager, installment_ref=first)
    flush()
    return manager, writer, sandik, (zeynep, ahmet)


def _workbook(sandik):
    return load_workbook(io.BytesIO(sandik_backup.build_xlsx(sandik)))


def _rows(ws):
    header = [c.value for c in ws[1]]
    rows = [[c.value for c in row] for row in ws.iter_rows(min_row=2)]
    # Boş satırlar ve sayfanın altındaki açıklama (yalnızca ilk hücre dolu) atlanır.
    return [dict(zip(header, values)) for values in rows if sum(v is not None for v in values) > 1]


# --- Excel ----------------------------------------------------------------------------------------

@db_session
def test_excel_has_every_record_with_the_same_totals_as_the_site():
    manager, writer, sandik, (zeynep, ahmet) = _sandik()
    wb = _workbook(sandik)
    assert wb.sheetnames == ["Özet", "Üyeler", "Hisseler", "Para hareketleri", "Aidatlar", "Borçlar", "Taksitler",
                             "Ödeme dağılımı", "Kurallar", "Yetkililer", "Banka hesapları"]

    summary = {r[0].value: r[1].value for r in wb["Özet"].iter_rows(min_row=2) if r[0].value}
    assert summary["Sandık"] == "Aile Sandığı"
    assert Decimal(str(summary["Sandıktaki para (son durum)"])) == sandik.get_final_status()
    assert summary["Para hareketi sayısı"] == 4

    members = {r["Ad soyad"]: r for r in _rows(wb["Üyeler"])}
    assert set(members) == {"Zeynep Çelik", "Ahmet Öz"}
    totals = get_members_financial_summary(sandik)
    z = members["Zeynep Çelik"]
    assert z["Telefon"] == "5551112233" and z["E-posta"] == zeynep.email_address
    member_z = zeynep.members_set.select().first()
    assert Decimal(str(z["İşleme konmamış para"])) == totals[member_z.id]["total_of_undistributed_amount"] == Decimal("1400")
    assert Decimal(str(z["Kalan borç"])) == Decimal("400")

    contributions = {r["Üye"]: r for r in _rows(wb["Aidatlar"])}
    assert contributions["Ahmet Öz"]["Durum"] == "Kısmen ödendi"
    assert Decimal(str(contributions["Ahmet Öz"]["Kalan"])) == Decimal("60")

    installments = _rows(wb["Taksitler"])
    assert [r["Kaçıncı"] for r in installments] == ["1/3", "2/3", "3/3"]
    assert installments[0]["Durum"] == "Ödendi"

    targets = sorted(r["Nereye"] for r in _rows(wb["Ödeme dağılımı"]))
    assert targets == ["Aidat", "Aidat", "Borç", "Taksit"]

    authorities = {r["Yetki"]: r for r in _rows(wb["Yetkililer"])}
    assert authorities["Yönetici"]["Kişiler"] == "Başkan Yılmaz" and authorities["Sayman"]["Yazma"] == "Evet"

    # Tutarlar sayı hücresidir ve birimin biçimini taşır.
    cell = wb["Para hareketleri"]["E2"]
    assert isinstance(cell.value, (int, float)) and cell.number_format == '#,##0.00 "₺"'


@db_session
def test_other_sandiks_records_are_not_in_the_backup():
    manager, writer, sandik, members = _sandik()
    other_manager, _, other, (other_member, _) = _sandik()
    wb = _workbook(sandik)
    emails = {r["E-posta"] for r in _rows(wb["Üyeler"])}
    assert len(emails) == 2 and other_member.email_address not in emails
    assert len(_rows(wb["Para hareketleri"])) == 4
    assert other_member.email_address.encode() not in sandik_backup.build_sql(sandik)


@db_session
def test_trust_sandik_has_trust_sheets():
    manager = factories.make_web_user()
    sandik = factories.make_sandik(created_by=manager, type=Sandik.TYPE.WITH_TRUST_RELATIONSHIP)
    m1 = factories.make_member(sandik=sandik, created_by=manager)
    m2 = factories.make_member(sandik=sandik, created_by=manager)
    factories.make_trust_relationship(m1, m2, created_by=manager)
    flush()
    wb = _workbook(sandik)
    assert "Güven bağları" in wb.sheetnames and "Borç payları" in wb.sheetnames
    assert _rows(wb["Güven bağları"])[0]["Durum"] == "Kabul edildi"


def test_file_name_is_ascii():
    with db_session:
        manager = factories.make_web_user()
        sandik = factories.make_sandik(created_by=manager, name="Gümüş Şirin Çağ Sandığı!")
        assert sandik_backup.file_name(sandik, "xlsx", date(2026, 12, 1)) == \
            "sandik-yedegi_gumus-sirin-cag-sandigi_2026-12-01.xlsx"


# --- SQL ------------------------------------------------------------------------------------------

@db_session
def test_sql_loads_into_sqlite_and_leaves_secrets_out():
    manager, writer, sandik, (zeynep, ahmet) = _sandik()
    sql = sandik_backup.build_sql(sandik).decode("utf-8")
    assert "password_hash" not in sql and "preferences\" TEXT" not in sql.split('CREATE TABLE "webuser"')[1][:300]

    connection = sqlite3.connect(":memory:")
    connection.executescript(sql)
    tables = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"sandik", "member", "share", "moneytransaction", "subreceipt", "contribution", "debt", "installment",
            "webuser", "sandikauthoritytype", "sandikauthoritytype_webuser"} <= tables
    assert connection.execute("SELECT COUNT(*) FROM member").fetchone()[0] == 2
    assert connection.execute("SELECT COUNT(*) FROM webuser").fetchone()[0] == 4  # 2 üye + başkan + sayman
    columns = [r[1] for r in connection.execute("PRAGMA table_info(webuser)")]
    assert sorted(columns) == ["email_address", "id", "name", "phone_number", "surname"]

    revenue = connection.execute("SELECT SUM(amount) FROM moneytransaction WHERE type = 0").fetchone()[0]
    expense = connection.execute("SELECT SUM(amount) FROM moneytransaction WHERE type = 1").fetchone()[0]
    assert Decimal(str(revenue)) - Decimal(str(expense)) == Decimal("1140")


# --- Tercih ---------------------------------------------------------------------------------------

@db_session
def test_only_sandiks_with_admin_authority_can_be_chosen_and_other_preferences_are_kept():
    manager, writer, sandik, (zeynep, _) = _sandik()
    assert manager.get_admin_sandiks() == [sandik]
    assert writer.get_admin_sandiks() == [] and writer.get_managed_sandiks() == [sandik]

    auth_db.update_sandik_backup_preference(web_user=writer, updated_by=writer, frequencies={sandik.id: "daily"})
    assert writer.get_sandik_backup_frequencies() == {}

    auth_db.update_manager_reminder_preference(web_user=manager, updated_by=manager, sandik_ids=[sandik.id])
    auth_db.update_sandik_backup_preference(web_user=manager, updated_by=manager,
                                            frequencies={sandik.id: "daily", 9999: "monthly", "x": "daily"})
    assert manager.get_sandik_backup_frequencies() == {sandik.id: "daily"}
    assert manager.get_manager_reminder_sandik_ids() == [sandik.id]

    auth_db.update_sandik_backup_preference(web_user=manager, updated_by=manager, frequencies={sandik.id: "nonsense"})
    assert manager.get_sandik_backup_frequencies() == {sandik.id: "daily"}
    auth_db.update_sandik_backup_preference(web_user=manager, updated_by=manager, frequencies={sandik.id: "off"})
    assert manager.get_sandik_backup_frequencies() == {}


def test_is_due():
    due = SandikBackupPreference.is_due
    today = date(2026, 12, 3)
    assert due("daily", None, today) and due("daily", "2026-12-02", today) and not due("daily", "2026-12-03", today)
    assert due("monthly", None, today) and due("monthly", "2026-11-30", today)
    assert not due("monthly", "2026-12-01", today)
    assert not due("off", None, today)


# --- E-posta --------------------------------------------------------------------------------------

def run(today, send=None, dry_run=False):
    send = send if send is not None else Recorder()
    result = sandik_backup_email.run_sandik_backup_email(
        render=lambda data: f"{len(data['sandiks'])} sandık", send=send, today=today, dry_run=dry_run,
        log=lambda *a: None, page_url_builder=lambda sid: f"https://ornek/{sid}/yedek")
    return result, send


def _subscribed(frequency):
    with db_session:
        manager, writer, sandik, _ = _sandik()
        auth_db.update_sandik_backup_preference(web_user=manager, updated_by=manager,
                                                frequencies={sandik.id: frequency})
        return manager.email_address, manager.id, sandik.id


def test_nothing_is_sent_by_default():
    with db_session:
        _sandik()
    assert run(date(2026, 12, 1))[0]["recipients"] == 0


def test_monthly_backup_goes_once_a_month_with_excel_and_sql_attached():
    email, manager_id, sandik_id = _subscribed("monthly")

    result, recorder = run(date(2026, 12, 3))
    assert result["sent"] == 1 and recorder.sent[0]["to"] == email
    assert recorder.sent[0]["subject"].startswith("📦 Sandık yedeği: Aile Sandığı (03.12.2026)")
    names = [a[0] for a in recorder.sent[0]["attachments"]]
    assert names == ["sandik-yedegi_aile-sandigi_2026-12-03.xlsx", "sandik-yedegi_aile-sandigi_2026-12-03.sql"]
    load_workbook(io.BytesIO(recorder.sent[0]["attachments"][0][1]))  # açılabilen bir Excel

    assert run(date(2026, 12, 4))[0]["recipients"] == 0
    assert run(date(2026, 12, 31))[0]["recipients"] == 0
    assert run(date(2027, 1, 1))[0]["sent"] == 1


def test_daily_backup_goes_every_day_once():
    _subscribed("daily")
    assert run(date(2026, 12, 3))[0]["sent"] == 1
    assert run(date(2026, 12, 3))[0]["recipients"] == 0
    assert run(date(2026, 12, 4))[0]["sent"] == 1


def test_one_email_per_manager_for_several_sandiks():
    with db_session:
        manager, _, first, _ = _sandik()
        second = factories.make_sandik(created_by=manager, name="İş Sandığı")
        flush()
        auth_db.update_sandik_backup_preference(web_user=manager, updated_by=manager,
                                                frequencies={first.id: "monthly", second.id: "daily"})
    result, recorder = run(date(2026, 12, 3))
    assert len(recorder.sent) == 1 and len(recorder.sent[0]["attachments"]) == 4
    assert "2 sandık" in recorder.sent[0]["subject"]
    # Ertesi gün yalnızca günlük olan
    result, recorder = run(date(2026, 12, 4))
    assert len(recorder.sent[0]["attachments"]) == 2 and "İş Sandığı" in recorder.sent[0]["subject"]


def test_lost_admin_authority_stops_the_email():
    email, manager_id, sandik_id = _subscribed("daily")
    with db_session:
        authority = sandik_db.get_sandik_authority(sandik_ref=Sandik[sandik_id], is_admin=True)
        authority.web_users_set.remove(WebUser[manager_id])
    assert run(date(2026, 12, 3))[0]["recipients"] == 0


def test_failed_test_address_and_dry_run_are_not_marked(monkeypatch):
    email, manager_id, sandik_id = _subscribed("monthly")
    assert run(date(2026, 12, 3), send=Recorder(fail_for={email}))[0]["failed"] == 1
    assert run(date(2026, 12, 3), dry_run=True)[1].sent == []
    monkeypatch.setenv("SANDIKv2_REMINDER_EMAIL_TEST_ADDRESS", "test@example.com")
    result, recorder = run(date(2026, 12, 3))
    assert recorder.sent[0]["to"] == "test@example.com" and recorder.sent[0]["subject"].startswith("[TEST]")
    with db_session:
        assert WebUser[manager_id].get_sandik_backup_sent() == {}


def test_attachments_are_built_into_a_real_email_message():
    from sandik.bot.email_bot import EmailBot
    bot = EmailBot.__new__(EmailBot)
    from sandik.bot.email_bot import SenderEmail
    bot.sender = SenderEmail("bot@example.com", "x", smtp_server="localhost", display_name="Sandık")
    msg = bot.create_email_message("a@example.com", "Konu", "<b>x</b>",
                                   attachments=[("yedek.xlsx", b"PK..", sandik_backup.XLSX_MIMETYPE)])
    parts = msg.get_payload()
    assert len(parts) == 2 and parts[1].get_filename() == "yedek.xlsx"
    assert parts[1].get_content_type() == sandik_backup.XLSX_MIMETYPE


# --- Sayfalar ve şablonlar ------------------------------------------------------------------------

@pytest.fixture
def app():
    from sandik.app import create_app
    from sandik.auth import login_limit

    flask_app = create_app()
    flask_app.config.update(TESTING=True, SECRET_KEY="test", SERVER_NAME="localhost")
    flask_app.secret_key = "test"
    login_limit.reset()
    return flask_app


def _login(app, web_user_id):
    client = app.test_client()
    with client.session_transaction(base_url=BASE_URL) as session:
        session["_user_id"] = str(web_user_id)
        session["_fresh"] = True
    return client


def _csrf(page):
    return re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page).group(1)


def test_backup_page_and_downloads_are_only_for_admins(app):
    with db_session:
        manager, writer, sandik, (zeynep, _) = _sandik()
        ids = manager.id, writer.id, zeynep.id, sandik.id
    manager_id, writer_id, member_id, sandik_id = ids
    url = f"/sandik/{sandik_id}/yedek"

    for user_id in (writer_id, member_id):
        client = _login(app, user_id)
        assert client.get(url, base_url=BASE_URL).status_code == 403
        assert client.get(f"{url}/excel", base_url=BASE_URL).status_code == 403
        assert "Sandık yedeği" not in client.get(f"/sandik/{sandik_id}/detay", base_url=BASE_URL).get_data(as_text=True)

    client = _login(app, manager_id)
    page = client.get(url, base_url=BASE_URL).get_data(as_text=True)
    assert "Excel yedeği (.xlsx)" in page and "E-postayla gelsin" in page
    assert "Sandık yedeği" in client.get(f"/sandik/{sandik_id}/detay", base_url=BASE_URL).get_data(as_text=True)

    excel = client.get(f"{url}/excel", base_url=BASE_URL)
    assert excel.status_code == 200 and excel.headers["Cache-Control"] == "no-store"
    assert "sandik-yedegi_aile-sandigi_" in excel.headers["Content-Disposition"]
    load_workbook(io.BytesIO(excel.data))
    sql = client.get(f"{url}/sql", base_url=BASE_URL)
    assert sql.status_code == 200 and b'CREATE TABLE "member"' in sql.data

    response = client.post(url, data={"csrf_token": _csrf(page), "frequency": "daily"}, base_url=BASE_URL,
                           headers={"Referer": f"{BASE_URL}{url}"})
    assert response.status_code == 302
    with db_session:
        assert WebUser[manager_id].get_sandik_backup_frequencies() == {sandik_id: "daily"}


def test_preference_page_card_only_for_admins_and_saves(app):
    with db_session:
        manager, writer, sandik, _ = _sandik()
        manager_id, writer_id, sandik_id = manager.id, writer.id, sandik.id

    assert "Sandık yedeği" not in _login(app, writer_id).get("/tercihlerim", base_url=BASE_URL).get_data(as_text=True)

    client = _login(app, manager_id)
    page = client.get("/tercihlerim", base_url=BASE_URL).get_data(as_text=True)
    assert "Sandık yedeği" in page and f'name="backup_frequency-{sandik_id}"' in page
    data = {"csrf_token": _csrf(page), "month_start_enabled": "y", "month_start_day": "1",
            "next_month_enabled": "y", "next_month_day": "25", f"backup_frequency-{sandik_id}": "monthly"}
    client.post("/tercihlerim", data=data, base_url=BASE_URL, headers={"Referer": f"{BASE_URL}/tercihlerim"})
    with db_session:
        assert WebUser[manager_id].get_sandik_backup_frequencies() == {sandik_id: "monthly"}
    page = client.get("/tercihlerim", base_url=BASE_URL).get_data(as_text=True)
    assert re.search(r'<option value="monthly" selected>', page)


def test_email_templates_render(app):
    from flask import render_template

    _subscribed("monthly")
    with db_session:
        data = sandik_backup_email.collect_recipients(today=date(2026, 12, 3),
                                                      page_url_builder=lambda sid: f"https://ornek/{sid}/yedek")[0]
        data["preference_url"] = "https://ornek/tercih/abc"
    with app.app_context():
        html = render_template("email/sandik_backup.html", data=data)
        assert "Aile Sandığı" in html and "3 Aralık 2026" in html and "E-posta tercihlerim" in html
        assert "https://ornek/" in html
