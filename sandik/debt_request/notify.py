"""Borç talebi bildirimleri: site içi bildirim (her zaman) + yöneticilere e-posta (ayarlıysa).

E-posta isteğin içinde gönderilir; hata verirse talep yine kaydedilir, yalnızca e-posta gitmez.
Ödeme hatırlatmalarıyla aynı kapatma valfi (`SANDIKv2_REMINDER_EMAIL_ENABLED`) ve test adresi geçerlidir.
"""
from flask import render_template, url_for

from sandik.bot import email_bot
from sandik.general import db as general_db
from sandik.utils import reminder
from sandik.utils.db_models import DebtRequest


def managers_of(sandik):
    """Sandıkta işlem girme yetkisi olan (yönetici ya da yazma yetkili) kullanıcılar."""
    users = set()
    for authority in sandik.sandik_authority_types_set:
        if authority.is_admin or authority.can_write:
            users.update(authority.web_users_set)
    return sorted(users, key=lambda u: u.id)


def _send_email(to_address, subject, html):
    if not (email_bot.is_configured() and reminder.is_enabled()):
        return
    test_address = reminder.get_test_address()
    if test_address:
        to_address, subject = test_address, f"[TEST] {subject}"
    try:
        email_bot.send_single_html_email(to_address=to_address, subject=subject, html=html)
    except Exception as e:  # e-posta gitmese de talep kaydı geçerlidir
        print(f"[borç talebi] e-posta gönderilemedi: {e}")


def new_request(request: DebtRequest):
    sandik = request.sandik_ref
    member_name = request.member_ref.web_user_ref.name_surname
    title = f"Yeni borç talebi: {member_name}"
    text = (f"{member_name}, {sandik.name} sandığından {sandik.amount_str(request.amount)} borç istedi "
            f"({request.number_of_installment} taksit, {request.needed_date:%d.%m.%Y} tarihine).")
    url = url_for("debt_request_page_bp.debt_requests_page", sandik_id=sandik.id)
    for manager in managers_of(sandik):
        general_db.create_notification(to_web_user=manager, title=title, text=text, url=url)

    html = render_template("debt_request/email_new_request.html", request=request, sandik=sandik,
                           url=url_for("debt_request_page_bp.debt_requests_page", sandik_id=sandik.id,
                                       _external=True))
    for manager in managers_of(sandik):
        _send_email(manager.email_address, title, html)


def resolved(request: DebtRequest):
    sandik = request.sandik_ref
    web_user = request.member_ref.web_user_ref
    if not web_user:
        return
    if request.status == DebtRequest.STATUS.APPROVED:
        title = "Borç talebin karşılandı"
        text = (f"{sandik.name}: {sandik.amount_str(request.amount)} borç hesabına gönderildi ve sandığa "
                f"{request.number_of_installment} taksit olarak işlendi.")
    else:
        title = "Borç talebin reddedildi"
        text = f"{sandik.name}: {sandik.amount_str(request.amount)} borç talebin reddedildi."
        if request.resolution_note:
            text += f" Not: {request.resolution_note}"
    general_db.create_notification(to_web_user=web_user, title=title, text=text,
                                   url=url_for("debt_request_page_bp.chat_page", sandik_id=sandik.id))
