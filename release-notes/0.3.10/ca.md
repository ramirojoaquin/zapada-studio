### Afegit

- Els glissandos i lliscaments es detecten a les parts dels instruments que poden lliscar (cordes fregades, veu, trombons, clarinets, saxòfons, baix sense trasts, harmònica): es desen amb les notes, sonen com a pitch bend amb els sons dels instruments i al MIDI exportat, i es dibuixen com la corba real de l'altura als rotlles, com un dit que llisca per les cordes i com una línia de glissando a la partitura.
- La columna de capçaleres de pista del multipista es pot redimensionar arrossegant-ne la nansa (doble clic per restablir-la) i en recorda l'amplada.

### Canviat

- Una pista que el model no sent ni com el seu instrument ni com la seva família (un bandoneó entre els teclats) ja no es posa en silenci el nom de la família: pregunta "Acordió o bandoneó?" o, per a qualsevol altre instrument, quin dels més propers és. Les 6 pistes de la primera separació també les jutja el classificador d'instruments, i un baix sentit com a contrabaix es transcriu com a tal tret que triïs un altre instrument. Quan el classificador sent un instrument diferent del que diu el nom d'una pista de la primera passada (una pista de piano que és un bandoneó), el tauler Pistes pregunta de quin instrument es tracta, i la resposta dona nom a la pista i defineix com es transcriu i es mostra. Reprocessa afegeix el nom a les obres anteriors.
- Cada part es transcriu ara amb tots els motors que convenen al seu instrument, i es queda amb el que té les notes que millor coincideixen amb l'àudio propi de la pista: un violí les notes del qual amb YourMT3 cobrien la meitat de la melodia ara rep el motor que la cobreix. El menú Motor mostra primer l'elecció automàtica ("Automàtic: Basic Pitch") amb la puntuació de cada motor al seu suggeriment; un motor triat pel nom es manté quan la part es torna a transcriure. Una sensibilitat més alta ara també baixa els llindars dels propis motors (Basic Pitch i SwiftF0), de manera que realment troba més notes.
- Una pista de piano sentida o contestada com un altre instrument (un bandoneó) es transcriu amb els motors d'aquest instrument en lloc del model de piano.
- La veu cantada sintètica ha passat del diàleg d'importació al menú Canvia el so de la pista de veu, on es tria un cop processada l'obra.

### Corregit

- Una nota llarga que la transcripció tallava en diverses notes iguals (habitual amb Basic Pitch al violí i al bandoneó) ara surt com una sola nota quan l'àudio de la pista no mostra cap atac nou al tall; les notes repetides reals (un nou cop d'arc, una nota amb la llengua) queden separades, i tots els visors deixen un petit espai entre 2 notes repetides de la mateixa altura perquè mai semblin una sola.
- Un pas que falla perquè el disc és ple o ha superat la quota ara ho diu i en quina carpeta, i es pot tornar a provar després d'alliberar espai, en comptes d'acabar amb un error inesperat.
- Els passos ja no fallen quan la carpeta temporal del sistema és plena o ha superat la quota: fan servir una carpeta temporal pròpia al disc, que s'esborra quan el pas acaba.
- Una nota que ve només es mostra com el seu anell de tancament a tots els dibuixos d'instruments, i només dins la seva finestra d'anticipació: les cordes ja no dibuixen les notes següents com a punts fixos amb el dit, i els taulers de vents, bandoneó i acordió ja no previsualitzen el pas següent, ni tan sols amb Sense avís. Els taulers de vents reben anells a les claus, vàlvules, vara i forats de l'harmònica.
- Els noms de pista a les capçaleres del multipista ja no es tallen mentre la fila té lloc (un carril compacte reduïa el nom a unes poques lletres), i un nom que no hi cap es veu sencer al suggeriment.
