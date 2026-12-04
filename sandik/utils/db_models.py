import builtins
import inspect
import math
import os
from datetime import date, datetime
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from flask_login import UserMixin
from pony.orm import *

from sandik.utils import migrations, money
from sandik.utils.formula import evaluate_expression as evaluate_formula_expression
from sandik.utils.sorting import turkish_sort_key

db = Database()


def sum_of_amounts(entities):
    """Bellekteki kayıtların `amount` toplamı (`*_in_memory` metotlarının ortak parçası).

    `builtins.sum` bilerek yazıldı: `from pony.orm import *` yerleşik `sum`ı Pony'ninkiyle değiştirir ve o,
    üreteç bir sorgu üzerinde dönüyorsa toplamı SQL'e çevirir; burada amaç tam tersi.
    """
    return builtins.sum((entity.amount for entity in entities), Decimal(0))


class BankTransaction(db.Entity):
    id = PrimaryKey(int, auto=True)
    time = Required(datetime)
    description = Optional(str)
    amount = Required(Decimal)
    tref_id = Optional(str)  # KuveytApi ile ilgili
    logs_set = Set('Log')
    bank_account_ref = Required('BankAccount')
    money_transaction_ref = Optional('MoneyTransaction')


class MoneyTransaction(db.Entity):
    # TODO para çıkışı ise is_fully_distributed true olmak zorundadır
    id = PrimaryKey(int, auto=True)
    date = Required(date, default=lambda: date.today())
    amount = Required(Decimal)
    detail = Optional(str, 1000)
    type = Required(int)
    is_fully_distributed = Required(bool,
                                    default=False)  # MoneyTransaction amount ile SubReceipts amountları toplamı eşit ise True
    creation_type = Required(int)
    bank_transaction_ref = Optional(BankTransaction)
    logs_set = Set('Log')
    member_ref = Required('Member')
    sub_receipts_set = Set('SubReceipt')
    debt_requests_set = Set('DebtRequest')

    class TYPE:
        REVENUE = 0  # sandık geliri
        EXPENSE = 1  # sandık gideri

        strings = {REVENUE: "Para girişi", EXPENSE: "Para çıkışı"}

    @property
    def sandik_ref(self):
        return self.member_ref.sandik_ref

    def is_type_revenue(self):
        return self.type == MoneyTransaction.TYPE.REVENUE

    def is_type_expense(self):
        return self.type == MoneyTransaction.TYPE.EXPENSE

    class CREATION_TYPE:
        BY_MANUEL = 0
        BY_BANK_TRANSACTION = 1
        BY_AUTO = 2
        BY_SANDIKV1_DATA = 3
        BY_CUSTOM_DEBT = 4

    def distributed_amount(self):
        return select(sr.amount for sr in self.sub_receipts_set).sum()

    def get_undistributed_amount(self):
        return self.amount - self.distributed_amount()

    def get_undistributed_amount_in_memory(self):
        """`get_undistributed_amount` ile aynı; bkz. `Contribution.get_paid_amount_in_memory`."""
        return self.amount - sum_of_amounts(self.sub_receipts_set)

    def recalculate_is_fully_distributed(self):
        mt_untreated_amount = self.get_undistributed_amount()
        if mt_untreated_amount == 0:
            self.is_fully_distributed = True
        elif mt_untreated_amount > 0:
            self.is_fully_distributed = False
        elif mt_untreated_amount < 0:
            raise Exception("ERRCODE: 0013, MSG: Site yöneticisi ile iletişime geçerek ERRCODE'u söyleyiniz.")


class Share(db.Entity):
    """composite_key(membre_ref, share_order_of_member)"""
    id = PrimaryKey(int, auto=True)
    logs_set = Set('Log')
    member_ref = Required('Member')
    share_order_of_member = Required(int)
    date_of_opening = Required(date, default=lambda: date.today())
    is_active = Required(bool, default=True)
    sub_receipts_set = Set('SubReceipt')
    contributions_set = Set('Contribution')
    debts_set = Set('Debt')

    @property
    def web_user_ref(self):
        return self.member_ref.web_user_ref

    @property
    def name_surname(self):
        return self.web_user_ref.name_surname

    @property
    def name_surname_share(self):
        if self.member_ref.shares_count() > 1:
            return f"{self.name_surname} - {self.share_order_of_member}"
        else:
            return self.name_surname

    def sum_of_paid_contributions(self):
        return select(
            sr.amount for sr in self.sub_receipts_set
            if sr.contribution_ref and sr.money_transaction_ref.is_type_revenue()
        ).sum() - select(
            sr.amount for sr in self.sub_receipts_set
            if sr.contribution_ref and sr.money_transaction_ref.is_type_expense()
        ).sum()

    def sum_of_paid_installments(self):
        return select(i.get_paid_amount() for i in Installment if i.debt_ref.share_ref == self).sum()

    def sum_of_debts(self):
        return select(d.amount for d in Debt if d.share_ref == self).sum()

    def sum_of_unpaid_amount_of_debts(self):
        return select(d.get_unpaid_amount() for d in Debt if d.share_ref == self).sum()

    def max_amount_can_borrow(self, use_untreated_amount=False):
        from sandik.utils import sandik_preferences
        remaining_debt_amount = sandik_preferences.remaining_debt_balance(sandik=self.member_ref.sandik_ref, whose=self)

        if use_untreated_amount:
            remaining_debt_amount += self.member_ref.total_of_undistributed_amount()

        if self.sandik_ref.is_type_classic():
            group_final_status = self.sandik_ref.get_final_status()
        elif self.sandik_ref.is_type_with_trust_relationship():
            group_final_status = self.member_ref.max_borrow_amount_from_accepted_trust_links()
        else:
            raise Exception("Bilinmeyen sandık tipi")

        return min(group_final_status, remaining_debt_amount)

    def total_amount_of_paid_contribution(self):
        total_of_half_paid_contributions = select(
            c.get_paid_amount() for c in Contribution if c.share_ref == self and c.is_fully_paid is False
        ).sum()
        total_of_fully_paid_contributions = select(
            c.amount for c in Contribution if c.share_ref == self and c.is_fully_paid is True
        ).sum()
        return total_of_half_paid_contributions + total_of_fully_paid_contributions

    def total_amount_unpaid_installments(self):
        return select(i.get_unpaid_amount() for i in Installment if
                      i.debt_ref.share_ref == self and i.is_fully_paid is False).sum()

    def get_unpaid_debts(self):
        return select(d for d in Debt if d.share_ref == self and d.get_unpaid_amount() > 0)

    @property
    def sandik_ref(self):
        return self.member_ref.sandik_ref


class Member(db.Entity):
    id = PrimaryKey(int, auto=True)
    web_user_ref = Optional('WebUser')
    sandik_ref = Required('Sandik')
    date_of_membership = Required(date, default=lambda: date.today())
    contribution_amount = Required(Decimal)
    detail = Optional(str, 1000)
    is_active = Required(bool, default=True)
    logs_set = Set('Log')
    money_transactions_set = Set(MoneyTransaction)
    requested_trust_relationships_set = Set('TrustRelationship', reverse='requester_member_ref')
    received_trust_relationships_set = Set('TrustRelationship', reverse='receiver_member_ref')
    shares_set = Set(Share)
    piece_of_debts_set = Set('PieceOfDebt')
    preferences = Required(Json, default={"pay_at_beginning_of_month": True})
    debt_requests_set = Set('DebtRequest')
    composite_key(sandik_ref, web_user_ref)

    def membership_months(self, today=None):
        """Üyeliğin tamamlanan ay sayısı (sandık kurallarındaki `{uyelik_ay}`).

        15 Eylül'de üye olan, 14 Aralık'ta 2, 15 Aralık'ta 3 aydır. Üyelik tarihi ilerideyse 0'dır.
        """
        today = today or date.today()
        if self.date_of_membership >= today:
            return 0
        difference = relativedelta(today, self.date_of_membership)
        return difference.years * 12 + difference.months

    def get_balance(self):
        revenue_contributions_amount = select(
            sr.amount for sr in SubReceipt if sr.money_transaction_ref.member_ref == self
            and sr.contribution_ref and sr.money_transaction_ref.type == MoneyTransaction.TYPE.REVENUE
        ).sum()
        expense_contributions_amount = select(
            sr.amount for sr in SubReceipt if sr.money_transaction_ref.member_ref == self
            and sr.contribution_ref and sr.money_transaction_ref.type == MoneyTransaction.TYPE.EXPENSE
        ).sum()
        contributions_amount = revenue_contributions_amount - expense_contributions_amount
        undistributed_amount = self.total_of_undistributed_amount()
        unpaid_amount_of_loaned = select(
            pod.get_unpaid_amount() for pod in self.piece_of_debts_set if pod.debt_ref).sum()
        return contributions_amount + undistributed_amount - unpaid_amount_of_loaned

    """
    ######################################################################################################
    ################### UYENIN VERDIGI BORCLAR (PIECE_OF_DEBT) ILE ILGILI FONKSIYONLAR ###################
    """

    def get_loaned_amount(self):
        return select(pod.amount for pod in self.piece_of_debts_set).sum()

    def get_paid_amount_of_loaned(self):
        return select(pod.paid_amount for pod in self.piece_of_debts_set).sum()

    def get_unpaid_amount_of_loaned(self):
        return select(pod.get_unpaid_amount() for pod in self.piece_of_debts_set).sum()

    """
    ################### UYENIN VERDIGI BORCLAR (PIECE_OF_DEBT) ILE ILGILI FONKSIYONLAR ###################
    ######################################################################################################
    """

    """
    ######################################################################################################
    ################################## HISSELER ILE ILGILI FONKSIYONLAR ##################################
    """

    def shares_count(self, all_shares=False, is_active=True):
        if all_shares:
            return self.shares_set.count()
        return self.shares_set.filter(lambda s: s.is_active == is_active).count()

    def get_active_shares(self):
        return self.shares_set.filter(lambda s: s.is_active)

    """
    ################################## HISSELER ILE ILGILI FONKSIYONLAR ##################################
    ######################################################################################################
    """

    def transactions_count(self):
        contribution_count = select(c for c in Contribution if c.share_ref.member_ref == self).count()
        debt_count = select(d for d in Debt if d.share_ref.member_ref == self).count()
        installment_count = select(i for i in Installment if i.share_ref.member_ref == self).count()
        return contribution_count + debt_count + installment_count

    def sum_of_paid_contributions(self):
        return select(
            sr.amount for sr in SubReceipt
            if sr.contribution_ref and sr.member_ref == self and sr.money_transaction_ref.is_type_revenue()
        ).sum() - select(
            sr.amount for sr in SubReceipt
            if sr.contribution_ref and sr.member_ref == self and sr.money_transaction_ref.is_type_expense()
        ).sum()

    def sum_of_paid_installments(self):
        return select(sr.amount for sr in SubReceipt if
                      sr.installment_ref and sr.money_transaction_ref.member_ref == self).sum()

    def sum_of_debts(self):
        return select(
            sr.amount for sr in SubReceipt if sr.debt_ref and sr.money_transaction_ref.member_ref == self).sum()

    def sum_of_unpaid_amount_of_debts(self):
        return select(d.get_unpaid_amount() for d in Debt if d.share_ref.member_ref == self).sum()

    def get_trust_link_with_member(self, other_member):
        return TrustRelationship.get(
            lambda t: ((t.requester_member_ref == self and t.receiver_member_ref == other_member)
                       or (t.requester_member_ref == other_member and t.receiver_member_ref == self))
                      and t.status != TrustRelationship.STATUS.REJECTED
                      and t.status != TrustRelationship.STATUS.CANCELLED
        )

    def accepted_trust_links(self):
        return select(t for t in TrustRelationship
                      if (t.requester_member_ref == self or t.receiver_member_ref == self)
                      and t.status == TrustRelationship.STATUS.ACCEPTED)

    def waiting_trust_links(self):
        return select(t for t in TrustRelationship
                      if (t.requester_member_ref == self or t.receiver_member_ref == self)
                      and t.status == TrustRelationship.STATUS.WAITING)

    def waiting_received_trust_relationships_request(self):
        return select(t for t in TrustRelationship
                      if t.receiver_member_ref == self and t.status == TrustRelationship.STATUS.WAITING)

    def max_borrow_amount_from_accepted_trust_links(self):
        amount = 0
        amount += max(self.get_balance(), 0)
        for link in self.accepted_trust_links():
            amount += max(link.other_member(whose=self).get_balance(), 0)
        return min(amount, self.sandik_ref.get_final_status())

    def total_balance_from_accepted_trust_links(self):
        amount = 0
        amount += self.get_balance()
        for link in self.accepted_trust_links():
            amount += link.other_member(whose=self).get_balance()
        return amount

    def max_amount_can_borrow(self, use_untreated_amount=False, dont_care_sandik_status=False):
        from sandik.utils import sandik_preferences
        remaining_debt_amount = sandik_preferences.remaining_debt_balance(sandik=self.sandik_ref, whose=self)

        if use_untreated_amount:
            remaining_debt_amount += self.total_of_undistributed_amount()

        if dont_care_sandik_status:
            return remaining_debt_amount

        if self.sandik_ref.is_type_classic():
            amount = self.sandik_ref.get_final_status()
        elif self.sandik_ref.is_type_with_trust_relationship():
            amount = self.max_borrow_amount_from_accepted_trust_links()
        else:
            raise Exception("Bilinmeyen sandık tipi")

        return min(amount, remaining_debt_amount)

    def get_revenue_money_transactions_are_not_fully_distributed(self):
        return select(mt for mt in self.money_transactions_set if
                      mt.type == MoneyTransaction.TYPE.REVENUE and mt.is_fully_distributed is False)

    def total_of_undistributed_amount(self):
        return select(
            mt.get_undistributed_amount() for mt in
            self.get_revenue_money_transactions_are_not_fully_distributed()).sum()

    def total_amount_unpaid_installments(self):
        return select(i.get_unpaid_amount() for i in Installment if
                      i.debt_ref.share_ref.member_ref == self and i.is_fully_paid is False).sum()

    def total_amount_of_paid_contribution(self):
        total_of_half_paid_contributions = select(
            c.get_paid_amount() for c in Contribution if c.share_ref.member_ref == self and c.is_fully_paid is False
        ).sum()
        total_of_fully_paid_contributions = select(
            c.amount for c in Contribution if c.share_ref.member_ref == self and c.is_fully_paid is True
        ).sum()
        return total_of_half_paid_contributions + total_of_fully_paid_contributions

    def get_unpaid_debts(self):
        return select(d for d in Debt if d.member_ref == self and d.get_unpaid_amount() > 0)

    def get_unpaid_contributions(self):
        return select(c for c in Contribution if c.member_ref == self and c.get_unpaid_amount() > 0)

    def calculate_sandik_point(self):
        total = 0
        for mt in self.money_transactions_set:
            if mt.type == MoneyTransaction.TYPE.REVENUE:
                total += mt.amount * (date.today() - mt.date).days
            elif mt.type == MoneyTransaction.TYPE.EXPENSE:
                total -= mt.amount * (date.today() - mt.date).days
            else:
                raise Exception("Ne alaka şimdi")
        # Bölen para birimine göredir: altın gramı gibi küçük tutarlarda sabit 1000 böleni
        # puanı her zaman 0 yapardı.
        return int(total / money.point_divisor_of(self.sandik_ref.currency))

    def get_remaining_money_action(self):
        """Para girişinde vadesi gelmiş ödemelerden artan para ne yapılsın? (bkz. `RemainingMoneyPreference`)

        Anahtarı olmayan üye varsayılanı (`ASK`) kullanır: tercih eklenmeden önceki davranış her
        seferinde sormaktı, mevcut üyeler için değişmemesi gerekir. Tanınmayan bir değer de
        (elle düzenlenmiş Json) sormaya döner; sessizce bir tarafı seçmek paranın yanlış yere
        gitmesi demektir.
        """
        return RemainingMoneyPreference.of(self.preferences)


class RemainingMoneyPreference:
    """**Entity değildir**: `Member.preferences` Json'undaki "kalan para" tercihinin sabitleri.

    Üyenin vadesi gelmiş ödemelerinden fazla para girişi yapıldığında artan paranın ne olacağını
    belirler. Tercih `ASK` iken karar işlem başına arayüzdeki soruyla verilir
    (`transaction/add_money_transaction_by_manager_page.html`), diğer iki değerde soru hiç
    sorulmaz ve cevabın yerine tercih geçer.

    Değerler Json'a **string** olarak yazılır (form alanının değeriyle aynı); sayı kullanılsaydı
    formdan gelen `"1"` ile veritabanındaki `1` her karşılaştırmada elle çevrilmek zorunda kalırdı.
    """
    KEY = "remaining_money_action"

    ASK = "ask"
    PAY_FUTURE_PAYMENTS = "pay_future_payments"
    LEAVE_UNDISTRIBUTED = "leave_undistributed"

    DEFAULT = ASK

    # Kullanıcıya görünen etiketler; form alanının `choices`'ı da buradan üretilir.
    strings = {
        ASK: "Her para girişinde sorulsun",
        PAY_FUTURE_PAYMENTS: "Vadesi gelmemiş ödemelerim ödensin",
        LEAVE_UNDISTRIBUTED: "İşleme konmamış para olarak dursun",
    }

    @classmethod
    def is_valid(cls, action):
        return action in cls.strings

    @classmethod
    def of(cls, preferences: dict):
        """Bir tercih sözlüğündeki geçerli değeri döndürür; yoksa/tanınmıyorsa varsayılanı."""
        action = preferences.get(cls.KEY, cls.DEFAULT)
        return action if cls.is_valid(action) else cls.DEFAULT


class WebUser(db.Entity, UserMixin):
    id = PrimaryKey(int, auto=True)
    email_address = Required(str, unique=True)
    password_hash = Required(str)
    tc = Optional(str)
    name = Required(str)
    surname = Required(str)
    registration_time = Required(datetime, default=lambda: datetime.now())
    is_active_ = Required(bool, default=False)
    telegram_chat_id = Optional(int)
    phone_number = Optional(str)
    website_transactions_set = Set('WebsiteTransaction')
    created_logs_set = Set('Log', reverse='web_user_ref')
    logs_set = Set('Log', reverse='logged_web_user_ref')
    bank_accounts_set = Set('BankAccount')
    applied_sandiks_set = Set('Sandik')
    sandik_authority_types_set = Set('SandikAuthorityType')
    members_set = Set(Member)
    notifications_set = Set('Notification')
    preferences = Required(Json, default={"reminder_month_start_day": 1, "reminder_next_month_day": 25})
    sms_packages_set = Set('SmsPackage')
    created_debt_requests_set = Set('DebtRequest', reverse='created_by_ref')
    resolved_debt_requests_set = Set('DebtRequest', reverse='resolved_by_ref')

    @property
    def is_active(self):
        return self.is_active_ or self.is_admin()

    def get_id(self):
        return self.id

    def is_admin(self):
        return self.email_address == os.getenv("SANDIKv2_ADMIN_EMAIL_ADDRESS")

    @property
    def name_surname(self):
        return f"{self.name} {self.surname}"

    def display_name(self, both=True):
        if both:
            return f"{self.name_surname} <{self.email_address}>"
        else:
            return self.name_surname

    def my_sandiks(self):
        query1 = select(member.sandik_ref for member in self.members_set)
        query2 = select(sat.sandik_ref for sat in self.sandik_authority_types_set)
        return sorted(set(query1[:] + query2[:]), key=lambda s: turkish_sort_key(s.name))

    def my_unread_notifications(self):
        return self.notifications_set.filter(lambda n: not bool(n.reading_time)).order_by(
            lambda n: desc(n.creation_time)
        )

    def get_sandik_authority(self, sandik):
        return self.sandik_authority_types_set.filter(sandik_ref=sandik).get()

    def has_sandik_authority(self, sandik, permission):
        if permission not in ["write", "read", "admin"]:
            raise Exception("Yanlış izin yetkisi girildi")

        authority = self.get_sandik_authority(sandik=sandik)
        if not authority:
            return False
        if permission == "admin" and authority.is_admin:
            return True
        if permission == "write" and (authority.can_write or authority.is_admin):
            return True
        if permission == "read" and (authority.can_read or authority.can_write or authority.is_admin):
            return True
        return False

    def has_permission(self, sandik, permission):
        return self.is_admin() or self.has_sandik_authority(sandik=sandik, permission=permission)

    def get_primary_bank_account(self):
        return self.bank_accounts_set.select(is_primary=True).get()

    def get_reminder_days(self):
        """Ödeme hatırlatma e-postalarının istendiği günler: `(ay_basi, gelecek_ay)`.

        Anahtarı olmayan kullanıcı varsayılanları kullanır (herkes baştan mail alır). `0` = istemiyor.
        Sütun sonradan eklendiği için eski satırlarda `preferences` boş olabilir; `get` bu yüzden
        varsayılanla çağrılır.
        """
        return (self.preferences.get(ReminderPreference.MONTH_START_KEY,
                                     ReminderPreference.DEFAULT_MONTH_START_DAY),
                self.preferences.get(ReminderPreference.NEXT_MONTH_KEY,
                                     ReminderPreference.DEFAULT_NEXT_MONTH_DAY))

    def get_manager_reminder_sandik_ids(self):
        """Yönetici ön hatırlatmasının istendiği sandıkların kimlikleri (bkz. `ManagerReminderPreference`).

        Varsayılan boştur, yani özellik kapalıdır. Json elle bozulmuşsa da boş sayılır.
        """
        value = (self.preferences or {}).get(ManagerReminderPreference.SANDIK_IDS_KEY) or []
        if not isinstance(value, list):
            return []
        return [v for v in value if isinstance(v, int) and not isinstance(v, bool)]

    def wants_notification_email(self):
        """Site bildirimleri e-postayla da gelsin mi? (bkz. `NotificationEmailPreference`; varsayılan kapalı)"""
        return (self.preferences or {}).get(NotificationEmailPreference.KEY) is True

    def get_managed_sandiks(self):
        """İşlem girme yetkisi olduğu (yönetici ya da yazma yetkili) etkin sandıklar, türkçe sıralı.

        Yönetici ön hatırlatması bu sandıklar için açılabilir: "hesabı güncel tut" diyebileceğimiz kişi,
        gelen parayı sisteme işleyebilen kişidir.
        """
        sandiks = {sat.sandik_ref for sat in self.sandik_authority_types_set
                   if (sat.is_admin or sat.can_write) and sat.sandik_ref.is_active}
        return sorted(sandiks, key=lambda s: turkish_sort_key(s.name))

    def get_admin_sandiks(self):
        """**Yönetici yetkisi** olduğu (`SandikAuthorityType.is_admin`) etkin sandıklar, türkçe sıralı.

        Sandık yedeği yalnızca bu sandıklar için alınabilir (kullanıcı istedi; bkz. `SandikBackupPreference`).
        """
        sandiks = {sat.sandik_ref for sat in self.sandik_authority_types_set
                   if sat.is_admin and sat.sandik_ref.is_active}
        return sorted(sandiks, key=lambda s: turkish_sort_key(s.name))

    def get_sandik_backup_frequencies(self):
        """Yedek e-postası istenen sandıklar: `{sandık kimliği: SandikBackupPreference.DAILY | MONTHLY}`.

        Varsayılan boştur (özellik kapalı). Json elle bozulmuşsa tanınmayan satırlar atlanır.
        """
        value = (self.preferences or {}).get(SandikBackupPreference.KEY) or {}
        if not hasattr(value, "items"):
            return {}
        result = {}
        for sandik_id, frequency in value.items():
            try:
                sandik_id = int(sandik_id)
            except (TypeError, ValueError):
                continue
            if SandikBackupPreference.is_valid(frequency) and frequency != SandikBackupPreference.OFF:
                result[sandik_id] = frequency
        return result

    def get_sandik_backup_sent(self):
        """Son gönderilen yedeklerin günü: `{sandık kimliği: "YYYY-MM-DD"}`."""
        value = (self.preferences or {}).get(SandikBackupPreference.SENT_KEY) or {}
        if not hasattr(value, "items"):
            return {}
        return {int(k): v for k, v in value.items() if str(k).isdigit() and isinstance(v, str)}


class ReminderPreference:
    """**Entity değildir**: `WebUser.preferences` Json'undaki hatırlatma anahtarlarının sabitleri.

    Tercih, `Member.preferences` ile aynı kalıpta kullanıcı satırının üzerinde Json olarak durur;
    böylece sonraki tercihler için yeni sütun/tablo gerekmez.

    Açık/kapalı için ayrı bir anahtar **yoktur**: `0` "bu maili istemiyorum", `1`-`28` arası bir
    değer ise "ayın bu gününde istiyorum" demektir. Arayüz bunu iki ayrı alan gibi gösterir
    (`auth/forms.py` → `ReminderPreferenceForm`).

    Üst sınır `28`'dir: 29-31 seçilebilseydi o gün olmayan aylarda (şubat) hatırlatma hiç
    gönderilmezdi.
    """
    MONTH_START_KEY = "reminder_month_start_day"
    NEXT_MONTH_KEY = "reminder_next_month_day"

    OFF = 0
    MIN_DAY = 1
    MAX_DAY = 28
    DEFAULT_MONTH_START_DAY = 1
    DEFAULT_NEXT_MONTH_DAY = 25

    @classmethod
    def is_valid_day(cls, day):
        return day == cls.OFF or cls.MIN_DAY <= day <= cls.MAX_DAY


class ManagerReminderPreference:
    """**Entity değildir**: `WebUser.preferences` Json'undaki yönetici ön hatırlatması anahtarları.

    Sandık yöneticisi isterse, yönettiği sandıkta üyelere ödeme hatırlatma e-postası gitmeden **bir
    gün önce** "yarın şu üyelere hatırlatma gidecek, hesabı güncel tutun" e-postası alır (bkz.
    `sandik/utils/manager_reminder.py`). Tercih sandık başınadır: açık olduğu sandıkların kimlikleri
    liste olarak tutulur. **Varsayılan kapalıdır** (anahtar yok = boş liste).
    """
    SANDIK_IDS_KEY = "manager_reminder_sandik_ids"


class SandikBackupPreference:
    """**Entity değildir**: `WebUser.preferences` Json'undaki sandık yedeği e-postası anahtarları.

    Sandıkta yönetici yetkisi olan kişi isterse sandığın yedeği (Excel + SQL, `sandik/backup/sandik_backup.py`)
    e-postasına gelir (`sandik/utils/sandik_backup_email.py`). Tercih sandık başınadır ve sıklığı kişi seçer:
    her gün ya da her ay. **Varsayılan kapalıdır.**

    - `KEY`: `{"<sandık kimliği>": "daily" | "monthly"}` (Json anahtarları metindir).
    - `SENT_KEY`: `{"<sandık kimliği>": "YYYY-MM-DD"}`, son gönderildiği gün. Mükerrer engeli budur: günlükte o gün,
      aylıkta o ay gönderildiyse gönderilmez. Gecelik görev bir gece çalışmazsa sonraki gece telafi eder.
    """
    KEY = "sandik_backup"
    SENT_KEY = "sandik_backup_sent"

    OFF = "off"
    DAILY = "daily"
    MONTHLY = "monthly"

    strings = {
        OFF: "Gönderilmesin",
        DAILY: "Her gün",
        MONTHLY: "Her ay",
    }

    @classmethod
    def is_valid(cls, frequency):
        return frequency in cls.strings

    @classmethod
    def is_due(cls, frequency, last_sent, today):
        """Bugün gönderilmeli mi? `last_sent` son gönderim günü ("YYYY-MM-DD") ya da `None`."""
        if frequency == cls.DAILY:
            return last_sent != today.isoformat()
        if frequency == cls.MONTHLY:
            return not last_sent or last_sent[:7] != today.isoformat()[:7]
        return False


class NotificationEmailPreference:
    """**Entity değildir**: `WebUser.preferences` Json'undaki "site bildirimleri e-postayla da gelsin" anahtarı.

    Açıksa siteye düşen her bildirim (`general/db.py` → `create_notification`) kişiye ayrıca e-postayla
    gönderilir (bkz. `sandik/utils/notification_email.py`). **Varsayılan kapalıdır** (anahtar yok = kapalı);
    yalnızca `True` açık sayılır, elle bozulmuş bir değer kapalıdır.
    """
    KEY = "notification_email"


class Log(db.Entity):
    id = PrimaryKey(int, auto=True)
    web_user_ref = Required(WebUser, reverse='created_logs_set')
    time = Required(datetime, default=lambda: datetime.now())
    type = Required(int)
    special_type = Optional(str)
    detail = Optional(str, 1000)
    logged_bank_account_ref = Optional('BankAccount')
    logged_retracted_ref = Optional('Retracted')
    logged_contribution_ref = Optional('Contribution')
    logged_installment_ref = Optional('Installment')
    logged_debt_ref = Optional('Debt')
    logged_sub_receipt_ref = Optional('SubReceipt')
    logged_piece_of_debt_ref = Optional('PieceOfDebt')
    logged_bank_transaction_ref = Optional(BankTransaction)
    logged_money_transaction_ref = Optional(MoneyTransaction)
    logged_share_ref = Optional(Share)
    logged_member_ref = Optional(Member)
    logged_sandik_ref = Optional('Sandik')
    logged_website_transaction_ref = Optional('WebsiteTransaction')
    logged_sms_package_ref = Optional('SmsPackage')
    logged_web_user_ref = Optional(WebUser, reverse='logs_set')
    logged_sandik_authority_type_ref = Optional('SandikAuthorityType')
    logged_trust_relationship_ref = Optional('TrustRelationship')
    logged_sandik_rule_ref = Optional('SandikRule')

    class TYPE:
        CREATE = 1
        UPDATE = 2
        DELETE = 3
        OTHER = 5

        @classmethod
        def print_attributes(cls, searched_value, class_in_search=None, parent_name=""):
            if class_in_search is None:
                class_in_search = cls
            for key, value in class_in_search.__dict__.items():
                if value == searched_value:
                    return parent_name + key
                if inspect.isclass(value):
                    ret = cls.print_attributes(class_in_search=value, searched_value=searched_value,
                                               parent_name=parent_name + key + ".")
                    if ret:
                        return ret
            return None

        class WEB_USER:
            first, last = 100, 199
            UPDATE = first + 2
            CONFIRM = first + 11
            BLOCK = first + 12
            REGISTER = first + 13
            PASSWORD_RESET = first + 21

        class SANDIK:
            first, last = 200, 299
            UPDATE = first + 2
            APPLY_FOR_MEMBERSHIP = first + 11
            CONFIRM_MEMBERSHIP_APPLICATION = first + 12
            REJECT_MEMBERSHIP_APPLICATION = first + 13

        class TRUST_RELATIONSHIP:
            first, last = 300, 399
            CREATE = first + 1
            REJECT = first + 12
            ACCEPT = first + 13
            CANCEL = first + 14
            REMOVE = first + 15

        class SUB_RECEIPT:
            first, last = 400, 499
            CREATE = first + 1
            DELETE = first + 3

        class MONEY_TRANSACTION:
            first, last = 500, 599
            CREATE = first + 1
            DELETE = first + 3
            SIGN_FULLY_DISTRIBUTED = first + 11

        class DEBT:
            first, last = 600, 699
            CREATE = first + 1
            DELETE = first + 3

        class INSTALLMENT:
            first, last = 700, 799
            CREATE = first + 1
            DELETE = first + 3

        class PIECE_OF_DEBT:
            first, last = 800, 899
            CREATE = first + 1
            DELETE = first + 3

        class CONTRIBUTION:
            first, last = 900, 999
            CREATE = first + 1
            DELETE = first + 3

        class BANK_ACCOUNT:
            first, last = 1000, 1099
            CREATE = first + 1
            UPDATE = first + 2
            DELETE = first + 3

        class SANDIK_AUTHORITY_TYPE:
            first, last = 1100, 1199
            CREATE = first + 1
            DELETE = first + 3
            ADD_AUTHORIZED = first + 11
            REMOVE_AUTHORIZED = first + 13

        class SHARE:
            first, last = 1200, 1299
            CREATE = first + 1
            UPDATE = first + 2

        class MEMBER:
            first, last = 1300, 1399
            CREATE = first + 1
            UPDATE = first + 2
            UPDATE_PREFERENCES = first + 11

        class SMS_PACKAGE:
            first, last = 1400, 1499
            CREATE = first + 1

        class SANDIK_RULE:
            first, last = 1500, 1599
            CREATE = first + 1
            UPDATE = first + 2
            DELETE = first + 3

        class RETRACTED:
            first, last = 1600, 1699
            CREATE = first + 1
            DELETE = first + 3

        class WEBSITE_TRANSACTION:
            first, last = 1700, 1799
            CREATE = first + 1
            DELETE = first + 3

        class DEBT_REQUEST:
            first, last = 1800, 1899
            CREATE = first + 1
            UPDATE_SETTINGS = first + 2
            APPROVE = first + 11
            REJECT = first + 12
            CANCEL = first + 13
            REOPEN = first + 14  # onaylandığı para işlemi silindi, talep yeniden beklemede

        class LOG_LEVEL:
            first, last = 10000, 10099
            INFO = first + 11
            WARNING = first + 12
            ERROR = first + 13
            CRITICAL = first + 14


class Sandik(db.Entity):
    id = PrimaryKey(int, auto=True)
    name = Required(str)
    contribution_amount = Required(Decimal, default=0)
    is_active = Required(bool, default=True)
    date_of_opening = Required(date, default=lambda: date.today())
    applicant_web_users_set = Set(WebUser)
    detail = Optional(str, 1000)
    logs_set = Set(Log)
    bank_accounts_set = Set('BankAccount')
    members_set = Set(Member)
    sandik_authority_types_set = Set('SandikAuthorityType')
    sms_packages_set = Set('SmsPackage')
    type = Required(int)
    sandik_rules_set = Set('SandikRule')
    # Sandığın para birimi. `default` şart: yedekten geri yüklemede eski yedeklerde bu anahtar
    # bulunmaz ve `restore_table` yalnızca JSON'daki alanları verir (bkz. backup/db.py).
    currency = Required(int, default=money.Currency.DEFAULT)
    # Tek elemanlıdır (DebtRequestSettings.sandik_ref unique); Set olması yedekleme kolaylığı içindir.
    debt_request_settings_set = Set('DebtRequestSettings')

    class TYPE:
        CLASSIC = 1
        WITH_TRUST_RELATIONSHIP = 2

        strings = {CLASSIC: "Klasik sistem", WITH_TRUST_RELATIONSHIP: "Güven bağlı sistem"}

    # Para birimi tablosu `utils/money.py`dedir; buradaki takma ad `TYPE` ile aynı kalıpta
    # (`Sandik.CURRENCY.TRY`, `Sandik.CURRENCY.strings`) kullanılabilsin diyedir.
    CURRENCY = money.Currency

    def is_type_with_trust_relationship(self):
        return self.type == self.TYPE.WITH_TRUST_RELATIONSHIP

    def is_type_classic(self):
        return self.type == self.TYPE.CLASSIC

    def type_str(self):
        return self.TYPE.strings.get(self.type, "UNKNOWN")

    def currency_str(self):
        return money.name_of(self.currency)

    def currency_symbol(self):
        return money.symbol_of(self.currency)

    def unit(self):
        """Para biriminin en küçük parçası: TL'de 1 ₺, altında 0,1 gr.

        Sandıktaki bütün tutarlar bunun katı olmalıdır; taksite bölme ve borç paylarının dağıtımı
        da bu değere göre yapılır.
        """
        return money.unit_of(self.currency)

    def currency_places(self):
        """Birimin gerektirdiği en az ondalık basamak sayısı; JS tarafı da bunu kullanır."""
        return money.places_of(self.currency)

    def amount_str(self, amount):
        return money.format_amount(amount, currency=self.currency)

    def get_active_members(self):
        return self.members_set.filter(lambda m: m.is_active)

    def get_debt_request_settings(self):
        """Borç talebi ayarları; özellik hiç açılmamışsa None."""
        return self.debt_request_settings_set.select().first()

    def is_debt_request_enabled(self):
        settings = self.get_debt_request_settings()
        return bool(settings and settings.is_enabled)

    def waiting_debt_requests_count(self):
        return select(r for r in DebtRequest
                      if r.member_ref.sandik_ref == self and r.status == DebtRequest.STATUS.WAITING).count()

    def get_shares(self, all_shares=False, is_active=True):
        if all_shares:
            return select(s for s in Share if s.member_ref.sandik_ref == self)
        return select(s for s in Share if s.is_active == is_active and s.member_ref.sandik_ref == self)

    def shares_count(self, all_shares=False, is_active=True):
        return self.get_shares(all_shares=all_shares, is_active=is_active).count()

    def transactions_count(self):
        contribution_count = select(c for c in Contribution if c.share_ref.member_ref.sandik_ref == self).count()
        debt_count = select(d for d in Debt if d.share_ref.member_ref.sandik_ref == self).count()
        installment_count = select(i for i in Installment if i.share_ref.member_ref.sandik_ref == self).count()
        return contribution_count + debt_count + installment_count

    def sum_of_paid_installments(self):
        return select(sr.amount for sr in SubReceipt if
                      sr.installment_ref and sr.money_transaction_ref.member_ref.sandik_ref == self).sum()

    def sum_of_contributions(self):
        # Aktif üyelerin `Member.sum_of_paid_contributions()` toplamıdır; üye başına iki alt sorgu
        # (MySQL'de ~200 ms) yerine düz iki sorguyla hesaplanır. Son durum (`get_final_status`) da
        # buradan geçtiği için birçok sayfayı etkiler.
        return select(
            sr.amount for sr in SubReceipt
            if sr.contribution_ref and sr.money_transaction_ref.member_ref.sandik_ref == self
            and sr.money_transaction_ref.member_ref.is_active and sr.money_transaction_ref.is_type_revenue()
        ).sum() - select(
            sr.amount for sr in SubReceipt
            if sr.contribution_ref and sr.money_transaction_ref.member_ref.sandik_ref == self
            and sr.money_transaction_ref.member_ref.is_active and sr.money_transaction_ref.is_type_expense()
        ).sum()

    def sum_of_debts(self):
        return select(sr.amount for sr in SubReceipt if
                      sr.debt_ref and sr.money_transaction_ref.member_ref.sandik_ref == self).sum()

    def get_final_status(self):
        c = self.sum_of_contributions()
        d = self.sum_of_debts()
        i = self.sum_of_paid_installments()
        u = self.total_of_undistributed_amount()
        result = c - d + i + u
        return result

    def has_application(self):
        return self.applicant_web_users_set.count() > 0

    def total_of_undistributed_amount(self):
        # çalışmıyor
        # return select(member.total_of_undistributed_amount() for member in self.get_active_members()).sum()
        # çalışıyor ama güzel bir çözüm değil
        # return sum([member.total_of_undistributed_amount() for member in self.get_active_members()])
        return select(
            mt.get_undistributed_amount() for mt in MoneyTransaction if
            mt.member_ref.sandik_ref == self and mt.member_ref.is_active and
            mt.type == MoneyTransaction.TYPE.REVENUE and mt.is_fully_distributed is False
        ).sum()


class TrustRelationship(db.Entity):
    id = PrimaryKey(int, auto=True)
    status = Required(int)
    time = Required(datetime, default=lambda: datetime.now())
    logs_set = Set(Log)
    requester_member_ref = Required(Member, reverse='requested_trust_relationships_set')
    receiver_member_ref = Required(Member, reverse='received_trust_relationships_set')

    class STATUS:
        WAITING = 1
        REJECTED = 2
        ACCEPTED = 3
        CANCELLED = 4

    def other_member(self, whose) -> Member:
        if isinstance(whose, Member):
            if whose not in [self.receiver_member_ref, self.requester_member_ref]:
                raise Exception("gönderilen sandık üyesi güven bağının taraflarından değil")
            return self.requester_member_ref if self.receiver_member_ref == whose else self.receiver_member_ref
        elif isinstance(whose, WebUser):
            if whose not in [self.receiver_member_ref.web_user_ref, self.requester_member_ref.web_user_ref]:
                raise Exception("gönderilen site kullanıcısı güven bağının taraflarından değil")
            return self.requester_member_ref if self.receiver_member_ref.web_user_ref == whose else self.receiver_member_ref
        else:
            raise Exception("whose 'Member' veya 'WebUser' türünde olmalı")

    def is_accepted(self):
        return self.status == TrustRelationship.STATUS.ACCEPTED

    def is_waiting(self):
        return self.status == TrustRelationship.STATUS.WAITING


class BankAccount(db.Entity):
    id = PrimaryKey(int, auto=True)
    title = Required(str)
    holder = Optional(str)
    iban = Required(str)
    logs_set = Set(Log)
    web_user_ref = Optional(WebUser)
    sandik_ref = Optional(Sandik)
    bank_transactions_set = Set(BankTransaction)
    is_primary = Required(bool)

    def get_iban_string(self):
        return f"TR{self.iban[0:2]} {self.iban[2:6]} {self.iban[6:10]} {self.iban[10:14]} {self.iban[14:18]} {self.iban[18:22]} {self.iban[22:24]}"

    def before_insert(self):
        # TODO test et: Aynı kullanıcının veya sandığın aynı anca sadece bir tane primary (öncelikli) banka hesabı
        #  olabilir
        if self.is_primary and BankAccount.get(is_primary=True,
                                               web_user_ref=self.web_user_ref, sandik_ref=self.sandik_ref):
            from sandik.general.exceptions import ThereIsAlreadyPrimaryBankAccount
            raise ThereIsAlreadyPrimaryBankAccount("Daha önce varsayılan (birincil) banka hesabı oluşturulmuş.")


class SandikAuthorityType(db.Entity):
    id = PrimaryKey(int, auto=True)
    name = Required(str)
    is_admin = Required(bool, default=False)
    can_read = Required(bool, default=False)
    can_write = Required(bool, default=False)
    logs_set = Set(Log)
    web_users_set = Set(WebUser)
    sandik_ref = Required(Sandik)
    # TODO Aynı sandıkta bir kullanıcının bir yetkisi olabilir
    # TODO before_update acaba Set'e eleman eklenirken de çalışıyor mu???


class Contribution(db.Entity):
    id = PrimaryKey(int, auto=True)
    amount = Required(Decimal)
    term = Required(str)
    is_fully_paid = Required(bool, default=False)
    logs_set = Set(Log)
    share_ref = Required(Share)
    sub_receipts_set = Set('SubReceipt')

    @property
    def member_ref(self):
        return self.share_ref.member_ref

    @property
    def sandik_ref(self):
        return self.member_ref.sandik_ref

    def get_amount(self):
        return abs(self.amount)

    def get_paid_amount(self):
        return select(sr.amount for sr in self.sub_receipts_set).sum()

    def get_unpaid_amount(self):
        return self.get_amount() - self.get_paid_amount()

    def get_paid_amount_in_memory(self):
        """`get_paid_amount` ile aynı değer, ama ayrı bir SUM sorgusu atmadan.

        `get_paid_amount` Pony sorgularının içinde de çağrıldığı (SQL'e çevrildiği) için gövdesi tek
        bir `select` ifadesi kalmak zorunda; listede her satır için çağrılınca da satır başına bir
        sorgu gider. Bu eşi tahsilatları (`sub_receipts_set`) bellekteki koleksiyondan toplar:
        liste `prefetch(Contribution.sub_receipts_set)` ile çekildiyse hiç sorgu atmaz, çekilmediyse
        Pony koleksiyonu tek sorguyla yükler. Pony koleksiyonu oturumdaki değişikliklerle eşit tuttuğu
        için sonuç her zaman `get_paid_amount` ile aynıdır. **Sorgu (lambda) içinde kullanılamaz.**
        """
        return sum_of_amounts(self.sub_receipts_set)

    def get_unpaid_amount_in_memory(self):
        return self.get_amount() - self.get_paid_amount_in_memory()

    def recalculate_is_fully_paid(self):
        unpaid_amount = self.get_unpaid_amount()
        if unpaid_amount == 0:
            self.is_fully_paid = True
        elif unpaid_amount > 0:
            self.is_fully_paid = False
        else:
            rollback()
            from sandik.utils.exceptions import UnexpectedValue
            raise UnexpectedValue("ERRCODE: 0010, MSG: Site yöneticisi ile iletişime geçerek ERRCODE'u söyleyiniz.")

    def to_extended_dict(self, **kwargs):
        ret = self.to_dict(**kwargs)
        ret["paid_amount"] = self.get_paid_amount()
        ret["unpaid_amount"] = self.get_unpaid_amount()
        return ret


class Debt(db.Entity):
    id = PrimaryKey(int, auto=True)
    amount = Required(Decimal)
    installments_set = Set('Installment')
    number_of_installment = Required(int)
    starting_term = Required(str)
    due_term = Required(str)
    sub_receipt_ref = Required('SubReceipt')
    logs_set = Set(Log)
    share_ref = Required(Share)
    piece_of_debts_set = Set('PieceOfDebt')

    @property
    def member_ref(self):
        return self.share_ref.member_ref

    @property
    def sandik_ref(self):
        return self.member_ref.sandik_ref

    def get_paid_amount(self):
        return select(i.get_paid_amount() for i in self.installments_set).sum()

    def get_unpaid_amount(self):
        return self.amount - self.get_paid_amount()

    def get_paid_amount_in_memory(self):
        """`get_paid_amount` ile aynı; bkz. `Contribution.get_paid_amount_in_memory`.
        Sorgusuz çalışması için `prefetch(Debt.installments_set, Installment.sub_receipts_set)`."""
        return builtins.sum((i.get_paid_amount_in_memory() for i in self.installments_set), Decimal(0))

    def get_unpaid_amount_in_memory(self):
        return self.amount - self.get_paid_amount_in_memory()

    def update_pieces_of_debt(self):
        paid_amount = self.get_paid_amount()
        total_amount = self.amount

        if paid_amount == 0:
            for piece in self.piece_of_debts_set:
                piece.paid_amount = 0
        elif paid_amount == total_amount:
            for piece in self.piece_of_debts_set:
                piece.paid_amount = piece.amount
        else:
            # "En büyük küsurat" yöntemiyle oransal dağıtım. Adım, para biriminin en küçük
            # parçasıdır (TL'de 1 ₺, altında 0,1 gr); eskiden sabit 1 birim kullanılıyordu ve
            # küsuratlı ödemelerde toplam tutmayıp ERR U-POD-02 fırlatıyordu.
            unit = self.share_ref.member_ref.sandik_ref.unit()

            distribution_info = []
            # Adım 1 & 2: Oransal payları ve bunların birimin katına inen kısmını bul
            for piece in self.piece_of_debts_set:
                exact_share = paid_amount * (piece.amount / total_amount)
                base_share = money.floor_to_unit(exact_share, unit)

                # Veritabanı nesnesini ve hesapları geçici bir listede tutuyoruz
                distribution_info.append({
                    'piece': piece,
                    'share': base_share,
                    'remainder': exact_share - base_share
                })

            # Adım 3: Şu ana kadar dağıtılan miktarı ve kalanı bul
            distributed_amount = sum(item['share'] for item in distribution_info)
            remaining_units = int((paid_amount - distributed_amount) / unit)

            # Adım 4: Küsuratları büyükten küçüğe sırala
            distribution_info.sort(key=lambda x: x['remainder'], reverse=True)

            # Adım 5: Kalan ödemeyi küsuratı en büyük olanlara birer parça dağıt
            for i in range(remaining_units):
                distribution_info[i]['share'] += unit

            # Adım 6: Birimden küçük artık yalnızca ödemenin kendisi birimin katı değilken
            # oluşur (eski kayıtlar). Toplamın ödemeye tam eşit olması şart olduğu için bu
            # artık, küsuratı en büyük paya eklenir.
            residue = paid_amount - sum(item['share'] for item in distribution_info)
            if residue:
                distribution_info[0]['share'] += residue

            # Adım 7: Hesaplanan değerleri asıl nesnelere (veritabanına) kaydet
            for i, item in enumerate(distribution_info):
                piece = item['piece']
                piece.paid_amount = item['share']
                distribution_info[i]['piece'] = piece.id

        if select(pod.amount for pod in self.piece_of_debts_set).sum() != self.amount:
            raise Exception("ERR U-POD-01: Sistem yöneticisiyle iletişime geçiniz")

        if select(pod.paid_amount for pod in self.piece_of_debts_set).sum() != self.get_paid_amount():
            raise Exception("ERR U-POD-02: Sistem yöneticisiyle iletişime geçiniz")

    def get_unpaid_installments(self):
        return select(i for i in self.installments_set if not i.is_fully_paid)

    def to_extended_dict(self, **kwargs):
        ret = self.to_dict(**kwargs)
        ret["paid_amount"] = self.get_paid_amount()
        ret["unpaid_amount"] = self.get_unpaid_amount()
        ret["share_order_of_member"] = self.share_ref.share_order_of_member
        return ret


class Installment(db.Entity):
    id = PrimaryKey(int, auto=True)
    amount = Required(Decimal)
    term = Required(str)
    is_fully_paid = Required(bool, default=False)
    debt_ref = Required(Debt)
    sub_receipts_set = Set('SubReceipt')
    logs_set = Set(Log)

    @property
    def share_ref(self):
        return self.debt_ref.share_ref

    @property
    def member_ref(self):
        return self.share_ref.member_ref

    @property
    def sandik_ref(self):
        return self.member_ref.sandik_ref

    def get_paid_amount(self):
        return select(sr.amount for sr in self.sub_receipts_set).sum()

    def get_unpaid_amount(self):
        return self.amount - self.get_paid_amount()

    def get_paid_amount_in_memory(self):
        """`get_paid_amount` ile aynı; bkz. `Contribution.get_paid_amount_in_memory`."""
        return sum_of_amounts(self.sub_receipts_set)

    def get_unpaid_amount_in_memory(self):
        return self.amount - self.get_paid_amount_in_memory()

    def recalculate_is_fully_paid(self):
        unpaid_amount = self.get_unpaid_amount()
        if unpaid_amount == 0:
            self.is_fully_paid = True
        elif unpaid_amount > 0:
            self.is_fully_paid = False
        else:
            rollback()
            from sandik.utils.exceptions import UnexpectedValue
            raise UnexpectedValue("ERRCODE: 0011, MSG: Site yöneticisi ile iletişime geçerek ERRCODE'u söyleyiniz.")

    def get_installment_no(self):
        # Sıralama bellekte yapılır: borcun taksitleri önceden yüklendiyse (prefetch) sorgu atılmaz.
        installments = sorted(self.debt_ref.installments_set, key=lambda i: i.term)
        return installments.index(self) + 1


class SubReceipt(db.Entity):
    """TODO - Bir SubReceipt aynı anda Contribution, Debt veya Installment'ten biriyle ilişkili olmak zorundadır. Daha az veya daha fazlası olamaz."""
    id = PrimaryKey(int, auto=True)
    amount = Required(Decimal)
    is_auto = Required(bool)
    expense_retracted_ref = Optional('Retracted', reverse='expense_sub_receipt_ref')
    revenue_retracted_ref = Optional('Retracted', reverse='revenue_sub_receipt_ref')
    contribution_ref = Optional(Contribution)
    installment_ref = Optional(Installment)
    debt_ref = Optional(Debt)
    money_transaction_ref = Required(MoneyTransaction)
    logs_set = Set(Log)
    share_ref = Optional(Share)
    creation_time = Required(datetime, default=lambda: datetime.now())

    @property
    def member_ref(self):
        return self.money_transaction_ref.member_ref

    @property
    def sandik_ref(self):
        return self.member_ref.sandik_ref

    def before_insert(self):
        # TODO test et
        counter = 0
        for ref in [self.contribution_ref, self.installment_ref, self.debt_ref,
                    self.revenue_retracted_ref, self.expense_retracted_ref]:
            if ref:
                counter += 1
        if counter != 1:
            rollback()
            raise Exception("ERRCODE: 0012, MSG: Site yöneticisi ile iletişime geçerek ERRCODE'u söyleyiniz.")

    def after_insert(self):
        # TODO test et
        if self.contribution_ref:
            self.contribution_ref.recalculate_is_fully_paid()

        if self.installment_ref:
            self.installment_ref.recalculate_is_fully_paid()
            if self.money_transaction_ref.member_ref.sandik_ref.is_type_with_trust_relationship():
                self.installment_ref.debt_ref.update_pieces_of_debt()

        # TODO test et: 4 işlem tipi için de dene
        self.money_transaction_ref.recalculate_is_fully_distributed()


class Notification(db.Entity):
    id = PrimaryKey(int, auto=True)
    web_user_ref = Optional(WebUser)
    title = Required(str)
    text = Required(str)
    url = Optional(str)
    creation_time = Required(datetime, default=lambda: datetime.now())
    reading_time = Optional(datetime)


class EmailQueue(db.Entity):
    """Gönderilmeyi bekleyen e-posta (bkz. `sandik/utils/email_queue.py`).

    E-posta isteğin içinde SMTP'ye çıkmaz: aynı veritabanı işleminde bu tabloya yazılır (istek geri alınırsa
    e-posta da kaybolur), yanıt gittikten sonra web işçisi ya da gecelik iş gönderir. Alıcıyla ilişki
    kurulmaz: kullanıcı silinse de satır gönderilebilir, yedeğe de girmez.
    """
    id = PrimaryKey(int, auto=True)
    to_address = Required(str)
    subject = Required(str, 1000)
    html = Required(LongStr)
    source = Optional(str, 100)
    status = Required(int, default=1)
    attempts = Required(int, default=0)
    creation_time = Required(datetime, default=lambda: datetime.now())
    next_try_time = Required(datetime, default=lambda: datetime.now())
    claimed_time = Optional(datetime)
    sent_time = Optional(datetime)
    last_error = Optional(str, 1000)
    composite_index(status, next_try_time)

    class STATUS:
        PENDING = 1  # sırada (ya da tekrar denenecek)
        SENDING = 2  # bir süreç aldı, gönderiyor
        SENT = 3
        FAILED = 4  # deneme hakkı bitti

        strings = {PENDING: "Sırada", SENDING: "Gönderiliyor", SENT: "Gönderildi", FAILED: "Gönderilemedi"}


class PieceOfDebt(db.Entity):
    id = PrimaryKey(int, auto=True)
    logs_set = Set(Log)
    member_ref = Required(Member)
    debt_ref = Required(Debt)
    amount = Required(Decimal)
    paid_amount = Required(Decimal, default=0)

    def get_unpaid_amount(self):
        return self.amount - self.paid_amount

    def before_insert(self):
        # TODO test et
        if self.member_ref.get_balance() < self.amount:
            raise Exception("ERRCODE: 0018, " \
                            "MSG: Beklenmedik bir hata ile karşılaşıldı. " \
                            "Düzeltilmesi için lütfen site yöneticisi ile iletişime geçerek ERRCODE'u söyleyiniz.")


class Retracted(db.Entity):
    id = PrimaryKey(int, auto=True)
    amount = Required(Decimal)
    logs_set = Set(Log)
    expense_sub_receipt_ref = Required(SubReceipt, reverse='expense_retracted_ref')
    revenue_sub_receipt_ref = Required(SubReceipt, reverse='revenue_retracted_ref')

    @property
    def member_ref(self):
        return self.expense_sub_receipt_ref.member_ref

    @property
    def sandik_ref(self):
        return self.member_ref.sandik_ref


class SmsPackage(db.Entity):
    id = PrimaryKey(int, auto=True)
    text = Required(str)
    header = Required(str)
    type = Required(int)
    status = Required(int, default=1)
    web_users_set = Set(WebUser)
    external_api_task_id = Optional(str)
    logs_set = Set(Log)
    sandik_ref = Optional(Sandik)

    class TYPE:
        class SANDIK:
            THERE_IS_UNCONFIRMED_TRUST_RELATIONSHIP_REQUEST = 101

        strings = {SANDIK.THERE_IS_UNCONFIRMED_TRUST_RELATIONSHIP_REQUEST: "Bekleyen güven bağı isteğiniz var"}

    class STATUS:
        SMS_PACKAGE_CREATED = 1

    DYNAMIC_FIELDS = ['{name_surname}']

    def is_n_to_n(self):
        for field in self.DYNAMIC_FIELDS:
            if field in self.text:
                return True
        return False


class SandikRule(db.Entity):
    id = PrimaryKey(int, auto=True)
    sandik_ref = Required(Sandik)
    type = Required(int)
    order = Required(int)
    condition_formula = Optional(str)
    value_formula = Required(str)
    logs_set = Set(Log)

    def parse_formula(self, formula, **kwargs):
        formula_without_variables = ""
        formula = formula.replace(' ', '')

        variable_functions = self.FORMULA_VARIABLE.functions

        i = 0
        while i < len(formula):
            # Değişken tespiti
            if formula[i] == "{":
                variable = formula[i + 1:].split("}")[0]
                value = variable_functions[variable](**kwargs)
                formula_without_variables += str(value)
                i += 1 + len(variable) + 1
                continue

            formula_without_variables += formula[i]
            i += 1

        return formula_without_variables

    def calculate_formula(self, formula, **kwargs):
        parsed_formula = self.parse_formula(formula=formula, **kwargs)
        # ExprTk ile aynı sonucu veren saf Python hesaplayıcı (bkz. `utils/formula.py`); sonuç float'tır.
        result = evaluate_formula_expression(parsed_formula or "1")
        return result

    def evaluate_condition_formula(self, **kwargs):
        return self.calculate_formula(formula=self.condition_formula, **kwargs)

    def evaluate_value_formula(self, **kwargs):
        return self.calculate_formula(formula=self.value_formula, **kwargs)

    @classmethod
    def variables_of_type(cls, rule_type):
        """Kural türünde kullanılabilecek değişkenler.

        Borç limiti hisse için hesaplanır (aidat ve üyelik süresi bilinir), taksit kuralı yalnızca borç miktarıyla,
        hisse kuralı hiçbir değişkenle. Başka türde kullanılan değişkenin değeri yoktur ve kural ilk kullanıldığında
        hata verirdi; bu yüzden kural eklenirken reddedilir (`sandik/utils.py -> add_sandik_rule_to_sandik`).
        """
        variable = cls.FORMULA_VARIABLE
        return {
            cls.TYPE.MAX_AMOUNT_OF_DEBT: (variable.TOTAL_AMOUNT_OF_CONTRIBUTION_PAID_BY_THE_MEMBER,
                                          variable.TOTAL_AMOUNT_OF_CONTRIBUTION_PAID_BY_THE_SHARE,
                                          variable.MEMBERSHIP_MONTHS),
            cls.TYPE.MAX_NUMBER_OF_INSTALLMENT: (variable.AMOUNT_OF_DEBT,),
            cls.TYPE.MAX_NUMBER_OF_SHARE: (),
        }.get(int(rule_type), ())

    class TYPE:
        MAX_AMOUNT_OF_DEBT = 1
        MAX_NUMBER_OF_INSTALLMENT = 2
        MAX_NUMBER_OF_SHARE = 3

        strings = {
            MAX_AMOUNT_OF_DEBT: "Alınabilecek en fazla borç miktarı",
            MAX_NUMBER_OF_INSTALLMENT: "Borç miktarına göre yapılabilecek en fazla taksit sayısı",
            MAX_NUMBER_OF_SHARE: "En fazla açılabilecek hisse sayısı",
        }

    class FORMULA_TYPE:
        CONDITION = "condition"
        VALUE = "value"

        strings = {
            VALUE: VALUE,
            CONDITION: CONDITION,
        }

    class FORMULA_VARIABLE:
        TOTAL_AMOUNT_OF_CONTRIBUTION_PAID_BY_THE_MEMBER = "uye_toplam_aidat"
        TOTAL_AMOUNT_OF_CONTRIBUTION_PAID_BY_THE_SHARE = "hisse_toplam_aidat"
        AMOUNT_OF_DEBT = "borc-miktari"
        MEMBERSHIP_MONTHS = "uyelik_ay"

        strings = {
            TOTAL_AMOUNT_OF_CONTRIBUTION_PAID_BY_THE_MEMBER: "Üyenin ödediği toplam aidat miktarı",
            TOTAL_AMOUNT_OF_CONTRIBUTION_PAID_BY_THE_SHARE: "Hisse için ödenen toplam aidat miktarı",
            AMOUNT_OF_DEBT: "Borç miktarı",
            MEMBERSHIP_MONTHS: "Üyelik süresi (ay)",
        }

        functions = {
            "TEMPLATE": lambda whose=None, amount=None: print(),
            TOTAL_AMOUNT_OF_CONTRIBUTION_PAID_BY_THE_MEMBER: lambda whose=None,
                                                                    amount=None: whose.total_amount_of_paid_contribution(),
            TOTAL_AMOUNT_OF_CONTRIBUTION_PAID_BY_THE_SHARE: lambda whose=None,
                                                                   amount=None: whose.total_amount_of_paid_contribution(),
            AMOUNT_OF_DEBT: lambda whose=None, amount=None: amount,
            MEMBERSHIP_MONTHS: lambda whose=None, amount=None: (
                whose.member_ref if isinstance(whose, Share) else whose).membership_months(),
        }

    class ARITHMETIC_OPERATOR:
        ADDITION = "+"
        EXTRACTION = "-"
        MULTIPLICATION = "*"
        DIVISION = "/"

        strings = {
            ADDITION: ADDITION,
            EXTRACTION: EXTRACTION,
            MULTIPLICATION: MULTIPLICATION,
            DIVISION: DIVISION,
        }

    class COMPARISON_OPERATOR:
        LT = "<"
        LE = "<="
        EQ = "=="
        GE = ">="
        GT = ">"

        strings = {
            LT: LT,
            LE: LE,
            EQ: EQ,
            GE: GE,
            GT: GT,
        }


class WebsiteTransaction(db.Entity):
    id = PrimaryKey(int, auto=True)
    payer = Optional(str)
    amount = Required(Decimal)
    type = Required(int)
    category = Required(str)
    logs_set = Set(Log)
    web_user_ref = Optional(WebUser)
    date = Required(date)
    detail = Optional(str)

    class TYPE:
        REVENUE = 0  # GELİR
        EXPENSE = 1  # GİDER

        strings = {REVENUE: "Para girişi", EXPENSE: "Para çıkışı"}

    def get_payer_name(self, is_hidden=True):
        if is_hidden:
            if self.web_user_ref:
                # return self.web_user_ref.id
                return " ".join([w[0] + "***" for w in self.web_user_ref.name_surname.split(" ")])
            elif self.payer:
                return " ".join([w[0] + "***" for w in self.payer.split(" ")])
            else:
                return "-"
        else:
            return self.web_user_ref.name_surname if self.web_user_ref else self.payer


class DebtRequest(db.Entity):
    """Üyenin sitedeki "Borç iste" sohbetinden gönderdiği borç talebi.

    Talep **para hareketi değildir**: yönetici onaylayana kadar sandığın hesabına hiçbir şey yazılmaz. Onayda
    normal bir para çıkışı (`MoneyTransaction`) ve borç(lar) oluşturulur, talep o işleme bağlanır.
    Sıra, öneri ve kasa tahmini `sandik/debt_request/utils.py`dedir.
    """
    id = PrimaryKey(int, auto=True)
    member_ref = Required(Member)
    amount = Required(Decimal)
    number_of_installment = Required(int)
    needed_date = Required(date)  # üyenin "ne zamana lazım" cevabı
    status = Required(int)
    note = Optional(str, 500)
    creation_time = Required(datetime, default=lambda: datetime.now())
    created_by_ref = Required(WebUser, reverse='created_debt_requests_set')
    resolved_time = Optional(datetime)
    resolved_by_ref = Optional(WebUser, reverse='resolved_debt_requests_set')
    resolution_note = Optional(str, 500)
    money_transaction_ref = Optional(MoneyTransaction)

    class STATUS:
        WAITING = 1
        APPROVED = 2  # borç verildi ve sandığa işlendi
        REJECTED = 3
        CANCELLED = 4  # üye vazgeçti

        strings = {WAITING: "Bekliyor", APPROVED: "Verildi", REJECTED: "Reddedildi", CANCELLED: "İptal edildi"}

    @property
    def sandik_ref(self):
        return self.member_ref.sandik_ref

    def status_str(self):
        return self.STATUS.strings.get(self.status, "?")

    def is_waiting(self):
        return self.status == self.STATUS.WAITING


class DebtRequestSettings(db.Entity):
    """Sandık başına borç talebi ayarları. Kayıt yoksa özellik o sandıkta **kapalıdır**.

    Ayrı bir tablo olmasının sebebi şema taşıması gerektirmemesidir: Pony eksik tabloyu kendisi oluşturur,
    `Sandik` tablosuna sütun eklenmez (sütun bu tarafta, `sandik_ref`dedir).
    """
    id = PrimaryKey(int, auto=True)
    sandik_ref = Required(Sandik, unique=True)
    is_enabled = Required(bool, default=False)
    # Yeni üyenin borç talep edebilmesi için geçmesi gereken üyelik süresi (ay).
    wait_months = Required(int, default=3)


# Bağlantı hedefi tek yerden üretilir: `db.bind()` ile taşımaların farklı veritabanına bakması,
# "taşıma çalıştı ama uygulama hâlâ eski şemayı görüyor" gibi hatalara yol açardı.
DATABASE_PROVIDER, DATABASE_PARAMS = migrations.database_target_from_env()

db.bind(provider=DATABASE_PROVIDER, **DATABASE_PARAMS)

# Şema taşımaları burada, mapping'den ÖNCE çalışır: Pony eksik tabloyu oluşturur ama var olan
# tabloya sütun eklemez, dahası eksik sütunu görünce `generate_mapping`in kendisi patlar.
# Kapatmak için: SANDIKv2_AUTO_MIGRATE='0' (o zaman elle: python scripts/migrate.py)
if migrations.is_enabled():
    migrations.run_migrations(provider=DATABASE_PROVIDER, params=DATABASE_PARAMS,
                              log=lambda message: print(f"[taşıma] {message}"))

db.generate_mapping(create_tables=True)


def get_updated_fields(new_values, db_object):
    ret = {}
    old_values = db_object.to_dict()
    for key, value in new_values.items():
        if key not in old_values.keys():
            continue

        # to_dict() ilişkili tablo alanları için entity yerine primary key döndürür
        if isinstance(value, db.Entity):
            value = value.get_pk()

        if value == old_values[key]:
            continue

        if isinstance(old_values[key], int) and not isinstance(old_values[key], bool):
            try:
                if old_values[key] == int(value):
                    continue
            except (TypeError, ValueError):
                pass

        ret[key] = {"new": value, "old": old_values[key]}
    return ret


def paging_to_query(query, page_num=0, page_size=50):
    return query.page(pagenum=page_num, pagesize=page_size)


def get_paging_variables(entities_query, page_size, page_num):
    total_count = entities_query.count()
    page_count = math.ceil(total_count / page_size)
    first_index = total_count - (page_num - 1) * page_size
    transactions = paging_to_query(entities_query, page_num=page_num, page_size=page_size)
    return total_count, page_count, first_index, transactions


if __name__ == '__main__':
    with db_session:
        # Initialize operations
        for entity in db.entities.values():
            data = entity.select()[:]
            print(f"Tablo: {entity.__name__}, Kayıt Sayısı: {len(data)}")
        pass

        # # İşlemleri dışarı aktarma
        # import csv
        #
        # with open('islemler.csv', "w") as csvfile:
        #     csv_writer = csv.writer(csvfile)
        #
        #     mt: MoneyTransaction = None
        #     sr: SubReceipt = None
        #     for mt in MoneyTransaction.select(lambda mt: mt.sandik_ref.id == 2).order_by(lambda mt: mt.id)[:]:
        #         aidat = 0
        #         for sr in mt.sub_receipts_set:
        #             if sr.contribution_ref is not None:
        #                 aidat += sr.amount
        #         if mt.amount - aidat > 0:
        #             csv_writer.writerow([mt.id, mt.date, mt.amount - aidat, MoneyTransaction.TYPE.strings[mt.type],
        #                                  mt.member_ref.web_user_ref.name_surname])
        #         if aidat > 0:
        #             csv_writer.writerow([mt.id, mt.date, aidat, "Aidat", mt.member_ref.web_user_ref.name_surname])
