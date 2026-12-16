# Doğrulanmış sürüm adayı yayını

`publish_candidate.py`, mevcut `2026.11.06.12` Windows/Linux
dağıtımlarını yeniden derlemeden paketler. Her arşivin ve içindeki panel
ikilisinin SHA256'sı sabittir. Kaynak ZIP'i, manifest ve SHA256SUMS eklenir.
Üçüncü taraf lisanslarını içeren özgün dağıtım arşivleri aynen korunur.

Bu akış yalnız **prerelease / aday** yayımlar; stable veya satışa hazır onayı
üretmez. Güncel Windows/transport Go kaynakları tam kurtarılmadı. Ödeme,
webhook, SMTP ve canlı görsel GPU kabulü açık; mevcut manuel Windows ve metin
model/proje kanıtları önceki testlere aittir. Özgün US-panel arşivleri yeni bir
derleme gibi sunulmaz. `--include-panel`, ayrıca yeni `panel/` kaynaklarından
Windows/Linux ikilileri ve üçüncü taraf lisanslarını içeren ayrı ZIP üretir.
Yeni istemcinin kaynak commit'i, ikili hash'leri ve açık kabul durumları
`source_panel` alanında eski dağıtımlardan ayrı kaydedilir.

Kullanıcının mevcut Version 2026.11.06.12'yi temel alma düzeltmesiyle otomatik
yayın `--include-panel` kullanmaz. Yeni kaynak paneli yalnız açıkça seçilen
deneysel derleme seçeneğidir; özgün .12'nin uyumlu güncellemesi sayılmaz.

Otomatik yayında `--include-original-site` açıktır: özgün .12 arayüzü için
12 ticari metin düzeltmesi ve geri dönüş dosyaları ayrı ZIP olarak eklenir.
Hostinger canlı dosya yüklemesi veya yeni masaüstü sürümü anlamına gelmez.
Kaynak dosyaları değişmişse sabit hash kontrolü yayını durdurur.
`original-panel` CI işi gerçek özgün Linux ikilisinin sürüm/arayüz ve lisanssız
ek yükleme engelini kontrol eder; model/ücretli müşteri testi yapmaz.

Yerelde yalnız paket hazırlamak için temiz, commit edilmiş checkout'ta:

```sh
python3 release/publish_candidate.py
python3 release/publish_candidate.py --include-panel
python3 -m unittest discover -s release -v
```

Çıktı `release-output/` altındadır ve Git'e alınmaz. Hazırlama model çağrısı,
VM başlatma, kurulum veya canlı mağaza değişikliği yapmaz.

`release-candidate.yml`, yalnız aynı depoda `main` dalının push regresyonu
başarıyla tamamlandığında yayını başlatır. PR/fork sonuçları yayına izin vermez.
Yayıncı API'den kaynak SHA'nın hâlâ güncel main olduğunu ve tam o SHA için
doğru CI'nin geçtiğini ayrıca kontrol eder. Eski commit için yayın reddedilir.

Yayın yetkisi bu tek işte `contents: write`, CI kanıtını okumak için
`actions: read` ile sınırlıdır. Yerleşik GitHub Actions kimliği yalnız bellekte
kullanılır; yeni token/sır oluşturulmaz, depoya yazılmaz. Yetki başlığıyla HTTP
yönlendirmesi izlenmez. Etiket SHA'ya sabitlenir, arşivler önce draft'a yüklenir;
GitHub'ın SHA256/size cevabı eşleşmeden draft yayımlanmaz. Bir hata halinde
yarım paket satışa hazır olarak açılmaz ve mevcut varlıkların üzerine yazılmaz.

Aday kimliği `candidate-YYYYMMDD-<source-sha>` biçimindedir; bu bir ürün sürüm
numarası değişikliği değildir. Yayın yeni bir `.13` sürümü veya kanus.org'a
dağıtım yapmaz. İndirme ve CI bağlantıları GitHub Releases üzerinde sağlanır.
