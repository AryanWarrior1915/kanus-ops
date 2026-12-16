# Mevcut kanus.org için ek indirme paketi

Bu araç ayrı kaynak paneli için hazırlanmış **deneysel** ek pakettir.
Kullanıcının esas aldığı mevcut Version 2026.11.06.12'nin yerine dağıtılmaz.
Varsayılan mağaza indirmesi ve otomatik yayın özgün .12 paketlerini korur.

`build_site_distribution.py`, kaynak commit'i
`0b9c2f39fe5ea0d8ad694f20e5800de463d58574` olan, yayımlanmış yeni kaynak panelini
ayrı bir statik indirme dizinine hazırlar. Sunucuya bağlanmaz; DNS, Nginx, API,
Shopify, model veya GPU ayarı değiştirmez. Gerçek Windows/model ve müşteri ödeme
kabulünün tamamlandığını ileri sürmez.

Paketin kaynak ZIP kimliği sabittir:

```text
KANUS-source-panel-0b9c2f39fe5e.zip
12666534 bayt
SHA256 874363ab74e652e4d42a9218c006d52e87f28d4ad4061a4139b18da9d85d7bc7
```

## Yerelde hazırlama

Önce boş veya mevcut bir **yerel hazırlık dizini** oluşturun. `--output` sunucu
belge kökünü varsaymaz. Varsayılan giriş yalnız sabit, genel GitHub Release
adresidir; erişim anahtarı kullanılmaz.

```sh
mkdir -p /workspace/artifacts/kanus-site
python3 release/build_site_distribution.py --output /workspace/artifacts/kanus-site
python3 -m unittest discover -s release -p 'test_site_distribution.py' -v
```

ZIP önceden indirilmişse ağ kullanmadan:

```sh
python3 release/build_site_distribution.py \
  --output /workspace/artifacts/kanus-site \
  --archive /path/to/KANUS-source-panel-0b9c2f39fe5e.zip
```

Çıktı yalnız `downloads/source-panel/` altındaki dört dosyadır:

- `index.html`: Türkçe indirme, kurulum ve doğrulama kapsamı.
- `KANUS-source-panel-0b9c2f39fe5e.zip`: Windows/Linux ikilileri ve lisansları.
- `manifest.json`: kaynak/yayın kimliği ve henüz açık kabul durumları.
- `SHA256SUMS.txt`: ZIP, HTML ve manifest hash'leri.

Çıktı dizinindeki eski indirmeler değiştirilmez. Mevcut `source-panel` dizini
ve symlink yol bileşenleri reddedilir. Önceki çıktının üzerine yazmak için
silme yapılmaz; yeni, boş bir hazırlık dizini kullanın. Hazırlayıcı güvenilen
yerel dosya sisteminde, aynı çıktı üzerinde başka yazıcı olmadan çalıştırılır.
ZIP içeriği açılıp çalıştırılmaz; doğrulanan arşiv aynen kopyalanır.

## Canlı yayın için gereken erişim

Bu deponun mevcut kanus.org için doğrulanmış webroot veya sunucu bağlantısı
yoktur. Canlı yayında önce yetkili Hostinger/VPS oturumunda **kanus.org'a hizmet
veren gerçek belge kökü** doğrulanmalıdır. Hazırlık dizinini veya
`api.kanus.org` denetleyicilerini webroot sanmayın.

Doğrulanmış sunucuda eski indirme dizinine dokunmadan yalnız yeni
`downloads/source-panel/` dizini eklenir; beklenen genel adres
`https://kanus.org/downloads/source-panel/` olur. Sunucuda yeni dosyaların
SHA256'ları ve genel HTTPS adresinden indirilen ZIP'in SHA256'sı yeniden
karşılaştırılmalıdır. Yarım kopyalanmış dizin yayına açılmamalıdır; aynı dosya
sisteminde geçici dizinden atomik dizin taşıma kullanılabilir. Mevcut dizini
değiştirme gereği çıkarsa önce mevcut durum ve geri dönüş yedeği incelenir.

16 Aralık 2026 kontrolünde ana sayfa
`/assets/index-uscommerce-attachments-456ae8f41624.js` dosyasını kullanıyor ve
indirme düğmeleri eski US-panel dosyalarına doğrudan bağlıydı. Bu ek paket ana
sayfanın JavaScript'ini veya `/downloads/index.html` dosyasını değiştirmez.
Yeni bağlantıyı ana sayfaya eklemek ayrı, incelenmiş frontend dağıtımı gerektirir.
Eski indirmeler silinmemelidir. Ana sayfadaki dil bazlı fiyat ve e-postayla
teslim iddiaları da doğrulanmış mağaza koşullarıyla ayrıca eşleştirilmelidir.

`PREPARED` sonucu yalnız yerel paketin hazır olduğunu gösterir; `DEPLOYED`,
ticari son sürüm veya canlı model/ödeme kabulü anlamına gelmez.
