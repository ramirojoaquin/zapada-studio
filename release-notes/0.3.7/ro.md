### Adăugat

- Redenumește orice piste din panoul Piste sau din multipistă (dublu clic pe nume, sau Redenumește în meniul ei), cu sugestii din toate instrumentele catalogului în limba interfeței pe măsură ce scrii. Alegerea unui instrument dă pistei pictograma, sunetul și vizualizatorul lui; un nou tip de instrument oferă refacerea notelor. „Restabilește numele original” îl returnează.
- Percuția este împărțită în instrumentele ei (toba mare, toba mică, conga, shakere și altele), fiecare o pistă proprie cu notele ei. Percuția latină, de mână și orchestrală sună cu sunetul instrumentului potrivit și cu o lovitură diferită pentru fiecare notă, iar transcrierea deosebește loviturile unei conga și cărui instrument îi aparține fiecare lovitură dintr-o familie mixtă.
- Bateria și percuția au un desen în Partitură, fiecare portativ purtând numele instrumentului său, iar Partitura apare și în videoclipul exportat. Rândurile bateriei și ale percuției au pictograma lor, pot fi trase pentru a fi reordonate și au butoane M și S.
- Acordurile se citesc acum pe 2 niveluri, general și extins, din audio și din notele părților separate. Un control din fișa de acorduri, din vizualizarea Note și din multipistă alege ce nivel vezi, iar acordurile cu mai multe note adăugate se scriu ca Am(add9,11).
- Exportă o partitură a părților alese de tine, sau partea oricărui vizualizator pentru orice instrument. Este gravată din nou din note într-o singură măsură și în tonalitatea lucrării, în ordinea orchestrală obișnuită și cu portative de percuție; fiecare portativ poartă numele din lista de piste, și sună în timp cu înregistrarea, mai curat și pe voci.
- Vocea principală poate fi cântată din versuri: o voce sintetică (CHiAKi, instalată când o ceri) cântă versurile peste notele vocii principale, iar „Cântată de vocea sintetică” este o sursă pe care o poți asculta pentru acea pistă.
- Sunetele instrumentelor se aleg în fereastra primei porniri și în Setări; pachetele alese se descarcă după motoare și intră în verificarea discului, iar „Instalează fără sunete” le omite.
- Driverul audio, ieșirea și bufferul se aleg în Setări și se aplică pe loc, iar toate sunetele aplicației ies pe ieșirea aleasă.
- Barele vizualizatoarelor au 6 zone, cu ce sună afișat în antet, aspecte minime și o bară pe două rânduri, iar bara multipistei are aceleași zone. Un comutator pentru notele care urmează și semnale de anticipare arată ce vine înainte să sune.
- Meniul sursei are o săgeată care îl marchează, iar pista cântată contează în ce sună.
- Fereastra de import numește trecerea Mega și arată doar instrumentele găsite, iar fereastra de descărcare a motoarelor numește fișierul pe care îl descarcă.

### Schimbat

- Panoul video pornește ascuns; butonul video, din dreapta sus, îl arată.
- Notele apar ca un singur pas care se umple pistă cu pistă, iar lista de pași a ferestrei de import are înălțimea pe care o ocupă într-adevăr rândurile ei, deci nu mai derulează fără rost.
- Panoul Piste spune ce cântă fiecare pistă, cu aceleași cuvinte ca antetul vizualizatorului, iar sunetele MIDI sunt numite în limba interfeței.
- Numele pistelor de percuție mixtă și neidentificată sunt traduse, iar al doilea nume al unei perechi de percuție se scrie cu inițială majusculă doar la primul cuvânt în alte limbi decât engleza și germana.
- Notificările arată ca restul aplicației, iar o notificare oferită din nou o înlocuiește pe cea deja afișată.
- Trecerea unei piste pe MIDI este instantanee pentru că vocile lucrării sunt încărcate dinainte, iar pistele sunt decodate înaintea sunetului pentru ca redarea să se sacadeze mai puțin.
- Separarea vocilor și cea a Mega rulează una după alta, iar un Mega în curs se lărgește când se termină alt pas de IA, ceea ce face importul unei lucrări mari mai rapid.
- Împărțirea versurilor în rânduri și verificarea locului unde e prezentă o parte sunt mai rapide, iar notele sunt transcrise fără o setare de memorie care încetinea unele computere.
- Când două capete separate se suprapun, alegerea dintre ele folosește dovada clasificatorului de instrumente.
- Acordurile ies în continuare doar din audio când notele părților eșuează.

### Remediat

- Separarea fină a bateriei poartă numele a ceea ce este bateria („Separare fină: percuție” sau „Separare fină: baterie”) în fereastra de import, în panoul Sarcini, în secțiunea Pași și în dialogul Reprocesează, iar rândul ei listează ce a găsit după ce se termină, în loc de piesele setului pe care ar fi putut să le găsească.
- Măsurile păstrează același număr de timpi de-a lungul unei piese: bătaia este decodată cu un model de indicator de măsură, în loc să ia fiecare vârf al trackerului, așa că accentele sincopate și contratimpii nu mai contează ca bătăi, iar măsurile unei piese în 4/4 nu mai alternează între 1 și 7 timpi. Lucrările făcute înainte arată bătaia ca depășită; Reprocesează o detectează din nou și refac acordurile.
- Fișa de acorduri își scrie măsurile pe aceleași măsuri ca rigla și metronomul (folosea măsuri fixe de 2 s fără partitură), iar o schimbare de acord la câteva milisecunde de o bară de măsură trece în măsura care începe acolo.
- O pistă de percuție cântă propriul MIDI de baterie, solo funcționează pe orice fel de pistă în Original și în MIDI, iar scoaterea solo-ului restabilește mixul.
- O înregistrare continuă să sune până când MIDI-ul care o înlocuiește este gata, iar o pistă live își cântă MIDI-ul o singură dată când există un render al ei pe disc.
- Loviturile de percuție cad pe atacurile lor, iar începuturile de zgomot slab nu mai sunt luate drept lovituri.
- Lucrările cu fișiere mai vechi arată o singură notificare Reprocesează în loc de mai multe.
- O schiță de partitură scrisă înainte de măsurile într-un singur metru este marcată ca depășită, iar o parte lăsată deoparte la alegerea părților nu-și mai lasă grupul în urmă.
- Set și Piese sunt dezactivate în Partitura bateriei, cu motivul afișat.
- Inelele care marchează notele în vizualizatoare încep în interiorul culoarului lor și se închid pe notă.
- Un rând al panoului Piste exact la marginea lățimii lui nu mai oscilează dintr-o parte în alta.
- Barele vizualizatoarelor nu se mai reajustează tot timpul.
- Un pachet de sunete de care au nevoie mai multe părți deodată este pregătit întreg, fără erori.
- Acordurile sunt ponderate după cât din fiecare parte aude mixul, iar fiecare cadru de acord este datat în centrul lui.
