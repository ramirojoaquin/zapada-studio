### Ajouté

- L'export de la partition écrit désormais aussi du MusicXML (compressé) et du MIDI. Le MIDI est fabriqué à partir de la partition exportée : mesures, tempo, métriques et instruments correspondent, avec une piste par partie, reprises, fins, D.C. et D.S. déjà jouées et l'intensité des nuances. Il porte aussi ce que le MIDI sait exprimer : glissandos en pitch bend (suivant la vraie courbe du glissé quand l'œuvre l'a), paroles, chiffrages d'accords, staccatos, accents, nuances et liaisons joués comme interprétation. Chaque format de la fenêtre d'export, et la fenêtre Exporter en MIDI, explique en une ligne à quoi il sert et ce qu'un éditeur de partitions ne retrouve pas depuis un MIDI (il ne le retransforme pas en symboles).

### Corrigé

- Sibelius ouvre désormais le MusicXML exporté : il le refusait auparavant comme "une version plus récente". L'export utilise maintenant MusicXML 3.0, y compris depuis Exporter en MusicXML sur la fiche de la bibliothèque.
- La guitare, la mandoline, la basse, la contrebasse, le synthétiseur et les bois, qui restaient muets sous Windows et macOS quand le chemin du dossier des sons contenait une espace (par exemple "Zapada Studio" ou un utilisateur dont le nom contient une espace), sonnent désormais, et les pistes restées muettes sont refaites toutes seules.
