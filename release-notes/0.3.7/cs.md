### Přidáno

- Přejmenuj libovolnou stopu v panelu Stopy nebo ve multistopě (dvojklik na její název, nebo Přejmenovat v její nabídce), s návrhy všech nástrojů katalogu v jazyce rozhraní už při psaní. Výběrem nástroje stopa získá jeho ikonu, zvuk a zobrazení; u nového druhu nástroje se nabídne přepracování not. „Obnovit původní název“ ho vrátí.
- Perkuse se rozdělují na své nástroje (velký buben, malý buben, congy, shakery a další), každý je samostatná stopa s vlastními notami. Latinská, ruční a orchestrální perkuse hraje zvukem správného nástroje a jiným úderem pro každou notu a přepis rozlišuje údery congy i to, ke kterému nástroji patří každý úder smíšené rodiny.
- Bicí a perkuse mají zobrazení Partitura, každá osnova nese jméno svého nástroje, a Partitura je vidět i v exportovaném videu. Řádky bicích a perkusí mají svou ikonu, lze je přetažením přeřadit a mají tlačítka M a S.
- Akordy se nyní čtou ve 2 úrovních, obecné a rozšířené, ze zvuku i z not oddělených partů. Ovládací prvek v zpěvníku akordů, v zobrazení Noty a ve multistopě vybírá, kterou úroveň vidíš, a akordy s několika přidanými tóny se zapisují jako Am(add9,11).
- Exportuj partituru vybraných partů, nebo part libovolného zobrazení pro libovolný nástroj. Vysází se znovu z not v jednom taktu a v tónině díla, v obvyklém orchestrálním pořadí a s perkusními osnovami; každá osnova nese jméno ze seznamu stop a hraje v čase se záznamem, čistěji a po hlasech.
- Hlavní zpěv lze nechat zazpívat z textu: syntetický hlas (CHiAKi, nainstaluje se na požádání) zpívá text nad notami hlavního zpěvu a „Zazpíváno syntetickým hlasem“ je zdroj, který si pro tu stopu můžeš poslechnout.
- Zvuky nástrojů se vybírají v okně prvního spuštění a v Nastavení; vybrané balíčky se stáhnou po enginech a počítají se do kontroly disku a „Nainstalovat bez zvuků“ je přeskočí.
- Ovladač zvuku, výstup a vyrovnávací paměť se vybírají v Nastavení a použijí se hned a všechny zvuky aplikace hrají na zvoleném výstupu.
- Lišty zobrazení mají 6 zón, s tím, co hraje, zobrazeným v záhlaví, minimální rozvržení a dvouřádkovou lištu, a lišta multistopy má stejné zóny. Přepínač nadcházejících not a nápovědy předem ukazují, co přijde, dřív než to zazní.
- Nabídka zdroje má šipku, která ji označuje, a zazpívaná stopa se počítá do toho, co hraje.
- Okno importu pojmenovává průchod Mega a ukazuje jen nalezené nástroje a okno stahování enginů pojmenovává soubor, který se stahuje.

### Změněno

- Panel videa začíná skrytý; tlačítko videa vpravo nahoře ho zobrazí.
- Noty se zobrazují jako jeden krok, který se plní stopu po stopě, a seznam kroků v okně importu má výšku, kterou jeho řádky opravdu zabírají, takže se už zbytečně neposouvá.
- Panel Stopy říká, co která stopa hraje, stejnými slovy jako záhlaví zobrazení, a zvuky MIDI jsou pojmenované v jazyce rozhraní.
- Názvy smíšených a nerozpoznaných perkusních stop jsou přeložené a druhý název perkusního páru se v jiných jazycích než angličtině a němčině píše s velkým písmenem jen na začátku.
- Oznámení vypadají jako zbytek aplikace a znovu nabídnuté oznámení nahradí to, které už bylo zobrazené.
- Přepnutí stopy na MIDI je okamžité, protože hlasy díla se načítají předem, a stopy se dekódují před zvukem, takže se přehrávání méně zadrhává.
- Oddělení hlasů a oddělení Mega běží jedno po druhém a běžící Mega se rozšíří, když skončí další krok umělé inteligence, což zrychluje import velkého díla.
- Dělení textu na řádky a zjišťování, kde je part přítomen, jsou rychlejší a noty se přepisují bez nastavení paměti, které některé počítače zpomalovalo.
- Když se dvě oddělené hlavy překrývají, výběr mezi nimi využívá důkazy klasifikátoru nástrojů.
- Akordy se stále berou jen ze zvuku, když selžou noty partů.

### Opraveno

- Jemné oddělení bicích se jmenuje podle toho, čím bicí jsou („Jemné oddělení: perkuse“ nebo „Jemné oddělení: bicí souprava“), v okně importu, v panelu Úlohy, v sekci Kroky a v dialogu Znovu zpracovat a jeho řádek po skončení vypíše, co našlo, místo částí soupravy, které mohlo najít.
- Takty drží ve skladbě stejný počet dob: doba se dekóduje modelem ukazatele taktu místo braní každého vrcholu trackeru, takže synkopické akcenty a protitahy se už nepočítají jako doby a takty skladby ve 4/4 už nestřídají 1 a 7 dob. Dříve vytvořená díla ukazují dobu jako zastaralou; Znovu zpracovat ji zjistí znovu a akordy se vytvoří znovu.
- Zpěvník akordů píše své takty na stejné takty jako pravítko a metronom (používal pevné takty po 2 s bez partitury) a změna akordu pár milisekund vedle taktové čáry patří do taktu, který tam začíná.
- Perkusní stopa hraje své vlastní MIDI bicích, sólo funguje na každém druhu stopy v Originálu i v MIDI a zrušení sóla obnoví mix.
- Nahrávka hraje dál, dokud není připraveno MIDI, které ji nahrazuje, a živá stopa hraje své MIDI jen jednou, když je na disku její render.
- Údery perkusí padají na své nástupy a nástupy slabého šumu se už nepovažují za údery.
- Díla se staršími soubory ukazují jedno oznámení Znovu zpracovat místo několika.
- Návrh partitury napsaný před takty v jednom metru je označen jako zastaralý a part vynechaný při výběru partů už nenechává za sebou svou skupinu.
- Souprava a Části jsou v Partituře bicích vypnuté, s uvedeným důvodem.
- Kroužky, které značí noty v zobrazeních, začínají uvnitř své dráhy a uzavírají se na notě.
- Řádek panelu Stopy přesně na hraně své šířky už nepřeskakuje sem a tam.
- Lišty zobrazení se už neustále nepřizpůsobují.
- Balíček zvuků, který potřebuje několik partů naráz, se připraví celý a bez chyb.
- Akordy se váží podle toho, kolik z každého partu mix zní, a každý snímek akordu se časuje na svůj střed.
