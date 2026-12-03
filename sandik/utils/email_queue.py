"""
Veritabanındaki e-posta kuyruğu (`EmailQueue`).

Kullanıcı istedi: bir isteğin içinde oluşan e-posta (ör. site bildirimi) isteğin içinde SMTP'ye çıkmasın,
veritabanındaki bir kuyruğa yazılsın; kuyruğu ayrı bir görev değil web işçisi boşaltsın.

PythonAnywhere'e göre tasarım:

- Web uygulamasında thread yoktur, istekten uzun yaşayan alt süreç öldürülür. Bu yüzden kuyruk **yanıt
  tarayıcıya gittikten sonra** (`response.call_on_close`) aynı işçi süreçte boşaltılır: sayfa SMTP'yi beklemez.
  O sürede işçi başka istek almaz; bu yüzden bir boşaltma en fazla `WEB_MAX_ITEMS` e-posta ve
  `WEB_TIME_BUDGET_SECONDS` sürer, hata olunca beklenmez (`trials_remaining=0`): yeniden deneme kuyruğun işidir.
- `enqueue` satırı isteğin kendi veritabanı işleminde yazar. İstek hata verip geri alınırsa e-posta da yok olur;
  `call_on_close` Pony `db_session`'ı kapandıktan (kayıt yazıldıktan) sonra çalışır.
- Gönderilemeyen e-posta artan aralıklarla yeniden denenir (`RETRY_DELAYS`), hakkı bitince "gönderilemedi"
  olur ve sunucu hata günlüğüne yazılır. Sırası gelen satır, e-posta eklemeyen isteklerin sonunda da işlenir
  (`install`: süreç başına en fazla dakikada bir bakılır); gecelik iş (`clock.py`) de kalanları gönderir ve eski
  satırları siler (`cleanup`).
- Birden fazla işçi aynı satırı almaz: satır önce "gönderiliyor" olarak işaretlenip kaydedilir (Pony'nin iyimser
  denetimi, kaybeden işçi satırı atlar). Gönderirken öldürülen işçinin satırı `STALE_SENDING` sonra yeniden
  sıraya girer; bu durumda e-posta iki kez gidebilir, kaybolmaz.

Kapatma valfi ve test adresi ödeme hatırlatmalarıyla ortaktır (`SANDIKv2_REMINDER_EMAIL_ENABLED`,
`SANDIKv2_REMINDER_EMAIL_TEST_ADDRESS`; test adresi gönderim anında uygulanır). E-posta ayarı
(`SANDIKv2_EMAIL_BOT_*`) yoksa ya da valf kapalıysa kuyruğa hiçbir şey yazılmaz ve kuyruk boşaltılmaz.
"""
import sys
import time
import traceback
from datetime import datetime, timedelta

from flask import after_this_request, g, has_request_context
from pony.orm import TransactionError, db_session, flush, select

from sandik.bot import email_bot
from sandik.utils import reminder
from sandik.utils.db_models import EmailQueue

# Web işçisinin bir boşaltmada gönderebileceği en fazla e-posta ve süre (işçi bu sürede başka istek almaz)
WEB_MAX_ITEMS = 5
WEB_TIME_BUDGET_SECONDS = 20
# Gecelik iş için
NIGHTLY_MAX_ITEMS = 1000
NIGHTLY_TIME_BUDGET_SECONDS = 15 * 60

# n. başarısız denemeden sonra beklenecek süre; liste bitince e-posta "gönderilemedi" olur (~33 saat)
RETRY_DELAYS = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2),
                timedelta(hours=6), timedelta(hours=24))
MAX_ATTEMPTS = len(RETRY_DELAYS) + 1
# "Gönderiliyor"da bu kadar kalan satırın işçisi öldürülmüş sayılır
STALE_SENDING = timedelta(minutes=10)
# E-posta eklemeyen isteklerde sırası gelen satıra süreç başına en fazla bu sıklıkla bakılır
CHECK_INTERVAL_SECONDS = 60
# Satırlarda kişisel veri (ad, adres) var: gönderilenler kısa, gönderilemeyenler biraz daha uzun tutulur
KEEP_SENT = timedelta(days=7)
KEEP_FAILED = timedelta(days=30)

_G_KEY = "_email_queue_drain_scheduled"
_last_check = 0.0  # süreç belleğinde (time.monotonic)


def is_enabled() -> bool:
    return email_bot.is_configured() and reminder.is_enabled()


def _one_line(text) -> str:
    """E-posta konusu tek satır olmalı (başlık enjeksiyonu; adlarda satır sonu olabilir)"""
    return " ".join(str(text or "").split())


def enqueue(to_address, subject, html, source=""):
    """E-postayı kuyruğa yazar (açık bir `db_session` içinde çağrılır). Bir isteğin içindeyse kuyruk, yanıt
    gönderildikten sonra boşaltılır. E-posta kapalıysa hiçbir şey yazmaz ve `None` döner."""
    if not is_enabled() or not to_address:
        return None
    item = EmailQueue(to_address=to_address.strip(), subject=_one_line(subject) or "(konusuz)", html=html,
                      source=source or "")
    flush()  # kimlik (id) çağırana hemen lazım olabilir
    if has_request_context():
        @after_this_request
        def _drain_after_response(response):
            _attach_drain(response)
            return response
    return item


def _attach_drain(response):
    """Yanıt kapandıktan sonra kuyruğu boşaltır; istek başına bir kez"""
    if g.get(_G_KEY):
        return
    setattr(g, _G_KEY, True)
    response.call_on_close(drain_safely)


def install(flask_app):
    """E-posta eklemeyen isteklerin sonunda da (süreç başına dakikada bir) sırası gelen satırlara bakılır:
    yeniden denenecek e-postalar bir sonraki e-postayı ya da gecelik işi beklemesin."""

    @flask_app.after_request
    def _drain_email_queue_now_and_then(response):
        global _last_check
        try:
            if response.mimetype == "text/html" and not g.get(_G_KEY):
                now = time.monotonic()
                if now - _last_check >= CHECK_INTERVAL_SECONDS and is_enabled():
                    _last_check = now
                    _attach_drain(response)
        except Exception:
            traceback.print_exc()
        return response


def _release_stale(now):
    """İşçisi gönderirken öldürülmüş satırları yeniden sıraya koyar"""
    limit = now - STALE_SENDING
    with db_session:
        for item in select(e for e in EmailQueue
                           if e.status == EmailQueue.STATUS.SENDING and e.claimed_time < limit):
            if item.attempts >= MAX_ATTEMPTS:
                item.status = EmailQueue.STATUS.FAILED
                item.last_error = "Gönderilirken yarıda kaldı (deneme hakkı bitti)"
            else:
                item.status = EmailQueue.STATUS.PENDING
                item.next_try_time = now


def _claim_next(now):
    """Sırası gelen en eski satırı "gönderiliyor" olarak işaretleyip düz sözlük döner; yoksa `None`"""
    for _ in range(3):  # başka bir işçi aynı satırı aldıysa sıradakine geçilir
        try:
            with db_session:
                item = select(e for e in EmailQueue
                              if e.status == EmailQueue.STATUS.PENDING and e.next_try_time <= now) \
                    .order_by(EmailQueue.next_try_time, EmailQueue.id).first()
                if item is None:
                    return None
                if item.status != EmailQueue.STATUS.PENDING:  # okunur: iyimser denetime girer
                    continue
                item.status = EmailQueue.STATUS.SENDING
                item.claimed_time = now
                item.attempts += 1
                data = {"id": item.id, "to_address": item.to_address, "subject": item.subject, "html": item.html,
                        "source": item.source, "attempts": item.attempts}
            return data
        except TransactionError:
            continue
    return None


def _mark_sent(item_id):
    with db_session:
        item = EmailQueue.get(id=item_id)
        if item:
            item.status = EmailQueue.STATUS.SENT
            item.sent_time = datetime.now()
            item.last_error = ""


def _mark_failed(item_id, error, now):
    """Hata kaydedilir; hakkı kaldıysa yeniden denenmek üzere sıraya döner. Sonuç: "retry" ya da "failed"."""
    message = f"{type(error).__name__}: {error}"[:1000]
    with db_session:
        item = EmailQueue.get(id=item_id)
        if item is None:
            return "failed"
        item.last_error = message
        if item.attempts >= MAX_ATTEMPTS:
            item.status = EmailQueue.STATUS.FAILED
            print(f"[HATA] E-posta gönderilemedi, deneme hakkı bitti (kuyruk {item.id}, {item.source}): {message}",
                  file=sys.stderr)
            return "failed"
        item.status = EmailQueue.STATUS.PENDING
        item.next_try_time = now + RETRY_DELAYS[item.attempts - 1]
        print(f"[HATA] E-posta gönderilemedi, yeniden denenecek (kuyruk {item.id}, {item.source}): {message}",
              file=sys.stderr)
        return "retry"


def drain(max_items=WEB_MAX_ITEMS, time_budget=WEB_TIME_BUDGET_SECONDS):
    """Sırası gelen e-postaları tek SMTP bağlantısıyla gönderir. Sonuç: {"sent", "retry", "failed"} sayıları."""
    result = {"sent": 0, "retry": 0, "failed": 0}
    if not is_enabled():
        return result
    started = time.monotonic()
    test_address = reminder.get_test_address()
    _release_stale(datetime.now())

    bot = None
    try:
        while sum(result.values()) < max_items and time.monotonic() - started < time_budget:
            now = datetime.now()
            item = _claim_next(now)
            if item is None:
                break
            to_address = test_address or item["to_address"]
            subject = f"[TEST] {item['subject']}" if test_address else item["subject"]
            try:
                if bot is None:  # bağlantı yalnızca gönderilecek bir şey varsa açılır
                    bot = email_bot.create_email_bot_from_env()
                email_bot.send_html_email(bot=bot, to_address=to_address, subject=subject, html=item["html"],
                                          trials_remaining=0)
            except Exception as e:
                result[_mark_failed(item["id"], e, now)] += 1
                if bot is None:  # sunucuya bağlanılamadı: sıradakiler de gidemez
                    break
            else:
                _mark_sent(item["id"])
                result["sent"] += 1
    finally:
        if bot is not None:
            try:
                bot.disconnect_server()
            except Exception:
                pass
    return result


def drain_safely():
    """Yanıt gönderildikten sonra çalışır; hiçbir hata dışarı çıkmaz (yanıt zaten gitti)"""
    try:
        drain()
    except Exception:
        print("[HATA] E-posta kuyruğu boşaltılamadı", file=sys.stderr)
        traceback.print_exc()


def cleanup(now=None):
    """Eski satırları siler (gecelik iş). Silinen satır sayısını döner."""
    now = now or datetime.now()
    sent_limit, failed_limit = now - KEEP_SENT, now - KEEP_FAILED
    with db_session:
        sent = select(e for e in EmailQueue
                      if e.status == EmailQueue.STATUS.SENT and e.sent_time < sent_limit).delete(bulk=True)
        failed = select(e for e in EmailQueue
                        if e.status == EmailQueue.STATUS.FAILED and e.creation_time < failed_limit).delete(bulk=True)
    return (sent or 0) + (failed or 0)
