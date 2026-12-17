# Özgün .12 sitesi için noktasal ticari metin düzeltmesi

Bu paket mevcut kanus.org sitesini ve özgün **US Panel 2026.11.06.12**
indirmelerini korur. Yeni panel veya web sitesi oluşturmaz. Masaüstü ikilileri,
lisans kaydı, MCP/ek özellikleri, API, model ve GPU yapılandırması değiştirilmez.

Canlı sitedeki EN/DE/RU metinleri USD/500 istem ve otomatik e-postayla teslim
iddiaları içerirken Türkçe metinler farklı TL/200 istem koşulları bildiriyordu.
Hazırlayıcı yalnız dört dildeki `appsIntro`, `usIntro`, `usCard` alanlarının
**12 JSON metin değerini** değiştirir. Yeni metinler güncel fiyat, lisans ve
teslim koşulları için mevcut mağazaya yönlendirir; fiyat, istem adedi veya
otomatik e-posta teslimi uydurmaz. Diğer JavaScript baytları korunur.

## Sabit kaynak kimliği

16 Aralık 2026 genel HTTPS okumasında:

| Dosya | Bayt | SHA256 |
|---|---:|---|
| `index.html` | 1605 | `ffb19ef2f42878b9cdaa3d15a944215ae41c76e7ca097c0a5b979bc31ad109d7` |
| `assets/index-uscommerce-attachments-456ae8f41624.js` | 253881 | `456ae8f4162465fd26c7fb2630bad8d8cd9edb9fe1dbc2b63098fc9b2fd51860` |
| `assets/index-BaRMt_G_.css` | 3201 | `1ce344595d72a98b2ea2f25037a44a4b7465748930050ad75bfaf41de0bdf647` |

Kaynaklardan biri değişmişse işlem durur. Hazırlayıcı otomatik yeni tabanı kabul
etmez; güncel içerik ayrıca incelenip kimliği yeniden sabitlenmelidir.

Bu aynı üç genel dosya `website/original-12-snapshot/` altında tam baytlarıyla
korunur. Otomatik GitHub paketlemesi bu hash'i sabit kopyayı ağsız kullanır;
GitHub çalıştırıcısının Hostinger'a bağlantı kurmasını gerektirmez. Bu, canlı
dosyaların hâlâ aynı olduğunu varsaymaz: yükleme öncesi canlı hash kontrolü
zorunlu kalır. Masaüstü indirmeleri CI'da aynı hash'li, sabit GitHub yayın
aynasından alınır; kaynak seçimi hiçbir doğrulama veya ret kapısını kaldırmaz.

## Yerel hazırlama ve test

`--output`, henüz bulunmayan **yerel paket dizini** olmalıdır; üst dizini hazır
olmalıdır. Symlink yol bileşeni, üst dizine geçiş veya mevcut hedef reddedilir.

```sh
python3 release/build_original_site.py \
  --snapshot website/original-12-snapshot \
  --output /workspace/artifacts/kanus-original-site-release
python3 -m unittest discover -s release -p 'test_original_site.py' -v
```

Ağsız kullanımda `--snapshot` altındaki `index.html` ve sabit isimli iki
`assets/` dosyası aynı hash'lerle doğrulanır:

```sh
python3 release/build_original_site.py \
  --snapshot /path/to/verified-public-snapshot \
  --output /workspace/artifacts/kanus-original-site-release-offline
```

Çıktı:

- `public_html/index.html`: yalnız modül script adresi değişir.
- `public_html/assets/index-uscommerce-release12-<sha12>.js`: 12 metin değişikliği.
- `public_html/assets/index-BaRMt_G_.css`: aynen korunmuş CSS; yerel tam görüntüleme
  için eklenir, canlıda tekrar yüklenmesi gerekmez.
- `rollback/index.html` ve `rollback/assets/`: özgün HTML, JS ve CSS'in tam kopyası.
- `manifest.json`: girdi/çıktı hash'leri, değişiklik alanları ve yükleme sırası.
- `SHA256SUMS.txt`: bütün dosyaların denetimi.

## Gerçek Hostinger yayın yolu

Özgün operasyon arşivindeki `KANUS_ORG_SITE_HOSTING_20261106.md`, kanus.org'un
API VPS'sinden ayrı paylaşımlı Hostinger statik/PHP hosting'i olduğunu kaydeder:
hesap `u346856246`, sipariş `1010284397`, tarihsel kök
`/home/u346856246/domains/kanus.org/public_html`. **Bu tarihsel konum canlı
hosting kaydı üzerinden yeniden doğrulanmadan kullanılmamalıdır.**

Arşivdeki `GLOBAL_SITE_UPLOAD_20261108.md`, başarılı yöntemi Hostinger
`hosting_files_generate-upload-url` ve TUS yüklemesi olarak kaydeder. Resmî
`@hostinger/mcp` 11.4.3 bu Cloud ortamına kuruldu ve
`hostinger-web-hosting` adıyla MCP yapılandırmasına eklendi. Yerel protokol
el sıkışması ve yedi araç doğrulandı. Bu kurulum hesap erişimini kanıtlamaz:
Hostinger OAuth girişi ve `hosting_websites_list` ile hedef hesap doğrulaması
tamamlanmadan yükleme yapılmaz. Hostinger Mail ayrı bağlantıdır; hosting
dosyası yükleyemez. Parola veya API anahtarı depoya ya da sohbet çıktısına
konmaz; resmî istemci OAuth kimlik bilgisini kendi güvenli önbelleğinde tutar.

Resmî kaynaklar: [Hostinger MCP](https://github.com/hostinger/mcp),
[Hostinger API](https://developers.hostinger.com/). Yükleme yetkisi yalnız
doğrulanmış `kanus.org` kaydı için alınır. TUS yolu zaten `public_html` köküne
göredir; başına tekrar `public_html/` eklenmez. Yetki başlıkları başka adrese
yönlendirilmez. Siteyi tümden değiştiren `hosting_deploy` kullanılmaz.

Yetkili hosting oturumunda uygulanacak sıra:

1. Canlı kök HTML, JS ve CSS hash'lerini sabit kaynaklarla yeniden karşılaştırın.
   Uyuşmazlıkta durun; başka bir yayının üzerine körlemesine yazmayın.
2. Yeni SHA isimli JS dosyasını yükleyip genel HTTPS adresinden hash'ini doğrulayın.
   Özgün JS/CSS ve mevcut `.12` indirmeleri sunucuda kalmalıdır.
3. Kök `index.html` dosyasını paketteki sürümle değiştirin. CSS aynı kaldığı için
   tekrar yüklenmesine gerek yoktur. `.htaccess`, `api/`, `downloads/` ve diğer
   dosyalara dokunulmaz.
4. `/`, `/us`, `/contact`, `/news` için yeni script bağlantısını ve bütün dil
   seçeneklerini doğrulayın; özgün Windows/Linux indirmelerinin erişimini koruyun.
5. Geri dönüş gerekirse yalnız `rollback/index.html` dosyasını köke geri koyun;
   önceki JS/CSS değiştirilmediğinden eski sürüm yeniden açılır.

Paket mevcut manifestteki model/Windows/ödeme kabul etiketlerini değiştirmez.
Kaynakları bağımsız doğrulanmamış ticari kabul alanları **OPEN** kalır.
`PREPARED` sonucu yerel hazırlıktır; canlı yayın, nihai ticari kabul veya yeni
EXE derlemesi iddiası değildir. Güvenilen yerel dosya sisteminde, aynı çıktı
dizini üzerinde başka yazıcı çalışmadan hazırlanır.

## Yayın sonrası doğrulama

Yeni site paketi artık kanus.org üzerinde gözlenip HTML/JS hash'leriyle
doğrulandı. `website/PUBLICATION.json` güncel kayıttır. Önceki kaynak
kimlikleri, eski dosyaların paketteki geri dönüş ve geçmiş kanıtı olarak
korunur; yeni canlı sürüm otomatik olarak eski kaynak yerine kabul edilmez.

```sh
python3 release/verify_original_site.py
```

Doğrulayıcı, beklenen dosyaları hash'i sabit yerel snapshot'tan türetir; kök,
`/us`, `/contact`, `/news`, `/applications`, yeni JS ve CSS'i genel HTTPS
üzerinden karşılaştırır. Her okuma önbellek dışı ve boyut sınırlıdır. Siteye
yazmaz; masaüstü, ücretli müşteri veya tek istek token sınırının kaldırıldığı
iddiasında bulunmaz. İsteğe bağlı `--report` yalnız henüz bulunmayan yerel JSON
dosyasına yazar; mevcut rapor veya symlink üzerine yazmaz.
