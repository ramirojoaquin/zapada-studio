### Hozzáadva

- A frissítési értesítés a jegyzeteit a felület nyelvén mutatja.
- A hang módosítása bármilyen hangszert kínál: a hangmagassággal bíró sáv bármilyen hangmagassággal bíró hangszert kaphat, családok szerint csoportosítva, míg a hangmagasság nélküli ütőhangszerek csak dobfelszereléseket kínálnak.
- Az Ami jön egyetlen vezérlőt kapott a nézet sávjában: Nincs jelzés, Megjelenés vagy Gyűrű, állítható ablakkal 0,25 és 2 s között (alapértelmezés szerint 0,5 s), amely megszabja, mennyivel egy hang előtt jelenik meg a jelzése.

### Módosítva

- Az MI-motor frissítése minden lépésnél megmondja, mit csinál: mozgó lépéssáv, valódi előrehaladás, eltelt idő és egy egyszerű szavakkal írt sor minden szakaszhoz.
- Az Ami jön jelzései éles, rövid gyűrűk, amelyek csak a következő ütésre záródnak, és csak a hangszerek rajzain jelennek meg (billentyűk, dobfelszerelés, húrok és fúvósok); a gördülő és a hulló hangjegyek nézete már nem változik velük.
- A két spektrogramlépés neve "teljes keverék" és "szétválasztott sávok", a második pedig megszámolja a kész sávokat.

### Javítva

- Minden végleges sáv a finom szétválasztások után és kézi felosztás után kapja meg a spektrogramját, és a lépés addig befejezetlennek látszik.
- A "CPU-n (lassabb)" csak akkor jelenik meg, ha a videokártyára szánt lépés a processzoron fut; a szándékosan a processzoron futó lépések csak azt mondják: "CPU-n".
- Az Ami jön ki- és bekapcsolása, illetve az S vagy M megnyomása a dobnézetben már nem akad, és a nézet már nem ugrik.
- A motorellenőrzés leállítja az általa indított folyamatokat, ha lejár az idő, és az ellenőrzésen megbukó videokártyát jelzi, mielőtt a frissítés átvált a processzorra.
