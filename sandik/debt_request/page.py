"""Borç talebi sayfaları.

Üye tarafı (`/sandik/<id>/borc-iste`): sohbet ya da form (üye seçer, seçim tarayıcıda saklanır). Sohbet `api.py`deki
JSON uçlarını çağırır; form bu sayfaya gönderilir, tahmin alanlar değiştikçe aynı JSON ucundan canlı güncellenir.
Yönetici tarafı (`/sandik/<id>/borc-talepleri`) bekleyen talepleri, kasaya göre öneriyi ve ayarları gösterir.
"""
from datetime import date

from dateutil.relativedelta import relativedelta
from flask import Blueprint, flash, g, redirect, render_template, url_for
from flask_login import current_user
from pony.orm import desc

from sandik.debt_request import db, forms, notify, utils
from sandik.debt_request.exceptions import DebtRequestException
from sandik.debt_request.requirement import debt_request_required
from sandik.sandik.requirement import sandik_authorization_required, to_be_member_of_sandik_required
from sandik.utils import LayoutPI, rollback_and_reload
from sandik.utils.db_models import DebtRequest
from sandik.utils.exceptions import Sandikv2Exception

debt_request_page_bp = Blueprint('debt_request_page_bp', __name__, template_folder='templates')


"""
######################################################################################################################
#################################################  Üye  ##############################################################
######################################################################################################################
"""


@debt_request_page_bp.route('borc-iste', methods=["GET", "POST"])
@to_be_member_of_sandik_required
def member_page(sandik_id):
    form = forms.DebtRequestForm()
    today = date.today()
    form.needed_date.render_kw = {"min": today.isoformat(),
                                  "max": (today + relativedelta(months=utils.MAX_NEEDED_MONTHS)).isoformat()}

    if g.sandik.is_debt_request_enabled and form.validate_on_submit():
        try:
            utils.create_request(member=g.member, amount=form.amount_value(), needed_date=form.needed_date.data,
                                 number_of_installment=form.number_of_installment.data,
                                 note=(form.note.data or "").strip(), created_by=current_user,
                                 notify=notify.new_request)
        except DebtRequestException as e:
            rollback_and_reload()
            form.amount.errors = list(form.amount.errors) + [str(e)]
        else:
            flash("Talebiniz yöneticiye iletildi.", "success")
            return redirect(url_for("debt_request_page_bp.member_page", sandik_id=sandik_id))

    if not form.is_submitted():
        form.needed_date.data = today
        form.number_of_installment.data = 1

    g.form = form
    return render_template("debt_request/member_page.html",
                           page_info=LayoutPI(title="Borç iste", active_dropdown="member-debt-request"))


"""
######################################################################################################################
###########################################  Yönetici: talepler  #####################################################
######################################################################################################################
"""


@debt_request_page_bp.route('borc-talepleri')
@sandik_authorization_required("read")
def debt_requests_page(sandik_id):
    g.plan = utils.build_plan(g.sandik)
    g.history = db.get_requests_of_sandik(g.sandik).filter(
        lambda r: r.status != DebtRequest.STATUS.WAITING).order_by(lambda r: desc(r.resolved_time))[:30]
    g.can_write = current_user.has_permission(sandik=g.sandik, permission="write")
    g.can_admin = current_user.has_permission(sandik=g.sandik, permission="admin")
    g.ITEM_STATE = utils.ITEM_STATE
    g.reject_forms = {
        item["request"].id: forms.RejectDebtRequestForm(
            request_id=item["request"].id,
            f_action=url_for("debt_request_page_bp.reject_page", sandik_id=sandik_id,
                             request_id=item["request"].id))
        for item in g.plan["items"]
    }
    if g.can_admin:
        g.settings_form = forms.DebtRequestSettingsForm(
            f_action=url_for("debt_request_page_bp.settings_page", sandik_id=sandik_id))
        g.settings_form.is_debt_request_enabled.data = g.sandik.is_debt_request_enabled
    return render_template("debt_request/debt_requests_page.html",
                           page_info=LayoutPI(title="Borç talepleri", active_dropdown="management-debt-requests"))


def _back_to_list(sandik_id):
    return redirect(url_for("debt_request_page_bp.debt_requests_page", sandik_id=sandik_id))


@debt_request_page_bp.route('borc-talepleri/<int:request_id>/ver', methods=["POST"])
@sandik_authorization_required("write")
@debt_request_required()
def approve_page(sandik_id, request_id):
    debt_request = g.debt_request
    name = debt_request.member_ref.web_user_ref.name_surname
    amount_str = g.sandik.amount_str(debt_request.amount)
    try:
        utils.approve_request(debt_request, approved_by=current_user, notify=notify.resolved)
        flash(f"{name} için {amount_str} borç sandığa işlendi.", "success")
    except Sandikv2Exception as e:  # talep beklemede değil, limit/kasa/taksit kuralı aşıldı vb.
        rollback_and_reload()
        flash(str(e), "danger")
    return _back_to_list(sandik_id)


@debt_request_page_bp.route('borc-talepleri/<int:request_id>/reddet', methods=["POST"])
@sandik_authorization_required("write")
@debt_request_required()
def reject_page(sandik_id, request_id):
    form = forms.RejectDebtRequestForm(request_id=request_id)
    if not form.validate_on_submit():
        for error in form.get_all_errors():
            flash(error, "danger")
        return _back_to_list(sandik_id)
    try:
        utils.reject_request(g.debt_request, rejected_by=current_user, reason=(form.reason.data or "").strip(),
                             notify=notify.resolved)
        flash("Talep reddedildi.", "info")
    except DebtRequestException as e:
        rollback_and_reload()
        flash(str(e), "danger")
    return _back_to_list(sandik_id)


@debt_request_page_bp.route('borc-talepleri/ayarlar', methods=["POST"])
@sandik_authorization_required("admin")
def settings_page(sandik_id):
    form = forms.DebtRequestSettingsForm()
    if form.validate_on_submit():
        db.set_debt_request_enabled(g.sandik, updated_by=current_user,
                                    is_enabled=bool(form.is_debt_request_enabled.data))
        flash("Borç talebi ayarları kaydedildi.", "success")
    else:
        for error in form.get_all_errors():
            flash(error, "danger")
    return _back_to_list(sandik_id)
