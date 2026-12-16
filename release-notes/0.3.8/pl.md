### Dodano

- Powiadomienie o aktualizacji pokazuje swoje uwagi w języku interfejsu.
- Zmiana dźwięku oferuje dowolny instrument: ścieżka z wysokością dźwięku może przyjąć dowolny instrument z wysokością dźwięku, pogrupowany według rodzin, a perkusja bez wysokości dźwięku oferuje tylko zestawy perkusyjne.
- Następne ma jedną kontrolkę na pasku widoku, Bez zapowiedzi, Pojawianie lub Pierścień, z regulowanym oknem od 0,25 do 2 s (domyślnie 0,5 s), które określa, ile przed nutą pojawia się jej sygnał.

### Zmieniono

- Aktualizacja silnika AI mówi, co robi na każdym kroku, z ruchomym paskiem kroku, prawdziwym postępem, upływającym czasem i wierszem prostymi słowami dla każdej fazy.
- Sygnały Następnego to wyraźne, krótkie pierścienie, które zamykają się tylko na następnym uderzeniu, i pojawiają się wyłącznie na rysunkach instrumentów (klawiatura, perkusja, struny i dęte); widoki rolki i spadających nut już się z nimi nie zmieniają.
- Dwa kroki spektrogramu nazywają się "pełny miks" i "rozdzielone ścieżki", a drugi liczy gotowe ścieżki.

### Naprawiono

- Każda końcowa ścieżka dostaje swój spektrogram po dokładnych rozdzieleniach i po ręcznym podziale, a do tego czasu krok wygląda na niedokończony.
- "na CPU (wolniej)" pojawia się tylko wtedy, gdy krok przeznaczony dla karty graficznej działa na procesorze; kroki, które z założenia działają na procesorze, mówią tylko "na CPU".
- Przełączenie Następnego albo naciśnięcie S lub M w widoku perkusji już nie zawiesza programu, a widok już nie skacze.
- Sprawdzanie silnika zatrzymuje uruchomione przez siebie procesy, gdy upłynie czas, a karta graficzna, która nie przejdzie sprawdzenia, jest zgłaszana, zanim aktualizacja przejdzie na procesor.
