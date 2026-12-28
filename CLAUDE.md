# TrampoVision

## État courant

_Mis à jour le 2026-12-28_

- **Objectif** : la bonne figure nommée, vite, depuis un téléphone. Mesure : F1 des figures nommées contre les notes des coachs (#53).
- **En cours** :
  - Factory (`tools/factory/README.md`, `tools/nommage/README.md`) : **départ 45,9 (#66, notes importées le 27/12), non comparable aux 73,7** ; saltos 2/23, vrilles 1/18. #70 (44,2) et #71 (46,7, il fallait +2) pas retenus, calcul à environ 1,5 fois la durée de la vidéo (maximum 1).
  - Researcher (#60) : branches `factory/*` seules (contrôle `pre-push`) ; chaque essai attend `factory.py accorder` du pilote. Garde-fou saltos et vrilles (#73) : refus sous le plus haut d'un retenu du même jeu.
  - Notes : 65 sauts attendus (#79, website#238) tous notés ; 1 désaccord « Mal découpé », que Nicolas tranchera sur la page (website#243, en cours). Secondes notes demandées (website#211).
  - Ancien banc (#10) clos (65,6, #42). Amont (#28, workflow « Amont ») : fusion quotidienne, sinon issue « amont : conflit » ; mode ultra (#58) éteint, son modèle n'est pas hébergé par le club.
- **Prochaine étape** : aucun désaccord à trancher (website#243), nouvel import, nouveau départ ; relire les essais ; chaîne native (#54, E1, E2, E5). Effacement des 98 anciens fichiers privés à décider (#77).
- **Pièges et contraintes** :
  - **Serveur : décodage logiciel seulement**, jamais d'essai matériel (deux gels le 27/12, cause probable non prouvée : #71). Tenu par `tools/factory/materiel.py` (#81, plantage de la garde corrigé : #86) ; passes suspendues (fichier `arret` de la recherche) jusqu'à relecture du pilote.
  - Fork **public** : aucune vidéo, nom, chemin local ni lien privé ; jeux figés et résultats hors du dépôt. Ne jamais pousser chez l'auteur d'origine (`upstream`).
  - Export complet des notes = test scellé inclus : jamais dans les données de la factory, lu par le pilote seul. Une compétition porte plus de la moitié des sauts : entraînement seulement.
  - La factory ne fusionne rien ; le pilote fusionne si les seuils sont tenus et si le test scellé ne recule pas.
  - `yolox_s_humanart.onnx` hébergé par le club (`VITE_HUMANART_DETECTOR_URL`, #26). Version d'essai https://paristrampo12.com/trampovision/ (website#192), republiée à la main seulement (`trampovision-appli.yml` du dépôt website) ; liens entre pages relatifs.

## Code style

- Formatting is Prettier (`.prettierrc.json`), linting is oxlint. CI runs `make check` and fails on any formatting drift.
- A project hook in `.claude/settings.json` runs Prettier on every file you edit or write. Do not hand-format.
- Before committing or opening a PR, run `make check` (typecheck, lint, format check, tests). If `format:check` fails, run `npm run format` and commit the result in the same commit, not as a separate "fix code style" commit.
- Generated or bulk-edited files (for example `docs/architecture.html`) are not covered by the per-edit hook when written through Bash. Run `npm run format` after such changes.
