### Lagt til

- Gi nytt navn til et hvilket som helst spor fra panelet Spor eller flersporvisningen (dobbeltklikk på navnet, eller Gi nytt navn i menyen), med forslag fra alle instrumentene i katalogen på grensesnittets språk mens du skriver. Når du velger et instrument, får sporet ikonet, lyden og visningen til instrumentet; en ny type instrument tilbyr å lage notene på nytt. «Gjenopprett det opprinnelige navnet» gir det tilbake.
- Perkusjonen deles opp i sine instrumenter (stortromme, skarptromme, congas, shakere og flere), hvert et eget spor med egne noter. Latinsk, håndspilt og orkestral perkusjon spilles med riktig instruments lyd og et eget anslag for hver note, og transkripsjonen skiller slagene til en conga og hvilket instrument hvert slag i en blandet familie hører til.
- Trommene og perkusjonen har en Partitur-tegning, der hvert notesystem er oppkalt etter instrumentet sitt, og Partituret vises også i den eksporterte videoen. Radene for trommene og perkusjonen har sitt eget ikon, kan dras for å endre rekkefølge og har knappene M og S.
- Akkordene leses nå på 2 nivåer, vanlig og utvidet, fra lyden og fra notene i de separerte stemmene. En kontroll i akkordarket, i visningen Noter og i flersporvisningen velger hvilket du ser, og akkorder med flere tilføyde toner skrives som Am(add9,11).
- Eksporter et partitur av stemmene du velger, eller stemmen fra en hvilken som helst visning for et hvilket som helst instrument. Det settes på nytt fra notene i én taktart og i verkets toneart, i vanlig orkesterrekkefølge og med perkusjonssystemer; hvert notesystem bærer navnet fra sporlisten, og det spilles i takt med opptaket, renere og i stemmer.
- Hovedvokalen kan synges av fra sangteksten: en syntetisk stemme (CHiAKi, installeres når du ber om det) synger teksten over notene til hovedvokalen, og «Sunget av den syntetiske stemmen» er en kilde du kan lytte til for det sporet.
- Instrumentlyder velges i vinduet ved første oppstart og i Innstillinger; de valgte pakkene lastes ned etter motorene og regnes med i diskkontrollen, og «Installer uten lyder» hopper over dem.
- Lyddriveren, utgangen og bufferen velges i Innstillinger og tas i bruk med en gang, og alle lyder i appen spilles på den valgte utgangen.
- Linjene i visningene har 6 soner, med det som spilles vist i overskriften, minimale oppsett og en linje med to rader, og linjen i flersporvisningen har de samme sonene. En bryter for kommende noter og varsler på forhånd viser hva som kommer før det låter.
- Kildemenyen har en pil som markerer den, og det sungne sporet teller med i det som spilles.
- Importvinduet navngir Megas gjennomgang og viser bare instrumentene det fant, og vinduet for nedlasting av motorer navngir filen som lastes ned.

### Endret

- Videopanelet starter skjult; videoknappen øverst til høyre viser det.
- Notene vises som ett enkelt trinn som fylles spor for spor, og listen over trinn i importvinduet har den høyden radene faktisk tar, så den ruller ikke lenger unødvendig.
- Panelet Spor forteller hva hvert spor spiller, med de samme ordene som visningens overskrift, og MIDI-lydene har navn på grensesnittets språk.
- Navnene på blandede og uidentifiserte perkusjonsspor er oversatt, og det andre navnet i et perkusjonspar skrives med stor forbokstav bare i begynnelsen på andre språk enn engelsk og tysk.
- Varsler ser ut som resten av appen, og et varsel som tilbys på nytt erstatter det som allerede ble vist.
- Å bytte et spor til MIDI går med en gang fordi verkets stemmer lastes inn på forhånd, og sporene dekodes før lyden slik at avspillingen hakker mindre.
- Separeringen av stemmene og Megas kjører etter hverandre, og en Mega som kjører blir bredere når et annet KI-trinn er ferdig, noe som gjør importen av et stort verk raskere.
- Å dele teksten i linjer og kontrollere hvor en stemme er til stede er raskere, og notene transkriberes uten en minneinnstilling som bremset noen datamaskiner.
- Når to separerte hoder overlapper, bruker valget mellom dem belegg fra instrumentklassifisereren.
- Akkordene kommer fortsatt bare fra lyden når notene til stemmene mislykkes.

### Rettet

- Den fine separeringen av trommene er oppkalt etter det trommene er («Fin separering: perkusjon» eller «Fin separering: trommesett») i importvinduet, panelet Jobber, delen Trinn og dialogen Behandle på nytt, og raden lister opp det den fant når den er ferdig, i stedet for delene av settet den kunne ha funnet.
- Taktene beholder samme antall slag gjennom en sang: pulsen dekodes med en taktpekermodell i stedet for å ta hver topp fra trackeren, så synkoperte aksenter og offbeats ikke lenger teller som slag, og taktene i en sang i 4/4 veksler ikke lenger mellom 1 og 7 slag. Verk laget tidligere viser pulsen som utdatert; Behandle på nytt oppdager den på nytt og lager akkordene om.
- Akkordarket skriver taktene sine på de samme taktene som linjalen og metronomen (det brukte faste takter på 2 s uten partitur), og et akkordskifte noen få millisekunder fra en taktstrek havner i takten som begynner der.
- Et perkusjonsspor spiller sin egen trommer-MIDI, solo virker på alle slags spor i Original og i MIDI, og å fjerne solo gjenoppretter miksen.
- Et opptak fortsetter å spille til MIDI-en som erstatter det er klar, og et livespor spiller sin MIDI bare én gang når det finnes en rendering av det på disken.
- Perkusjonsslagene lander på sine anslag, og starten på svak støy blir ikke lenger tatt for slag.
- Verk med eldre filer viser ett enkelt varsel om å behandle på nytt i stedet for flere.
- Et partiturutkast skrevet før takter i én taktart merkes som utdatert, og en stemme som ble utelatt ved valg av stemmer, etterlater ikke lenger gruppen sin.
- Sett og Deler er slått av i Partituret for trommene, med årsaken vist.
- Ringene som markerer notene i visningene begynner inne i banen sin og lukker seg om noten.
- En rad i panelet Spor akkurat på kanten av bredden sin hopper ikke lenger fram og tilbake.
- Linjene i visningene tilpasser seg ikke lenger hele tiden.
- En lydpakke som flere stemmer trenger samtidig, forberedes hel og uten feil.
- Akkordene vektes etter hvor mye av hver stemme miksen lar høre, og hver akkordramme tidfestes ved midtpunktet.
