from passlib.hash import pbkdf2_sha256 as hasher
from pony.orm import flush

from sandik.auth.exceptions import EmailAlreadyExist
from sandik.utils.db_models import WebUser, Log, ReminderPreference, ManagerReminderPreference, \
    SandikBackupPreference, NotificationEmailPreference, get_updated_fields


# Kişisel API anahtarı (Cüzdan bağlantısı) `WebUser.preferences` içinde bu anahtarlarla durur
API_TOKEN_HASH_KEY = "api_token_hash"
API_TOKEN_CREATED_KEY = "api_token_created_at"


def get_web_user(password=None, web_user=None, **kwargs) -> WebUser:
    web_user = web_user or WebUser.get(**kwargs)
    if web_user and password:
        if not hasher.verify(password, web_user.password_hash):
            return None
    return web_user


def get_admin_web_users():
    return select_web_users(lambda wu: wu.is_admin())


def add_web_user(email_address, password=None, **kwargs) -> WebUser:
    if get_web_user(email_address=email_address):
        raise EmailAlreadyExist('Bu e-posta adresiyle daha önce kaydolunmuş.')
    if password is None and not kwargs.get("password_hash"):
        raise Exception('add_web_user fonksiyonuna \"password\" veya \"password_hash\" verilmek zorundadır')

    password_hash = kwargs.pop("password_hash", None) or hasher.hash(password)
    web_user = create_web_user(created_by=get_or_create_bot_user(which="anonymous"),
                               log_type=Log.TYPE.WEB_USER.REGISTER,
                               email_address=email_address, password_hash=password_hash, **kwargs)
    return web_user


def create_web_user(created_by=None, log_type=Log.TYPE.CREATE, **kwargs) -> WebUser:
    web_user = WebUser(**kwargs)
    if created_by is not None:
        Log(web_user_ref=created_by, type=log_type, logged_web_user_ref=web_user)
    return web_user


def update_web_user(web_user, updated_by, email_address=None, log_type=Log.TYPE.WEB_USER.UPDATE, **kwargs) -> WebUser:
    if email_address and get_web_user(email_address=email_address):
        raise EmailAlreadyExist('Bu e-posta adresiyle daha önce kaydolunmuş.')

    if kwargs.get("password"):
        kwargs["password_hash"] = hasher.hash(kwargs.pop("password"))

    updated_fields = get_updated_fields(new_values=kwargs, db_object=web_user)
    if updated_by:
        Log(web_user_ref=updated_by, type=log_type, logged_web_user_ref=web_user, detail=str(updated_fields))
    web_user.set(**kwargs)
    return web_user


def update_reminder_preference(web_user, updated_by, month_start_day, next_month_day) -> WebUser:
    """Hatırlatma günlerini `WebUser.preferences` Json'una yazar.

    Günler `ReminderPreference.is_valid_day` ile doğrulanır (`0` ya da 1-28); geçersiz değer
    `ValueError` fırlatır — formdan gelmeyen bir çağrının sessizce bozuk gün yazmasını engeller.

    `sandik/db.py` → `update_member_preferences` ile aynı kalıp: yalnızca verilen anahtarlar
    güncellenir, Json'daki diğer tercihler korunur.
    """
    for day in (month_start_day, next_month_day):
        if not ReminderPreference.is_valid_day(day):
            raise ValueError(f"Geçersiz hatırlatma günü: {day}")

    preferences = {
        ReminderPreference.MONTH_START_KEY: month_start_day,
        ReminderPreference.NEXT_MONTH_KEY: next_month_day,
    }

    updated_fields = {}
    for key, value in preferences.items():
        if key not in web_user.preferences.keys():
            updated_fields[f"preferences.{key}"] = {"new": value}
        elif value != web_user.preferences[key]:
            updated_fields[f"preferences.{key}"] = {"new": value, "old": web_user.preferences[key]}

    if updated_by:
        Log(web_user_ref=updated_by, type=Log.TYPE.WEB_USER.UPDATE, logged_web_user_ref=web_user,
            detail=str(updated_fields)[:1000])

    web_user.preferences.update(preferences)
    flush()
    return web_user


def update_manager_reminder_preference(web_user, updated_by, sandik_ids) -> WebUser:
    """Yönetici ön hatırlatmasının açık olduğu sandıkları `WebUser.preferences` Json'una yazar.

    Yalnızca kişinin işlem girme yetkisi olduğu sandıklar kaydedilir (`get_managed_sandiks`); başka
    bir kimlik sessizce atılır. Json'daki diğer tercihlere dokunulmaz.

    Yetkisi olmadığı için formda görünmeyen bir sandığın eski kaydı korunmaz: liste her kayıtta formun
    gösterdiği sandıklarla yeniden kurulur. Yetkisi geri verilirse tercih yeniden açılmalıdır.
    """
    allowed = {s.id for s in web_user.get_managed_sandiks()}
    new_ids = sorted({int(i) for i in sandik_ids if int(i) in allowed})
    old_ids = web_user.get_manager_reminder_sandik_ids()

    if new_ids != sorted(old_ids) and updated_by:
        Log(web_user_ref=updated_by, type=Log.TYPE.WEB_USER.UPDATE, logged_web_user_ref=web_user,
            detail=str({f"preferences.{ManagerReminderPreference.SANDIK_IDS_KEY}":
                        {"new": new_ids, "old": old_ids}})[:1000])

    web_user.preferences[ManagerReminderPreference.SANDIK_IDS_KEY] = new_ids
    flush()
    return web_user


def update_sandik_backup_preference(web_user, updated_by, frequencies) -> WebUser:
    """Sandık yedeği e-postasının sıklıklarını yazar: `frequencies` = `{sandık kimliği: "off"|"daily"|"monthly"}`.

    Yalnızca kişinin **yönetici yetkisi** olduğu sandıklar yazılır (`get_admin_sandiks`); başka kimlikler ve
    tanınmayan değerler sessizce atılır. Verilmeyen sandığın tercihi değişmez; yetkisi kalmayan sandığın eski
    satırı silinir. Json'daki diğer tercihlere dokunulmaz.
    """
    allowed = {s.id for s in web_user.get_admin_sandiks()}
    old = web_user.get_sandik_backup_frequencies()
    new = {sid: f for sid, f in old.items() if sid in allowed}
    for sandik_id, frequency in frequencies.items():
        try:
            sandik_id = int(sandik_id)
        except (TypeError, ValueError):
            continue
        if sandik_id not in allowed or not SandikBackupPreference.is_valid(frequency):
            continue
        if frequency == SandikBackupPreference.OFF:
            new.pop(sandik_id, None)
        else:
            new[sandik_id] = frequency

    if new != old and updated_by:
        Log(web_user_ref=updated_by, type=Log.TYPE.WEB_USER.UPDATE, logged_web_user_ref=web_user,
            detail=str({f"preferences.{SandikBackupPreference.KEY}": {"new": new, "old": old}})[:1000])

    web_user.preferences[SandikBackupPreference.KEY] = {str(k): v for k, v in sorted(new.items())}
    flush()
    return web_user


def mark_sandik_backup_sent(web_user, sandik_ids, day) -> WebUser:
    """Bu sandıkların yedeği bugün gönderildi (`SandikBackupPreference.SENT_KEY`); diğer tercihlere dokunulmaz."""
    sent = {str(k): v for k, v in web_user.get_sandik_backup_sent().items()}
    for sandik_id in sandik_ids:
        sent[str(sandik_id)] = day.isoformat()
    web_user.preferences[SandikBackupPreference.SENT_KEY] = sent
    flush()
    return web_user


def update_notification_email_preference(web_user, updated_by, enabled) -> WebUser:
    """"Site bildirimleri e-postayla da gelsin" tercihini `WebUser.preferences` Json'una yazar.

    Json'daki diğer tercihlere dokunulmaz; değer değiştiyse `Log` yazılır.
    """
    enabled = bool(enabled)
    old = web_user.wants_notification_email()
    if enabled != old and updated_by:
        Log(web_user_ref=updated_by, type=Log.TYPE.WEB_USER.UPDATE, logged_web_user_ref=web_user,
            detail=str({f"preferences.{NotificationEmailPreference.KEY}": {"new": enabled, "old": old}}))

    web_user.preferences[NotificationEmailPreference.KEY] = enabled
    flush()
    return web_user


def mark_announcement_sent(web_user, key, when) -> WebUser:
    """Duyuru bu kişiye gönderildi; `sandik/utils/announcement.py` bir daha göndermez.

    `preferences["announcements"]` = `{<duyuru anahtarı>: "YYYY-MM-DD HH:MM"}`; diğer tercihlere dokunulmaz.
    """
    sent = dict((web_user.preferences or {}).get("announcements") or {})
    sent[key] = when.strftime("%Y-%m-%d %H:%M")
    web_user.preferences["announcements"] = sent
    flush()
    return web_user


def get_or_create_bot_user(which):
    domain = "sandik.com"
    bot_user = WebUser.get(email_address=f'{which}@{domain}')
    if not bot_user:
        bot_user = create_web_user(email_address=f'{which}@{domain}', password_hash=hasher.hash(f'{which}pw'),
                                   name=which, surname=which)
        flush()
    return bot_user


def password_reset(web_user, new_password):
    return update_web_user(web_user=web_user, password=new_password,
                           log_type=Log.TYPE.WEB_USER.PASSWORD_RESET,
                           updated_by=get_or_create_bot_user(which="anonymous"))


def select_web_users(*args, **kwargs):
    return WebUser.select(*args, **kwargs)


def confirm_web_user(web_user_id, updated_by) -> WebUser:
    web_user = get_web_user(id=web_user_id)
    web_user.set(is_active_=True)
    web_user.logs_set.add(Log(web_user_ref=updated_by, type=Log.TYPE.WEB_USER.CONFIRM))
    return web_user


def block_web_user(web_user_id, updated_by) -> WebUser:
    # TODO Admin engellenemez
    web_user = get_web_user(id=web_user_id)
    web_user.set(is_active_=False)
    web_user.logs_set.add(Log(web_user_ref=updated_by, type=Log.TYPE.WEB_USER.BLOCK))

    return web_user


def web_users_form_choices(exclusions=None, only_active_user=False):
    if exclusions is None:
        exclusions = []
    choices = [
        (wu.id, wu.display_name())
        for wu in WebUser.select(lambda wu: wu not in exclusions and only_active_user <= wu.is_active).order_by(
            lambda wu: wu.name_surname.lower())
    ]
    return choices


def set_api_token_hash(web_user, updated_by, token_hash):
    """Kişisel API anahtarının özetini `WebUser.preferences` Json'una yazar; `None` anahtarı kaldırır.

    Anahtarın kendisi saklanmaz, yalnızca SHA-256 özeti (bkz. `auth/utils.py` → `create_api_token`).
    Json'daki diğer tercihlere dokunulmaz (`update_reminder_preference` ile aynı kalıp).
    """
    from datetime import datetime

    preferences = dict(web_user.preferences or {})
    had_token = bool(preferences.get(API_TOKEN_HASH_KEY))
    if token_hash:
        preferences[API_TOKEN_HASH_KEY] = token_hash
        preferences[API_TOKEN_CREATED_KEY] = datetime.now().strftime("%Y-%m-%d %H:%M")
        detail = "API anahtarı yenilendi" if had_token else "API anahtarı oluşturuldu"
    else:
        preferences.pop(API_TOKEN_HASH_KEY, None)
        preferences.pop(API_TOKEN_CREATED_KEY, None)
        detail = "API anahtarı silindi"

    if updated_by:
        Log(web_user_ref=updated_by, type=Log.TYPE.WEB_USER.UPDATE, logged_web_user_ref=web_user, detail=detail)

    web_user.preferences = preferences
    flush()
    return web_user
