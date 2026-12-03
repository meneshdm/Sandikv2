"""Borç talebi sayfaları.

Üye tarafı (`/sandik/<id>/borc-iste`) bir sohbet ekranıdır; ekran JS ile aşağıdaki JSON uçlarını çağırır.
Yönetici tarafı (`/sandik/<id>/borc-talepleri`) bekleyen talepleri, kasaya göre öneriyi ve ayarları gösterir.
"""
from datetime import date

from dateutil.relativedelta import relativedelta

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from pony.orm import desc

from sandik.debt_request import db, notify, utils
from sandik.debt_request.exceptions import DebtRequestException
from sandik.sandik.requirement import sandik_authorization_required, to_be_member_of_sandik_required
from sandik.utils import LayoutPI, money, rollback_and_reload
from sandik.utils.db_models import DebtRequest
from sandik.utils.exceptions import Sandikv2Exception

debt_request_page_bp = Blueprint('debt_request_page_bp', __name__, template_folder='templates')


def _json_error(message, status=400):
    return jsonify(result=False, msg=message), status


def _parse_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _amount_json(sandik, amount):
    return {"value": str(amount), "text": sandik.amount_str(amount)} if amount is not None else None


"""
######################################################################################################################
#################################################  Üye: sohbet  ######################################################
######################################################################################################################
"""


@debt_request_page_bp.route('borc-iste')
@to_be_member_of_sandik_required
def chat_page(sandik_id):
    return render_template("debt_request/chat_page.html",
                           page_info=LayoutPI(title="Borç iste", active_dropdown="member-debt-request"))


def _parse_date(value):
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


@debt_request_page_bp.route('borc-iste/durum')
@to_be_member_of_sandik_required
def member_status_api(sandik_id):
    overview = utils.get_member_overview(g.member)
    sandik = g.sandik
    today = overview.pop("today")
    return jsonify(result=True, **{
        **overview,
        "max_amount": _amount_json(sandik, overview["max_amount"]),
        "overdue_amount": _amount_json(sandik, overview["overdue_amount"]),
        "today": today.isoformat(),
        "max_needed_date": (today + relativedelta(months=utils.MAX_NEEDED_MONTHS)).isoformat(),
    })


@debt_request_page_bp.route('borc-iste/kontrol', methods=["POST"])
@to_be_member_of_sandik_required
def member_check_api(sandik_id):
    """Tutar kurallara uygun mu? Uygunsa yapılabilecek en fazla taksit sayısı da döner."""
    data = request.get_json(silent=True) or {}
    amount = money.parse_amount(data.get("amount"))
    problems, info = utils.check_request(g.member, amount=amount)
    return jsonify(result=not problems, problems=problems,
                   amount=_amount_json(g.sandik, amount) if amount is not None else None,
                   max_installments=info["max_installments"])


@debt_request_page_bp.route('borc-iste/tahmin', methods=["POST"])
@to_be_member_of_sandik_required
def member_preview_api(sandik_id):
    """Göndermeden önce: talep edenler arasında kaçıncı olur, para istenen tarihte birikir mi?"""
    data = request.get_json(silent=True) or {}
    amount = money.parse_amount(data.get("amount"))
    needed_date = _parse_date(data.get("needed_date"))
    problems, _ = utils.check_request(g.member, amount=amount)
    date_problem = utils.check_needed_date(needed_date)
    if date_problem:
        problems.append(date_problem)
    if problems:
        return jsonify(result=False, problems=problems)
    return jsonify(result=True, needed_date=utils.date_text(needed_date),
                   preview=utils.preview_for_member(g.member, amount=amount, needed_date=needed_date))


@debt_request_page_bp.route('borc-iste/gonder', methods=["POST"])
@to_be_member_of_sandik_required
def member_create_api(sandik_id):
    data = request.get_json(silent=True) or {}
    amount = money.parse_amount(data.get("amount"))
    try:
        debt_request = utils.create_request(
            member=g.member, amount=amount, needed_date=_parse_date(data.get("needed_date")),
            number_of_installment=_parse_int(data.get("number_of_installment")),
            note=str(data.get("note") or "")[:500], created_by=current_user, notify=notify.new_request,
        )
    except DebtRequestException as e:
        rollback_and_reload()
        return _json_error(str(e))
    return jsonify(result=True, request=utils.describe_request_for_member(debt_request))


@debt_request_page_bp.route('borc-iste/<int:request_id>/iptal', methods=["POST"])
@to_be_member_of_sandik_required
def member_cancel_api(sandik_id, request_id):
    debt_request = db.get_debt_request(id=request_id, member_ref=g.member)
    if not debt_request:
        return _json_error("Talep bulunamadı.", 404)
    try:
        utils.cancel_request(debt_request, cancelled_by=current_user)
    except DebtRequestException as e:
        return _json_error(str(e))
    return jsonify(result=True)


"""
######################################################################################################################
###########################################  Yönetici: talepler  #####################################################
######################################################################################################################
"""


@debt_request_page_bp.route('borc-talepleri')
@sandik_authorization_required("read")
def debt_requests_page(sandik_id):
    g.settings = g.sandik.get_debt_request_settings()
    g.plan = utils.build_plan(g.sandik)
    g.history = db.get_requests_of_sandik(g.sandik).filter(
        lambda r: r.status != DebtRequest.STATUS.WAITING).order_by(lambda r: desc(r.resolved_time))[:30]
    g.can_write = current_user.has_permission(sandik=g.sandik, permission="write")
    g.can_admin = current_user.has_permission(sandik=g.sandik, permission="admin")
    g.ITEM_STATE = utils.ITEM_STATE
    return render_template("debt_request/debt_requests_page.html",
                           page_info=LayoutPI(title="Borç talepleri", active_dropdown="management-debt-requests"))


def _get_request_of_sandik_or_404(request_id):
    debt_request = db.get_debt_request(id=request_id)
    if not debt_request or debt_request.sandik_ref != g.sandik:
        abort(404, "Talep bulunamadı")
    return debt_request


@debt_request_page_bp.route('borc-talepleri/<int:request_id>/ver', methods=["POST"])
@sandik_authorization_required("write")
def approve_page(sandik_id, request_id):
    debt_request = _get_request_of_sandik_or_404(request_id)
    name = debt_request.member_ref.web_user_ref.name_surname
    amount_str = g.sandik.amount_str(debt_request.amount)
    try:
        utils.approve_request(debt_request, approved_by=current_user, notify=notify.resolved)
        flash(f"{name} için {amount_str} borç sandığa işlendi.", "success")
    except Sandikv2Exception as e:  # talep beklemede değil, limit/kasa/taksit kuralı aşıldı vb.
        rollback_and_reload()
        flash(str(e), "danger")
    return redirect(url_for("debt_request_page_bp.debt_requests_page", sandik_id=sandik_id))


@debt_request_page_bp.route('borc-talepleri/<int:request_id>/reddet', methods=["POST"])
@sandik_authorization_required("write")
def reject_page(sandik_id, request_id):
    debt_request = _get_request_of_sandik_or_404(request_id)
    try:
        utils.reject_request(debt_request, rejected_by=current_user,
                             reason=(request.form.get("reason") or "").strip(), notify=notify.resolved)
        flash("Talep reddedildi.", "info")
    except DebtRequestException as e:
        rollback_and_reload()
        flash(str(e), "danger")
    return redirect(url_for("debt_request_page_bp.debt_requests_page", sandik_id=sandik_id))


@debt_request_page_bp.route('borc-talepleri/ayarlar', methods=["POST"])
@sandik_authorization_required("admin")
def settings_page(sandik_id):
    wait_months = _parse_int(request.form.get("wait_months"))
    if wait_months is None or wait_months < 0:
        flash("Bekleme süresi sıfır veya pozitif bir sayı olmalıdır.", "danger")
    else:
        db.update_settings(g.sandik, updated_by=current_user, is_enabled=request.form.get("is_enabled") == "on",
                           wait_months=wait_months)
        flash("Borç talebi ayarları kaydedildi.", "success")
    return redirect(url_for("debt_request_page_bp.debt_requests_page", sandik_id=sandik_id))
