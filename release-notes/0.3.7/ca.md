### Afegit

- Canvia el nom de qualsevol pista des del tauler Pistes o des del multipista (doble clic al nom, o Canvia el nom al seu menú), amb suggeriments de tots els instruments del catàleg en l'idioma de la interfície mentre escrius. En triar un instrument, la pista pren la seva icona, el seu so i el seu visualitzador; un nou tipus d'instrument ofereix refer-ne les notes. "Restaura el nom original" el torna.
- La percussió es divideix en els seus instruments (bombo, caixa, congues, shakers i més), cadascun una pista pròpia amb les seves notes. La percussió llatina, de mà i orquestral sona amb el so de l'instrument correcte i un cop diferent per a cada nota, i la transcripció distingeix els cops d'una conga i a quin instrument correspon cada cop d'una família barrejada.
- La bateria i la percussió tenen un dibuix de Partitura, amb cada pentagrama amb el nom del seu instrument, i la Partitura també es veu al vídeo exportat. Les files de la bateria i de la percussió tenen la seva icona, es poden arrossegar per reordenar-les i tenen botons M i S.
- Els acords ara es llegeixen en 2 nivells, general i ampliat, a partir de l'àudio i de les notes de les parts separades. Un control al full d'acords, a la vista Notes i al multipista tria quin veus, i els acords amb diverses notes afegides s'escriuen com Am(add9,11).
- Exporta una partitura de les parts que triïs, o la part de qualsevol visualitzador per a qualsevol instrument. Es torna a gravar a partir de les notes en un sol compàs i en la tonalitat de l'obra, en l'ordre orquestral habitual i amb pentagrames de percussió; cada pentagrama porta el nom de la llista de pistes, i sona sincronitzada amb l'enregistrament, més neta i a veus.
- La veu principal es pot cantar a partir de la lletra: una veu sintètica (CHiAKi, que s'instal·la quan la demanes) canta la lletra sobre les notes de la veu principal, i "Cantada per la veu sintètica" és una font que pots escoltar per a aquesta pista.
- Els sons dels instruments es trien a la finestra del primer inici i a Configuració; els paquets triats es baixen després dels motors i compten a la comprovació del disc, i "Instal·la sense sons" els omet.
- El controlador d'àudio, la sortida i el buffer es trien a Configuració i s'apliquen en directe, i tots els sons de l'aplicació sonen per la sortida triada.
- Les barres dels visualitzadors tenen 6 zones, amb el que sona mostrat a la capçalera, dissenys mínims i una barra de dues files, i la barra del multipista té les mateixes zones. Un interruptor de notes que vénen i senyals d'anticipació mostren el que s'acosta abans que soni.
- El menú de font té una fletxa que el marca, i la pista cantada compta en el que sona.
- La finestra d'importació anomena la passada del Mega i només mostra els instruments que ha trobat, i la finestra de descàrrega dels motors anomena el fitxer que està baixant.

### Canviat

- El tauler de vídeo comença amagat; el botó de vídeo, a dalt a la dreta, el mostra.
- Les notes es mostren com un sol pas que s'omple pista a pista, i la llista de passos de la finestra d'importació té l'alçada que les seves files ocupen de debò, de manera que ja no es desplaça sense necessitat.
- El tauler Pistes diu què toca cada pista, amb les mateixes paraules que la capçalera del visualitzador, i els sons MIDI s'anomenen en l'idioma de la interfície.
- Els noms de les pistes de percussió barrejada i no identificada estan traduïts, i el segon nom d'un parell de percussió s'escriu amb majúscula inicial només a la primera paraula en els idiomes que no són l'anglès ni l'alemany.
- Els avisos tenen el mateix aspecte que la resta de l'aplicació, i un avís que s'ofereix de nou substitueix el que ja es mostrava.
- Passar una pista a MIDI és instantani perquè les veus de l'obra es carreguen per avançat, i les pistes es descodifiquen abans del so perquè la reproducció s'interrompi menys.
- La separació de veus i la del Mega s'executen l'una després de l'altra, i un Mega en marxa s'eixampla quan acaba un altre pas d'IA, cosa que accelera la importació d'una obra gran.
- Dividir la lletra en línies i comprovar on és present una part són més ràpids, i les notes es transcriuen sense un ajust de memòria que alentia alguns ordinadors.
- Quan dues capçaleres separades se superposen, l'elecció entre elles fa servir l'evidència del classificador d'instruments.
- Els acords segueixen sortint només de l'àudio quan fallen les notes de les parts.

### Corregit

- La separació fina de la bateria porta el nom del que és la bateria ("Separació fina: percussió" o "Separació fina: bateria") a la finestra d'importació, al tauler Tasques, a la secció Passos i al diàleg Reprocessa, i la seva fila enumera el que ha trobat quan acaba, en lloc de les peces del kit que hauria pogut trobar.
- Els compassos mantenen el mateix nombre de temps al llarg d'una cançó: el pols es descodifica amb un model de punter de compàs en lloc de prendre cada pic del seguidor, de manera que els accents sincopats i els contratemps ja no compten com a pulsacions i els compassos d'una cançó en 4/4 ja no alternen entre 1 i 7 temps. Les obres fetes abans mostren el pols com a desactualitzat; Reprocessa el detecta de nou i refà els acords.
- El full d'acords escriu els seus compassos als mateixos compassos que la regla i el metrònom (feia servir compassos fixos de 2 s sense partitura), i un canvi d'acord a uns quants mil·lisegons d'una barra de compàs passa al compàs que comença allà.
- Una pista de percussió toca el seu propi MIDI de bateria, el solo funciona en tot tipus de pista en Original i en MIDI, i treure el solo restaura la mescla.
- Un enregistrament continua sonant fins que el MIDI que el substitueix és a punt, i una pista en directe toca el seu MIDI només una vegada quan n'hi ha un render al disc.
- Els cops de percussió cauen sobre els seus atacs, i els inicis de soroll fluix ja no es prenen per cops.
- Les obres amb fitxers antics mostren un sol avís de Reprocessa en lloc de diversos.
- Un esborrany de partitura escrit abans dels compassos d'un sol metre es marca com a desactualitzat, i una part deixada fora en triar les parts ja no deixa enrere el seu grup.
- Bateria i Peces estan desactivats a la Partitura de la bateria, amb el motiu a la vista.
- Els anells que marquen les notes als visualitzadors comencen dins del seu carril i es tanquen sobre la nota.
- Una fila del tauler Pistes just a la vora de la seva amplada ja no oscil·la d'un costat a l'altre.
- Les barres dels visualitzadors ja no es reajusten tot el temps.
- Un paquet de sons que diverses parts necessiten alhora es prepara sencer, sense errors.
- Els acords es ponderen segons quant de cada part sona a la mescla, i cada quadre d'acord es data al seu centre.
