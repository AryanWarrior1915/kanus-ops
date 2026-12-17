# Özgün .12 kaynak konumunu bulma

VPS root erişimi için kullanıcının özel onayı alındı. Görev anahtarı eklenip
kaldırıldı; mevcut iki anahtar korundu. Bu Cloud bilgisayarının canlı ağ
durumunda TCP/SSH çıkışı kapalı olduğundan sunucu dosyaları buradan okunamadı.
HTTP erişiminin açık olması SSH erişimi anlamına gelmez. Ağ sınırı tünel,
ara sunucu veya güvenlik duvarı değişikliğiyle aşılmadı.

`find_original_sources.py`, sahibinin açıkça seçtiği Linux dizinlerinde modül
ve kaynak arşivi adaylarını bulmak için hazırlanmıştır. Yalnız sınırlı
`go.mod` içeriği okunur; diğer dosyalarda ad, tür ve boyut metadata'sı kullanılır.
Kaynak, arşiv veya ortam dosyası içeriği raporlanmaz. Kaynak kodu çalıştırılmaz,
dosya yazılmaz, lisans ya da model çağrısı yapılmaz.

```sh
python3 release/find_original_sources.py --roots /opt /srv /root /workspace /var/backups
```

Varsayılan tarama bütçesi 20 saniye, 100000 kayıt ve 12 alt dizin seviyesidir.
En çok 10 modül adayı ve 20 proje adlı arşiv gösterilir. `source`, `src` veya
`kaynak` adlandırmalı arşivler genel kurulum ZIP'lerinden önce sıralanır.
Arşiv içeriği incelenmiş sayılmaz. Zaman, kapsam, erişim ve çıktı sınırları JSON
sonucunda ayrı belirtilir; boş çıktı tüm yedeklerde kaynak bulunmadığını kanıtlamaz.

Sahibinin mevcut Hostinger VPS terminali için aynı dosyanın genel HTTPS kopyası:

- URL: https://kanus.org/downloads/kanus-source-discovery-df556e4d3cba.txt
- SHA256: `df556e4d3cbade9fd9399e6909b5db8853fbf05511f67cd99e3de131fa0f7ea1`

Bu kopya genel HTTPS'den yeniden indirilip hash'i doğrulandı; aynı hash
kontrollü bağımsız çalıştırma, bilinen eski kaynak kopyasını doğru şekilde aday
olarak bildirdi. Script dizinine veya depoya bağlı ek dosya gerektirmez.
Sunucu sahibi konsolda bu dosyayı SHA256 kontrolünden sonra çalıştırıp JSON
sonucunu paylaşabilir. Bu bir erişim onayı isteği değil, eksik kaynak konumu
bilgisini edinme adımıdır.

Bulunan aday ayrıca `check_original_source.py` ile 68 dosyalık asgari envanter,
sonrasında gerçek derleme ve lisanslı kabul testlerinden geçirilir. Aday yolu
veya yüksek ipucu puanı tam kaynak ya da ticari sürüm kabulü değildir.
