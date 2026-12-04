"""Sandık yedeği: **tek bir sandığın** kayıtları, sandık yöneticisi için Excel (.xlsx) ve SQL (.sql) olarak.

Gecelik site yedeği (ana depodaki `scripts/daily_backup.sh`) bütün veritabanını site yöneticisine gönderir.
Kullanıcı istedi: her sandığın yöneticisinin de yalnızca kendi sandığının yedeği olsun, asıl önemli olan
Excel gibi okunabilir bir yedek, yanında SQL de olabilir.

- **Excel** (`build_xlsx`) insanın okuyacağı yedektir: sayfa sayfa üyeler, para hareketleri, aidatlar, borçlar,
  taksitler, ödeme dağılımı ... Tutarlar sayı hücresidir (biçimi sandığın para birimidir), tarihler tarih
  hücresidir; Excel'de toplanıp süzülebilir.
- **SQL** (`build_sql`) aynı sandığın ham tablolarıdır (SQLite biçiminde `CREATE TABLE` + `INSERT`). Sandıkv2'ye
  geri yüklemek için değil, verinin makinece okunabilen eksiksiz bir kopyası olsun diyedir.

Kimin alabileceği ve e-postası: `sandik/utils/sandik_backup_email.py` (yalnızca sandıkta **yönetici yetkisi**
olanlar). Sayfa: `/sandik/<id>/yedek`.

**Kişisel veri:** üyelerin telefonu, e-postası ve birincil IBAN'ı girer; sandık yöneticisi bunları sitede
"Üye özeti" sayfasında zaten görür. Parola özeti, TC kimlik no, kişisel tercihler ve seyir defteri (Log) girmez.

Veri tek bir `db_session` içinde okunur; sandık başına sabit sayıda sorgu atılır (satır başına sorgu yok).
"""
import io
import json
import re
import sqlite3
from datetime import date, datetime
from decimal import Decimal

from pony.orm import select

from sandik.utils import money
from sandik.utils.db_models import Sandik, Member, Share, MoneyTransaction, SubReceipt, Contribution, Debt, \
    Installment, Retracted, PieceOfDebt, TrustRelationship, SandikRule, SandikAuthorityType, BankAccount, WebUser
from sandik.utils.sorting import turkish_sort_key

XLSX_MIMETYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SQL_MIMETYPE = "application/sql"

TR_ASCII = str.maketrans("çğıöşüÇĞİÖŞÜâîûÂÎÛ", "cgiosuCGIOSUaiuAIU")


def file_name(sandik: Sandik, extension: str, day: date = None):
    """'Aile Sandığı' -> 'sandik-yedegi_aile-sandigi_2026-12-01.xlsx'.

    Ad ASCII'ye çevrilir: bazı e-posta istemcileri türkçe karakterli ek adlarını bozuyor.
    """
    day = day or date.today()
    slug = re.sub(r"[^a-z0-9]+", "-", sandik.name.translate(TR_ASCII).lower()).strip("-") or f"sandik-{sandik.id}"
    return f"sandik-yedegi_{slug[:40]}_{day.isoformat()}.{extension}"


def _name_of(member):
    if member is None:
        return ""
    if member.web_user_ref is None:
        return f"Üye #{member.id}"
    return member.web_user_ref.name_surname


def _payment_status(amount, paid):
    if paid >= amount:
        return "Ödendi"
    if paid > 0:
        return "Kısmen ödendi"
    return "Ödenmedi"


CREATION_TYPE_STRINGS = {
    MoneyTransaction.CREATION_TYPE.BY_MANUEL: "Elle",
    MoneyTransaction.CREATION_TYPE.BY_BANK_TRANSACTION: "Banka hareketinden",
    MoneyTransaction.CREATION_TYPE.BY_AUTO: "Otomatik",
    MoneyTransaction.CREATION_TYPE.BY_SANDIKV1_DATA: "Eski sistemden aktarıldı",
    MoneyTransaction.CREATION_TYPE.BY_CUSTOM_DEBT: "Borç eklemeden",
}

TRUST_STATUS_STRINGS = {
    TrustRelationship.STATUS.WAITING: "Onay bekliyor",
    TrustRelationship.STATUS.REJECTED: "Reddedildi",
    TrustRelationship.STATUS.ACCEPTED: "Kabul edildi",
    TrustRelationship.STATUS.CANCELLED: "İptal edildi",
}

# Sütun türleri: biçimlendirme ve genişlik için.
TEXT, NUMBER, MONEY, DATE, DATETIME = "text", "number", "money", "date", "datetime"


class Sheet:
    def __init__(self, title, columns, rows=None, note=None):
        self.title = title  # Excel'de en fazla 31 karakter
        self.columns = columns  # [(başlık, tür), ...]
        self.rows = rows or []
        self.note = note


# --- Veri -----------------------------------------------------------------------------------------

def collect_sheets(sandik: Sandik, now: datetime = None):
    """Sandığın Excel sayfaları. `db_session` içinde çağrılmalıdır; entity içermeyen `Sheet` listesi döner."""
    from sandik.sandik.utils import get_members_financial_summary

    now = (now or datetime.now()).replace(microsecond=0)
    members = sorted(select(m for m in Member if m.sandik_ref == sandik).prefetch(Member.web_user_ref)[:],
                     key=lambda m: (not m.is_active, turkish_sort_key(_name_of(m)), m.id))
    shares = select(s for s in Share if s.member_ref.sandik_ref == sandik)[:]
    money_transactions = select(mt for mt in MoneyTransaction if mt.member_ref.sandik_ref == sandik) \
        .prefetch(MoneyTransaction.sub_receipts_set)[:]
    contributions = select(c for c in Contribution if c.share_ref.member_ref.sandik_ref == sandik) \
        .prefetch(Contribution.sub_receipts_set)[:]
    debts = select(d for d in Debt if d.share_ref.member_ref.sandik_ref == sandik) \
        .prefetch(Debt.installments_set, Installment.sub_receipts_set)[:]
    installments = select(i for i in Installment if i.debt_ref.share_ref.member_ref.sandik_ref == sandik) \
        .prefetch(Installment.sub_receipts_set)[:]
    sub_receipts = select(sr for sr in SubReceipt if sr.money_transaction_ref.member_ref.sandik_ref == sandik)[:]
    retracteds = select(r for r in Retracted
                        if r.expense_sub_receipt_ref.money_transaction_ref.member_ref.sandik_ref == sandik)[:]
    summary = get_members_financial_summary(sandik)

    # Borç ve iade ile tahsilat arasındaki ilişkinin sütunu karşı tablodadır (`sr.debt_ref` her satırda bir
    # sorgu olurdu); bir kerede sözlüğe alınır.
    debt_of_sub_receipt = {d.sub_receipt_ref.id: d for d in debts}
    retracted_of_sub_receipt = {}
    for r in retracteds:
        retracted_of_sub_receipt[r.expense_sub_receipt_ref.id] = r
        retracted_of_sub_receipt[r.revenue_sub_receipt_ref.id] = r
    share_count = {}
    for s in shares:
        if s.is_active:
            share_count[s.member_ref.id] = share_count.get(s.member_ref.id, 0) + 1

    def share_label(share):
        return f"{_name_of(share.member_ref)} - {share.share_order_of_member}. hisse"

    sheets = []

    # Özet
    active_members = [m for m in members if m.is_active]
    sheets.append(Sheet("Özet", [("Bilgi", TEXT), ("Değer", TEXT)], [
        ("Sandık", sandik.name),
        ("Sandık türü", sandik.type_str()),
        ("Para birimi", sandik.currency_str()),
        ("Açılış tarihi", sandik.date_of_opening),
        ("Yedeğin alındığı an", now),
        ("Aktif üye sayısı", len(active_members)),
        ("Ayrılmış üye sayısı", len(members) - len(active_members)),
        ("Aktif hisse sayısı", sum(share_count.values())),
        ("Para hareketi sayısı", len(money_transactions)),
        ("Sandıktaki para (son durum)", ("money", sandik.get_final_status())),
        ("Üyelerin ödediği aidat (aktif üyeler)", ("money", sandik.sum_of_contributions())),
        ("Verilen borç (toplam)", ("money", sandik.sum_of_debts())),
        ("Ödenen taksit (toplam)", ("money", sandik.sum_of_paid_installments())),
        ("İşleme konmamış para (aktif üyeler)", ("money", sandik.total_of_undistributed_amount())),
    ], note="Sayfalar: Üyeler, Hisseler, Para hareketleri, Aidatlar, Borçlar, Taksitler, Ödeme dağılımı, "
            "Kurallar, Yetkililer, Banka hesapları"
            + (", Güven bağları, Borç payları" if sandik.is_type_with_trust_relationship() else "") + "."))

    # Üyeler
    rows = []
    for m in members:
        wu = m.web_user_ref
        bank = wu.get_primary_bank_account() if wu else None
        s = summary.get(m.id, {})
        rows.append((
            m.id, _name_of(m), (wu.phone_number or "") if wu else "", wu.email_address if wu else "",
            bank.get_iban_string() if bank else "", m.date_of_membership, "Aktif" if m.is_active else "Ayrıldı",
            m.contribution_amount, share_count.get(m.id, 0),
            s.get("sum_of_paid_contributions"), s.get("sum_of_debts"), s.get("sum_of_paid_installments"),
            s.get("sum_of_unpaid_amount_of_debts"), s.get("total_of_undistributed_amount"), m.detail or "",
        ))
    sheets.append(Sheet("Üyeler", [
        ("Üye no", NUMBER), ("Ad soyad", TEXT), ("Telefon", TEXT), ("E-posta", TEXT), ("Birincil IBAN", TEXT),
        ("Üyelik tarihi", DATE), ("Durum", TEXT), ("Aylık aidat", MONEY), ("Aktif hisse", NUMBER),
        ("Ödenen aidat", MONEY), ("Alınan borç", MONEY), ("Ödenen taksit", MONEY), ("Kalan borç", MONEY),
        ("İşleme konmamış para", MONEY), ("Açıklama", TEXT),
    ], rows))

    # Hisseler
    rows = [(s.id, _name_of(s.member_ref), s.share_order_of_member, s.date_of_opening,
             "Aktif" if s.is_active else "Kapatıldı")
            for s in sorted(shares, key=lambda s: (turkish_sort_key(_name_of(s.member_ref)), s.share_order_of_member))]
    sheets.append(Sheet("Hisseler", [("Hisse no", NUMBER), ("Üye", TEXT), ("Kaçıncı hisse", NUMBER),
                                     ("Açılış tarihi", DATE), ("Durum", TEXT)], rows))

    # Para hareketleri
    rows = []
    for mt in sorted(money_transactions, key=lambda mt: (mt.date, mt.id)):
        distributed = mt.amount - mt.get_undistributed_amount_in_memory()
        rows.append((mt.id, mt.date, _name_of(mt.member_ref), MoneyTransaction.TYPE.strings.get(mt.type, ""),
                     mt.amount, distributed, mt.amount - distributed if mt.is_type_revenue() else Decimal(0),
                     mt.detail or "", CREATION_TYPE_STRINGS.get(mt.creation_type, "")))
    sheets.append(Sheet("Para hareketleri", [
        ("İşlem no", NUMBER), ("Tarih", DATE), ("Üye", TEXT), ("Tür", TEXT), ("Tutar", MONEY),
        ("İşlenen", MONEY), ("İşleme konmamış", MONEY), ("Açıklama", TEXT), ("Nasıl girildi", TEXT),
    ], rows))

    # Aidatlar
    rows = []
    for c in sorted(contributions, key=lambda c: (c.term, turkish_sort_key(_name_of(c.share_ref.member_ref)), c.id)):
        paid = c.get_paid_amount_in_memory()
        rows.append((c.id, c.term, _name_of(c.share_ref.member_ref), c.share_ref.share_order_of_member,
                     c.get_amount(), paid, c.get_amount() - paid, _payment_status(c.get_amount(), paid)))
    sheets.append(Sheet("Aidatlar", [
        ("Aidat no", NUMBER), ("Dönem", TEXT), ("Üye", TEXT), ("Hisse", NUMBER), ("Tutar", MONEY),
        ("Ödenen", MONEY), ("Kalan", MONEY), ("Durum", TEXT),
    ], rows))

    # Borçlar
    rows = []
    for d in sorted(debts, key=lambda d: (d.sub_receipt_ref.money_transaction_ref.date, d.id)):
        paid = d.get_paid_amount_in_memory()
        rows.append((d.id, d.sub_receipt_ref.money_transaction_ref.date, _name_of(d.share_ref.member_ref),
                     d.share_ref.share_order_of_member, d.amount, d.number_of_installment, d.starting_term,
                     d.due_term, paid, d.amount - paid, d.sub_receipt_ref.money_transaction_ref.id))
    sheets.append(Sheet("Borçlar", [
        ("Borç no", NUMBER), ("Tarih", DATE), ("Üye", TEXT), ("Hisse", NUMBER), ("Tutar", MONEY),
        ("Taksit sayısı", NUMBER), ("İlk taksit", TEXT), ("Son taksit", TEXT), ("Ödenen", MONEY),
        ("Kalan", MONEY), ("Para çıkışı no", NUMBER),
    ], rows))

    # Taksitler
    rows = []
    for i in sorted(installments, key=lambda i: (i.debt_ref.id, i.term, i.id)):
        paid = i.get_paid_amount_in_memory()
        order = sorted(i.debt_ref.installments_set, key=lambda x: (x.term, x.id)).index(i) + 1
        rows.append((i.id, i.debt_ref.id, _name_of(i.debt_ref.share_ref.member_ref), i.term,
                     f"{order}/{i.debt_ref.number_of_installment}", i.amount, paid, i.amount - paid,
                     _payment_status(i.amount, paid)))
    sheets.append(Sheet("Taksitler", [
        ("Taksit no", NUMBER), ("Borç no", NUMBER), ("Üye", TEXT), ("Dönem", TEXT), ("Kaçıncı", TEXT),
        ("Tutar", MONEY), ("Ödenen", MONEY), ("Kalan", MONEY), ("Durum", TEXT),
    ], rows))

    # Ödeme dağılımı (alt makbuzlar)
    rows = []
    for sr in sorted(sub_receipts, key=lambda sr: (sr.money_transaction_ref.date, sr.money_transaction_ref.id, sr.id)):
        mt = sr.money_transaction_ref
        if sr.contribution_ref:
            target, target_id, term = "Aidat", sr.contribution_ref.id, sr.contribution_ref.term
        elif sr.installment_ref:
            target, target_id, term = "Taksit", sr.installment_ref.id, sr.installment_ref.term
        elif sr.id in debt_of_sub_receipt:
            target, target_id, term = "Borç", debt_of_sub_receipt[sr.id].id, ""
        elif sr.id in retracted_of_sub_receipt:
            target, target_id, term = "İade", retracted_of_sub_receipt[sr.id].id, ""
        else:
            target, target_id, term = "", None, ""
        rows.append((sr.id, mt.id, mt.date, _name_of(mt.member_ref), MoneyTransaction.TYPE.strings.get(mt.type, ""),
                     sr.amount, target, target_id, term, sr.creation_time, "Evet" if sr.is_auto else "Hayır"))
    sheets.append(Sheet("Ödeme dağılımı", [
        ("Kayıt no", NUMBER), ("İşlem no", NUMBER), ("İşlem tarihi", DATE), ("Üye", TEXT), ("İşlem türü", TEXT),
        ("Tutar", MONEY), ("Nereye", TEXT), ("Nereye (no)", NUMBER), ("Dönem", TEXT), ("Kayıt zamanı", DATETIME),
        ("Otomatik", TEXT),
    ], rows, note="Her para hareketinin hangi aidata, taksite, borca ya da iadeye işlendiği."))

    if sandik.is_type_with_trust_relationship():
        trusts = select(t for t in TrustRelationship if t.requester_member_ref.sandik_ref == sandik)[:]
        sheets.append(Sheet("Güven bağları", [
            ("No", NUMBER), ("İsteyen", TEXT), ("İstenen", TEXT), ("Durum", TEXT), ("Zaman", DATETIME),
        ], [(t.id, _name_of(t.requester_member_ref), _name_of(t.receiver_member_ref),
             TRUST_STATUS_STRINGS.get(t.status, ""), t.time) for t in sorted(trusts, key=lambda t: t.id)]))
        pieces = select(p for p in PieceOfDebt if p.member_ref.sandik_ref == sandik)[:]
        sheets.append(Sheet("Borç payları", [
            ("No", NUMBER), ("Borç no", NUMBER), ("Borçlu", TEXT), ("Parası kullanılan üye", TEXT),
            ("Tutar", MONEY), ("Ödenen", MONEY), ("Kalan", MONEY),
        ], [(p.id, p.debt_ref.id, _name_of(p.debt_ref.share_ref.member_ref), _name_of(p.member_ref), p.amount,
             p.paid_amount, p.get_unpaid_amount()) for p in sorted(pieces, key=lambda p: (p.debt_ref.id, p.id))]))

    rules = sorted(sandik.sandik_rules_set, key=lambda r: (r.type, r.order, r.id))
    sheets.append(Sheet("Kurallar", [("Kural", TEXT), ("Sıra", NUMBER), ("Koşul formülü", TEXT),
                                     ("Değer formülü", TEXT)],
                        [(SandikRule.TYPE.strings.get(r.type, ""), r.order, r.condition_formula or "",
                          r.value_formula) for r in rules]))

    authorities = sorted(sandik.sandik_authority_types_set, key=lambda a: a.id)
    sheets.append(Sheet("Yetkililer", [("Yetki", TEXT), ("Yönetici", TEXT), ("Yazma", TEXT), ("Okuma", TEXT),
                                       ("Kişiler", TEXT)],
                        [(a.name, "Evet" if a.is_admin else "", "Evet" if a.can_write else "",
                          "Evet" if a.can_read else "",
                          ", ".join(sorted((w.name_surname for w in a.web_users_set), key=turkish_sort_key)))
                         for a in authorities]))

    accounts = sorted(sandik.bank_accounts_set, key=lambda b: (not b.is_primary, b.id))
    sheets.append(Sheet("Banka hesapları", [("Başlık", TEXT), ("Hesap sahibi", TEXT), ("IBAN", TEXT),
                                            ("Birincil", TEXT)],
                        [(b.title, b.holder or "", b.get_iban_string(), "Evet" if b.is_primary else "")
                         for b in accounts]))
    return sheets


# --- Excel ----------------------------------------------------------------------------------------

def money_number_format(currency):
    """Excel sayı biçimi: binlik ayraç, 2 basamak, birimin sembolü (`#,##0.00 "₺"`).

    Eski kuruşlu TL kayıtları olduğu için TL'de de 2 basamak yazılır (bkz. CLAUDE.md → "Para birimi").
    Ayraçları Excel kullanıcının diline göre gösterir (Türkçe Excel'de 1.234,56).
    """
    return f'#,##0.00 "{money.symbol_of(currency)}"'


def build_xlsx(sandik: Sandik, now: datetime = None) -> bytes:
    """Sandığın Excel yedeği (bayt). `db_session` içinde çağrılmalıdır."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    sheets = collect_sheets(sandik, now=now)
    money_format = money_number_format(sandik.currency)
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1A9BD7")
    formats = {MONEY: money_format, DATE: "DD.MM.YYYY", DATETIME: "DD.MM.YYYY HH:MM", NUMBER: "0"}

    workbook = Workbook()
    workbook.remove(workbook.active)
    for sheet in sheets:
        ws = workbook.create_sheet(sheet.title[:31])
        ws.append([title for title, _ in sheet.columns])
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(vertical="center")
        widths = [len(title) + 2 for title, _ in sheet.columns]

        for row in sheet.rows:
            ws.append([_cell_value(v) for v in row])
            for index, ((_, kind), value) in enumerate(zip(sheet.columns, row)):
                cell = ws.cell(row=ws.max_row, column=index + 1)
                if isinstance(value, tuple) and value[0] == "money":  # Özet'teki tutarlar
                    cell.number_format = money_format
                elif isinstance(value, datetime):
                    cell.number_format = formats[DATETIME]
                elif isinstance(value, date):
                    cell.number_format = formats[DATE]
                elif kind in formats and value is not None and not isinstance(value, str):
                    cell.number_format = formats[kind]
                widths[index] = max(widths[index], _display_width(value, kind))

        for index, width in enumerate(widths):
            ws.column_dimensions[get_column_letter(index + 1)].width = min(max(width, 8), 60)
        ws.freeze_panes = "A2"
        # Yazdırılırsa: yatay sayfa, bütün sütunlar tek sayfa genişliğinde, başlık her sayfada.
        ws.page_setup.orientation = "landscape"
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.print_title_rows = "1:1"
        if sheet.rows and sheet.title != "Özet":
            ws.auto_filter.ref = ws.dimensions
        if sheet.note:
            ws.cell(row=ws.max_row + 2, column=1, value=sheet.note).font = Font(italic=True, color="666666")

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _cell_value(value):
    if isinstance(value, tuple) and value[0] == "money":
        return value[1]
    return value


def _display_width(value, kind):
    value = _cell_value(value)
    if value is None:
        return 0
    if kind == MONEY or isinstance(value, Decimal):
        return len(f"{value:,.2f}") + 3
    if isinstance(value, datetime):
        return 17
    if isinstance(value, date):
        return 11
    return len(str(value)) + 1


# --- SQL ------------------------------------------------------------------------------------------

# Tablo -> o sandığa ait satırları veren sorgu. Sıra, yabancı anahtarların okunuş sırasıdır.
# WebUser'dan yalnızca bu sütunlar alınır (parola özeti, TC, tercihler yedeğe girmez).
WEB_USER_COLUMNS = ("id", "name", "surname", "email_address", "phone_number")


def _sql_tables(sandik):
    members = select(m for m in Member if m.sandik_ref == sandik)
    authorities = select(a for a in SandikAuthorityType if a.sandik_ref == sandik)
    web_users = {m.web_user_ref for m in members if m.web_user_ref} | {w for a in authorities for w in a.web_users_set}
    return [
        (Sandik, [sandik]),
        (WebUser, sorted(web_users, key=lambda w: w.id)),
        (SandikAuthorityType, authorities.order_by(SandikAuthorityType.id)[:]),
        (SandikRule, select(r for r in SandikRule if r.sandik_ref == sandik).order_by(SandikRule.id)[:]),
        (BankAccount, select(b for b in BankAccount if b.sandik_ref == sandik).order_by(BankAccount.id)[:]),
        (Member, members.order_by(Member.id)[:]),
        (Share, select(s for s in Share if s.member_ref.sandik_ref == sandik).order_by(Share.id)[:]),
        (MoneyTransaction, select(mt for mt in MoneyTransaction if mt.member_ref.sandik_ref == sandik)
         .order_by(MoneyTransaction.id)[:]),
        (Contribution, select(c for c in Contribution if c.share_ref.member_ref.sandik_ref == sandik)
         .order_by(Contribution.id)[:]),
        (SubReceipt, select(sr for sr in SubReceipt if sr.money_transaction_ref.member_ref.sandik_ref == sandik)
         .order_by(SubReceipt.id)[:]),
        (Debt, select(d for d in Debt if d.share_ref.member_ref.sandik_ref == sandik).order_by(Debt.id)[:]),
        (Installment, select(i for i in Installment if i.debt_ref.share_ref.member_ref.sandik_ref == sandik)
         .order_by(Installment.id)[:]),
        (Retracted, select(r for r in Retracted
                           if r.expense_sub_receipt_ref.money_transaction_ref.member_ref.sandik_ref == sandik)
         .order_by(Retracted.id)[:]),
        (TrustRelationship, select(t for t in TrustRelationship if t.requester_member_ref.sandik_ref == sandik)
         .order_by(TrustRelationship.id)[:]),
        (PieceOfDebt, select(p for p in PieceOfDebt if p.member_ref.sandik_ref == sandik).order_by(PieceOfDebt.id)[:]),
    ]


def _sql_columns(entity):
    """Tablodaki sütunlar: `(sütun adı, SQL türü, öznitelik)`; koleksiyonlar ve karşı tabloda duran 1-1 bağlar hariç."""
    columns = []
    for attr in entity._attrs_:
        if attr.is_collection or not attr.columns:
            continue
        if entity is WebUser and attr.name not in WEB_USER_COLUMNS:
            continue
        py_type = attr.py_type
        if hasattr(py_type, "_attrs_"):
            sql_type = "INTEGER"  # yabancı anahtar
        elif py_type is bool:
            sql_type = "BOOLEAN"
        elif py_type is int:
            sql_type = "INTEGER"
        elif py_type is Decimal:
            sql_type = "NUMERIC(12, 2)"
        elif py_type is datetime:
            sql_type = "DATETIME"
        elif py_type is date:
            sql_type = "DATE"
        else:
            sql_type = "TEXT"
        columns.append((attr.columns[0], sql_type, attr))
    return columns


def _sql_value(value):
    if value is None:
        return None
    if hasattr(value, "_pkval_"):
        return value.id
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if not isinstance(value, (int, float, str)):  # Pony'nin TrackedDict/TrackedList'i
        return json.dumps(value, ensure_ascii=False, default=lambda v: dict(v) if hasattr(v, "items") else list(v))
    return value


def build_sql(sandik: Sandik, now: datetime = None) -> bytes:
    """Sandığın SQL yedeği (SQLite biçiminde, UTF-8 bayt). `db_session` içinde çağrılmalıdır.

    Bellekte bir SQLite veritabanı kurulur, satırlar yazılır ve `iterdump()` ile döküm alınır: tırnaklama ve
    kaçırma SQLite'ın kendisine bırakılır. Tablo ve sütun adları sunucudaki (MySQL) adlardır: küçük harf.
    """
    now = now or datetime.now()
    connection = sqlite3.connect(":memory:")
    try:
        for entity, rows in _sql_tables(sandik):
            table = entity.__name__.lower()
            columns = _sql_columns(entity)
            connection.execute(f'CREATE TABLE "{table}" ('
                               + ", ".join(f'"{name}" {sql_type}' + (" PRIMARY KEY" if name == "id" else "")
                                           for name, sql_type, _ in columns) + ")")
            placeholders = ", ".join("?" for _ in columns)
            connection.executemany(f'INSERT INTO "{table}" VALUES ({placeholders})',
                                   [[_sql_value(getattr(row, attr.name)) for _, _, attr in columns] for row in rows])

            if entity is SandikAuthorityType:
                # Çoka çok: hangi kullanıcı hangi yetkide
                connection.execute('CREATE TABLE "sandikauthoritytype_webuser" '
                                   '("sandikauthoritytype" INTEGER, "webuser" INTEGER)')
                connection.executemany('INSERT INTO "sandikauthoritytype_webuser" VALUES (?, ?)',
                                       [(a.id, w.id) for a in rows for w in sorted(a.web_users_set, key=lambda w: w.id)])
        connection.commit()
        dump = "\n".join(connection.iterdump())
    finally:
        connection.close()

    header = (f"-- Sandıkv2 sandık yedeği: {sandik.name} (sandık no {sandik.id})\n"
              f"-- Alındığı an: {now.strftime('%d.%m.%Y %H:%M')}\n"
              f"-- Para birimi: {sandik.currency_str()}\n"
              "-- Biçim: SQLite. Açmak için ör. `sqlite3 sandik.db < bu_dosya.sql` ya da DB Browser for SQLite.\n"
              "-- Kullanıcı tablosunda yalnızca ad, soyad, e-posta ve telefon vardır.\n\n")
    return (header + dump + "\n").encode("utf-8")
