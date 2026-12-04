"""Borç talebi özelliğini bilgisayarda örnek veriyle denemek için.

Sandıkv2 klasörünün içinden çalıştırılır:  python yerel_deneme.py
- Gerçek veritabanına dokunmaz: klasördeki sandik/utils/database.sqlite dosyasını örnek veriyle (yeniden) kurar.
- http://127.0.0.1:5055 adresinde açılır. Giriş parolası herkes için: deneme123
"""
import os
import sys
import threading
import webbrowser
from datetime import date, timedelta
from decimal import Decimal

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
sys.path.insert(0, ROOT)
os.environ["FLASK_DEBUG"] = "1"

ENV_FILE = os.path.join(ROOT, ".env_debug")
if not os.path.exists(ENV_FILE):
    with open(ENV_FILE, "w") as f:
        f.write("SANDIKv2_SECRET_KEY='yerel-deneme-anahtari-0123456789abcdef'\n"
                "SANDIKv2_ADMIN_EMAIL_ADDRESS='site-admin@example.com'\n"
                "SANDIKv2_DATABASE_PROVIDER='sqlite'\n"
                "SANDIKv2_REMINDER_EMAIL_ENABLED='0'\n")
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ENV_FILE, override=True)
DB_FILE = os.path.join(ROOT, "sandik/utils/database.sqlite")
if os.path.exists(DB_FILE):
    os.remove(DB_FILE)

from passlib.hash import pbkdf2_sha256 as hasher  # noqa: E402
from pony.orm import db_session, flush  # noqa: E402

from sandik.debt_request import utils as dr_utils  # noqa: E402
from sandik.transaction import utils as t_utils  # noqa: E402
from sandik.utils import period as period_utils  # noqa: E402
from sandik.utils.db_models import BankAccount, MoneyTransaction, SandikRule  # noqa: E402
from tests import factories  # noqa: E402

PASSWORD = "deneme123"


def months_ago(n):
    d = date.today().replace(day=1)
    for _ in range(n):
        d = (d - timedelta(days=1)).replace(day=1)
    return d


with db_session:
    pw = hasher.hash(PASSWORD)
    admin = factories.make_web_user(email_address="yonetici@example.com", password_hash=pw, name="Deneme",
                                    surname="Yönetici")
    sandik = factories.make_sandik(created_by=admin, name="Deneme Sandığı", contribution_amount=Decimal("250"),
                                   date_of_opening=months_ago(24))
    R = SandikRule.TYPE
    factories.make_sandik_rule(sandik=sandik, created_by=admin, type=R.MAX_AMOUNT_OF_DEBT,
                               value_formula="{hisse_toplam_aidat}*3", order=1)
    # Yeni üye ilk 3 ay borç alamaz: ayrı ayar değil, borç limiti kuralı (en üstte)
    factories.make_sandik_rule(sandik=sandik, created_by=admin, type=R.MAX_AMOUNT_OF_DEBT,
                               value_formula="0", condition_formula="{uyelik_ay}<3", order=0)
    for order, (cond, val) in enumerate([("{borc-miktari}<2500", "5"), ("{borc-miktari}<10000", "10"),
                                         ("{borc-miktari}<22500", "15"), ("", "20")], start=1):
        factories.make_sandik_rule(sandik=sandik, created_by=admin, type=R.MAX_NUMBER_OF_INSTALLMENT,
                                   value_formula=val, condition_formula=cond, order=order)
    factories.make_sandik_rule(sandik=sandik, created_by=admin, type=R.MAX_NUMBER_OF_SHARE, value_formula="4")

    people = [("Deneme", "Yönetici", admin, 20), ("Ahmet", "Kaya", None, 16), ("Mehmet", "Demir", None, 14),
              ("Yusuf", "Arslan", None, 14), ("Ali", "Çelik", None, 8), ("Zeynep", "Şahin", None, 12),
              ("Fatma", "Yıldız", None, 2)]
    members = {}
    for name, surname, wu, months in people:
        wu = wu or factories.make_web_user(email_address=f"{name.lower()}@example.com", password_hash=pw,
                                           name=name, surname=surname)
        opened = months_ago(months)
        member = factories.make_member(sandik, web_user=wu, created_by=admin, date_of_membership=opened)
        share = factories.make_share(member, created_by=admin, date_of_opening=opened)
        mt = factories.make_money_transaction(member, Decimal(250) * months, admin, date=opened)
        for k in range(months):
            term = period_utils.date_to_period((opened + timedelta(days=32 * k)).replace(day=1))
            contribution = factories.make_contribution(share, term, admin, amount=Decimal(250))
            factories.make_sub_receipt(mt, Decimal(250), admin, contribution_ref=contribution)
        mt.recalculate_is_fully_distributed()
        members[name] = member
    flush()
    BankAccount(title="Kuveyt Türk", iban="120020500009998887770001", web_user_ref=members["Ahmet"].web_user_ref,
                is_primary=True)
    BankAccount(title="Akbank", iban="460004600123488801234567", web_user_ref=members["Mehmet"].web_user_ref,
                is_primary=True)
    for name, amount in [("Zeynep", Decimal(6000)), ("Ali", Decimal(4000))]:  # geçmişte borç almışlar
        t_utils.add_money_transaction(member=members[name], created_by=admin, use_untreated_amount=False,
                                      pay_future_payments=False,
                                      creation_type=MoneyTransaction.CREATION_TYPE.BY_MANUEL,
                                      type=MoneyTransaction.TYPE.EXPENSE, amount=amount, date=months_ago(1))
    flush()
    sandik.is_debt_request_enabled = True
    today = date.today()
    dr_utils.create_request(members["Mehmet"], Decimal(9000), today + timedelta(days=20), 10,
                            members["Mehmet"].web_user_ref, note="Araba tamiri")
    dr_utils.create_request(members["Mehmet"], Decimal(1500), today + timedelta(days=60), 3,
                            members["Mehmet"].web_user_ref)
    dr_utils.create_request(members["Ahmet"], Decimal(6000), today + timedelta(days=5), 10,
                            members["Ahmet"].web_user_ref, note="Kira depozitosu")
    flush()
    sandik_id = sandik.id

URL = "http://127.0.0.1:5055"
print(f"""
Örnek veri hazır. Tarayıcıda {URL} açılacak. Parola herkes için: {PASSWORD}
  yonetici@example.com  -> Sol menü: Sandık yönetimi > Borç talepleri  ({URL}/sandik/{sandik_id}/borc-talepleri)
  yusuf@example.com     -> Sol menü: Borç iste (talebi yok, sohbeti baştan dener) ({URL}/sandik/{sandik_id}/borc-iste)
  mehmet@example.com    -> Bekleyen iki talebi var
  fatma@example.com     -> Yeni üye, talep gönderemez
Durdurmak için: Ctrl+C. Örnek veriyi sıfırlamak için betiği yeniden çalıştırın.
""")

from sandik.app import create_app  # noqa: E402

if "--tarayici-acma" not in sys.argv:
    threading.Timer(1.5, lambda: webbrowser.open(URL + "/giris")).start()
create_app().run(host="127.0.0.1", port=5055, debug=False)
