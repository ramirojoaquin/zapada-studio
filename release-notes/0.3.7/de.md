### Hinzugefügt

- Benenne jede Spur im Spuren-Bereich oder im Multitrack um (Doppelklick auf den Namen oder Umbenennen in ihrem Menü), mit Vorschlägen aller Instrumente des Katalogs in der Sprache der Oberfläche, während du tippst. Wer ein Instrument wählt, gibt der Spur dessen Symbol, Klang und Viewer; bei einer neuen Instrumentenart wird angeboten, die Noten neu zu erstellen. „Ursprünglichen Namen wiederherstellen“ gibt ihn zurück.
- Die Perkussion wird in ihre Instrumente aufgeteilt (Bassdrum, Snare, Congas, Shaker und mehr), jedes eine eigene Spur mit eigenen Noten. Lateinamerikanische, Hand- und Orchesterperkussion klingt mit dem Klang des richtigen Instruments und einem anderen Schlag für jede Note, und die Transkription unterscheidet die Schläge einer Conga und erkennt, zu welchem Instrument jeder Schlag einer gemischten Familie gehört.
- Das Schlagzeug und die Perkussion haben eine Partitur-Darstellung, jedes Notensystem nach seinem Instrument benannt, und die Partitur erscheint auch im exportierten Video. Die Zeilen des Schlagzeugs und der Perkussion haben ihr Symbol, lassen sich zum Umsortieren ziehen und haben die Schaltflächen M und S.
- Die Akkorde werden jetzt auf 2 Ebenen gelesen, allgemein und erweitert, aus dem Audio und aus den Noten der getrennten Stimmen. Ein Regler im Akkordblatt, in der Notenansicht und im Multitrack wählt, welche du siehst, und Akkorde mit mehreren hinzugefügten Tönen werden wie Am(add9,11) geschrieben.
- Exportiere eine Partitur der Stimmen deiner Wahl oder die Stimme jedes Viewers für jedes Instrument. Sie wird aus den Noten in einem einzigen Takt und in der Tonart des Werks neu gesetzt, in der üblichen Orchesterreihenfolge und mit Perkussionssystemen; jedes System trägt den Namen aus der Spurenliste, und sie läuft im Takt mit der Aufnahme, sauberer und in Stimmen.
- Die Hauptstimme kann aus dem Liedtext gesungen werden: eine synthetische Stimme (CHiAKi, wird auf Wunsch installiert) singt den Text über die Noten der Hauptstimme, und „Gesungen von der synthetischen Stimme“ ist eine Quelle, die du für diese Spur anhören kannst.
- Die Instrumentenklänge lassen sich im Fenster beim ersten Start und in den Einstellungen wählen; die gewählten Pakete werden nach den Engines geladen und zählen bei der Speicherplatzprüfung, und „Ohne Klänge installieren“ überspringt sie.
- Audiotreiber, Ausgabe und Puffer werden in den Einstellungen gewählt und sofort angewendet, und jeder Klang der App läuft über die gewählte Ausgabe.
- Die Leisten der Viewer haben 6 Zonen, mit dem, was gerade spielt, in der Kopfzeile, minimale Layouts und eine zweizeilige Leiste, und die Leiste des Multitracks hat dieselben Zonen. Ein Schalter für kommende Noten und Vorzeichen zeigen, was kommt, bevor es erklingt.
- Das Quellenmenü hat einen Pfeil, der es kennzeichnet, und die gesungene Spur zählt zu dem, was spielt.
- Das Importfenster nennt den Durchgang des Mega und zeigt nur die gefundenen Instrumente, und das Download-Fenster der Engines nennt die Datei, die gerade geladen wird.

### Geändert

- Das Videofenster startet ausgeblendet; die Video-Schaltfläche oben rechts zeigt es.
- Die Noten erscheinen als ein einziger Schritt, der sich Spur für Spur füllt, und die Schrittliste des Importfensters hat die Höhe, die ihre Zeilen wirklich brauchen, und scrollt deshalb nicht mehr ohne Grund.
- Der Spuren-Bereich sagt, was jede Spur spielt, mit denselben Worten wie die Kopfzeile des Viewers, und die MIDI-Klänge sind in der Sprache der Oberfläche benannt.
- Die Namen gemischter und nicht erkannter Perkussionsspuren sind übersetzt, und der zweite Name eines Perkussionspaars wird in anderen Sprachen als Englisch und Deutsch nur am Anfang großgeschrieben.
- Hinweise sehen aus wie der Rest der App, und ein erneut angebotener Hinweis ersetzt den bereits angezeigten.
- Eine Spur auf MIDI umzuschalten geht sofort, weil die Stimmen des Werks vorab geladen werden, und die Spuren werden vor dem Klang dekodiert, damit die Wiedergabe weniger stockt.
- Die Stimmentrennung und die des Mega laufen nacheinander, und ein laufender Mega wird breiter, wenn ein anderer KI-Schritt endet, was den Import eines großen Werks beschleunigt.
- Den Liedtext in Zeilen zu teilen und zu prüfen, wo eine Stimme vorkommt, geht schneller, und die Noten werden ohne eine Speichereinstellung transkribiert, die manche Computer ausbremste.
- Wenn sich zwei getrennte Köpfe überlappen, nutzt die Wahl zwischen ihnen den Befund des Instrumentenklassifikators.
- Die Akkorde kommen weiterhin allein aus dem Audio, wenn die Noten der Stimmen fehlschlagen.

### Behoben

- Die feine Trennung des Schlagzeugs ist nach dem benannt, was das Schlagzeug ist („Feine Trennung: Perkussion“ oder „Feine Trennung: Schlagzeug“), im Importfenster, im Aufgaben-Bereich, im Abschnitt Schritte und im Dialog Neu verarbeiten, und ihre Zeile listet nach dem Ende auf, was sie gefunden hat, statt der Teile des Sets, die sie hätte finden können.
- Takte behalten im ganzen Stück dieselbe Zahl an Schlägen: Der Beat wird mit einem Taktzeiger-Modell dekodiert, statt jeden Spitzenwert des Trackers zu nehmen, sodass synkopierte Akzente und Offbeats nicht mehr als Schläge zählen und die Takte eines 4/4-Stücks nicht mehr zwischen 1 und 7 Schlägen wechseln. Früher erstellte Werke zeigen den Beat als veraltet an; Neu verarbeiten erkennt ihn erneut und erstellt die Akkorde neu.
- Das Akkordblatt schreibt seine Takte auf dieselben Takte wie das Lineal und das Metronom (es nutzte feste 2-s-Takte ohne Partitur), und ein Akkordwechsel wenige Millisekunden neben einem Taktstrich gehört in den Takt, der dort beginnt.
- Eine Perkussionsspur spielt ihr eigenes Schlagzeug-MIDI, Solo funktioniert bei jeder Spurart in Original und in MIDI, und das Aufheben des Solos stellt den Mix wieder her.
- Eine Aufnahme spielt weiter, bis das MIDI, das sie ersetzt, bereit ist, und eine Live-Spur spielt ihr MIDI nur einmal, wenn ein Render davon auf der Platte liegt.
- Perkussionsschläge landen auf ihren Einsätzen, und die Einsätze leisen Rauschens werden nicht mehr für Schläge gehalten.
- Werke mit älteren Dateien zeigen einen einzigen Hinweis zum Neuverarbeiten statt mehrerer.
- Ein Partitur-Entwurf, der vor den Takten mit einem einzigen Metrum geschrieben wurde, wird als veraltet markiert, und eine bei der Stimmenwahl weggelassene Stimme lässt ihre Gruppe nicht mehr zurück.
- Set und Teile sind in der Partitur des Schlagzeugs deaktiviert, mit sichtbarem Grund.
- Die Ringe, die die Noten in den Viewern markieren, beginnen innerhalb ihrer Bahn und schließen sich um die Note.
- Eine Zeile des Spuren-Bereichs genau an der Kante seiner Breite springt nicht mehr hin und her.
- Die Leisten der Viewer passen sich nicht mehr ständig neu an.
- Ein Klangpaket, das mehrere Stimmen gleichzeitig brauchen, wird ganz und ohne Fehler vorbereitet.
- Die Akkorde werden danach gewichtet, wie viel von jeder Stimme der Mix hören lässt, und jedes Akkord-Frame wird in seiner Mitte datiert.
