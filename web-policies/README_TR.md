# Mağaza metinleri — taslak, yayımlanmadı

Bu dört HTML dosyası eksik iade, dijital teslim, şartlar ve iletişim metinleri
için hazırlanmıştır. Marka ve e-posta mevcut mağazadan doğrulandı. Telefon,
ev/işletme adresi veya doğrulanmamış satıcı unvanı eklenmedi; kullanıcının
gereksiz bilgileri yayımlamama tercihi korundu.

Kayıtlı satıcı kimliği/işletme bilgileri mevcut Shopify kaydında tamamlanmış
değildir. Bu taslaklar tek başına tüm yasal yükümlülüklerin karşılandığı veya
satışa hazır olunduğu anlamına gelmez. Var olan gizlilik politikası değiştirilmedi.

Bağlı uygulama `Shopify ChatGPT MCP App`, yalnız `read_legal_policies` yetkisine
sahiptir. `shopPolicyUpdate` ise
[`write_legal_policies` gerektirir](https://shopify.dev/docs/api/admin-graphql/2026-10/mutations/shopPolicyUpdate).
Bu bağlantıyla politika yazılamaz. Başka bir taşıma yolu kullanılarak yetki
engeli aşılmadı.

Doğrulanmış mağazanın [politikalar sayfası](https://admin.shopify.com/store/19einb-qz/settings/legal)
bu metinlerin incelenip yayımlanacağı yerdir. Metinlerin yüklenmesi henüz
yapılmış değildir; HTTP 404 kapısı açık kalır.

`KAN.US license hook` kurulu, ancak API'de görülen webhook abonelikleri bağlı
ChatGPT uygulamasına aittir. Bu uygulamanın webhook'u, lisans uygulamasının
mevcut HMAC sırrıyla aynı kimliğe sahipmiş gibi kaydedilmedi. Mevcut hook'a
geçiş, onun uygulama oturumu ve sunucu tarafı imza doğrulamasıyla yapılmalıdır.
Gerçek ödeme veya müşteri e-postası testi yapılmadı.

Dijital teslim metnini ekleme denemesi, Shopify’a iletilmeden otomatik onay
denetimince reddedildi: önceki gereksiz bilgiyi yayımlamama tercihi ve bu
metin için açık onay bulunmaması gerekçe gösterildi. Taslaklar korunur;
politika yayımlanmış veya bu engel aşılmış sayılmaz.
