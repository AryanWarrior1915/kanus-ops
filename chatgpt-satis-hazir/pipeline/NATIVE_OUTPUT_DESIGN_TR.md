KAN.US — yeni, isteğe bağlı doğal bağlam çıktı politikası

Bu bileşen yeni uygulamadır; kurtarılmış model.go değildir. Model adı, tarife,
özgün Store/Mail/Plan veya sağlayıcı sürümü üretmez. Son kabul için gerçek
sağlayıcı ve büyük yanıt sonucu gerekir; yerel testler bu sonucu yerine geçmez.

İstemci max_tokens=0 seçimini model-default başlığı ve uyumluluk zarfıyla gönderir.
Köprü istemcinin sayısal zarfını kaldırır. native_output_context etkinse yalnız
bu istek için ManagedModelClient kopyası oluşturulur. Özgün istemci/diğer model
girdileri değiştirilmez. Sayma işlemleri mevcut denetleyici modeli hazırlayıp
kaynak iznini aldıktan sonra yapılır; yeni VM/iş/kimlik oluşturulmaz.

API uyumluluğu her çağrıda doğrulanır:

- Sohbet tokenizer arayüzü: /tokenize, model/messages; dönen count, tokens ve
  max_model_len tutarlı olmalıdır. Varsa /models bağlam değeri de eşleşir.
- llama.cpp uyumlu arayüz: GET /props etkin slot n_ctx değerini verir.
  POST /apply-template sohbeti sunucunun kendi şablonuyla biçimlendirir;
  POST /tokenize add_special=true ve parse_special=true ile sayar. Eğitim
  bağlamı n_ctx_train, etkin slot bağlamı yerine kullanılmaz.

Her iki durumda istenen çıktı bütçesi = etkin bağlam - gerçek istem token sayısı.
2048/8192 gibi yeni bir sabit üst sınır eklenmez, istem kırpılmaz. Sonuç sıfır
veya negatifse üretim isteği gönderilmez. llama.cpp'nin -1 değeri global pozitif
varsayılana geri dönebildiğinden bu değerle sınırsızlık varsayılmaz. Sayılan
pozitif bağlam bakiyesi açıkça gönderilir. stream_options.include_usage=true
ile varsa gerçek kullanım sayacı istenir.

Sayaçlar, günlük engelin kapalı olması, oturum3600/idle600, istek penceresi600,
kapasite ve mevcut Scheduler korunur. Modelin doğal bağlamı, sağlayıcının ayrıca
uyguladığı sınırlar, yanıt boyutu ve süre sınırları geçerlidir; sonsuz çıktı
garantisi verilmez. Desteklenmeyen arayüzde daha küçük bütçeyle gizli tekrar yoktur.

Güven sınırı: mevcut ManagedModelClient dosyasının 0ae01708… ve worker_client
dosyasının 1baf6418… hash'leri doğrulanır. Var olan işçi göndericisinin aynı
origin, başlık ve TLS/redirect korumaları bellekte kullanılır. Kimlik değeri
yazılmaz veya raporlanmaz. Sunucu özellikleri değiştiren POST /props reddedilir.

Dağıtım: yeni Cloud etiketi ana commerce trafiğini değiştirmez. Önce değişmez
imajın ağsız/salt okunur konteynerinde yalnız hash doğrulanmış iki tanım derlenir;
uygulama import edilmeden istemci/closure uyumu kontrol edilir. Sonra VPS'den
yeni adaya doğrudan yetkili native politika denemesi yapılır. Bu deneme geçmeden
genel rota taşınmaz. Politika ölçümleri SSE yorumunda yalnız güvenli sayılar ve
sabit durumlarla bildirilir. Hata/DONE eksikliği dosya uygulamasını açmaz.

Kabul: normal stop+[DONE], gerçek native politika ölçümü, büyük yanıtın yapısal
doğrulaması, sağlayıcının bildirdiği tamamlanma token sayısı ve panelin gerçekten
yazdığı proje dosyaları ayrı kanıtlardır. Sayaç yoksa bayttan token tahmin edilmez.
Native Windows ve GUI ayrıca test edilmelidir.

API kaynakları (okunan ana dallar dağıtılmış sağlayıcı sürümünün kanıtı değildir):
https://github.com/vllm-project/vllm/blob/main/vllm/entrypoints/serve/tokenize/protocol.py
https://github.com/vllm-project/vllm/blob/main/vllm/entrypoints/serve/utils/api_utils.py
https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md
https://github.com/ggml-org/llama.cpp/blob/master/tools/server/server-context.cpp
