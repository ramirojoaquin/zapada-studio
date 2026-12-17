### Tilføjet

- Glissandoer og glid registreres i stemmerne for instrumenter, der kan glide (strygere, stemme, tromboner, klarinetter, saxofoner, båndløs bas, mundharmonika): de gemmes sammen med noderne, lyder som pitch bend med instrumentlydene og i den eksporterede MIDI, og tegnes som den rigtige tonehøjdekurve i rullerne, som en glidende finger på strengene og som en glissandolinje i noderne.
- Kolonnen med sporenes overskrifter i multisporet kan ændres i bredden ved at trække i dens håndtag (dobbeltklik nulstiller) og husker sin bredde.

### Ændret

- Et spor, som modellen hverken hører som sit eget instrument eller som sin familie (en bandoneon blandt tangentinstrumenterne), får ikke længere stiltiende familiens navn: det spørger "Harmonika eller bandoneon?" eller, for ethvert andet instrument, hvilket af de nærmeste det er. De 6 spor fra den første adskillelse bedømmes nu også af instrumentklassifikatoren, og en bas, der høres som kontrabas, transskriberes som kontrabas, medmindre du vælger et andet instrument. Når klassifikatoren hører et andet instrument, end navnet på et spor fra første gennemløb siger (et klaverspor, der er en bandoneon), spørger panelet Spor, hvilket instrument det er, og svaret navngiver sporet og afgør, hvordan det transskriberes og vises. Behandl igen tilføjer navngivningen til ældre værker.
- Hver stemme transskriberes nu med alle de motorer, der passer til dens instrument, og den, hvis toner passer bedst til sporets eget lyd, bliver valgt: en violin, hvis YourMT3-toner dækkede halvdelen af melodien, får nu den motor, der dækker den. Menuen Motor viser først det automatiske valg ("Automatisk: Basic Pitch") med hver motors score i dens værktøjstip; en motor, du vælger ved navn, bliver, når stemmen transskriberes igen. En højere følsomhed sænker nu også motorernes egne tærskler (Basic Pitch og SwiftF0), så den virkelig finder flere toner.
- Et klaverspor, der er hørt eller angivet som et andet instrument (en bandoneon), transskriberes med dette instruments motorer i stedet for klavermodellen.
- Den syntetiske sangstemme er flyttet fra importdialogen til menuen Skift lyd på stemmesporet, hvor den vælges, når værket er behandlet.

### Rettet

- En lang tone, som transskriptionen skar i flere ens toner (almindeligt med Basic Pitch på violin og bandoneon), kommer nu ud som én tone, når sporets lyd ikke viser noget nyt anslag ved snittet; ægte gentagne toner (et nyt buestrøg, en genanslået tone) forbliver adskilt, og alle visninger lader et lille mellemrum være mellem 2 gentagne toner med samme tonehøjde, så de aldrig ligner én.
- Et trin, der fejler, fordi disken er fuld eller over sin kvote, siger nu det og i hvilken mappe, og kan prøves igen efter at have frigjort plads, i stedet for at ende med en uventet fejl.
- Trin fejler ikke længere, når systemets midlertidige mappe er fuld eller over sin kvote: de bruger deres egen midlertidige mappe på disken, som fjernes, når trinnet slutter.
- En kommende tone vises kun som sin afsluttende ring på alle instrumenttegninger og kun inden for sit forvarselsvindue: strengene tegner ikke længere de næste toner som faste prikker med fingersætning, og panelerne for blæsere, bandoneon og harmonika forhåndsviser ikke længere næste trin, heller ikke med Intet varsel. Blæserpanelerne får ringe på klapper, ventiler, træk og mundharmonikahuller.
- Sporenavne i multisporets overskrifter bliver ikke længere afskåret, så længe rækken har plads (en kompakt bane klemte navnet ned til få bogstaver), og et navn, der ikke kan være der, vises helt i sit værktøjstip.
