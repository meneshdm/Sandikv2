from pony.orm import flush

from sandik.auth import db as auth_db
from sandik.backup import db
from sandik.backup.exceptions import InconsistentBackupData


def backup_database():
    backup_data = {}
    for table in db.DATABASE_TABLES_TO_BACKUP_WITH_ORDER:
        backup_data[table.__name__] = db.backup_table(table, included_relation_sets=db.INCLUDED_RELATION_SETS)

    return backup_data


def create_or_update_admin_users(admin_users_data):
    for user_data in admin_users_data:
        user = auth_db.get_web_user(email_address=user_data["email_address"])
        if user:
            auth_db.update_web_user(user, updated_by=auth_db.get_or_create_bot_user("backup_manager"),
                                    password_hash=user_data["password_hash"])
        else:
            user_data.pop("id")
            auth_db.create_web_user(**user_data, created_by=auth_db.get_or_create_bot_user("backup_manager"))


def restore_database(backup_data):
    """
    Yedeği geri yükler.

    Yedeğin kendi içinde tutarsız olduğu tespit edilirse `InconsistentBackupData` fırlatılır ve
    hiçbir şey yazılmaz: tutarsız bir yedeği yükleyip kullanıcıyı uyarmaktansa hiç yüklememek
    tercih edilir. Bu durumda çağıran taraf işlemi geri almalıdır (bkz. backup/page.py).
    """
    for table, relations in db.EXCLUDED_RELATIONS.items():
        for relation in relations:
            for row in backup_data[table.__name__]:
                row.pop(relation)

    admin_users = auth_db.get_admin_web_users()
    admin_users_data = [user.to_dict() for user in admin_users]

    # Entity hook'ları tek tek işlem yapılırkenki iş kurallarını kontrol eder; satır satır yazılan
    # bir anlık görüntüde bu kurallar sağlanmaz. Ayrıntı için db.entity_hooks_disabled().
    with db.entity_hooks_disabled(db.DATABASE_TABLES_TO_BACKUP_WITH_ORDER):
        db.reset_database(db.DATABASE_TABLES_TO_BACKUP_WITH_ORDER)

        for table in db.DATABASE_TABLES_TO_BACKUP_WITH_ORDER:
            # Sonradan eklenen tablolar (ör. borç talepleri) eski yedeklerde yoktur: boş kabul edilir.
            db.restore_table(table=table, rows=backup_data.get(table.__name__, []))

        inconsistencies = db.recalculate_derived_fields_for_all_rows()
        if inconsistencies:
            raise InconsistentBackupData(inconsistencies=inconsistencies)

        create_or_update_admin_users(admin_users_data=admin_users_data)
        flush()

