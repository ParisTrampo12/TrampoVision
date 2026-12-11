# Suivi de l'amont (#28)

Le fork suit chaque jour le dépôt d'origine (`upstream`) : ses nouveautés arrivent dans `main` avant le créneau de la factory
(18 h), et celles qui touchent l'analyse deviennent des expériences de la factory.

**Quand** : workflow `.github/workflows/amont.yml`, chaque jour à 14 h UTC (15 h l'hiver, 16 h l'été, heure de Paris), ou à la
main depuis l'onglet Actions (« Run workflow », case « Essai » pour ne rien pousser).

**Ce qu'il fait** (`amont.py`) :

1. récupère `upstream/main` et liste les commits absents du fork ; rien de neuf : s'arrête sans rien écrire ;
2. fusionne, puis lance les vérifications de la CI (`make check`, `reference-test`, `factory-test`, `amont-test`, `build`) ;
3. fusion propre et vérifications vertes : pousse sur `main` du fork ; sinon (conflit, échec, push refusé) ne pousse rien et
   ouvre l'issue **« amont : conflit »**, ou la complète si elle est déjà ouverte : une session fusionne alors à la main ;
4. chaque nouveau commit qui touche `src/pose/`, `src/pose3d/`, `src/analysis/`, `src/motion/`, `src/skills/` ou
   `tools/reference/` (tests exclus) devient une issue `factory` + `claude:ok` **à préparer**, avec un bloc de réglages
   (`branche: factory/amont-<commit>`, mode `tel`) : une session écrit la branche, la factory la passe au banc au créneau
   suivant et mesure son temps (#25) ;
5. rend compte en commentaire de #28.

**Jamais chez l'auteur d'origine** : le remote `upstream` n'a pas d'adresse de push, et le script refuse un `origin` qui
pointerait vers lui. La factory ne fusionne toujours rien : le suivi fusionne seulement l'amont.

**Limite connue** : une nouveauté de l'amont qui modifie `.github/workflows/` ne peut pas être poussée avec le jeton du workflow
(« Push refusé » dans l'issue de conflit) : elle se fusionne à la main.

À la main : `make amont` (essai : fusion en local, écritures affichées), `make amont POUSSER=1 VERIFIER="make check"`.
Tests : `make amont-test` (bibliothèque standard seule, en intégration continue).
