"""
Uygulanacak şema taşımaları, sırayla.

**Yeni bir taşıma eklerken:**

  * Listenin **sonuna** ekleyin, var olanları değiştirmeyin (uygulanmış taşımalar bir daha
    çalışmaz, geçmişi değiştirmek yalnızca yeni kurulumlarla farklılık yaratır).
  * `name` benzersiz olmalı; sıra numarası + kısa açıklama kalıbı kullanılır.
  * İşlemler kendi kontrollerini yapar (sütun varsa eklemez, tablo yoksa atlar), bu yüzden
    elle müdahale edilmiş veritabanlarında da güvenlidir.
  * `sandik/utils/db_models.py` içindeki modeli de güncellemeyi unutmayın: taşıma var olan
    veritabanlarını, model ise sıfırdan kurulanları belirler. İkisi aynı sonucu vermelidir.
"""
from sandik.utils.migrations import AddColumn, Migration, RunSql

MIGRATIONS = [
    Migration(
        name="0001_kullanici_tercihleri",
        description="Kullanıcı tercihleri (ödeme hatırlatma e-postası günleri)",
        operations=[
            # Pony `Json`: mysql/sqlite -> JSON, postgres -> JSONB (bkz. Pony JsonConverter).
            # MySQL JSON sütununa DEFAULT verilemez; oraya NULL eklenip aşağıda dolduruluyor.
            AddColumn("WebUser", "preferences",
                      column_type={"mysql": "JSON NULL", "postgres": "JSONB NOT NULL",
                                   "sqlite": "JSON NOT NULL"},
                      default={"postgres": "'{}'", "sqlite": "'{}'"}),
            # Var olan satırlar boş sözlük alır; `WebUser.get_reminder_days()` eksik anahtarda
            # varsayılana düştüğü için bu, "herkes eskisi gibi mail almaya devam etsin" demektir.
            # Tanımlayıcılar `qname` ile yazılıyor: MySQL'de tablo adı `webuser`dır.
            RunSql(lambda b: "UPDATE " + b.qname("WebUser") + " SET " + b.qname("preferences")
                             + " = '{}' WHERE " + b.qname("preferences") + " IS NULL",
                   description="mevcut kullanıcılara boş tercih yazıldı",
                   only_for="mysql", table="WebUser"),
            RunSql(lambda b: "ALTER TABLE " + b.qname("WebUser") + " MODIFY "
                             + b.qname("preferences") + " JSON NOT NULL",
                   description="preferences NOT NULL yapıldı",
                   only_for="mysql", table="WebUser"),
        ],
    ),
    Migration(
        name="0002_para_birimi",
        description="Sandık para birimi",
        operations=[
            # Var olan bütün sandıklar TL'dir (`money.Currency.TRY == 1`); modeldeki `default` ile
            # aynı değer, yani sıfırdan kurulan veritabanıyla sonuç aynı.
            AddColumn("Sandik", "currency", "INTEGER NOT NULL", default="1"),
        ],
    ),
    Migration(
        name="0003_borc_talebi",
        description="Sandıkta borç talebi özelliğinin açık olup olmadığı",
        operations=[
            # Var olan bütün sandıklarda özellik kapalı başlar; modeldeki `default=False` ile aynı.
            AddColumn("Sandik", "is_debt_request_enabled",
                      column_type={"mysql": "BOOLEAN NOT NULL", "postgres": "BOOLEAN NOT NULL",
                                   "sqlite": "BOOLEAN NOT NULL"},
                      default={"mysql": "0", "postgres": "false", "sqlite": "0"}),
        ],
    ),
]
