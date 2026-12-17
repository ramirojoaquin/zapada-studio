### Hozzáadva

- A glissandók és csúszások felismerése megtörténik azoknak a hangszereknek a szólamaiban, amelyek csúsztatni tudnak (vonós hangszerek, ének, harsonák, klarinétok, szaxofonok, fret nélküli basszus, szájharmonika): a hangokkal együtt tárolódnak, pitch bendként szólnak a hangszerhangokkal és az exportált MIDI-ben, és a görgetősávokban a valódi hangmagasság-görbeként, a húrokon csúszó ujjként, a kottában pedig glissandóvonalként jelennek meg.
- A többsávos nézet sávfejléceinek oszlopát a fogantyújának húzásával át lehet méretezni (dupla kattintás visszaállítja), és megjegyzi a szélességét.

### Módosítva

- Azt a sávot, amelyet a modell sem a saját hangszereként, sem a családjaként nem hall (egy bandoneon a billentyűs hangszerek között), már nem nevezi el csendben a családról: megkérdezi, hogy "Harmonika vagy bandoneon?", más hangszer esetén pedig azt, hogy a legközelebbiek közül melyik. Az első szétválasztás 6 sávját most a hangszer-osztályozó is megítéli, és a nagybőgőként hallott basszust nagybőgőként írja át, hacsak nem választasz másik hangszert. Ha az osztályozó más hangszert hall, mint amit az első kör egy sávjának neve mond (egy zongorasáv, amely bandoneon), a Sávok panel megkérdezi, melyik hangszer az, és a válasz elnevezi a sávot, és meghatározza, hogyan írja át és jeleníti meg. Az Újrafeldolgozás hozzáadja az elnevezést a régebbi művekhez.
- Minden szólamot mostantól a hangszeréhez illő összes motorral átír, és azt tartja meg, amelynek hangjai a legjobban illenek a sáv saját hangjához: egy hegedű, amelynek YourMT3-hangjai a dallam felét fedték, most azt a motort kapja, amely lefedi. A Motor menü elsőként az automatikus választást mutatja ("Automatikus: Basic Pitch"), az egyes motorok pontszámával az eszköztippben; a név szerint választott motor megmarad, amikor a szólamot újra átírja. A nagyobb érzékenység mostantól a motorok saját küszöbeit is csökkenti (Basic Pitch és SwiftF0), így valóban több hangot talál.
- Az olyan zongorasávot, amelyet más hangszerként (egy bandoneonként) hallottak vagy megadtak, annak a hangszernek a motoraival írja át a zongoramodell helyett.
- A szintetikus énekhang az importálási párbeszédablakból az énekhang sávjának Hang módosítása menüjébe került, ahol a mű feldolgozása után lehet kiválasztani.

### Javítva

- Egy hosszú hang, amelyet az átírás több egyforma hangra vágott (gyakori a Basic Pitchnél hegedűn és bandoneonon), mostantól egyetlen hangként jelenik meg, ha a sáv hangja a vágásnál nem mutat új megszólalást; az igazi ismételt hangok (új vonóhúzás, újra megszólaltatott hang) külön maradnak, és minden nézet kis rést hagy 2 azonos magasságú ismételt hang között, hogy sosem tűnjenek egynek.
- Az a lépés, amely azért hibázik, mert a lemez megtelt vagy túllépte a kvótáját, ezt most kimondja, és megnevezi a mappát, és a hely felszabadítása után újra lehet próbálni, ahelyett hogy váratlan hibával érne véget.
- A lépések már nem hibáznak, ha a rendszer ideiglenes mappája megtelt vagy túllépte a kvótáját: saját ideiglenes mappát használnak a lemezen, amelyet a lépés végén törölnek.
- A következő hang minden hangszerrajzon csak záró gyűrűként jelenik meg, és csak az előrejelzési ablakában: a húrok már nem rajzolják ki a következő hangokat rögzített pontokként ujjrenddel, a fúvós, bandoneon és harmonika panelek pedig már nem mutatják előre a következő lépést, a Nincs jelzés mellett sem. A fúvós panelek gyűrűket kapnak a billentyűkön, szelepeken, a vonáson és a szájharmonika lyukain.
- A sávnevek a többsávos nézet fejléceiben már nem vágódnak le, amíg a soron van hely (egy kompakt sáv néhány betűre nyomta össze a nevet), és az a név, amely nem fér ki, teljes egészében látszik az eszköztippben.
