# KAN.US kaynak paneli — yeni uygulama

Bu klasör eski EXE'nin kaydedilmemiş kaynaklarını geri aldığı iddiasında değildir.
Yeni, ayrı bir istemcidir; tam kaynakları burada sürümlenir. Ürün sürüm dizgesi
`2026.11.06.12`, istemci revizyonu `commercial-source-rebuild` olarak ayrılır.
Eski çalışma arşivindeki eksik Store/Mail/Plan tanımları uydurulmadı.

## Kullanım

Windows ZIP'inden `KANUS-source-panel-windows-amd64.exe` dosyasını açın.
Microsoft Edge WebView2 Runtime gerekir; derlemeye üçüncü taraf lisansları
eklenir. Linux ikilisi `--headless` ile yerel API ve arayüz adresini yazdırır.

Lisansı girip doğrulayın. Windows'ta yalnız doğrulanmış lisans, oturum açmış
kullanıcının DPAPI deposuyla şifrelenerek kaydedilir. Linux'ta lisans yalnız
bu oturumda kalır. Görev ve ekler sunucuya gönderilirken lisans yalnız yetki
başlığındadır; isteme veya proje dosyasına eklenmez.

1. Kullanılmayan bir proje klasör adı ve istem yazın.
2. İsteğe bağlı en fazla sekiz UTF-8 metin/kod dosyası ekleyin (32 KiB/dosya).
3. Hazırlık, üretim, devam ve hata durumunu izleyin.
4. Tamamlanan dosyaları inceleyip yeni proje klasörüne uygulayın.

Çalışma kökü varsayılan `Documents/KAN.US/projects` klasörüdür; `--workspace`
ile başlangıçta değiştirilebilir. Var olan projeler güncellenmez/üzerine yazılmaz.
Dosyalar otomatik çalıştırılmaz. Yanıtın `stop` ve `[DONE]` bitişi doğrulanmadan
uygulanamaz; kesilen akışlar başarısız görünür. Dosya sistemi erişimi `os.Root`
ile seçili kökün içinde tutulur. Başarısız yazım boş klasörler bırakabilir;
tamamlanmamış proje başarılı diye raporlanmaz.

HTTP MCP profilleri JSON/Streamable HTTP tanıtımı ve araç listesini doğrular.
HTTPS veya açıkça seçilmiş loopback HTTP desteklenir. Profil adresi anahtar,
query veya fragment içeremez; özel ağ/metadata adreslerine otomatik erişim ve
yönlendirme yapılmaz. MCP anahtarları yalnız oturum belleğindedir. Bağlantı
yoklaması araç çalıştırmaz; modele otomatik MCP araç yürütmesi eklenmedi.
Uygulama profilleri yalnız açık kullanıcı tıklamasıyla varsayılan tarayıcıda açılır.

## Derleme ve test

Go 1.27.4:

```sh
go test -timeout=90s -count=1 ./...
go vet ./...
go build -trimpath .
```

Windows derlemesi `GOOS=windows GOARCH=amd64` ve `-ldflags=-H=windowsgui` ile
yapılır. CI hem Linux hem Windows'ta native birim testlerini, Windows DPAPI
roundtrip'ini ve Linux'ta headless Chromium UI fixture'ını çalıştırır. Tarayıcı
fixture'ı için `browser_smoke.cjs` yalnız yerel taklit model/MCP sunucularını
kullanır; gerçek lisans/model/GPU çağrısı yapmaz.

## Açık kabul

Bu yeni istemcinin gerçek Windows GUI oturumu, gerçek lisans/model ve ticari
müşteri kredi akışı henüz doğrulanmadı. Önceki EXE için kullanıcının verdiği
`windows OK` bu yeni ikiliye aktarılmaz. Kamu API'sinin ücretli müşteri yetkisi
sunucu tarafından belirlenir; istemci lisans geçerliliğinden sınırsız model
erişimi çıkarmaz. Sabit/istemci `max_tokens` göndermez; mevcut sunucunun
`model-default` çıktı devamı kabulünü ister. Sunucu 60/10/20 politikası ve günlük
sınırların kapalı olması değiştirilmez. Görsel üretim modülü bu arayüze bağlanmadı.

Ödeme/webhook/SMTP, görsel tarife/GPU ve mağaza politika yayını açık olduğu
sürece bu yeni istemci de ticari son sürüm diye işaretlenmez.
