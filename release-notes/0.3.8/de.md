### Hinzugefügt

- Die Update-Meldung zeigt ihre Hinweise in der Sprache der Oberfläche.
- Den Klang ändern bietet jedes Instrument an: Eine Spur mit Tonhöhe kann jedes Instrument mit Tonhöhe übernehmen, nach Familien gruppiert, während Schlagzeug ohne Tonhöhe nur Drum-Sets anbietet.
- Als Nächstes hat ein einziges Bedienelement in der Leiste des Viewers, Keine Ankündigung, Einblenden oder Ring, mit einem einstellbaren Fenster von 0,25 bis 2 s (standardmäßig 0,5 s), das festlegt, wie lange vor einer Note ihr Hinweis erscheint.

### Geändert

- Das Update der KI-Engine sagt bei jedem Schritt, was es gerade tut, mit einem laufenden Schrittbalken, dem tatsächlichen Fortschritt, der verstrichenen Zeit und einer Zeile in einfachen Worten für jede Phase.
- Die Hinweise von Als Nächstes sind scharfe, kurze Ringe, die sich nur um den nächsten Schlag schließen, und sie erscheinen nur auf den Zeichnungen der Instrumente (Tastatur, Schlagzeug, Saiten und Bläser); die Ansichten Roll und fallende Noten ändern sich nicht mehr mit ihnen.
- Die beiden Spektrogramm-Schritte heißen "gesamter Mix" und "getrennte Spuren", und der zweite zählt die fertigen Spuren.

### Behoben

- Jede endgültige Spur erhält ihr Spektrogramm nach den feinen Trennungen und nach einer manuellen Teilung, und der Schritt gilt bis dahin als unfertig.
- "auf der CPU (langsamer)" erscheint nur noch, wenn ein Schritt, der für die Grafikkarte gedacht ist, auf dem Prozessor läuft; Schritte, die absichtlich auf dem Prozessor laufen, sagen nur "auf der CPU".
- Das Umschalten von Als Nächstes oder das Drücken von S oder M im Schlagzeug-Viewer hängt nicht mehr, und der Viewer springt nicht mehr.
- Die Prüfung der Engine beendet die Prozesse, die sie gestartet hat, wenn die Zeit abläuft, und eine Grafikkarte, die die Prüfung nicht besteht, wird angekündigt, bevor das Update auf den Prozessor ausweicht.
