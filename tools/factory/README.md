# Factory : une boucle d'expériences nocturne sur le banc

Chaque nuit, de 1 h à 7 h, le serveur passe au banc d'essai (`tools/reference/banc.py`, voir `tools/reference/README.md`)
les expériences en file, une à la fois, et écrit le matin une ligne de score dans l'issue de chacune. Des sessions Claude
préparent le code des expériences ; deux scripts sans IA (`nuit.ps1`, `factory.py`) tiennent le score. La factory ne
fusionne rien.

## Une expérience

Une issue ouverte avec les labels `factory` et `claude:ok`, dont le corps porte un bloc de réglages :

````
```factory
branche: factory/choix-sauteur-aqa
moteur: rtmpose-humanart
relecture: oui
```
````

- `branche` : la branche qui porte le code à essayer (`main` si absente). Elle part de `main`, ou de la branche du dernier
  retenu tant qu'il n'est pas fusionné (sinon le compte rendu prévient que l'écart mêle deux changements).
- `moteur`, `relecture` : ceux de `make banc` (par défaut `rtmpose-humanart` et `oui`).
- L'expérience est **prête** quand sa branche existe sur GitHub. Sinon elle est « à préparer » : une session Claude (issue
  `claude:ok`) écrit le code sur la branche et la pousse.

Le réglage d'une expérience se fait sur les vidéos de réglage du jeu, jamais sur les vidéos jugées.

## Une nuit (`nuit.ps1`)

1. Met à jour les outils de la factory (`git pull` du clone réservé, sur `main`).
2. Prend la première expérience prête (par numéro d'issue) qui n'est pas déjà passée au banc sur le même commit.
3. La lance seulement si elle peut finir avant 7 h (durée prévue : médiane des cinq derniers bancs réussis, 150 min au
   moins).
4. Attend qu'aucun calcul lourd ne tourne : pas de processus connu (`reference.py`, `base-eval`, `sports2d`, photo-cull…) et
   un processeur sous 40 % (la factory photo tourne dans WSL : seule la charge la voit), deux fois à 2 min d'écart.
5. Met le commit de l'expérience dans l'arbre de travail de la factory (`npm ci` si `package-lock.json` a changé) et lance le
   banc **de `main`** sur l'appli **de l'expérience** (`banc.py --racine`) : une expérience ne peut pas changer son juge.
6. Mesure la mémoire prise en plus pendant le banc (relevé chaque minute) : le budget mémoire se fixera sur ces mesures.
7. `factory.py fin` décide : **retenue** si le score gagne au moins 2 points sur le dernier retenu et qu'aucune composante ne
   recule de plus de 0,05. Une expérience retenue devient le dernier retenu, contre lequel les suivantes sont jugées.
8. Recommence tant qu'une autre expérience tient avant 7 h (une passe humanart prend environ 2 h : deux par nuit au plus).
9. `factory.py rapport` écrit dans chaque issue la ligne de score (score, écart, composantes, verdict, durée, mémoire ; jamais
   d'id de vidéo ni de chemin : le fork est public) et la passe en `statut:à-valider`. Deux écarts y figurent : contre le
   **dernier retenu**, qui décide (règle des 2 points, pour ne pas reculer), et contre la **version en prod** (`prod` de la
   configuration), qui donne le progrès réel sans jamais décider. Un commentaire qui échoue (réseau) est
   repris la nuit suivante.
10. Écrit le compte rendu de la nuit, `nuit-<date>.md` (passées au banc avec leurs deux écarts, en attente et pourquoi), hors du
    dépôt.

Un banc sans score (poste occupé ou mal monté, banc arrêté à 7 h 30, code en échec) repasse la nuit suivante ; à la deuxième
fois sur le même commit, il est rapporté comme échec et n'est plus relancé. Un nouveau commit sur la branche (ou retirer
`statut:à-valider`) remet l'expérience en file. Sans le score du dernier retenu, rien ne se lance.

## Installer (serveur)

La configuration et les résultats restent **hors du dépôt**. Un fichier JSON, par exemple :

```json
{
  "depot": "ParisTrampo12/TrampoVision",
  "donnees": "<dossier des résultats de la factory>",
  "copie": "<dossier synchronisé où copier score.md, score.json, resultat.json et nuit-<date>.md, facultatif>",
  "jeu": "<le jeu figé daté du banc, .json>",
  "python": "<python du venv de tools/reference/requirements.txt>",
  "champion_initial": "<score.json du dernier passage retenu avant la factory>",
  "prod": "<score.json de la version en prod sur le même jeu, facultatif>",
  "fin": "07:00",
  "duree_min": 150,
  "charge_max": 40
}
```

`prod` : le point de départ de la factory (décision du 10/12, #13) : la version en prod, moteur par défaut de l'appli
(`mediapipe`, sans relecture), mesurée sur le jeu de la factory. Sur le jeu `banc-2026-12-10-sauteurs` : **29,2/100**. Sur un
autre jeu, l'écart n'est pas affiché.

Facultatifs : `arbre` (l'arbre de travail des expériences, par défaut `.claude/worktrees/experience` du clone) et
`motif_occupe` (l'expression des processus qui comptent comme calcul lourd).

```powershell
git clone https://github.com/ParisTrampo12/TrampoVision.git <clone réservé à la factory>
cd <clone réservé à la factory>
pwsh tools/factory/nuit.ps1 -Config <config.json> -Essai          # montre la file et l'état du poste, ne lance rien
pwsh tools/factory/installer.ps1 -Config <config.json>           # tâche TrampoVision-factory, chaque jour à 1 h
pwsh tools/factory/installer.ps1 -Remove                         # la retirer
```

Le clone est réservé à la factory : les sessions de travail n'y touchent pas (il suit `main` tout seul). `gh` doit y être
connecté avec un compte qui peut commenter et étiqueter les issues du dépôt. Pour suspendre la factory sans la désinstaller,
créer un fichier `arret` dans le dossier des données ; le supprimer pour reprendre. Journal : `nuit.log` du même dossier.

**Changer de jeu** (un jeu corrigé est un nouveau jeu daté, règle du banc) : mettre le nouveau jeu dans `jeu`, rejuger sur lui
les analyses du dernier retenu (`make banc JEU=<nouveau jeu> OUT=<copie des analyses>`), mettre ce `score.json` dans
`champion_initial` et retirer `champion.json` ; de même pour la prod (`make banc JEU=<nouveau jeu> OUT=<copie des analyses
mediapipe>`, dans `prod`). Une expérience jugée sur un autre jeu que le dernier retenu n'est jamais
retenue (« pas comparable ») : deux juges différents, l'écart ne dirait rien du code.

Fichiers d'état (dans `donnees`) : `champion.json` (le dernier retenu), `faits.json` (expériences passées, par commit),
`essais.json` (bancs sans score, par commit), `a-rapporter.json` (lignes pas encore écrites), `durees.json` (durées des
bancs réussis).

Tests : `make factory-test` (bibliothèque standard seule, en intégration continue).
