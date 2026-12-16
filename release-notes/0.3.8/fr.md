### Ajouté

- L'avis de mise à jour affiche ses notes dans la langue de l'interface.
- Changer le son propose n'importe quel instrument : une piste mélodique peut prendre n'importe quel instrument mélodique, classé par famille, tandis que la percussion sans hauteur ne propose que des batteries.
- À venir a un seul contrôle dans la barre du visualiseur, Sans annonce, Apparition ou Anneau, avec une fenêtre réglable de 0,25 à 2 s (0,5 s par défaut) qui fixe combien de temps avant une note son annonce apparaît.

### Modifié

- La mise à jour du moteur d'IA dit ce qu'elle fait à chaque étape, avec une barre d'étape en mouvement, la progression réelle, le temps écoulé et une ligne en mots simples pour chaque phase.
- Les annonces de À venir sont de courts anneaux nets qui se referment seulement sur le prochain coup, et elles n'apparaissent que sur les dessins des instruments (clavier, batterie, cordes et vents) ; les vues en rouleau et en notes qui tombent ne changent plus avec elles.
- Les deux étapes du spectrogramme s'appellent « mixage complet » et « pistes séparées », et la seconde compte les pistes terminées.

### Corrigé

- Chaque piste finale reçoit son spectrogramme après les séparations fines et après une division manuelle, et l'étape reste affichée comme inachevée jusque-là.
- « sur CPU (plus lent) » n'apparaît que lorsqu'une étape prévue pour la carte graphique tourne sur le processeur ; les étapes qui tournent sur le processeur par conception disent simplement « sur CPU ».
- Activer À venir ou appuyer sur S ou M dans le visualiseur de batterie ne fige plus l'application, et le visualiseur ne saute plus.
- La vérification du moteur arrête les processus qu'elle a lancés quand le délai expire, et une carte graphique qui échoue à la vérification est signalée avant que la mise à jour passe au processeur.
