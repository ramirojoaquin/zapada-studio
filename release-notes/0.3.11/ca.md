### Afegit

- L'exportació de la partitura ara també escriu MusicXML (comprimit) i MIDI. El MIDI es fa a partir de la partitura exportada, de manera que els compassos, el tempo, les mètriques i els instruments coincideixen, amb una pista per part, amb les repeticions, finals, D.C. i D.S. ja tocats i la intensitat de les dinàmiques. A més porta el que el MIDI pot expressar: glissandos com a pitch bend (seguint la corba real del lliscament quan l'obra la té), lletra, xifrats d'acords, staccatos, accents, dinàmiques i lligadures tocats com a interpretació. Cada format del diàleg d'exportació, i el diàleg Exporta MIDI, explica en una línia per a què serveix i què no recupera un editor de partitures en obrir un MIDI (no el converteix de nou en símbols).

### Corregit

- El Sibelius ara obre el MusicXML exportat: abans el rebutjava per ser "una versió més nova". L'exportació ara fa servir MusicXML 3.0, també des d'Exporta MusicXML de la targeta de la biblioteca.
- La guitarra, la mandolina, el baix, el contrabaix, el sintetitzador i les fustes, que no sonaven a Windows i macOS quan la ruta de la carpeta de sons tenia un espai (per exemple "Zapada Studio" o un usuari amb espai), ara sonen, i les pistes que havien quedat mudes es tornen a generar soles.
