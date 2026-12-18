### Aggiunto

- L'esportazione della partitura ora scrive anche MusicXML (compresso) e MIDI. Il MIDI è creato a partire dalla partitura esportata, quindi battute, tempo, indicazioni di tempo e strumenti coincidono, con una traccia per parte, con ritornelli, finali, D.C. e D.S. già suonati e l'intensità delle dinamiche. Porta anche ciò che il MIDI sa esprimere: glissandi come pitch bend (seguendo la curva reale dello scivolamento quando l'opera ce l'ha), testo, sigle degli accordi, staccato, accenti, dinamiche e legature suonati come interpretazione. Ogni formato nella finestra di esportazione, e la finestra Esporta MIDI, spiega in una riga a cosa serve e cosa un editor di partiture non recupera da un MIDI (non lo trasforma di nuovo in simboli).

### Corretto

- Sibelius ora apre il MusicXML esportato: prima lo rifiutava come "una versione più recente". L'esportazione ora usa MusicXML 3.0, anche da Esporta MusicXML nella scheda della libreria.
- La chitarra, il mandolino, il basso, il contrabbasso, il sintetizzatore e i legni, che restavano muti su Windows e macOS quando il percorso della cartella dei suoni conteneva uno spazio (per esempio "Zapada Studio" o un utente con uno spazio nel nome), ora suonano, e le tracce rimaste mute vengono rifatte da sole.
