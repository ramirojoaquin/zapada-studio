### Tilføjet

- Eksport af partituret skriver nu også MusicXML (komprimeret) og MIDI. MIDI-filen laves ud fra det eksporterede partitur, så takter, tempo, taktarter og instrumenter passer sammen, med ét spor pr. stemme, med gentagelser, voltaer, D.C. og D.S. allerede spillet ud og dynamikkens styrke. Den indeholder også det, MIDI kan udtrykke: glissandi som pitch bend (langs den rigtige glidekurve, når værket har den), tekst, akkordsymboler, staccato, accenter, dynamik og buer spillet som fremførelse. Hvert format i eksportdialogen, og dialogen Eksportér MIDI, forklarer i én linje, hvad det er til, og hvad et nodeprogram ikke får tilbage fra en MIDI (det laver den ikke om til noder igen).

### Rettet

- Sibelius åbner nu den eksporterede MusicXML: før afviste det den som "en nyere version". Eksporten bruger nu MusicXML 3.0, også fra Eksportér MusicXML på bibliotekskortet.
- Guitar, mandolin, bas, kontrabas, synthesizer og træblæsere, som var stumme på Windows og macOS, når stien til lydmappen indeholdt et mellemrum (for eksempel "Zapada Studio" eller et brugernavn med mellemrum), spiller nu, og de spor, der var blevet stumme, laves om af sig selv.
