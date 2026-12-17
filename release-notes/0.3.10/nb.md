### Lagt til

- Glissandoer og glid registreres i stemmene til instrumenter som kan gli (strykere, stemme, tromboner, klarinetter, saksofoner, båndløs bass, munnspill): de lagres sammen med notene, høres som pitch bend med instrumentlydene og i den eksporterte MIDI-en, og tegnes som den faktiske tonehøydekurven i rullene, som en glidende finger på strengene og som en glissandolinje i notene.
- Kolonnen med sporoverskriftene i flerspor kan endres i bredde ved å dra i håndtaket (dobbeltklikk nullstiller) og husker bredden sin.

### Endret

- Et spor som modellen verken hører som sitt eget instrument eller som sin familie (en bandoneon blant tangentinstrumentene) får ikke lenger stilltiende navnet til familien: det spør "Trekkspill eller bandoneon?" eller, for andre instrumenter, hvilket av de nærmeste det er. De 6 sporene fra den første separeringen vurderes nå også av instrumentklassifisereren, og en bass som høres som kontrabass, transkriberes som det med mindre du velger et annet instrument. Når klassifisereren hører et annet instrument enn det navnet på et spor fra første runde sier (et pianospor som er en bandoneon), spør Spor-panelet hvilket instrument det er, og svaret gir sporet navn og avgjør hvordan det transkriberes og vises. Behandle på nytt legger navngivingen til eldre verk.
- Hver stemme transkriberes nå med alle motorene som passer instrumentet, og den hvis noter passer best med sporets egen lyd beholdes: en fiolin der YourMT3-notene dekket halve melodien, får nå motoren som dekker den. Motor-menyen viser det automatiske valget først ("Automatisk: Basic Pitch") med poengsummen til hver motor i verktøytipset; en motor du velger ved navn blir stående når stemmen transkriberes på nytt. En høyere følsomhet senker nå også motorenes egne terskler (Basic Pitch og SwiftF0), så den virkelig finner flere noter.
- Et pianospor som er hørt eller oppgitt som et annet instrument (en bandoneon), transkriberes med motorene til det instrumentet i stedet for pianomodellen.
- Den syntetiske sangstemmen er flyttet fra importdialogen til menyen Endre lyd på stemmesporet, der den velges når verket er behandlet.

### Rettet

- En lang tone som transkripsjonen delte i flere like toner (vanlig med Basic Pitch på fiolin og bandoneon), kommer nå ut som én tone når sporets lyd ikke viser noe nytt anslag ved snittet; ekte gjentatte toner (et nytt bueslag, en gjenanslått tone) blir stående atskilt, og alle visningene lar det være et lite mellomrom mellom 2 gjentatte toner med samme tonehøyde, slik at de aldri ser ut som én.
- Et trinn som feiler fordi disken er full eller over kvoten, sier nå det og i hvilken mappe, og kan prøves på nytt etter at du har frigjort plass, i stedet for å ende med en uventet feil.
- Trinn feiler ikke lenger når systemets midlertidige mappe er full eller over kvoten: de bruker sin egen midlertidige mappe på disken, som fjernes når trinnet er ferdig.
- En kommende tone vises bare som sin avsluttende ring på alle instrumenttegninger, og bare innenfor varselvinduet sitt: strengene tegner ikke lenger de neste notene som faste prikker med fingersetting, og panelene for blåsere, bandoneon og trekkspill forhåndsviser ikke lenger neste trinn, heller ikke med Ingen varsel. Blåserpanelene får ringer på klaffer, ventiler, trekk og munnspillhull.
- Sporenavn i flerspor-overskriftene kuttes ikke lenger så lenge raden har plass (en kompakt bane klemte navnet ned til noen få bokstaver), og et navn som ikke får plass, vises i sin helhet i verktøytipset.
