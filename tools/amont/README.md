# Suivi de l'amont (#28)

Le fork suit chaque jour le dépôt d'origine (`upstream`) : ses nouveautés arrivent dans `main` avant le créneau de la factory
(18 h), et celles qui touchent l'analyse deviennent des expériences de la factory.

**Quand** : workflow `.github/workflows/amont.yml`, chaque jour à 14 h UTC (15 h l'hiver, 16 h l'été, heure de Paris), ou à la
main depuis l'onglet Actions (« Run workflow », case « Essai » pour ne rien pousser).

**Ce qu'il fait** (`amont.py`, deux jobs) :

1. **verifier**, job sans aucun droit d'écriture ni jeton sur le disque, car il exécute le code de l'amont (`npm ci`, tests,
   build) : récupère `origin/main` et `upstream/main`, rien de neuf : s'arrête ; sinon essaie la fusion et lance les
   vérifications de la CI (`make check`, `reference-test`, `factory-test`, `amont-test`, `build`). Il rend un état (`a-jour`,
   `conflit`, `echec`, `ok`) et les deux commits jugés ;
2. **publier**, job avec le jeton, qui n'exécute que git et gh : refait la fusion des **mêmes** commits (s'ils ont bougé
   entre-temps, rien n'est publié, le passage suivant reprend), puis
   - `ok` : la fusion est poussée sur `main` du fork, puis chaque nouveau commit qui touche `src/pose/`, `src/pose3d/`, `src/analysis/`, `src/motion/`, `src/skills/` ou
     `tools/reference/` (tests et banc de pose `src/pose/bench/` exclus) devient une issue `factory` + `claude:ok` **à préparer**, avec un bloc de réglages
     (`branche: factory/amont-<commit>`, mode `tel`) : une session écrit la branche, la factory la passe au banc au créneau
     suivant et mesure son temps (#25) ; compte rendu en commentaire de #28 (une
     expérience que GitHub a refusé de créer y est listée, à créer à la main) ;
   - `conflit`, `echec`, ou push refusé : rien n'est poussé ; l'issue **« amont : conflit »** est ouverte, ou complétée si elle
     l'est déjà : une session fusionne alors à la main.

**Jamais chez l'auteur d'origine** : le remote `upstream` n'a pas d'adresse de push, et le script refuse un `origin` qui
pointerait vers lui. La factory ne fusionne toujours rien : le suivi fusionne seulement l'amont.

**Limites connues** :

- une nouveauté de l'amont qui modifie `.github/workflows/` ne peut pas être poussée avec le jeton du workflow (« Push refusé »
  dans l'issue de conflit) : elle se fusionne à la main ;
- un push fait avec ce jeton ne déclenche aucun workflow : ni la CI sur `main` (les mêmes vérifications ont tourné avant), ni
  le déploiement du Worker. Quand les commits touchent ce qu'il déploie (`worker/`, `src/skills/`, `src/i18n/`, `package*.json`),
  le compte rendu le dit : le relancer à la main après relecture. Il n'est pas relancé d'office : ce serait mettre en ligne du
  code d'un tiers sans relecture.

À la main : `make amont` essaie la fusion et lance les vérifications (`VERIFIER`, `make check` par défaut) sans rien écrire, puis
remet le dépôt sur la branche où il était (fichiers suivis non modifiés exigés). Pour publier, lancer le workflow.
Tests : `make amont-test` (bibliothèque standard seule, en intégration continue).
