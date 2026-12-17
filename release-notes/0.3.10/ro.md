### Adăugat

- Glissandourile și alunecările sunt detectate în partidele instrumentelor care pot aluneca (coarde cu arcuș, voce, tromboane, clarinete, saxofoane, bas fără taste, muzicuță): se salvează cu notele, sună ca pitch bend cu sunetele instrumentelor și în MIDI-ul exportat și sunt desenate ca adevărata curbă a înălțimii în role, ca un deget care alunecă pe corzi și ca o linie de glissando în partitură.
- Coloana cu antetele pistelor din multipistă poate fi redimensionată trăgând de mânerul ei (dublu clic o resetează) și își reține lățimea.

### Schimbat

- O pistă pe care modelul nu o aude nici ca instrumentul ei, nici ca familia lui (un bandoneon printre clape) nu mai este numită în tăcere după familie: întreabă "Acordeon sau bandoneon?" sau, pentru orice alt instrument, care dintre cele mai apropiate este. Cele 6 piste ale primei separări sunt judecate acum și de clasificatorul de instrumente, iar un bas auzit ca contrabas este transcris ca atare, dacă nu alegi alt instrument. Când clasificatorul aude alt instrument decât spune numele unei piste din prima trecere (o pistă de pian care este un bandoneon), panoul Piste întreabă ce instrument este, iar răspunsul dă numele pistei și stabilește cum este transcrisă și afișată. Reprocesează adaugă denumirea la lucrările mai vechi.
- Fiecare partidă este acum transcrisă cu toate motoarele potrivite instrumentului ei și se păstrează cel ale cărui note se potrivesc cel mai bine cu sunetul propriu al pistei: o vioară ale cărei note YourMT3 acopereau jumătate din melodie primește acum motorul care o acoperă. Meniul Motor arată mai întâi alegerea automată ("Automat: Basic Pitch") cu scorul fiecărui motor în sugestie; un motor ales după nume rămâne când partida este transcrisă din nou. O sensibilitate mai mare coboară acum și pragurile proprii ale motoarelor (Basic Pitch și SwiftF0), deci găsește cu adevărat mai multe note.
- O pistă de pian auzită sau indicată ca alt instrument (un bandoneon) este transcrisă cu motoarele acelui instrument în loc de modelul de pian.
- Vocea cântată sintetică s-a mutat din dialogul de import în meniul Schimbă sunetul al pistei de voce, unde se alege după ce lucrarea este procesată.

### Remediat

- O notă lungă pe care transcrierea o tăia în mai multe note egale (frecvent cu Basic Pitch la vioară și bandoneon) iese acum ca o singură notă când sunetul pistei nu arată un atac nou la tăietură; notele repetate adevărate (o nouă tragere de arcuș, o notă reatacată) rămân separate, iar toate vizualizările lasă un mic spațiu între 2 note repetate de aceeași înălțime ca să nu pară niciodată una.
- Un pas care eșuează pentru că discul este plin sau peste cotă o spune acum și indică folderul, și poate fi reîncercat după eliberarea spațiului, în loc să se termine cu o eroare neașteptată.
- Pașii nu mai eșuează când folderul temporar al sistemului este plin sau peste cotă: folosesc un folder temporar propriu pe disc, șters la sfârșitul pasului.
- O notă care urmează apare doar ca inelul ei de închidere pe toate desenele instrumentelor și doar în fereastra ei de anticipare: corzile nu mai desenează notele următoare ca puncte fixe cu degetul, iar panourile pentru suflători, bandoneon și acordeon nu mai arată în avans pasul următor, nici măcar cu Fără anunț. Panourile pentru suflători primesc inele pe clape, valve, culisă și găurile muzicuței.
- Numele pistelor din antetele multipistei nu mai sunt tăiate cât timp rândul are loc (un culoar compact strângea numele la câteva litere), iar un nume care nu încape apare întreg în sugestie.
