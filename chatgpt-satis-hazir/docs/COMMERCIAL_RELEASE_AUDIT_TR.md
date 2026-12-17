# Özgün .12 ticari kabul denetimi

Bu rapor mağaza, indirme bağlantıları ve ürün açıklamalarının doğrulanmış durumunu
kaydeder. Web-hosting yayını ayrı yayın makbuzuyla değerlendirilir. Mevcut özgün
**2026.11.06.12** paneli temel alınır; ayrı deneysel panel bu sürümün devamı
olarak sunulmaz.

## Tamamlanan kontroller ve düzeltmeler

- Mağaza ve panel indirme sayfası genel HTTPS üzerinden açılıyor. İndirme
  sayfası özgün .12 Windows ve Linux paketlerine bağlanıyor; ana menü bağlantısı
  mevcut. Deneysel panel birincil indirme değil.
- Aylık ve saatlik iki ürünün açıklamasından doğrulanmamış **10 dakika içinde
  e-postayla API anahtarı teslimi** cümlesi kaldırıldı. Shopify yazma sonucu ve
  genel ürün JSON'u ile doğrulandı. Fiyat, ürün durumu, varyant, SKU, süre ve
  hak miktarları değişmedi.
- Beş aktif kredi ürününün açıklaması değiştirilmedi. Tek istekli taslak kredi
  ürünü yayımlanmadı.
- İncelenen dijital ürünlerde fiziksel gönderim ve stok takibi kapalı. Takip
  kapalıyken bildirilen sıfır stok, ürünün tükendiği anlamına gelmez.

## Yönetici kanalı ile ücretli müşteri kanalı ayrımı

[verify_owner](../pipeline/cloud/kanus_go_bridge.py#L43), geçerli lisansın
`unlimited=true` olmasını [açıkça gerektirir](../pipeline/cloud/kanus_go_bridge.py#L65).
`/kanus-go` yolları
[bu yönetici doğrulamasından geçer](../pipeline/cloud/kanus_go_bridge.py#L584).

Bu kanaldaki başarılı model akışı ve çıktı devamı; sınırlı, ücretli müşteri
lisansının kabulünü, token politikasını veya kredi muhasebesini doğrulamaz.
Bu nedenle yönetici testi, kredi ürünlerinin **32 KiB girdi / 2.048 çıktı
tokenı** koşullarını kaldırmak için yeterli kanıt değildir. Dosya eki yükleme
kapasitesi de model isteğinin metin sınırıyla aynı ölçü değildir.

## Açık kabul gereksinimleri

- **Özgün kaynak ve yeni ikili:** eski kamu kaynaklarında lisans/depo
  tanımlarının ve özgün GUI/model/ek/bağlantı dosyalarının eksik olduğu saptandı. Sabit Linux ve
  Windows ikililerinin kaynak yolu tabloları toplam 68 proje yolu gösteriyor;
  korunmuş `pinned/v12` ağacı gerçek attachments çalışma ağacı değil. Tam kaynak
  kurtarılmadan yeni özgün .12 ikilisinin yeniden üretilebilir olduğu iddia
  edilmez.
  Göreve özel root erişimi kullanıcı tarafından onaylandı; geçici anahtar
  eklendi ve bağlantı girişimi sonrasında kaldırıldı. Mevcut Cloud ortamında
  TCP/SSH çıkışı kapalı olduğundan kaynak yedeğine buradan bağlanılamadı.
  Hostinger'ın mevcut VPS terminalinden salt okunur kaynak yolu çıktısı gerekir.
- **Ücretli uçtan uca akış:** amaçlanan müşteri yolu üzerinden sınırlı lisans,
  kredi rezervasyonu, başarılı/başarısız akış sonrası hesaplaşma, yinelenen
  istekte çift kesintinin önlenmesi ve bakiye geri okuması doğrulanmalı.
  Yönetici lisansı bu kabulün yerine geçmez.
- **Ödeme ve teslim:** ödeme, lisans kancasının doğru uygulama kimliğiyle
  olayı işlemesi, erişim hakkı oluşması ve gerçek teslim hâlâ kabul bekliyor.
  Teslim süresi cümlesinin kaldırılması teslim sistemini test etmiş olmaz.
- **Mağaza politikaları:** son canlı okumada yalnız gizlilik politikası vardı;
  bağlı Shopify uygulamasında `write_legal_policies` yetkisi yoktu. Hazır
  taslakların yayınlanması ayrı işlemdir. Eksik satıcı bilgileri uydurulmaz.
- **Görsel motor:** görsel GPU ve ücretlendirme kabulü, metin paneli testleriyle
  kapanmaz.

KAN.US lisans kancası uygulaması mağazada kurulu. Bağlı Shopify uygulamasının
gördüğü webhook listesinin boş olması, başka uygulamanın veya TOML üzerinden
tanımlanmış webhook'larının eksik olduğunu kanıtlamaz. Uygulama kimliği ve imza
doğrulaması incelenmeden yeni webhook ile yer değiştirme yapılmaz.

Bu kontrollerin sonucu henüz **`commercial_ready=false`**. Satış kabulü,
ayrı ayrı doğrulanmış kanıtlarla kapatılır.
