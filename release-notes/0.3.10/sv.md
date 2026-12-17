### Tillagt

- Glissandon och glid upptäcks i stämmorna för instrument som kan glida (stråkinstrument, röst, tromboner, klarinetter, saxofoner, bandlös bas, munspel): de sparas med noterna, låter som pitch bend med instrumentljuden och i den exporterade MIDI-filen, och ritas som den verkliga tonhöjdskurvan i rullarna, som ett glidande finger på strängarna och som en glissandolinje i notbilden.
- Kolumnen med spårrubriker i flerspår går att ändra i bredd genom att dra i handtaget (dubbelklick återställer) och kommer ihåg sin bredd.

### Ändrat

- Ett spår som modellen varken hör som sitt eget instrument eller som sin familj (en bandoneon bland tangentinstrumenten) får inte längre tyst familjens namn: det frågar "Dragspel eller bandoneon?" eller, för andra instrument, vilket av de närmaste det är. De 6 spåren från den första separeringen bedöms nu också av instrumentklassificeraren, och en bas som hörs som kontrabas transkriberas som kontrabas om du inte väljer ett annat instrument. När klassificeraren hör ett annat instrument än det som namnet på ett spår från första omgången säger (ett pianospår som är en bandoneon) frågar panelen Spår vilket instrument det är, och svaret namnger spåret och avgör hur det transkriberas och visas. Bearbeta igen lägger till namngivningen för äldre verk.
- Varje stämma transkriberas nu med alla motorer som passar dess instrument, och den vars toner bäst matchar spårets eget ljud behålls: en fiol vars YourMT3-toner täckte hälften av melodin får nu den motor som täcker den. Menyn Motor visar det automatiska valet först ("Automatiskt: Basic Pitch") med varje motors poäng i verktygstipset; en motor du väljer med namn ligger kvar när stämman transkriberas igen. En högre känslighet sänker nu också motorernas egna tröskelvärden (Basic Pitch och SwiftF0), så den hittar verkligen fler toner.
- Ett pianospår som hörts eller angetts som ett annat instrument (en bandoneon) transkriberas med det instrumentets motorer i stället för pianomodellen.
- Den syntetiska sångrösten har flyttats från importdialogen till menyn Ändra ljud för rösspåret, där den väljs när verket har bearbetats.

### Åtgärdat

- En lång not som transkriptionen delade i flera lika noter (vanligt med Basic Pitch på fiol och bandoneon) kommer nu ut som en enda not när spårets ljud inte visar något nytt anslag vid snittet; riktiga upprepade noter (ett nytt stråkdrag, en omartikulerad ton) hålls isär, och alla vyer lämnar ett litet mellanrum mellan 2 upprepade noter med samma tonhöjd så att de aldrig ser ut som en.
- Ett steg som misslyckas för att disken är full eller över sin kvot säger nu det och i vilken mapp, och kan göras om efter att du frigjort utrymme, i stället för att sluta med ett oväntat fel.
- Stegen misslyckas inte längre när systemets tillfälliga mapp är full eller över sin kvot: de använder en egen tillfällig mapp på disken, som tas bort när steget är klart.
- En kommande not visas bara som sin avslutande ring i alla instrumentritningar, och bara inom sitt förvarningsfönster: strängarna ritar inte längre de nästa noterna som fasta prickar med fingersättning, och panelerna för blåsinstrument, bandoneon och dragspel förhandsvisar inte längre nästa steg, inte ens med Ingen förvarning. Blåspanelerna får ringar på klaffar, ventiler, drag och munspelshål.
- Spårnamn i flerspårets rubriker klipps inte längre så länge raden har plats (ett kompakt fält pressade ihop namnet till några få bokstäver), och ett namn som inte får plats visas helt i verktygstipset.
