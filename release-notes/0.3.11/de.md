### Hinzugefügt

- Der Partitur-Export schreibt jetzt auch MusicXML (komprimiert) und MIDI. Das MIDI entsteht aus der exportierten Partitur, sodass Takte, Tempo, Taktarten und Instrumente übereinstimmen, mit einer Spur pro Stimme, mit bereits ausgespielten Wiederholungen, Volten, D.C. und D.S. und der Lautstärke der Dynamik. Es enthält auch, was MIDI ausdrücken kann: Glissandi als Pitch-Bend (entlang der echten Gleitkurve, wenn das Werk sie hat), Text, Akkordsymbole, Staccato, Akzente, Dynamik und Bindebögen als Spielweise. Jedes Format im Export-Dialog und der Dialog MIDI exportieren erklärt in einer Zeile, wofür es gedacht ist und was ein Notenprogramm aus einem MIDI nicht zurückbekommt (es macht daraus keine Notensymbole mehr).

### Behoben

- Sibelius öffnet das exportierte MusicXML jetzt: Zuvor lehnte es die Datei als "neuere Version" ab. Der Export verwendet nun MusicXML 3.0, auch über MusicXML exportieren auf der Karte der Bibliothek.
- Gitarre, Mandoline, Bass, Kontrabass, Synthesizer und Holzbläser, die unter Windows und macOS stumm blieben, wenn der Pfad des Klangordners ein Leerzeichen enthielt (zum Beispiel "Zapada Studio" oder ein Benutzername mit Leerzeichen), klingen jetzt, und die stumm gebliebenen Spuren werden von selbst neu erzeugt.
