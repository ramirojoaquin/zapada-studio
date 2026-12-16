### Tilføjet

- Omdøb et hvilket som helst spor fra panelet Spor eller multisporet (dobbeltklik på navnet, eller Omdøb i dets menu), med forslag fra alle kataloginstrumenter på grænsefladens sprog, mens du skriver. Når du vælger et instrument, får sporet dets ikon, lyd og visning; en ny slags instrument tilbyder at lave sporets noder om. "Gendan det oprindelige navn" giver det tilbage.
- Slagtøjet deles op i sine instrumenter (stortromme, lilletromme, congas, shakers og mere), hver et eget spor med egne noder. Latinsk, håndspillet og orkestralt slagtøj spilles med det rigtige instruments lyd og et forskelligt anslag for hver node, og transskriptionen skelner mellem en congas slag og hvilket instrument hvert slag i en blandet familie hører til.
- Trommerne og slagtøjet har en Partitur-tegning, hvor hvert nodesystem er opkaldt efter sit instrument, og Partituret ses også i den eksporterede video. Rækkerne for trommerne og slagtøjet har deres ikon, kan trækkes for at ændre rækkefølge og har knapper med M og S.
- Akkorderne læses nu på 2 niveauer, almindeligt og udvidet, fra lyden og fra noderne i de adskilte stemmer. En kontrol i akkordarket, i visningen Noder og i multisporet vælger, hvilket du ser, og akkorder med flere tilføjede toner skrives som Am(add9,11).
- Eksportér et partitur af de stemmer, du vælger, eller stemmen fra en hvilken som helst visning til et hvilket som helst instrument. Det sættes forfra ud fra noderne i én taktart og i værkets toneart, i den sædvanlige orkesterrækkefølge og med slagtøjssystemer; hvert nodesystem bærer navnet fra sporlisten, og det spilles i takt med optagelsen, renere og i stemmer.
- Hovedvokalen kan synges tilbage ud fra teksten: en syntetisk stemme (CHiAKi, installeres, når du beder om det) synger teksten over hovedvokalens noder, og "Sunget af den syntetiske stemme" er en kilde, du kan lytte til for det spor.
- Instrumentlyde vælges i vinduet ved første start og i Indstillinger; de valgte pakker hentes efter motorerne og tæller med i diskkontrollen, og "Installer uden lyde" springer dem over.
- Lyddriveren, udgangen og bufferen vælges i Indstillinger og anvendes med det samme, og alle appens lyde spilles på den valgte udgang.
- Visningernes bjælker har 6 zoner, med det, der spiller, vist i overskriften, minimale layouts og en bjælke med to rækker, og multisporets bjælke har de samme zoner. Et til/fra-valg for kommende noder og varslinger viser, hvad der kommer, før det lyder.
- Kildemenuen har en pil, der markerer den, og det sungne spor tæller med i det, der spiller.
- Importvinduet navngiver Megas gennemløb og viser kun de instrumenter, det fandt, og vinduet til hentning af motorer navngiver den fil, der hentes.

### Ændret

- Videopanelet starter skjult; videoknappen øverst til højre viser det.
- Noderne vises som ét trin, der udfyldes spor for spor, og listen over trin i importvinduet har den højde, rækkerne rent faktisk fylder, så den ikke længere ruller unødigt.
- Panelet Spor fortæller, hvad hvert spor spiller, med de samme ord som visningens overskrift, og MIDI-lydene er navngivet på grænsefladens sprog.
- Navnene på blandede og uidentificerede slagtøjsspor er oversat, og det andet navn i et slagtøjspar skrives kun med stort begyndelsesbogstav på andre sprog end engelsk og tysk.
- Beskeder ser ud som resten af appen, og en besked, der tilbydes igen, erstatter den, der allerede vistes.
- At skifte et spor til MIDI sker med det samme, fordi værkets stemmer indlæses på forhånd, og sporene afkodes før lyden, så afspilningen hakker mindre.
- Adskillelsen af stemmerne og Megas kører efter hinanden, og en kørende Mega bliver bredere, når et andet AI-trin slutter, hvilket gør importen af et stort værk hurtigere.
- At dele teksten i linjer og kontrollere, hvor en stemme er til stede, er hurtigere, og noderne transskriberes uden en hukommelsesindstilling, der bremsede nogle computere.
- Når to adskilte hoveder overlapper, bruger valget mellem dem belæg fra instrumentklassificeringen.
- Akkorderne kommer stadig kun fra lyden, når stemmernes noder fejler.

### Rettet

- Den fine adskillelse af trommerne er opkaldt efter det, trommerne er ("Fin adskillelse: slagtøj" eller "Fin adskillelse: trommesæt") i importvinduet, panelet Jobs, sektionen Trin og dialogen Behandl igen, og dens række opregner, hvad den fandt, når den er færdig, i stedet for de dele af sættet, den kunne have fundet.
- Takterne beholder det samme antal slag gennem en sang: pulsen afkodes med en taktpegermodel i stedet for at tage hver top fra trackeren, så synkoperede accenter og offbeats ikke længere tæller som slag, og takterne i en sang i 4/4 skifter ikke længere mellem 1 og 7 slag. Værker lavet før viser pulsen som forældet; Behandl igen finder den igen og laver akkorderne om.
- Akkordarket skriver sine takter på de samme takter som linealen og metronomen (det brugte faste takter på 2 s uden partitur), og et akkordskift nogle få millisekunder fra en taktstreg havner i den takt, der begynder der.
- Et slagtøjsspor spiller sin egen trommer-MIDI, solo virker på alle slags spor i Original og i MIDI, og at fjerne solo genskaber mixet.
- En optagelse bliver ved med at spille, indtil MIDI'en, der erstatter den, er klar, og et livespor spiller sin MIDI kun én gang, når der ligger en rendering af den på disken.
- Slagtøjets slag lander på deres anslag, og starterne på svag støj tages ikke længere for slag.
- Værker med ældre filer viser én enkelt besked om at behandle igen i stedet for flere.
- Et partiturudkast skrevet før takterne i én taktart markeres som forældet, og en stemme, der blev sprunget over ved valg af stemmer, efterlader ikke længere sin gruppe.
- Sæt og Dele er slået fra i trommernes Partitur, med årsagen vist.
- Ringene, der markerer noderne i visningerne, begynder inde i deres bane og lukker sig om noden.
- En række i panelet Spor lige ved kanten af sin bredde hopper ikke længere frem og tilbage.
- Visningernes bjælker tilpasser sig ikke længere hele tiden.
- En lydpakke, som flere stemmer har brug for på én gang, forberedes hel og uden fejl.
- Akkorderne vægtes efter, hvor meget af hver stemme mixet lader høre, og hver akkordramme tidsfæstes ved sit midtpunkt.
