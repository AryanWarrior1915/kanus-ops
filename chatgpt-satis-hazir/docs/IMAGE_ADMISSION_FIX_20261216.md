# Görsel API kaynak izni düzeltmesi — 16 Aralık 2026

Bağımsız `imageapi` paketinde `New`, `DailyLeftSec=0` değerini 3600'e ve hazır
motorda `MaxUptimeOK=false` kararını `true` değerine çeviriyordu. Bu nedenle
izni olmayan bir istek, fixture üreticisiyle 200 veya cold/swap yolunda 202
alabiliyordu. Ayrıca günlük kalan süre kontrolü yalnız negatif değeri
reddediyordu.

Düzeltme bu iki izin varsayımını kaldırır. Sıfır veya negatif bütçe
`503 not_ready / daily_runtime`, hazır motorda olumsuz oturum kararı
`503 not_ready / max_uptime` döndürür. Ret halinde üretici, boot bildirimi,
iş ve idempotency kayıtları, çıktılar ve kredi rezervasyonu oluşturulmaz.
Pozitif izin kullanan mevcut fixture'lar bütçeyi artık açıkça belirtir.

Bu paket üretimdeki kaynak denetleyicisine bağlı değildir. Düzeltme yeni bir
günlük sınır koymaz: canlı günlük runtime/start kapıları kapalı, oturum 60 dk,
idle 10 dk, görev 20 dk politikası değişmez. Gelecekteki bağlayıcı, günlük
sınır kapalıysa da kalan oturum/görev iznini yetkili denetleyiciden almalıdır;
bu API eksik izni kendisi 3600 saniyeye dönüştüremez. Kredi tarifesi hâlâ
PENDING durumundadır; gerçek kredi kesimi veya GPU kabulü yapılmadı.

## Doğrulama

`TestAdmissionDenialsDoNotCreateWork` altı HTTP senaryosunu kapsar: hazır
motorda sıfır/negatif bütçe ve oturum reddi; cold durumda sıfır/negatif bütçe;
chat'ten görsele geçişte sıfır bütçe. Düzeltme öncesinde dört senaryo yanlış
200/202 yanıtını yeniden üretti. Düzeltme sonrasında altısında da ret ve sıfır
yan etki doğrulanır. Önceden var olan pozitif üretim ve cold kabul fixture'ları
geçmeye devam eder; bunlar gerçek FLUX üretimi değildir.

```sh
cd chatgpt-satis-hazir/imageapi
go test -count=1 ./...
go vet ./...
```

Yerel sonuç: 13 ana Go testi ve altı admission alt senaryosu PASS; `go vet`
başarılı. Python Cloud/VPS kaynakları ve bunların hash zinciri değiştirilmedi.
GitHub CI sonucu ilgili PR/commit'in Checks sekmesinden izlenir.

## Windows kaynak incelemesi

[Ayrı kanıt kaydı](PANEL_SOURCE_AUDIT_20261216.json) yayımlanmış EXE'nin SHA256
kimliğini ve çalıştırılmadan okunan Go derleme bilgisini içerir. EXE,
`1597cffaf30952e1bc0e227333d21bf1861b110b` commit'ini ve `vcs.modified=true`
değerini bildiriyor. Bu commit tam güncel kaynak gibi kullanılamaz; derleme
anındaki kaydedilmemiş çalışma ağacının bir kopyası gerekiyor. İkiliye bakarak
eksik Go kaynaklarının kurtarıldığı veya Windows'un yeniden derlendiği iddia
edilmedi.
