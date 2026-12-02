from datetime import datetime

from pony.orm import flush, select, desc

from sandik.sandik.exceptions import TrustRelationshipAlreadyExist, TrustRelationshipCreationException, \
    MembershipApplicationAlreadyExist, WebUserIsAlreadyMember, ThereIsNotSandikAuthority
from sandik.utils.db_models import Sandik, Log, SandikAuthorityType, Member, Share, TrustRelationship, \
    get_updated_fields, SmsPackage, SandikRule, MoneyTransaction, SubReceipt
from sandik.utils.sorting import turkish_sort_key


def save():
    flush()


"""
########################################################################################################################
###########################################  Sandık yetkileri fonksiyonları  ###########################################
########################################################################################################################
"""


def create_sandik_authority(created_by, **kwargs) -> SandikAuthorityType:
    log = Log(web_user_ref=created_by, type=Log.TYPE.SANDIK_AUTHORITY_TYPE.CREATE)
    return SandikAuthorityType(logs_set=log, **kwargs)


def get_sandik_authority(*args, **kwargs) -> SandikAuthorityType:
    return SandikAuthorityType.get(*args, **kwargs)


def delete_sandik_authority(sandik_authority, deleted_by):
    Log(web_user_ref=deleted_by, type=Log.TYPE.SANDIK_AUTHORITY_TYPE.DELETE, detail=str(sandik_authority.to_dict()))
    for log in sandik_authority.logs_set:
        log.detail += f"deleted_sandik_authority_type_id: {sandik_authority.id}"
    sandik_authority.delete()


def sandik_authorities_form_choices(sandik):
    choices = [(sat.id, sat.name) for sat in sandik.sandik_authority_types_set.order_by(lambda sat: sat.name)]
    return choices


def add_authorized_to_sandik(web_user, sandik_authority, connected_by):
    if web_user.get_sandik_authority(sandik=sandik_authority.sandik_ref):
        raise ThereIsNotSandikAuthority("Bu kullanızı zaten bu sandıkta yetkili. "
                                        "Aynı kullanıcı bir sandıkta sadece bir yetkiye sahip olabilir. "
                                        "Kullanıcının yetkisini değiştirmek istiyorsanız, "
                                        "lütfen önceki yetkiyi siliniz.")
    Log(web_user_ref=connected_by, type=Log.TYPE.SANDIK_AUTHORITY_TYPE.ADD_AUTHORIZED,
        logged_web_user_ref=web_user, logged_sandik_authority_type_ref=sandik_authority)
    sandik_authority.web_users_set.add(web_user)


def select_authorized_web_users_of_sandik(sandik):
    return select(web_user for web_user in (sat.web_users_set for sat in sandik.sandik_authority_types_set))


def delete_authorized_from_sandik(sandik_authority, web_user, removed_by):
    Log(web_user_ref=removed_by, type=Log.TYPE.SANDIK_AUTHORITY_TYPE.REMOVE_AUTHORIZED,
        logged_web_user_ref=web_user, logged_sandik_authority_type_ref=sandik_authority)
    sandik_authority.web_users_set.remove(web_user)


"""
########################################################################################################################
#############################################  Temel sandık fonksiyonları  #############################################
########################################################################################################################
"""


def create_sandik(created_by, **kwargs) -> Sandik:
    log = Log(web_user_ref=created_by, type=Log.TYPE.CREATE)
    sandik = Sandik(logs_set=log, **kwargs)
    create_sandik_authority(created_by=created_by, is_admin=True, name="Yönetici", sandik_ref=sandik,
                            web_users_set=created_by)
    return sandik


def get_sandik(**kwargs) -> Sandik:
    return Sandik.get(**kwargs)


def sandiks_form_choices():
    choices = [(s.id, s.name) for s in Sandik.select()]
    return sorted(choices, key=lambda c: turkish_sort_key(c[1]))


def update_sandik(sandik, updated_by, **kwargs) -> Sandik:
    updated_fields = get_updated_fields(new_values=kwargs, db_object=sandik)
    Log(web_user_ref=updated_by, type=Log.TYPE.SANDIK.UPDATE, logged_sandik_ref=sandik, detail=str(updated_fields))
    sandik.set(**kwargs)
    return sandik


"""
########################################################################################################################
############################################  Sandık üyeliği fonksiyonları  ############################################
########################################################################################################################
"""


def apply_for_membership(sandik, applied_by):
    if applied_by in sandik.applicant_web_users_set.select():
        raise MembershipApplicationAlreadyExist()
    if get_member(sandik_ref=sandik, web_user_ref=applied_by):
        raise WebUserIsAlreadyMember()
    Log(web_user_ref=applied_by, type=Log.TYPE.SANDIK.APPLY_FOR_MEMBERSHIP, logged_sandik_ref=sandik,
        logged_web_user_ref=applied_by)
    sandik.applicant_web_users_set.add(applied_by)


def reject_membership_application(sandik, web_user, rejected_by):
    sandik.applicant_web_users_set.remove(web_user)
    Log(web_user_ref=rejected_by, type=Log.TYPE.SANDIK.REJECT_MEMBERSHIP_APPLICATION,
        logged_web_user_ref=web_user, logged_sandik_ref=sandik)


def create_member(sandik, web_user, created_by=None, confirmed_by=None, **kwargs) -> Member:
    if get_member(sandik_ref=sandik, web_user_ref=web_user):
        raise WebUserIsAlreadyMember("Bu kullanıcı zaten sandığa üye")

    logs = []
    if confirmed_by:
        logs.append(Log(web_user_ref=confirmed_by, type=Log.TYPE.SANDIK.CONFIRM_MEMBERSHIP_APPLICATION,
                        logged_sandik_ref=sandik, logged_web_user_ref=web_user,
                        detail=f"Üyelik başvurusu onaylandı: '{web_user.name_surname}'"))
    sandik.applicant_web_users_set.remove(web_user)
    logs.append(Log(web_user_ref=created_by or confirmed_by, type=Log.TYPE.MEMBER.CREATE, logged_sandik_ref=sandik,
                    logged_web_user_ref=web_user, detail=f"Üye oluşturuldu: '{web_user.name_surname}'"))
    member = Member(sandik_ref=sandik, web_user_ref=web_user, logs_set=logs, **kwargs)
    return member


def get_last_share_order(member):
    return select(share.share_order_of_member for share in member.shares_set).max() or 0


def create_share(member, created_by, **kwargs) -> Share:
    log = Log(web_user_ref=created_by, type=Log.TYPE.SHARE.CREATE)
    return Share(logs_set=log, member_ref=member, **kwargs)


def update_share(share, updated_by, **kwargs):
    updated_fields = get_updated_fields(new_values=kwargs, db_object=share)
    Log(web_user_ref=updated_by, type=Log.TYPE.SHARE.UPDATE, logged_share_ref=share, detail=str(updated_fields))
    share.set(**kwargs)
    return share


def update_member(member, updated_by, **kwargs) -> Member:
    web_user = kwargs.get("web_user_ref")
    if web_user and web_user != member.web_user_ref \
            and get_member(sandik_ref=member.sandik_ref, web_user_ref=web_user):
        raise WebUserIsAlreadyMember("Bu kullanıcı zaten sandığa üye")

    updated_fields = get_updated_fields(new_values=kwargs, db_object=member)
    Log(web_user_ref=updated_by, type=Log.TYPE.MEMBER.UPDATE, logged_member_ref=member, detail=str(updated_fields))
    member.set(**kwargs)
    return member


def get_member(**kwargs) -> Member:
    return Member.get(**kwargs)


def get_share(**kwargs) -> Share:
    return Share.get(**kwargs)


def members_form_choices(sandik, only_active=True):
    if only_active:
        choices = [(m.id, m.web_user_ref.name_surname) for m in sandik.get_active_members()]
    else:
        choices = [(m.id, m.web_user_ref.name_surname) for m in sandik.members_set]
    choices = sorted(choices, key=lambda c: c[1])
    return choices


def shares_of_member_form_choices(member, only_active=True):
    shares = member.get_active_shares() if only_active else member.shares_set
    choices = sorted([(s.id, f"Hisse {s.share_order_of_member}") for s in shares])
    return choices


def update_member_preferences(member: Member, updated_by, preferences: dict) -> Member:
    updated_fields = {}
    for key, value in preferences.items():
        if key not in member.preferences.keys():
            updated_fields[f"preferences.{key}"] = {"new": value}
        elif value != member.preferences[key]:
            updated_fields[f"preferences.{key}"] = {"new": value, "old": member.preferences[key]}

    Log(web_user_ref=updated_by, type=Log.TYPE.MEMBER.UPDATE_PREFERENCES, logged_member_ref=member,
        detail=str(updated_fields))

    member.preferences.update(preferences)
    return member


"""
########################################################################################################################
##############################################  Güven bağı fonksiyonları  ##############################################
########################################################################################################################
"""


def get_trust_relationship_between_two_member(member1, member2) -> TrustRelationship:
    return TrustRelationship.get(lambda tr:
                                 tr.status in [TrustRelationship.STATUS.WAITING, TrustRelationship.STATUS.ACCEPTED]
                                 and ((tr.requester_member_ref == member1 and tr.receiver_member_ref == member2)
                                      or (tr.requester_member_ref == member2 and tr.receiver_member_ref == member1)))


def create_trust_relationship(requester_member, receiver_member, created_by,
                              status=TrustRelationship.STATUS.WAITING) -> TrustRelationship:
    if requester_member == receiver_member:
        raise TrustRelationshipCreationException("Bir üye kendi kendine güven bağı kuramaz")

    tr = get_trust_relationship_between_two_member(member1=requester_member, member2=receiver_member)
    if tr:
        raise TrustRelationshipAlreadyExist()
    Log(web_user_ref=created_by, type=Log.TYPE.TRUST_RELATIONSHIP.CREATE,
        logged_sandik_ref=requester_member.sandik_ref)
    return TrustRelationship(requester_member_ref=requester_member, receiver_member_ref=receiver_member,
                             status=status)


def accept_trust_relationship_request(trust_relationship, confirmed_by):
    Log(web_user_ref=confirmed_by, type=Log.TYPE.TRUST_RELATIONSHIP.ACCEPT,
        logged_trust_relationship_ref=trust_relationship)
    trust_relationship.set(status=TrustRelationship.STATUS.ACCEPTED, time=datetime.now())


def remove_trust_relationship_request(trust_relationship, rejected_by):
    Log(web_user_ref=rejected_by, type=Log.TYPE.TRUST_RELATIONSHIP.REMOVE,
        logged_trust_relationship_ref=trust_relationship)
    trust_relationship.set(status=TrustRelationship.STATUS.CANCELLED, time=datetime.now())
    return trust_relationship


def get_trust_relationship(**kwargs) -> TrustRelationship:
    return TrustRelationship.get(**kwargs)


"""
########################################################################################################################
############################################  Sms bildirimi fonksiyonları   ############################################
########################################################################################################################
"""


def create_sms_package(created_by, **kwargs) -> SmsPackage:
    log = Log(web_user_ref=created_by, type=Log.TYPE.SMS_PACKAGE.CREATE)
    return SmsPackage(logs_set=log, **kwargs)


"""
########################################################################################################################
###########################################  Sandık kuralları fonksiyonları   ##########################################
########################################################################################################################
"""


def get_last_rule_order(sandik, type):
    return select(rule.order for rule in sandik.sandik_rules_set if rule.type == type).max() or 0


def create_sandik_rule(sandik, created_by, **kwargs) -> SandikRule:
    log = Log(web_user_ref=created_by, type=Log.TYPE.SANDIK_RULE.CREATE)
    return SandikRule(logs_set=log, sandik_ref=sandik, **kwargs)


def get_sandik_rule(**kwargs) -> SandikRule:
    return SandikRule.get(**kwargs)


def get_sandik_rules_groups_by_category(sandik):
    sandik_rules = {}
    for rule_type in SandikRule.TYPE.strings.keys():
        sandik_rules[rule_type] = sandik.sandik_rules_set.filter(lambda r: r.type == rule_type).order_by(
            lambda r: r.order)
    return sandik_rules


def update_sandik_rule(sandik_rule: SandikRule, updated_by, **kwargs) -> SandikRule:
    updated_fields = get_updated_fields(new_values=kwargs, db_object=sandik_rule)
    Log(web_user_ref=updated_by, type=Log.TYPE.SANDIK_RULE.UPDATE, logged_sandik_rule_ref=sandik_rule,
        detail=str(updated_fields))
    sandik_rule.set(**kwargs)
    return sandik_rule


def get_adjacent_sandik_rule(sandik_rule, is_above):
    """Aynı sandık ve türdeki bir üstteki (is_above) veya bir alttaki kuralı döndürür.

    Komşu kural order±1 ile aranmaz: kural silindiğinde sıra numaralarında boşluk kalabildiği
    için böyle bir arama None dönüp çağıranı AttributeError ile patlatır. Bunun yerine sıraya
    göre en yakın kayıt seçilir.
    """
    current_order = sandik_rule.order
    rule_type = sandik_rule.type
    rules = sandik_rule.sandik_ref.sandik_rules_set.filter(lambda r: r.type == rule_type)

    if is_above:
        return rules.filter(lambda r: r.order < current_order).order_by(lambda r: desc(r.order)).first()
    return rules.filter(lambda r: r.order > current_order).order_by(lambda r: r.order).first()


def raise_order_of_sandik_rule(sandik_rule, updated_by):
    above_rule = get_adjacent_sandik_rule(sandik_rule=sandik_rule, is_above=True)
    if not above_rule:
        return False

    above_order, current_order = above_rule.order, sandik_rule.order
    update_sandik_rule(sandik_rule=above_rule, updated_by=updated_by, order=current_order)
    update_sandik_rule(sandik_rule=sandik_rule, updated_by=updated_by, order=above_order)

    return True


def lower_order_of_sandik_rule(sandik_rule, updated_by):
    bottom_rule = get_adjacent_sandik_rule(sandik_rule=sandik_rule, is_above=False)
    if not bottom_rule:
        return False

    bottom_order, current_order = bottom_rule.order, sandik_rule.order
    update_sandik_rule(sandik_rule=bottom_rule, updated_by=updated_by, order=current_order)
    update_sandik_rule(sandik_rule=sandik_rule, updated_by=updated_by, order=bottom_order)

    return True


def remove_sandik_rule(sandik_rule, deleted_by):
    sandik = sandik_rule.sandik_ref
    rule_type = sandik_rule.type

    Log(web_user_ref=deleted_by, type=Log.TYPE.SANDIK_RULE.DELETE, detail=str(sandik_rule.to_dict()))
    for log in sandik_rule.logs_set:
        log.detail += f"deleted_sandik_rule_id: {sandik_rule.id}"
    sandik_rule.delete()
    flush()

    # Silme sonrasında sıra numaraları 1..n olarak yeniden düzenlenir; boşluk bırakmak yeni
    # kuralların sırasını ve taşıma işlemlerini tutarsız gösterir. Bu bir düzeltme adımı olduğu
    # için ayrıca log üretilmez, silme logu zaten yukarıda oluşturuldu.
    remaining_rules = sandik.sandik_rules_set.filter(lambda r: r.type == rule_type).order_by(lambda r: r.order)
    for new_order, rule in enumerate(remaining_rules, start=1):
        if rule.order != new_order:
            rule.order = new_order


"""
########################################################################################################################
########################################################################################################################
########################################################################################################################
"""


# --- Sandıktaki paranın geçmişi (utils.get_money_history) ---
# Satırlar entity değil düz demettir; başlarındaki kimlik bilerek seçilir: Pony, birincil anahtar içermeyen
# demet sorgularına DISTINCT ekler ve aynı gün aynı tutardaki iki kayıt teke inerdi.

def select_money_transaction_rows_of_sandik(sandik):
    """(id, tarih, tür, tutar): sandığın bütün para giriş/çıkışları (ayrılmış üyelerinkiler dahil)."""
    return select((mt.id, mt.date, mt.type, mt.amount) for mt in MoneyTransaction
                  if mt.member_ref.sandik_ref == sandik)[:]


def select_debt_rows_of_sandik(sandik):
    """(id, borcun verildiği para çıkışının tarihi, tutar)"""
    return select((sr.id, sr.money_transaction_ref.date, sr.amount) for sr in SubReceipt
                  if sr.debt_ref and sr.money_transaction_ref.member_ref.sandik_ref == sandik)[:]


def select_installment_payment_rows_of_sandik(sandik):
    """(id, ödemenin para işleminin tarihi, ödemenin kaydedildiği an, tutar)"""
    return select((sr.id, sr.money_transaction_ref.date, sr.creation_time, sr.amount) for sr in SubReceipt
                  if sr.installment_ref and sr.money_transaction_ref.member_ref.sandik_ref == sandik)[:]
