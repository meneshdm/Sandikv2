"""Her gece çalışan dönemsel işler.

PythonAnywhere'de zamanlanmış görev olarak her gece 01:01'de çalışır ve biter. PythonAnywhere web
uygulamalarında thread desteklenmediği ve istek/yanıt döngüsünden uzun yaşayan alt süreçler
öldürüldüğü için, dönemsel işlerin yeri Flask sürecinin içi değil bu betiktir.

Betik her gece çalıştığından, "hangi işin sırası geldi" kararı **burada** verilir:

- Aidat oluşturma her çalıştırmada koşar (idempotenttir, var olan aidatı tekrar oluşturmaz).
- Ödeme hatırlatma e-postaları her kullanıcının **kendi seçtiği günde** gönderilir; gün tam
  eşitlikle karşılaştırıldığı için iş kişi başına ayda bir kez koşar ve mükerrer engeli için kayıt
  tutulmaz (bkz. `sandik/utils/reminder.py`).
- İsteyen sandık yöneticisine, yarın hatırlatma alacak üyeler bugünden bildirilir
  (`sandik/utils/manager_reminder.py`).
- Son günü geçmemiş yeni özellik duyuruları, almamış hedef kişilere bir kez gider
  (`sandik/utils/announcement.py`).
- İsteyen sandık yöneticisine sandığın yedeği (Excel + SQL) seçtiği sıklıkta gider
  (`sandik/utils/sandik_backup_email.py`).
- Veritabanındaki e-posta kuyruğunda kalanlar gönderilir, eski satırlar silinir
  (`sandik/utils/email_queue.py`; kuyruğu asıl web işçisi boşaltır, burası yedektir).

**Adımlar birbirinden yalıtılmıştır**: aidat oluşturma patlarsa hata yazılır ama hatırlatma yine
çalışır. Hatırlatmanın tek şansı olduğu için (kaçarsa o ay tekrar denenmez) erken bir hatanın onu
engellememesi gerekir. Herhangi bir adım hata verirse betik sıfırdan farklı çıkar; PythonAnywhere
görev çıktısını e-postayla gönderdiği için arıza görünür olur.

Elle çalıştırma:

    FLASK_DEBUG=1 ../venv/bin/python sandik/utils/clock.py --yardim
"""
import os
import sys
import traceback
from datetime import date

from dotenv import load_dotenv

current = os.path.dirname(os.path.realpath(__file__))
parent = os.path.dirname(current)
root = os.path.dirname(parent)

sys.path.append(root)  # import'lardaki sandik.* modülleri için

if os.getenv("FLASK_DEBUG"):
    load_dotenv(os.path.join(os.path.dirname(__file__), '../../.env_debug'))
else:
    load_dotenv(os.path.join(os.path.dirname(__file__), '../../.env'))

from pony.orm import db_session  # noqa: E402  (.env yüklendikten sonra)

from sandik.auth import db as auth_db  # noqa: E402
from sandik.auth import utils as auth_utils  # noqa: E402
from sandik.bot import email_bot  # noqa: E402
from sandik.transaction import utils as transaction_utils  # noqa: E402
from sandik.utils import announcement  # noqa: E402
from sandik.utils import email_queue  # noqa: E402
from sandik.utils import manager_reminder  # noqa: E402
from sandik.utils import reminder  # noqa: E402
from sandik.utils import sandik_backup_email  # noqa: E402

USAGE = """Kullanım: python sandik/utils/clock.py [seçenekler]

Seçeneksiz çalıştırıldığında gecelik akışın tamamını yürütür:
aidatları oluşturur, sonra günün hangi hatırlatmaları gerektirdiğine bakar.

  --aidat                 Yalnızca vadesi gelmiş aidatları oluştur
  --hatirlatma           Ödeme hatırlatmasını hemen çalıştır (geçmiş + bu ayın ödemeleri).
                          Gün tercihini yok sayar; hatırlatmayı tamamen kapatmış
                          kullanıcılara yine gönderilmez.
  --yonetici-hatirlatmasi Yalnızca yönetici ön hatırlatmasını çalıştır (yarın hatırlatma
                          alacak üyeleri, bildirimi açmış yöneticilere bildirir)
  --bugun=YYYY-MM-DD      Yönetici ön hatırlatmasında "bugün" (önizleme için; ertesi günün
                          hatırlatmaları hesaplanır)
  --duyuru=<anahtar>      Bu duyuruyu, henüz almamış hedef kişilere şimdi gönder (son günü
                          geçmiş olsa da). Gecelik akış son günü geçmemiş duyuruları kendisi
                          gönderir. Anahtarlar: sandik/utils/announcement.py → ANNOUNCEMENTS
  --yedek                 Yalnızca sandık yedeği e-postalarını gönder (sırası gelenlere)
  --kuyruk                Yalnızca e-posta kuyruğunda sırası gelenleri gönder, eski satırları sil
  --kuru                  Hiçbir e-posta gönderme, kime ne gideceğini yaz
  --html=<dosya>          Üretilen e-postaların HTML'ini bu dosyaya yaz (gözle kontrol için)
  --yardim                Bu metni göster
"""


def beginning_of_each_month():
    # TODO Aidatları ve taksitleri öde
    with db_session:
        # TODO sadece bu ayın aidatlarını oluştur
        transaction_utils.create_due_contributions_for_all_sandiks(
            created_by=auth_db.get_or_create_bot_user(which="clock"),
            created_from="clock.beginning_of_each_month"
        )


def build_app():
    """Şablon basmak ve mutlak adres üretmek için, yalnızca bu sürece ait bir Flask uygulaması.

    `render_template` ve `tr_number_format` filtresi uygulama bağlamı ister; `url_for(_external=True)`
    ise `SERVER_NAME` ister. Web sürecine `SERVER_NAME` verilmez (yönlendirmeyi bozar), bu yüzden
    burada ayrı bir örnek kurulur.
    """
    from sandik.app import create_app

    app = create_app()
    app.config["SERVER_NAME"] = os.getenv("SANDIKv2_SERVER_NAME", "www.myilmaz.tr/sandikv2")
    # Site her ortamda https yayınlanıyor; e-postadaki bağlantı da hep canlı adrese gitmeli.
    app.config["PREFERRED_URL_SCHEME"] = "https"
    return app


def run_email_queue(dry_run=False):
    """Kuyrukta sırası gelen e-postalar (web işçisinin göndermediği ya da yeniden denenecek olanlar)"""
    if dry_run:
        with db_session:
            pending = email_queue.EmailQueue.select(
                lambda e: e.status == email_queue.EmailQueue.STATUS.PENDING).count()
        print(f"E-posta kuyruğu: {pending} e-posta sırada (kuru çalışma, gönderilmedi)")
        return
    result = email_queue.drain(max_items=email_queue.NIGHTLY_MAX_ITEMS,
                               time_budget=email_queue.NIGHTLY_TIME_BUDGET_SECONDS)
    removed = email_queue.cleanup()
    print(f"E-posta kuyruğu: {result['sent']} gönderildi, {result['retry']} yeniden denenecek, "
          f"{result['failed']} gönderilemedi; {removed} eski satır silindi")
    if result["failed"]:
        raise RuntimeError(f"{result['failed']} e-posta gönderilemedi (deneme hakkı bitti)")


class _LazyEmailSender:
    """SMTP bağlantısını ilk gönderimde açar.

    Betik her gece çalışıp çoğu gece hiç e-posta göndermediği için bağlantı peşinen açılmaz.
    """

    def __init__(self):
        self.bot = None

    def __call__(self, to_address, subject, html, attachments=None):
        if self.bot is None:
            self.bot = email_bot.create_email_bot_from_env()
        email_bot.send_html_email(bot=self.bot, to_address=to_address, subject=subject, html=html,
                                  attachments=attachments)

    def close(self):
        if self.bot is not None:
            self.bot.disconnect_server()
            self.bot = None


def _preference_url(web_user):
    from flask import url_for
    token = auth_utils.create_reminder_preference_token(web_user=web_user)
    return url_for("auth_page_bp.reminder_preference_by_token_page", token=token, _external=True)


def _run_with_app(job, template, dry_run, html_path, **kwargs):
    """`job`u (`run_*` fonksiyonu) şablon basma ve SMTP göndericisiyle çalıştırır.

    `template` varsayılandır; duyurular gibi her e-postası farklı şablonlu işler `render(data, template=...)` verir.
    """
    # Kapatma valfi yalnızca gerçek gönderimi durdurur; kuru çalıştırma zaten e-posta göndermez.
    if not dry_run and not reminder.is_enabled():
        print("Hatırlatma e-postaları kapalı (SANDIKv2_REMINDER_EMAIL_ENABLED)")
        return

    from flask import render_template

    app = build_app()
    sender = _LazyEmailSender()
    rendered_pages = []

    def render(data, template=template):
        html = render_template(template, data=data)
        if html_path:
            rendered_pages.append(html)
        return html

    try:
        with app.app_context():
            job(render=render, send=sender, dry_run=dry_run, preference_url_builder=_preference_url, **kwargs)
    finally:
        sender.close()

    if html_path and rendered_pages:
        with open(html_path, "w", encoding="utf-8") as f:
            f.write("<hr>".join(rendered_pages))
        print(f"{len(rendered_pages)} e-postanın HTML'i yazıldı: {html_path}")


def run_manager_reminders(dry_run=False, html_path=None, today=None):
    """Yarın hatırlatma alacak üyeleri, bildirimi açmış yöneticilere bildirir."""
    from flask import url_for

    def url_builder(sandik_id):
        return url_for("transaction_page_bp.add_money_transaction_by_manager_page", sandik_id=sandik_id,
                       _external=True)

    _run_with_app(manager_reminder.run_manager_reminder, "email/manager_reminder.html", dry_run=dry_run,
                  html_path=html_path, today=today, url_builder=url_builder)


def run_announcements(dry_run=False, html_path=None, key=None):
    """Yeni özellik duyuruları: `key` verilirse yalnızca o (son günü geçmiş olsa da), yoksa etkin olanlar."""
    if key:
        selected = announcement.get(key)
        if selected is None:
            raise ValueError(f"'{key}' adlı duyuru yok; anahtarlar: "
                             f"{', '.join(a.key for a in announcement.ANNOUNCEMENTS)}")
        job = lambda **kw: announcement.run_announcement(selected, **kw)  # noqa: E731
    else:
        job = announcement.run_announcements
    _run_with_app(job, None, dry_run=dry_run, html_path=html_path)


def run_sandik_backups(dry_run=False, html_path=None):
    """Sırası gelen sandık yedeklerini (Excel + SQL) isteyen yöneticilere gönderir."""
    from flask import url_for

    def page_url_builder(sandik_id):
        return url_for("sandik_page_bp.sandik_backup_page", sandik_id=sandik_id, _external=True)

    _run_with_app(sandik_backup_email.run_sandik_backup_email, "email/sandik_backup.html", dry_run=dry_run,
                  html_path=html_path, page_url_builder=page_url_builder)


def run_reminders(manual=False, dry_run=False, html_path=None):
    """Hatırlatmaları çalıştırır.

    Gecelik kip: kimin bugün istediğine `reminder.is_reminder_day` karar verir. `manual=True` elle kip:
    gün yok sayılır (bkz. `USAGE`).
    """
    from flask import url_for

    def url_builder(sandik_id):
        return url_for("transaction_page_bp.payments_of_member_page", sandik_id=sandik_id, _external=True)

    _run_with_app(reminder.run_payment_reminder, "email/payment_reminder.html", dry_run=dry_run,
                  html_path=html_path, manual=manual, url_builder=url_builder)


def _html_path_for(html_path, suffix):
    """Gecelik akışta her adım önizlemesini ayrı dosyaya yazar (`onizleme-yonetici.html` ...)."""
    if not html_path:
        return None
    base, ext = os.path.splitext(html_path)
    return f"{base}-{suffix}{ext or '.html'}"


def _step(title, func, **kwargs):
    """Bir adımı çalıştırır; patlarsa hatayı yazıp `False` döner, sonraki adım yine koşar.

    Hatırlatmanın ayda tek şansı var (bkz. modül açıklaması); aidat oluşturmadaki bir hata onu
    engellememeli.
    """
    try:
        func(**kwargs)
    except Exception:
        print(f"HATA: {title} adımı tamamlanamadı", file=sys.stderr)
        traceback.print_exc()
        return False
    return True


def main(argv):
    if "--yardim" in argv or "--help" in argv:
        print(USAGE)
        return 0

    dry_run = "--kuru" in argv
    html_path = next((a.split("=", 1)[1] for a in argv if a.startswith("--html=")), None)

    only_contributions = "--aidat" in argv
    # Eski adlar (--hatirlatma-ay-basi / -ay-sonu) da kabul edilir; ikisi artık aynı e-postadır.
    manual_reminder = any(a in argv for a in ("--hatirlatma", "--hatirlatma-ay-basi", "--hatirlatma-ay-sonu"))
    only_manager = "--yonetici-hatirlatmasi" in argv
    only_backup = "--yedek" in argv
    only_queue = "--kuyruk" in argv
    announcement_key = next((a.split("=", 1)[1] for a in argv if a.startswith("--duyuru=")), None)
    only_announcement = bool(announcement_key)
    selected_reminder = manual_reminder or only_manager or only_announcement or only_backup or only_queue
    today_arg = next((a.split("=", 1)[1] for a in argv if a.startswith("--bugun=")), None)
    today = date.fromisoformat(today_arg) if today_arg else None

    failed = False
    if only_contributions or not selected_reminder:
        failed |= not _step("Aidat oluşturma", beginning_of_each_month)

    if not selected_reminder and not only_contributions:
        # Seçeneksiz çağrı: gecelik akış. Kimin bugün mail istediğine kullanıcı tercihleri karar verir.
        failed |= not _step("Hatırlatma e-postaları", run_reminders, dry_run=dry_run, html_path=html_path)
        failed |= not _step("Yönetici ön hatırlatması", run_manager_reminders, dry_run=dry_run,
                            html_path=_html_path_for(html_path, "yonetici"))
        failed |= not _step("Duyurular", run_announcements, dry_run=dry_run,
                            html_path=_html_path_for(html_path, "duyuru"))
        failed |= not _step("Sandık yedekleri", run_sandik_backups, dry_run=dry_run,
                            html_path=_html_path_for(html_path, "yedek"))
        failed |= not _step("E-posta kuyruğu", run_email_queue, dry_run=dry_run)
    if only_queue:
        failed |= not _step("E-posta kuyruğu", run_email_queue, dry_run=dry_run)
    if only_backup:
        failed |= not _step("Sandık yedekleri", run_sandik_backups, dry_run=dry_run, html_path=html_path)
    if only_manager:
        failed |= not _step("Yönetici ön hatırlatması", run_manager_reminders, dry_run=dry_run,
                            html_path=html_path, today=today)
    if only_announcement:
        failed |= not _step(f"Duyuru ({announcement_key})", run_announcements, dry_run=dry_run,
                            html_path=html_path, key=announcement_key)
    if manual_reminder:
        failed |= not _step("Hatırlatma e-postaları (elle)", run_reminders, manual=True,
                            dry_run=dry_run, html_path=html_path)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
