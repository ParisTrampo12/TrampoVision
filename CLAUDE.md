# TrampoVision

## État courant

_Mis à jour le 2027-01-02_

- **Objectif** : la bonne figure nommée, vite, depuis un téléphone. Mesure : F1 des figures nommées contre les notes des coachs (#53).
- **En cours** :
  - Factory (`tools/factory/README.md`, `tools/nommage/README.md`) : **dernier retenu #85, 73,7/100** (notes importées le 28/12 ; #83 63,4, départ #66 57,6 ; les 73,7 du 25/12 sont d'un autre jeu), saltos 18/37, vrilles 8/23, calcul 0,86 fois la durée. **Chaîne native et nommage dans `main`** (#88, PR #89) ; l'appli en ligne garde ses règles.
  - Researcher (#60) : branches `factory/*` seules (contrôle `pre-push`) ; chaque essai attend `factory.py accorder` du pilote. Garde-fou saltos et vrilles (#73) : refus sous le plus haut d'un retenu du même jeu.
  - Notes : 65 sauts attendus (#79, website#238) tous notés ; le désaccord « Mal découpé » est tranché (website#243, salto retenu) et les notes importées le 28/12. Secondes notes demandées (website#211).
  - Ancien banc (#10) clos (65,6, #42). Amont (#28, workflow « Amont ») : fusion quotidienne, sinon issue « amont : conflit » ; mode ultra (#58) éteint, son modèle n'est pas hébergé par le club.
- **Prochaine étape** : essais jugés le 01/01 : #97 (76,8) refusé pour son seul temps, confirmé par une nouvelle mesure (1,40 et 1,22, 1 au plus ; témoin #85 1,17 et 1,09, poste lent : #98), #96 (75,3) et #95 (73,7) refusés ; **#100** (76,8, mêmes noms que #97, nommage plus court) **refusé lui aussi pour son seul temps**, confirmé la nuit du 02/01 contre #85 au même moment (0,84 puis 1,24 fois, 1,16 au plus ; poste chargé : #101). Essai privé depuis le téléphone, en ligne, à essayer par Nicolas (website#246) ; chaîne côté serveur (#54). Les 98 anciens fichiers avec position sont effacés du site (01/01, website#275).
- **Pièges et contraintes** :
  - **Serveur : décodage logiciel seulement**, jamais d'essai matériel (deux gels le 27/12, reproduit à l'essai le 28/12 : claude-ops#87 ; cause profonde inconnue). Tenu par `tools/factory/materiel.py` (#81, plantage de la garde corrigé : #86) ; une commande lancée à la main n'est pas bloquée.
  - Fork **public** : aucune vidéo, nom, chemin local ni lien privé ; jeux figés et résultats hors du dépôt. Ne jamais pousser chez l'auteur d'origine (`upstream`).
  - Export complet des notes = test scellé inclus : jamais dans les données de la factory, lu par le pilote seul. Une compétition porte plus de la moitié des sauts : entraînement seulement.
  - La factory ne fusionne rien ; le pilote fusionne si les seuils sont tenus et si le test scellé ne recule pas.
  - `yolox_s_humanart.onnx` hébergé par le club (`VITE_HUMANART_DETECTOR_URL`, #26). Version d'essai https://paristrampo12.com/trampovision/ (website#192), republiée à la main seulement (`trampovision-appli.yml` du dépôt website), depuis la branche `publication-rafraichir` : version du 15/12 plus le rafraîchissement (`src/refresh/`, #93, essai iPhone par Nicolas attendu), sans le mode ultra de `main` ; liens entre pages relatifs.

## Code style

- Formatting is Prettier (`.prettierrc.json`), linting is oxlint. CI runs `make check` and fails on any formatting drift.
- A project hook in `.claude/settings.json` runs Prettier on every file you edit or write. Do not hand-format.
- Before committing or opening a PR, run `make check` (typecheck, lint, format check, tests). If `format:check` fails, run `npm run format` and commit the result in the same commit, not as a separate "fix code style" commit.
- Generated or bulk-edited files (for example `docs/architecture.html`) are not covered by the per-edit hook when written through Bash. Run `npm run format` after such changes.
