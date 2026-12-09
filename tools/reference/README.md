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

## Ce que la référence mesure

- **Sauteur** : les personnes sont suivies d'image en image ; le sauteur est celle dont les hanches montent et descendent le
  plus, une fois retiré le mouvement de la caméra (points du fond suivis hors des personnes).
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

Tests : `python -m unittest discover tools/reference`.
