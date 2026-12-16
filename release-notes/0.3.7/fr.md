### Ajouté

- Renommez n'importe quelle piste depuis le panneau Pistes ou le multipiste (double-clic sur son nom, ou Renommer dans son menu), avec des suggestions de tous les instruments du catalogue dans la langue de l'interface pendant la saisie. Choisir un instrument donne à la piste son icône, son son et son visualiseur ; un nouveau type d'instrument propose de refaire ses notes. « Rétablir le nom d'origine » le rend.
- Les percussions sont séparées en leurs instruments (grosse caisse, caisse claire, congas, shakers et d'autres), chacun une piste à part avec ses propres notes. Les percussions latines, à main et d'orchestre sonnent avec le son du bon instrument et un jeu différent pour chaque note, et la transcription distingue les coups d'un conga et à quel instrument correspond chaque coup d'une famille mélangée.
- La batterie et les percussions ont un dessin en Partition, chaque portée portant le nom de son instrument, et la Partition apparaît aussi dans la vidéo exportée. Les lignes de la batterie et des percussions ont leur icône, se déplacent par glisser-déposer pour les réordonner et ont des boutons M et S.
- Les accords sont maintenant lus à 2 niveaux, général et étendu, à partir de l'audio et des notes des parties séparées. Un contrôle dans la grille d'accords, la vue Notes et le multipiste choisit celui que vous voyez, et les accords avec plusieurs notes ajoutées s'écrivent comme Am(add9,11).
- Exportez une partition des parties de votre choix, ou la partie de n'importe quel visualiseur pour n'importe quel instrument. Elle est regravée à partir des notes dans une seule mesure et la tonalité de l'œuvre, dans l'ordre d'orchestre habituel et avec des portées de percussions ; chaque portée porte le nom de la liste des pistes, et elle se joue en place avec l'enregistrement, plus nette et en voix.
- La voix principale peut être chantée à partir des paroles : une voix de synthèse (CHiAKi, installée à la demande) chante les paroles sur les notes de la voix principale, et « Chantée par la voix de synthèse » est une source que vous pouvez écouter pour cette piste.
- Les sons d'instruments se choisissent dans la fenêtre du premier lancement et dans Réglages ; les packs choisis se téléchargent après les moteurs et comptent dans la vérification du disque, et « Installer sans les sons » les ignore.
- Le pilote audio, la sortie et le tampon se choisissent dans Réglages et s'appliquent en direct, et tous les sons de l'app passent par la sortie choisie.
- Les barres des visualiseurs ont 6 zones, avec ce qui joue affiché dans l'en-tête, des dispositions minimales et une barre à deux rangées, et la barre du multipiste a les mêmes zones. Un interrupteur de notes à venir et des repères d'anticipation montrent ce qui arrive avant que cela sonne.
- Le menu de source a une flèche qui le signale, et la piste chantée compte dans ce qui joue.
- La fenêtre d'import nomme la passe du Mega et ne montre que les instruments trouvés, et la fenêtre de téléchargement des moteurs nomme le fichier en cours de téléchargement.

### Modifié

- Le panneau vidéo démarre masqué ; le bouton vidéo, en haut à droite, l'affiche.
- Les notes s'affichent comme une seule étape qui se remplit piste par piste, et la liste des étapes de la fenêtre d'import a la hauteur que ses lignes occupent vraiment, si bien qu'elle ne défile plus sans raison.
- Le panneau Pistes dit ce que joue chaque piste, avec les mêmes mots que l'en-tête du visualiseur, et les sons MIDI sont nommés dans la langue de l'interface.
- Les noms des pistes de percussions mélangées et non identifiées sont traduits, et le second nom d'une paire de percussions s'écrit avec une majuscule initiale seulement sur le premier mot dans les langues autres que l'anglais et l'allemand.
- Les notifications ressemblent au reste de l'app, et une notification proposée de nouveau remplace celle déjà affichée.
- Passer une piste en MIDI est instantané parce que les voix de l'œuvre sont chargées d'avance, et les pistes sont décodées avant le son pour que la lecture saccade moins.
- La séparation des voix et celle du Mega s'exécutent l'une après l'autre, et un Mega en cours s'élargit quand une autre étape d'IA se termine, ce qui accélère l'import d'une grosse œuvre.
- Découper les paroles en lignes et vérifier où une partie est présente sont plus rapides, et les notes sont transcrites sans un réglage de mémoire qui ralentissait certains ordinateurs.
- Quand deux têtes séparées se chevauchent, le choix entre elles s'appuie sur le classificateur d'instruments.
- Les accords sortent toujours de l'audio seul quand les notes des parties échouent.

### Corrigé

- La séparation fine de la batterie porte le nom de ce qu'est la batterie (« Séparation fine : percussions » ou « Séparation fine : batterie ») dans la fenêtre d'import, le panneau Tâches, la section Étapes et la boîte Retraiter, et sa ligne énumère ce qu'elle a trouvé une fois terminée, au lieu des éléments de la batterie qu'elle aurait pu trouver.
- Les mesures gardent le même nombre de temps tout au long d'un morceau : le battement est décodé avec un modèle de pointeur de mesure au lieu de prendre chaque pic du suiveur, si bien que les accents syncopés et les contretemps ne comptent plus comme des battements et que les mesures d'un morceau en 4/4 n'alternent plus entre 1 et 7 temps. Les œuvres faites avant montrent le battement comme périmé ; Retraiter le détecte de nouveau et refait les accords.
- La grille d'accords écrit ses mesures sur les mêmes mesures que la règle et le métronome (elle utilisait des mesures fixes de 2 s sans partition), et un changement d'accord à quelques millisecondes d'une barre de mesure passe dans la mesure qui commence là.
- Une piste de percussions joue son propre MIDI de batterie, le solo fonctionne sur tous les types de piste en Original et en MIDI, et retirer le solo rétablit le mixage.
- Un enregistrement continue de jouer jusqu'à ce que le MIDI qui le remplace soit prêt, et une piste en direct ne joue son MIDI qu'une fois quand un rendu existe sur le disque.
- Les coups de percussions tombent sur leurs attaques, et les débuts de bruit faible ne sont plus pris pour des coups.
- Les œuvres aux fichiers anciens affichent une seule notification Retraiter au lieu de plusieurs.
- Un brouillon de partition écrit avant les mesures à un seul mètre est marqué comme périmé, et une partie écartée au choix des parties ne laisse plus son groupe derrière elle.
- Batterie et Éléments sont désactivés dans la Partition de la batterie, avec la raison affichée.
- Les anneaux qui marquent les notes dans les visualiseurs commencent à l'intérieur de leur couloir et se referment sur la note.
- Une ligne du panneau Pistes pile au bord de sa largeur ne bascule plus sans cesse d'un côté à l'autre.
- Les barres des visualiseurs ne se réajustent plus en permanence.
- Un pack de sons dont plusieurs parties ont besoin en même temps est préparé en entier, sans erreurs.
- Les accords sont pondérés selon la part de chaque partie que le mixage fait entendre, et chaque trame d'accord est datée en son centre.
