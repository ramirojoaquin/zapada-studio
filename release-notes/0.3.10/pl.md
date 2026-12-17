### Dodano

- Glissanda i ześlizgi są wykrywane w partiach instrumentów, które potrafią ślizgać się po dźwiękach (smyczki, głos, puzony, klarnety, saksofony, bas bezprogowy, harmonijka): zapisują się razem z nutami, brzmią jako pitch bend z dźwiękami instrumentów i w wyeksportowanym MIDI, a rysowane są jako prawdziwa krzywa wysokości dźwięku w rolkach, jako przesuwający się palec na strunach i jako linia glissanda w partyturze.
- Szerokość kolumny nagłówków ścieżek w widoku wielościeżkowym można zmieniać, przeciągając jej uchwyt (dwukrotne kliknięcie przywraca), a ona zapamiętuje swoją szerokość.

### Zmieniono

- Ścieżka, której model nie słyszy ani jako jej własnego instrumentu, ani jako jego rodziny (bandoneon wśród klawiszowych), nie jest już po cichu nazywana od rodziny: pyta "Akordeon czy bandoneon?" albo, przy innym instrumencie, który z najbliższych to jest. 6 ścieżek z pierwszego rozdzielenia ocenia teraz także klasyfikator instrumentów, a bas słyszany jako kontrabas jest transkrybowany jako kontrabas, chyba że wybierzesz inny instrument. Gdy klasyfikator słyszy inny instrument niż mówi nazwa ścieżki z pierwszego przebiegu (ścieżka fortepianu, która jest bandoneonem), panel Ścieżki pyta, jaki to instrument, a odpowiedź nazywa ścieżkę i ustala, jak jest transkrybowana i pokazywana. Przetwórz ponownie dodaje to nazewnictwo do starszych utworów.
- Każda partia jest teraz transkrybowana wszystkimi silnikami pasującymi do jej instrumentu i zostaje ten, którego nuty najlepiej zgadzają się z własnym dźwiękiem ścieżki: skrzypce, których nuty z YourMT3 pokrywały połowę melodii, dostają teraz silnik, który ją pokrywa. Menu Silnik pokazuje najpierw wybór automatyczny ("Automatycznie: Basic Pitch") z oceną każdego silnika w podpowiedzi; silnik wybrany z nazwy zostaje, gdy partia jest transkrybowana ponownie. Wyższa czułość obniża teraz także własne progi silników (Basic Pitch i SwiftF0), więc naprawdę znajduje więcej nut.
- Ścieżka fortepianu usłyszana lub podana jako inny instrument (bandoneon) jest transkrybowana silnikami tego instrumentu zamiast modelem fortepianu.
- Syntetyczny głos śpiewający przeniósł się z okna importu do menu Zmień dźwięk ścieżki głosu, gdzie wybiera się go po przetworzeniu utworu.

### Naprawiono

- Długa nuta, którą transkrypcja ucinała na kilka jednakowych nut (częste przy Basic Pitch na skrzypcach i bandoneonie), wychodzi teraz jako jedna nuta, gdy dźwięk ścieżki nie pokazuje nowego ataku w miejscu cięcia; prawdziwe powtórzone nuty (nowe pociągnięcie smyczka, ponownie zaartykułowany dźwięk) pozostają oddzielne, a wszystkie widoki zostawiają małą przerwę między 2 powtórzonymi nutami o tej samej wysokości, żeby nigdy nie wyglądały jak jedna.
- Krok, który kończy się błędem, bo dysk jest pełny lub przekroczył limit, mówi o tym teraz i wskazuje folder, a po zwolnieniu miejsca można go ponowić, zamiast kończyć się nieoczekiwanym błędem.
- Kroki nie zawodzą już, gdy systemowy folder tymczasowy jest pełny lub przekroczył limit: używają własnego folderu tymczasowego na dysku, usuwanego po zakończeniu kroku.
- Nadchodząca nuta pokazuje się na wszystkich rysunkach instrumentów tylko jako zamykający pierścień i tylko w oknie zapowiedzi: struny nie rysują już następnych nut jako stałych kropek z palcem, a panele instrumentów dętych, bandoneonu i akordeonu nie pokazują już z wyprzedzeniem następnego kroku, nawet z opcją Bez zapowiedzi. Panele instrumentów dętych dostają pierścienie na klapach, wentylach, rozsuwie i otworach harmonijki.
- Nazwy ścieżek w nagłówkach widoku wielościeżkowego nie są już ucinane, dopóki w wierszu jest miejsce (kompaktowy pas ściskał nazwę do kilku liter), a nazwa, która się nie mieści, pokazuje się w całości w podpowiedzi.
