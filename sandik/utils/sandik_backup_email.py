"""Sandık yedeğinin e-postayla gönderimi: isteyen sandık yöneticisine, seçtiği sıklıkta (her gün ya da her ay).

Kullanıcı istedi: gecelik site yedeğinin yanında her sandığın yöneticisine de yalnızca o sandığa ait bir yedek
gitsin; yalnızca isteyen yöneticilere, sıklığı yönetici seçsin.

- **Kim:** sandıkta **yönetici yetkisi** olan kişi (`WebUser.get_admin_sandiks`; yazma/okuma yetkisi yetmez).
  Yetki kalkınca e-posta da kesilir.
- **Tercih sandık başınadır, varsayılan kapalıdır** (`SandikBackupPreference`). Sayfalar: `/tercihlerim`,
  e-postadaki `/tercih/<token>` ve sandıktaki `/sandik/<id>/yedek`.
- **Ne zaman:** gecelik görevde (`clock.py`). Günlükte o gün, aylıkta o ay gönderilmediyse gönderilir; son gönderim
  günü kişinin tercihlerine yazılır (`SENT_KEY`). Yani aylık yedek ayın ilk gecesi gider; tercih ay ortasında
  açılırsa ilki ertesi gece gelir. Bir gece görev çalışmazsa sonraki gece telafi eder.
- **Kişi başına tek e-posta**: o gece sırası gelen bütün sandıkların dosyaları ekte (sandık başına Excel + SQL).
  Aynı sandığın birden fazla yöneticisi varsa dosyalar bir kez üretilir.

Akış `reminder.py` ile aynıdır: kapatma valfi ve test adresi ortaktır (`SANDIKv2_REMINDER_EMAIL_*`),
`render`/`send` dışarıdan verilir; test adresine gönderim "gönderildi" işaretlenmez.
"""
from datetime import date
from time import sleep

from pony.orm import db_session

from sandik.auth import db as auth_db
from sandik.backup import sandik_backup
from sandik.utils import reminder
from sandik.utils.db_models import WebUser, SandikBackupPreference
from sandik.utils.manager_reminder import date_to_tr_text


def _attachments_of(sandik, today, cache):
    if sandik.id not in cache:
        cache[sandik.id] = [
            (sandik_backup.file_name(sandik, "xlsx", today), sandik_backup.build_xlsx(sandik),
             sandik_backup.XLSX_MIMETYPE),
            (sandik_backup.file_name(sandik, "sql", today), sandik_backup.build_sql(sandik),
             sandik_backup.SQL_MIMETYPE),
        ]
    return cache[sandik.id]


def collect_recipients(today: date = None, page_url_builder=None, preference_url_builder=None):
    """Bugün yedek alacak yöneticiler ve ekleri. `db_session` içinde çağrılmalıdır."""
    today = today or date.today()
    cache = {}
    recipients = []
    for web_user in WebUser.select().order_by(WebUser.id):
        frequencies = web_user.get_sandik_backup_frequencies()
        if not frequencies or not web_user.email_address or not web_user.is_active:
            continue
        sent = web_user.get_sandik_backup_sent()
        due = [s for s in web_user.get_admin_sandiks()
               if s.id in frequencies and SandikBackupPreference.is_due(frequencies[s.id], sent.get(s.id), today)]
        if not due:
            continue

        attachments = []
        sandiks = []
        for sandik in due:
            attachments.extend(_attachments_of(sandik, today, cache))
            sandiks.append({
                "sandik_id": sandik.id,
                "sandik_name": sandik.name,
                "currency": sandik.currency,
                "frequency": frequencies[sandik.id],
                "frequency_text": SandikBackupPreference.strings[frequencies[sandik.id]],
                "active_member_count": sandik.get_active_members().count(),
                "final_status": sandik.get_final_status(),
                "page_url": page_url_builder(sandik.id) if page_url_builder else None,
            })
        recipients.append({
            "web_user_id": web_user.id,
            "email_address": web_user.email_address,
            "name_surname": web_user.name_surname,
            "preference_url": preference_url_builder(web_user) if preference_url_builder else None,
            "day": today,
            "day_text": date_to_tr_text(today),
            "sandiks": sandiks,
            "attachments": attachments,
        })
    return recipients


def build_subject(data):
    day = f"{data['day'].day:02d}.{data['day'].month:02d}.{data['day'].year}"
    if len(data["sandiks"]) == 1:
        return f"📦 Sandık yedeği: {data['sandiks'][0]['sandik_name']} ({day})"
    return f"📦 Sandık yedekleri: {len(data['sandiks'])} sandık ({day})"


def run_sandik_backup_email(render, send, today: date = None, dry_run=False, log=print, page_url_builder=None,
                            preference_url_builder=None):
    """Sırası gelen yedekleri gönderir. Döner: `{"sent", "failed", "recipients"}`.

    `send(to_address, subject, html, attachments=[(ad, bayt, MIME), ...])`.
    """
    today = today or date.today()
    with db_session:
        recipients = collect_recipients(today=today, page_url_builder=page_url_builder,
                                        preference_url_builder=preference_url_builder)

    label = "[sandık yedeği] "
    result = {"sent": 0, "failed": 0, "recipients": len(recipients)}
    log(f"{label}{len(recipients)} kişiye gönderilecek")

    test_address = reminder.get_test_address()
    sleep_seconds = reminder.get_sleep_seconds()
    for index, data in enumerate(recipients):
        subject = build_subject(data)
        if test_address:
            subject = f"[TEST] {subject}"
        html = render(data)
        size_kb = sum(len(content) for _, content, _ in data["attachments"]) // 1024

        if dry_run:
            log(f"  - (kuru) {data['email_address']} <- {subject} ({len(data['attachments'])} ek, {size_kb} KB)")
            continue

        to_address = test_address or data["email_address"]
        try:
            send(to_address, subject, html, attachments=data["attachments"])
        except Exception as e:
            result["failed"] += 1
            log(f"  ! {to_address} gönderilemedi: {type(e).__name__} -> {e}")
        else:
            result["sent"] += 1
            log(f"  - {to_address} gönderildi ({len(data['attachments'])} ek, {size_kb} KB)")
            if not test_address:
                with db_session:
                    auth_db.mark_sandik_backup_sent(web_user=WebUser[data["web_user_id"]],
                                                    sandik_ids=[s["sandik_id"] for s in data["sandiks"]], day=today)

        if sleep_seconds and index < len(recipients) - 1:
            sleep(sleep_seconds)

    log(f"{label}bitti: {result['sent']} gönderildi, {result['failed']} başarısız")
    return result
