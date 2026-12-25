# TrampoVision

## État courant

_Mis à jour le 2026-12-25_

- **Objectif** : la bonne figure nommée, vite, utilisable depuis un téléphone (connecté si besoin). Mesure : F1 des figures nommées contre les notes des coachs (#53, demande de Nicolas du 23/12).
- **En cours** :
  - **Nouvelle factory (#53, PR #55 fusionnée et en service le 23/12, mesure de départ faite, #57)** : juge des figures nommées, jeux par séance avec test scellé, règle de retenue par rééchantillonnage, étages `nommage` et `amont` ; l'ancien banc ne sert plus que de garde-fou (partie club). Tout est dans `tools/factory/README.md` et `tools/nommage/README.md`.
  - Mesure de départ refaite le 24/12 après la fusion #59 : 58,1, prédictions identiques, la référence reste celle de #57 (#60).
  - Researcher **actif depuis le 25/12** (#60) : il envoie ses branches `factory/*`, et elles seules (contrôle `pre-push` du clone, `tools/factory/envoi.py` ; `main` ni écrasable ni supprimable sur GitHub). Première piste : l'enchaînement entier (#54). Chaque essai attend la relecture du pilote (`factory.py accorder`).
  - Lot de sauts avec rotation (#56) en ligne depuis le 24/12, secondes notes demandées (website#211) : notes des coachs attendues. Lot des sauts jamais notés (#69) : 70 sauts prêts le 25/12, pas envoyé, accord de Nicolas attendu.
  - Deux branches d'essai envoyées le 25/12 vers 3 h, à relire par le pilote : `factory/enchainement-entier` (#54), `factory/classifieur-facteurs` (#53).
  - Ancien banc (#10, `make banc`) : dernier retenu 65,6 (#42), prod mediapipe 29,2 ; détail et non retenues dans #13 et les issues `factory`.
  - Suivi de l'amont (#28, workflow « Amont ») : fusion quotidienne dans `main` si propre et CI verte, sinon issue « amont : conflit ». Mode ultra de l'amont (#58) : éteint par défaut, ordinateur seulement ; son modèle RTMPose-x n'est pas hébergé par le club, l'allumer sur la version d'essai donne une erreur.
- **Prochaine étape** : relire les essais du researcher (#60), puis E1, E2 et E5 (chaîne native sur serveur, absente aujourd'hui, #54).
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
