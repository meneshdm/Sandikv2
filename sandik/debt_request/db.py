"""Borç talebi tablosuna yazan tek katman; her yazma bir `Log` satırı da oluşturur.

Bekleyen talep: durumu `WAITING` **ve** para işlemine bağlı değil. Verilmiş talep: `money_transaction_ref` dolu
(ayrı bir durum yoktur; para işlemi silinince Pony alanı boşaltır ve talep kendiliğinden yeniden bekler).
"""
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
                  if r.member_ref.sandik_ref == sandik and r.status == DebtRequest.STATUS.WAITING
                  and r.money_transaction_ref is None)


def get_resolved_requests_of_sandik(sandik):
    """Sonuçlanmış talepler: verilmiş, reddedilmiş ya da iptal edilmiş."""
    return select(r for r in DebtRequest
                  if r.member_ref.sandik_ref == sandik
                  and (r.status != DebtRequest.STATUS.WAITING or r.money_transaction_ref is not None))


def get_waiting_requests_of_member(member):
    """Üyenin bekleyen talepleri, gönderilme sırasıyla (bir üyenin birden çok bekleyen talebi olabilir)."""
    return select(r for r in DebtRequest
                  if r.member_ref == member and r.status == DebtRequest.STATUS.WAITING
                  and r.money_transaction_ref is None).order_by(lambda r: (r.creation_time, r.id))


def create_debt_request(member, amount, number_of_installment, needed_date, created_by, note="") -> DebtRequest:
    request = DebtRequest(member_ref=member, amount=amount, number_of_installment=number_of_installment,
                          needed_date=needed_date, status=DebtRequest.STATUS.WAITING, note=note or "",
                          created_by_ref=created_by)
    flush()  # id log metnine girsin
    _log(created_by, Log.TYPE.DEBT_REQUEST.CREATE, request=request,
         detail=f"Borç talebi #{request.id}: {amount}, {number_of_installment} taksit, "
                f"{needed_date:%d.%m.%Y} tarihine")
    return request


def _resolve(request, resolved_by, log_type, detail, status=None, resolution_note="", money_transaction=None):
    if status is not None:
        request.status = status
    request.resolved_time = datetime.now()
    request.resolved_by_ref = resolved_by
    request.resolution_note = (resolution_note or "")[:500]
    if money_transaction is not None:
        request.money_transaction_ref = money_transaction
    _log(resolved_by, log_type, request=request,
         detail=f"Borç talebi #{request.id} -> {detail}" + (f": {resolution_note}" if resolution_note else ""))
    return request


def mark_given(request, given_by, money_transaction):
    return _resolve(request, given_by, Log.TYPE.DEBT_REQUEST.APPROVE, money_transaction=money_transaction,
                    detail=f"verildi, para işlemi #{money_transaction.id}")


def mark_rejected(request, rejected_by, reason=""):
    return _resolve(request, rejected_by, Log.TYPE.DEBT_REQUEST.REJECT, status=DebtRequest.STATUS.REJECTED,
                    resolution_note=reason, detail="reddedildi")


def mark_cancelled(request, cancelled_by):
    return _resolve(request, cancelled_by, Log.TYPE.DEBT_REQUEST.CANCEL, status=DebtRequest.STATUS.CANCELLED,
                    detail="iptal edildi")
