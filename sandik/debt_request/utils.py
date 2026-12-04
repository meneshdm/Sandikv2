"""Borç talebi iş mantığı: kurallara uygunluk, bekleme sırası, yöneticiye öneri ve kasa tahmini.

Sıra mantığı (kullanıcıyla konuşularak belirlendi, 2026-12):

* Talep geldiği anda değerlendirilir; "ayın şu günleri talep toplanır" diye bir pencere yoktur.
* Borç türü (planlı/acil) yoktur; bütün talepler aynı sıraya girer.
* Resmi borç sırası (`sandik/utils.py -> get_borrowing_priority`) **yalnızca talep edenler arasında** önceliği
  belirler. Talep etmeyen üye hesaba katılmaz ve yeri değişmez (kurallar: "Sırası gelen üye borç almak
  istemiyorsa bir sonraki kişi alabilir; sırası geldiği halde almayanın sırası değişmez").
* Talepler sırayla karşılanır: sıradakine kasa yetmiyorsa **arkasındakiler onu geçemez** (geçebilseydi büyük
  tutarlı talep hiç karşılanmazdı).
* Kasa yetiyorsa bile borç sandığa yönetici onaylayınca işlenir; bu modül yalnızca öneri üretir.

Kasa tahmini (`cash_forecast`): bugünkü kasa + önümüzdeki aylarda **vadesi gelecek** aidat ve taksitler (herkes
zamanında öderse). Vadesi geçmiş ödenmemiş borçlar, onaylanacak yeni borçların taksitleri ve hisse değişiklikleri
hesaba katılmaz; ay bazındadır. Sıradaki her talep için "kasada şimdi var" ya da "kasada tahminen hangi ay
birikir" bulunur ve üyenin istediği tarihle karşılaştırılır.
"""
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Optional

from dateutil.relativedelta import relativedelta
from pony.orm import select

from sandik.debt_request import db
from sandik.debt_request.exceptions import DebtRequestIsNotWaiting, InvalidDebtRequest
from sandik.sandik.exceptions import NoValidRuleFound
from sandik.transaction import utils as transaction_utils
from sandik.utils import period as period_utils, sandik_preferences
from sandik.utils.db_models import Installment, MoneyTransaction

FORECAST_MONTHS = 36  # tahmin ufku
MAX_NEEDED_MONTHS = 24  # "ne zamana lazım" en fazla bu kadar ileri olabilir


class ITEM_STATE:
    READY = "ready"  # kasa yetiyor, yönetici verebilir
    WAITING_CASH = "waiting_cash"  # kasa yetmiyor / önündeki talep bekliyor
    OVER_LIMIT = "over_limit"  # talep edildikten sonra üyenin limiti düştü, yönetici bakmalı

    strings = {READY: "Verilebilir", WAITING_CASH: "Para bekliyor", OVER_LIMIT: "Limit aşıldı"}


def member_limit(member):
    """Kurallara göre üyenin bugün isteyebileceği en yüksek tutar (kasadan bağımsız)."""
    return member.max_amount_can_borrow(dont_care_sandik_status=True)


def max_installments_for(sandik, amount):
    return sandik_preferences.max_number_of_installment(sandik=sandik, amount=amount)


def date_text(value: date) -> str:
    return value.strftime("%d.%m.%Y")


"""
######################################################################################################################
###############################################  Üye: kontrol  #######################################################
######################################################################################################################
"""


def get_member_overview(member, today=None):
    """Ekranın açılışında üyeye gösterilecek durum: ne kadar isteyebilir, bekleyen talepleri neler?

    Bir üyenin birden çok bekleyen talebi olabilir (Muhammed istedi, PR #77). Kuralların verdiği limit bütün
    bekleyen talepler için ortaktır: yeni talepte isteyebileceği tutar `max_amount - pending_total`dır.
    "Yeni üye ilk N ay borç alamaz" ayrı bir ayar değildir, borç limiti kuralıdır (`{uyelik_ay}<3` -> `0`).
    """
    today = today or date.today()
    sandik = member.sandik_ref
    overview = {
        "enabled": sandik.is_debt_request_enabled,
        "member_name": member.web_user_ref.name if member.web_user_ref else "",
        "currency_symbol": sandik.currency_symbol(),
        "max_amount": None,  # kuralların verdiği limit
        "pending_total": Decimal(0),  # bekleyen taleplerin toplamı
        "available_amount": None,  # yeni talepte istenebilecek en fazla tutar
        "block_reason": None,
        "overdue_amount": transaction_utils.sum_of_unpaid_and_due_payments(whose=member),
        "waiting_requests": [],
        "today": today,
    }
    if not overview["enabled"]:
        return overview

    waiting = list(db.get_waiting_requests_of_member(member))
    plan = build_plan(sandik) if waiting else None
    overview["waiting_requests"] = [describe_request_for_member(r, plan=plan) for r in waiting]
    overview["pending_total"] = sum((r.amount for r in waiting), Decimal(0))

    try:
        overview["max_amount"] = member_limit(member)
    except NoValidRuleFound:
        overview["block_reason"] = "Sandığın borç limiti kuralı tanımlı değil; yöneticiye yazınız."
        return overview

    overview["available_amount"] = max(overview["max_amount"] - overview["pending_total"], Decimal(0))
    if overview["max_amount"] <= 0:
        overview["block_reason"] = "Sandık kurallarına göre şu an borç alabileceğiniz tutar yok."
    elif overview["available_amount"] <= 0:
        overview["block_reason"] = ("Bekleyen talepleriniz borç limitinizin tamamını kullanıyor. Yeni bir talep "
                                    "göndermek için önce bunlardan birini iptal edebilirsiniz.")
    return overview


def parse_amount_text(text) -> Optional[Decimal]:
    """Kullanıcının yazdığı tutarı okur; Türkçe yazımı da anlar. Okunamazsa `None`.

    "5.000" -> 5000 (binlik ayraç), "5.000,50" -> 5000.50, "1,5" -> 1.5, "1500.5" -> 1500.5, "5 000 ₺" -> 5000.
    Muhammed fark etti (PR #77): eskiden "5.000" 5 diye okunuyordu. Noktadan sonra **tam üç rakam** geliyorsa
    nokta binlik ayraçtır; tarayıcıdaki sayı alanı ise ondalığı her zaman noktayla ve binliksiz gönderir.
    """
    if text is None:
        return None
    text = str(text).strip().replace(" ", "").replace("\u00a0", "")
    for symbol in ("₺", "$", "€", "TL", "tl", "gr"):
        text = text.replace(symbol, "")
    if not text or not all(ch.isdigit() or ch in ".," for ch in text):
        return None
    if "," in text:  # virgül varsa ondalıktır, noktalar binlik ayraç
        if text.count(",") > 1:
            return None
        text = text.replace(".", "").replace(",", ".")
    elif text.count(".") > 1 or (text.count(".") == 1 and len(text.split(".")[1]) == 3):
        text = text.replace(".", "")
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def check_needed_date(needed_date, today=None):
    today = today or date.today()
    if needed_date is None:
        return "Borcun ne zamana lazım olduğunu seçiniz."
    if needed_date < today:
        return "Geçmiş bir tarih seçilemez."
    if needed_date > today + relativedelta(months=MAX_NEEDED_MONTHS):
        return f"En fazla {MAX_NEEDED_MONTHS} ay sonrası için talep gönderilebilir."
    return None


def check_request(member, amount: Decimal, needed_date: date = None, number_of_installment=None, today=None):
    """Talep kurallara uygun mu? `(problems, info)` döner; `problems` boşsa talep gönderilebilir.

    Kasada para olup olmaması burada sorun sayılmaz: para yoksa talep bekleme listesine girer.
    `needed_date` verilmezse tarih kontrol edilmez (sohbette tutar tarihten önce sorulur).
    """
    sandik = member.sandik_ref
    overview = get_member_overview(member, today=today)
    info = {"max_amount": overview["available_amount"], "max_installments": None}

    if not overview["enabled"]:
        return ["Bu sandıkta borç talebi özelliği açık değil."], info
    if overview["block_reason"]:
        return [overview["block_reason"]], info
    if amount is None or not amount.is_finite() or amount <= 0:
        return ["Tutar sıfırdan büyük bir sayı olmalı."], info
    if amount % sandik.unit() != 0:
        return [f"Tutar {sandik.amount_str(sandik.unit())} ve katları olmalı."], info

    problems = []
    if amount > overview["available_amount"]:
        if overview["pending_total"] > 0:
            problems.append(f"Bekleyen talepleriniz ({sandik.amount_str(overview['pending_total'])}) düşüldükten "
                            f"sonra en fazla {sandik.amount_str(overview['available_amount'])} isteyebilirsiniz.")
        else:
            problems.append(f"Kurallara göre şu an en fazla {sandik.amount_str(overview['max_amount'])} "
                            f"isteyebilirsiniz.")
    if needed_date is not None or number_of_installment is not None:
        date_problem = check_needed_date(needed_date, today=today)
        if date_problem:
            problems.append(date_problem)

    try:
        info["max_installments"] = max_installments_for(sandik, amount)
    except NoValidRuleFound:
        problems.append("Bu tutar için taksit kuralı tanımlı değil; yöneticiye yazınız.")
    else:
        if number_of_installment is not None:
            if number_of_installment < 1:
                problems.append("Taksit sayısı en az 1 olmalı.")
            elif number_of_installment > info["max_installments"]:
                problems.append(f"{sandik.amount_str(amount)} için en fazla {info['max_installments']} taksit "
                                f"yapılabilir.")
    return problems, info


def create_request(member, amount, needed_date, number_of_installment, created_by, note="", today=None,
                   notify=None):
    problems, _ = check_request(member=member, amount=amount, needed_date=needed_date,
                                number_of_installment=number_of_installment, today=today)
    if problems:
        raise InvalidDebtRequest(" ".join(problems))
    request = db.create_debt_request(member=member, amount=amount, number_of_installment=number_of_installment,
                                     needed_date=needed_date, created_by=created_by, note=note)
    if notify:
        notify(request)
    return request


"""
######################################################################################################################
#############################################  Kasa tahmini  #########################################################
######################################################################################################################
"""


def forecast_periods(months=FORECAST_MONTHS):
    current = period_utils.current_period()
    return [period_utils.get_period_by_difference(current, i) for i in range(months)]


def monthly_inflows(sandik, periods):
    """Her ay sandığa girmesi beklenen para: o ay vadesi gelen ödenmemiş taksitler + aidatlar.

    Bu ayın aidatı ya da taksidi kısmen ödendiyse yalnızca kalanı sayılır. Henüz oluşturulmamış gelecek ay
    aidatları, aktif üyelerin aktif hisseleri için üyenin aylık aidat tutarıyla tahmin edilir.
    """
    first = periods[0]
    inflow = {p: Decimal(0) for p in periods}

    installments = select(i for i in Installment
                          if i.debt_ref.share_ref.member_ref.sandik_ref == sandik and not i.is_fully_paid
                          and i.term >= first)
    for installment in installments:
        if installment.term in inflow:
            inflow[installment.term] += installment.amount - installment.get_paid_amount()

    for member in sandik.get_active_members():
        for share in member.get_active_shares():
            opening = period_utils.date_to_period(share.date_of_opening)
            existing = {c.term: c for c in share.contributions_set if c.term >= first}
            for p in periods:
                if p < opening:
                    continue
                contribution = existing.get(p)
                if contribution is None:
                    inflow[p] += member.contribution_amount
                elif not contribution.is_fully_paid:
                    inflow[p] += contribution.amount - contribution.get_paid_amount()
    return inflow


def cash_forecast(sandik, months=FORECAST_MONTHS):
    """`[(dönem, o ayın sonunda tahmini kasa), ...]` — bugünkü kasa + o aya kadar beklenen girişler."""
    periods = forecast_periods(months)
    inflow = monthly_inflows(sandik, periods)
    running = sandik.get_final_status()
    result = []
    for p in periods:
        running += inflow[p]
        result.append((p, running))
    return result


def _estimate(need: Decimal, cash: Decimal, forecast, needed_date: date):
    """Kasada `need` kadar para ne zaman olur? İstenen tarihe yetişir mi?"""
    needed_period = period_utils.date_to_period(needed_date)
    if need <= cash:
        return {"kind": "now", "period": None, "text": "Kasada şu an var", "on_time": True}
    for p, amount in forecast:
        if amount >= need:
            text = ("Tahminen bu ay içinde birikir" if p == forecast[0][0]
                    else f"Tahminen {period_utils.period_to_tr_text(p)} içinde birikir")
            return {"kind": "period", "period": p, "text": text, "on_time": p <= needed_period,
                    "period_text": period_utils.period_to_tr_text(p)}
    return {"kind": "beyond", "period": None, "on_time": False,
            "text": f"{len(forecast) // 12} yıl içinde birikmiyor"}


"""
######################################################################################################################
###############################################  Sıra ve öneri  ######################################################
######################################################################################################################
"""


@dataclass
class HypotheticalRequest:
    """Üye talebi göndermeden önce "gönderirsem nerede olurum" hesabı için; veritabanına yazılmaz."""
    member_ref: object
    amount: Decimal
    needed_date: date
    number_of_installment: int = 1
    creation_time: datetime = field(default_factory=datetime.now)
    id: int = 10 ** 12
    is_hypothetical: bool = True


def borrowing_priority(sandik):
    """`(üye id -> resmi borç sırasındaki en öndeki hissesinin yeri (1'den), sıradaki hisse sayısı)`."""
    from sandik.sandik.utils import get_borrowing_priority
    shares = list(get_borrowing_priority(sandik=sandik))
    positions = {}
    for index, share in enumerate(shares, start=1):
        positions.setdefault(share.member_ref.id, index)
    return positions, len(shares)


def build_plan(sandik, hypothetical: Optional[HypotheticalRequest] = None):
    """Bekleyen talepler sırasıyla; kasaya göre durum, resmi sıra ve tahmin.

    Dönen `items` karşılanma sırasına dizilidir; her biri `request`, `state`, `queue_number` (1'den),
    `priority_number` (resmi borç sırasındaki yeri), `ahead_amount` (önündeki taleplerin toplamı) ve `estimate`
    taşır. `hypothetical` verilirse o talep de sıraya konur (üyeye göndermeden önce gösterilen hesap).
    """
    requests = list(db.get_waiting_requests_of_sandik(sandik))
    if hypothetical is not None:
        requests.append(hypothetical)
    positions, priority_total = borrowing_priority(sandik)
    never = float("inf")
    requests.sort(key=lambda r: (positions.get(r.member_ref.id, never), r.creation_time, r.id))

    cash = sandik.get_final_status()
    forecast = cash_forecast(sandik) if requests else []
    remaining = cash
    blocked = False
    need = Decimal(0)
    reserved = {}  # üye id -> sırada öndeki kendi taleplerinin toplamı (limit hepsi için ortaktır)
    limits = {}
    items = []

    for number, request in enumerate(requests, start=1):
        member = request.member_ref
        item = {
            "request": request,
            "queue_number": number,
            "priority_number": positions.get(member.id),
            "priority_total": priority_total,
            "ahead_amount": need,
            "estimate": None,
        }
        if member.id not in limits:
            try:
                limits[member.id] = member_limit(member)
            except NoValidRuleFound:
                limits[member.id] = Decimal(0)
        limit = limits[member.id] - reserved.get(member.id, Decimal(0))

        if request.amount > limit:
            item["state"] = ITEM_STATE.OVER_LIMIT
            item["limit"] = max(limit, Decimal(0))
            items.append(item)
            continue
        reserved[member.id] = reserved.get(member.id, Decimal(0)) + request.amount

        available = remaining
        if sandik.is_type_with_trust_relationship():
            available = min(available, member.max_borrow_amount_from_accepted_trust_links())
        if not blocked and request.amount <= available:
            item["state"] = ITEM_STATE.READY
            remaining -= request.amount
        else:
            item["state"] = ITEM_STATE.WAITING_CASH
            blocked = True
        need += request.amount
        item["estimate"] = _estimate(need, cash, forecast, request.needed_date)
        items.append(item)

    real_items = [i for i in items if not getattr(i["request"], "is_hypothetical", False)]
    return {"cash": cash, "remaining": remaining, "items": items, "priority_total": priority_total,
            "ready": [i for i in real_items if i["state"] == ITEM_STATE.READY],
            "waiting": [i for i in real_items if i["state"] != ITEM_STATE.READY]}


def _member_view_of_item(sandik, item, waiting_count):
    data = {
        "state": item["state"],
        "queue_number": item["queue_number"],
        "waiting_count": waiting_count,
        "ahead_count": item["queue_number"] - 1,
        "ahead_amount": sandik.amount_str(item["ahead_amount"]),
        "priority_number": item["priority_number"],
        "priority_total": item["priority_total"],
    }
    estimate = item.get("estimate")
    if estimate:
        data["estimate"] = {"kind": estimate["kind"], "text": estimate["text"], "on_time": estimate["on_time"],
                            "period_text": estimate.get("period_text")}
    return data


def preview_for_member(member, amount, needed_date):
    """Talep göndermeden önce: sıraya girersem kaçıncı olurum, para ne zaman birikir?"""
    sandik = member.sandik_ref
    hypothetical = HypotheticalRequest(member_ref=member, amount=amount, needed_date=needed_date)
    plan = build_plan(sandik, hypothetical=hypothetical)
    item = next(i for i in plan["items"] if i["request"] is hypothetical)
    return _member_view_of_item(sandik, item, len(plan["items"]))


def describe_request_for_member(request, plan=None):
    """Üyeye gösterilecek talep durumu. Başka üyelerin adı ve kasadaki tutar gösterilmez."""
    sandik = request.sandik_ref
    data = {
        "id": request.id,
        "amount": sandik.amount_str(request.amount),
        "number_of_installment": request.number_of_installment,
        "needed_date": date_text(request.needed_date),
        "status": request.status_str(),
        "creation_time": request.creation_time.strftime("%d.%m.%Y %H:%M"),
        "is_waiting": request.is_waiting(),
        "resolution_note": request.resolution_note,
    }
    if request.is_waiting():
        plan = plan or build_plan(sandik)
        item = next((i for i in plan["items"] if i["request"] == request), None)
        if item:
            data.update(_member_view_of_item(sandik, item, len(plan["items"])))
    return data


"""
######################################################################################################################
###############################################  Yönetici işlemleri  #################################################
######################################################################################################################
"""


def _ensure_waiting(request):
    if not request.is_waiting():
        raise DebtRequestIsNotWaiting(f"Bu talep artık beklemede değil ({request.status_str()}).")


def approve_request(request, approved_by, mt_date=None, notify=None):
    """Borcu verir: para çıkışını ve borç(lar)ı sandığa işler, talebi o işleme bağlar.

    Doğrulama, yöneticinin elle para çıkışı girdiği sayfadakiyle aynıdır (limit + kasa + taksit kuralı).
    """
    _ensure_waiting(request)
    member = request.member_ref
    mt_date = mt_date or date.today()
    transaction_utils.validate_money_transaction_for_expense(
        mt_type=MoneyTransaction.TYPE.EXPENSE, use_untreated_amount=False, whose=member, amount=request.amount,
        number_of_installment=request.number_of_installment,
    )
    money_transaction = transaction_utils.add_money_transaction(
        member=member, created_by=approved_by, use_untreated_amount=False, pay_future_payments=False,
        creation_type=MoneyTransaction.CREATION_TYPE.BY_MANUEL, number_of_installment=request.number_of_installment,
        type=MoneyTransaction.TYPE.EXPENSE, amount=request.amount, date=mt_date,
        detail=f"Borç talebi #{request.id}",
    )
    db.mark_approved(request, approved_by=approved_by, money_transaction=money_transaction)
    if notify:
        notify(request)
    return money_transaction


def reject_request(request, rejected_by, reason="", notify=None):
    _ensure_waiting(request)
    db.mark_rejected(request, rejected_by=rejected_by, reason=reason)
    if notify:
        notify(request)
    return request


def cancel_request(request, cancelled_by):
    _ensure_waiting(request)
    return db.mark_cancelled(request, cancelled_by=cancelled_by)
