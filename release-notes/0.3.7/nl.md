### Toegevoegd

- Hernoem elk spoor in het paneel Sporen of in de multitrack (dubbelklik op de naam, of Hernoemen in het menu), met suggesties van alle instrumenten uit de catalogus in de taal van de interface terwijl je typt. Als je een instrument kiest, krijgt het spoor het pictogram, het geluid en de viewer ervan; een nieuw soort instrument biedt aan de noten opnieuw te maken. "Oorspronkelijke naam herstellen" geeft hem terug.
- De percussie wordt opgesplitst in haar instrumenten (bassdrum, snare, conga's, shakers en meer), elk een eigen spoor met eigen noten. Latijnse, hand- en orkestpercussie klinkt met het geluid van het juiste instrument en een andere aanslag voor elke noot, en de transcriptie onderscheidt de slagen van een conga en bij welk instrument elke slag van een gemengde familie hoort.
- Het drumstel en de percussie hebben een Partituur-weergave, met elke balk genoemd naar zijn instrument, en de Partituur is ook te zien in de geëxporteerde video. De rijen van het drumstel en de percussie hebben hun pictogram, zijn te slepen om te herordenen en hebben knoppen M en S.
- De akkoorden worden nu op 2 niveaus gelezen, algemeen en uitgebreid, uit de audio en uit de noten van de gescheiden partijen. Een knop in het akkoordenblad, de weergave Noten en de multitrack kiest welk niveau je ziet, en akkoorden met meerdere toegevoegde tonen worden geschreven als Am(add9,11).
- Exporteer een partituur van de partijen die je kiest, of de partij van elke viewer voor elk instrument. Ze wordt opnieuw gegraveerd uit de noten in één maat en de toonsoort van het werk, in de gebruikelijke orkestvolgorde en met percussiebalken; elke balk heeft de naam uit de sporenlijst, en ze speelt in de maat met de opname, schoner en in stemmen.
- De leadzang kan worden teruggezongen uit de songtekst: een synthetische stem (CHiAKi, geïnstalleerd als je erom vraagt) zingt de tekst over de noten van de leadzang, en "Gezongen door de synthetische stem" is een bron die je voor dat spoor kunt beluisteren.
- Instrumentgeluiden kies je in het venster bij de eerste start en in Instellingen; de gekozen pakketten worden na de engines gedownload en tellen mee in de schijfcontrole, en "Installeren zonder geluiden" slaat ze over.
- Het audiostuurprogramma, de uitvoer en de buffer kies je in Instellingen en worden direct toegepast, en elk geluid van de app speelt via de gekozen uitvoer.
- De balken van de viewers hebben 6 zones, met wat er speelt in de kop, minimale indelingen en een balk met twee rijen, en de balk van de multitrack heeft dezelfde zones. Een schakelaar voor komende noten en aankondigingen tonen wat eraan komt voordat het klinkt.
- Het bronmenu heeft een pijltje dat het markeert, en het gezongen spoor telt mee in wat er speelt.
- Het importvenster noemt de ronde van de Mega en toont alleen de instrumenten die hij vond, en het downloadvenster van de engines noemt het bestand dat wordt gedownload.

### Gewijzigd

- Het videopaneel begint verborgen; de videoknop rechtsboven toont het.
- Noten worden getoond als één stap die spoor voor spoor wordt gevuld, en de lijst met stappen van het importvenster heeft de hoogte die de rijen echt innemen, zodat hij niet meer nodeloos scrolt.
- Het paneel Sporen zegt wat elk spoor speelt, met dezelfde woorden als de kop van de viewer, en de MIDI-geluiden hebben hun naam in de taal van de interface.
- De namen van gemengde en niet-herkende percussiesporen zijn vertaald, en de tweede naam van een percussiepaar wordt in andere talen dan Engels en Duits met alleen een beginhoofdletter geschreven.
- Meldingen zien eruit als de rest van de app, en een opnieuw aangeboden melding vervangt de melding die al zichtbaar was.
- Een spoor naar MIDI zetten gaat meteen, omdat de stemmen van het werk vooraf worden geladen, en de sporen worden vóór het geluid gedecodeerd zodat het afspelen minder hapert.
- De scheiding van de stemmen en die van de Mega draaien na elkaar, en een lopende Mega wordt breder als een andere AI-stap eindigt, wat het importeren van een groot werk versnelt.
- De songtekst in regels verdelen en nagaan waar een partij aanwezig is gaan sneller, en de noten worden getranscribeerd zonder een geheugeninstelling die sommige computers vertraagde.
- Als twee gescheiden koppen overlappen, gebruikt de keuze tussen beide het bewijs van de instrumentclassificator.
- De akkoorden komen nog steeds uit alleen de audio als de noten van de partijen mislukken.

### Opgelost

- De fijne scheiding van het drumstel is genoemd naar wat het drumstel is ("Fijne scheiding: percussie" of "Fijne scheiding: drumstel") in het importvenster, het paneel Taken, het onderdeel Stappen en het dialoogvenster Opnieuw verwerken, en de rij toont na afloop wat ze vond in plaats van de onderdelen van het stel die ze had kunnen vinden.
- Maten houden hetzelfde aantal tellen door een nummer heen: de beat wordt gedecodeerd met een maatwijzermodel in plaats van elke piek van de tracker te nemen, zodat gesyncopeerde accenten en offbeats niet meer als tellen gelden en de maten van een nummer in 4/4 niet meer wisselen tussen 1 en 7 tellen. Eerder gemaakte werken tonen de beat als verouderd; Opnieuw verwerken detecteert hem opnieuw en maakt de akkoorden opnieuw.
- Het akkoordenblad schrijft zijn maten op dezelfde maten als de liniaal en het metronoom (het gebruikte vaste maten van 2 s zonder partituur), en een akkoordwissel een paar milliseconden naast een maatstreep gaat naar de maat die daar begint.
- Een percussiespoor speelt zijn eigen drumstel-MIDI, solo werkt op elk soort spoor in Origineel en in MIDI, en het opheffen van solo herstelt de mix.
- Een opname blijft spelen tot de MIDI die haar vervangt klaar is, en een live spoor speelt zijn MIDI maar één keer als er een render van op schijf staat.
- Percussieslagen vallen op hun aanzetten, en de aanzetten van zacht geruis worden niet meer voor slagen aangezien.
- Werken met oudere bestanden tonen één melding Opnieuw verwerken in plaats van meerdere.
- Een partituurconcept dat vóór de maten met één maatsoort is geschreven wordt als verouderd gemarkeerd, en een partij die bij het kiezen van partijen is weggelaten laat haar groep niet meer achter.
- Drumstel en Onderdelen zijn uitgeschakeld in de Partituur van het drumstel, met de reden erbij.
- De ringen die de noten in de viewers markeren beginnen binnen hun baan en sluiten zich om de noot.
- Een rij van het paneel Sporen precies op de rand van zijn breedte springt niet meer heen en weer.
- De balken van de viewers passen zich niet meer voortdurend aan.
- Een geluidspakket dat meerdere partijen tegelijk nodig hebben wordt in zijn geheel en zonder fouten voorbereid.
- De akkoorden worden gewogen naar hoeveel van elke partij de mix laat horen, en elk akkoordframe wordt op zijn midden getimed.
