### Přidáno

- Oznámení o aktualizaci ukazuje své poznámky v jazyce rozhraní.
- Změnit zvuk nabízí jakýkoli nástroj: stopa s výškou tónu může dostat jakýkoli nástroj s výškou tónu, seskupený podle rodin, zatímco bicí bez výšky tónu nabízejí jen bicí soupravy.
- Co přijde má jediný ovladač na liště prohlížeče, Bez ohlášení, Objevení nebo Kruh, s nastavitelným oknem od 0,25 do 2 s (výchozí 0,5 s), které určuje, jak dlouho před notou se její nápověda objeví.

### Změněno

- Aktualizace motoru AI říká, co dělá v každém kroku, s pohyblivým pruhem kroku, skutečným postupem, uplynulým časem a řádkem prostými slovy pro každou fázi.
- Nápovědy Co přijde jsou ostré krátké kruhy, které se zavírají jen na další úder, a objevují se jen na kresbách nástrojů (klávesy, bicí, struny a dechy); zobrazení role a padajících not se s nimi už nemění.
- Dva kroky spektrogramu se jmenují "celý mix" a "oddělené stopy" a druhý počítá hotové stopy.

### Opraveno

- Každá konečná stopa dostane svůj spektrogram po jemných oddělováních a po ručním rozdělení a do té doby je krok vidět jako nedokončený.
- "na CPU (pomaleji)" se ukáže jen tehdy, když krok určený pro grafickou kartu běží na procesoru; kroky, které na procesoru běží záměrně, říkají jen "na CPU".
- Přepnutí Co přijde nebo stisk S či M v prohlížeči bicích už nezpůsobí zasekávání a prohlížeč už neskáče.
- Kontrola motoru zastaví procesy, které spustila, když vyprší čas, a grafická karta, která kontrolou neprojde, je ohlášena dřív, než aktualizace přejde na procesor.
