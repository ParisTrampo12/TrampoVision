# Factory : une boucle d'expériences sur le banc, hors des heures de travail

À chaque créneau (en semaine de 18 h à 8 h le lendemain, et du vendredi 18 h au lundi 8 h en continu ; décision du 11/12,
#24), le serveur passe au banc d'essai (`tools/reference/banc.py`, voir `tools/reference/README.md`) les expériences en
file, une à la fois, et écrit une ligne de score dans l'issue de chacune. Des sessions Claude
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
- `mode` : `tel` (par défaut, tout le calcul sur le téléphone) ou `serveur` (#25, `docs/attente-telephone.md`). Il est affiché
  avec le temps de calcul et l'attente estimée sur téléphone, dans l'issue et au classement ; il ne décide de rien.
- `but` : `justesse` (par défaut) ou `vitesse` (#50) : la règle qui juge l'expérience, voir « La règle de retenue ».
- L'expérience est **prête** quand sa branche existe sur GitHub. Sinon elle est « à préparer » : une session Claude (issue
  `claude:ok`) écrit le code sur la branche et la pousse.

Le réglage d'une expérience se fait sur les vidéos de réglage du jeu, jamais sur les vidéos jugées.

## La règle de retenue

Contre le dernier retenu, sur le même jeu :

- une expérience est retenue si le score gagne au moins 2 points et qu'aucune composante ne recule de plus de 0,05 ;
- une expérience qui ralentit la médiane de plus de 20 % n'est pas retenue, même avec +2 points ;
- une expérience d'optimisation (réglage `but: vitesse` dans le bloc factory) est retenue si elle accélère la médiane d'au
  moins 20 % sans perdre plus de 0,5 point ni faire reculer une composante de plus de 0,05. Les 0,5 point se comptent contre
  le **meilleur score atteint** par un retenu (`meilleur` de `champion.json`), pas contre le dernier retenu : d'une expérience
  de vitesse à l'autre, les pertes ne se cumulent pas. Le temps et les composantes restent comparés au dernier retenu.

La **médiane** est celle du rapport temps d'analyse / durée de la vidéo, vidéo par vidéo (conversion ffmpeg non comprise) ;
`score.json` la donne avec le pire (`rapport_temps`), et le commentaire de l'issue pour l'expérience, le dernier retenu et la
prod. Elle est **mesurée sur le serveur du banc, pas sur iPhone** : un repère, l'objectif restant une attente sur téléphone au
plus égale à la durée de la vidéo (rapport de 1, #25). Le
verdict compare les vidéos chronométrées des deux côtés. Sans temps mesuré d'un des deux côtés, la règle des points s'applique
seule (le verdict le dit), et une expérience de vitesse n'est pas retenue.

**Limite, le bruit du poste** : le banc tourne à côté d'autres calculs. Le même code a donné 22,88 puis 21,84 à deux passages
(#16), et des expériences qui ne touchaient ni au détecteur ni à la pose vont de 21,97 (#37) à 25,70 (#42, le dernier retenu au
15/12). Une version sans aucun changement peut donc paraître 15 % plus rapide que lui, d'où le seuil de 20 % : avant
d'activer une expérience de vitesse retenue de justesse, comparer la charge notée dans `nuit.log`.

Le chronomètre est dans l'appli et `scripts/base-eval.ts` de la **branche** : à la relecture, vérifier qu'une expérience n'y
touche pas. Le bloc de l'issue (`but` compris) n'est pas couvert par l'accord, qui porte sur le commit.

## Un créneau (`nuit.ps1`)

Les créneaux sont dans la configuration (`creneaux`) :

| créneau       | début | fin              | bilans                             |
| ------------- | ----- | ---------------- | ---------------------------------- |
| lundi à jeudi | 18 h  | 8 h le lendemain | compte rendu à la fin              |
| vendredi      | 18 h  | lundi 8 h        | samedi et dimanche à 8 h, puis fin |

La tâche planifiée part au début de chaque créneau, puis repasse chaque heure jusqu'à sa fin (week-end compris) et à
l'ouverture de session. Une seule passe tourne à la fois (`IgnoreNew`). Une passe hors créneau ou dans un créneau déjà fini
s'arrête aussitôt ; une passe dans un créneau en cours qu'aucune n'a fini (redémarrage du poste, erreur) le **reprend** :
l'état du créneau (`creneau.json` des données) garde ce qui est passé au banc et les bilans déjà faits.
Les répétitions des déclencheurs n'arrêtent pas la passe à leur fin (`StopAtDurationEnd` à faux) : sinon le planificateur
tue la passe en cours (0x41306) peu après la fin de la répétition du vendredi, le samedi matin, ou à 8 h en semaine (#13).

1. Met à jour les outils de la factory (`git pull` du clone réservé, sur `main`), puis avant chaque expérience.
2. Prend la première expérience prête (par numéro d'issue) qui n'est pas déjà passée au banc sur le même commit.
3. La lance seulement si elle peut finir avant la fin du créneau (durée prévue : médiane des cinq derniers bancs réussis,
   150 min au moins).
4. Attend qu'aucun calcul lourd connu ne tourne (`reference.py`, `banc.py`, `base-eval`, `sports2d`, photo-cull…) et qu'il
   reste au moins 4 Go de mémoire libre, deux fois à 2 min d'écart. **La charge du processeur ne bloque plus** (décision du
   11/12, #22) : la factory tourne en même temps que la factory photo (dans WSL), en **priorité basse** (`BelowNormal`, posée
   sur `nuit.ps1` et héritée par git, npm, le banc, node et le navigateur ; revérifiée chaque minute pendant le banc). Un
   démarrage avec le processeur au-dessus de `charge_max` (40 %) est noté dans `nuit.log` avec la charge relevée. La charge
   est le temps processeur réel du poste (`GetSystemTimes`) : `Win32_Processor.LoadPercentage` affichait 70-90 % pour 15-25 %
   réels. Au début de chaque nuit, et quand la charge dépasse `charge_max` (au démarrage d'une expérience, puis pendant le banc
   une fois par heure au plus), `nuit.log` reçoit les 5 processus les plus gourmands et, si `vmmemWSL` en est, le haut de
   `top` de chaque distribution WSL active : de quoi trouver la cause d'une charge haute.
5. Met le commit de l'expérience dans l'arbre de travail de la factory (`npm ci` si `package-lock.json` a changé) et lance le
   banc **de `main`** sur l'appli **de l'expérience** (`banc.py --racine`) : une expérience ne peut pas changer son juge.
6. Mesure la mémoire du banc lui-même (somme de son arbre de processus : python, node, navigateur ; relevé chaque minute), pas
   celle du poste où tourne la factory photo : le budget mémoire se fixera sur ces mesures. Deux causes tiennent au **poste**,
   pas à l'expérience : l'expérience repasse après la pause (`pause_min`) sans compter comme essai
   (`factory.py fin --poste`), trois passages au plus sur le même commit ; au-delà, elle est traitée comme les autres (verdict, ou
   essai compté puis échec rapporté) :
   - la mémoire libre du poste tombe sous 1,5 Go alors que le banc lui-même reste sous `memoire_banc_max_go` (8 Go) : le banc
     est arrêté plutôt que de faire tomber la factory photo (au-dessus du budget, c'est l'expérience : essai compté) ;
   - le reste du poste (hors du banc) a pris plus de `charge_max` du processeur pendant le banc et l'appli a laissé plus de
     vidéos non analysées que le dernier retenu, sur le même jeu (son délai de 30 min par vidéo a pu tomber) : pas de verdict.
7. `factory.py fin` décide (« La règle de retenue », plus haut). Une expérience retenue devient le dernier retenu, contre lequel les suivantes sont jugées.
8. Recommence tant qu'une autre expérience tient avant la fin du créneau (une passe humanart prend environ 2 h : six par nuit
   de semaine, une trentaine par week-end au plus). Sans expérience prête, ou après un banc sans verdict (poste, code), la
   factory réessaie après une pause (`pause_min`, 120 min) tant que le créneau laisse le temps d'un banc : une expérience
   préparée le samedi passe le samedi.
9. `factory.py rapport` écrit dans chaque issue la ligne de score (score, écart, composantes, verdict, durée, mémoire ; jamais
   d'id de vidéo ni de chemin : le fork est public) et la passe en `statut:à-valider`. Deux écarts y figurent : contre le
   **dernier retenu**, qui décide (règle des 2 points, pour ne pas reculer), et contre la **version en prod** (`prod` de la
   configuration), qui donne le progrès réel sans jamais décider. Un commentaire qui échoue (réseau) est
   repris au passage suivant.
10. Écrit le compte rendu du créneau, `nuit-<date du début>.md` (passées au banc depuis le début du créneau avec leurs deux
    écarts, en attente et pourquoi), hors du dépôt : à la fin du créneau, et chaque matin du week-end à 8 h (bilan
    intermédiaire, à 8 h, ou à la fin du banc en cours : rapport et publication ne se font jamais pendant un banc).
11. Publie le suivi (après chaque expérience, à chaque bilan du matin et à la fin du créneau, voir plus bas) : une entrée
    `run: nuit` du journal par période, depuis le bilan précédent.

## Le suivi (`factory.py publier`, #20)

Le suivi de la factory est publié au format de photo-factory, pour la page Factory du tableau de bord, dans un dépôt **privé**
(`publication` de la configuration), **jamais dans ce fork public** : le script refuse le dépôt de la factory, tout dépôt que
`gh` ne voit pas privé et un clone qui pointe ailleurs. La factory en est le
seul rédacteur : chaque passage réécrit tout depuis l'état des données, si bien qu'une publication manquée (réseau) est rattrapée
par la suivante.

| fichier                      | contenu                                                                                                                                                                                                                                              |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `tester/leaderboard.md`      | le classement du problème courant, meilleur en tête ; l'en-tête porte son hash (nom du jeu et poids). Avec le score : le mode, le calcul par s de vidéo et l'attente estimée sur tel (#25, `docs/attente-telephone.md`), qui ne changent pas l'ordre |
| `tester/scores.jsonl`        | une ligne par mesure : expériences (`#<issue>/<commit>`), prod (`prod/mediapipe`), départ (`retenu/…`)                                                                                                                                               |
| `clock/log.jsonl`            | une ligne par banc (`run: banc`, verdict dans `outcome`) et par nuit (`run: nuit`) ; `at` en est le début                                                                                                                                            |
| `research-agent/findings.md` | les findings du researcher (#39), quand il y en a                                                                                                                                                                                                    |
| `clock/stopped`              | présent quand le fichier `arret` des données existe                                                                                                                                                                                                  |

Ici le score est sur 100 et **plus haut = mieux** (la factory photo mesure une erreur : plus bas = mieux). Le dernier retenu est
marqué « dernier retenu » dans `what`. Seuls des scores, des titres d'issues, des commits et des dates sortent : ni vidéo, ni
image, ni nom, ni chemin (un chemin dans un message d'erreur est remplacé par `<chemin>`). En essai (`nuit.ps1 -Essai`), la
publication montre ce qui changerait sans rien pousser. git ne demande jamais d'identifiants (il échoue, et la nuit continue) et n'attend jamais plus de 5 min.

Un banc sans score (poste occupé ou mal monté, banc arrêté 30 min après la fin du créneau, code en échec) repasse après la
pause, dans le même créneau s'il en reste le temps ; à la deuxième fois sur le même commit, il est rapporté comme échec et
n'est plus relancé. Un nouveau commit sur la branche (ou retirer
`statut:à-valider`) remet l'expérience en file. Sans le score du dernier retenu, rien ne se lance.

## Le researcher (`recherche.py`, #39)

Sans lui, la file ne se remplit que par des sessions lancées à la main, et la factory s'est retrouvée à vide deux fois le
week-end du 12/12. Le researcher est une session Claude sans surveillance (agent `factory-researcher`,
`.claude/agents/factory-researcher.md`, sur le modèle du research-agent de photo-factory) qui part seule quand la file a
moins de `seuil` expériences prêtes (pas encore passées au banc sur le commit de leur branche). Une passe :

1. relit les derniers résultats de la factory et les composantes faibles du dernier retenu, vidéo par vidéo ;
2. fait une revue d'erreurs sur le jeu du banc, une question par passe ;
3. regarde l'amont (nouveautés de l'auteur d'origine pas encore essayées, suivi quotidien #28) et la littérature ;
4. prépare `a_preparer` expériences, une idée chacune : branche `factory/<nom>` testée (`make check`) et poussée sur le fork,
   issue `factory` + `recherche` avec son bloc de réglages. Au moins une vise la vitesse (`but: vitesse`) tant que le rapport
   médian temps d'analyse / durée de la vidéo du dernier retenu dépasse 1 (#50). Elle ne fusionne rien et ne touche pas au juge ;
5. réécrit les **findings** (`recherche/findings.md` des données, hors du dépôt) : questions pour Nicolas en tête, où en est la
   factory, où se perd le score, expériences essayées, genres écartés, pistes ouvertes, sources. Ils sont publiés dans le
   dépôt privé du suivi (`research-agent/findings.md`) au passage suivant de `factory.py publier` ; le pilote les relève là.

**Relecture par le pilote (par défaut, décisions de Nicolas du 14/12).** Une session sans surveillance qui lit le web et pousse
du code que le serveur exécute peut être détournée par une page piégée. Quand le researcher est actif (`actif` à vrai,
`file_auto` à faux), **toute** expérience n'entre en file qu'avec un **accord du relecteur**, la session
`Trampo - Pilotage - srv` (`recherche.relecteur`), pour le commit exact qu'il a relu : les propositions du researcher (label
`recherche`) comme les autres, car la passe utilise le même compte GitHub que les humains et pourrait ouvrir une issue sans ce
label ou pousser sur la branche d'une autre expérience. Avec `file_auto` à vrai, le researcher pose `claude:ok` lui-même et
rien n'est relu. Les propositions en attente de relecture comptent avec la file : tant qu'il y en a assez, aucune passe ne
repart.

L'accord est rangé hors du dépôt, dans `accords.json` des données (`tools/factory/accords.py`), et la factory le vérifie
elle-même : `factory.py file` ne prend une expérience que si un accord porte sur son numéro **et** sur le commit actuel de sa
branche (une branche poussée après l'accord est à relire). Le relecteur, après avoir relu le diff de la branche, lance depuis
sa session :

```powershell
python <clone de la factory>/tools/factory/factory.py accorder --config <config.json> --issue <N> --commit <sha complet relu>
```

La commande refuse si le processus ne descend pas de la session du relecteur ouverte sur le poste (fichier de session de
Claude Code à ce nom, dont l'heure de création est celle du processus), si une passe de recherche tourne, si un autre accord est en cours, si l'issue n'est pas une expérience ouverte ou si la branche n'est plus au commit
relu ; sinon elle écrit l'accord, pose `claude:ok` et une ligne dans l'issue. Aucune passe ne démarre pendant un accord.

Au début de chaque passe, `recherche.py` garde une copie du fichier des accords (`recherche/accords-avant-passe.json`, et en
mémoire) ; pendant la passe, aucun accord ne compte : les expériences attendent sa fin. La passe tourne dans un objet tâche
Windows : tout ce qu'elle a lancé est arrêté à sa fin. Le fichier est alors comparé à la copie ; s'il a changé (ou, si la passe a été tuée, au prochain `factory.py file`, `accorder` ou passage du researcher), il est remis tel qu'avant, la version modifiée gardée à part
(`accords-modifies-pendant-passe-<date>.json`) et le researcher arrêté (`recherche/arret`). Une fois `accords.json` créé, la
garde reste en place même si le researcher est désactivé (une passe d'alors a pu ouvrir une issue sans le label
`recherche`) : la lever demande de retirer ce fichier à la main. **Reste ouvert** : sur le même compte Windows, une passe
tuée après avoir effacé aussi le verrou et la copie, ou qui forge un fichier de session, passerait ces gardes ; et le compte
GitHub de la passe peut pousser sur `main` (une protection de `main` le fermerait). La relecture du diff par le pilote reste
la vraie barrière.

Quand une passe part (`recherche.py doit` le dit sans rien lancer) :

| règle             | réglage (`recherche` de la config) | défaut                                                                                                 |
| ----------------- | ---------------------------------- | ------------------------------------------------------------------------------------------------------ |
| file trop courte  | `seuil`                            | moins de 2 expériences prêtes ou à relire                                                              |
| une à la fois     | verrou + tâche `IgnoreNew`         | une passe morte (redémarrage) ne bloque plus                                                           |
| plafond par jour  | `max_par_jour`                     | 2 passes commencées par jour                                                                           |
| écart minimal     | `ecart_min_h`                      | 2 h entre deux débuts                                                                                  |
| hors créneau      | `avance_h`                         | seulement si le prochain créneau commence dans les 6 h                                                 |
| durée             | `duree_max_min`                    | 240 min, puis la session et ses enfants sont arrêtés                                                   |
| deux passes vides | `recherche/arret` des données      | deux passes vides de suite : arrêt jusqu'à ce qu'un humain retire le fichier ; une panne ne compte pas |

Une passe **réussit** quand au moins une issue `factory` ouverte pendant la passe a sa branche sur GitHub (même déjà passée au
banc ou en attente de relecture) ; finie sans cela, elle est **vide** ; erreur, délai dépassé ou GitHub injoignable,
**échec** (compté dans le plafond du jour, pas dans l'arrêt). Chaque passe écrit une ligne `run: research-agent` dans le journal
(publié en `clock/log.jsonl`) et son journal complet dans `recherche/passe-<date>.log` des données. Le fichier `arret` de la
factory suspend aussi le researcher.

Réglages (facultatifs sauf `actif`) :

```json
"recherche": {
  "actif": true,
  "file_auto": false,
  "relecteur": "Trampo - Pilotage - srv",
  "env": {},
  "seuil": 2,
  "a_preparer": 3,
  "max_par_jour": 2,
  "ecart_min_h": 2,
  "avance_h": 6,
  "duree_max_min": 240,
  "commande": ["claude"],
  "modele": null,
  "permissions": "bypassPermissions",
  "arbre": null
}
```

`commande` : Claude Code tel qu'il se lance sur le poste (connecté au compte qui paie les passes) ; `modele` : sinon celui de
l'agent (opus) ; `arbre` : l'arbre de travail de la passe, par défaut `.claude/worktrees/recherche` du clone de la factory,
remis sur `origin/main` à chaque passe. La session tourne en priorité basse, sans demande d'autorisation (personne ne
répondrait) : `gh` et git doivent pouvoir créer des issues et pousser des branches sur le fork, jamais chez l'auteur d'origine
(`upstream` sans adresse de poussée).

```powershell
pwsh tools/factory/installer.ps1 -Config <config.json>                                  # inscrit aussi TrampoVision-factory-recherche si recherche.actif
python tools/factory/recherche.py doit --config <config.json>                           # faut-il une passe maintenant ? ne lance rien
python tools/factory/recherche.py passe --config <config.json>                          # une passe si elle est due (ce que fait la tâche)
```

Sans `recherche.actif` à vrai, `installer.ps1` retire la tâche du researcher : la factory tourne comme avant.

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
  "creneaux": { "debut": "18:00", "fin": "08:00", "week_end_continu": true },
  "pause_min": 120,
  "duree_min": 150,
  "charge_max": 40,
  "memoire_libre_min_go": 4,
  "memoire_libre_arret_go": 1.5,
  "memoire_banc_max_go": 8,
  "priorite": "BelowNormal",
  "publication": "ParisTrampo12/trampovision-factory"
}
```

`creneaux` : début et fin de chaque créneau (heure locale du poste ; la fin est le lendemain), et `week_end_continu` : le
créneau du vendredi court jusqu'au lundi. Valeurs par défaut : celles de l'exemple. L'ancienne clé `fin` n'est plus lue (un
avertissement le note dans `nuit.log`). Après un changement de `creneaux`, relancer `installer.ps1` pour les déclencheurs.

`prod` : le point de départ de la factory (décision du 10/12, #13) : la version en prod, moteur par défaut de l'appli
(`mediapipe`, sans relecture), mesurée sur le jeu de la factory. Sur le jeu `banc-2026-12-10-sauteurs` : **29,2/100**. Sur un
autre jeu, l'écart n'est pas affiché.

Facultatifs : `arbre` (l'arbre de travail des expériences, par défaut `.claude/worktrees/experience` du clone),
`motif_occupe` (les calculs lourds connus : ils n'empêchent pas de démarrer, le banc tourne à côté d'eux en priorité basse
et le note), `motif_exclusif` (un autre banc : un python qui exécute `banc.py` ou `reference.py` ; lui seul fait attendre, au
plus `attente_max_min`, 120 min par défaut ; le manque de mémoire fait toujours attendre), `charge_max` (seuil au-delà duquel un
démarrage est noté, sans bloquer), `memoire_libre_min_go` et `memoire_libre_arret_go` (garde-fous de mémoire, 4 et 1,5 Go
par défaut), `memoire_banc_max_go` (8 Go), `priorite` (`BelowNormal` par défaut, ou `Idle`), `publication` (le dépôt privé du suivi ; sans lui,
rien n'est publié) et `publication_clone` (son clone, par défaut `publication` dans les données).

```powershell
git clone https://github.com/ParisTrampo12/TrampoVision.git <clone réservé à la factory>
cd <clone réservé à la factory>
pwsh tools/factory/nuit.ps1 -Config <config.json> -Essai          # montre la file et l'état du poste, ne lance rien
pwsh tools/factory/installer.ps1 -Config <config.json>           # tâche TrampoVision-factory, aux créneaux de la config
pwsh tools/factory/installer.ps1 -Remove                         # la retirer
pwsh tools/factory/test_garde.ps1                                # tests de la garde de démarrage (Occupe, Attendre)
```

Le clone est réservé à la factory : les sessions de travail n'y touchent pas (il suit `main` tout seul). `gh` doit y être
connecté avec un compte qui peut commenter et étiqueter les issues du dépôt. Pour suspendre la factory sans la désinstaller,
créer un fichier `arret` dans le dossier des données (pris en compte entre deux bancs, même au milieu d'un créneau) ; le
supprimer pour reprendre (la passe suivante, dans l'heure, reprend le créneau en cours). Journal : `nuit.log` du même dossier.

**Changer de jeu** (un jeu corrigé est un nouveau jeu daté, règle du banc) : mettre le nouveau jeu dans `jeu`, rejuger sur lui
les analyses du dernier retenu (`make banc JEU=<nouveau jeu> OUT=<copie des analyses>`), mettre ce `score.json` dans
`champion_initial` et retirer `champion.json` ; de même pour la prod (`make banc JEU=<nouveau jeu> OUT=<copie des analyses
mediapipe>`, dans `prod`). Une expérience jugée sur un autre jeu que le dernier retenu n'est jamais
retenue (« pas comparable ») : deux juges différents, l'écart ne dirait rien du code.

Fichiers d'état (dans `donnees`) : `recherche/` (le researcher : `findings.md`, `etat.json`, `verrou.json`, `arret`,
journaux des passes), `creneau.json` (le créneau en cours : passées au banc, bilans faits, fini), `champion.json` (le dernier retenu), `faits.json` (expériences passées, par commit),
`essais.json` (bancs sans score, par commit), `a-rapporter.json` (lignes pas encore écrites), `durees.json` (durées des
bancs réussis), `journal.jsonl` (bancs et nuits, publié en `clock/log.jsonl`), `publication/` (le clone du dépôt de suivi).

Tests : `make factory-test` (bibliothèque standard seule, en intégration continue).
