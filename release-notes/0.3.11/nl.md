### Toegevoegd

- De export van de partituur schrijft nu ook MusicXML (gecomprimeerd) en MIDI. De MIDI wordt gemaakt van de geëxporteerde partituur, dus maten, tempo, maatsoorten en instrumenten komen overeen, met één spoor per partij, met herhalingen, volta's, D.C. en D.S. al uitgespeeld en de sterkte van de dynamiek. Hij bevat ook wat MIDI kan uitdrukken: glissando's als pitch bend (langs de echte glijcurve als het werk die heeft), tekst, akkoordsymbolen, staccato, accenten, dynamiek en bindbogen als uitvoering. Elk formaat in het exportvenster, en het venster MIDI exporteren, legt in één regel uit waar het voor dient en wat een notatieprogramma uit een MIDI niet terugkrijgt (het maakt er geen symbolen meer van).

### Opgelost

- Sibelius opent de geëxporteerde MusicXML nu wel: eerder weigerde het die als "een nieuwere versie". De export gebruikt nu MusicXML 3.0, ook via MusicXML exporteren op de bibliotheekkaart.
- Gitaar, mandoline, bas, contrabas, synthesizer en houtblazers, die op Windows en macOS stil bleven als het pad van de geluidsmap een spatie bevatte (bijvoorbeeld "Zapada Studio" of een gebruikersnaam met spatie), klinken nu, en de stil gebleven sporen worden vanzelf opnieuw gemaakt.
