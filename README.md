# KAN.US geliştirme deposu

[Sürüm adayları ve indirmeler](https://github.com/AryanWarrior1915/kanus-ops/releases) ·
[Yayın kapsamı ve doğrulama](release/README_TR.md)

[Mağaza sitesindeki panel indirme sayfası](https://shop.kanus.org/pages/kanus-panel-indir)
yayımlandı ve ana menüye bağlandı. Kullanıcının düzeltmesi doğrultusunda
varsayılan indirmeler kanus.org'daki özgün **Version 2026.11.06.12** paketleridir.
[Yayın kaydı](website/PUBLICATION.json), mağaza yayını ile kanus.org ana site
dağıtımını ayrı kaydeder. Özgün site için hazırlanan metin düzeltmesi canlı
HTML/JS hash'leri ve dört dilde sayfa görüntüleme ile doğrulandı.

## Geliştirme temeli: mevcut Version 2026.11.06.12

Mevcut panel dosya ekleri ve MCP/uygulama profillerini zaten içerir. Ayrı
`panel/` uygulaması onun uyumlu güncellemesi değildir; varsayılan yayın onu
yeniden derleyip mevcut sürümün yerine koymaz. Özgün .12 çalışma ağacı tam
eşleştirilmeden yeni kaynak paneli .12'nin devamı veya nihai ticari sürüm diye
sunulmaz. Yeni istemcinin kaynakları deneysel çalışma olarak korunur.

Eski kamu deposundaki `.12` kaynakları alt paketleriyle geri alınıp gerçek
masaüstü derlemesi denendi; `licensesrv` içindeki eksik `Store/Mail/Plan`
tanımlarında durdu. [Somut kaynak/derleme bulgusu](chatgpt-satis-hazir/docs/ORIGINAL_12_RECOVERY_TR.md)
eski arşivin güvenlik filtresi nedeniyle eksik olduğunu kendi belgesiyle gösterir.
Özgün Linux ve Windows ikililerinin kaynak tabloları toplam 68 proje yolu
gösterir; arşivde özgün GUI/model/ek/bağlantı dosyaları da eksiktir. Kaynak
envanteri, yeniden üretilebilir derleme veya ticari kabul yerine geçmez.
Yayımlanmış özgün Linux uygulaması için ayrı [sürüm/arayüz ve lisanssız işlem
sınırı kontrolü](release/original_client_smoke.py) eklendi.

Mevcut site için [noktasal ticari metin düzeltmesi](release/ORIGINAL_SITE_RELEASE_TR.md)
özgün .12 indirmelerini korur. Site paylaşımlı Hostinger hosting'indedir;
API VPS'sinden farklıdır. Paket GitHub yayınına eklenir; canlı Hostinger hesabı,
web kökü ve yayımlanmış dosyaların kimlikleri doğrulandı. Bu doğrulama sırasında
mevcut dosyalar tekrar yüklenmedi.

[Güncel ticari denetim](chatgpt-satis-hazir/docs/COMMERCIAL_RELEASE_AUDIT_TR.md),
iki ürünün doğrulanmamış teslim süresi cümlesinin kaldırılmasını ve açık kabul
gereksinimlerini kaydeder. Mevcut yönetici model kanalı `unlimited=true`
gerektirir; bu kanaldaki başarılı test, ücretli sınırlı lisansı veya kredi
hesaplaşmasını doğrulamaz.

## Yeni kaynak paneli

[Yeni Windows/Linux istemcisi](panel/README_TR.md) bu depoda tam kaynaklarıyla
geliştirilir. Lisans kaydı, metin dosyası ekleri, tamamlanmış model akışı sonrası
dosya inceleme/uygulama ve seçilebilir HTTP MCP/uygulama profilleri içerir.
Yeni istemci eski EXE'nin birebir kurtarılmış kaynağı gibi sunulmaz. Yayında
`KANUS-source-panel-<commit>.zip` adıyla eski `US-panel` paketlerinden ayrılır.

Mağazanın eksik [politika metinleri taslakları](web-policies/README_TR.md)
hazırlandı; mevcut Shopify bağlantısında politika yazma yetkisi bulunmadığından
yayımlanmadı. Ödeme/webhook/SMTP ve yeni istemcinin gerçek model/Windows GUI
kabulü, satışa hazır son sürüm olarak işaretlenmeden önce tamamlanmalıdır.

Bu depo KAN.US çalışma kitini, yayımlanmış Cloud/VPS paketlerinden SHA256 ile
doğrulanarak geri alınan Python kaynaklarını ve çevrimdışı regresyon testlerini
bir araya getirir. Eski operasyon arşivinin tamamı bu depoya taşınmadı.

## Kaynaklar ve durum

- [Cloud/VPS metin ve model hattı](chatgpt-satis-hazir/pipeline/README_CURRENT_TR.md):
  denetleyici, kaynak izni, sağlayıcı başlatma hataları ve çıktı devamı.
- [Çalışma kiti](chatgpt-satis-hazir/README.md): görsel motoru CPU kaynakları,
  ayrı Go görsel API paketi, planlar ve tarihsel kontrol listeleri.
- [Kabul ve açık işler](chatgpt-satis-hazir/docs/DEVAM_DURUMU_20261122.json):
  model/proje kanıtlarını genel ticari sürüm kabulünden ayırır.
- [Kaynak kökeni ve dosya hash'leri](SOURCE_PROVENANCE.json).

400 kayıtlı gerçek model devamı ve Linux panel proje testi geçmişte PASS verdi.
Windows manuel testi kullanıcı tarafından `windows OK` olarak bildirildi.
**Önceki US-panel EXE'sinin ve Go transport'unun tam Go kaynakları
bu depoda yoktur.** Yeni `KANUS-source-panel` istemcisi ise `panel/` kaynaklarından
yeniden derlenir. Yeni dosya eki ve HTTP MCP/uygulama profili arayüzleri
geliştirildi; eski çalışma ağacı kurtarılmış gibi sunulmaz. Ürünün tümü için
ticari sürüm kabulü verilmiş değildir.

## Çalışma politikası

Kullanıcının seçtiği mevcut ds-a100 politikası: günlük çalışma süresi ve günlük
başlatma sınırı kapalı; oturum 60 dakika, boşta kalma 10 dakika, görev penceresi
20 dakika, Cloud HTTP taşıması 30 dakika. Sayaçlar sıfırlanmaz. Sağlayıcının
tek istek token sınırı kaldırılmış değildir; doğrulanmış çıktı devamı kullanılır.

## Doğrulama

Canlı site kimliklerini kontrol etmek ve yetkili bir özgün kaynak kopyasının
asgari envanterini denetlemek için:

```sh
python3 release/verify_original_site.py
python3 release/check_original_source.py --source-root /path/to/authorized/original-source
```

İlk komut yalnız genel HTTPS okumaları yapar. İkincisi kaynak kodunu çalıştırmaz,
ithal etmez veya derlemez; eksik yolları ve dosya hash'lerini bildirir. Her iki
araç da kapsamı dışındaki masaüstü/ücretli müşteri kabulünü açık bırakır.

Python 3.12 ve Go 1.27.4 ile yapılan yerel regresyonda 413 testten 411'i geçti,
ikisi eksik dış kanıt/bağımlılık nedeniyle atlandı. Bu sonuç canlı dağıtım veya
GPU kabul testi değildir. GitHub Actions aynı çevrimdışı kontrolleri çalıştırır;
başarısı [Actions](https://github.com/AryanWarrior1915/kanus-ops/actions) sekmesinden izlenir.

```sh
cd chatgpt-satis-hazir/pipeline
python3 verify_recovered_sources.py
python3 -m unittest -v test_recovered_sources test_cloud_prepare test_registry_publish
cd cloud
python3 -m unittest discover -v
```

Diğer VPS, CPU ve Go test komutları
[CI dosyasında](.github/workflows/pipeline-regression.yml) yer alır.
CI model çağrısı, GPU başlatma veya canlı kurulum yapmaz. Transport ikilisi ve
model ağırlıkları Git'e alınmaz; gereken transport'un ayrı doğrulama akışı
[pipeline belgesinde](chatgpt-satis-hazir/pipeline/README_CURRENT_TR.md) açıklanır.

Sonraki [görsel API kaynak izni düzeltmesi](chatgpt-satis-hazir/docs/IMAGE_ADMISSION_FIX_20261216.md),
sıfır bütçe ve olumsuz oturum kararının izin olarak yorumlanmasını önler.
Bu değişiklik 13 ana Go testi ve altı ret senaryosuyla doğrulandı; canlı çalışma
politikası değişmedi. İlk aktarımın yukarıdaki test kaydı tarihsel olarak korunur.
