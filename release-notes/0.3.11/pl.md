### Dodano

- Eksport partytury zapisuje teraz także MusicXML (skompresowany) i MIDI. MIDI powstaje z wyeksportowanej partytury, więc takty, tempo, metra i instrumenty się zgadzają, z jedną ścieżką na partię, z wykonanymi już repetycjami, prima i secunda volta, D.C. i D.S. oraz siłą dynamiki. Zawiera też to, co MIDI potrafi wyrazić: glissanda jako pitch bend (wzdłuż prawdziwej krzywej ześlizgu, jeśli utwór ją ma), tekst, oznaczenia akordów, staccato, akcenty, dynamikę i łuki legato jako sposób wykonania. Każdy format w oknie eksportu oraz okno Eksportuj MIDI wyjaśnia w jednym wierszu, do czego służy i czego edytor nut nie odzyska z MIDI (nie zamieni go z powrotem w symbole).

### Naprawiono

- Sibelius otwiera teraz wyeksportowany MusicXML: wcześniej odrzucał go jako "nowszą wersję". Eksport używa teraz MusicXML 3.0, także z Eksportuj MusicXML na karcie biblioteki.
- Gitara, mandolina, bas, kontrabas, syntezator i drewniane dęte, które milczały w systemach Windows i macOS, gdy ścieżka folderu z dźwiękami zawierała spację (na przykład "Zapada Studio" lub nazwę użytkownika ze spacją), grają teraz, a ścieżki, które zostały ciche, są tworzone ponownie same.
