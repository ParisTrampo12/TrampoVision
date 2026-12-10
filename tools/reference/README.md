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
avant d'en conclure quoi que ce soit.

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
