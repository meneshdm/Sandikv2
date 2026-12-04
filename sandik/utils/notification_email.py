"""
Site bildirimlerinin e-postayla da gönderilmesi.

Kullanıcı istedi: siteye düşen bildirimler (`general/db.py` → `create_notification`: üyelik başvurusu, güven
bağı isteği, sandığa katılan üye, yeni hisse ...) isteyene e-postayla da gelsin. Tercih kişiye aittir ve
**varsayılan kapalıdır** (`NotificationEmailPreference`, `/tercihlerim` → "Site bildirimleri").

Akış: `queue(notification)` bildirim oluşturulurken çağrılır. Alıcı istiyorsa e-posta **o anda** basılır (şablon,
mutlak adresler ve tercih bağlantısı uygulama bağlamı ister) ve veritabanındaki e-posta kuyruğuna yazılır
(`utils/email_queue.py`). Kuyruk yanıt tarayıcıya gittikten sonra web işçisi tarafından boşaltılır: sayfa
SMTP'yi beklemez. Satır bildirimle aynı veritabanı işleminde yazıldığı için istek hata verip geri alınırsa
(`rollback_and_reload`, işlem sonu hatası) e-posta da kuyruktan kalkar.

Kapatma valfi ve test adresi ödeme hatırlatmalarıyla ortaktır (`SANDIKv2_REMINDER_EMAIL_ENABLED`,
`SANDIKv2_REMINDER_EMAIL_TEST_ADDRESS`); e-posta ayarı (`SANDIKv2_EMAIL_BOT_*`) yoksa hiçbir şey yapılmaz.
İstek dışında (gecelik iş, betikler) oluşturulan bildirim e-postayla gönderilmez.
"""
from flask import has_request_context, render_template, url_for

from sandik.utils import email_queue, seo

TEMPLATE = "email/notification.html"
SOURCE = "bildirim"


def is_enabled() -> bool:
    return email_queue.is_enabled()


def build_email(notification) -> dict:
    """Bildirimin e-postası: `to_address`, `subject`, `html`"""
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
        "to_address": web_user.email_address,
        "subject": notification.title,  # kuyruk tek satıra indirir
        "html": render_template(TEMPLATE, data=data),
    }


def queue(notification):
    """Alıcı istiyorsa bildirimin e-postasını kuyruğa yazar (gönderim yanıt gittikten sonra)"""
    web_user = notification.web_user_ref
    if not has_request_context() or web_user is None:
        return None
    if not web_user.is_active or not web_user.wants_notification_email() or not is_enabled():
        return None
    return email_queue.enqueue(source=SOURCE, **build_email(notification))
