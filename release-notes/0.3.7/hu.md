### Hozzáadva

- Nevezz át bármelyik sávot a Sávok panelen vagy a többsávos nézetben (dupla kattintás a nevére, vagy Átnevezés a menüjében); gépelés közben a katalógus összes hangszeréből kapsz javaslatot a felület nyelvén. A hangszer kiválasztása után a sáv megkapja annak ikonját, hangzását és nézetét; új hangszertípusnál felajánlja a hangjegyek újragenerálását. Az „Eredeti név visszaállítása” visszaadja a korábbi nevet.
- Az ütőhangszerek a saját hangszereikre bomlanak (nagydob, pergődob, conga, shaker és más), mindegyik külön sáv saját hangjegyekkel. A latin, a kézi és a zenekari ütőhangszerek a megfelelő hangszer hangján szólnak, minden hangjegyhez külön ütéssel, az átirat pedig megkülönbözteti a conga ütéseit, és azt, hogy egy vegyes család minden ütése melyik hangszerhez tartozik.
- A dobfelszerelésnek és az ütőhangszereknek van Kotta rajza, ahol minden vonalrendszer a hangszeréről kapta a nevét, és a Kotta az exportált videóban is látszik. A dobfelszerelés és az ütőhangszerek sorainak van saját ikonjuk, áthúzással átrendezhetők, és van M és S gombjuk.
- Az akkordokat most 2 szinten olvassa a program, általános és kibővített szinten, a hangból és az elkülönített szólamok hangjegyeiből. Az Akkordlap, a Hangjegyek nézet és a többsávos nézet egy kapcsolója választja ki, melyiket látod, a több hozzáadott hangot tartalmazó akkordok pedig így íródnak: Am(add9,11).
- Exportálj kottát a kiválasztott szólamokról, vagy bármelyik nézet szólamát bármelyik hangszerre. A hangjegyekből újra szedi egyetlen ütemmutatóban és a mű hangnemében, a szokásos zenekari sorrendben és ütőhangszeres vonalrendszerekkel; minden vonalrendszer a sávlista nevét viseli, és a felvétellel együtt szól, tisztábban és szólamonként.
- A fő ének visszaénekelhető a szövegből: egy szintetikus hang (CHiAKi, kérésre települ) elénekli a szöveget a fő ének hangjegyein, és az „A szintetikus hang énekli” egy forrás, amelyet meghallgathatsz ahhoz a sávhoz.
- A hangszerhangok az első indításkor megjelenő ablakban és a Beállításokban választhatók ki; a kiválasztott csomagok a motorok után töltődnek le, beleszámítanak a lemezellenőrzésbe, a „Telepítés hangok nélkül” pedig kihagyja őket.
- Az audiomeghajtó, a kimenet és a puffer a Beállításokban választható, és azonnal érvénybe lép, az alkalmazás minden hangja a kiválasztott kimeneten szól.
- A nézetek sávjainak 6 zónája van, a fejlécben látszik, hogy mi szól, vannak minimális elrendezések és kétsoros sáv, és a többsávos nézet sávjának ugyanezek a zónái. A következő hangok kapcsolója és az előzetes jelzések megmutatják, mi következik, mielőtt megszólal.
- A forrás menün van egy nyíl, amely jelöli, és az elénekelt sáv beleszámít abba, ami szól.
- Az importálás ablak megnevezi a Mega menetét, és csak a talált hangszereket mutatja, a motorletöltés ablak pedig megnevezi a letöltött fájlt.

### Módosítva

- A videópanel rejtve indul; a jobb felső sarokban lévő videógomb megjeleníti.
- A hangjegyek egyetlen lépésként jelennek meg, amely sávról sávra telik meg, és az importálás ablak lépéslistájának magassága megegyezik a sorai tényleges magasságával, így már nem görgethető feleslegesen.
- A Sávok panel megmondja, mit játszik az egyes sáv, ugyanazokkal a szavakkal, mint a nézet fejléce, a MIDI-hangok neve pedig a felület nyelvén jelenik meg.
- A vegyes és az azonosítatlan ütőhangszersávok nevei le vannak fordítva, az ütőhangszerpárok második neve pedig az angoltól és a némettől eltérő nyelveken csak az elején írandó nagybetűvel.
- Az értesítések úgy néznek ki, mint az alkalmazás többi része, és az újra felajánlott értesítés felváltja a már látható értesítést.
- Egy sáv MIDI-re váltása azonnali, mert a mű szólamait előre betölti, a sávokat pedig a hang előtt dekódolja, így a lejátszás kevésbé akad.
- A szólamok szétválasztása és a Mega szétválasztása egymás után fut, a futó Mega pedig kiszélesedik, amikor egy másik MI-lépés befejeződik, ami felgyorsítja egy nagy mű importálását.
- A szöveg sorokra bontása és annak megállapítása, hol van jelen egy szólam, gyorsabb, a hangjegyek átírása pedig nem használ olyan memóriabeállítást, amely egyes számítógépeket lassított.
- Ha két elkülönített hangjegyfej átfedi egymást, a köztük lévő választás a hangszerosztályozó bizonyítékait használja.
- Az akkordok továbbra is csak a hangból készülnek, ha a szólamok hangjegyei nem sikerülnek.

### Javítva

- A dobok finom szétválasztása azt a nevet viseli, amit a dobok jelentenek („Finom szétválasztás: ütőhangszerek” vagy „Finom szétválasztás: dobfelszerelés”) az importálás ablakban, a Feladatok panelen, a Lépések szakaszban és az Újrafeldolgozás párbeszédablakban, a sora pedig a végén azt sorolja fel, amit talált, nem pedig a felszerelés lehetséges részeit.
- Az ütemek ugyanannyi ütést tartanak egy dalon át: az ütés dekódolása ütemmutató-modellel történik ahelyett, hogy a követő minden csúcsát venné, így a szinkópált hangsúlyok és az utánütések már nem számítanak ütésnek, és egy 4/4-es dal ütemei már nem váltakoznak 1 és 7 ütés között. A korábban készült művek elavultnak mutatják az ütést; az Újrafeldolgozás újra felismeri, és újra elkészíti az akkordokat.
- Az akkordlap az ütemeit ugyanazokra az ütemekre írja, mint a vonalzó és a metronóm (korábban kotta nélkül fix 2 mp-es ütemeket használt), és egy ütemvonaltól néhány ezredmásodpercre történő akkordváltás az ott kezdődő ütembe kerül.
- Egy ütőhangszersáv a saját dob-MIDI-jét játssza, a szóló bármilyen sávon működik az Eredetiben és a MIDI-ben, a szóló megszüntetése pedig visszaállítja a keverést.
- Egy felvétel addig szól tovább, amíg az őt felváltó MIDI el nem készül, az élő sáv pedig csak egyszer játssza le a MIDI-jét, ha van róla renderelés a lemezen.
- Az ütőhangszer-ütések a támadásaikra esnek, a halk zaj kezdetét pedig már nem tekinti ütésnek.
- A régebbi fájlokkal rendelkező művek egyetlen Újrafeldolgozás értesítést mutatnak többek helyett.
- Az egyetlen ütemmutatójú ütemek előtt írt kottavázlat elavultként van megjelölve, és a szólamválasztáskor kihagyott szólam már nem hagyja maga után a csoportját.
- A Felszerelés és az Elemek ki vannak kapcsolva a dobok Kottájában, az ok megjelenítésével.
- A nézetekben a hangjegyeket jelölő gyűrűk a sávjukon belül kezdődnek, és a hangjegy körül záródnak.
- A Sávok panel egy sora, amely pontosan a szélessége határán van, már nem ugrál ide-oda.
- A nézetek sávjai már nem igazodnak folyamatosan újra.
- Az a hangcsomag, amelyre egyszerre több szólamnak van szüksége, egészben és hibák nélkül készül el.
- Az akkordokat az súlyozza, hogy a keverés mennyit hallat az egyes szólamokból, és minden akkordkockát a közepéhez időzít.
