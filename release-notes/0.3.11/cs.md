### Přidáno

- Export partitury nově zapisuje také MusicXML (komprimovaný) a MIDI. MIDI se vytváří z exportované partitury, takže takty, tempo, taktová označení a nástroje sedí, s jednou stopou na hlas, s již odehranými repetice, prima a secunda volta, D.C. a D.S. a s hlasitostí dynamiky. Obsahuje i to, co MIDI umí vyjádřit: glissanda jako pitch bend (podle skutečné křivky sklouznutí, pokud ji skladba má), text, akordové značky, staccata, akcenty, dynamiku a legato oblouky jako způsob hry. Každý formát v exportním dialogu a dialog Exportovat MIDI vysvětlí jednou větou, k čemu slouží a co notový editor z MIDI nezíská zpět (znovu z něj nevytvoří notové značky).

### Opraveno

- Sibelius nyní otevře exportovaný MusicXML: dříve ho odmítal jako "novější verzi". Export nyní používá MusicXML 3.0, i z Exportovat MusicXML na kartě knihovny.
- Kytara, mandolína, baskytara, kontrabas, syntezátor a dřevěné dechové nástroje, které ve Windows a macOS mlčely, když cesta ke složce se zvuky obsahovala mezeru (například "Zapada Studio" nebo uživatelské jméno s mezerou), nyní hrají a stopy, které zůstaly němé, se samy vytvoří znovu.
