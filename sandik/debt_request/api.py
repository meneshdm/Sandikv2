"""Borç talebi JSON uçları (`/api/sandik/<id>/borc-talebi/...`): üyenin "Borç iste" ekranı (sohbet ve form
görünümü) bunları çağırır.

İstek `forms.DebtRequestForm` ile okunur (alanlar elle okunmaz), kurallara uygunluğu `utils.check_request` söyler;
iki görünümün doğrulaması böylece tektir. CSRF uygulama genelindeki `CSRFProtect` ile `X-CSRFToken` başlığından
denetlenir; formun kendi `csrf_token` alanı JSON'da olmadığı için burada kapatılır (`meta={"csrf": False}`).
Yönetici işlemleri (ver/reddet) form gönderen sayfalardır, `page.py`dedir.
"""
from dateutil.relativedelta import relativedelta
from flask import Blueprint, g, jsonify
from flask_login import current_user

from sandik.debt_request import notify, utils
from sandik.debt_request.exceptions import DebtRequestException
from sandik.debt_request.forms import DebtRequestForm
from sandik.debt_request.requirement import debt_request_enabled_required, debt_request_required
from sandik.sandik.requirement import to_be_member_of_sandik_required
from sandik.utils import rollback_and_reload

debt_request_api_bp = Blueprint('debt_request_api_bp', __name__)


def _json_error(message, status=400):
    return jsonify(result=False, msg=message), status


def _amount_json(sandik, amount):
    return {"value": str(amount), "text": sandik.amount_str(amount)} if amount is not None else None


def _request_form():
    return DebtRequestForm(meta={"csrf": False})


@debt_request_api_bp.route('borc-talebi/durum')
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


@debt_request_api_bp.route('borc-talebi/kontrol', methods=["POST"])
@to_be_member_of_sandik_required
@debt_request_enabled_required
def member_check_api(sandik_id):
    """Tutar kurallara uygun mu? Okunan tutar ("5.000 ₺") ve yapılabilecek en fazla taksit sayısı da döner."""
    form = _request_form()
    problems = form.validate_fields("amount")
    info = {"max_installments": None}
    if not problems:
        problems, info = utils.check_request(g.member, amount=form.amount.data)
    return jsonify(result=not problems, problems=problems, amount=_amount_json(g.sandik, form.amount.data),
                   max_installments=info["max_installments"])


@debt_request_api_bp.route('borc-talebi/tahmin', methods=["POST"])
@to_be_member_of_sandik_required
@debt_request_enabled_required
def member_preview_api(sandik_id):
    """Göndermeden önce: talep edenler arasında kaçıncı olur, para istenen tarihte birikir mi?"""
    form = _request_form()
    problems = form.validate_fields("amount", "needed_date")
    info = {"max_installments": None}
    if not problems:
        problems, info = utils.check_request(g.member, amount=form.amount.data)
        date_problem = utils.check_needed_date(form.needed_date.data)
        if date_problem:
            problems.append(date_problem)
    response = {"amount": _amount_json(g.sandik, form.amount.data), "max_installments": info["max_installments"]}
    if problems:
        return jsonify(result=False, problems=problems, **response)
    return jsonify(result=True, needed_date=utils.date_text(form.needed_date.data), **response,
                   preview=utils.preview_for_member(g.member, amount=form.amount.data,
                                                    needed_date=form.needed_date.data))


@debt_request_api_bp.route('borc-talebi/gonder', methods=["POST"])
@to_be_member_of_sandik_required
@debt_request_enabled_required
def member_create_api(sandik_id):
    form = _request_form()
    if not form.validate():
        return _json_error(" ".join(e if e.endswith(".") else e + "." for e in form.get_all_errors()))
    try:
        debt_request = utils.create_request(
            member=g.member, amount=form.amount.data, needed_date=form.needed_date.data,
            number_of_installment=form.number_of_installment.data, note=(form.note.data or "").strip(),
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
