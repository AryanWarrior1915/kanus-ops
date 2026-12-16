# Doğrulanmış metin/model hattı — 22 Kasım 2026

Bu klasör, 8 Kasım arşivinden sonraki yayımlanmış Cloud ve VPS paketlerinden
SHA256 doğrulamasıyla geri alınmıştır. Kaynak kimliği
`2a42959fbc4d4bd46c9033507190ce4c307188ee02476555d0dea231a0796647`.
Geri alma, çalışan servise dağıtım veya tüm ürün için satış onayı değildir.

Kaynak paketleri:

- Cloud: `https://kanus.org/downloads/kanus-provider-guard-cloud-9879dfb31512.zip`,
  SHA256 `9879dfb31512ef0da495759fcf02bc767da0709446fc1e79864a8cf0bf6221e1`.
- VPS: `https://kanus.org/downloads/kanus-provider-guard-vps-072c2ceb87d7.zip`,
  SHA256 `072c2ceb87d7d6504c64b836c4926e2c9794a166bd6ce11da80bb5b90f0869b0`.

`bundle-manifest.json`, `config-vps-manifest.json`, `SHA256SUMS.txt` ve
paketlerdeki README/test kayıtları özgün paket bytes'ını korur. Bu eski
README'lerin IAM veya henüz test edilmemiş kabul ifadeleri paketleme anına
aittir. Aşağıdaki güncel kabul ve kullanıcı kararlarıyla birlikte okunmalıdır.

## Güncel kabul ve politika

- 400 kayıt gerçek devam testi PASS: üç sağlayıcı çağrısı, iki doğrulanmış
  köprü, tam JSON ve son `stop` + `[DONE]`; toplam 20683 tamamlanma tokenı.
  Bu toplam üç çağrınındır. Tek isteklik sağlayıcı token sınırı kaldırılmadı.
- Linux paneli üç dosyayı uyguladı; 100 kayıt ve dört semantik test PASS.
- Windows manuel kabulü kullanıcı tarafından `windows OK` olarak bildirildi.
  Bu, bağımsız otomatik Windows testi veya tüm alt özelliklerin ayrı kanıtı değildir.
- Aynı ds-a100/A100 yapılandırması ve 14 Kasım oturum zamanları GCP salt okunur
  çıktısıyla eşleştirildi. Bu, ağırlık/engine/GPU kernel kimliği kanıtı değildir.
- 22 Kasım salt okunur API kontrolü `200/ready`, aynı kaynak kimliği;
  günlük runtime ve start kapıları kapalı, oturum 3600, idle 600,
  görev 1200 ve Cloud HTTP 1800 saniye. Sayaçlar sıfırlanmaz.
- Kullanıcının ayrıca onayladığı `usModelOperationRead` proje rolünde
  `compute.zoneOperations.get` ve `compute.zoneOperations.list` us-gateway
  hesabına eklendi; VM üzerindeki `usModelStart` rolü korunmuştur.

## Kaynak sınırı ve transport ikilisi

Bu klasör Cloud/VPS Python kodlarını içerir. Yayımlanmış Windows panelinin ve
Linux Go transport'unun son Go kaynakları bu paketlerden geri alınmış değildir.
Depodaki 8 Kasım Go ağaçları güncel EXE'nin yeniden üretilebilir kaynağı gibi
kullanılmamalıdır. Eksik Store/Mail/Plan tanımları veya yeni sürüm icat edilmedi.

Transport ikilisi Git'e alınmaz. Gerekirse yalnız doğrulanmış, halka açık
paketten yerel olarak çıkarmak için:

```sh
python3 verify_recovered_sources.py
python3 materialize_transport_artifact.py
```

İkinci komut yalnız aynı hash'li Linux x86_64 ELF dosyasını getirir; çalıştırmaz,
servis kurmaz, IAM/rota/VM değiştirmez. Yerelde farklı bir ikiliyi üzerine yazmaz.
Canlı kurulum betikleri ayrıca operasyon adımlarıdır; kaynak geri alma veya CI
başarısı bunları çalıştırma talimatı değildir.

## Yerel ve CI kontrolleri

Cloud: `cd cloud && python3 -m unittest discover -v`.
Hazırlık: `python3 -m unittest -v test_cloud_prepare test_registry_publish`.
Kaynak kimliği: `python3 -m unittest -v test_recovered_sources`.
VPS testleri `.github/workflows/pipeline-regression.yml` içindeki açık listede.
CI yalnız fixture/regresyon testleri çalıştırır; deploy veya GPU kabulü yapmaz.

Genel ticari sürüm için webhook, SMTP, yasal/mağaza, görsel motor ve tarife
kapıları bu metin/model kabulüyle kapanmaz. Ayrıntılı durum
`../docs/DEVAM_DURUMU_20261122.json` içindedir.
