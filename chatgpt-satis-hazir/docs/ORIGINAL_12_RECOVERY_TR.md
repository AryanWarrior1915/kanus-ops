# Özgün .12 kaynak incelemesi ve gerçek derleme sınırı

Temel, kanus.org'daki **2026.11.06.12 / attachments-connections** uygulamasıdır.
Ayrı `panel/` uygulaması bu sürümün devamı değildir.

Eski kamu deposu `expandera256-beep/kanus-ops`, commit
`1597cffaf30952e1bc0e227333d21bf1861b110b` yeniden incelendi. Dört mevcut tarihçe
commit'i ve korunmuş kaynak ağaçları araştırıldı. `us-panel-dev/pinned/v12`
altındaki `release.go`, `buildVersion = "2026.11.06.12"` içerir. Bu numara,
yayımlanan daha sonraki attachments derlemesiyle birebir eşleşmeyi kanıtlamaz.

Bu ağacın 158 Go/modül/HTML dosyası, alt paketleriyle birlikte yerel inceleme
dizinine geri alındı. Gerçek Go 1.27.4 derleyicisiyle çalıştırılan komut:

```sh
CGO_ENABLED=0 go build -mod=readonly -trimpath -o original-v12-recovered-linux .
```

Derleme `licensesrv/credits.go`, `mail.go`, `model_proxy.go`, `pricing.go` ve
`model_meter.go` içinde **undefined: Store / Mail / Plan** hatalarıyla durdu.
Masaüstü ana paketi `pricing.go` üzerinden `kiyas/licensesrv` paketini ithal
eder. Bu korunmuş ağacın masaüstü derlemesi de eksik alt paketten etkilenir;
sonuç yalnız `go test ./...` başarısızlığına dayanmaz. Eksik lisans/veri deposu
kodunun yerine sahte tür veya boş metot konmadı.

Eski deponun kendi
[ARCHIVE_SECURITY.md](https://github.com/expandera256-beep/kanus-ops/blob/1597cffaf30952e1bc0e227333d21bf1861b110b/ARCHIVE_SECURITY.md)
belgesi, ad/tür filtresiyle 69, içerik taramasıyla 7852 dosyanın tamamen
çıkarıldığını ve kaynak kod/testlerin eksik olabileceğini açıklar:

> Bu arşiv derlenebilir tam yedek veya canlı yapılandırma yedeği değildir.

Bu bulgu `vcs.modified=true` bilgisinden bağımsızdır. Dirty işareti tek başına
hangi kodun eksik olduğunu göstermez. İkili yamalanmadı; yeni EXE üretilmiş veya
tam kaynak kurtarılmış gibi sunulmadı. Gereken, özgün çalışma ağacının güvenle
temizlenmiş eksik kaynaklarıdır; çalışma lisansı, sunucu sırrı veya özel anahtar
gerekli kaynak girdisi değildir.

Özgün SHA256 sabit Linux ve Windows ikililerinin Go kaynak yolu tablolarında
toplam **68 ayrı `kiyas/` kaynak yolu** gözlendi. Linux ikilisi 57, Windows
ikilisi 60 yol içerir. Geri alınan `pinned/v12` ağacında Linux listesinin 20
karşılığı eksiktir: bunlar arasında `gui.go`, `attachments.go`, `connections.go`,
`mcp_http.go`, `rebuilt_*`, `panelmodel/model.go` ve
`productcatalog/pricing.go` bulunur. Dolayısıyla yalnız `Store`/`Mail`/`Plan`
tanımlarını tamamlamak özgün attachments derlemesini geri getirmez.

Özgün ikilinin yardım çıktısında dış GUI/şablon geçersiz kılma seçeneği yoktur.
İkili yamalanmadı, yanına yeni panel veya aracı arayüz eklenmedi. Doğru çalışma
ağacı kurtarıldığında öncelikler, başarısız dosya/görev işlemlerinde görünür hata
ve işlem durumunun toparlanması ile çıktı tokenı/devam durumunun doğru
gösterilmesidir. MCP desteğinin mevcut kapsamı profil yönetimi ve yoklamadır;
araç çalıştırma veya OAuth desteği varmış gibi sunulmaz.

Sitede genel erişime açık `https://kanus.org/downloads/US-kaynak.zip` arşivi de
16 Aralık 2026'da bağımsız indirildi: 125339 bayt, SHA256
`4db233bfe3c5e45edfdc4aae9e06e8245708822fcddab6c92734ee84147ac74a`.
Arşivde 47 dosya ve `kiyas/term` altında 41 Go dosyası bulunur. Bunların 13'ü
geri alınan v12 ağacındaki karşılıklarıyla aynı baytlardır; tam `.12`
attachments kaynak yedeği olarak kabul edilmedi. `Store`, `Mail`, `Plan`,
`Config` tür tanımları bu arşivde de bulunmadı. Arşiv içindeki lisans veya
anahtar olabilecek değerler rapora taşınmadı.

## Özgün uygulamada yapılan yerel kontrol

SHA256'sı doğrulanan gerçek Linux ikilisi ayrı HOME/proje dizininde
`--gui --root` ile çalıştırıldı. Sürüm ve revizyon doğrulandı. Dosya eki,
bağlantı düzenleme/yoklama ve lisans formu kontrolleri özgün HTML'de mevcut.
Lisanssız ek yükleme 409 ile reddedildi ve dosya kaydedilmedi.
`release/original_client_smoke.py` bu kontrolü tekrarlar.

Bu, gerçek lisanslı ek yükleme, MCP yoklaması, Windows GUI, model veya ücretli
müşteri kabulü değildir. Gerçek model/proje devamı ve kullanıcının bildirdiği
`windows OK` önceki, ayrı kapsamlı kanıtlar olarak kalır.

## Yeniden yazmadan hazırlanan site düzeltmesi

`release/build_original_site.py`, canlı özgün HTML/JS/CSS kimliklerini doğrular;
yalnız 12 ticari metin değerini düzeltir. Özgün .12 EXE/TGZ bağlantıları ve
diğer JavaScript baytları korunur. Geri dönüş dosyaları pakettedir. Otomatik
yayın bu paketi ayrı ZIP olarak ekler; masaüstü sürümünü değiştirmez.

Site Hostinger paylaşımlı web hosting'indedir; model/API VPS'si ayrı sistemdir.
Bağlanan Hostinger aracıyla canlı alan adı, hesap ve web kökü okuması doğrulandı.
Yayınlanmış yeni HTML ve JS, genel HTTPS üzerinden hazırlanmış paketin
hash'leriyle birebir eşleşti: HTML `78aac6c9620370af4fd481d4b8f09786e6395d4b1f0fe84cc8c103ad6ea66d14`,
JS `265beadacd8da52b45efad1f22537087db63a85904d909f3b969e2ea648b07a4`.
Bu kontrol sırasında aynı dosyalar yeniden yüklenmedi. Kayıt
`website/PUBLICATION.json` içindedir; site yayını yeni EXE üretildiği anlamına
gelmez.

Tam kaynak yedeğini API VPS'sinde aramak için oluşturulan görev anahtarını root
hesabına ekleme işlemi, otomatik onay denetimince açık ve özel yetkilendirme
gerekçesiyle reddedildi. VPS'ye anahtar eklenmedi ve bu karar başka yoldan
aşılmadı. Kaynak ve ödeme/webhook/e-posta kabulü tamamlanmadan
`commercial_ready` açılmaz. Özellikle mevcut `/kanus-go` köprüsü
`unlimited=true` yönetici lisansını gerektirir; bu kanaldaki başarılı model
testi ücretli sınırlı lisansın kabulünü veya kredi hesaplaşmasını doğrulamaz.
