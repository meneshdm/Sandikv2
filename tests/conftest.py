"""Pytest kurulumu: izole, bellek-içi bir sqlite veritabanı kurar.

`sandik/utils/db_models.py` import edildiği anda `db.bind()` + `db.generate_mapping()` çalıştırır
(yan etkili import, bkz. Sandikv2/CLAUDE.md "Alan modeli"). Bağlantı ayarı için ortam değişkeni yoktur
(`SANDIKv2_DATABASE_PROVIDER` set edilmemişse dosya yolu `sandik/utils/database.sqlite` olarak
sabittir) — bu yüzden gerçek/geliştirme veritabanına dokunmamak için ilk import'tan *önce*
`Database.bind`'ı yamalayıp bellek-içi bir sqlite'a yönlendiriyoruz. `db_models` yalnızca bu dosya
üzerinden import edilmelidir; başka bir yerden daha önce import edilmişse (örn. `app.py` başka bir
testte çalıştıysa) yama işe yaramaz.

**Şema taşımaları da kapatılır** (`SANDIKv2_AUTO_MIGRATE=0`): `Database.bind` yaması yalnızca Pony'nin
bağlantısını yönlendirir, taşımalar ise `database_target_from_env()` ile **kendi** bağlantısını açar
ve o, geliştiricinin gerçek `database.sqlite` dosyasına giderdi. Testlerde tabloları zaten Pony
sıfırdan kurduğu için taşımalara gerek yoktur.
"""
import os
import sys

import pytest
from pony.orm import Database

SANDIKV2_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SANDIKV2_ROOT not in sys.path:
    sys.path.insert(0, SANDIKV2_ROOT)

# Taşımalar kendi bağlantısını açar; bellek-içi veritabanında gerekmez ve açık kalırsa gerçek
# geliştirme veritabanına yazardı. Bkz. modül açıklaması.
os.environ["SANDIKv2_AUTO_MIGRATE"] = "0"

_original_bind = Database.bind
Database.bind = lambda self, *args, **kwargs: _original_bind(self, provider="sqlite", filename=":memory:")
try:
    from sandik.utils import db_models  # noqa: E402  (yan etkili import; sırası kasıtlı)
finally:
    Database.bind = _original_bind


@pytest.fixture(autouse=True)
def _clean_database():
    """Her testten sonra bütün tabloları boşaltır ki testler birbirinden bağımsız kalsın.

    `db_models` süreç başına bir kez import edilebildiği (generate_mapping tekrar çağrılamaz) için
    testler arasında izolasyon "yeni veritabanı" yerine "tabloları temizle" ile sağlanıyor.
    """
    yield
    db_models.db.drop_all_tables(with_all_data=True)
    db_models.db.create_tables()


class FakeEmailBot:
    """SMTP'ye çıkmayan e-posta botu; `fail_for` adreslerine gönderim hata verir"""

    def __init__(self, outbox, fail_for=()):
        self.outbox = outbox
        self.fail_for = fail_for
        self.disconnected = False

    def disconnect_server(self):
        self.disconnected = True


@pytest.fixture
def smtp(monkeypatch):
    """E-posta açık, gönderilenler `smtp.outbox`a düşer (`to_address`, `subject`, `html`, `trials_remaining`).

    `smtp.fail_for` kümesindeki adreslere gönderim hata verir; `smtp.connect_error` doluysa bağlantı kurulamaz.
    """
    from types import SimpleNamespace

    from sandik.bot import email_bot
    from sandik.utils import email_queue

    state = SimpleNamespace(outbox=[], fail_for=set(), connect_error=None, bots=[])
    monkeypatch.setenv("SANDIKv2_EMAIL_BOT_EMAIL_ADDRESS", "bot@example.com")
    monkeypatch.setenv("SANDIKv2_EMAIL_BOT_PASSWORD", "x")
    monkeypatch.setenv("SANDIKv2_REMINDER_EMAIL_ENABLED", "1")
    monkeypatch.delenv("SANDIKv2_REMINDER_EMAIL_TEST_ADDRESS", raising=False)
    monkeypatch.setattr(email_queue, "_last_check", 0.0)

    def create_bot():
        if state.connect_error:
            raise state.connect_error
        bot = FakeEmailBot(state.outbox, state.fail_for)
        state.bots.append(bot)
        return bot

    def send_html_email(bot, to_address, subject, html, trials_remaining=5, attachments=None):
        if to_address in state.fail_for:
            raise RuntimeError("SMTP reddetti")
        state.outbox.append({"to_address": to_address, "subject": subject, "html": html,
                             "trials_remaining": trials_remaining})
        return True

    monkeypatch.setattr(email_bot, "create_email_bot_from_env", create_bot)
    monkeypatch.setattr(email_bot, "send_html_email", send_html_email)
    return state
