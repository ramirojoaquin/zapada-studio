### Dodano

- Zmień nazwę dowolnej ścieżki w panelu Ścieżki lub w widoku wielościeżkowym (dwukrotne kliknięcie nazwy albo Zmień nazwę w jej menu), z podpowiedziami wszystkich instrumentów katalogu w języku interfejsu podczas pisania. Wybór instrumentu nadaje ścieżce jego ikonę, brzmienie i widok; nowy rodzaj instrumentu proponuje ponowne przygotowanie nut. „Przywróć pierwotną nazwę” ją zwraca.
- Perkusja jest dzielona na swoje instrumenty (stopa, werbel, kongi, shakery i inne), każdy to osobna ścieżka z własnymi nutami. Perkusja latynoska, ręczna i orkiestrowa gra brzmieniem właściwego instrumentu i innym uderzeniem dla każdej nuty, a transkrypcja rozróżnia uderzenia kongi i to, do którego instrumentu należy każde uderzenie z rodziny mieszanej.
- Perkusja i instrumenty perkusyjne mają widok Partytura, w którym każda pięciolinia nosi nazwę swojego instrumentu, a Partytura widnieje też w wyeksportowanym wideo. Wiersze perkusji i instrumentów perkusyjnych mają swoją ikonę, można je przeciągać, by zmienić kolejność, i mają przyciski M i S.
- Akordy są teraz odczytywane na 2 poziomach, ogólnym i rozszerzonym, z dźwięku i z nut rozdzielonych partii. Przełącznik w arkuszu akordów, w widoku Nuty i w widoku wielościeżkowym wybiera, który poziom widzisz, a akordy z kilkoma dodanymi dźwiękami zapisuje się jak Am(add9,11).
- Wyeksportuj partyturę wybranych partii albo partię dowolnego widoku dla dowolnego instrumentu. Jest składana od nowa z nut w jednym metrum i w tonacji utworu, w zwykłej kolejności orkiestrowej i z pięcioliniami perkusji; każda pięciolinia nosi nazwę z listy ścieżek, a całość gra równo z nagraniem, czyściej i w głosach.
- Wokal główny można odśpiewać z tekstu: syntetyczny głos (CHiAKi, instalowany na życzenie) śpiewa tekst na nutach wokalu głównego, a „Zaśpiewana syntetycznym głosem” to źródło, które możesz odsłuchać dla tej ścieżki.
- Brzmienia instrumentów wybiera się w oknie pierwszego uruchomienia i w Ustawieniach; wybrane paczki pobierają się po silnikach i liczą się w kontroli dysku, a „Zainstaluj bez brzmień” je pomija.
- Sterownik audio, wyjście i bufor wybiera się w Ustawieniach i stosuje na żywo, a każdy dźwięk aplikacji gra na wybranym wyjściu.
- Paski widoków mają 6 stref, z tym, co gra, pokazanym w nagłówku, minimalne układy i dwuwierszowy pasek, a pasek widoku wielościeżkowego ma te same strefy. Przełącznik nadchodzących nut i wskazówki z wyprzedzeniem pokazują, co nadchodzi, zanim zabrzmi.
- Menu źródła ma strzałkę, która je oznacza, a odśpiewana ścieżka liczy się do tego, co gra.
- Okno importu nazywa przebieg Mega i pokazuje tylko znalezione instrumenty, a okno pobierania silników nazywa pobierany plik.

### Zmieniono

- Panel wideo startuje ukryty; przycisk wideo w prawym górnym rogu go pokazuje.
- Nuty pokazują się jako jeden krok, który wypełnia się ścieżka po ścieżce, a lista kroków w oknie importu ma wysokość, którą naprawdę zajmują jej wiersze, więc nie przewija się już bez potrzeby.
- Panel Ścieżki mówi, co gra każda ścieżka, tymi samymi słowami co nagłówek widoku, a brzmienia MIDI mają nazwy w języku interfejsu.
- Nazwy ścieżek perkusji mieszanej i nierozpoznanej są przetłumaczone, a druga nazwa pary perkusyjnej w innych językach niż angielski i niemiecki zaczyna się wielką literą tylko na początku.
- Powiadomienia wyglądają jak reszta aplikacji, a powiadomienie zaproponowane ponownie zastępuje to, które już było widoczne.
- Przełączenie ścieżki na MIDI jest natychmiastowe, bo głosy utworu ładują się z wyprzedzeniem, a ścieżki są dekodowane przed dźwiękiem, żeby odtwarzanie rzadziej się zacinało.
- Rozdzielanie wokali i rozdzielanie Mega działają jedno po drugim, a trwające Mega rozszerza się, gdy kończy się inny krok AI, co przyspiesza import dużego utworu.
- Dzielenie tekstu na wiersze i sprawdzanie, gdzie partia jest obecna, są szybsze, a nuty są transkrybowane bez ustawienia pamięci, które spowalniało niektóre komputery.
- Gdy dwie rozdzielone główki nakładają się, wybór między nimi korzysta ze wskazań klasyfikatora instrumentów.
- Akordy nadal powstają z samego dźwięku, gdy zawiodą nuty partii.

### Naprawiono

- Dokładne rozdzielanie perkusji nosi nazwę tego, czym jest perkusja („Dokładne rozdzielanie: instrumenty perkusyjne” lub „Dokładne rozdzielanie: zestaw perkusyjny”), w oknie importu, w panelu Zadania, w sekcji Kroki i w oknie Przetwórz ponownie, a jego wiersz po zakończeniu wymienia, co znalazło, zamiast elementów zestawu, które mogło znaleźć.
- Takty zachowują tę samą liczbę miar w całym utworze: puls jest dekodowany modelem wskaźnika taktu zamiast brania każdego szczytu trackera, więc akcenty synkopowane i offbity nie liczą się już jako miary, a takty utworu w 4/4 nie przeskakują już między 1 a 7 miarami. Utwory zrobione wcześniej pokazują puls jako nieaktualny; Przetwórz ponownie wykrywa go na nowo i przelicza akordy.
- Arkusz akordów zapisuje swoje takty na tych samych taktach co linijka i metronom (używał stałych taktów po 2 s bez partytury), a zmiana akordu o kilka milisekund od kreski taktowej trafia do taktu, który tam się zaczyna.
- Ścieżka perkusyjna gra własne MIDI perkusji, solo działa na każdym rodzaju ścieżki w Oryginale i w MIDI, a zdjęcie solo przywraca miks.
- Nagranie gra dalej, dopóki nie będzie gotowe MIDI, które je zastępuje, a ścieżka na żywo gra swoje MIDI tylko raz, gdy na dysku jest jej render.
- Uderzenia perkusji trafiają w swoje ataki, a początki cichego szumu nie są już brane za uderzenia.
- Utwory ze starszymi plikami pokazują jedno powiadomienie Przetwórz ponownie zamiast kilku.
- Szkic partytury zapisany przed taktami w jednym metrum jest oznaczany jako nieaktualny, a partia pominięta przy wyborze partii nie zostawia już po sobie swojej grupy.
- Zestaw i Elementy są wyłączone w Partyturze perkusji, z podanym powodem.
- Pierścienie oznaczające nuty w widokach zaczynają się wewnątrz swojego toru i zamykają się na nucie.
- Wiersz panelu Ścieżki dokładnie na granicy jego szerokości nie przeskakuje już tam i z powrotem.
- Paski widoków nie dopasowują się już bez przerwy.
- Paczka brzmień, której potrzebuje naraz kilka partii, jest przygotowywana w całości i bez błędów.
- Akordy są ważone tym, ile z każdej partii słychać w miksie, a każda ramka akordu jest datowana na swój środek.
