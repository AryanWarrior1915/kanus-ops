KAN.US — aynı kaynak izninde doğrulanmış yanıt devamı

Bu seçenek yeni uygulamadır. Tek istek için sağlayıcının koyduğu token sınırını
kaldırmaz; bu sınırın gerçek motor/başlatma ayarında doğrulanması hâlâ açıktır.
Native aday /props ve /tokenize için 404 aldığı için genel rotaya geçirilmedi.

output_recovery yalnız commerce rolünde, model-default isteğinde ve native kip
kapalıyken açılır. Gönderici/ManagedModelClient dosyaları mevcut hash'leriyle
doğrulanır. Eski sayısal uyumluluk zarfı kaldırılır; yeni sayısal token bütçesi
üretilmez. İlk istek mevcut sağlayıcı varsayılanını kullanır.

Yalnız finish_reason=length ve gerçek [DONE] birlikte görülürse devam çağrısı
gönderilir. Bütün özgün kullanıcı/sistem mesajları eksiksiz korunur. Üretilmiş
yanıtın yalnız son 4096 UTF-8 baytı assistant geçmişi olarak gönderilir; ilk
512 karakteri yapısal bağlam için JSON veri alıntısı olarak belirtilir. Bu
bir token hesabı değildir. Nihai çıktı sunucuda eksiksiz tutulur ve kırpılmaz.
Bu değişiklik önceki tüm üretilmiş geçmişi yeniden gönderme davranışını değiştirir;
özgün kullanıcı istemi veya sistem mesajı kırpılmaz. Son 96 karakter, ayrı
tek satırlı {"kanus_anchor":"..."} JSON
başlığında birebir doğrulanır. JSON yalnız taşıma başlığıdır; ana metne eklenmez.
Başlık/anahtar/değer veya yinelenen alan hatası reddedilir; kaçışlar ve Unicode
JSON ile çözülür. Köprü tutmadan suffix verilmez; orijinal veri kırpılmaz.

Her alt çağrı aynı ManagedResponse içindedir: aynı kaynak izni ve aynı sabit
son süre, aynı yetki kaydı, bir release; yeni kaynak rezervasyonu/VM komutu yok.
Alt çağrıların GPU süresi mevcut denetleyiciye tabidir. Yetki/iptal kontrolü,
request_window=600, günlük kapının kapalı olması, oturum=3600 ve idle=600 sürer.

Sonsuz tekrar yok: en fazla 16 sağlayıcı parçası, toplam 128 KiB görünür çıktı,
1 MiB tam istek ve her parça için 2 MiB tel verisi sınırı vardır. Bunlar token
tarifesi veya token sayısı değildir. Bağlam sığmazsa sağlayıcı hatası korunur;
istem kırpılmaz veya küçük bütçeyle gizli geri dönüş yapılmaz.

Kapanan bağlantı, eksik DONE/finish, başka finish nedeni, yanlış/boş köprü,
ilerlemeyen parça, sağlayıcı hatası veya boyut sınırı başarı üretemez. Son stop
ve DONE yalnız son gerçek sağlayıcı yanıtında gözlendiğinde dışarı aktarılır.
Panel sonucun tamamını ve işlem şemasını doğrulamadan dosyaları uygulamaz.

Kullanım sayaçları yalnız sağlayıcı bildirirse toplanır. Eksik sayaçta sayı
uydurulmaz, bayttan token tahmin edilmez. Bu kipin büyük yanıt kabulü tam
yapının, devamın kullanıldığının ve birleşmelerin doğrulanmasına dayanır;
“tek istekte 8192 sınırı kaldırıldı” iddiası üretmez.

Dağıtım mevcut servislerde ayrı commerce etiketiyle yapılır; mevcut watchdog
ve ana commerce trafiği korunur. VPS genel rotası ancak adayda küçük ve tam
büyük sonuç doğrulandıktan sonra taşınabilir. Sonra yayınlanmış Linux paneliyle
üç dosyalı proje denenir. Native Windows/GUI ayrıca test edilmelidir.

Önceki canlı ea36e41b... kaynağında küçük yanıt PASS, 400 kayıt stres testi
üçüncü çağrıda anchor_mismatch ile FAIL oldu (29308 görünür bayt, 2 length,
1 doğrulanmış köprü); genel rota değişmedi ve panel projesi çalışmadı.
Bu sonuç kapatılmadı. Yeni JSON başlıklı kipte 200 kayıtlı ayrı, sınırlı devam
regresyonu kullanılır: bounded_output_recovery, dataset_rows_requested=200.
Bu testin geçmesi eski 400 kayıt FAIL'ini PASS yapmaz; stress400_retest
NOT TESTED kalır. 600 saniyelik istek penceresi ve 60/10 değiştirilmez.

Sonraki 2284c987... kaynağında 200 kayıt 6019, 300 kayıt 7924 tokenla tek
çağrıda tamamlandı; devam kanıtı PARTIAL kaldı. Aynı kaynakta 400 tekrar testi
yine üçüncü çağrıda anchor_mismatch ile FAIL (29651 bayt, 2 length, 1 köprü).
Bağlam sınırının bu hatanın kök nedeni olduğu doğrulanmadı. Yeni aday, biriken
üretilmiş geçmişin sınırsız yeniden gönderilmesini önler; güvenli başlık hata
alt türlerini ve gerçek istek/geçmiş bayt ölçümlerini raporlar. Aynı 400 kayıt
senaryosu yeniden denenmeden kapanış veya satış PASS'i verilemez.

Yerel test komutları:
  cd cloud && python3 -m unittest discover -v
  cd .. && python3 -m unittest -v test_cloud_prepare test_registry_publish

Yerel sonuçlar Cloud arşiv manifestinde gerçek sayılarıyla kaydedilir.
Canlı model/büyük çıktı/proje kabulü bu metnin hazırlanmasıyla PASS olmaz.
