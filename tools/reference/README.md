# Référence de validation (hors appli)

Un modèle de pose plus fort que celui de l'appli, lancé sur le serveur, sert de **pseudo-vérité terrain** pour juger
TrampoVision sur la base locale de vidéos de test. Il ne sert pas à l'appli : trop lourd pour un téléphone.

- **Modèle** : RTMPose-x (body7, 384×288) avec le détecteur de personnes YOLOX-x (HumanArt), en ONNX sur le CPU, par
  [rtmlib](https://github.com/Tau-J/rtmlib). Licences Apache-2.0 (OpenMMLab, rtmlib), MIT (onnxruntime).
- **Pourquoi celui-là** : il tourne sur un serveur sans GPU (environ 1 s par image sur 12 cœurs), il trouve les petites
  personnes et les silhouettes floues mieux que MediaPipe, et ses points (COCO-17) se comparent directement à ceux de
  MediaPipe. Écartés pour l'instant : ViTPose-H et Sapiens (trop lents sans GPU ; Sapiens est sous licence non commerciale),
  la pose 3D (à revoir pour les vrilles).
- **Confidentialité** : rien ne sort de la machine, sauf le téléchargement des modèles au premier lancement. Aucune vidéo,
  image ni chemin de la base dans le dépôt : tout ce qui est produit va dans le dossier `--out`.

## Lancer

```sh
python -m venv venv && venv/Scripts/python -m pip install -r tools/reference/requirements.txt   # une fois
make reference BASE=<dossier de la base> OUT=<dossier> [IDS=v009,v360] [APP=<dossier de make base-eval>] [RATE=10]
```

Par vidéo, `<id>.reference.json` garde ce que le modèle a trouvé (toutes les personnes, image par image, et le mouvement de
la caméra) : le calcul long n'est fait qu'une fois. `<id>.vols.json` (sauteur choisi, vols, tours) est recalculé à chaque
lancement, sans le modèle. Avec `APP`, `comparaison.csv` et `comparaison.md` mettent côte à côte l'appli (MediaPipe) et la
référence.

## Juger un modèle de taille téléphone

`MODELE=` lance à la place de la référence un préréglage léger (licence Apache-2.0), et `CONTRE=` le juge contre les
`<id>.reference.json` déjà calculés de la référence, sur les mêmes images (même `RATE`, même `MAX`) :

- `yolox-s` : détecteur YOLOX-s (HumanArt, 640) puis RTMPose-m (body7, 256×192) sur chaque personne ;
- `rtmdet-nano` : détecteur RTMDet-nano (personnes, 320) puis RTMPose-m.

```sh
make reference BASE=<base> OUT=<dossier> MODELE=yolox-s CONTRE=<dossier de la référence> [APP=<dossier de make base-eval>]
```

`comparaison.md` dit alors, contre la référence : part des images où le candidat voit le même sauteur, part où il en suit un
autre, vols trouvés et vols en trop (deux vols sont le même s'ils se recouvrent sur la moitié du plus court), vols tournants
trouvés avec le bon nombre de tours (à un quart de tour près), écart des points, temps du détecteur par image et du modèle de
pose par personne (sur le CPU du serveur : un ordre de grandeur, pas le temps sur un téléphone). Avec `APP`, les mêmes vols
trouvés et en trop pour l'appli. L'option `--toucher` simule « touchez l'athlète » : le sauteur est la personne touchée (là où
la référence voit le sauteur pour la première fois) au lieu de celle que choisit le score de piste.

Le sauteur de la référence n'est pas toujours le bon (voir les limites plus bas) : un écart sur une vidéo se regarde sur planche
(`make planche`, plus bas) avant d'en conclure quoi que ce soit.

## Ce que la référence mesure

- **Sauteur** : les personnes sont suivies d'image en image (une personne encadrée deux fois par le détecteur n'est prise
  qu'une fois : la seconde boîte ouvrirait une piste qui couperait la bonne) ; le sauteur est celle dont les hanches montent
  et descendent le plus, une fois retiré le mouvement de la caméra (points du fond suivis hors des personnes). Le moteur
  `rtmpose-humanart` de l'appli reprend ce choix (`src/analysis/jumperTracks.ts`).
- **Vols** : d'un point bas des hanches au suivant, s'il monte d'au moins 0,3 taille du sauteur (environ 50 cm), dure de 0,5 à 2,6 s et si le
  sauteur est vu sur au moins 60 % de ce temps.
- **Tours** : rotation du tronc (hanches vers épaules) pendant le vol ; un vol « tourne » à partir d'un demi-tour.
- **Comparaison** : part des images où chacun voit le sauteur, vols et vols qui tournent, écart médian des points (en
  longueurs de tronc) et part des instants où l'appli suit une autre personne que la référence.

Limites :

- une seule caméra ; les tours sont mesurés en 2D et à 8 ou 10 images par seconde, c'est donc un ordre de grandeur à
  vérifier à l'œil, et les vrilles ne sont pas mesurées (il faudrait la 3D) ;
- un vol qui finit ailleurs que sur la toile (tapis de réception) n'est pas compté ;
- en fin de clip, un pareur proche peut prolonger à tort la piste du sauteur ;
- un sauteur groupé qui va vite peut perdre sa piste, et `joindre` la recolle.

Le choix du sauteur doit se vérifier sur planche d'images avant de tirer une conclusion d'une vidéo.

## Base de compétition : jeu Trampoline-AQA

Le jeu [Trampoline-AQA](https://github.com/mlxger/Trampoline) (Lin et al., _Sensors_ 2025, 25(18) 5824) : 206 routines de
compétition (JOJ 2018, Tokyo 2020, Hangzhou 2022, Paris 2024), plan large de diffusion télévisée, 1920×1080 à 25 i/s
(l'article dit 60), avec les notes D, E, temps de vol, H, pénalités, total et le **nombre d'actions** de chaque passage
(10 pour une routine complète). Les vidéos n'ont **pas de licence** : usage interne seulement, jamais dans ce dépôt, sur la
page de notation ni sur un hôte public. La fiche Zenodo 10.5281/zenodo.16195090 ne contient que le code (CC-BY-4.0), pas
les vidéos.

Elles forment une base séparée de celle du club, hors du dossier synchronisé :

```sh
# à la main : Trampoline-AQA.7z (1,75 Go) et Label.csv depuis le Drive du README du jeu, l'archive extraite dans <videos>
pip install xlrd==2.0.1   # Label.csv est un classeur Excel 97 malgré son nom
python tools/reference/aqa_import.py --videos <videos> --etiquettes Label.csv --base <dossier>
make reference BASE=<dossier> OUT=<dossier>/resultats/<date> IDS=a001,a002
```

`aqa_import.py` écrit `<dossier>/base/manifeste.csv` (ids `a001`… = numéro AQA), avec les étiquettes en colonnes de plus,
sans les noms des athlètes. Une vidéo est `oui` (routine complète, aucun changement de plan à plus de 3 s des bords), `partiel` (routine
interrompue, ou plans de coupe de la réalisation : gros plan, tableau, ralenti) ou `non` (illisible, sans étiquette, trop
courte). Les changements de plan sont comptés par la détection de scènes de ffmpeg. Les `.pkl` du jeu ne sont pas lus :
désérialiser un pickle venu d'ailleurs peut exécuter du code.

Compteur de figures : `compteur.py` compte, dans les vols de l'appli (`--app`, les `.pose.json`) et de la référence
(`--ref`, les `.vols.json`), les vols après la première figure, et compare leur nombre à `nb_actions` et la somme de leurs
durées à `temps_vol`. La première figure est le premier vol qui tourne (règle « rotation ») ou le premier qui atteint 80 %
du plus long (règle « hauteur ») ; les rebonds d'arrêt ne comptent pas.

```sh
python tools/reference/compteur.py --base <dossier>/base --ids a128,a061 --app <appli> --ref <référence> --out compteur.csv
```

Tests : `python -m unittest discover tools/reference`.

## Banc d'essai : un seul score, sur un jeu figé

Un juge stable avant toute boucle d'expérimentation : la même commande, sur les mêmes vidéos, donne un score sur 100 et ses
composantes, pour comparer deux versions du code ou deux moteurs.

```sh
make banc JEU=<jeu.json> OUT=<dossier> ENGINE=rtmpose-humanart [REREAD=on|off] [CONTRE=<dossier précédent>/score.json] [PYTHON=venv/Scripts/python]
make banc JEU=<jeu.json> OUT=<dossier>     # rejuge les analyses déjà dans <dossier>, sans relancer l'appli
```

`ENGINE` lance d'abord l'appli (`make base-eval`, un clip à la fois, résultats dans `<dossier>/<partie>/`), puis `banc.py`
écrit `score.json` et `score.md` (score, composantes par partie, détail par vidéo, secondes de calcul par seconde de vidéo).
`REREAD=on` ou `off` force ou coupe la relecture des vols (ci-dessous) ; sans, le défaut de l'appli. Sans `ENGINE` (analyses rejugées),
`score.json` porte `"relecture": null` : le banc ne sait pas comment elles ont été faites. `CONTRE` ajoute l'écart avec un passage précédent.

**Le jeu** est un fichier JSON **hors du dépôt** (les ids et les chemins des bases sont des données internes). Par partie
(base du club, base Trampoline-AQA…) : `nom`, `base` (le dossier qui contient `base/manifeste.csv`), `reference` (le dossier
des `<id>.reference.json` de `make reference`, calculés une fois), `cadence` (le `RATE` de cette référence), `max_s` (secondes
analysées au plus par vidéo, facultatif), `ids` (vidéos jugées) et `reglage` (vidéos qui servent à régler le moteur : le banc
refuse un id dans les deux listes). `reference_reglage` (facultatif) : un autre dossier de références pour les vidéos de
réglage seules, quand elles ont été calculées à part ; le banc ne le lit pas (il ne juge que `ids`), les planches oui. Les chemins se lisent depuis le dossier du jeu. La référence se calcule sur les vidéos entières
(sans `MAX`) : `max_s` coupe l'analyse de l'appli, et le banc ne juge que les vols de la référence finis avant. Un jeu ne
change plus une fois figé : un autre jeu porte un autre nom. Quand l'appli garde plusieurs athlètes, celui qui est le plus
souvent le sauteur de la référence est jugé.

**Le sauteur de la référence, vérifié et corrigé.** Le choix automatique se trompe parfois, surtout en diffusion
(Trampoline-AQA, issue #18) : un juge assis derrière la toile prend la piste du sauteur quand celui-ci passe devant lui et la
garde, `joindre` colle un spectateur en tribune, une piste part sur un autre athlète au fond du gymnase. Chaque vidéo d'un jeu
se vérifie sur planche avant de le figer :

```sh
make planche JEU=<jeu.json> OUT=<dossier hors du dépôt> [IDS=<id>] [PARTIES=aqa]
```

Une image par vidéo (`<partie>/<id>.jpg`) : 16 instants répartis sur la vidéo, ou sur ses `max_s` premières secondes (ce que juge
le banc ; `--toute` pour toute la vidéo), le sauteur de la référence en rouge, les autres personnes en gris, chacune avec le
numéro de sa piste (« x » : personne écartée par la correction, ou seconde boîte d'une même personne), et en bas la hauteur de
ses hanches et ses vols : une courbe plate est une personne immobile. Les planches montrent des personnes filmées : elles restent
sur la machine, jamais dans le dépôt.

Une erreur se corrige dans le jeu, par `sauteurs` (dans la partie, par id jugé ou de réglage) :

```json
"sauteurs": {
  "<id>": {
    "exclure": [{ "t": 16.9, "x": 955, "y": 826 }],
    "sauteur": [{ "t": 4.68, "x": 918, "y": 512 }, { "t": 26.04, "x": 928, "y": 320, "a": 30 }],
    "note": "juge derrière la toile collé au sauteur"
  },
  "<id2>": { "inutilisable": "la référence ne voit le sauteur qu'en gros plan" }
}
```

- `exclure` : la personne touchée au point (x, y) de l'image à `t` s, retrouvée sur chaque image entre `de` et `a` s (toute
  la vidéo par défaut) par ses hanches, dans le gymnase (mouvement de la caméra retiré), à 0,4 de sa taille près : un juge,
  un pareur ou un spectateur immobile. Les hanches et non la boîte : celle d'un juge assis change de taille d'une image à
  l'autre. Une seule personne retirée par image, la plus proche : le sauteur qui touche la toile devant le juge reste, et ses
  vols avec lui. Un point par plan de caméra (le gymnase change d'un plan à l'autre).
- `sauteur` : un point par morceau de la piste du sauteur ; les morceaux sont réunis, puis ce qui les prolonge est joint comme
  d'habitude. `de` et `a` ne gardent qu'une partie d'une piste qui part ensuite sur une autre personne. Sans `sauteur`, le
  choix automatique est refait sans les personnes écartées. `python tools/reference/planche.py --jeu <jeu.json> --out <dossier> --points <id> 12,40` écrit les points qui
  désignent les pistes 12 et 40 de la planche (les numéros de piste changent avec `exclure` : refaire la planche d'abord).
- `inutilisable` : la référence ne voit pas le sauteur (trop petit, flou) ; aucune correction ne la rattrape. Le suivi, les
  vols et les tours ne sont pas jugés sur cette vidéo, les étiquettes (figures, temps de vol) le sont.

Un point qui ne tombe sur personne, ou une fenêtre `de`/`a` qui ne garde rien, arrête le banc avant l'analyse de l'appli :
une correction vérifiée ne se perd pas en silence. Corriger le sauteur
change le juge : c'est un nouveau jeu, sous un autre nom, et la mesure du dernier retenu se refait dessus (sans relancer
l'appli : `make banc JEU=<nouveau jeu> OUT=<copie des analyses>`). `score.json` compte par partie les vidéos corrigées
(`sauteurs_corriges`).

**Les composantes** (de 0 à 1, plus haut = mieux) et leur poids :

| composante           | mesure                                                                                                                     | poids |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------- | ----- |
| suivi                | part des instants où la référence voit le sauteur et où l'appli a les hanches dans sa boîte (moyenne par vidéo)            | 0,20  |
| pas d'autre personne | 1 − part de ces instants où l'appli a les hanches ailleurs                                                                 | 0,10  |
| vols                 | F1 des vols de l'appli contre ceux de la référence (même vol : recouvrement de la moitié du plus court), sommés sur le jeu | 0,25  |
| tours                | vols tournants de la référence (au moins un demi-tour) trouvés avec le bon nombre de tours, à un quart près                | 0,15  |
| figures              | 1 − écart relatif entre les figures comptées (`compteur.py`) et `nb_actions` (vidéos étiquetées)                           | 0,15  |
| temps de vol         | 1 − écart relatif entre la somme des vols des figures et `temps_vol` (vidéos étiquetées)                                   | 0,15  |

Score = 100 × moyenne pondérée des composantes mesurées ; une composante sans mesure (jeu sans vidéo étiquetée, sans vol
tournant) est retirée et les autres gardent leurs proportions. Pourquoi ces poids :

- les **vols** sont l'unité de tout ce que l'appli rend (nombre de sauts, temps de vol, figures) : le poids le plus fort, et un
  F1 pour qu'un moteur ne gagne ni en trouvant tout deux fois ni en ne rendant que les vols sûrs ;
- le **suivi** est la condition de tout le reste, mais ses défauts se voient déjà dans les vols : un poids moyen ; **suivre une
  autre personne** est l'échec le pire (des résultats faux, présentés comme justes) : une composante à part ;
- **figures** et **temps de vol** viennent d'étiquettes officielles (juges, appareil de mesure) et non d'un autre modèle : 0,30 à
  elles deux, pour que le score ne récompense pas seulement la ressemblance avec la référence ;
- les **tours** comptent, mais la référence les mesure en 2D à 8 images par seconde, à un quart de tour près : un poids
  moindre. Les vrilles ne sont pas mesurées (il faudrait la 3D) : la composante parle des rotations du tronc (saltos).

Limites : la référence n'est pas la vérité (voir plus haut) ; un jeu de quelques dizaines de vidéos laisse quelques points de
bruit sur le score : un écart de moins de 2 points ne départage pas deux versions. Les temps sont ceux du CPU du serveur, sans
écran ; pas ceux d'un téléphone : le temps de chaque étape (conversion, modèle, lecture, détection, pose, relecture), le mode
(`MODE=tel|serveur`) et l'attente estimée sur téléphone sont décrits dans `docs/attente-telephone.md` (#25). Le temps ne compte
pas dans le score. Une vidéo que l'appli n'a pas analysée (échec, délai dépassé) compte comme tout manqué, pour
qu'un moteur qui échoue sur les vidéos difficiles ne soit pas mieux noté qu'un moteur qui les analyse mal. Avec `max_s`, les
figures et le temps de vol ne sont pas jugés : les étiquettes portent sur tout l'enchaînement.

## Relecture des vols (par défaut avec rtmpose-humanart)

Le moteur `rtmpose-humanart` lit le clip à 10 images par seconde au plus (`TRACKS_FPS`, `src/analysis/extractPoseTrack.ts`) :
assez pour choisir le sauteur, trop peu pour les rotations rapides. Avec la relecture, active par défaut avec ce moteur depuis
l'issue #12 (banc de l'issue #10 : 38,3 → 55,1/100 pour 8 % de calcul en plus), une fois le sauteur choisi, les images
de ses vols sont relues à la cadence de l'analyse de l'appli (celle du clip jusqu'à 30 i/s, ou plus quand il le faut pour
retomber sur chaque image de la première lecture : un clip à 50 i/s est relu image par image), sur sa boîte de la première
lecture, sans le détecteur (`src/analysis/flightReread.ts`). Pas de réglage dans la page. Pour la couper : `localStorage`
`trampovision.flightReread` = `off` (`auto`, le défaut : avec `rtmpose-humanart` seulement ; `on` : la force),
`make base-eval REREAD=off`, `make banc REREAD=off`.
