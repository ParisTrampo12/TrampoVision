# TrampoVision

## État courant

_Mis à jour le 2026-12-20_

- **Objectif** : fiabiliser l'analyse des sauts (suivi du sauteur, vols, figures) en mesurant chaque changement sur un banc d'essai, avant de l'activer dans l'appli.
- **En cours** :
  - Moteur expérimental (détecteur HumanArt + rtmpose-humanart, pistes 1-2, #8 fusionnée) ; relecture des vols activée par défaut avec ce moteur (#12, #14 fusionnée). Le défaut de l'appli reste mediapipe.
  - Banc d'essai (#10, `make banc`) : score sur 100 sur un jeu figé. Prod (mediapipe) **29,2**, dernier retenu **65,6** (#42, rotation tirée de l'intérieur du vol, fusionnée le 14/12, PR #45 ; avant : 61,2 avec #36, PR #40) ; références du sauteur corrigées (#18, #19).
  - Factory (#13) en semaine 18 h-8 h et du vendredi 18 h au lundi 8 h (#24), en priorité basse sans blocage sur la charge (#22), une expérience à la fois ; les répétitions des déclencheurs ne tuent plus la passe (12/12). Non retenues : #16 (témoin, écart nul), #23 55,2, #30 54,2, #34 58,3, #37 57,5, #38 60,3, #41 62,2, #43 61,3 ; puis #47 à #49, passées au banc, aucune retenue (66,3, 65,7 et 60,8). Le temps de calcul compte dans la règle depuis le 15/12 (#50, `tools/factory/README.md`) : médiane temps d'analyse / durée de la vidéo, sur le serveur : 25,7 pour le dernier retenu, 5,5 pour la prod ; `but: vitesse` pour les expériences d'optimisation. Suivi publié dans un dépôt privé (#20).
  - Researcher automatique (#39, `tools/factory/recherche.py`, agent `factory-researcher`) : quand la file a moins de 2 expériences prêtes, une passe Claude prépare 2-3 expériences (issue + branche testée) et tient des findings publiés dans le dépôt privé du suivi ; 2 passes/jour au plus, hors créneau seulement à moins de 6 h du prochain, arrêt après 2 passes vides ; décisions de Nicolas du 14/12 : même compte GitHub que le serveur, compte Claude perso, relecture par le pilote. **Activé le 14/12** (PR #46) : toute expérience attend un accord du pilote pour le commit relu (`factory.py accorder`, fichier hors dépôt, `tools/factory/accords.py`), vérifié par la factory ; aucun accord ne compte pendant une passe.
  - Suivi de l'amont (#28, workflow « Amont », `tools/amont/`) : chaque jour à 14 h UTC, fusionne l'amont dans `main` si la fusion est propre et la CI verte ; sinon, issue « amont : conflit ». Les nouveautés de l'analyse entrent dans la file de la factory. Amont à jour le 11/12 (#29 RePoGen, #35 banc de pose et plan « third look »). Expériences : #30 (RePoGen, poids sous GPL-3.0), #34 (fusion de trois lectures, branche `factory/fusion-3-lectures`).
  - Clips de notation : plan de remplacement sans perdre de note (#17, `make notation-plan`) ; pistes ajoutées après coup aux sauts sans proposition (`make notation-pistes`, website#199) : fait le 14/12, 510 sauts sur 582 ont une piste en ligne (72 restent : sauts introuvables ou coupés).
  - Temps de traitement (#25, `docs/attente-telephone.md`) : temps par étape au banc et au classement ; calcul par s de vidéo prod 5,8 s, dernier retenu 20,6 s (60 % dans le détecteur HumanArt). Attente sur tel : facteur à mesurer sur iPhone par Nicolas. Budget fixé : attente au plus égale à la durée de la vidéo, si les mesures le permettent (#25) ; en suspens jusqu'à la mesure sur iPhone (19/12).
- **Prochaine étape** : suivre les propositions de vitesse du researcher (#50), et fixer le plafond mémoire (#13 ; banc humanart : 1,9 à 2,2 Go).
- **Pièges et contraintes** :
  - Fork **public** : aucune vidéo, nom, chemin local ni lien privé ; jeux figés, références et résultats de la factory restent hors du dépôt. Ne jamais pousser chez l'auteur d'origine (`upstream`).
  - `yolox_s_humanart.onnx` est hébergé par le club (`https://paristrampo12.com/assets/trampovision/models/`, workflow « TrampoVision : modèle » du dépôt website ; build : `VITE_HUMANART_DETECTOR_URL`, #26). Version d'essai du fork en ligne sur https://paristrampo12.com/trampovision/ (website#192) : défaut MediaPipe, moteur HumanArt dans les outils avancés ; republier un commit (simulation sans `envoyer=true`) : `gh workflow run trampovision-appli.yml -R ParisTrampo12/website -f ref=<commit> -f envoyer=true`, jamais automatiquement. Le lien « vision » du site reste sur l'appli de l'auteur d'origine. Liens entre pages relatifs (`./review.html`) : l'appli vit sous un sous-chemin.
  - Une expérience n'est retenue qu'à +2 points sans composante en recul de plus de 0,05 ni médiane du temps ralentie de plus de 20 % (vitesse : au moins 20 % plus rapide, 0,5 point perdu au plus sur le meilleur score atteint) ; le temps varie de 15 % avec la charge du poste ; la factory ne fusionne rien ; le pilote fusionne seul une expérience dans le fork si les seuils sont tenus (19/12).

## Code style

- Formatting is Prettier (`.prettierrc.json`), linting is oxlint. CI runs `make check` and fails on any formatting drift.
- A project hook in `.claude/settings.json` runs Prettier on every file you edit or write. Do not hand-format.
- Before committing or opening a PR, run `make check` (typecheck, lint, format check, tests). If `format:check` fails, run `npm run format` and commit the result in the same commit, not as a separate "fix code style" commit.
- Generated or bulk-edited files (for example `docs/architecture.html`) are not covered by the per-edit hook when written through Bash. Run `npm run format` after such changes.
