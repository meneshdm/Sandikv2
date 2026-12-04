"""Borç talebi bildirimleri: site bildirimi (`general_db.create_notification`).

Ayrıca e-posta gönderilmez: alıcı "Site bildirimleri e-postayla da gelsin" tercihini açtıysa bildirimin e-postası
`create_notification` içinde **e-posta kuyruğuna** yazılır (bkz. CLAUDE.md "Site bildirimlerinin e-postası"). İlk
sürüm yöneticiye ayrıca kendi e-postasını gönderiyordu; Muhammed istedi (PR #77): aynı olay iki e-posta olmasın.
"""
from flask import url_for

from sandik.general import db as general_db
from sandik.utils.db_models import DebtRequest


def managers_of(sandik):
    """Sandıkta işlem girme yetkisi olan (yönetici ya da yazma yetkili) kullanıcılar."""
    users = set()
    for authority in sandik.sandik_authority_types_set:
        if authority.is_admin or authority.can_write:
            users.update(authority.web_users_set)
    return sorted(users, key=lambda u: u.id)


def new_request(request: DebtRequest):
    sandik = request.sandik_ref
    member_name = request.member_ref.web_user_ref.name_surname
    title = f"Yeni borç talebi: {member_name}"
    text = (f"{member_name}, {sandik.name} sandığından {sandik.amount_str(request.amount)} borç istedi "
            f"({request.number_of_installment} taksit, {request.needed_date:%d.%m.%Y} tarihine).")
    url = url_for("debt_request_page_bp.debt_requests_page", sandik_id=sandik.id)
    for manager in managers_of(sandik):
        general_db.create_notification(to_web_user=manager, title=title, text=text, url=url)


def resolved(request: DebtRequest):
    sandik = request.sandik_ref
    web_user = request.member_ref.web_user_ref
    if not web_user:
        return
    if request.status == DebtRequest.STATUS.APPROVED:
        title = "Borç talebiniz karşılandı"
        text = (f"{sandik.name}: {sandik.amount_str(request.amount)} borç hesabınıza gönderildi ve sandığa "
                f"{request.number_of_installment} taksit olarak işlendi.")
    else:
        title = "Borç talebiniz reddedildi"
        text = f"{sandik.name}: {sandik.amount_str(request.amount)} borç talebiniz reddedildi."
        if request.resolution_note:
            text += f" Not: {request.resolution_note}"
    general_db.create_notification(to_web_user=web_user, title=title, text=text,
                                   url=url_for("debt_request_page_bp.member_page", sandik_id=sandik.id))
