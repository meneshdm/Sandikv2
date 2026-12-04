# CLAUDE.md — Sandıkv2

Bu dosya, bu depoda çalışan Claude Code için rehberdir. **Yeni bir şey öğrenildiğinde/değiştiğinde
bu dosya güncel tutulmalıdır.**

Bu depo, `myilmaz_tr` ana deposunun bir git submodule'üdür. Ana deponun `CLAUDE.md` dosyasında
yönlendirme, ortam değişkenleri ve ortak kalıplar anlatılır; burada yalnızca Sandıkv2'ye özel
bilgiler var.

## Sunucuya erişim (kullanıcı kuralı)

**Canlı sunucuya (PythonAnywhere: API, konsol, dosyalar, veritabanı) kullanıcıya sormadan ve onayını almadan asla
erişilmez** — salt okuma da dahil. Kullanıcı 2026-11'de bir kereye mahsus gerçek veriyi çekme izni verdi ve bundan
sonrası için bunu açıkça yasakladı. Her erişimden önce ne yapılacağı söylenip izin istenir; bir önceki izin
sonrakine geçmez.

**Claude'un kimliği (kullanıcı kuralı, 2026-11-30):** Claude veritabanında bir işlem yapacaksa (izin alındıktan sonra)
bunu **kendi hesabıyla** yapar: işlemi yapan kullanıcı (`created_by`/`removed_by`, Log kayıtları) e-posta adresi
**`claude@myilmaz.tr`** olan `WebUser`dır. Kullanıcının kendi hesabı ya da e-posta adresi bunun için kullanılmaz. Hesap
henüz yoksa açılması da bir yazma işlemidir, önce izin istenir. Sunucuya yüklenen betikler ve çıktı dosyaları iş
bitince her zaman silinir (kullanıcı istedi). Veritabanına yazan betikler konsolda `TZ=Europe/Istanbul` ile çalıştırılır:
web uygulaması Türkiye saatiyle, konsol UTC ile yazar; yoksa kayıtlar seyir defterinde 3 saat geride görünür.

## Her değişiklik için ekran görüntüsü (kullanıcı kuralı)

Kullanıcı canlıya almadan önce ne yapıldığını görmek istiyor: **görünen her değişiklikten sonra (sayfa, düzen, metin,
yeni özellik) ekran görüntüsü alınıp kullanıcıya gönderilir** (oturumdaki dosya gönderme aracıyla), istenmesini
beklemeden. Telefon genişliği (390 px) her zaman, düzen değiştiyse bilgisayar genişliği (1280 px) de çekilir; değişen
yer görünür olmalı; yalnızca yeni hâl gönderilir, eskisi gönderilmez. Görüntü yalnızca yerel/geçici veriyle alınır, canlı sunucuya bunun için de erişilmez. Nasıl
alınacağı (geçici veritabanı, Node ile Playwright, kapalı CDN'in npm paketlerine yönlendirilmesi) `myilmaz_tr`
deposunun CLAUDE.md'sinde aynı başlık altındadır.

## Uygulama ne yapar?

Bir "sandık" (imece usulü ortak kasa) yönetim uygulamasıdır. Üyeler her ay **aidat** öder, biriken
paradan **borç** alır, borcu **taksitler** hâlinde geri öder.

## Alan modeli (`sandik/utils/db_models.py`)

Tüm entity'ler tek dosyadadır. Para alanlarının hepsi `Decimal`'dir; tutarların hangi para
biriminde olduğunu **sandık** belirler (bkz. "Para birimi").

```
Sandik ──< Member ──< Share ──< Contribution        (aidat, dönem = "YYYY-MM")
   │         │          └────< Debt ──< Installment (borç ve taksitleri)
   │         └───────< MoneyTransaction ──< SubReceipt
   │                                          │
   └─ SandikRule (kural formülleri)           └─ Retracted / PieceOfDebt
```

Kilit kavramlar:

- **MoneyTransaction**: üyenin para girişi (`TYPE.REVENUE`) veya çıkışı (`TYPE.EXPENSE`). Ham para
  hareketi; neye harcandığı **SubReceipt**'lerle belirlenir.
- **SubReceipt**: bir MoneyTransaction'ın bir aidata / taksite / borca / retracted'a dağıtılan
  parçası. Bir SubReceipt tam olarak **bir** referansa bağlı olmak zorundadır (`before_insert`).
- **"İşleme konmamış para" (undistributed)**: `mt.amount - Σ sub_receipt.amount`. Üyenin yatırdığı
  ama henüz bir ödemeye dağıtılmamış parası. `is_fully_distributed` bunun türevidir.
- **Retracted**: işleme konmamış paranın üyeye geri verilmesi. İki SubReceipt üretir (biri gider
  işleminde, biri asıl gelir işleminde).
- **PieceOfDebt**: güven bağlı sandıkta bir borcun "kimin parasından" verildiğini tutar.
- **Sandık tipleri**: `CLASSIC` (klasik) ve `WITH_TRUST_RELATIONSHIP` (güven bağlı). Borç limiti ve
  PieceOfDebt davranışı tipe göre değişir — yeni kod yazarken **iki tipi de** düşün.
- **SandikRule**: borç limiti / taksit sayısı / hisse sayısı formülleri. simpleeval üzerindeki
  `utils/formula.py` ile (bkz. "Kural formülleri") değerlendirilir, `{uye_toplam_aidat}` gibi değişkenler
  içerir. Kural yoksa `NoValidRuleFound` atılır.
- **Log**: neredeyse her yazma işlemi `db.py` katmanında bir `Log` satırı da oluşturur.
- **`WebUser.preferences`**: kişiye ait tercihler, `Member.preferences` ile aynı kalıpta bir Json
  sütunu. Şimdilik yalnızca ödeme hatırlatma günlerini tutar; yeni tercihler için sütun/tablo
  eklemek gerekmez, Json'a anahtar eklenir. Anahtar adları ve doğrulama `ReminderPreference`
  sınıfındadır — **bu bir entity değildir**, yalnızca sabit ve yardımcı taşır. Açık/kapalı için
  ayrı anahtar **yoktur**: `0` = istemiyorum, `1`-`28` = ayın o günü. Anahtarı olmayan kullanıcı
  varsayılanları (1 ve 25) kullanır, yani mevcut ve yeni kullanıcılar baştan mail alır.
  Yazma yalnızca `auth/db.py` → `update_reminder_preference` üzerinden yapılır; o da
  `update_member_preferences` gibi Json'daki diğer anahtarlara dokunmaz. Aynı Json'da yönetici ön hatırlatması
  (`ManagerReminderPreference`) ve "site bildirimleri e-postayla da gelsin" (`NotificationEmailPreference`, varsayılan
  kapalı; bkz. "Site bildirimlerinin e-postası") de durur.
- **`Member.preferences`**: kişinin **o sandıktaki üyeliğine** ait tercihler; aynı kalıpta bir Json
  sütunu. `WebUser.preferences` ile karıştırılmamalı, ikisinin sayfaları da ayrıdır — bkz.
  "Üye tercihleri".

## Modüller (`sandik/`)

| Modül | Yol öneki | İş |
|---|---|---|
| `auth` | `/` | Kayıt/giriş, `WebUser`, yetkiler |
| `general` | `/` | Ana sayfa, bildirimler, banka hesapları, loglar |
| `intro` | `/` | Herkese açık tanıtım sayfaları (tanıtım, kullanım kılavuzu, istatistikler) |
| `sandik` | `/sandik/` | Sandık, üye, hisse, güven bağı, kurallar |
| `transaction` | `/sandik/<id>/` | Para giriş/çıkışı, aidat, borç, taksit |
| `website_transaction` | `/websitesi-masraflari/` | Sitenin kendi gider kaydı |
| `backup` | `/yedek/` | Veritabanının JSON olarak dışa/içe aktarımı; `sandik_backup.py`: tek sandığın Excel/SQL yedeği (bkz. "Sandık yedeği") |
| `bot` | — | E-posta (`email_bot.py`), SMS (NetGSM), Kuveyt Türk API |
| `bugfixs` | — | Tek seferlik veri düzeltme scriptleri (`.env`'i, yani **gerçek veritabanını** kullanır) |
| `blueprint_template` | — | Yeni modül açarken kopyalanacak iskelet |

`sandik/utils/clock.py`: **her gece 01:01'de** çalışıp biten zamanlanmış görev (PythonAnywhere
Tasks). Aidat oluşturur ve sırası gelen ödeme hatırlatma e-postalarını gönderir — bkz.
"Gecelik işler ve hatırlatma e-postaları". (Procfile'daki `clock` satırı Heroku dönemindendir;
PythonAnywhere Procfile'ı yok sayar.)

### `/paw` bu depoda yok

Sunucuyu güncelleme sayfası (git pull + bağımlılık kurulumu + webapp reload) eskiden burada da vardı
(`sandik/paw/`, `dirilis_yonetim`dekinin kopyası); 2026-11'de kaldırıldı (kullanıcı istedi). Uygulama
`www.myilmaz.tr/sandikv2` altında yayınlandığı için deploy zaten ana sitenin `/paw`ından yapılıyordu:
**`/paw` artık yalnızca `myilmaz_tr` deposundadır** (`myilmaz_tr/paw/`). Sandıkv2 bir gün tek başına
yayınlanırsa ve böyle bir sayfa gerekirse oradan alınır.

## Üye tercihleri (`/sandik/<id>/tercihlerim`)

**İki ayrı tercih sayfası vardır, adları da adresleri de benzer — karıştırmayın:**

| Sayfa | Nerede tutulur | Kapsam |
|---|---|---|
| `/tercihlerim` (üst menü → "E-posta tercihlerim") | `WebUser.preferences` | Kişinin tamamı; şimdilik hatırlatma e-postaları |
| `/sandik/<id>/tercihlerim` (üst menü → "Sandık tercihlerim") | `Member.preferences` | **O sandıktaki üyeliğe** özel |

`Member.preferences` bir Json sütunudur; yeni tercih için sütun/tablo eklemek gerekmez, anahtar
eklenir. Sayfa `sandik/page.py` → `update_member_preferences_page`, form
`sandik/forms.py` → `MemberPreferencesForm`, yazma `sandik/db.py` →
`update_member_preferences` (Json'daki diğer anahtarlara dokunmaz). Şu an iki tercih var:

| Anahtar | Varsayılan | İş |
|---|---|---|
| `pay_at_beginning_of_month` | `True` | Gecelik iş aidatları oluştururken, üyenin işleme konmamış parasından **vadesi gelmiş** ödemelerini de kapatır (`transaction/utils.py` → `create_due_contributions_for_sandik`) |
| `remaining_money_action` | `ask` | Para girişinde, vadesi gelmiş ödemelerden **artan** para ne olsun? |

### "Artan para" tercihi (`RemainingMoneyPreference`)

Üyenin vadesi gelmiş ödemelerinden fazla para girişi yapıldığında artan paranın vadesi gelmemiş
taksitlere mi gideceği yoksa "işleme konmamış para" olarak mı duracağı sorulur. Tercih bu soruya
üye adına baştan cevap verebilmek içindir; `RemainingMoneyPreference` (`utils/db_models.py`,
**entity değil**, `ReminderPreference` ile aynı kalıp) üç değer tanımlar:

| Değer | Davranış |
|---|---|
| `ask` (varsayılan) | Her para girişinde sorulur — tercih eklenmeden önceki davranış |
| `pay_future_payments` | Sorulmaz, vadesi gelmemiş ödemeler ödenir |
| `leave_undistributed` | Sorulmaz, para işleme konmamış kalır |

Değerler Json'a **string** yazılır (form alanının değeriyle aynı; sayı olsaydı formdan gelen `"1"`
ile veritabanındaki `1` her karşılaştırmada elle çevrilirdi). Anahtarı olmayan **ve tanınmayan bir
değeri olan** üye `ask`e düşer (`RemainingMoneyPreference.of`): elle düzenlenmiş bir Json yüzünden
sessizce bir tarafı seçmek paranın yanlış yere gitmesi demektir.

**Kararı sunucu verir**, arayüz değil: `transaction/utils.py` → `resolve_pay_future_payments(member,
answer)` tercih `ask` ise formdan gelen cevabı, değilse tercihi döndürür.
`transaction/page.py` → `add_money_transaction_by_manager_page` para girişinde formun gizli
`pay_future_payments` alanını bu fonksiyondan geçirir. Arayüz tarafında ise
`add_money_transaction_by_manager_page.html`, `member_financial_status_api`nin döndürdüğü
`remaining_money_action` alanına bakıp soruyu **hiç sormaz**; yani oradaki atlama görüntüyle
ilgilidir, sonucu belirlemez.

Tercih yalnızca bu soruya bakar. "Vadesi gelmemiş ödemeleri öde" bağlantıları (`payments_page.html`,
`sandik_summary_for_member_page.html`) ve gecelik iş, `pay_future_payments`i kendileri açıkça
verdikleri için tercihe bakmaz — oralarda niyet zaten tıklayan kişinindir.

## Ana sayfa: "Aylık ödemelerim" tablosu (`general/utils.py` → `get_home_page_data`)

Kullanıcının bütün sandıklarındaki ödenmemiş aidat ve taksitleri ay × sandık tablosunda gösterir.
Aidat kayıtları yalnızca içinde bulunulan aya kadar oluşturulduğu için gelecek aylarda tabloda
yalnızca taksitler görünür. Bu yüzden tablonun bir seçeneği vardır: **"Gelecek ayların aidatlarını da
göster"** (kullanıcı istedi).

- Sunucu **iki tabloyu da** hesaplar ve basar: varsayılan (`payment_rows`, `sandik_totals`,
  `grand_total`) ve aidatlı hâli (`payments_table_with_contributions`, aynı anahtarlar); ikisi de
  `_build_payments_table` ile üretilir, şablonda tek bir `payments_table` makrosu çizer. Hangisinin
  görüneceğine tarayıcı karar verir; seçim `localStorage["sandikv2-ana-sayfa-gelecek-aidatlar"]`te
  durur ve tablonun hemen altındaki satır içi script ile **ilk boyamadan önce** uygulanır.
- Gelecek aidatlar `_future_contribution_amounts` ile **hesaplanır, veritabanına yazılmaz**:
  `member.contribution_amount` × aktif hisse (yönetici ön hatırlatmasının yeni ay için
  hesapladığı aidatla aynı formül). Kaydı zaten olan hisse/ay ve hissenin açılış ayından önceki aylar atlanır. Aralık gelecek
  aydan tablodaki son aya (çoğunlukla son taksit) kadardır; hiç ödeme yoksa yalnızca gelecek ay.
- Hesaplanan tutar içeren hücreler eğik yazılır (`projected_member_ids`) ve tablonun altında açıklanır.
- Sandık başlıklarının yazı boyutunu küçülten JS gizli tabloda çalışamaz (genişlikler 0); bu yüzden
  yalnızca görünen tabloya, seçim değişince de yeni görünen tabloya uygulanır.

## Borç geçmişi (`/borc-gecmisi`)

Ana sayfadaki "Sandıklardaki son durumlarım" tablosunun **"Mil sonu"** sütununun geçmişteki değerini
grafik + tablo olarak gösterir (kullanıcı istedi; yalnızca mil sonu, diğer kalemler ayrıca
gösterilmez). **Hesap mil sonu üzerinden yapılır, sayfa ise işaretini çevirip borç olarak gösterir**
(borç = -mil sonu): kullanıcı eksi grafiklerin kafa karıştırdığını söyledi. Borçlu olunan değer
pozitiftir, kırmızıdır, grafikte sıfırın üstü kırmızı taranır; eksi değer alacaklı demektir. Bu,
"Aylık ödemelerim" tablosunun Toplam satırıyla aynı sayıdır. Fonksiyonlar mil sonunu
(`member_values`, `total`), sayfa borcu (`member_debts`, `debt_total`, grafik verisi) kullanır.
Sayfaya iki yerden gidilir (kullanıcı istedi): sol menünün en üstündeki "Tüm sandıklarım" →
"Borç geçmişim" (hangi sandığın sayfasında olunursa olunsun görünür, `left_menu.html`) ve ana sayfada
"Aylık ödemelerim" tablosunun altındaki bağlantı satırı ("Borcumun zaman içindeki değişimini gör"). "Sandıklardaki son durumlarım" tablosunda bilerek
bağlantı yoktur.
Hesap `general/utils.py` → `get_mile_end_history`, sorgular `general/db.py` → `select_*_rows`,
sayfa `general/page.py` → `debt_history_page`, şablon `general/debt_history_page.html`, testler
`tests/test_mile_end_history.py`.

- **Geçmiş durum saklanmaz, bugünkü kayıtlardan hesaplanır.** Mil sonu = işleme konmamış para -
  vadesi gelmiş ödenmemiş aidatlar - ödenmemiş bütün taksitler. Bir ödeme iki tarafı birden aynı
  tutarda azalttığı için mil sonunu değiştirmez; değiştiren olaylar şunlardır: para girişi (+,
  işlemin tarihi), işleme konmamış paranın iadesi (-, iadenin para çıkışının tarihi), aidatın vadesinin
  gelmesi (-, dönemin 1'i; gelecek dönemler hiç sayılmaz — bugünkü `sum_of_future_and_unpaid_payments`
  da yalnızca taksitleri sayar), borç alınması (- bütün taksitleri, borcu veren para çıkışının tarihi).
  Tek istisna henüz sayılmayan bir kaleme önceden yapılan ödemedir (ör. gelecek ayın aidatı); onun
  tarihi para işleminin tarihi ile `SubReceipt.creation_time`dan hangisi geçse odur. Gelecek tarihli
  kayıtlar bugüne çekilir.
- **Tarihsiz hareketler** (kullanıcı söyledi): tarihten bağımsız işlemler bilerek **01.01.1900 gibi bir tarihle**
  girilir. `UNDATED_BEFORE` (1990)'dan eski olaylar silinmez (bugünkü değer bozulmasın), `_place_undated_events` ile
  üyenin ilk gerçek gününe (yoksa bugüne) taşınır; "Tümü" aralığı da 1990'dan eski üyelik tarihlerini saymaz. Yoksa
  aralık 1900'den başlıyordu. Sayfa açıklamasının sonunda kaç hareketin böyle sayıldığı yazar (`undated_count`). Aynı
  olaylar Cüzdan API'sine de gider, yani Cüzdan'a 1990'dan eski gün gitmez (Cüzdan'da aynı kural ayrıca vardır: 1. yıla
  yakın bir tarih orada `OverflowError` veriyordu). Test: `test_undated_events_are_counted_from_the_first_real_day`.
- **Olaylar bir kez sıralanıp taranır** (`_mile_end_events`, `_values_at`); sorgu sayısı dilime ve
  aralığa bağlı değildir (bütün sandıklar için 6 sorgu + üyeler). 5 yıllık örnek veride günlük dilim
  (1.824 nokta) ~35 ms sürdü.
- **Bugünle biten noktanın değeri ana sayfadaki mil sonuyla birebir aynı olmak zorundadır**; test
  bunu kısmi ödeme, önceden ödenmiş gelecek aidat, kısmen ödenmiş taksit ve iade içeren bir senaryoyla
  sabitler. Ana sayfadaki mil sonunun tanımı değişirse olay listesi de değişmelidir.
- **Dilimler takvime oturur, değer dilimin son günüdür**: aylıkta ay sonu, 3 aylıkta mart/haziran/
  eylül/aralık sonu, haftalıkta pazar; aralığın son günü (çoğunlukla bugün) dilim sonu değilse o da
  eklenir (`history_point_dates`). Günlük/haftalık dilimde tablo yalnızca değerin değiştiği satırları
  (ve aralığın ilk/son noktasını) listeler, grafik basamaklı çizilir.
- Seçim (`aralik`=12ay/3yil/tumu ya da `baslangic`/`bitis` + `dilim`) adres satırındadır; son seçim
  `sandikv2-borc-gecmisi` çerezine yazılır ve sayfa parametresiz açılınca kullanılır. Hazır aralık
  ay olarak değil adıyla saklanır ("Son 12 ay" gelecek ay da son 12 aydır). "Sandık sandık göster"
  yalnızca tarayıcıda çalışır (`localStorage["sandikv2-borc-gecmisi-sandik-sandik"]`, sayfa yenilenmez).
- **Grafiğin yatay ekseni zaman eksenidir, etiketleri ay başlarıdır** (kullanıcı istedi): noktalar
  gerçek tarihlerine (`chart.dates`, UTC gün) yerleşir, etiketler veri noktalarından değil ay
  başlarından gelir ("Oca 2026"). Sığmayanlar takvime oturan adımlarla seyreltilir (2/3/6/12 ayda bir;
  etiket başına ~62 px). Aralık 2 ay ya da daha kısaysa ayın 15'i de etiketlenir ("1 Eyl", "15 Eyl")
  ve eksen aralığın ilk gününden başlar. Chart.js'in zaman ekseni tarih kütüphanesi istediği için
  doğrusal eksen + `afterBuildTicks` kullanılır. Nokta üzerindeki tarih `chart.labels`tan gelir.
- **Grafik yakınlaştırılır ve kaydırılır** (kullanıcı istedi): chartjs-plugin-zoom 2.2.0 + Hammer.js 2.0.8
  (`sandik/utils/static/vendor/chartjs-plugin-zoom-2.2.0/`, `hammerjs-2.0.8/`; MIT, lisansları yanında, `sourceMappingURL`
  çıkarıldı). Telefonda iki parmakla yakınlaştırılır, tek parmakla yana kaydırılır; `Hammer.defaults.touchAction = "pan-y"`
  olduğu için grafiğin üstünde dikey kaydırma sayfayı kaydırmaya devam eder. Bilgisayarda Ctrl + tekerlek (Mac'te
  iki parmakla sıkıştırma) ve sürükleme. Yalnızca yatay eksen; sınır verinin aralığı, en az 7 gün. Yakınlaştırılınca
  grafiğin altında "Tümünü göster" çıkar (`resetZoom`); bitince dokunuştan kalan ipucu kapatılır. Eksen etiketleri
  görünen aralığa göre yeniden seçilir (`xAxisTicks(maxCount, lo, hi)`; 2 aydan kısa görünümde ayın 15'i de).
  Cüzdan'ın geçmiş grafiğinde de aynısı vardır.
- **Grafik kodunun ortak kısmı `my_custom/js/history_chart.js`tedir** (`HistoryChart.TimeAxis`: zaman ekseni ve
  ay başı etiketleri, `zoomOptions`, `addZoomResetButton`, `zeroLineGrid`); stiller, aralık/dilim seçimi ve betik
  etiketleri `utils/parts/history.html` makrolarındadır. "Sandıktaki para" sayfası da bunları kullanır; eksende ya da
  yakınlaştırmada yapılan değişiklik iki sayfayı birden etkiler.
- **Tablo varsayılan olarak kapalıdır** (kullanıcı istedi), `<details>` ile açılır; açık/kapalı durumu
  saklanmaz, sayfa her açılışta kapalı gelir.
- Farklı para birimleri toplanmaz: sandıklar birime göre gruplanır, her grubun ayrı grafiği vardır.
  JS'te tutar biçimlendirme için `formatMoney(value, currency)` / `formatMoneyWithSymbol(value,
  currency)` birimi parametre olarak alır (verilmezse sayfanın birimi). Adı "mil sonu geçmişi" iken
  `/mil-sonu-gecmisi` adresindeydi; yayına girmeden değiştirildi, eski adres için yönlendirme yoktur.
- **Grafik kütüphanesi Chart.js'tir** ve CDN'den değil depodan yüklenir:
  `sandik/utils/static/vendor/chartjs-4.5.1/` (MIT, lisansı yanında; `sourceMappingURL` satırı
  çıkarıldı). Sürüm yükseltilirse klasör adı da değişir. Başka bir sayfada grafik gerekirse aynı dosya
  kullanılır.
- Bağlam sözlüğünde `values`, `items`, `keys` gibi anahtar adları kullanılmaz: Jinja `h.values`'u
  sözlüğün kendi metoduna çözer (bu yüzden `member_values`).

## Sandıktaki para (`/sandik/<id>/para-gecmisi`)

Sandığın kasasındaki paranın geçmişini grafik + tablo olarak gösterir (bir üye istedi: "sandıktaki paranın gün, ay,
yıl bazında durumu"). Üyeye ve sandık yetkilisine açıktır (`to_be_member_or_manager_of_sandik_required`, sandık
detayıyla aynı); sol menü → Sandık → "Sandıktaki para" ve sandık detayındaki "Son durum" kartının altından gidilir.
Hesap `sandik/utils.py` → `get_money_history`, sorgular `sandik/db.py` → `select_*_of_sandik`, sayfa
`sandik/page.py` → `money_history_page`, şablon `sandik/money_history_page.html`, testler `tests/test_money_history.py`.

- **Sandıktaki para = bütün para girişleri - bütün para çıkışları** (para işleminin tarihinde). Bugünkü değeri
  `Sandik.get_final_status()` ("Son durum") ile aynıdır; test sabitler. Ayrılmış üyelerin işlemleri de sayılır: parası
  o gün sandıktaydı, ayrılırken yapılan iade de bir para çıkışıdır (son durum ise yalnızca aktif üyelerin aidatını
  sayar; ayrılan üyenin aidatı iade edildiği için ikisi bugün aynı çıkar). Veride tutarsızlık varsa (aşırı dağıtılmış
  işlem, yarım kalmış üye silmesi) son nokta "Son durum"dan farklı olabilir.
- İsteğe bağlı ("Üyelerdeki borcu da göster", `localStorage["sandikv2-para-gecmisi-borc"]`): **üyelerdeki borç** =
  verilen borç (borcu veren para çıkışının tarihinde) - ödenen taksit (para işleminin tarihi ile ödemenin kaydedildiği
  andan hangisi geçse; işleme konmamış paradan sonradan ödenen taksit o gün ödenmiştir); **toplam** = ikisinin toplamı.
  Bugünkü borç `sum_of_debts() - sum_of_paid_installments()`tır.
- Gelecek tarihli kayıtlar bugüne, tarihsiz (`UNDATED_BEFORE`dan eski) kayıtlar sandığın ilk gerçek gününe sayılır.
- Aralık/dilim seçimi, dilim sonları ve tablo kuralları "Borç geçmişim" ile ortaktır (`general/utils.py` →
  `parse_history_selection`, `history_point_dates`, `values_at`, `last_day_of_month`); son seçim sandık başına
  `sandikv2-para-gecmisi` çerezinde durur (yolu sayfanın adresi). Tabloda ayrıca bir önceki satıra göre "Değişim" vardır.

## Cüzdan bağlantısı (`/cuzdan-baglantisi`, `/api/borc-gecmisi`)

Ana depodaki **Cüzdan** uygulaması (`myilmaz_tr/cuzdan/`, kişisel borç/alacak/varlık/zekât takibi) sandık borcunu
ve geçmişini buradan okur (kullanıcı istedi: sandık borcu diğer borçlarının yanında görünsün).

- **Kişisel API anahtarı**: kullanıcı menüsü → "Cüzdan bağlantısı" (`auth/page.py` → `api_token_page`). Biçim
  `<web_user_id>.<rastgele>`; `WebUser.preferences` Json'unda **yalnızca SHA-256 özeti** (`api_token_hash`) ve
  oluşturulma zamanı durur (`auth/db.py` → `set_api_token_hash`, diğer tercihlere dokunmaz, `Log` yazar). Anahtar
  bir kez gösterilir; yeni anahtar eskisini geçersiz kılar, "Anahtarı sil" bağlantıyı keser. Sayfa `no-store`.
  Doğrulama `auth/utils.py` → `get_web_user_from_api_token` (`hmac.compare_digest`; etkin olmayan kullanıcı reddedilir).
- **Uçlar `auth/requirement.py` → `@api_token_required` ile korunur** (`login_required`/`admin_required` gibi;
  kullanıcı istedi, doğrulama uç fonksiyonunun içinde yazılmaz). `Authorization: Bearer <anahtar>` başlığını okur,
  sahibini `g.api_web_user`a koyar; geçersizse 401 + JSON döner. Yanıt her durumda `no-store` + `X-Robots-Tag:
  noindex`tir. `current_user`a dokunmaz.
- **Anahtar yalnızca okuma yetkisi verir ve yalnızca `@api_token_required` taşıyan uçlara (bugün yalnızca
  `/api/borc-gecmisi`) geçer**; oturum açmaz. Bu dekoratör yalnızca okuyan uçlara konmalıdır.
- **Uç**: `GET /api/borc-gecmisi` (`general/api.py` → `debt_events_api`). Yanıt (`version: 1`) `general/utils.py` → `get_debt_events`: "Borç geçmişim" ile **aynı üyeler
  ve aynı olaylar** (`_mile_end_events`), dilimlenmeden, **borç** olarak (mil sonunun tersi), aynı günün olayları
  birleşik: `sandiks: [{sandik_id, member_id, name, currency, debt, events: [[gün, değişim], ...]}]`. Para birimi
  sayı değil kodla gider (`API_CURRENCY_CODES`: TRY/USD/EUR/XAU/XAG; altın/gümüş gramdır). Olayların toplamı
  `debt`tir ve "Borç geçmişim"in bugünkü değeridir (`tests/test_api_token.py` sabitler). **Yanıtın biçimi
  değişirse `version` artırılmalıdır**; Cüzdan tanımadığı sürümü reddeder. Yeni bir alan **eklemek** sürüm
  artırmaz (eski Cüzdan onu okumaz); var olan bir alanın anlamı değişirse artırılır.
- **Ödeme planı** (Cüzdan'ın "Aylık plan" sayfası için; kullanıcı istedi: sandık sandık aidat bilgisi çekilsin): her
  sandıkta `payments: [{term, contribution, installment}]` ve `undistributed`. `general/utils.py → get_payment_plan`:
  ödenmemiş (kısmen ödenmişse kalan) bütün aidat ve taksit kayıtları kendi aylarında, vadesi geçmişler dahil; üstüne
  gelecek `PAYMENT_PLAN_MONTHS` (36) ayın henüz oluşturulmamış aidatları ana sayfadaki "Gelecek ayların aidatlarını da
  göster" ile aynı formülle (`_future_contribution_amounts`) **hesaplanır, yazılmaz**. İşleme konmamış para düşülmez;
  hangi ödemeyi karşılayacağına Cüzdan karar verir (en eski ödemeden başlayarak). Kayıtlı ödemelerin toplamı −
  işleme konmamış para = `debt` (test sabitler).
- **Para hareketleri** (Cüzdan'ın "sandık hareketlerini hesaba işle" özelliği için; kullanıcı istedi: sandığa yatırılan
  para kendi banka hesabından düşülebilsin): her sandıkta `money_transactions: [{id, day, direction, amount, detail}]`
  (`general/utils.py → get_member_money_transactions`). `deposit` = üye sandığa para yatırdı (`TYPE.REVENUE`, üyenin
  hesabından çıkar), `withdrawal` = sandık üyeye para verdi (`TYPE.EXPENSE`: borç, iade; üyenin hesabına girer).
  Cüzdan hareketi `id` ile tanır (bir kez işlenir); `id`ler kalıcı olmalıdır. Alan eklendiği için `version` artmadı.
- Cüzdan Sandıkv2 ile aynı süreçte çalışırken (kökteki `app.py`) bu uca **ağa çıkmadan**, WSGI uygulamasına
  doğrudan istek atar; bu yüzden uç bir `before_request`/oturum yan etkisine dayanmamalı ve yalnızca okumalıdır
  (iç içe Pony `db_session`'ında çalışır).
- "Borç geçmişim" sayfasının altında bu sayfaya bir bağlantı vardır.

## Sandık yedeği (`/sandik/<id>/yedek`)

Kullanıcı istedi: gecelik site yedeğinin yanında her sandığın yöneticisine yalnızca o sandığa ait bir yedek; asıl önemli
olan Excel gibi okunabilir bir yedek, yanında SQL. Yalnızca isteyene, sıklığı yönetici seçer (her gün / her ay).

- **Yalnızca sandıkta yönetici yetkisi** (`SandikAuthorityType.is_admin`) olanlar (kullanıcı istedi; yazma/okuma yetkisi
  yetmez): `WebUser.get_admin_sandiks()`. Sayfa ve indirme uçları `sandik_authorization_required(permission="admin")`;
  sol menüde "Sandık yedeği" yalnızca onlara görünür. Site yöneticisi sayfayı açar ama e-posta tercihi koyamaz.
- **Dosyalar** `sandik/backup/sandik_backup.py`: `build_xlsx` (openpyxl; sayfalar: Özet, Üyeler, Hisseler, Para
  hareketleri, Aidatlar, Borçlar, Taksitler, Ödeme dağılımı, Kurallar, Yetkililer, Banka hesapları, güven bağlıda ayrıca
  Güven bağları ve Borç payları) ve `build_sql` (bellekte SQLite kurulup `iterdump()`; tablo/sütun adları MySQL'deki gibi
  küçük harf, çoka çok yetki tablosu `sandikauthoritytype_webuser`). Tutarlar sayı hücresidir, biçimi `#,##0.00 "₺"`
  (birimin sembolü). Üyeler sayfasındaki toplamlar `get_members_financial_summary`ten gelir, yani sitedekiyle aynıdır.
  Satır başına sorgu atılmaz (`prefetch`; borç/iade ile tahsilat bağı sözlükle kurulur). Yazdırma ayarı: yatay, tek
  sayfa genişliği.
- **Kişisel veri**: üyelerin telefonu, e-postası ve birincil IBAN'ı girer (kullanıcı istedi: yönetici bunları "Üye özeti"
  sayfasında zaten görüyor). Kullanıcı tablosundan parola özeti, TC, tercihler girmez; seyir defteri (Log) hiç girmez.
- **Tercih** `WebUser.preferences["sandik_backup"]` = `{"<sandık>": "daily"|"monthly"}`, son gönderim
  `["sandik_backup_sent"]` = `{"<sandık>": "YYYY-MM-DD"}` (`SandikBackupPreference`, entity değil). Varsayılan kapalı.
  Yazma `auth/db.py → update_sandik_backup_preference` (yönetici yetkisi olmayan sandık atılır) ve
  `mark_sandik_backup_sent`. Arayüz: sandıktaki yedek sayfası, `/tercihlerim` ve `/tercih/<token>`daki "Sandık yedeği"
  kartı (sandık başına seçim kutusu, `backup_frequency-<id>`; alan sayısı kişiye göre değiştiği için WTForms alanı değil).
- **Gönderim** `sandik/utils/sandik_backup_email.py`, gecelik akışın son adımı. Mükerrer engeli son gönderim günüdür
  (`SandikBackupPreference.is_due`): günlükte o gün, aylıkta o ay gönderildiyse gönderilmez; yani aylık yedek ayın ilk
  gecesi gider, tercih ay ortasında açılırsa ilki ertesi gece gelir, kaçan gece sonraki gece telafi edilir (hatırlatmadan
  farklı olarak burada kayıt tutulur). Kişi başına tek e-posta, sırası gelen bütün sandıkların dosyaları ekte; dosyalar
  sandık başına bir kez üretilir. Ekler `email_bot.send_html_email(..., attachments=[(ad, bayt, MIME)])`. Kapatma valfi
  ve test adresi hatırlatmalarla ortak; test adresine gönderim işaretlenmez. Şablon `email/sandik_backup.html`.
- Elle: `clock.py --yedek [--kuru] [--html=x.html]`.
- Duyurusu `announcement.py` → `sandik_yedegi` (kitle `isleyen_sandik_baskanlari`: işleyen sandıklarda yönetici yetkisi
  olanlar; özelliği açmış olana da gider, kullanıcı istedi; son gün 2027-01-31).
- Testler `tests/test_sandik_backup.py`.

## Parola sıfırlama (`/parola-sifirla`, `/parola-sifirla/<jeton>`)

Kurallar, metinler ve jeton `sandik/auth/password_reset.py`dedir; bu dosya myilmaz_tr deposundaki apartman,
davetiye ve family_tree uygulamalarındakilerle **birebir aynıdır** (yalnızca başındaki `APP_NAME` /
`TOKEN_SALT` bloğu farklı). Kullanıcı istedi: bütün uygulamalarda "Parolamı unuttum" aynı olsun. **Değişiklik
oralara da taşınmalıdır**; kuralların tamamı ana depo CLAUDE.md → "Parola sıfırlama (ortak modül)" bölümündedir.

Sandıkv2'deki eski sürümden farkları: kayıtlı olmayan adres için "Kullanıcı bulunamadı" demez (aynı yanıt), bozuk
bağlantı 500 vermez, jetonda parola özetinin tamamı (JWT) yerine kısa izi vardır (itsdangerous, 2 saat), e-postadaki
ad kaçırılır, istek sınırı vardır, e-posta ayarı yoksa sayfa bunu söyler (`bot/email_bot.py → is_configured`).
Şablon `auth/password_reset_page.html`; giriş sayfasındaki bağlantı "Parolamı unuttum". Testler
`tests/test_password_reset.py` (sayfalar myilmaz_tr deposundaki uygulamaların testlerinde sınanır).

## Gecelik işler ve hatırlatma e-postaları

`sandik/utils/clock.py` PythonAnywhere'de zamanlanmış görev olarak **her gece 01:01'de** çalışır ve
biter. PythonAnywhere web uygulamalarında **thread desteklenmez** ve istek/yanıt döngüsünden uzun
yaşayan alt süreçler öldürülür; bu yüzden dönemsel işlerin yeri Flask sürecinin içi değil bu
betiktir. Betik her gece çalıştığı için "hangi işin sırası geldi" kararı da burada verilir.

| İş | Ne zaman | Nerede |
|---|---|---|
| Vadesi gelmiş aidatları oluşturma | her çalıştırmada (idempotent) | `clock.beginning_of_each_month` |
| Ödeme hatırlatması — geçmiş + bu ayın ödenmemiş ödemeleri | kişinin seçtiği iki gün (varsayılan **1** ve **25**) | `reminder.run_payment_reminder` |
| Yönetici ön hatırlatması — yarın kime gidecek | isteyen yöneticiye, üyelerin gününden bir gün önce | `manager_reminder.run_manager_reminder` |
| Yeni özellik duyuruları | son günü geçmemiş her duyuru, hedef kişi başına bir kez | `announcement.run_announcements` |
| Sandık yedeği (Excel + SQL) | isteyen yöneticiye, seçtiği sıklıkta (her gün / her ay) | `sandik_backup_email.run_sandik_backup_email` |
| E-posta kuyruğunda kalanlar + eski satırların silinmesi | her çalıştırmada (asıl işi web işçisi yapar) | `clock.run_email_queue` |

**Tek bir hatırlatma vardır, kişi ayda iki gününü seçer** (`ReminderPreference`; tercih sayfasında
"1. hatırlatma", "2. hatırlatma"). İkisi de açılıp kapatılabilir; tercihi olmayan kullanıcı varsayılanları
kullanır, yani sistem baştan herkese gönderir. `reminder.is_reminder_day` bugünün iki günden biri olup
olmadığına bakar.

Eskiden "ay başı" (bu ay) ve "ay sonu" (bu ay + gelecek ay, hesaplanan aidat dahil) diye iki ayrı
hatırlatma vardı. Kullanıcı istedi (2026-11): gelecek ay kaldırıldı (bu ayı ödemiş üyeye gelecek ayın
aidatı "ödemeniz gereken" diye gidiyor, hangi aya ait olduğu anlaşılmıyordu), ikisi aynı olunca tek
hatırlatmaya, tek şablona (`email/payment_reminder.html`) ve tercih sayfasında tek karta indirildi. Bu ayı
bitmiş üyeye e-posta gitmez. **Tercih anahtarları (`reminder_month_start_day`, `reminder_next_month_day`) ve
form alanları (`month_start_*`, `next_month_*`) kayıtlı veriyle uyumlu kalsın diye eski adlarını korur**;
yalnızca 1. ve 2. günü tutarlar.

**Mükerrer gönderim, gün karşılaştırmasının tam eşitlik olmasıyla engellenir; veritabanında "bu
dönem gönderildi" kaydı tutulmaz.** Kişinin seçtiği gün ayda bir kez geldiği için iş o kişi için
ayda bir kez koşar. Karşılaştırma **aralığa çevrilmemelidir**: aralık, işin aynı ay içinde arka
arkaya birkaç gece koşması demektir ve o zaman kayıt tutmak zorunlu hâle gelir. Gün seçenekleri
**1-28** ile sınırlıdır (`ReminderPreference.MAX_DAY`): 29-31 seçilebilseydi o gün olmayan aylarda
hatırlatma hiç gitmezdi. İki gün aynıysa **tek e-posta** gönderilir.

Bunun bedeli, o gece görev hiç çalışmazsa o ayın hatırlatmasının kaçmasıdır. İki şey bu riski
küçültür: `clock.py` adımları birbirinden yalıtır (aidat oluşturma patlasa bile hatırlatma koşar,
bkz. `_step`) ve herhangi bir adım hata verince betik sıfırdan farklı çıkar — PythonAnywhere görev
çıktısını e-postayla gönderdiği için arıza görünür olur. Kaçan bir ay elle telafi edilir:
`python sandik/utils/clock.py --hatirlatma`.

**Görev saati gün sınırından uzak tutulmalıdır.** PythonAnywhere süreçleri UTC çalışır ve gün
kontrolü `date.today()` ile yapılır; 01:01 seçilmesi, görev birkaç dakika gecikse bile günün
değişmemesi içindir. `period_utils.current_period()` de aynı `date.today()`yi kullanır, böylece
e-postadaki "bu ay" üyenin sitede gördüğü "bu ay" ile aynı kalır.

### Yönetici ön hatırlatması (`sandik/utils/manager_reminder.py`)

Kullanıcı istedi: yöneticinin işlemediği bir ödeme yüzünden üye, ödediği tutar için hatırlatma almasın. İsteyen
yöneticiye, yönettiği sandıkta **ertesi gün** hatırlatma alacak üyeler bugünden bildirilir (konu: "⚠️ Hesap güncel
mi? Yarın N üyeye ödeme hatırlatması gidecek"); her üyenin adı, yarınki
e-postasında yazacak tutar ve işleme konmamış parası listelenir, sandık başına "Para girişi ekle" düğmesi vardır.

- **Tercih sandık başına ve varsayılan kapalıdır**: `WebUser.preferences["manager_reminder_sandik_ids"]`
  (`ManagerReminderPreference`, entity değil). Yalnızca o sandıkta **işlem girme yetkisi** olan (yönetici ya da
  `can_write`) kişi açabilir (`WebUser.get_managed_sandiks`); yetkisi kalkınca e-posta da kesilir. Yazma
  `auth/db.py → update_manager_reminder_preference` (yetkisi olmayan sandık kimliği atılır). Arayüz:
  `/tercihlerim` ve jetonlu `/tercih/<token>` sayfasındaki "Sandık yöneticisi bildirimi" kartı (yalnızca
  yönettiği sandık varsa görünür). Jetonlu sayfa bu yüzden yönettiği sandıkların **adlarını** da gösterir.
- **Her üyenin günü ayrıdır**: bugün, `reminder.is_reminder_day(web_user, yarın)` ile kimin yarın
  hatırlatma alacağına bakılır; kimse yoksa yöneticiye e-posta gitmez. Mükerrer engeli üyelerdekiyle aynı (tam
  gün eşitliği, kayıt yok). Yönetici başına tek e-posta, sandıklar bölüm bölüm.
- **Tutarlar yarınki e-postayla aynı fonksiyondan** gelir (`reminder.collect_member_section`). Ayın son günü yarın
  yeni ay başlar ve o ayın aidatları henüz oluşturulmamıştır: `current_term` parametresi verilir, aidatlar
  `_projected_contribution_rows` ile hesaplanır (yazılmaz). Testler: `tests/test_manager_reminder.py`.
- Gecelik akışta üye hatırlatmalarından sonra koşar (`_step`, ayrı adım). Kapatma valfi ve test adresi
  üyelerdekiyle ortaktır (`SANDIKv2_REMINDER_EMAIL_*`).
- Özelliğin duyurusu genel duyuru altyapısıyla gider (bkz. "Yeni özellik duyuruları"; anahtar `yonetici_on_hatirlatmasi`).
- Elle önizleme: `clock.py --yonetici-hatirlatmasi --bugun=2026-11-24 --kuru --html=/tmp/y.html`. Gecelik akışta
  `--html=x.html` verilirse yönetici e-postaları `x-yonetici.html`, duyurular `x-duyuru.html`ya yazılır.

### Yeni özellik duyuruları (`sandik/utils/announcement.py`)

Kullanıcı istedi: yeni özellikler ara ara e-postayla duyurulacak, ama her duyuru için kalıcı, ona özel kod
istenmiyor. Altyapı geneldir, **duyuru veridir**:

- **Yeni duyuru** = `ANNOUNCEMENTS`a bir `Announcement` satırı (`key`, `subject`, `audience`, `last_day`, isteğe
  bağlı `skip`) + `email/duyurular/<key>.html` (`email/duyurular/_layout.html`i genişletir, yalnızca
  `duyuru_icerik` bloğunu doldurur; selamlama, "tek seferlik" notu ve tercih bağlantısı kabuktadır). Şablona
  `data.name_surname`, `data.sandik_names` (hedef kitleye göre ilgili sandıklar), `data.preference_url` gelir.
  `tests/test_announcement.py` her duyurunun şablonu olduğunu ve basıldığını denetler.
- **Kişi başına bir kez**: gönderilene `WebUser.preferences["announcements"][<key>]` = zaman yazılır
  (`auth/db.py → mark_announcement_sent`). Başarısız gönderim ve test adresine gönderim işaretlenmez. **`key`
  sonradan değiştirilmez**, değişirse herkese ikinci kez gider.
- Gecelik iş son günü (`last_day`) geçmemiş bütün duyuruları dener: deploy'dan sonraki ilk gece gider, son güne
  kadar hedefe yeni giren de alır. Son gün geçince duyuru hiçbir şey yapmaz; **temizlik**: `ANNOUNCEMENTS`taki
  satır ve şablonu silinir (kişilerdeki işaretler zararsız kalır).
- **Hedef kitleler** (`AUDIENCES`, yeniden kullanılır): `isleyen_sandik_yoneticileri` (işleyen sandıkta işlem girme
  yetkisi olanlar), `isleyen_sandik_baskanlari` (yalnızca yönetici yetkisi), `isleyen_sandik_uyeleri`. "İşleyen sandık" istatistik sayfasının ölçütüdür
  (`intro/utils.py → collect_sandik_facts`, `is_recently_active`: etkin, ≥3 aktif üye, ≥20 para hareketi, son 6
  ayda hareket). Kullanıcı sordu: açılıp hiç kullanılmamış deneme sandıklarının yöneticilerine duyuru gitmesin.
  2026-11 gerçek veride bu ölçütle 15 yöneticiden 6'sı kaldı. Yeni bir kitle gerekirse buraya fonksiyon eklenir.
- Elle: `clock.py --duyuru=<key> [--kuru] [--html=x.html]` (son günü geçmiş olsa da gönderir; almış olana yine
  gitmez). Kapatma valfi ve test adresi hatırlatmalarla ortaktır.

### `sandik/utils/reminder.py`

- **Kişi başına tek e-posta.** Bir kişi birden fazla sandıkta üyeyse hepsi tek mailde bölüm bölüm
  listelenir (`general/utils.py` → `get_home_page_data` ile aynı yaklaşım).
- **Ödemeler e-postada tek tek listelenmez.** Sandık başına, **dönem dönem** (`terms`: "Geçmiş aylardan
  kalan" yalnızca varsa, bu ay) iki kalem gösterilir: aidat ve taksit; tutarı sıfır olan kalem yazılmaz.
  **Bu ay ödemesi olmasa da yazılır** ("✓ Ödenmemiş ödemeniz yok"; geçmiş aydan kalan varken görülür):
  kullanıcı sordu, tutarlar dönemlere ayrılmadan toplandığında hangi aya ait olduğu anlaşılmıyordu (2026-11). Sandık
  toplamı `contribution_total`/`installment_total` hâlâ üretilir. Ayrıntı için her sandık bölümünde
  sitedeki "Ödemelerim" sayfasına (`transaction_page_bp.payments_of_member_page`, `payments_url`)
  bağlantı vardır. Satır listeleri (`overdue`/`this_month`) toplamların kaynağı ve
  testler için hâlâ üretilir; her satır `kind` (`KIND_CONTRIBUTION`/`KIND_INSTALLMENT`) taşır.
- **Bütün sandıkların genel toplamı e-postanın en üstündedir** (birden fazla sandık ve tek para
  birimi varsa); sandık bölümleri onun dökümüdür.
- **Yalnızca ödemesi olan üyeye gönderilir.** `collect_reminder_data` hiç ödeme satırı bulamazsa
  `None` döner ve o kişi atlanır.
- Yeni sorgu yazılmaz: `transaction_utils.get_payments`, `member.total_of_undistributed_amount()`,
  `member.get_active_shares()` gibi mevcut yardımcılar kullanılır. `Member.web_user_ref`
  **`Optional`**'dır — `None` olan üyeler atlanmalıdır (`get_payments`'ın `order_by`'ı
  `p.member_ref.web_user_ref.name_surname` dereference eder ve patlar).
- **Henüz oluşturulmamış ayın aidatı hesaplanır, veritabanına yazılmaz** (`_projected_contribution_rows`).
  Üye e-postasında bu gerekmez; yönetici ön hatırlatması ayın son günü yarınki (yeni ayın) e-postasını
  hesaplarken o ayın `Contribution` satırları henüz yoktur (`create_due_contributions_for_share` aidatları
  yalnızca içinde bulunulan aya kadar oluşturur). Tutar `member.contribution_amount × aktif hisse` ile bulunur — bu,
  `transaction_db.create_contribution`'ın varsayılanıyla aynı formüldür, yani ayın 1'inde oluşacak
  kayıtla aynı sonucu verir. Kayıt zaten varsa (ör. elle oluşturulmuş) o hisse için satır üretilmez.
- Akış iki evrelidir: önce `db_session` içinde bütün veri **entity içermeyen düz sözlüklere**
  çevrilir (`collect_recipients`), sonra oturum kapalıyken şablon basılıp SMTP'ye çıkılır. Böylece
  `EmailBot`'un hata hâlindeki 60 sn'lik beklemeleri boyunca uzun bir veritabanı işlemi açık kalmaz.
- **`run_payment_reminder` kendisi mükerrer kontrolü yapmaz**, her çağrıldığında seçilen kişilere
  gönderir; engel `is_reminder_day()` içindeki tam gün eşitliğidir.
- İki kip vardır: varsayılan **gecelik kip** (`is_reminder_day`, herkesin kendi günleri) ve
  `manual=True` **elle kip** (`wants_reminder`, günü yok sayar ama **iki günü de kapatmış kullanıcıya
  göndermez**).
- E-postanın altındaki tercih bağlantısının adresi de `url_builder` gibi dışarıdan enjekte edilir
  (`preference_url_builder`); jeton üretmek uygulama bağlamı ister, testlerde `None` kalır.
- `render` ve `send` dışarıdan verilir; testler bu sayede Flask ve SMTP olmadan çalışır
  (`tests/test_payment_reminder.py`).

### E-posta gönderimi (`sandik/bot/email_bot.py`)

`SenderEmail`/`EmailBot` ham SMTP sarmalayıcısıdır; **aynı dosyanın sonundaki** modül seviyesi
yardımcılar (`create_email_bot_from_env`, `email_bot_session`, `send_html_email`,
`send_single_html_email`) uygulamanın tek kapısıdır. `SANDIKv2_EMAIL_BOT_*` anahtarları **başka
hiçbir yerde** `os.getenv` ile okunmaz.

- **Her mesajda tek alıcı.** `EmailBot.create_email_message` verilen adresleri virgülle `To:` başlığına
  dizer; toplu gönderimde bu bütün üyelerin adreslerini birbirine gösterirdi.
- Toplu iş için `email_bot_session()` / `_LazyEmailSender`: tek bağlantı açılır, hepsi onun üzerinden
  gider. Bağlantı **ilk gönderimde** açılır — betik her gece çalışıp çoğu gece hiç mail göndermez.
- Bir alıcıdaki hata döngüyü kesmez: kayda yazılıp sıradakine geçilir, sonuçta kaç tanesinin
  gönderilemediği raporlanır.
- `send_email` gönderen reddettiğinde (`SMTPSenderRefused`) 60 sn bekleyip yeniden dener; **deneme hakkı kalmadıysa
  beklemez** (`trials_remaining=0`, web işçisi bekletilmesin).

### E-posta kuyruğu (`sandik/utils/email_queue.py`, `EmailQueue`)

Kullanıcı istedi (2026-12): bir isteğin içinde oluşan e-posta istekte SMTP'ye çıkmasın, **veritabanındaki bir
kuyruğa** yazılsın; kuyruğu ayrı bir görev değil **web işçisi** boşaltsın. Bir istekten e-posta gönderen yeni kod
(site bildirimleri, ileride borç talebi ...) doğrudan `email_bot`u değil `email_queue.enqueue(to_address, subject,
html, source)`ı çağırır. Gecelik işin kendi e-postaları (hatırlatma, duyuru, sandık yedeği; yedek ekli) kuyruğa
girmez, betik zaten istek dışında çalışır.

- **Yazma isteğin veritabanı işlemindedir**: istek hata verip geri alınırsa e-posta da kuyruktan kalkar. HTML o anda
  basılır (şablon, mutlak adres, tercih jetonu uygulama bağlamı ister); konu tek satıra indirilir.
- **Boşaltma yanıt tarayıcıya gittikten sonradır** (`response.call_on_close`, `drain_safely`): Pony `db_session`'ı
  o sırada kapanmış, satır yazılmıştır. PythonAnywhere'de thread yoktur, istekten uzun yaşayan alt süreç öldürülür;
  gönderim aynı işçide olur ve o sürede işçi başka istek almaz. Bu yüzden bir boşaltma en fazla `WEB_MAX_ITEMS` (5)
  e-posta ve `WEB_TIME_BUDGET_SECONDS` (20 sn) sürer, tek SMTP bağlantısı açılır (yalnızca gönderilecek varsa) ve
  hata olunca beklenmez: yeniden deneme kuyruğun işidir.
- **Yeniden deneme**: gönderilemeyen satır `RETRY_DELAYS` (1 dk, 5 dk, 30 dk, 2 sa, 6 sa, 24 sa) sonra yeniden
  denenir, `MAX_ATTEMPTS` (7) denemeden sonra "gönderilemedi" (`FAILED`) olur; her hata sunucu hata günlüğüne
  `[HATA] E-posta gönderilemedi ...` diye yazılır, satırda `last_error` durur. Sunucuya bağlanılamazsa boşaltma durur
  (sıradakilerin hakkı yanmaz).
- **Sırası gelen satıra e-posta eklemeyen istekler de bakar** (`install`, `app.py → initialize_email_queue`): HTML
  yanıtlarında süreç başına en fazla dakikada bir (`CHECK_INTERVAL_SECONDS`) yanıttan sonra boşaltma çalışır; boşsa
  tek bir sorgudur. Gecelik iş (`clock.py`, ayrıca `--kuyruk`) kalanları gönderir, gönderilenleri 7, gönderilemeyenleri
  30 gün sonra siler (`cleanup`; satırlarda ad ve adres var).
- **İki işçi aynı satırı almaz**: satır önce `SENDING` olarak işaretlenip kaydedilir (Pony iyimser denetimi; kaybeden
  sıradakine geçer). Gönderirken öldürülen işçinin satırı `STALE_SENDING` (10 dk) sonra yeniden sıraya girer: e-posta
  iki kez gidebilir ama kaybolmaz.
- Kapatma valfi ve test adresi hatırlatmalarla ortaktır (`SANDIKv2_REMINDER_EMAIL_*`): valf kapalıyken ya da e-posta
  ayarı yokken kuyruğa yazılmaz ve kuyruk boşaltılmaz; test adresi **gönderim anında** uygulanır.
- Tablo alıcıyla ilişki kurmaz (kullanıcı silinse de gider) ve uygulamanın JSON yedeğine girmez. Yeni tablodur, şema
  taşıması gerekmedi.
- Testler `tests/test_email_queue.py`; `tests/conftest.py → smtp` fikstürü SMTP'ye çıkmadan gönderilenleri toplar.

### Site bildirimlerinin e-postası (`sandik/utils/notification_email.py`)

Kullanıcı istedi (2026-12): site bildirimleri (`general/db.py` → `create_notification`: üyelik başvurusu, güven bağı
isteği, sandığa katılan üye, yeni hisse, siteye üye olan ...) isteyene e-postayla da gelsin. **Tercih varsayılan
kapalıdır**: `WebUser.preferences["notification_email"]` (`NotificationEmailPreference`, entity değil; yalnızca `True`
açıktır), `/tercihlerim` ve jetonlu `/tercih/<token>` sayfasındaki "Site bildirimleri" kartı
(`auth/db.py → update_notification_email_preference`, `Log` yazar).

- **Hemen gider, her bildirim ayrı e-postadır** (kullanıcı günlük özet yerine bunu seçti). `create_notification`
  bildirimi oluşturunca `notification_email.queue()` çağırır: alıcı etkin ve istiyorsa e-posta **o anda** basılır
  (`email/notification.html`; adresler `seo.absolute_url` ile asıl adrese göre mutlaktır, altında tercih bağlantısı)
  ve **e-posta kuyruğuna** yazılır (bkz. "E-posta kuyruğu"; `source="bildirim"`). Gönderim yanıt tarayıcıya gittikten
  sonradır, sayfa SMTP'yi beklemez. Yeni bir bildirim için ek bir şey yazmak gerekmez.
- **Geri alınan bildirimin e-postası gitmez**: kuyruk satırı bildirimle aynı veritabanı işleminde yazılır
  (`rollback_and_reload`, işlem sonu hatası ikisini birlikte geri alır). İlk sürüm e-postayı `g`de tutup yanıttan
  sonra doğrudan gönderiyordu; kullanıcı istedi (2026-12), kuyruğa alındı.
- İstek dışında (gecelik iş, betik) oluşan bildirim e-postayla gitmez. E-posta ayarı (`SANDIKv2_EMAIL_BOT_*`) yoksa
  hiçbir şey yapılmaz; kapatma valfi ve test adresi hatırlatmalarla ortaktır (`SANDIKv2_REMINDER_EMAIL_*`).
- Konu bildirimin başlığıdır, tek satıra indirilir (adlarda satır sonu olabilir). Testler
  `tests/test_notification_email.py` (test istemcisi yanıtı kendiliğinden kapatmaz, `response.close()` çağrılır).

### Kullanıcı tercihi (`/tercihlerim`, `/tercih/<token>`)

Aynı formun iki giriş noktası vardır (`auth/page.py` → `_reminder_preference_page_base`):

| Yol | Kim | Kabuk |
|---|---|---|
| `/tercihlerim` | giriş yapmış kullanıcı (üst menü → "E-posta tercihlerim") | `utils/layout.html` |
| `/tercih/<token>` | e-postadaki bağlantı, **giriş gerektirmez** | `intro/_layout.html` |

- Jetonlu sayfa yönetim paneli kabuğunu kullanamaz (`utils/layout.html` `current_user` ister), bu
  yüzden tanıtım kabuğundan türer. Form gövdesi ikisinde ortaktır:
  `auth/parts/reminder_preference_form.html`. Genel form partial'ı (`utils/parts/form.html`)
  kullanılmaz, çünkü alanları "istiyorum + hangi gün" diye ikişerli gruplamak gerekiyor; iki kabuğun
  CSS'i ortak olmadığı için stiller o parçanın içindedir.
- **Jetonun süresi yoktur** (parola sıfırlamanın aksine): bağlantı kullanıcının posta kutusunda
  duruyor, aylar sonra da çalışmalı. Karşılığında yetkisi dardır — yalnızca hatırlatma günlerini
  değiştirir, hiçbir kişisel veri göstermez. Yükteki `email_address` doğrulanır, yani adres
  değişirse eski bağlantılar düşer (`auth/utils.py` → `get_web_user_from_reminder_preference_token`).
- **Adresler genel, etiketler geçici.** Sayfada bugün yalnızca hatırlatma günleri olduğu için
  kullanıcıya görünen etiketler ve fonksiyon adları ("E-posta ... tercihlerim",
  `reminder_preference_*`) e-postaya özeldir; **e-postayla ilgisi olmayan ilk tercih eklendiğinde**
  bunlar "Kullanıcı tercihlerim" / `preference_*` olarak yeniden adlandırılmalıdır. İkisi de ucuz.
  **Adresler ise (`/tercihlerim`, `/tercih/<token>`) bilerek baştan genel tutuldu, çünkü sonradan
  değiştirilemezler**: `/tercih/<token>` gönderilmiş e-postaların içinde, kullanıcıların posta
  kutusunda süresiz durur. Zorunlu kalınırsa eski adres kalıcı olarak yenisine yönlendirilmeli.
- **Veritabanında tek sayı, arayüzde iki seçenek.** Çeviri yalnızca `auth/forms.py` →
  `ReminderPreferenceForm.to_days()` / `fill_from_days()` içindedir; sayfa katmanı iki temsili
  birbirine karıştırmaz. Kutu işaretsizken gün seçici JS ile soluklaşıp `disabled` olur; gönderim
  anında tekrar açılır (disabled alan gönderilmez).
- **Bu sayfadaki göster/gizle JS'i bilerek jQuery değil, düz JavaScript'tir.** Depodaki alışılmış
  kalıp, sayfanın `js_block2` bloğunda jQuery ile `.toggle()` çağırmaktır (ör.
  `transaction/add_money_transaction_by_manager_page.html`), ama o kalıp burada kullanılamaz: form
  gövdesi iki kabukta paylaşılıyor ve **`intro/_layout.html` jQuery yüklemez** (yalnızca
  `utils/layout.html` yükler), dolayısıyla jQuery kullanılsa jetonlu sayfada sessizce çalışmazdı.
  Ortak, yeniden kullanılabilir bir göster/gizle yardımcısı `custom.js`'te yoktur.

### Şema taşımaları (`sandik/utils/migrations/`)

Pony eksik **tabloyu** oluşturur ama var olan tabloya **sütun eklemez**; dahası eksik sütunu görünce
`generate_mapping()`in **kendisi** `OperationalError: no such column` fırlatır. Bu çağrı `db_models`
import edilirken çalıştığı ve ana depodaki `app.py` dört uygulamayı da eager import ettiği için,
sütun eklenmeden kod güncellenirse **bütün site (myilmaz.tr dahil) açılmazdı**. Bu yüzden taşımalar
`db.bind()` ile `db.generate_mapping()` **arasında**, uygulama her açıldığında kendiliğinden çalışır:

```python
DATABASE_PROVIDER, DATABASE_PARAMS = migrations.database_target_from_env()
db.bind(provider=DATABASE_PROVIDER, **DATABASE_PARAMS)
if migrations.is_enabled():
    migrations.run_migrations(provider=DATABASE_PROVIDER, params=DATABASE_PARAMS, log=...)
db.generate_mapping(create_tables=True)
```

Böylece deploy **elle bir adım gerektirmez**: ana sitenin `/paw`ından git pull → reload yeter.

- **Yeni taşıma `steps.py` listesinin sonuna eklenir**, var olanlar değiştirilmez. `db_models.py`
  içindeki model de güncellenmelidir: taşıma var olan veritabanlarını, model sıfırdan kurulanları
  belirler; ikisi aynı sonucu vermelidir.
- Uygulananlar `schema_migration` tablosunda tutulur, her taşıma bir kez çalışır. İşlemler ayrıca
  kendi kontrolünü de yapar (sütun varsa eklemez, tablo yoksa atlar), yani elle müdahale edilmiş
  veya sıfırdan kurulmuş veritabanlarında da güvenlidir.
- Çok işçili sunucuda iki süreç aynı anda taşıma denerse, kaybeden kaydı görüp sessizce atlar.
- Hata **yukarı fırlatılır**: uygulamanın yarım şemayla açılmaması gerekir.
- `database_target_from_env()` hem `db.bind()` hem taşımalar tarafından kullanılır; ikisinin farklı
  veritabanına bakması "taşıma çalıştı ama uygulama eski şemayı görüyor" hatasına yol açardı.
- **MySQL'de tablo/sütun adları küçük harftir.** Pony'nin MySQL sağlayıcısı bütün tanımlayıcıları
  `lower()`lar (`pony/orm/dbproviders/mysql.py` → `normalize_name`), yani `WebUser` entity'sinin
  tablosu MySQL'de `webuser`dır; sqlite ve postgres'te ad olduğu gibi kalır. Taşımalar tabloya
  adıyla eriştiği için `Backend.normalize()` / `qname()` aynı kuralı uygular ve **üretilen bütün
  SQL `qname()` ile yazılır**. Bu atlanırsa MySQL'de tablo "yok" görünür, işlemler sessizce
  atlanır, taşıma uygulanmış işaretlenir ve sütun hiç eklenmediği için uygulama
  `generate_mapping`de patlar. `steps.py`de elle SQL yazarken `RunSql`in fonksiyon biçimi
  kullanılmalıdır (`lambda b: ... b.qname("WebUser") ...`).
- **`RunSql`e `table=` verilmelidir.** `AddColumn`/`DropColumn` tablo yoksa kendiliğinden atlar ama
  `RunSql` körlemesine çalışır; sıfırdan kurulan veritabanında (henüz hiç tablo yokken) "table
  doesn't exist" ile patlar. `tests/test_migrations.py` her `RunSql` adımında bunu kontrol eder.
- `AddColumn`ın `column_type`/`default` alanları **sağlayıcıya göre sözlük** de alabilir. Pony `Json`
  mysql/sqlite'ta `JSON`, postgres'te `JSONB`'dir; ayrıca **MySQL JSON sütununa DEFAULT kabul etmez**,
  bu yüzden orada sütun NULL eklenip satırlar `RunSql` ile doldurulur ve sonra NOT NULL yapılır.
  (Bu iki eklenti eşlerdeki sürümlerde de vardır; paketler birebir aynıdır.)
- MySQL bağlantı parametreleri `password` / `database`dir (`passwd` / `db` değil): PyMySQL 1.2'de eski adlar
  eskidi. `database_target_from_env()`in döndürdüğü sözlük Pony üzerinden olduğu gibi `pymysql.connect`e gider.
- Kapatmak için `SANDIKv2_AUTO_MIGRATE='0'`; o zaman elle: `python scripts/migrate.py`
  (`--durum` / `--kuru-calistir` seçenekleri vardır).
- **Testlerde kapalıdır**: `tests/conftest.py` `SANDIKv2_AUTO_MIGRATE=0` yazar. `Database.bind`
  yaması yalnızca Pony'nin bağlantısını yönlendirir; taşımalar kendi bağlantısını açar ve o,
  geliştiricinin gerçek `database.sqlite` dosyasına giderdi.

Paket `family_tree/family_tree/utils/migrations/` ile aynı tasarımdır. Her uygulama kendi klasörünün
dışına bağımlı olmadığı (ve Sandıkv2 ayrı bir submodule olduğu) için kod paylaşılmaz, **kopyalanır**;
birinde düzeltilen bir hata diğerine de taşınmalıdır.

### E-posta şablonları (`sandik/utils/templates/email/`)

Ortak kabuk **yalnızca `email/_layout.html`'de** tanımlıdır; yeni bir e-posta eklenirken kopyalanmaz,
`{% extends "email/_layout.html" %}` ile türetilip `email_content` bloğu doldurulur
(`intro/_layout.html` ile aynı kalıp). E-posta istemcilerinde harici CSS/JS ve
`url_for('static', ...)` çalışmadığı için: bütün stiller **satır içi**, düzen **tablo tabanlı**,
bağlantılar `_external=True` ile mutlaktır.

Tutarlar `tr_number_format` filtresiyle basılır; bu filtre `sandik/app.py` içinde tanımlı olduğu için
`clock.py` şablonu **kendi `create_app()` örneğinin app context'i içinde** basar. O örneğe
`SERVER_NAME` verilir (`_external=True` için gerekli) — web sürecine verilmez, yönlendirmeyi bozar.

### Elle çalıştırma

```bash
FLASK_DEBUG=1 ../venv/bin/python sandik/utils/clock.py --yardim
FLASK_DEBUG=1 ../venv/bin/python sandik/utils/clock.py --hatirlatma --kuru --html=/tmp/onizleme.html
```

`--kuru` hiçbir şey göndermez ve **kapatma valfinden etkilenmez** (önizleme her zaman çalışsın diye);
`--html=<dosya>` üretilen e-postaların HTML'ini gözle kontrol için dosyaya yazar. `--hatirlatma`
(eski adları `--hatirlatma-ay-basi` / `--hatirlatma-ay-sonu` da kabul edilir) gün kontrolünü atlar, yani ayın
herhangi bir gününde çalıştırılabilir — ama hatırlatmayı **kapatmış kullanıcılara yine gönderilmez**. `.env_debug`'da
`SANDIKv2_REMINDER_EMAIL_ENABLED="0"`dır: yerel çalıştırma yanlışlıkla gerçek üyelere mail atmasın.

### İlgili ortam değişkenleri

| Anahtar | Varsayılan | İş |
|---|---|---|
| `SANDIKv2_REMINDER_EMAIL_ENABLED` | `1` | Acil kapatma valfi (gerçek gönderimi durdurur) |
| `SANDIKv2_REMINDER_EMAIL_TEST_ADDRESS` | — | Doluysa bütün mailler bu adrese gider, konuya `[TEST]` eklenir |
| `SANDIKv2_REMINDER_EMAIL_SLEEP_SECONDS` | `2` | Gönderimler arası bekleme (Gmail hız sınırı) |
| `SANDIKv2_SERVER_NAME` | `sandikv2.myilmaz.tr` | `clock.py`'de mutlak adres üretmek için |
| `SANDIKv2_AUTO_MIGRATE` | `1` | `0` yapılırsa açılışta şema taşımaları çalışmaz (elle: `scripts/migrate.py`) |
| `SANDIKv2_EMAIL_BOT_SMTP_SERVER` | — | Boşsa adrese göre tahmin edilir (`SenderEmail.smtpserver_finder`) |

## Tanıtım sayfaları (`sandik/intro/`)

Giriş yapmadan görülebilen dört sayfa. Yönetim paneli düzenini (`utils/layout.html`) **kullanmazlar**;
kendi başına duran modern bir tanıtım sitesi görünümündeler.

| Yol | Şablon | İş |
|---|---|---|
| `/tanitim` | `about_page.html` | Sandık sistemi nedir, nasıl işler, kavramlar, sandık türleri |
| `/nasil-kullanilir` | `how_to_use_page.html` | Üye ve yönetici için adım adım kullanım kılavuzu + SSS |
| `/istatistikler` | `statistics_page.html` | Sistemin gerçek kullanım rakamları + giriş yapmışa seçtiği sandığın rakamları |
| `/borc-talebi-nasil-isler` | `debt_request_page.html` | Borç talebi özelliğinin anlatımı (bkz. "Borç talebi") |

- **Ortak kabuk `templates/intro/_layout.html`'dedir**: `<head>`, üst menü, alt bilgi, renk
  değişkenleri ve bütün bileşen stilleri (kart, adım listesi, tablo, not kutusu, SSS akordiyonu,
  CTA) yalnızca orada tanımlıdır. Yeni bir tanıtım sayfası eklenirken bunlar kopyalanmaz;
  `{% extends "intro/_layout.html" %}` ile türetilip `hero_block` / `intro_content` (gerekiyorsa
  `intro_css_block`, `intro_js_block`) blokları doldurulur.
- **Tema:** açık palet `:root`, koyu palet `:root[data-theme="dark"]` altındadır; `data-theme`
  her zaman `<head>`'deki küçük script tarafından **ilk boyamadan önce** yazılır (kullanıcının
  seçimi varsa `localStorage["sandikv2-tema"]`, yoksa `prefers-color-scheme`). Bu yüzden CSS'te
  `prefers-color-scheme` medya sorgusu **yoktur** — koyu palet tek yerde durur, ikinci bir kopyayla
  senkron tutma derdi olmaz. Üst menüdeki `#theme-toggle` düğmesi temayı değiştirip seçimi
  `localStorage`a yazar; kullanıcı seçim yapmadıysa işletim sistemi teması anlık takip edilir
  (`matchMedia` change dinleyicisi). Düğmenin simgesi **basınca geçilecek** temayı gösterir
  (`.to-dark` / `.to-light`).
- Üzerine **beyaz yazı gelen dolu zeminler** (birincil düğme, logo kutusu) `--brand-2` değil
  `--brand-solid` kullanır: `--brand-2` karanlık temada açılır ve beyaz yazı okunmaz olur.
  `color-mix()` kullanılan yerlerde öncesine düz bir değer yazılır (desteklemeyen tarayıcıda kural
  tamamen düşer).
- **Sayfa geneli açık tonludur.** Hero ve CTA blokları koyu gradyan değil, `--hero-bg` ile tanımlı
  hafif renk yıkaması kullanır (karanlık temada koyu karşılığı); yazılar normal metin renginde.
  Bu yüzden koyu zemin için yazılmış `.btn-white` / `.btn-light` sınıfları **yoktur**; hero ve
  CTA düğmeleri de `.btn-primary` / `.btn-ghost` kullanır.
- Hero yüksekliği satır içi `style` ile değil sınıfla ayarlanır (`.hero-sm`, istatistik sayfasında
  `.stats-hero`): satır içi stil medya sorgularını ezip telefonda düzeltilemez hâle getiriyordu.
- **Giriş yapmamış ziyaretçi `/` adresinde giriş formu yerine `/tanitim`'e yönlendirilir**
  (`general/page.py` → `index_page`). Giriş/kayıt sayfalarının ve yönetim panelinin alt bilgisinde
  de üç sayfaya bağlantı vardır.
- Sayfalardaki metinler **son kullanıcıya** yazılmıştır: entity adları, ERRCODE mantığı gibi iç
  ayrıntılar anlatılmaz. Fiyat/ücret iddiası da yoktur (sistemde ödeme akışı yok, söz verilmesin).

### Mobil

**Siteye ağırlıklı olarak telefondan giriliyor; bu sayfalarda mobil görünüm birincil önceliktir.**
Bir değişiklikten sonra 375 px (ve tercihen 320 px) genişlikte kontrol edilmeli, sayfanın yatay
kaymadığı doğrulanmalıdır (`document.documentElement.scrollWidth == clientWidth`).

- Kırılım noktaları: `860px` (tek sütuna iner, üst menü hamburger olur) ve `700px` (telefon).
- **Tablolar telefonda yatay kaydırılmaz, satır satır dizilir** (`@media (max-width: 700px)` içinde
  `table.tbl` blok'a çevrilir, `thead` gizlenir). Başlık satırının anlamı kaybolmasın diye
  ikiden fazla sütunlu tablolarda hücrelere `data-label="Sütun adı"` yazılır; CSS bunu `::before`
  ile üstte küçük etiket olarak gösterir. İki sütunlu "anahtar → açıklama" tablolarında gerekmez.
- Telefonda hero ve CTA düğmeleri tam genişliğe yayılır, menü bağlantılarının dokunma alanı
  büyütülür; `code` etiketlerindeki `white-space: nowrap` kaldırılır (formül örnekleri taşıyordu).
- Tema düğmesi telefonda da hamburger menünün **içinde değil**, üst çubukta hamburgerin yanındadır
  (menüyü açmadan ulaşılsın diye). Menü telefonda `position: absolute` olduğu için akıştan çıkar;
  bu iki düğmeyi sağa yaslayan `margin-left: auto` bu yüzden `.theme-toggle` üzerindedir.

### İstatistiklerdeki "çöp veri" elemesi (`intro/utils.py`)

İstatistikler yalnızca **gerçekten kullanılan** sandıkları kapsar; deneme amacıyla açılıp bırakılmış
sandıklar ve hiçbir sandıkta üyeliği olmayan kullanıcılar sayılmaz. Ölçütler modül başındaki
sabitlerdedir ve **sayfanın altında kullanıcıya da açıklanır** — biri değişirse metin kendiliğinden
güncellenir (sabitler şablona veri olarak geçirilir), ama sabitin adı değişirse şablon da
güncellenmelidir.

| Sabit | Varsayılan | Anlamı |
|---|---|---|
| `MIN_ACTIVE_MEMBER_COUNT` | 3 | Sandığın en az bu kadar aktif üyesi olmalı |
| `MIN_MONEY_TRANSACTION_COUNT` | 20 | Sandıkta en az bu kadar para giriş/çıkışı olmalı |
| `RECENTLY_ACTIVE_MONTH_COUNT` | 6 | Son hareketi bu kadar ay içinde olan sandık "işleyen" sayılır |

Ayrıca sandığın `is_active` olması gerekir. Kullanıcı sayısı da bu sandıklara bağlıdır: yalnızca
elemeden geçen sandıkların en az birinde **aktif üyeliği olan** `WebUser`'lar sayılır.

- `collect_sandik_facts()` eleme için gereken üç sayımı sandığa göre gruplanmış üç sorguyla alır
  (sandık başına ayrı sorgu atmaz).
- `Debt` üzerinde tarih alanı yoktur; yıllara göre dağılımda borcun tarihi olarak
  `d.sub_receipt_ref.money_transaction_ref.date` kullanılır.
- Sonuç `STATISTICS_CACHE_DURATION` (15 dk) boyunca **süreç belleğinde** önbelleğe alınır; sayfa
  herkese açık olduğu için her istekte toplu sorgu çalışmasın diye. Önbellek her worker için
  ayrıdır. Site yöneticisi `?yenile=1` ile önbelleği atlayabilir. Dönen sözlük paylaşıldığı için
  **değiştirilmemelidir**.
- Sayfanın **herkese açık yarısında** kişiye ya da tek bir sandığa ait bilgi gösterilmez; hepsi
  toplam değerdir.

### "Sandığınızın rakamları" bölümü (giriş yapmış kullanıcıya)

Giriş yapmış kullanıcı, **genel istatistiklerin altındaki açılır listeden** kendi sandıklarından
birini seçip onun rakamlarını görebilir (`utils.get_sandik_selection` → `collect_sandik_statistics`,
şablonda `g.sandik_selection`). Seçilen sandık için: öne çıkan dört kutu, "Para" ve "Üyeler ve
kayıtlar" kartları, yıllara göre borç grafiği ve sandığa giden bağlantı.

- **Bölüm sayfanın sonundadır**: genel istatistikler ("Bu sayılar nasıl hesaplanıyor?" kartı dahil)
  hiç bölünmeden akar, kullanıcıya özel kısım onların altına, CTA'nın üstüne gelir. Bir üstteki
  bölüm `soft` zeminde olduğu için bu bölüm düz zemindedir.
- **Seçim yapılmadıkça hiçbir şey hesaplanmaz**; bölüm yalnızca başlık + açılır listeden ibaret
  kalır, yani sayfanın geri kalanı herkes için eskisiyle aynıdır. Sandıkların hepsi birden
  listelenmez (uzun sayfa + gereksiz sorgu).
- **Seçim adres satırında taşınır** (`/istatistikler?sandik=<id>#sandigim`): sayfa yenilenince ya da
  bağlantı paylaşılınca aynı sandık açılır ve seçilmeyen sandıkların verisi HTML'e hiç girmez.
  Açılır liste `onchange` ile formu gönderir; javascript kapalıysa `<noscript>` içindeki "Göster"
  düğmesi görünür.
- **Sandık kümesi `WebUser.my_sandiks()`tir** (üyelik + sandık yetkisi). Bu, sandık detay sayfasının
  erişim kuralıyla (`to_be_member_or_manager_of_sandik_required`) aynı kümedir; yani burada
  kullanıcının zaten göremeyeceği bir veri gösterilmez. **Yetkilendirme bu kesişimden gelir**, ayrı
  bir kontrol yoktur: adrese başka bir sandığın kimliği yazılırsa seçim boş kalır (hata verilmez).
- **Çöp veri elemesi burada uygulanmaz**: kullanıcı, sandığı küçük ya da kapatılmış olsa da kendi
  rakamlarını görmelidir. Bu yüzden bu sayılar üstteki genel toplamlara girmiyor olabilir; bölümün
  girişi ve "Bu sayılar nasıl hesaplanıyor?" kartı bunu kullanıcıya yazar.
- **Önbelleğe alınmaz.** `get_statistics()` önbelleği bütün ziyaretçilerle paylaşılır, kişiye bağlı
  veri oraya konulamaz; seçili sandığın rakamları her istekte hesaplanır.
- Tek sandık tek para birimi demektir, birim gruplaması gerekmez: `collect_money_statistics`
  **tek elemanlı grupla** çağrılır ve genel bölümdekiyle aynı sözlüğü döndürür. `intro/db.py`deki
  sandık listesi alan sorgular da tek elemanlı listeyle çalışır.
- Genel bölümde karşılığı olmayan tek şey sandığın **son durumu** (`Sandik.get_final_status()`) ve
  işleme konmamış parasıdır; kasadaki para sandığa özel olduğu için sistem geneli için anlamsızdır.
- Öne çıkan kutulardaki kısaltma `short_amount_string`tir ve **işareti korur** (son durum eksi
  olabilir: "-2 bin").
- Kutuların ızgarası `.stat-grid`tir; `.stat-strip` aynı ızgaranın hero'nun altına taşan hâlidir
  (ikisi tek yerde tanımlıdır, kopyalanmaz).

## Ana ekrana ekleme (`/manifest.webmanifest`)

Kullanıcı istedi: iPhone'da "Ana Ekrana Ekle" ile kurulan uygulamada sayfa değiştirince üstte X'li, alan adlı bir
"uygulama dışı" çubuğu açılıyordu. Sebep web uygulaması tanımının (manifest) olmamasıydı: iPhone uygulamanın sınırını
simgenin eklendiği sayfanın klasöründen tahmin ediyor, alt sayfadan eklenen simgede o klasörün dışını "dışarısı" sayıyordu.

- Tanım `sandik/intro/utils.py` → `web_app_manifest`, adres `sandik/intro/page.py`dedir. `scope`, `start_url` ve `id` uygulamanın köküdür ve
  `url_for` ile üretilir: mount noktasında `/sandikv2/`, kendi alt alan adında `/`. iPhone simgesi `my_custom/img/apple-touch-icon.png` (180×180).
- `<link rel="manifest">` üç kabukta da (`utils/layout.html`, `intro/_layout.html`, `auth/auth_layout.html`)dadır; yeni bir kabuk şablonu eklenirse oraya da konmalıdır.
- **Ana ekrandan açılınca ilerleme çubuğu ve aşağı çekince yenileme** (kullanıcı istedi): `my_custom/js/home_screen.js`,
  üç kabukta manifestin hemen altında, `<head>` içinde `defer` olmadan yüklenir. Tarayıcıda bir şey yapmaz. Dosya
  myilmaz_tr deposundaki uygulamalardakiyle **birebir aynıdır** (kopyalanır, değişiklik oralara da taşınmalıdır;
  ana depodaki `myilmaz_tr/tests/test_home_screen.py` karşılaştırır). Kurallar ana depo CLAUDE.md → "İlerleme çubuğu ve
  aşağı çekince yenileme".
- **Android** (kullanıcı istedi): simgeler `my_custom/img/icon-192.png`, `icon-512.png` ve `icon-maskable-512.png`dir
  (maskelenebilir olan kenarından boşluk bırakılarak, köşesiz çizilmiştir). `apple-touch-icon.png` ile aynı görünümdür
  (dikey `#1a9bd7` → `#0b6a99` gradyan, simgenin yarısını kaplayan beyaz sandık) ve `logo.png`den üretildi: logo
  256 px olduğu için maske (eşik 128) 4 kat büyütülüp yeniden eşiklenmiş, sonra küçültülmüştür (kenarlar
  yumuşak kalsın diye). Chromium ile üretildi, betik depoda değildir.
- **Kısayollar** (`shortcuts`; Android'de simgeye basılı tutunca çıkar, iPhone yok sayar): Aylık ödemelerim
  (`/ana-sayfa`), Borç geçmişim, İstatistikler. Adresler uygulamanın sınırı içinde kalmalıdır (test sabitler).
- Service worker yoktur: çevrimdışı çalışma ve bildirim yok, kurulabilirlik için de gerekmiyor.
- Daha önce eklenmiş simgeler kendiliğinden güncellenmez: silinip yeniden eklenmelidir.
- Aynı fonksiyon myilmaz_tr deposundaki uygulamalarda da vardır (yalnızca ad, renk ve simge farklı);
  birinde yapılan değişiklik diğerlerine de taşınmalıdır. Test: `tests/test_web_app_manifest.py`.

## Arama motorları (SEO)

Yardımcılar **`sandik/utils/seo.py`** içindedir; `app.py` → `jinja2_integration` içinde
`seo.register(flask_app)` ile şablonlara açılır (`seo_canonical_url()`, `seo_absolute_url()`,
`seo_json_ld()`, `seo_breadcrumb_ld()`, `seo_faq_ld()`). Modülün kendisi: `site_url()`,
`absolute_url()`, `canonical_url()`, `trim_description()`, `json_ld()`, `breadcrumb_ld()`,
`faq_ld()`.

> Bu dosyanın birebir eşleri, aynı ana site altında yayınlanan diğer uygulamalardadır (Aile
> Ağacı, Davetiye); yalnızca ortam değişkeni öneki ve varsayılan adres farklıdır. Sandıkv2 ayrı
> bir depo olduğu (ve her uygulama kendi klasörünün dışına bağımsız olduğu) için kod paylaşılmaz,
> **kopyalanır**. O depolara erişiminiz varsa birinde düzeltilen hata diğerlerine de taşınmalıdır;
> yoksa bu not tarihsel bilgidir, bu dosya tek başına yeterlidir. Aynı ilke şema taşımalarında da
> geçerlidir (bkz. "Şema taşımaları").

### Asıl adres (canonical)

Aynı sayfa **birden fazla adresten** açılabiliyor: ana sitenin mount noktası
(`www.myilmaz.tr/sandikv2`), alt alan adı (`sandikv2.myilmaz.tr`), yerelde `localhost`, sunucuda
ayrıca `*.pythonanywhere.com`. Arama motoru bunu "kopya içerik" sayar ve hangisini göstereceğine
kendi karar verir; `<link rel="canonical">` ile asıl adres tek noktadan bildirilir.

Asıl adres **`SANDIKv2_SITE_URL`**den gelir; tanımlı değilse `sandik/utils/seo.py:DEFAULT_SITE_URL`
(`https://www.myilmaz.tr/sandikv2`) kullanılır. Uygulama başka bir alan adına taşınırsa
**değiştirilmesi gereken tek yer budur**; şablonlarda hiçbir şey değişmez.

**`SANDIKv2_SERVER_NAME` ile karıştırılmamalıdır.** O yalnızca `clock.py` içindir: gecelik iş bir
isteğin içinde çalışmadığı için `url_for(_external=True)`nin ihtiyaç duyduğu **host adını** verir
ve şema/yol taşımaz. `SANDIKv2_SITE_URL` ise tam adrestir (şema + varsa mount noktası dahil).

`absolute_url()` mount ön ekini **tekrarlamaz**: `url_for` mount noktasında çalışırken ön eki
(`/sandikv2`) zaten ekliyor, asıl adreste de aynı ön ek var. Canonical **isteğin kendi adresine
hiç bakmaz** — baksaydı hangi adresten girildiğine göre değişirdi ve canonical'ın var olma sebebi
ortadan kalkardı.

### Dizine girme kuralı

Üç kabuk, üç ayrı varsayılan:

| Kabuk | Kim kullanır | `robots` |
|---|---|---|
| `intro/_layout.html` | tanıtım, kullanım kılavuzu, istatistikler | **index, follow** |
| `utils/layout.html` | yönetim panelinin tamamı | koşulsuz **noindex** |
| `auth/auth_layout.html` | giriş, kayıt, parola | koşulsuz **noindex** |

Panel ve giriş kabukları `page_info.robots`a **bakmaz**: orada dizine açılacak bir sayfa yok,
koşullu yazmak yanlışlıkla açılmasına kapı bırakırdı. Sandıkv2'de kullanıcı içeriği (sandıklar,
üyeler, işlemler) hiçbir koşulda dizine girmez — `family_tree`/`davetiye`deki gibi kullanıcıya
sorulan bir "arama motorlarında çıksın" ayarı **yoktur**, çünkü herkese açık bir sandık sayfası
kavramı yok.

`LayoutPI` artık `description`, `robots` ve `image` alanları da taşır; tanıtım kabuğu bunları
`<meta name="description">`, Open Graph ve `og:image` olarak basar.

Bu arada iki eski hata düzeltildi: her iki kabukta `<html lang="en">` yazıyordu (sayfalar Türkçe)
ve `auth_layout.html`in `<meta name="description">`ı satın alınan angulr şablonundan kalma
İngilizce bir anahtar kelime listesiydi ("app, web app, responsive, ... AngularJS").

### robots.txt ve sitemap

`/robots.txt` ve `/sitemap.xml` `intro/page.py`dedir, içerikleri `intro/utils.py`de. Sitemap'e
yalnızca dört tanıtım sayfası girer.

**Uygulama bir ana sitenin altına mount edilmişse (`www.myilmaz.tr/sandikv2`) buradaki
`robots.txt` kimse tarafından okunmaz**: arama motorları bu dosyayı yalnızca alan adının kökünde
arar, yani o kurulumda geçerli olan dosya ana sitenindir ve buradaki sitemap'e `Sitemap:`
satırıyla işaret etmesi gerekir. Uygulama kendi alan adının kökünde çalışıyorsa (ör.
`sandikv2.myilmaz.tr`) buradaki dosya doğrudan geçerlidir.

Dizine girmemesi gereken sayfalar robots.txt ile **kapatılmaz**, `<meta name="robots">` ile
işaretlenir: robots.txt ile kapatılan bir sayfayı bot açamaz, dolayısıyla `noindex` etiketini de
göremez ve sayfa dizinde kalmaya devam eder. `DISALLOWED_PATHS` yalnızca gezilmesi anlamsız
olanları (API'ler, indirmeler, yedek, giriş isteyen bölümler) kapatır.

### Yapısal veri (schema.org)

`seo_json_ld(...)` / `seo_faq_ld(...)` `<script type="application/ld+json">` basar ve `<`, `>`,
`&` karakterlerini kaçırır. Sözlükler **şablonda değil `intro/utils.py`de** kurulur — Jinja'da
liste kurma (comprehension) yoktur — ve şablona `structured_data` / `faq_structured_data` olarak
geçirilip `head_extra` bloğunda basılır.

- `/tanitim` → `WebApplication` (`about_structured_data`). Ücretsiz olduğunun standart yazılışı
  sıfır fiyatlı `Offer`'dır.
- `/nasil-kullanilir` → `FAQPage`. **Soruların tek kaynağı `intro/utils.py:FAQ`dir**: hem
  sayfadaki akordiyon hem yapısal veri oradan üretilir. Google, sayfada bulunmayan bir cevabı
  yapısal veride görürse sayfayı işaretler; iki yerde ayrı yazılsaydı metinler zamanla ayrışırdı.
  **Yeni soru şablona değil bu listeye eklenir.** Cevaplarda yalnızca `<b>` gibi basit biçimleme
  kullanılmalıdır; yapısal veriye yazılırken etiketler atılır (`strip_tags`).

### Görseller

Simge **uygulamanın kendi logosudur** (`my_custom/img/logo.png`, açık bir sandık): tarayıcı
sekmesinde eskiden beri `favicon.ico` kullanılır, ikisi de olduğu gibi durur.

`apple-touch-icon.png` (180×180) ve `paylasim.png` (1200×630, `og:image`) bu logodan üretilmiştir:
şekil marka renkli zeminin üstüne beyaz olarak basılır. Logo tek başına `og:image` olamazdı —
256×256 karedir ve paylaşım görselinin 1200×630 olması beklenir.

**`logo.png` 8 bit gri bir PNG'dir ve şeffaflık daması resme gömülüdür**: zemin 85-93 arasında
dalgalanır, şekil 255'tir, arada hiç piksel yoktur. Bu yüzden üretimde maske ikilidir (eşik 128);
doğrusal bir eşleme damayı da soluk beyaz basıp paylaşım görselinde hayalet desen bırakıyordu.
Üretim düz Python + zlib ile yapılır (Pillow bağımlılığı yok); kaynak betik depoda değildir,
yalnızca çıktı dosyaları işlenir. Logo ya da marka rengi (`--brand`) değişirse bu iki dosya
yeniden üretilmelidir.

## Para birimi

Her sandığın bir para birimi vardır (`Sandik.currency`, varsayılan **Türk lirası**). Birim sandık
oluşturulurken seçilir; sonradan `/sandik/<id>/para-birimini-guncelle` sayfasından değiştirilebilir
(tür değişikliğiyle aynı kalıp: ana güncelleme formunda **yer almaz**, çünkü mevcut tutarların
anlamı değişir). **Değiştirmek tutarları çevirmez**, yalnızca gösterilen birimi değiştirir; sayfa
bunu kullanıcıya açıkça yazar ve kaydetmeden önce onay penceresi çıkarır.

Tek kaynak `sandik/utils/money.py` → `Currency.details`'tir; yeni bir birim eklemek oraya bir satır
eklemektir. `Sandik.CURRENCY` bu sınıfa işaret eder, yani `Sandik.TYPE` ile aynı kalıpta
(`Sandik.CURRENCY.TRY`, `Sandik.CURRENCY.strings`) kullanılır.

### "En küçük parça" (`unit`)

Her birimin bir **en küçük parçası** vardır ve sistemdeki **bütün tutarlar bunun katı olmak
zorundadır**:

| Birim | Sembol | En küçük parça | Sandık puanı böleni |
|---|---|---|---|
| Türk lirası / ABD doları / Euro | ₺ / $ / € | `1` | 1000 |
| Altın (gram) / Gümüş (gram) | gr | `0,1` | 10 |

Bu tek değer üç şeyi birden belirler:

1. **Gösterim hassasiyeti** — en az kaç ondalık basamak yazılacağı (TL'de 0, altında 1).
2. **Yuvarlama** — borcun taksitlere bölünmesi (`create_installments_of_debt`), güven bağlı
   sandıkta borcun paylara dağıtılması (`create_piece_of_debts`) ve ödemenin paylara dağıtılması
   (`Debt.update_pieces_of_debt`) hep bu adımla çalışır.
3. **Doğrulama** — tutar alanları `apply_currency_to_amount_field()` ile birime bağlanır: tarayıcıda
   `step`/`min`, sunucuda `AmountUnitValidator`. Bu, forma sandık verilmesini gerektirir; bu yüzden
   `EditMemberForm` de `sandik` parametresi alır. **Sandık oluşturma formu istisnadır**: birim aynı
   formda seçildiği için alanın `step`i önceden bilinemez, doğrulama `SandikForm.
   validate_contribution_amount` içinde sunucuda yapılır.

Para sütunları `DECIMAL(12, 2)`dir; `1` ve `0,1` buraya sığar, **şemaya dokunulmadı**. Daha ince bir
birim (0,001 gr) istenirse bütün Decimal sütunlarının ölçeği büyütülmelidir.

**Üretimdeki eski kuruşlu TL kayıtları olduğu gibi durur** ve kuruşlarıyla gösterilmeye devam eder;
birim kuralı yalnızca yeni kayıtlara ve sistemin hesapladığı tutarlara işler. Bu yüzden
`format_number` "en az birimin gerektirdiği kadar, gerekiyorsa 2 basamak" mantığıyla çalışır.

### Gösterim: tek bir biçimlendirici

- **Sunucu**: `money.format_amount()`. Şablonlarda `{{ tutar|money(g.sandik) }}` (filtre `app.py`de).
  Sandık nesnesi yerine para birimi kodu da verilebilir — e-posta şablonları entity taşımayan düz
  sözlüklerle çalışır (`{{ x|money(sandik.currency) }}`). Argümansız kullanım varsayılan birimi
  kullanır (sitenin kendi masrafları).
- **İstemci**: `custom.js` → `formatMoney()` / `formatMoneyWithSymbol()` / `amountAsFormValue()`.
  Birim `layout.html`de `window.SANDIK_CURRENCY = {symbol, places}` olarak basılır; sandık bağlamı
  yoksa varsayılana düşer. FooTable kolonlarındaki `currency_column_formatter` da buradan besleniyor.
- `tr_number_format` filtresi **sembol eklemez**, yalnızca sayıyı türkçe biçimler; tutarlar için
  `money` kullanılır.
- **Şablona `₺` elle yazılmaz.** Yeni bir tutar gösterirken bu iki yoldan biri kullanılmalıdır.

### Çok sandıklı toplamlar

Farklı para birimlerindeki tutarlar toplanamaz. İki yerde bu ele alınır ve **bütün sandıklar aynı
birimdeyken çıktı eskisiyle birebir aynıdır**:

- **Ana sayfa** (`general/utils.py`): durum tablosunun toplam satırı birim başına bir kez üretilir
  (`status_totals_by_currency`); tek birim varsa etiket sadece "Toplam"dır. Aylık ödemeler
  tablosundaki sandıklar arası toplamlar (`grand_total`, satır toplamları) birden fazla birim varsa
  hiç gösterilmez, yerine açıklamalı bir `–` konur (mobilde sütun eklememek için).
- **İstatistikler** (`intro/utils.py`): parasal toplamlar `money_by_currency` listesinde birim
  başına hesaplanır; öne çıkan kutu en çok sandığı olan birimi (`main_money`) gösterir. Sayaçlar
  birimden bağımsızdır. Kullanıcıya özel bölümde tek bir sandık gösterildiği için sorun
  kendiliğinden yoktur: tutarlar `|money(sandik)` ile yazılır.
- **Hatırlatma e-postası** (`utils/reminder.py`): her sandık bölümü kendi `currency`sini taşır;
  genel toplam yalnızca tek birim varsa yazılır.

### Borç limiti artık yuvarlanmıyor

`sandik_preferences.remaining_debt_balance()` kuralın verdiği değeri **olduğu gibi** döndürür.
Eskiden `math.ceil(x / 1000) * 1000` ile 1000'in üst katına yuvarlanıyor ve en az 1000 kabul
ediliyordu; bu, altın gibi birimlerde "hiç aidat ödememiş üye 1000 gr borç alabilir" demekti.
Kural formüllerinde artık **ondalık** kullanılabilir (`{hisse_toplam_aidat}*1.5`);
`rule_formula_validator` sayıyı rakam rakam değil bütün olarak okur.

## Dikkat edilmesi gereken yerler

- **Sayfa route'larında çıplak `rollback()` çağırma, `sandik.utils.rollback_and_reload()` kullan.**
  Pony'de `rollback()` o ana kadar yüklenen nesnelerin önbelleğini kapatır; hatadan sonra form sayfası
  yeniden çizilirken `g.sandik`, `g.member` ve oturum açmış kullanıcı (`g._login_user`) eski oturumun
  nesneleri olarak kalır ve sol menü `g.sandik.applicant_web_users_set`i okurken
  `DatabaseSessionIsOver` ile 500 verir (sunucuda 2026-09, `POST /sandik/<id>/islem-ekle`).
  `rollback_and_reload()` geri alıp `g` üzerindeki bütün entity'leri yeni oturumdan yeniden yükler
  (test: `tests/test_rollback_page.py`). `g` dışında tutulan entity'ler (yerel değişkenler) geri
  almadan sonra kullanılmamalıdır.
- **Para hesabında `int()`, `//`, `round()`, `math.ceil()` kullanma.** Tutarlar `Decimal`'dir ve
  sandığın para birimine göre ondalıklı olabilir. Yuvarlama gerekiyorsa `utils/money.py` →
  `ceil_to_unit()` / `floor_to_unit()` kullanılır ve adım **sandığın en küçük parçasıdır**
  (`sandik.unit()`). Tam sayı aritmetiği eskiden "ERRCODE 0017 / ERR U-POD-02" hatalarına yol
  açıyordu; `create_piece_of_debts()` ve `Debt.update_pieces_of_debt()` bu yüzden düzeltildi,
  geri döndürme.
- **Silme sırası önemlidir.** Bir hisse veya üye kapatılırken iade edilecek tutar hesaplanmadan
  *önce* ödemesi tamamlanmamış aidatlar silinmelidir (`remove_unpaid_contributions`). Aksi hâlde
  kısmi ödenmiş bir aidata yatan para hem "ödenmiş aidat" hem de "işleme konmamış para" olarak iki
  kez iade edilir ve gider işlemi aşırı dağıtılıp **ERRCODE 0013** hatası alınır.
  (Bkz. `sandik/sandik/utils.py` → `remove_member_from_sandik`, `remove_share_from_member`.)
- **Invariant'lar**: bir işlem bittiğinde her MoneyTransaction için `get_undistributed_amount() >= 0`
  olmalı; sandıktan çıkarılan üyenin `get_balance()` değeri `0` olmalıdır. Yeni bir akış yazınca
  bunları kontrol et.
- **ERRCODE'lar** kullanıcıya gösterilen hata mesajlarında geçer; kodda `ERRCODE: 00xx` diye ara.
  `db_models.py` içinde bu kontrolleri susturmak için eklenmiş `return` satırları görürsen bunlar
  geçici çözümdür — kök nedeni bulup kaldır.
- `Sandikv2Exception.detect_caller_function_name()` `inspect.stack()` kullanır; frame'in kaynak
  kodu okunamazsa (`code_context is None`) gerçek hata maskelenebilir. Yığındaki bir satırda
  "raise" kelimesinin geçmesi bir fırlatma olduğu anlamına gelmez (`pytest.raises(...)`); ayrıştırma
  bu yüzden başarısız olabileceğini varsayar — sadeleştirip `IndexError`'a geri dönme.
- **Entity hook'ları (`before_insert` / `after_insert`) yedekten geri yüklemede çalıştırılmaz.**
  Bu hook'lar "tek bir işlem yapılırken" geçerli iş kurallarını kontrol eder; geri yüklemede satırlar
  tamamlanmış bir anlık görüntü olarak yazıldığı için kurallar satır satır sağlanmaz. Örnek:
  `PieceOfDebt.before_insert` (ERRCODE 0018) borç verenin bakiyesinin verdiği borçtan büyük olmasını
  ister — borç geri ödendikten sonra bu doğru değildir, dolayısıyla geçmiş satır tekrar yazılamaz.
  `backup/db.py` → `entity_hooks_disabled()` bu yüzden vardır; türetilmiş alanlar yükleme sonrası
  `recalculate_derived_fields_for_all_rows()` ile topluca hesaplanır. Bu aşamada tutarsızlık
  bulunursa `InconsistentBackupData` fırlatılır ve **yükleme tamamen geri alınır**: tutarsız bir
  yedeği yükleyip uyarmaktansa hiç yüklememek tercih edilir. `backup/page.py` bu durumda
  `rollback()` çağırıp tutarsızlıkları ekranda listeler.
- **Kaynağa id ile erişen her yerde sandık kapsamı kontrol edilmelidir.** `requirement.py`
  dekoratörleri (`member_required`, `sandik_rule_required`, `money_transaction_required`,
  `contribution_required`) kaydı `sandik_ref=g.sandik` ile çeker; API'ler de `member` gibi query
  parametrelerini aynı şekilde daraltır. Aksi halde bir sandıkta yetkisi olan kullanıcı, adresteki
  sandık kendisininken başka sandığın kaydını okuyabilir/silebilir. Yeni bir dekoratör veya API
  yazarken bu filtreyi atlama.
- **Form alan adları entity sütun adlarıyla birebir aynı olmalıdır.** `page.py` katmanı
  `flask_form_to_dict()` çıktısını doğrudan entity'ye `**kwargs` olarak geçirir; uyuşmayan bir ad
  Pony'de `TypeError: Unknown attribute` (500) verir, eksik kalan `boolean_fields` anahtarı ise
  sessizce hep `False` olur. (`SandikAuthorityForm.is_admin` bu yüzden `is_primary` değildir.)
  `flask_form_to_dict(..., allowed=form)` verilmelidir: yalnızca formun kendi alanları alınır (bkz. "Güvenlik").
- **`Sandikv2UtilsException` türevlerinde `errcode` verilmezse** üst sınıftaki
  `0 < errcode < 1000` kontrolü asıl mesajı yok edip boş bir `ErrcodeException` fırlatır. Varsayılan
  bu nedenle `1`'dir; yeni istisna sınıflarında varsayılanı `0` bırakma.
- **Taksitlendirmede yuvarlama her adımda kalan tutar üzerinden yapılmalıdır**
  (`create_installments_of_debt`). Sabit bir taksit tutarı yukarı yuvarlanınca borç, son taksitlere
  sıra gelmeden bitebilir (ör. 100 ₺ / 30 taksit). Kural sıralamasında da (`raise/lower_order_of_
  sandik_rule`) komşu kural `order±1` ile aranmaz: silme sonrası boşluk kalabilir, komşu sıraya göre
  en yakın kayıt seçilir.
- **İstek başına değişen sözlükler modül seviyesinde tutulmamalı ya da kopyalanmalıdır.**
  `app.py` içindeki `HTTP_ERRORS` kopyalanmadan güncellenirse bir isteğin özel hata mesajı sonraki
  isteklere sızar.
- Pony ORM sorguları lambda içinde entity metodu çağırabilir (`c.get_unpaid_amount() > 0`); bunlar
  SQL'e çevrilir, dolayısıyla metot gövdesi SQL'e çevrilebilir olmalıdır.
- **Onay (yes/no) soruları için `window.confirm()` kullanılmaz.** Ortak tek bir Bootstrap 3 modal
  (`utils/parts/confirm_dialog.html`, `layout.html`'e include edilir; her sayfada tek örnek) ve
  `custom.js` → `showConfirmDialog(message, options)` kullanılır. `confirm()`'in aksine **asenkron**
  çalışır ve boolean değil, `CONFIRM_DIALOG_RESULT` içinden **üç** değerden biriyle çözülen bir
  Promise döndürür:
  - `CONFIRM` — onay düğmesi (varsayılan "Evet", `options.confirmText`)
  - `REJECT` — reddetme düğmesi (varsayılan "Vazgeç", `options.rejectText`)
  - `DISMISS` — X / Esc / karartılmış alan

  `REJECT` ile `DISMISS`'in ayrı olması bilinçlidir: bazı akışlarda "hayır" da bir işlem yapar,
  pencereyi kapatmak ise işlemi tamamen iptal eder. Bu yüzden reddetme düğmesinde `data-dismiss`
  **yoktur** (olsaydı X'ten ayırt edilemezdi) — kapatmayı `custom.js` yapar. İki seçenekli basit
  onaylarda `REJECT` ve `DISMISS` aynı şekilde ele alınır; kalıp `if (result === CONFIRM_DIALOG_
  RESULT.CONFIRM)` şeklinde yazılır (`if (result)` yazılmamalı, üç değer de truthy string'dir).

  İki kullanım kalıbı:
  - **Onaylı link** — `macros.html` → `button()` / `switch_button()` makrolarındaki `confirm_msg`
    parametresi hâlâ aynı şekilde kullanılır (bunlar `<a class="dialog-confirm"
    confirm-message="...">` üretir); `custom.js` bu linkin tıklamasını yakalayıp `preventDefault` +
    `showConfirmDialog()` ile yalnızca `CONFIRM` sonucunda `window.location.href` ile yönlendirir
    (bağlantı `data-method="post"` taşıyorsa, yani makroya `method="post"` verildiyse, CSRF jetonlu gizli
    bir formla POST eder; bkz. "Güvenlik"), `REJECT`/`DISMISS`'te hiçbir şey yapmaz. Yeni bir yerde onaylı link gerekiyorsa bu makrolar
    kullanılmalı, `confirm()`'e geri dönülmemeli.
  - **Onaya bağlı form submit'i** — bkz. `transaction/add_money_transaction_by_manager_page.html`
    (`askAndSubmit()`): iki düğme de formu gönderir (yalnızca gizli alanın `true` olup olmaması
    değişir), X ise formu **hiç göndermez**. `showConfirmDialog()` Promise döndüğü için submit
    handler'ında **soru sorulacağı anda** `e.preventDefault()` çağrılır, kullanıcı cevaplayınca
    `custom.js` → **`submitFormDirectly(form)`** ile (native, jQuery "submit" olayını tekrar
    tetiklemeden) gönderilir. Soru sorulmayan durumda `preventDefault` hiç çağrılmamalı ki
    `form_layout.html`'deki telefon alanı biçimlendirme gibi diğer submit handler'ları ve
    tarayıcının normal gönderimi eskisi gibi işlemeye devam etsin.

    **`form.submit()` ÇAĞRILMAZ, `submitFormDirectly(form)` kullanılır.** `CustomFlaskForm`
    türevlerinde alan adı `submit` olan bir `SubmitField` bulunur ve `utils/parts/form.html` bunu
    `name="submit"` ile render eder; HTML form elemanlarına alan adlarıyla da erişilebildiği ve
    alan adları metotları **gölgelediği** için `form.submit` metodu değil o input'u döndürür.
    `form.submit()` bu yüzden `TypeError: form.submit is not a function` verir — hata konsolda
    kalır, kullanıcıya yalnızca "hangi seçeneği seçersem seçeyim işlem tamamlanmıyor" olarak
    görünür. `submitFormDirectly()` metodu `HTMLFormElement.prototype`ten alır. Bu gönderim
    "submit" olayını tetiklemediği için tel alanı olan bir formda kullanılacaksa telefon
    biçimlendirmesi elle yapılmalıdır.

  **Soru metni yazarken:** iki seçeneğin de birer işlem yaptığı (yani reddetmenin "iptal" olmadığı)
  durumlarda soru "... yapılsın mı?" diye sorulup cevaplar "Evet/Hayır"a yüklenmez — bu, "Hayır ne
  yapıyor?" sorusunu doğurur ve dipnotla açıklamak gerekir. Bunun yerine soru **açık uçlu** sorulur
  ("Kalan para ile ne yapılsın?") ve iki seçenek `confirmText`/`rejectText` ile **düğmelerin üzerine**
  yazılır ("Vadesi gelmemiş ödemeler ödensin" / "Herhangi bir ödemeyle ilişkilendirilmeden dursun").
  Seçenekler düğmelerde yazınca iptalin nasıl yapılacağı görünmez kalır; bu yüzden `options.hint`
  ile "İşlemi hiç eklemek istemiyorsanız pencereyi (X) ile kapatınız." gibi bir satır eklenir.
  Uzun düğme yazıları Bootstrap'in `.btn { white-space: nowrap }` kuralıyla taşacağı için
  `confirm_dialog.html` içindeki stil bunları sarmalar ve dar ekranda alt alta dizer.
- **Form alanları ortak `utils/parts/form.html` ile render edilir**; alan tipine göre genel bir
  kalıp uygulanır. Tek bir sayfada bir alanı zenginleştirmek (yanına tuş koymak, placeholder'ı
  duruma göre değiştirmek) gerekiyorsa bu ortak partial değiştirilmez; sayfanın `js_block2`
  bloğunda jQuery ile yapılır. Örnek: `transaction/add_money_transaction_by_manager_page.html`
  seçilen üye + işlem türüne göre `#amount` placeholder'ını günceller, alanı `input-group` içine alıp
  hızlı doldurma tuşu ekler ve form altındaki bilgi satırlarından yalnızca ilgili olanı gösterir.
  Bootstrap **3** kullanılır; tuş gizlenirken `input-group` sınıfı da kaldırılmalıdır, aksi hâlde
  alanın köşe yuvarlaklığı bozulur.
- `MoneyTransaction.TYPE.REVENUE` **0** olduğu için JS'te işlem türü karşılaştırmaları katı (`===`)
  ve string üzerinden yapılmalıdır: seçim yapılmamış `<select>` boş string döndürür ve `"" == 0`
  JavaScript'te doğrudur — gevşek karşılaştırmada "türü seçilmemiş" durum "para girişi" sanılır.
- `DecimalField` tarayıcıda `<input type="number">` olarak render edilir. Bu alanlara JS ile değer
  veya placeholder yazarken **binlik ayraçsız, noktalı ondalıklı** biçim kullanılmalıdır (`1249.5`);
  gösterim için kullanılan Türkçe biçim (`1.249,50`) ne alana yazılabilir ne de sunucuda
  ayrıştırılabilir.
- **API'den gelen tutarlar JSON'da metindir.** Flask 3, `Decimal`'i `str()` ile yazar
  (`"14000.00"`); `app.py`deki `json_encoder` ataması Flask 2.3'ten beri hiç okunmaz. Form
  alanının değeri (`$("#amount").val()`) de metin olduğu için iki taraf da metinken `>`/`>=`
  **alfabetik** karşılaştırır: `"3000" > "14000.00"` doğru çıkar. JS'te tutar karşılaştırmadan önce
  iki taraf da `parseFloat` ile sayıya çevrilmelidir (bkz.
  `transaction/add_money_transaction_by_manager_page.html`: artan para sorusu bu yüzden 14.000 ₺
  borcu olan üyeye 3.000 ₺ girilirken de soruluyordu).
- Hesaplanan bir ipucunu (placeholder/öneri) "anlamsız" diye tamamen gizlemek yerine 0'a sıkıştırıp
  göstermek yeğlenir: değer beklenmedik şekilde 0/negatif çıktığında ipucunun hiç görünmemesi
  "özellik çalışmıyor" gibi algılanıyor.
- Veri değiştiren döngülerden sonra sorgu yapmadan önce `flush()` çağırmak güvenlidir.
- **Alfabetik sıralama `sandik/utils/sorting.py` → `turkish_sort_key` ile yapılır.** Python'un
  varsayılan sıralaması kod noktasına baktığı için türkçe harfleri (ç, ğ, ı, ö, ş, ü) listenin
  sonuna atar ("Zeytin" < "Çınar"); `str.lower()` de türkçe bilmez (`"IŞIK".lower()` → "işik",
  `"İZMİR".lower()` → "i̇zmi̇r" yani i + birleşik nokta), bu yüzden `turkish_lower()` I/İ harflerini
  önce elle çevirir. Anahtar büyük/küçük harf ayrımı yapmaz; noktalama ve rakamı harflerden önce,
  türkçede olmayan q/w/x'i latin sıralarında, şapkalı harfleri (â, î, û) aksansız hâllerinin
  yanında sıralar. Sandık listelerinin hepsi buradan geçer: `db_models.py` →
  `WebUser.my_sandiks()` (üst menü + ana sayfa), `general/utils.py` → ana sayfa tabloları,
  `sandik/db.py` → `sandiks_form_choices()` (üyelik başvurusu formu). Şablonda
  `| sort(attribute="name")` gibi bir filtre eklenirse bu sıra bozulur (jinja'nın `sort`u türkçe
  bilmez); sıralama python tarafında yapılmalıdır. **Üye adları hâlâ SQL'de sıralanıyor**
  (`order_by(lambda m: m.web_user_ref.name_surname.lower())`), sıraları veritabanı collation'ına
  bağlıdır; tablolardaki istemci tarafı (footable) sıralama da türkçe bilmez. Testler:
  `tests/test_turkish_sorting.py`.

## Güvenlik (2026-11 incelemesi)

Bir güvenlik incelemesinde bulunan açıklar kapatıldı; aşağıdaki kurallar yeni kod için de geçerlidir. Testler:
`tests/test_security.py`.

### Şablonda kullanıcı verisi

- **FooTable satırları ters tırnaklı JS şablon dizgisiyle (`` `{{ x }}` ``) yazılmaz.** Jinja'nın kaçırması
  `<>&'"` kaçırır ama ters tırnağı ve `${` ifadesini kaçırmaz; kayıt herkese açık olduğu için adı
  `` ${alert(...)} `` olan bir hesap, yöneticinin "Kullanıcılar" sayfasında ve üye listelerinde kod
  çalıştırıyordu. Hücre `{{ x|js_html }}` ile basılır (`app.py` → `js_html`): değer HTML'e karşı kaçırılır,
  sonra JSON dizgisi olur (`<`, `>`, `&`, `'` ve ters tırnak `\uXXXX`). FooTable hücreyi HTML olarak çizdiği için
  ikisi de gerekir. Bilinçli HTML (span/title, makro düğmeleri) içeren hücre önce kurulur, sonra aynı süzgeçle
  basılır; içindeki kullanıcı verisi otomatik kaçırılır, makro çıktısı `Markup` olduğu için bir daha kaçırılmaz:
  ```jinja
  {% set _cell %}<span title='ID: {{ m.id }}'>{{ m.web_user_ref.name_surname }}</span>{% endset %}"name": {{ _cell|js_html }},
  ```
  `title` içinde satır sonu/sekme gerekiyorsa `&#10;` / `&#9;` yazılır (JS dizgisindeki `\n` artık yorumlanmaz).
- **Çok satırlı metin `|nl2br` ile basılır**, `|replace("\n", "<br>")|safe` ile değil (o, HTML'i hiç
  kaçırmıyordu). `x|e|replace(...)` da çözüm değildir: `Markup.replace` argümanları da kaçırır, `<br>` yazı
  olarak görünür. Seyir defterindeki hata ayrıntısı `|log_exception_detail` ile basılır.
- **Bildirimler (flash) ve form hataları `|flash_message` ile basılır** (`layout.html`, `form_layout.html`,
  `parts/form.html`, giriş/tercih sayfaları): metnin tamamı kaçırılır, yalnızca `<b>`, `<i>`, `<br>` geri
  açılır (myilmaz_tr deposundaki uygulamalarla aynı). Bildirimlere üye/sandık adı ve istisna mesajları girer;
  eskiden `|safe` ile basılıyordu. Bağlantı içeren bir bildirim gerekirse `Markup(...).format(...)` verilir.
- Şablonlarda `|safe` yalnızca sunucunun ürettiği HTML'e (`form.open`, `intro/utils.py:FAQ`) kullanılır.

### CSRF ve POST

- `CSRFProtect` uygulama genelinde kuruludur (`app.py` → `initialize_csrf`; **Pony'den sonra**, bkz. ana depo
  CLAUDE.md). Jetonsuz/hatalı jetonlu POST, Türkçe bir 400 sayfası alır ("Güvenlik doğrulaması başarısız").
  HTTPS'te Flask-WTF aynı siteden bir `Referer` de ister: POST gönderen sayfa `Referrer-Policy: no-referrer`
  taşımamalıdır (`same-origin` kullanılır). Testler `base_url="https://localhost"` + `Referer` ile yazılır.
- **Durum değiştiren her uç yalnızca POST kabul eder** (GET 405). 2026-11'de POST'a çevrilenler: `/cikis`,
  `/kullanici/<id>/onayla|engelle`, `/banka-hesaplarim/<id>/sil`, `/bildirim/<id>` (okundu işaretler),
  sandıkta `u-<id>/gb-gonder`, `gb-<id>/onayla|kaldir`, `basvuru-onayla|reddet/<id>`, `uye-<id>/sil`,
  `uye-<id>/hisse-<id>/sil`, `sandik-yetkileri/<id>/sil`, `sandik-yetkilileri/<id>/kaldir`,
  `sk-<id>/yukari-tasi|asagi-tasi|sil`, `mt-<id>/sil`, `c-<id>/sil`,
  `butun-uyeler-icin-vadesi-gelmis-aidatlari-olustur`, `u-|s-|uye-<id>/odemeleri-yenile`, `wt-<id>/sil`.
- Bağlantı olarak duran işlemler: `macros.html` → `button(..., method="post")` / `switch_button(...,
  method="post")` ya da elle `<a href="..." data-method="post">`. `custom.js` tıklamayı `document` üzerinden
  yakalar (FooTable'ın sonradan çizdiği satırlarda da çalışır), gizli bir form kurup `csrf_token` ile POST eder
  (`postToUrl`); `dialog-confirm` ise önce onay sorar. Adresteki sorgu parametreleri (`?pay_future_payments=1`)
  korunur. Jeton `utils/layout.html` ve `auth/auth_layout.html`deki `<meta name="csrf-token">`dadır; tanıtım
  kabuğuna konmadı (herkese açık sayfalarda oturum çerezi açılmasın), oradaki formlar jetonu kendileri taşır
  (`/tercih/<token>`). jQuery AJAX'ın GET dışındaki isteklerine `X-CSRFToken` kendiliğinden eklenir
  (`ajaxSend`).
- İşlemden sonra geri dönüş `safe_referrer(varsayılan)` ile yapılır (`utils/__init__.py`): `Referer` yoksa
  ya da başka bir siteyse varsayılan adres. Çıplak `redirect(request.referrer)` yazılmaz (yoksa 500 veriyordu).
- `/api/borc-gecmisi` GET'tir ve etkilenmez (CSRF yalnızca POST/PUT/PATCH/DELETE'e bakar); Cüzdan'ın süreç
  içi isteği oturum açmaz, çerez yazmaz.
- CSRF jetonunun süresi yoktur (`WTF_CSRF_TIME_LIMIT = None`): sekme saatlerce açık kalsa da düğmeler çalışır; jeton oturuma bağlıdır.

### Giriş, yönlendirme, toplu atama, çerezler

- **Giriş denemesi sınırı** `auth/login_limit.py`dedir: myilmaz_tr deposundaki `apartman`, `cuzdan`,
  `davetiye`, `family_tree` uygulamalarındaki dosyanın **birebir kopyası** (hiçbir şey import etmez; değişiklik
  oralara da taşınmalıdır, `cmp` ile denetlenir). IP başına ve e-posta adresi başına ayrı sayaç, süreç
  belleğinde; kilit mesajı tektir, kayıtlı olmayan adres de sayılır. IP `password_reset.client_ip`
  (`X-Real-IP`, yoksa `remote_addr`).
- **`?next=` yalnızca site içi yolu kabul eder** (`utils.safe_next_url`; `//`, ters bölü, kontrol
  karakteri, tam adres reddedilir). Bu yüzden `next`e `request.url` / `request.base_url` (tam adres) değil
  `url_for(...)` verilir.
- **Toplu atama:** `flask_form_to_dict(..., allowed=form)` istekteki alanları formun kendi alanlarıyla
  sınırlar. Verilmezse elle eklenen `password_hash`, `is_active_`, `preferences`, `web_user_ref`, `sandik_ref`
  gibi adlar entity'ye yazılırdı (`/kayit`, `/bilgilerimi-guncelle`, banka hesabı düzenleme ...). Bütün
  `page.py` çağrıları `allowed=form` taşır; yeni çağrılar da taşımalıdır.
- Oturum ve "beni hatırla" çerezleri `HttpOnly`, `SameSite=Lax` ve (`FLASK_DEBUG` dışında) `Secure`dir.

## Listeleme sayfalarında performans

Üretim veritabanı MySQL'dir ve her sorgu bir ağ gidiş-dönüşüdür; sayfaları yavaşlatan şey tek tek
yavaş sorgular değil, **satır başına atılan sorgulardır** (N+1). 2026-10'da gerçekçi bir veriyle
(40 üyeli, 5 yıllık bir sandık) ölçüldü; "Sandıktaki ödemeler" sayfası 3678 sorgu atıyordu. Bu
bölümdeki kalıplar o çalışmadan kalmadır.

- **`get_paid_amount()` / `get_unpaid_amount()` / `get_undistributed_amount()` sorguların içinde de
  kullanılır** (`select(c for c in Contribution if c.get_unpaid_amount() > 0)` gibi); Pony bu
  metotların gövdesini SQL'e çevirdiği için gövde **tek bir `select(...)` ifadesi kalmak zorundadır**.
  Python'dan her çağrıldığında da ayrı bir SUM sorgusu atarlar.
- Listeleme için eşleri vardır: **`get_paid_amount_in_memory()`, `get_unpaid_amount_in_memory()`**
  (`Contribution`, `Installment`, `Debt`) ve **`MoneyTransaction.get_undistributed_amount_in_memory()`**.
  Bunlar tahsilatları (`sub_receipts_set`) bellekteki koleksiyondan toplar. Liste
  `prefetch(...)` ile çekildiyse hiç sorgu atmazlar; çekilmediyse koleksiyonu yükleyip yine doğru
  sonucu verirler. Pony koleksiyonu oturumdaki değişikliklerle eşit tuttuğu için önbellek eskimesi
  diye bir sorun yoktur. **Sorgu (lambda) içinde kullanılamazlar.**
- Toplu yükleme için `transaction/utils.py`deki `get_payments`, `get_debts`,
  `get_latest_money_transactions` **`prefetch_details=True`** alır. Sayfa şablonları bu listelerde
  `*_in_memory()` eşlerini çağırır; yeni bir listeleme sayfası da aynı şekilde yazılmalıdır.
- Şablonda ilişkili koleksiyonu `.order_by('lambda ...')` ile sıralamak her satırda sorgu atar;
  yüklenmiş koleksiyon Jinja'da `|sort(attribute='...,id')` ile sıralanır (`id`, eşit değerlerde
  sırayı sabit tutar). `.count() == 0` yerine `.is_empty()` yüklenmiş koleksiyonda sorgu atmaz.
- **`sr.debt_ref` bir sorgudur**: borç–tahsilat ilişkisinin sütunu `Debt` tablosundadır, yani her
  tahsilat için ayrı arama yapılır. Döngüde gerekiyorsa borçlar bir kerede alınıp
  `{debt.sub_receipt_ref: debt}` sözlüğüne konur (`sandik/utils.py` → `get_borrowing_priority`).
- Üye listesi toplamları ("Detaylı üye listesi") `sandik/utils.py` →
  `get_members_financial_summary()` ile üyeye göre gruplanmış sorgularla hesaplanır. Değerler
  `Member.sum_of_*()` metotlarıyla aynı olmak zorundadır; **bir metodun tanımı değişirse oradaki
  sorgu da değişmelidir**. `tests/test_bulk_amounts.py` bütün bu eşleri asıl metotlarla karşılaştırır.
- `Sandik.sum_of_contributions()` (dolayısıyla `get_final_status()`, sandığın son durumu) eskiden üye
  başına iki alt sorgu çalıştırıyordu ve MySQL'de tek başına ~200 ms sürüyordu; son durum detay,
  işlem ekleme, üye finansal durumu ve özet sayfalarında hesaplandığı için hepsini yavaşlatıyordu.
  Artık düz iki sorgudur.

Kalan bilinen maliyetler: "Sandıktaki ödemeler" bütün ödemeleri (binlerce satır, MB'larca HTML) tek
sayfada basar — süresinin çoğu artık Pony'nin nesneleri kurması ve şablondur, sunucu tarafı
sayfalama olmadan daha fazla kısalmaz. Güven bağlı sandığın özet sayfaları bağlı her üye için
bakiyeyi ayrı sorgularla hesaplar; borç limiti (`max_amount_can_borrow`) de hisse başına kural
değerlendirir.

## Kural formülleri (`sandik/utils/formula.py`)

Sandık kurallarının formülleri (`SandikRule.calculate_formula`) eskiden `cexprtk` ile (ExprTk C++ kütüphanesi)
hesaplanıyordu. Paket kurulu hâlde **~108 MB** tutuyordu ve PythonAnywhere'in disk kotası 2 GB'dir; 2026-11'de
yerine **simpleeval** (saf Python, tek dosya, ~36 KB, MIT) geçildi (kullanıcı istedi). `formula.py` onun üstünde
ince bir katmandır: `eval` yoktur, simpleeval formülü `ast` ile ayrıştırır ve yalnızca izin verilen işleçleri
(`+ - * /`, tekli `- +`, `< <= > >= == !=`) çalıştırır; ad, fonksiyon, metin, `//`, `**`, `%`, `^` ve formülde
olmaması gereken her karakter `FormulaError` (bir `ValueError`) verir.

- **Karar sunucudaki kurallara bakılarak verildi.** 2026-11'de 8 sandıkta 43 kural vardı ve hepsi şu biçimlerdeydi:
  sabit sayı, `{hisse_toplam_aidat}*3`, `{borc-miktari}<=19999`, `{hisse_toplam_aidat}*3<=5000`,
  `10*{uye_toplam_aidat}`, `{a}/{b}` (bir sandıkta değeri yalnızca `+` olan bozuk kurallar da var; ikisinde de hata
  verir). Bu kurallar gerçek borç tutarları ve 40.000 rastgele aidat toplamıyla iki hesaplayıcıda karşılaştırıldı:
  ~3,5 milyon hesaplamada sonuç **bit bit aynıydı**.
- ExprTk'in anlamını korumak için: sonuç her zaman `float`tır (karşılaştırma 1.0/0.0); sıfıra bölme hata değil
  inf/-inf/nan verir; sayılar float okunur (`1/-0` = -inf); baştaki sıfırlar atılır (`05` Python'da hatadır).
- **Bilinen fark:** ExprTk bazı ondalıkları 1 ulp farklı okur (`2.53*14`: ExprTk 35.42, simpleeval
  35.419999999999995). Formun kabul edeceği rastgele formüllerin ~%0,2'sinde görülür; tutarlar 2 basamaklı Decimal,
  taksit/hisse sayısı `int()` olduğu için sunucudaki kurallarda hiçbir sonucu değiştirmedi.
- **Form doğrulayıcısı `//` ve `**`'yı reddeder** (`sandik/utils.py → rule_formula_validator`): işaretler tek tek
  kabul edildiği için geçiyorlardı ve anlamları iki kütüphanede farklıdır (ExprTk'te `//` yorum başlatırdı,
  Python'da tam sayı bölmesidir). Sunucuda böyle bir kural yoktu.
- **Formül kural eklenirken bir kez hesaplanır** (kullanıcı istedi): `rule_formula_validator` karakterleri
  denetledikten sonra değişkenlerin yerine 1 koyup formülü `formula.py` ile hesaplar; hesaplanamazsa
  `InvalidRuleFormula` atar ve form "Formül eksik ya da hatalı yazılmış" der. Eskiden yalnızca karakterlere
  bakıldığı için `+`, `5<`, `{borc-miktari}*` gibi yarım formüller kaydediliyor, kural ilk kullanıldığında hata
  veriyordu (sunucuda değeri yalnızca `+` olan kurallar bu yüzden var; onlar kendiliğinden düzelmez). Boş koşul
  formülü hesaplanmaz (her zaman geçerli demektir). Sıfıra bölme hata değildir, deneme 1 ile yapıldığı için de
  çıkmaz.
- Testler `tests/test_formula.py`. Ortamda `cexprtk==0.4.1` kuruluysa sunucudaki kural biçimleri ve formun kabul
  edeceği rastgele formüller iki hesaplayıcıda karşılaştırılır; kurulu değilse atlanır. Hesaplayıcı değişirse bir
  3.9 ortamında çalıştırılmalıdır:
  `uv venv -p 3.9 /tmp/v39 && uv pip install -p /tmp/v39/bin/python -r requirements.txt -r requirements-dev.txt cexprtk==0.4.1`.
- Kuralları sunucudan okumak için PythonAnywhere konsolunda salt okunur bir sorgu yeterlidir (MySQL'de tablo adı
  küçük harf: `sandikrule`). API ile bir konsola komut göndermek için konsolun tarayıcıda bir kez açılmış olması gerekir.

### Değişkenler ve kural türleri

| Değişken | Değeri | Kullanılabildiği kural |
|---|---|---|
| `{uye_toplam_aidat}` | `whose.total_amount_of_paid_contribution()` | borç limiti |
| `{hisse_toplam_aidat}` | aynı | borç limiti |
| `{uyelik_ay}` | üyeliğin tamamlanan ay sayısı (`Member.membership_months`) | borç limiti |
| `{borc-miktari}` | istenen borç | taksit sayısı |

- Borç limiti hisse başına hesaplanır (`remaining_debt_balance` → `whose=share`); bu yüzden **`{uye_toplam_aidat}` de
  hissenin ödediği aidatı verir**, adının aksine üyenin bütün hisselerini toplamaz (eskiden beri böyle; değiştirmek
  sunucudaki kuralların sonucunu değiştirir). Taksit kuralı yalnızca `amount`, hisse kuralı hiçbir değişken almaz.
- **Kural türüne ait olmayan değişken kural eklenirken reddedilir** (`SandikRule.variables_of_type`,
  `sandik/utils.py → check_rule_variables_for_type`, `InvalidRuleFormula`). Eskiden kaydediliyor, değeri olmadığı için
  kural ilk kullanıldığında 500 veriyordu. Sunucuda zaten kayıtlı kurallar denetlenmez.
- **`{uyelik_ay}`** (2026-12, kullanıcı istedi): "yeni üye ilk N ay borç alamaz" sandık kuralıdır, borç limiti kuralına
  koşul olarak yazılır (`{uyelik_ay}<3` → `0`, en üstte). Borç talebi özelliği (PR #77) ayrı bir bekleme ayarı
  yerine bunu kullanır; kural limit üzerinden işlediği için yöneticinin elle verdiği borçta da geçerlidir.
  Ay, `relativedelta` ile tamamlanan aydır (15 Eylül → 15 Aralık'ta 3; 31 Ocak → 28 Şubat'ta 1); üyelik tarihi
  ileride ise 0. Testler `tests/test_membership_months.py`.

## Bağımlılıklar

Sunucu **Python 3.9**'dur: `requirements.txt`teki sürümler 3.9'u destekleyen son sürümlerdir (2026-11'de
güncellendi). `cexprtk` 2026-11'de kaldırıldı (kurulu hâlde ~108 MB), yerine `simpleeval` geldi (bkz. "Kural formülleri"). Uygulama ana sitenin altında yayınlandığında sunucuya kurulan, ana deponun kökündeki birleşik
`requirements.txt`tir; buradaki dosya onunla aynı sürümlerde tutulur.
`openpyxl` (3.1.5) 2026-12'de sandık yedeğinin Excel'i için eklendi; ana depoda başka uygulamalar için zaten kuruluydu.

## Yerelde çalıştırma ve test

```bash
FLASK_DEBUG=1 ../venv/bin/python run.py
```

`FLASK_DEBUG` ile `.env_debug` yüklenir. `SANDIKv2_DATABASE_PROVIDER` `postgres`/`mysql` değilse
sqlite kullanılır ve dosya `sandik/utils/database.sqlite` olur.

### Otomatik testler (`tests/`)

Yavaş yavaş büyütülen bir pytest paketi var (2026-08'de başladı). Kurulum ve çalıştırma:

```bash
../venv/bin/pip install -r requirements-dev.txt   # yalnızca pytest; üretime kurulmaz
../venv/bin/python -m pytest
```

- `tests/conftest.py`: `db_models`'ın normalde `sandik/utils/database.sqlite` dosyasına bağlandığı
  import-anı yan etkisini (bkz. "Alan modeli") ilk import'tan önce `Database.bind`'ı yamalayarak
  bellek-içi (`:memory:`) bir sqlite'a yönlendirir — gerçek/geliştirme veritabanına asla dokunmaz.
  `generate_mapping()` süreç başına yalnızca bir kez çalışabildiği için testler arası izolasyon her
  testten sonra tüm tabloları boşaltıp yeniden oluşturarak sağlanır (`drop_all_tables` +
  `create_tables`, `_clean_database` autouse fixture'ı).
- `tests/factories.py`: sandık/üye/hisse/aidat/para hareketi kurmak için ince yardımcı fonksiyonlar.
  Ham `Entity(...)` yerine gerçek `sandik/*/db.py` içindeki `create_*` fonksiyonlarını sarar (Log
  oluşturma dahil), böylece testler uygulamanın gerçek yoluna yakın kalır. Yeni bir senaryo
  kurarken önce burada uygun bir fabrika olup olmadığına bak, yoksa ekle.
- Testler `@db_session` dekoratörüyle yazılır (Pony sorguları bir session içinde olmalı).
- **Dış dünyaya çıkan işleri enjekte edilebilir yaz.** `reminder.run_payment_reminder` şablon basma
  (`render`), gönderme (`send`) ve adres üretme (`url_builder`) işlerini parametre olarak alır;
  `tests/test_payment_reminder.py` bu sayede Flask ve SMTP olmadan koşar. Yeni bir dış bağımlılık
  eklerken aynı kalıbı izle.
- Yeni bir modülü test ederken bu kalıbı izle: `tests/test_<modül>.py`, `factories`'ten fabrika
  kullan/gerekirse ekle, `assert` ile Decimal değerleri doğrudan karşılaştır (`==`, `int()`/`round()`
  kullanma — bkz. "Dikkat edilmesi gereken yerler").
- Bu paket dışında, tek seferlik bir akışı elle doğrulamak için hâlâ yukarıdaki yöntem (geçici
  script + `Database.bind` yaması) kullanılabilir; ama kalıcı değeri olan bir doğrulamaysa
  `tests/`'e eklemek tercih edilir.

## Veri onarım scriptleri (`sandik/bugfixs/`)

Bunlar `.env` üzerinden **gerçek veritabanına** bağlanır. Çalıştırmadan önce yedek al.

| Script | İş |
|---|---|
| `bugfix_1_redistribute_pods.py` | `PieceOfDebt` tutarsızlıklarını düzeltir |
| `bugfix_2_check_member_removal_consistency.py` | **Salt okunur.** Aşırı dağıtılmış/negatif para işlemleri, pasif ama bakiyesi sıfır olmayan üyeler, yarıda kalmış silmeler |
| `bugfix_3_fix_broken_member_removal.py` | Yarıda kalmış üye silmelerinin bıraktığı fazla iadeyi ve negatif para çıkışını onarır. Varsayılan kuru çalışmadır; yazmak için `--fix` gerekir, invariant'lar sağlanmazsa kendini geri alır |

## TODO.txt

Depo kökündeki `TODO.txt` serbest biçimli yapılacaklar listesidir; bilinen eksikler orada.

## Borç talebi (`/sandik/<id>/borc-iste`, `/sandik/<id>/borc-talepleri`)

Üyeler borç isteğini yöneticiye mesajla yazmak yerine siteden gönderir (tutar → ne zamana lazım → taksit → not);
yönetici talepler sayfasında kasaya ve sıraya göre öneriyi görür, parayı gönderince "işle" der ve para çıkışı + borç
sandığa yazılır. Kullanıcılara anlatım: `/borc-talebi-nasil-isler` (`intro/debt_request_page.html`; sandık ayarları,
"Borç iste" ekranı ve duyuru e-postası buraya bağlantı verir; davranış değişirse bu sayfa da güncellenmelidir).
PR #77'deki ilk sürüm Muhammed'in incelemesiyle (2026-12) aşağıdaki hâle getirildi.

- Modül `sandik/debt_request/`: `utils.py` (kurallar, sıra, tahmin), `api.py` (`debt_request_api_bp`, üyenin JSON uçları
  `/api/sandik/<id>/borc-talebi/durum|kontrol|tahmin|gonder|<id>/iptal`), `page.py` (üyenin sayfası yalnızca GET;
  yöneticinin ver/reddet formları), `forms.py` (`CustomFlaskForm`; ortak `utils/parts/form.html` ile çizilir),
  `requirement.py` (`debt_request_enabled_required`, sandık kapsamında arayan `debt_request_required(of_member=...)` →
  `g.debt_request`), `db.py`, `notify.py`.
- Özellik sandık başına açılır: **`Sandik.is_debt_request_enabled`** sütunu (taşıma `0003_borc_talebi`, her sandıkta
  kapalı başlar; ayrı ayar tablosu yoktur). **Ayar "Sandık bilgilerini güncelle" formundadır** (`UpdateSandikForm`,
  `update_sandik_page` → `boolean_fields`); oraya sandık detayındaki "Sandık bilgileri"nin kalem simgesinden gidilir,
  borç talepleri sayfası da bağlantı verir. Kapalıyken üye uçları 404, "Borç iste" sayfası bilgi verir.
- **Talep gönderme doğrulaması tektir**: sohbet de form görünümü de aynı JSON uçlarına gider; uçlar isteği
  `DebtRequestForm(meta={"csrf": False})` ile okur (Flask-WTF JSON gövdesini form verisi olarak alır; CSRF global
  `CSRFProtect` ile `X-CSRFToken` başlığından denetlenir) ve kurallara uygunluğu `utils.check_request`e sorar. Sohbet
  adım adım ilerlediği için `kontrol`/`tahmin` alanların bir kısmını doğrular (`validate_fields`).
- **Tutarlar metin olarak alınır ve Türkçe okunur** (`forms.AmountField` → `forms.parse_amount_text`; JS'te aynı kural
  `parseAmount`): "5.000" → 5000, "5.000,50" → 5000,50; noktadan sonra tam üç rakam varsa nokta binlik ayraçtır.
  Sayı alanı (`type=number`) kullanılmaz: "5.000" orada 5 oluyordu. Ekran tutarı yazıldığı gibi gönderir, sunucu
  okuduğunu ("5.000 ₺") geri döndürür ve üyeye öyle gösterilir. Harf içeren tutar alan hatasıdır.
- **"Yeni üye ilk N ay borç alamaz" ayar değil, kuraldır**: borç limiti kuralına en üstte `{uyelik_ay}<3` → `0`.
  Limit ve taksit tamamen sandık kurallarından gelir. Kural limiti 0 verirse üye talep gönderemez ve ekran "Sandık
  kurallarına göre şu an borç alamıyorsunuz" der (`utils.NO_LIMIT_TEXT`). Kurallar sayfasına bağlantı **yalnızca
  sandıkta okuma yetkisi olana** verilir (`sandik_rules_page` `read` ister); diğerine yöneticiye sorması söylenir.
- **Bir üyenin birden çok bekleyen talebi olabilir ve her talep limite ayrı ayrı bakar** (Muhammed istedi):
  bekleyenlerin toplamı limiti geçebilir, çünkü üye her birinin tarihinde o limite ulaşmış olabilir. Sıra planında
  da aynı üyenin öndeki talebi verilmiş sayılmaz. Talepten sonra limit düşerse limiti aşan talep "limit aşıldı" olur.
  Taksit sayısı 1 ile kuralın verdiği en fazla sayı arasında serbesttir.
- **Durumlar yalnızca bekliyor / reddedildi / iptal edildi**dir; "verildi"yi `money_transaction_ref` gösterir
  (`DebtRequest.is_given()`, `is_waiting()`, `status_str()`). O para işlemi silinirse (borç geri alındı) Pony bağı
  kendiliğinden boşaltır ve talep yeniden bekleyenler arasına döner; `transaction/` modülü borç talebini bilmez.
- Borç türü (planlı/acil) **yoktur** (kullanıcı kaldırttı); bütün talepler tek sıradadır.
- Sıra kuralı (`utils.py` başındaki açıklama): talep geldiği an değerlendirilir; resmi borç sırası
  (`get_borrowing_priority`) **yalnızca talep edenler arasında** önceliği belirler; sıradaki talebe kasa yetmiyorsa
  arkasındakiler onu geçemez. Borç sırasında önde olan biri sonradan talep ederse önce o alır. Yönetici kartında
  üyenin resmi sıradaki yeri "N / toplam hisse" olarak görünür.
- Kasa tahmini (`cash_forecast`): bugünkü kasa + gelecek aylarda vadesi gelecek ödenmemiş taksitler + aidatlar
  (henüz oluşmamış aidatlar aktif hisse × üyenin aylık aidatı). Vadesi geçmiş borçlar ve onaylanacak yeni borçların
  taksitleri sayılmaz. Üye de göndermeden önce aynı hesabı görür (`preview_for_member`, veritabanına yazmayan
  `HypotheticalRequest`).
- **Tahminin göründüğü yerde dört not her zaman yazar** (Muhammed istedi; ekranda `#dr-facts`, tanıtım sayfasında da):
  sıra ve "para şu ay birikir" tahmindir, değişebilir; herkes borcu bu ekrandan istemez, yönetici doğrudan da borç
  verebilir; burada söylenenler sandık ya da yönetici için yükümlülük doğurmaz; borç sırasında sizden önde olan biri
  sonradan talep ederse önce o alır.
- Üye ekranı (`member_page.html`) **her zaman sohbetle açılır**, düğmeyle form görünümüne geçilir (seçim
  saklanmaz). Form `DebtRequestForm` ile çizilir ama `gonder` ucuna JSON olarak gider; tahmin alanlar değiştikçe
  `tahmin` ucundan canlı güncellenir. "Bekleyen talepleriniz" listesi ortaktır (her talep için iptal, başlıkta "Yeni
  talep" düğmesi), dakikada bir yenilenir. Bağlantı kurulamazsa ya da cevap JSON değilse (ör. CSRF 400 sayfası)
  "Bağlantı kurulamadı" + "Tekrar dene" çıkar. Metinler "siz" diliyledir. Kasadaki tutar ve önündeki taleplerin
  toplamı üyeye görünebilir (Muhammed: sorun değil); başka üyelerin adı görünmez.
- Onay, yöneticinin elle para çıkışı girdiği sayfadaki doğrulamayı (`validate_money_transaction_for_expense`) ve
  `add_money_transaction`ı kullanır; ayrı bir borç yazma yolu yoktur.
- Bildirim yalnızca site bildirimidir (`create_notification`): yöneticilere yeni talep, üyeye sonuç. E-posta, alıcı
  "Site bildirimleri" tercihini açtıysa bildirimle birlikte **e-posta kuyruğundan** gider; ayrıca e-posta gönderilmez.
- Duyuru `borc_talebi` anahtarıyla `isleyen_sandik_baskanlari` kitlesine gider (son gün 2027-02-28); başkanı olduğu
  bütün sandıklarda özelliği açmış olan atlanır. Testler: `tests/test_debt_request.py` (iş mantığı),
  `tests/test_debt_request_pages.py` (yetki, CSRF, JSON uçları, sandık ayarı, tanıtım sayfası).
