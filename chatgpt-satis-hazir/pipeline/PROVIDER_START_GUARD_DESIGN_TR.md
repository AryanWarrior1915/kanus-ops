# GCP asenkron başlatma sonucu koruması

Bu yeni kod, mevcut GCEProvider'ın yerine yazılmış veya kurtarılmış bir kaynak
değildir. Çalışan799 revizyonunun imajından hash zinciriyle doğrulanan
`gce_provider.py` SHA256'sı:
`f2de2bc53ce4e292ab71d915234941b7ceea42de645c8de8d3d838bc5ced5667`.
KaynakAST sabitleri gizlenmiş projeksiyonundan doğrulanan arayüz: start,
stop, describe, model_ready ve transport(method,path,body=None).

Sorun: start asenkron Compute Operation döndürüyor; mevcut denetleyici bu
sonucun DONE+error alanını okumayıp sadece VM hazır olmasını bekliyor.
Başarısız start intent'i normal release ile temizlenmiyor. Son doğrulanmış
sağlayıcı hatası ZONE_RESOURCE_POOL_EXHAUSTED_WITH_DETAILS/503 idi; bu tarihsel
kanıt, bugünkü kapasiteyi göstermez. Satış/genel kabul NO-GO olarak kalır.

Yeni opt-in mod: `cloud_prepare.py --provider-start-guard`.
Günlük runtime ve günlük start kapıları kapalı, oturum3600, idle600,
request1200 ve HTTP1800 korunur. Boot ve heartbeat değerleri mevcut policy'den
alınır; üretim değeri tahmin edilmez veya değiştirilmez. Diğer worker'lar aynı.

Guard yalnız hash'i doğrulanmış GCEProvider'ın varsayılan _http bound
transport'unu kullanır. Token, anahtar veya ayrı auth istemcisi oluşturmaz.
Google HTTPS API kökü, yalnız doğrulanan kaynak AST'deki Request sabitinden
alınır; mevcut token/TLS/NoRedirect davranışı korunur. İstek/VM kimliği, zone,
project, operationType=start, selfLink ve targetLink doğrulanır. Operation
GET/list URL'leri yalnız aynı yetkili projenin aynı bölgesindeki start işi içindir.

Her yetkili model isteği en fazla bir yeni start işine yol açar. Pending işte
aynı operation GET ile izlenir. Terminal hata geldiğinde kapalı hata kodu
(provider_capacity_unavailable, provider_quota_exceeded vb.) hemen döner;
yeni UUID ile otomatik tekrar başlatma yapılmaz. Ham GCP mesajı veya lisans
çıktıya/DB'ye kaydedilmez. Saklanan ek metadata sadece operasyon adı ve kapalı
hata kodudur. Başarı için gerçek model stop/DONE ve dosya kabulü ayrıca gerekir.

Terminal hatada mevcut aktif lease'ler varken start intent'i silinmez: diğer
istekler aynı başarısızlığı görür ve ikinci start POST oluşturmaz. Sonraki ayrı,
yetkili istekte aktif lease yoksa eski operasyon GET/list ile tekrar doğrulanır.
Yalnız DONE+error, doğru target/request id ve VM TERMINATED doğrulanırsa aynı
id/epoch için CAS ile bu başarısız runtime intent bırakılır. Sayaçlara, planlara,
lisanslara, görev dosyalarına veya müşteri verisine dokunulmaz. Orijinal _observe
normal oturum/gün muhasebesini sürdürür; manuel sayaç sıfırlama yoktur.
Belirsiz history, başka VM, başarılı/pending iş, aktif görev veya yarış varsa
silme/yeniden başlatma yapılmaz. Mevcut intent'in GC'den kaybolması fail-closed.

İptal, lease ve değişmez boot deadline'ı izlenir; guard ekstra süre vermez veya
VM stop çağrısı eklemez. Yalnız orijinal watchdog60/10 politikası kapatır.
Metadata-only owner GET `/kanus-go/v1/resources/start-status` yazma, start,
model isteği veya sayaç güncellemesi yapmaz. VPS kabulü önce bu yanıtı doğrular.

Cloud aşaması aynı mevcut hizmette ayrı commerce etiketi hazırlar;799 kaynağının
doğrulanmış60/10 ve günlük kapıları kapalı watchdog'u yeniden kullanılır.
Ana commerce ve VPS rotası400 kayıt/gerçek devam kabulüne kadar korunur.
Cloud aşaması model/VM başlatmaz. Yeni SKU/IAM/SSH veya ücretli hizmet yoktur.

Yerel kanıt, sentetik provider arayüzü + gerçek arşivcontroller/SQLite ile
testtir. Üretimdeki sağlayıcı dosyasını fixture'dan oluşturmaz; varsayılan
hash denetimi bu fixture'ı özellikle reddeder. NativeWindows, gerçek GPU ve
bugünkü provider kapasitesi bu yerel testlerle PASS sayılmaz.
