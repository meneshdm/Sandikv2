"""
Site bildirimlerinin e-postayla da gönderilmesi.

Kullanıcı istedi: siteye düşen bildirimler (`general/db.py` → `create_notification`: üyelik başvurusu, güven
bağı isteği, sandığa katılan üye, yeni hisse ...) isteyene e-postayla da gelsin. Tercih kişiye aittir ve
**varsayılan kapalıdır** (`NotificationEmailPreference`, `/tercihlerim` → "Site bildirimleri").

Akış:

1. `queue(notification)` bildirim oluşturulurken çağrılır. Alıcı istiyorsa e-posta **o anda** basılır (şablon,
   mutlak adresler ve tercih bağlantısı uygulama bağlamı ister) ve `g`deki listeye düz bir sözlük olarak
   eklenir; entity taşınmaz.
2. İsteğin yanıtı tarayıcıya gönderildikten **sonra** (`response.call_on_close`) e-postalar gönderilir: sayfa
   SMTP'yi beklemez. PythonAnywhere web uygulamasında thread olmadığı için yer burasıdır; aynı işçi süreç
   gönderim bitene kadar başka istek almaz, bu yüzden deneme sayısı düşük tutulur (`TRIALS_REMAINING`).
3. Göndermeden önce bildirimin veritabanında hâlâ durduğuna bakılır: istek hata verip geri alındıysa
   (`rollback_and_reload`, işlem sonu hatası) bildirim yoktur ve e-posta da gitmez. `call_on_close` istek
   bittikten (Pony `db_session`'ı kapandıktan, yani kayıt yazıldıktan) sonra çalışır.

Kapatma valfi ve test adresi ödeme hatırlatmalarıyla ortaktır (`SANDIKv2_REMINDER_EMAIL_ENABLED`,
`SANDIKv2_REMINDER_EMAIL_TEST_ADDRESS`); e-posta ayarı (`SANDIKv2_EMAIL_BOT_*`) yoksa hiçbir şey yapılmaz.
İstek dışında (gecelik iş, betikler) oluşturulan bildirim e-postayla gönderilmez.
"""
import sys
import traceback
from functools import partial

from flask import after_this_request, g, has_request_context, render_template, url_for
from pony.orm import db_session, flush, select

from sandik.bot import email_bot
from sandik.utils import reminder, seo
from sandik.utils.db_models import Notification

TEMPLATE = "email/notification.html"
# Gönderim bir web işçisinin içinde olur: hata hâlinde yalnızca bir kez daha denenir.
TRIALS_REMAINING = 1
_G_KEY = "_notification_emails"


def is_enabled() -> bool:
    return email_bot.is_configured() and reminder.is_enabled()


def _one_line(text) -> str:
    """E-posta konusu tek satır olmalı (kullanıcı adında satır sonu olabilir)"""
    return " ".join(str(text or "").split())


def build_email(notification) -> dict:
    """Bildirimin e-postası; entity içermeyen düz sözlük (`id`, `web_user_id`, `title` gönderimde denetlenir)"""
    from sandik.auth import utils as auth_utils  # döngüsel import: auth.utils -> general.db -> burası

    web_user = notification.web_user_ref
    data = {
        "name_surname": web_user.name_surname,
        "title": notification.title,
        "text": notification.text,
        "url": seo.absolute_url(notification.url or url_for("general_page_bp.index_page")),
        "preference_url": seo.absolute_url(url_for("auth_page_bp.reminder_preference_by_token_page",
                                                   token=auth_utils.create_reminder_preference_token(web_user))),
    }
    return {
        "id": notification.id,
        "web_user_id": web_user.id,
        "title": notification.title,
        "to_address": web_user.email_address,
        "subject": _one_line(notification.title),
        "html": render_template(TEMPLATE, data=data),
    }


def queue(notification):
    """Alıcı istiyorsa bildirimin e-postasını isteğin sonunda gönderilmek üzere sıraya koyar"""
    web_user = notification.web_user_ref
    if not has_request_context() or web_user is None:
        return
    if not web_user.is_active or not web_user.wants_notification_email() or not is_enabled():
        return

    flush()  # kimlik (id) gönderimde bildirimin hâlâ durduğunu denetlemek için gerekir
    items = g.get(_G_KEY)
    if items is None:
        items = []
        setattr(g, _G_KEY, items)

        @after_this_request
        def _send_after_response(response):
            response.call_on_close(partial(deliver, items))
            return response

    items.append(build_email(notification))


def _still_exists(items):
    """Veritabanında (aynı kişi ve başlıkla) duran bildirimlerin e-postaları"""
    ids = [item["id"] for item in items]
    with db_session:
        rows = set(select((n.id, n.web_user_ref.id, n.title) for n in Notification if n.id in ids)[:])
    return [item for item in items if (item["id"], item["web_user_id"], item["title"]) in rows]


def send_all(items):
    """Tek SMTP bağlantısıyla gönderir; bir alıcıdaki hata diğerlerini durdurmaz"""
    test_address = reminder.get_test_address()
    with email_bot.email_bot_session() as bot:
        for item in items:
            to_address = test_address or item["to_address"]
            subject = f"[TEST] {item['subject']}" if test_address else item["subject"]
            try:
                email_bot.send_html_email(bot=bot, to_address=to_address, subject=subject, html=item["html"],
                                          trials_remaining=TRIALS_REMAINING)
            except Exception as e:
                print(f"[HATA] Bildirim e-postası gönderilemedi (bildirim {item['id']}): "
                      f"{type(e).__name__}: {e}", file=sys.stderr)


def deliver(items):
    """Yanıt gönderildikten sonra çalışır; hiçbir hata dışarı çıkmaz (yanıt zaten gitti)"""
    try:
        items = _still_exists(items)
        if items:
            send_all(items)
    except Exception:
        print("[HATA] Bildirim e-postaları gönderilemedi", file=sys.stderr)
        traceback.print_exc()
