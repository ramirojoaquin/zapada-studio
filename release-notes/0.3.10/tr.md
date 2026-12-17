### Eklendi

- Glissandolar ve kaymalar, kayabilen enstrümanların partilerinde algılanır (yaylılar, ses, trombonlar, klarnetler, saksofonlar, perdesiz bas, mızıka): notalarla birlikte saklanır, enstrüman sesleriyle ve dışa aktarılan MIDI'de pitch bend olarak çalar; rulolarda gerçek perde eğrisi, tellerde kayan bir parmak, partisyonda ise glissando çizgisi olarak çizilir.
- Çok kanallı görünümdeki pist başlıkları sütununun genişliği, tutamacı sürüklenerek değiştirilebilir (çift tıklama sıfırlar) ve genişliğini hatırlar.

### Değiştirildi

- Modelin ne kendi enstrümanı ne de ailesi olarak duyduğu bir pist (klavyeliler arasında bir bandoneon) artık sessizce ailenin adını almaz: "Akordeon mu, bandoneon mu?" diye sorar veya başka bir enstrümanda en yakın olanlardan hangisi olduğunu sorar. İlk ayrıştırmanın 6 pistini artık enstrüman sınıflandırıcı da değerlendirir ve kontrbas olarak duyulan bir bas, siz başka bir enstrüman seçmedikçe kontrbas olarak notaya dökülür. Sınıflandırıcı, ilk geçişteki bir pistin adının söylediğinden farklı bir enstrüman duyduğunda (bandoneon olan bir piyano pisti), Pistler paneli hangi enstrüman olduğunu sorar; cevap pistin adını verir ve nasıl notaya dökülüp gösterileceğini belirler. Yeniden işle, adlandırmayı eski eserlere ekler.
- Her parti artık enstrümanına uyan tüm motorlarla notaya dökülür ve notaları pistin kendi sesine en iyi uyan motor korunur: YourMT3 notaları melodinin yarısını kapsayan bir keman artık onu kapsayan motoru alır. Motor menüsü önce otomatik seçimi ("Otomatik: Basic Pitch") ve ipucunda her motorun puanını gösterir; adıyla seçtiğiniz motor, parti yeniden notaya dökülürken kalır. Daha yüksek duyarlılık artık motorların kendi eşiklerini de (Basic Pitch ve SwiftF0) düşürür, böylece gerçekten daha fazla nota bulur.
- Başka bir enstrüman olarak duyulan veya söylenen bir piyano pisti (bandoneon), piyano modeli yerine o enstrümanın motorlarıyla notaya dökülür.
- Sentetik şarkı sesi, içe aktarma iletişim kutusundan ses pistinin Sesi değiştir menüsüne taşındı; eser işlendikten sonra orada seçilir.

### Düzeltildi

- Transkripsiyonun birkaç eş notaya böldüğü uzun bir nota (kemanda ve bandoneonda Basic Pitch ile sık görülür), pistin sesi kesim yerinde yeni bir vuruş göstermiyorsa artık tek nota olarak çıkar; gerçekten tekrarlanan notalar (yeni bir yay vuruşu, yeniden dille atılan nota) ayrı kalır ve tüm görünümler aynı perdedeki 2 tekrarlı nota arasında küçük bir boşluk bırakır, böylece hiçbir zaman tek nota gibi görünmezler.
- Disk dolu olduğu veya kotayı aştığı için başarısız olan bir adım artık bunu ve hangi klasörde olduğunu söyler; yer açıldıktan sonra yeniden denenebilir, beklenmedik bir hatayla bitmez.
- Sistemin geçici klasörü dolu veya kotayı aşmışken adımlar artık başarısız olmaz: diskte kendilerine ait bir geçici klasör kullanırlar ve adım bitince silinir.
- Sıradaki nota, tüm enstrüman çizimlerinde yalnızca kapanan halkası olarak ve yalnızca öne alma penceresi içinde görünür: teller artık sonraki notaları parmak konumuyla sabit noktalar olarak çizmez, üflemeliler, bandoneon ve akordeon panelleri de Uyarı yok ile bile bir sonraki adımı önceden göstermez. Üflemeli panellerine tuşlarda, valflerde, sürgüde ve mızıka deliklerinde halkalar eklendi.
- Çok kanallı başlıklardaki pist adları, satırda yer olduğu sürece artık kesilmez (sıkışık bir şerit adı birkaç harfe sıkıştırıyordu) ve sığmayan ad ipucunda tam olarak görünür.
