### Aggiunto

- Rinomina qualsiasi traccia dal pannello Tracce o dal multitraccia (doppio clic sul nome, o Rinomina nel suo menu), con suggerimenti di tutti gli strumenti del catalogo nella lingua dell'interfaccia mentre scrivi. Scegliendo uno strumento la traccia prende la sua icona, il suo suono e il suo visualizzatore; un nuovo tipo di strumento propone di rifare le note. "Ripristina il nome originale" lo restituisce.
- La percussione viene divisa nei suoi strumenti (grancassa, rullante, congas, shaker e altri), ciascuno una traccia a sé con le proprie note. La percussione latina, a mano e orchestrale suona con il suono dello strumento giusto e un colpo diverso per ogni nota, e la trascrizione distingue i colpi di una conga e a quale strumento appartiene ogni colpo di una famiglia mista.
- La batteria e la percussione hanno un disegno in Partitura, con ogni pentagramma intitolato al suo strumento, e la Partitura compare anche nel video esportato. Le righe della batteria e della percussione hanno la loro icona, si possono trascinare per riordinarle e hanno i pulsanti M e S.
- Gli accordi ora si leggono su 2 livelli, generale ed esteso, dall'audio e dalle note delle parti separate. Un controllo nella scheda degli accordi, nella vista Note e nel multitraccia sceglie quale vedere, e gli accordi con più note aggiunte si scrivono come Am(add9,11).
- Esporta una partitura delle parti che scegli, o la parte di qualsiasi visualizzatore per qualsiasi strumento. Viene incisa di nuovo dalle note in un solo metro e nella tonalità dell'opera, nel solito ordine orchestrale e con pentagrammi di percussione; ogni pentagramma porta il nome della lista delle tracce, e suona a tempo con la registrazione, più pulita e a voci.
- La voce solista può essere cantata a partire dal testo: una voce sintetica (CHiAKi, installata quando la chiedi) canta il testo sulle note della voce solista, e "Cantata dalla voce sintetica" è una fonte che puoi ascoltare per quella traccia.
- I suoni degli strumenti si scelgono nella finestra del primo avvio e in Impostazioni; i pacchetti scelti si scaricano dopo i motori e contano nel controllo del disco, e "Installa senza suoni" li salta.
- Il driver audio, l'uscita e il buffer si scelgono in Impostazioni e si applicano dal vivo, e tutti i suoni dell'app escono dall'uscita scelta.
- Le barre dei visualizzatori hanno 6 zone, con ciò che suona mostrato nell'intestazione, layout minimi e una barra su due righe, e la barra del multitraccia ha le stesse zone. Un interruttore delle note in arrivo e dei segnali di anticipo mostrano ciò che sta per arrivare prima che suoni.
- Il menu della fonte ha una freccia che lo segnala, e la traccia cantata conta in ciò che suona.
- La finestra di importazione nomina il passaggio del Mega e mostra solo gli strumenti trovati, e la finestra di download dei motori nomina il file che sta scaricando.

### Cambiato

- Il pannello video parte nascosto; il pulsante video, in alto a destra, lo mostra.
- Le note compaiono come un unico passaggio che si riempie traccia per traccia, e la lista dei passaggi della finestra di importazione ha l'altezza che le sue righe occupano davvero, così non scorre più senza motivo.
- Il pannello Tracce dice cosa suona ogni traccia, con le stesse parole dell'intestazione del visualizzatore, e i suoni MIDI hanno il nome nella lingua dell'interfaccia.
- I nomi delle tracce di percussione mista e non identificata sono tradotti, e il secondo nome di una coppia di percussioni si scrive con l'iniziale maiuscola solo sulla prima parola nelle lingue diverse da inglese e tedesco.
- Gli avvisi hanno lo stesso aspetto del resto dell'app, e un avviso riproposto sostituisce quello già mostrato.
- Passare una traccia a MIDI è istantaneo perché le voci dell'opera vengono caricate in anticipo, e le tracce vengono decodificate prima del suono così la riproduzione si interrompe meno.
- La separazione delle voci e quella del Mega vanno una dopo l'altra, e un Mega in corso si allarga quando termina un altro passaggio di IA, cosa che rende più veloce l'importazione di un'opera grande.
- Dividere il testo in righe e controllare dove è presente una parte sono più veloci, e le note si trascrivono senza un'impostazione di memoria che rallentava alcuni computer.
- Quando due teste separate si sovrappongono, la scelta tra le due usa l'evidenza del classificatore di strumenti.
- Gli accordi escono ancora dal solo audio quando le note delle parti falliscono.

### Corretto

- La separazione fine della batteria prende il nome di ciò che la batteria è ("Separazione fine: percussioni" o "Separazione fine: batteria") nella finestra di importazione, nel pannello Lavori, nella sezione Passaggi e nella finestra Rielabora, e la sua riga elenca ciò che ha trovato a fine lavoro invece dei pezzi del kit che avrebbe potuto trovare.
- Le battute mantengono lo stesso numero di movimenti per tutto il brano: il battito viene decodificato con un modello a puntatore di battuta invece di prendere ogni picco del tracker, così gli accenti sincopati e i controtempi non contano più come battiti e le battute di un brano in 4/4 non alternano più tra 1 e 7 movimenti. Le opere fatte prima mostrano il battito come non aggiornato; Rielabora lo rileva di nuovo e rifà gli accordi.
- La scheda degli accordi scrive le sue battute sulle stesse battute del righello e del metronomo (usava battute fisse di 2 s senza partitura), e un cambio di accordo a pochi millisecondi da una stanghetta passa nella battuta che comincia lì.
- Una traccia di percussione suona il proprio MIDI di batteria, il solo funziona su ogni tipo di traccia in Originale e in MIDI, e togliere il solo ripristina il mix.
- Una registrazione continua a suonare finché il MIDI che la sostituisce non è pronto, e una traccia dal vivo suona il suo MIDI una sola volta quando c'è un render su disco.
- I colpi di percussione cadono sui loro attacchi, e gli inizi di rumore leggero non vengono più presi per colpi.
- Le opere con file vecchi mostrano un solo avviso Rielabora invece di diversi.
- Una bozza di partitura scritta prima delle battute in un solo metro viene segnata come non aggiornata, e una parte esclusa nella scelta delle parti non lascia più indietro il suo gruppo.
- Kit e Pezzi sono disattivati nella Partitura della batteria, con il motivo mostrato.
- Gli anelli che segnano le note nei visualizzatori partono dentro la loro corsia e si chiudono sulla nota.
- Una riga del pannello Tracce al limite della sua larghezza non oscilla più avanti e indietro.
- Le barre dei visualizzatori non si riadattano più di continuo.
- Un pacchetto di suoni di cui più parti hanno bisogno insieme viene preparato intero, senza errori.
- Gli accordi sono pesati in base a quanto di ogni parte suona nel mix, e ogni fotogramma di accordo è datato al suo centro.
