# Factory : une boucle d'expériences sur les figures nommées, hors des heures de travail

La factory optimise ce qui est demandé : **la bonne figure nommée, vite, utilisable depuis un téléphone** (#53). À chaque créneau
(en semaine de 18 h à 8 h le lendemain, et du vendredi 18 h au lundi 8 h en continu ; décision du 11/12, #24), le serveur juge les
expériences en file, une à la fois, et écrit une ligne de score dans l'issue de chacune. Des sessions Claude préparent le code des
expériences ; des scripts sans IA (`nuit.ps1`, `factory.py`, `juge.py`) tiennent le score. La factory ne fusionne rien.

## Une expérience

Une issue ouverte avec les labels `factory` et `claude:ok`, dont le corps porte un bloc de réglages :

````
```factory
branche: factory/classifieur-facteurs
etage: nommage
```
````

- `branche` : la branche qui porte le code à essayer (`main` si absente). Elle part de `main`, ou de la branche du dernier
  retenu tant qu'il n'est pas fusionné (sinon le compte rendu prévient que l'écart mêle deux changements).
- `etage`, **obligatoire** :

  | étage     | ce qui change                                                                         | un passage       |
  | --------- | ------------------------------------------------------------------------------------- | ---------------- |
  | `nommage` | classifieur, traits, décodage de la série ; les poses sont relues d'un cache          | court            |
  | `amont`   | détecteur, suivi, pose, découpage ; les poses sont recalculées en natif, puis nommées | plusieurs heures |

- `but` : `justesse` (par défaut) ou `vitesse` (étage `amont` seulement) : la règle qui juge l'expérience, plus bas.
- L'expérience est **prête** quand sa branche existe sur GitHub. Sinon elle est « à préparer » : une session Claude (issue
  `claude:ok`) écrit le code sur la branche et la pousse. Ce que la branche fournit : `tools/nommage/README.md`.

Une issue d'avant #53 (bloc sans `etage`) n'est pas lancée : la file le signale.

## La mesure : F1 des figures nommées (`figures.py`)

Contre les notes des coachs (page Notation du site), sur des vidéos que l'expérience n'a pas vues :

- un saut noté est **retrouvé** si la chaîne rend un saut dont le sommet est à 0,3 s au plus, un pour un ;
- la figure est **juste** si quarts de salto, sens, demi-vrilles et position sont identiques, ou si c'est la même figure simple
  (assis, ventre, dos, écart…) ;
- rappel = figures justes / figures notées ; précision = figures justes / sauts rendus ; **F1** des deux, sur 100 ;
- un extrait noté « raté / pas un saut » sort des figures notées, et compte comme un saut en trop s'il est rendu ;
- plusieurs notes sur un saut : l'avis le plus donné. À égalité, ou sans figure complète, l'extrait est neutre et ne compte nulle part.

À côté, **sans décider** seuls : top 3, justesse par étage, sous-ensembles « avec salto » (¾ de salto au moins) et « avec
vrille », effectifs, intervalle à 95 %.

**Limite connue** : la page de notation ne montre que les sauts qu'un moteur avait découpés. Un vrai saut jamais noté, rendu par
une meilleure chaîne, compte comme un saut en trop. Le compte rendu donne leur nombre (« sans note en face ») : s'il monte, il faut
faire noter ces sauts, pas conclure à un recul.

## Les jeux, sans fuite (`jeux.py`)

| jeu            | part visée | qui le lit                                                                        |
| -------------- | ---------- | --------------------------------------------------------------------------------- |
| `entrainement` | 25 %       | les expériences pour apprendre, le researcher pour régler et regarder les erreurs |
| `reglage`      | 35 %       | la factory, pour juger, en validation croisée avec l'entraînement                 |
| `test` scellé  | 40 %       | le pilote seul, par une commande journalisée                                      |

- La découpe se fait par **vidéo entière et par séance** (date et source du manifeste), jamais par saut. Quand toutes les vidéos
  d'une séance ont un code d'athlète (`--athletes`, fichier hors du dépôt), le groupe est l'athlète.
- Le tirage est reproductible, et une vidéo garde son jeu d'un import à l'autre : une vidéo déjà vue n'entre jamais au test.
- Une séance plus grosse que la part du réglage ne sert qu'à entraîner : jugé sur une seule séance, un jeu ne dirait rien des
  autres. Les parts réelles s'éloignent alors des parts visées (`jeux.py etat` les donne).
- Le tirage vise les parts sur quatre comptes : figures, saltos, vrilles et **figures simples** (assis, dos, ventre et leurs suites ;
  l'écart n'en est pas). Au réglage, il cherche **12 figures simples au moins, sur 3 séances au moins** (#75), tant que le test garde
  les trois quarts de sa part. S'il n'y arrive pas, l'import se fait quand même et le dit (« ATTENTION »).
- Une **répartition prévue** peut être donnée (`--repartition`, plus bas). Elle ne vaut que pour les séances jamais placées : une
  séance déjà vue garde son jeu, une séance sans date ou plus grosse que la part du réglage reste à l'entraînement.
- Au réglage, chaque pli (cinq au plus) est nommé par un modèle qui n'a vu ni ses vidéos ni leur séance. Le juge ne donne jamais
  à l'expérience les notes des vidéos qu'elle doit nommer.

**Importer les notes** (le pilote seul, comme un accord) : l'export CSV de la page Notation contient **aussi** le test scellé.

```powershell
python <clone>/tools/factory/jeux.py importer --config <config.json> --export <notation-sauts-AAAA-MM-JJ.csv> --scelle <dossier scellé>
python <clone>/tools/factory/jeux.py etat --config <config.json>      # le jeu en place et ses effectifs, ou ce qui manque
```

Deux réglages facultatifs de `importer` :

- `--a-blanc` : lit tout et fait la découpe, **n'écrit rien**, donne les effectifs et les avertissements. À lancer d'abord, avec les
  mêmes autres arguments : le vrai import donnera le même jeu.
- `--repartition <fichier.json>`, hors du dépôt et de la configuration : `[{"videoId": "…", "jeu": "…"}]`, une ligne par vidéo ou par
  saut. Toute la séance suit ses vidéos prévues :

  | `jeu` prévu    | où va la séance                                                    |
  | -------------- | ------------------------------------------------------------------ |
  | `entrainement` | à l'entraînement                                                   |
  | `reglage`      | au réglage                                                         |
  | `test`         | tirée entre réglage et test scellé ; le tirage n'est jamais montré |

  Les séances choisies pour leurs figures simples doivent y être en `reglage` : prévues à l'entraînement, elles y sont fixées et le
  minimum ne peut plus compter sur elles. L'import dit combien de vidéos n'ont pas suivi la répartition. Une séance prévue dans plusieurs jeux va au moins protégé d'entre eux (entraînement, puis réglage).

Une vidéo notée doit avoir son analyse (`<id>.pose.json`) dans un des dossiers `figures.poses` de la configuration : c'est par elle que
l'import trouve sa séance. Sans analyse, elle irait à l'entraînement et n'y apprendrait rien ; l'import en donne le nombre.

**Ordre d'un import** : 1. ajouter les dossiers d'analyses neufs à `figures.poses` ; 2. `--a-blanc`, lire les effectifs et les
avertissements ; 3. le même appel sans `--a-blanc` ; 4. retirer l'export de son emplacement, puis `jeux.py etat` ; 5. nouvelle mesure
de départ : le dernier retenu du jeu précédent, ou les règles de l'appli ; 6. les expériences en attente, une à la fois, celles de
l'étage `amont` quand le poste est au calme (leur temps compte).

Le dossier scellé est choisi par le pilote, hors des données de la factory, de sa copie et du dépôt, et n'est nommé dans aucune
configuration (la commande le vérifie). L'original de l'export est ensuite à retirer de son emplacement. Un export laissé dans les
données de la factory la bloque. Nouvel export : même commande, même dossier scellé ; le nouveau jeu demande une nouvelle mesure
de départ.

**Consulter le test scellé** (le pilote seul) : pour le dernier retenu, avant de le fusionner, une fois par semaine au plus.

```powershell
python <clone>/tools/factory/juge.py test --config <config.json> --racine <arbre au commit du dernier retenu> --scelle <dossier scellé>
```

Chaque ouverture est inscrite avant toute lecture dans `consultations.jsonl` du dossier scellé. Le journal de la factory dit qu'il
y a eu consultation, jamais le résultat (le researcher le lit). Quand le dernier retenu
nomme sur les poses d'une chaîne amont retenue avant lui, la commande demande aussi `--racine-amont`, l'arbre au commit de cette
chaîne. `recul: true` contre la consultation précédente : ne pas fusionner.

**Ce que ces gardes ne font pas** : tout tourne sous le même compte Windows. Le scellé tient parce que son chemin n'est écrit
nulle part, que la commande est réservée à la session du pilote et que le pilote relit chaque branche ; ce n'est pas une barrière
technique contre un code malveillant.

**Sans notes sur le poste, la factory le dit et n'annonce aucun score** : rien n'est lancé, la raison est dans `nuit.log`, dans le
compte rendu et dans `jeux.py etat`.

## La mesure de départ (E0)

Sur un jeu neuf, seule passe d'abord une issue `factory` avec `branche: main` et `etage: nommage` : le nommage de `main`
(`tools/nommage/nommer.py`), jugé par la nouvelle mesure. Elle devient le dernier retenu, contre lequel tout le reste est jugé ; elle est refusée si moins de 80 % des vidéos ont été analysées.
Les autres expériences attendent. Le dernier retenu d'un jeu précédent, s'il n'est pas fusionné, peut aussi servir de départ.

## La règle de retenue (`figures.decider`)

**Justesse**, contre le dernier retenu, sur le même jeu. Il faut tout :

- au moins **+2 points de F1** au réglage ;
- un gain positif dans au moins **95 %** de 2 000 rééchantillonnages appariés, vidéo par vidéo : un gain porté par une seule vidéo ne
  passe pas ;
- top 3 et sauts retrouvés : **1 point** perdu au plus ;
- **saltos et vrilles** (#73, décision de Nicolas du 26/12) : le nombre de figures avec salto bien nommées, et celui des figures avec
  vrille, ne descendent pas sous **le plus haut atteint par un essai retenu sur le même jeu**, mesure de départ comprise. Égaler
  suffit. Un essai qui en perd est refusé même si son F1 monte, et les pertes ne se cumulent pas d'un retenu à l'autre ;
- le **temps**, contrainte et non composante du score : médiane du temps de calcul natif / durée de la vidéo de **1 au plus**.

**Vitesse** (`but: vitesse`) : la médiane gagne au moins 20 % à **chacune de deux mesures** (le poste varie de 15 %) ; 0,5 point de
F1 perdu au plus contre le **meilleur atteint** (`meilleur` de `champion-figures.json`), pour que les pertes ne se cumulent pas ; borne
basse du gain rééchantillonné au-dessus de −2 points ; top 3, sauts retrouvés, saltos et vrilles comme ci-dessus. Elle n'a pas à tenir la cible d'un
coup, sauf quand le dernier retenu n'a pas de temps natif (poses venues du navigateur) : ses deux mesures doivent alors la tenir.

Les plus hauts en saltos et en vrilles sont relus des résultats rangés (`faits-figures.json`), pas d'un fichier de plus : si l'un
de ces résultats est illisible, la factory ne lance rien et le dit. Un jeu neuf repart de sa mesure de départ. La mesure n'a pas
changé (`REGLE` reste `figures-1`) : les scores d'avant #73 restent comparables, et rien n'est rejugé.

**Étage amont** : en plus, le **garde-fou du club**. La partie club de l'ancien banc (`tools/reference/banc.py --parties club`) est
rejugée ; ni « suivi » ni « vols » ne reculent de plus de 0,05. Ils n'ont aucun poids dans le score. La référence est le garde-fou du
dernier retenu, sinon la partie club du dernier retenu de l'ancien banc (`champion.json`). La partie télévision n'est plus un objectif.

Les deux mesures se comparent sur les vidéos chronométrées des deux côtés : échouer sur les plus lentes n'accélère rien.

**Le temps** est chronométré par le juge, vidéo par vidéo, chargement des modèles et décodage compris, plus la part du nommage
(apprentissage compris). Les poses en cache du départ viennent du navigateur : leur temps natif est inconnu, le compte rendu le dit,
et seul le temps du nommage est alors contrôlé.

Le bloc de l'issue (`but` et `etage` compris) n'est pas couvert par l'accord, qui porte sur le commit.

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
   20 min au moins pour `nommage`, 150 pour `amont`).
4. Attend qu'aucun calcul lourd connu ne tourne (`reference.py`, `banc.py`, `juge.py`, `base-eval`, `sports2d`, photo-cull…) et qu'il
   reste au moins 4 Go de mémoire libre, deux fois à 2 min d'écart. **La charge du processeur ne bloque plus** (décision du
   11/12, #22) : la factory tourne en même temps que la factory photo (dans WSL), en **priorité basse** (`BelowNormal`, posée
   sur `nuit.ps1` et héritée par git, npm, le banc, node et le navigateur ; revérifiée chaque minute pendant le banc). Un
   démarrage avec le processeur au-dessus de `charge_max` (40 %) est noté dans `nuit.log` avec la charge relevée. La charge
   est le temps processeur réel du poste (`GetSystemTimes`) : `Win32_Processor.LoadPercentage` affichait 70-90 % pour 15-25 %
   réels. Au début de chaque nuit, et quand la charge dépasse `charge_max` (au démarrage d'une expérience, puis pendant le banc
   une fois par heure au plus), `nuit.log` reçoit les 5 processus les plus gourmands et, si `vmmemWSL` en est, le haut de
   `top` de chaque distribution WSL active : de quoi trouver la cause d'une charge haute.
5. Met le commit de l'expérience dans l'arbre de travail de la factory (`npm ci` si `package-lock.json` a changé) et lance le
   juge **de `main`** (`juge.py juger`) sur le code **de l'expérience** (`--racine`) : une expérience ne peut pas changer son juge.
6. Mesure la mémoire du banc lui-même (somme de son arbre de processus : python, node, navigateur ; relevé chaque minute), pas
   celle du poste où tourne la factory photo : le budget mémoire se fixera sur ces mesures. Deux causes tiennent au **poste**,
   pas à l'expérience : l'expérience repasse après la pause (`pause_min`) sans compter comme essai
   (`factory.py fin --poste`), trois passages au plus sur le même commit ; au-delà, elle est traitée comme les autres (verdict, ou
   essai compté puis échec rapporté) :
   - la mémoire libre du poste tombe sous 1,5 Go alors que le banc lui-même reste sous `memoire_banc_max_go` (8 Go) : le banc
     est arrêté plutôt que de faire tomber la factory photo (au-dessus du budget, c'est l'expérience : essai compté) ;
   - le reste du poste (hors du banc) a pris plus de `charge_max` du processeur pendant le banc et l'appli a laissé plus de
     vidéos non analysées que le dernier retenu, sur le même jeu (le délai de 30 min par vidéo a pu tomber) : pas de verdict.
7. `factory.py fin` décide (« La règle de retenue », plus haut). Une expérience retenue devient le dernier retenu, contre lequel les suivantes sont jugées.
8. Recommence tant qu'une autre expérience tient avant la fin du créneau (un passage `nommage` est court, un passage `amont` peut
   prendre la nuit). Sans expérience prête, ou après un banc sans verdict (poste, code), la
   factory réessaie après une pause (`pause_min`, 120 min) tant que le créneau laisse le temps d'un banc : une expérience
   préparée le samedi passe le samedi.
9. `factory.py rapport` écrit dans chaque issue la ligne de score (F1, écart, intervalle, étages, verdict, temps ; jamais
   d'id de vidéo ni de chemin : le fork est public) et la passe en `statut:à-valider`. Un commentaire qui échoue (réseau) est
   repris au passage suivant.
10. Écrit le compte rendu du créneau, `nuit-<date du début>.md` (expériences jugées depuis le début du créneau, en attente et
    pourquoi), hors du dépôt : à la fin du créneau, et chaque matin du week-end à 8 h (bilan
    intermédiaire, à 8 h, ou à la fin du banc en cours : rapport et publication ne se font jamais pendant un banc).
11. Publie le suivi (après chaque expérience, à chaque bilan du matin et à la fin du créneau, voir plus bas) : une entrée
    `run: nuit` du journal par période, depuis le bilan précédent.

## Décodage logiciel seulement (`materiel.py`, #81)

Le 27/12, le serveur s'est figé deux fois, quelques secondes après un essai de décodage vidéo matériel par une passe de recherche. La
cause est probable, pas prouvée, et l'essai n'est pas à refaire. **Sur ce poste, la vidéo se décode par le processeur. Aucun essai
d'accélération matérielle ou graphique, même pour mesurer** : OpenCV, ffmpeg, PyAV, navigateur, DirectML, CUDA, OpenVINO sur carte
graphique. La règle vaut pour les passes, les expériences et les sessions lancées à la main.

**Le piège d'OpenCV** : sans rien demander, `cv2.VideoCapture(fichier)` peut décoder par le matériel. Son lecteur FFmpeg est logiciel par
défaut, mais si FFmpeg n'ouvre pas le fichier, OpenCV passe sous Windows au lecteur MSMF, qui prend le matériel par défaut (lu dans la
source d'OpenCV 5.1.0). Écrire `[cv2.CAP_PROP_HW_ACCELERATION, cv2.VIDEO_ACCELERATION_NONE]`, comme `tools/reference/reference.py`.

La garde **enveloppe** le lecteur d'OpenCV, elle n'en hérite pas : détruire une instance d'une sous-classe de `cv2.VideoCapture` fait planter
Python au hasard (accès mémoire invalide, #86). `VraiOpenCV` dans `test_materiel.py` ouvre et détruit 40 lecteurs pour le vérifier.

Ce qui tient la règle sans compter sur sa lecture :

| quand                                  | quoi                                                                                                                                                                                                                                                                        |
| -------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| juge et passes                         | environnement (`env_logiciel`) : lecteurs de secours d'OpenCV (MSMF, GStreamer, Intel MFX) retirés, OpenCL et CUDA éteints, et `logiciel/sitecustomize.py`, chargé par tout python : `cv2.VideoCapture` demande toujours le logiciel, une demande contraire lève une erreur |
| `factory.py accorder`                  | refus si ce que la branche ajoute à `main` demande le matériel, ou si elle retire une protection écrite                                                                                                                                                                     |
| `factory.py file`, puis `juge.py`      | même refus avant de lancer, puis sur l'arbre de travail avant tout calcul ; si le contrôle ne peut pas se faire, rien n'est lancé                                                                                                                                           |
| pendant une passe                      | un crochet Claude Code (`--settings`) bloque les commandes, les scripts qu'elles nomment et les fichiers écrits qui le demandent ; prouvé avant chaque passe, qui ne part pas sans lui                                                                                      |
| `base-eval`, `pose-eval`, `pose-bench` | Chrome lancé avec `--disable-accelerated-video-decode`                                                                                                                                                                                                                      |

```powershell
python tools/factory/materiel.py verifier origin/factory/<nom>      # ce que la branche ajoute ; code 1 si refusée
```

Un refus peut être faux : le contrôle lit du texte, commentaires compris (sauf les `.md`), et seulement les lignes ajoutées (un appel
`chromium.launch` modifié sans sa ligne `args` est refusé : récrire l'appel entier). Reformuler la ligne ; ne pas l'affaiblir.

**Ce qui n'est pas couvert** : une demande cachée (texte assemblé, téléchargé, dans un binaire ou une dépendance) hors de
`cv2.VideoCapture` ; `python -I`, `-S` ou un `PYTHONPATH` vidé dans le code d'une expérience ; `cv2.VideoWriter`, PyAV et ffmpeg lancés par un script
que la commande ne nomme pas ; un navigateur ouvert autrement que par `chromium.launch` ou par le code d'une vieille branche ; le rendu graphique de Chrome hors vidéo ; les
sessions et commandes lancées à la main, qui n'ont ni l'environnement ni le crochet. La relecture du diff par le pilote reste nécessaire.

## Comparer la lecture des vols de l'appli (`vols.py`, #108)

`python tools/factory/vols.py --config <config.json>` relit les mêmes poses du navigateur avec l'option `nativeFlights` éteinte puis allumée
(et chacun de ses morceaux), et juge les sauts avec `figures.py` : entraînement et réglage seulement, totaux seulement. Il compare aussi ce que
donneraient les outils de notation (extraits découpés, pistes). À lancer hors d'un banc ; il ne change rien à l'appli. Il lui faut `npm ci`.

## Le suivi (`factory.py publier`, #20)

Le suivi de la factory est publié au format de photo-factory, pour la page Factory du tableau de bord, dans un dépôt **privé**
(`publication` de la configuration), **jamais dans ce fork public** : le script refuse le dépôt de la factory, tout dépôt que
`gh` ne voit pas privé et un clone qui pointe ailleurs. La factory en est le
seul rédacteur : chaque passage réécrit tout depuis l'état des données, si bien qu'une publication manquée (réseau) est rattrapée
par la suivante.

| fichier                      | contenu                                                                                                                                                                          |
| ---------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `tester/leaderboard.md`      | le classement du problème courant, meilleur en tête ; l'en-tête porte son hash (nom du jeu et poids). Les mesures de l'ancien banc, d'un autre hash, restent dans `scores.jsonl` |
| `tester/scores.jsonl`        | une ligne par mesure : expériences (`#<issue>/<commit>`), et l'historique de l'ancien banc                                                                                       |
| `clock/log.jsonl`            | une ligne par banc (`run: banc`, verdict dans `outcome`) et par nuit (`run: nuit`) ; `at` en est le début                                                                        |
| `research-agent/findings.md` | les findings du researcher (#39), quand il y en a                                                                                                                                |
| `clock/stopped`              | présent quand le fichier `arret` des données existe                                                                                                                              |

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

1. relit les derniers résultats de la factory et les étages où le dernier retenu perd des figures ;
2. fait une revue d'erreurs sur les vidéos d'entraînement, une question par passe ;
3. regarde l'amont (nouveautés de l'auteur d'origine pas encore essayées, suivi quotidien #28) et la littérature ;
4. prépare `a_preparer` expériences, une idée chacune : branche `factory/<nom>` testée (`make check`) et poussée sur le fork,
   issue `factory` + `recherche` avec son bloc de réglages. Au moins une vise la vitesse tant que la cible de temps
   n'est pas tenue. Les pistes E0 à E6 et le critère d'arrêt (#53) sont dans ses consignes. Elle ne fusionne rien et ne touche pas au juge ;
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
GitHub de la passe est celui des humains : GitHub ne peut pas lui interdire `main` à lui seul. La relecture du diff par le pilote
reste la vraie barrière.

**Contrôle d'envoi** (`tools/factory/pre-push`, #60). `installer.ps1` le pose dans `.git/hooks/pre-push` du clone, partagé par ses
arbres de travail, avant d'inscrire la tâche du researcher. Il n'accepte que la création et l'avance d'une branche
`factory/<nom-court>` du fork ; `main`, toute autre branche, les étiquettes, les suppressions, les réécritures et tout autre dépôt
sont refusés. Il évite l'erreur, pas un contournement volontaire (`--no-verify`), que les consignes interdisent. La nuit n'est pas
gênée : elle ne pousse que depuis `publication/`, un autre clone. Si `core.hooksPath` est réglé sur le poste, son `pre-push` doit
passer la main à celui du clone, avec ses arguments et son entrée intacts. L'installateur le prouve (git exécute le crochet
réellement actif sur des envois interdits, sans rien envoyer) avant d'inscrire la tâche, et chaque passe refait la preuve avant
de partir :

```powershell
python tools/factory/envoi.py prouver      # « contrôle d'envoi en place », sinon la raison et le code 1
```

**En pause tant que la mesure n'est pas en place** (#53) : aucune passe ne part sans jeux importés ni mesure de départ, même avec
`actif` à vrai. Après cinq expériences de nommage de suite non retenues, la demande impose la courbe d'apprentissage d'abord.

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
  "python": "<python du venv de tools/reference/requirements.txt>",
  "figures": {
    "base": "<dossier de la base de vidéos (manifeste)>",
    "poses": ["<dossiers des analyses .pose.json en cache, le dernier l'emporte>"],
    "delai_min": 30
  },
  "jeu": "<le jeu figé daté de l'ancien banc, .json : garde-fou du club>",
  "champion_initial": "<score.json de l'ancien banc, historique et garde-fou, facultatif>",
  "prod": "<score.json de l'ancien banc pour la version en prod, historique, facultatif>",
  "creneaux": { "debut": "18:00", "fin": "08:00", "week_end_continu": true },
  "pause_min": 120,
  "duree_min": 150,
  "duree_min_nommage": 20,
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

`figures` : ce que le juge lit (#53). `delai_min` est le délai d'un pli à nommer et d'une vidéo de l'étage amont.

Facultatifs : `arbre` (l'arbre de travail des expériences, par défaut `.claude/worktrees/experience` du clone),
`motif_occupe` (les calculs lourds connus : ils n'empêchent pas de démarrer, le banc tourne à côté d'eux en priorité basse
et le note), `motif_exclusif` (un autre banc : un python qui exécute `juge.py`, `banc.py` ou `reference.py` ; lui seul fait attendre, au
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

**Changer de jeu** : réimporter les notes (plus haut). Une expérience jugée sur un autre jeu que le dernier retenu n'est jamais
retenue (« pas comparable ») : la factory attend une nouvelle mesure de départ, puis rejuge ce qui est encore en file.

Fichiers d'état (dans `donnees`) : `recherche/` (le researcher : `findings.md`, `etat.json`, `verrou.json`, `arret`,
journaux des passes), `creneau.json` (le créneau en cours : passées au banc, bilans faits, fini), `figures/` (les jeux visibles),
`champion-figures.json` (le dernier retenu), `faits-figures.json` (expériences jugées, par commit et par jeu), `champion.json` et
`faits.json` (l'ancien banc, historique),
`essais.json` (bancs sans score, par commit), `a-rapporter.json` (lignes pas encore écrites), `durees-<étage>.json` (durées des
passages réussis), `journal.jsonl` (bancs et nuits, publié en `clock/log.jsonl`), `publication/` (le clone du dépôt de suivi).

Tests : `make factory-test` (bibliothèque standard seule, en intégration continue).
