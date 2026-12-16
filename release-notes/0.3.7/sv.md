### Tillagt

- Byt namn på vilket spår som helst från panelen Spår eller flerspåret (dubbelklicka på namnet, eller Byt namn i dess meny), med förslag på alla katalogens instrument på gränssnittets språk medan du skriver. När du väljer ett instrument får spåret dess ikon, ljud och vy; en ny sorts instrument erbjuder att göra om dess toner. ”Återställ det ursprungliga namnet” ger tillbaka det.
- Slagverket delas upp i sina instrument (bastrumma, virveltrumma, congas, shakers med mera), var och en ett eget spår med egna toner. Latinskt, handburet och orkestralt slagverk spelas med rätt instruments ljud och ett eget anslag för varje ton, och transkriberingen skiljer på en congas slag och vilket instrument varje slag i en blandad familj tillhör.
- Trummorna och slagverket har en Partitur-ritning, där varje notsystem är uppkallat efter sitt instrument, och Partituret syns också i den exporterade videon. Raderna för trummorna och slagverket har sin ikon, kan dras för att ändra ordning och har knapparna M och S.
- Ackorden läses nu på 2 nivåer, allmän och utökad, från ljudet och från tonerna i de separerade stämmorna. En kontroll i ackordbladet, i vyn Toner och i flerspåret väljer vilken du ser, och ackord med flera tillagda toner skrivs som Am(add9,11).
- Exportera ett partitur av stämmorna du väljer, eller stämman i vilken vy som helst för vilket instrument som helst. Det sätts om från tonerna i en enda taktart och i verkets tonart, i vanlig orkesterordning och med slagverkssystem; varje notsystem bär namnet från spårlistan, och det spelas i takt med inspelningen, renare och i stämmor.
- Huvudsången kan sjungas av utifrån sångtexten: en syntetisk röst (CHiAKi, installeras när du ber om det) sjunger texten över huvudsångens toner, och ”Sjungen av den syntetiska rösten” är en källa du kan lyssna på för det spåret.
- Instrumentljud väljs i fönstret vid första starten och i Inställningar; de valda paketen hämtas efter motorerna och räknas med i diskkontrollen, och ”Installera utan ljud” hoppar över dem.
- Ljuddrivrutinen, utgången och bufferten väljs i Inställningar och tillämpas direkt, och varje ljud i appen spelas på den valda utgången.
- Vyernas fält har 6 zoner, med det som spelas visat i rubriken, minimala layouter och ett tvårasfält, och flerspårets fält har samma zoner. En omkopplare för kommande toner och förvarningar visar vad som kommer innan det låter.
- Källmenyn har en pil som markerar den, och det sjungna spåret räknas med i det som spelas.
- Importfönstret namnger Megas pass och visar bara de instrument det hittade, och fönstret för hämtning av motorer namnger filen som hämtas.

### Ändrat

- Videopanelen startar dold; videoknappen uppe till höger visar den.
- Tonerna visas som ett enda steg som fylls i spår för spår, och listan med steg i importfönstret har den höjd som raderna verkligen tar, så den rullar inte längre i onödan.
- Panelen Spår berättar vad varje spår spelar, med samma ord som vyns rubrik, och MIDI-ljuden har namn på gränssnittets språk.
- Namnen på blandade och oidentifierade slagverksspår är översatta, och det andra namnet i ett slagverkspar skrivs med stor bokstav bara i början på andra språk än engelska och tyska.
- Aviseringar ser ut som resten av appen, och en avisering som erbjuds igen ersätter den som redan visas.
- Att byta ett spår till MIDI går direkt eftersom verkets röster laddas i förväg, och spåren avkodas före ljudet så att uppspelningen hackar mindre.
- Separeringen av rösterna och Megas körs efter varandra, och en Mega som körs blir bredare när ett annat AI-steg tar slut, vilket gör importen av ett stort verk snabbare.
- Att dela upp texten i rader och kontrollera var en stämma finns är snabbare, och tonerna transkriberas utan en minnesinställning som bromsade vissa datorer.
- När två separerade huvuden överlappar använder valet mellan dem instrumentklassificerarens belägg.
- Ackorden kommer fortfarande bara ur ljudet när stämmornas toner misslyckas.

### Åtgärdat

- Den fina separeringen av trummorna är uppkallad efter vad trummorna är (”Fin separering: slagverk” eller ”Fin separering: trumset”) i importfönstret, panelen Jobb, avsnittet Steg och dialogen Bearbeta igen, och dess rad listar det den hittade när den är klar, i stället för delarna av setet den kunde ha hittat.
- Takterna behåller samma antal slag genom en låt: pulsen avkodas med en taktpekarmodell i stället för att ta varje topp från trackern, så synkoperade accenter och offbeats räknas inte längre som slag och takterna i en låt i 4/4 växlar inte längre mellan 1 och 7 slag. Verk gjorda tidigare visar pulsen som föråldrad; Bearbeta igen upptäcker den på nytt och gör om ackorden.
- Ackordbladet skriver sina takter på samma takter som linjalen och metronomen (det använde fasta takter på 2 s utan partitur), och ett ackordbyte några millisekunder från ett taktstreck hamnar i takten som börjar där.
- Ett slagverksspår spelar sitt eget trum-MIDI, solo fungerar på alla sorters spår i Original och i MIDI, och att ta bort solo återställer mixen.
- En inspelning fortsätter spela tills MIDI-spåret som ersätter den är klart, och ett liveuppspelat spår spelar sitt MIDI bara en gång när en rendering av det finns på disk.
- Slagverksslagen landar på sina attacker, och starterna i svagt brus tas inte längre för slag.
- Verk med äldre filer visar en enda avisering om att bearbeta igen i stället för flera.
- Ett partiturutkast skrivet före takterna i en enda taktart markeras som föråldrat, och en stämma som lämnats utanför vid val av stämmor lämnar inte längre sin grupp kvar.
- Set och Delar är avstängda i trummornas Partitur, med orsaken synlig.
- Ringarna som markerar tonerna i vyerna börjar inne i sitt fält och sluter sig om tonen.
- En rad i panelen Spår precis vid kanten av sin bredd hoppar inte längre fram och tillbaka.
- Vyernas fält anpassar sig inte längre hela tiden.
- Ett ljudpaket som flera stämmor behöver samtidigt förbereds helt, utan fel.
- Ackorden vägs efter hur mycket av varje stämma mixen låter, och varje ackordruta tidsätts vid sin mitt.
