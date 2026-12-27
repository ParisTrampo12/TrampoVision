# TrampoVision

## État courant

_Mis à jour le 2026-12-27_

- **Objectif** : la bonne figure nommée, vite, utilisable depuis un téléphone (connecté si besoin). Mesure : F1 des figures nommées contre les notes des coachs (#53, demande de Nicolas du 23/12).
- **En cours** :
  - **Nouvelle factory (#53, PR #55 fusionnée et en service le 23/12, mesure de départ 58,1, #57 et #60)** : juge des figures nommées, jeux par séance avec test scellé, règle de retenue par rééchantillonnage, étages `nommage` et `amont` ; l'ancien banc ne sert plus que de garde-fou (partie club). Tout est dans `tools/factory/README.md` et `tools/nommage/README.md`.
  - Researcher **actif depuis le 25/12** (#60) : il envoie ses branches `factory/*`, et elles seules (contrôle `pre-push` du clone, `tools/factory/envoi.py` ; `main` ni écrasable ni supprimable sur GitHub). Première piste : l'enchaînement entier (#54). Chaque essai attend la relecture du pilote (`factory.py accorder`).
  - Lot de sauts avec rotation (#56) en ligne depuis le 24/12, secondes notes demandées (website#211) : notes des coachs attendues. Lot des sauts jamais notés (#69) : 70 sauts en ligne le 25/12 (website#215), tous notés le 26/12. Lot de 27 figures simples en ligne le 27/12 (#75). Sauts du réglage jamais notés (#79) : lot de 47 prêt le 27/12, envoi à accorder par Nicolas ; 18 autres sont déjà en ligne sans note.
  - Essais (25-26/12) : meilleur #66, 73,7 (départ 58,1), mais saltos 1/19 et vrilles 1/12 ; #64, #65, #67, #72 pas retenus ; #70 (remplace #68) et #71 attendent l'import des notes.
  - **Garde-fou saltos et vrilles en service depuis le 26/12 (#73, PR #74)** : un essai sous le plus haut d'un retenu du même jeu (4/19 et 4/12, #63) est refusé, même si son F1 monte.
  - Ancien banc (#10) : clos, dernier retenu 65,6 (#42) ; détail dans #13.
  - Suivi de l'amont (#28, workflow « Amont ») : fusion quotidienne dans `main` si propre et CI verte, sinon issue « amont : conflit ». Mode ultra de l'amont (#58) : éteint par défaut, ordinateur seulement ; son modèle RTMPose-x n'est pas hébergé par le club, l'allumer sur la version d'essai donne une erreur.
- **Prochaine étape** : relire chaque nouvel essai du researcher (#60) ; E1, E2 et E5 ; chaîne native sur serveur (#54) : premier essai (#65) pas retenu ; **import des notes (#75, PR #76)** : répartition prévue, figures simples et essai à blanc en service, ordre dans `tools/factory/README.md` ; analyses des 144 vidéos faites et reconnues ; import fait par le pilote le 27/12 ; un nouvel import suivra les notes de #79. Clips sans métadonnées (#77) : 27 envoyés et 98 remplacés en ligne le 27/12, 0 position GPS restante (website#232) ; effacement des 98 anciens fichiers privés à décider.
- **Pièges et contraintes** :
  - Fork **public** : aucune vidéo, nom, chemin local ni lien privé ; jeux figés, références et résultats de la factory restent hors du dépôt. Ne jamais pousser chez l'auteur d'origine (`upstream`).
  - `yolox_s_humanart.onnx` est hébergé par le club (`https://paristrampo12.com/assets/trampovision/models/`, workflow « TrampoVision : modèle » du dépôt website ; build : `VITE_HUMANART_DETECTOR_URL`, #26). Version d'essai du fork en ligne sur https://paristrampo12.com/trampovision/ (website#192) : défaut MediaPipe, moteur HumanArt dans les outils avancés ; republier un commit (simulation sans `envoyer=true`) : `gh workflow run trampovision-appli.yml -R ParisTrampo12/website -f ref=<commit> -f envoyer=true`, jamais automatiquement. Le lien « vision » du site reste sur l'appli de l'auteur d'origine. Liens entre pages relatifs (`./review.html`) : l'appli vit sous un sous-chemin.
  - Notes des coachs : l'export complet contient le test scellé ; jamais dans les données de la factory, jamais lu par une session autre que le pilote.
  - Les notes viennent de 10 séances, dont une compétition qui porte plus de la moitié des sauts : elle ne sert qu'à entraîner tant qu'il n'y a pas de code d'athlète, et le test scellé reste petit.
  - La factory ne fusionne rien ; le pilote fusionne seul une expérience dans le fork si les seuils sont tenus (19/12) et si le test scellé ne recule pas.

## Code style

- Formatting is Prettier (`.prettierrc.json`), linting is oxlint. CI runs `make check` and fails on any formatting drift.
- A project hook in `.claude/settings.json` runs Prettier on every file you edit or write. Do not hand-format.
- Before committing or opening a PR, run `make check` (typecheck, lint, format check, tests). If `format:check` fails, run `npm run format` and commit the result in the same commit, not as a separate "fix code style" commit.
- Generated or bulk-edited files (for example `docs/architecture.html`) are not covered by the per-edit hook when written through Bash. Run `npm run format` after such changes.
