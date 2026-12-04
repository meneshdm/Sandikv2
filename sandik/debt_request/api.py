"""Borç talebi JSON uçları (`/api/sandik/<id>/borc-talebi/...`): üyenin "Borç iste" ekranı bunları çağırır.

Kararların hepsi sunucuda verilir (`utils.py`); ekran yalnızca soruları sorar ve cevabı gösterir. Yönetici
işlemleri (ver/reddet/ayarlar) form gönderen sayfalardır, `page.py`dedir.
"""
from datetime import date

from dateutil.relativedelta import relativedelta
from flask import Blueprint, g, jsonify, request
from flask_login import current_user

from sandik.debt_request import notify, utils
from sandik.debt_request.exceptions import DebtRequestException
from sandik.debt_request.requirement import debt_request_enabled_required, debt_request_required
from sandik.sandik.requirement import to_be_member_of_sandik_required
from sandik.utils import rollback_and_reload

debt_request_api_bp = Blueprint('debt_request_api_bp', __name__)


def _json_error(message, status=400):
    return jsonify(result=False, msg=message), status


def _parse_int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _parse_date(value):
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _amount_json(sandik, amount):
    return {"value": str(amount), "text": sandik.amount_str(amount)} if amount is not None else None


def _body():
    return request.get_json(silent=True) or {}


@debt_request_api_bp.route('borc-talebi/durum')
@to_be_member_of_sandik_required
def member_status_api(sandik_id):
    overview = utils.get_member_overview(g.member)
    sandik = g.sandik
    today = overview.pop("today")
    return jsonify(result=True, **{
        **overview,
        "max_amount": _amount_json(sandik, overview["max_amount"]),
        "pending_total": _amount_json(sandik, overview["pending_total"]),
        "available_amount": _amount_json(sandik, overview["available_amount"]),
        "overdue_amount": _amount_json(sandik, overview["overdue_amount"]),
        "today": today.isoformat(),
        "max_needed_date": (today + relativedelta(months=utils.MAX_NEEDED_MONTHS)).isoformat(),
    })


@debt_request_api_bp.route('borc-talebi/kontrol', methods=["POST"])
@to_be_member_of_sandik_required
@debt_request_enabled_required
def member_check_api(sandik_id):
    """Tutar kurallara uygun mu? Uygunsa yapılabilecek en fazla taksit sayısı da döner."""
    amount = utils.parse_amount_text(_body().get("amount"))
    if amount is None:
        return jsonify(result=False, problems=["Tutar yalnızca rakamlardan oluşmalı (ör. 5.000 ya da 5000)."],
                       amount=None, max_installments=None)
    problems, info = utils.check_request(g.member, amount=amount)
    return jsonify(result=not problems, problems=problems, amount=_amount_json(g.sandik, amount),
                   max_installments=info["max_installments"])


@debt_request_api_bp.route('borc-talebi/tahmin', methods=["POST"])
@to_be_member_of_sandik_required
@debt_request_enabled_required
def member_preview_api(sandik_id):
    """Göndermeden önce: talep edenler arasında kaçıncı olur, para istenen tarihte birikir mi?"""
    data = _body()
    amount = utils.parse_amount_text(data.get("amount"))
    needed_date = _parse_date(data.get("needed_date"))
    if amount is None:
        return jsonify(result=False, problems=["Tutar yalnızca rakamlardan oluşmalı (ör. 5.000 ya da 5000)."])
    problems, info = utils.check_request(g.member, amount=amount)
    date_problem = utils.check_needed_date(needed_date)
    if date_problem:
        problems.append(date_problem)
    if problems:
        return jsonify(result=False, problems=problems, max_installments=info["max_installments"])
    return jsonify(result=True, needed_date=utils.date_text(needed_date), amount=_amount_json(g.sandik, amount),
                   max_installments=info["max_installments"],
                   preview=utils.preview_for_member(g.member, amount=amount, needed_date=needed_date))


@debt_request_api_bp.route('borc-talebi/gonder', methods=["POST"])
@to_be_member_of_sandik_required
@debt_request_enabled_required
def member_create_api(sandik_id):
    data = _body()
    amount = utils.parse_amount_text(data.get("amount"))
    number_of_installment = _parse_int(data.get("number_of_installment"))
    if amount is None:
        return _json_error("Tutar yalnızca rakamlardan oluşmalı (ör. 5.000 ya da 5000).")
    if number_of_installment is None:
        return _json_error("Taksit sayısı bir tam sayı olmalı.")
    try:
        debt_request = utils.create_request(
            member=g.member, amount=amount, needed_date=_parse_date(data.get("needed_date")),
            number_of_installment=number_of_installment, note=str(data.get("note") or "")[:300],
            created_by=current_user, notify=notify.new_request,
        )
    except DebtRequestException as e:
        rollback_and_reload()
        return _json_error(str(e))
    return jsonify(result=True, request=utils.describe_request_for_member(debt_request))


@debt_request_api_bp.route('borc-talebi/<int:request_id>/iptal', methods=["POST"])
@to_be_member_of_sandik_required
@debt_request_required(of_member=True)
def member_cancel_api(sandik_id, request_id):
    try:
        utils.cancel_request(g.debt_request, cancelled_by=current_user)
    except DebtRequestException as e:
        return _json_error(str(e))
    return jsonify(result=True)
