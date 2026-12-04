"""Borç talebi tablolarına yazan tek katman; her yazma bir `Log` satırı da oluşturur."""
from datetime import datetime

from pony.orm import flush, select

from sandik.utils.db_models import DebtRequest, Log


def _log(web_user, type, request=None, sandik=None, detail=""):
    member = request.member_ref if request else None
    return Log(web_user_ref=web_user, type=type, logged_member_ref=member,
               logged_sandik_ref=sandik or (member.sandik_ref if member else None),
               detail=detail[:1000])


def get_debt_request(**kwargs) -> DebtRequest:
    return DebtRequest.get(**kwargs)


def get_waiting_requests_of_sandik(sandik):
    return select(r for r in DebtRequest
                  if r.member_ref.sandik_ref == sandik and r.status == DebtRequest.STATUS.WAITING)


def get_requests_of_sandik(sandik):
    return select(r for r in DebtRequest if r.member_ref.sandik_ref == sandik)


def get_waiting_requests_of_member(member):
    """Üyenin bekleyen talepleri, gönderilme sırasıyla (bir üyenin birden çok bekleyen talebi olabilir)."""
    return select(r for r in DebtRequest
                  if r.member_ref == member and r.status == DebtRequest.STATUS.WAITING).order_by(
        lambda r: (r.creation_time, r.id))


def create_debt_request(member, amount, number_of_installment, needed_date, created_by, note="") -> DebtRequest:
    request = DebtRequest(member_ref=member, amount=amount, number_of_installment=number_of_installment,
                          needed_date=needed_date, status=DebtRequest.STATUS.WAITING, note=note or "",
                          created_by_ref=created_by)
    flush()  # id log metnine girsin
    _log(created_by, Log.TYPE.DEBT_REQUEST.CREATE, request=request,
         detail=f"Borç talebi #{request.id}: {amount}, {number_of_installment} taksit, "
                f"{needed_date:%d.%m.%Y} tarihine")
    return request


def _resolve(request, status, resolved_by, log_type, resolution_note="", money_transaction=None):
    request.status = status
    request.resolved_time = datetime.now()
    request.resolved_by_ref = resolved_by
    request.resolution_note = (resolution_note or "")[:500]
    if money_transaction is not None:
        request.money_transaction_ref = money_transaction
    _log(resolved_by, log_type, request=request,
         detail=f"Borç talebi #{request.id} -> {DebtRequest.STATUS.strings.get(status)}"
                + (f": {resolution_note}" if resolution_note else ""))
    return request


def mark_approved(request, approved_by, money_transaction):
    return _resolve(request, DebtRequest.STATUS.APPROVED, approved_by, Log.TYPE.DEBT_REQUEST.APPROVE,
                    money_transaction=money_transaction)


def mark_rejected(request, rejected_by, reason=""):
    return _resolve(request, DebtRequest.STATUS.REJECTED, rejected_by, Log.TYPE.DEBT_REQUEST.REJECT,
                    resolution_note=reason)


def mark_cancelled(request, cancelled_by):
    return _resolve(request, DebtRequest.STATUS.CANCELLED, cancelled_by, Log.TYPE.DEBT_REQUEST.CANCEL)


def reopen_requests_of_deleted_transaction(money_transaction, reopened_by):
    """Onaylı talebin para işlemi silinince (borç geri alındı) talep yeniden beklemeye döner."""
    for request in list(money_transaction.debt_requests_set):
        request.status = DebtRequest.STATUS.WAITING
        request.money_transaction_ref = None
        request.resolved_time = None
        request.resolved_by_ref = None
        _log(reopened_by, Log.TYPE.DEBT_REQUEST.REOPEN, request=request,
             detail=f"Borç talebi #{request.id}: #{money_transaction.id} numaralı para işlemi silindi, "
                    f"talep yeniden beklemede")


def set_debt_request_enabled(sandik, updated_by, is_enabled: bool):
    """Sandıkta borç talebi özelliğini açar/kapatır (`Sandik.is_debt_request_enabled`)."""
    if sandik.is_debt_request_enabled != is_enabled:
        _log(updated_by, Log.TYPE.DEBT_REQUEST.UPDATE_SETTINGS, sandik=sandik,
             detail=str({"is_debt_request_enabled": {"old": str(sandik.is_debt_request_enabled),
                                                     "new": str(is_enabled)}}))
        sandik.is_debt_request_enabled = is_enabled
    return sandik
