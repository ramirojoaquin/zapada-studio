### Přidáno

- Glissanda a sjezdy se rozpoznávají v partech nástrojů, které umějí klouzat (smyčcové nástroje, hlas, pozouny, klarinety, saxofony, basa bez pražců, harmonika): ukládají se spolu s notami, znějí jako pitch bend se zvuky nástrojů i v exportovaném MIDI a kreslí se jako skutečná křivka výšky tónu ve válcích, jako klouzající prst na strunách a jako glissandová čára v notách.
- Šířku sloupce se záhlavími stop ve vícestopém zobrazení lze měnit tažením jeho úchytu (dvojklik ji vrátí) a pamatuje si ji.

### Změněno

- Stopa, kterou model neslyší ani jako její vlastní nástroj, ani jako její rodinu (bandoneon mezi klávesovými nástroji), se už tiše nepojmenuje podle rodiny: zeptá se "Akordeon, nebo bandoneon?" nebo u jiného nástroje, který z nejbližších to je. 6 stop z prvního rozdělení posuzuje nyní také klasifikátor nástrojů a basa slyšená jako kontrabas se přepíše jako kontrabas, pokud nezvolíte jiný nástroj. Když klasifikátor slyší jiný nástroj, než říká název stopy z prvního průchodu (klavírní stopa, která je bandoneon), panel Stopy se zeptá, o jaký nástroj jde, a odpověď stopu pojmenuje a určí, jak se přepisuje a zobrazuje. Znovu zpracovat doplní pojmenování u starších děl.
- Každý part se nyní přepisuje všemi enginy, které se k jeho nástroji hodí, a ponechá se ten, jehož noty nejlépe odpovídají vlastnímu zvuku stopy: housle, jejichž noty z YourMT3 pokrývaly polovinu melodie, nyní dostanou engine, který ji pokrývá. Nabídka Engine ukazuje jako první automatickou volbu ("Automaticky: Basic Pitch") s hodnocením každého enginu v nápovědě; engine vybraný jménem zůstane, když se part přepisuje znovu. Vyšší citlivost nyní snižuje i vlastní prahy enginů (Basic Pitch a SwiftF0), takže skutečně najde více not.
- Klavírní stopa slyšená nebo uvedená jako jiný nástroj (bandoneon) se přepisuje enginy tohoto nástroje místo klavírního modelu.
- Syntetický zpěv se přesunul z dialogu importu do nabídky Změnit zvuk u hlasové stopy, kde se vybírá po zpracování díla.

### Opraveno

- Dlouhá nota, kterou přepis rozdělil na několik stejných not (časté u Basic Pitch na houslích a bandoneonu), nyní vyjde jako jedna nota, pokud zvuk stopy v místě řezu neukazuje nový nástup; skutečné opakované noty (nový tah smyčcem, znovu nasazený tón) zůstanou oddělené a všechna zobrazení nechávají malou mezeru mezi 2 opakovanými notami stejné výšky, aby nikdy nevypadaly jako jedna.
- Krok, který selže, protože je disk plný nebo překročil kvótu, to nyní řekne a uvede složku, a po uvolnění místa ho lze zkusit znovu, místo aby skončil neočekávanou chybou.
- Kroky už nepadají, když je systémová dočasná složka plná nebo nad kvótou: používají vlastní dočasnou složku na disku, která se po skončení kroku odstraní.
- Nadcházející nota se na všech výkresech nástrojů zobrazuje jen jako uzavírací kroužek a jen v okně předstihu: struny už nekreslí další noty jako pevné tečky s prstokladem a panely dechových nástrojů, bandoneonu a akordeonu už neukazují další krok předem, ani s volbou Bez ohlášení. Panely dechových nástrojů dostávají kroužky na klapkách, ventilech, rozšlápnutí a otvorech harmoniky.
- Názvy stop v záhlavích vícestopého zobrazení se už neořezávají, dokud je v řádku místo (kompaktní dráha stlačila název na pár písmen), a název, který se nevejde, se zobrazí celý v nápovědě.
