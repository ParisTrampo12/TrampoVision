# Temps de traitement et attente sur téléphone (#25)

L'outil doit servir sur téléphone : une expérience ne vaut que si son résultat revient vite dans la main du coach. Deux voies :

- **mode « tel »** : tout le calcul se fait sur le téléphone, comme aujourd'hui ;
- **mode « serveur »** : la vidéo, ou les points de pose, partent sur un serveur, et le résultat revient.

Le score du banc ignore la durée du traitement ; elle est **mesurée à part**. Depuis le 15/12 (#50), la factory s'en sert dans sa
règle : la médiane du rapport temps d'analyse / durée de la vidéo, mesurée sur le serveur, ne peut pas augmenter de plus de
20 %, et une expérience `but: vitesse` est jugée sur elle (`tools/factory/README.md`, « La règle de retenue »).

## Ce que mesure le banc

`make base-eval` écrit dans `temps.csv`, pour chaque vidéo, les secondes de chaque étape. L'appli chronomètre sa lecture des
poses (`src/analysis/stepTimes.ts`) et `base-eval` récupère ces temps dans la page :

| étape        | ce qu'elle couvre                                                                                  |
| ------------ | -------------------------------------------------------------------------------------------------- |
| `conversion` | ré-encodage H.264 par ffmpeg, avant l'appli (hors du téléphone : Safari lit la vidéo telle quelle) |
| `modele`     | chargement du modèle de pose et de son détecteur                                                   |
| `lecture`    | positionnement de la vidéo sur chaque image analysée (décodage)                                    |
| `detection`  | détecteur de personnes seul ; vide avec mediapipe, dont le détecteur tourne dans la pose           |
| `pose`       | modèle de pose                                                                                     |
| `relecture`  | relecture des vols (positionnement et pose), 0 sans relecture                                      |
| `autre`      | le reste de l'analyse : page, fichier, mouvement de la caméra, choix du sauteur, sauts, export     |

`banc.py` en tire les **secondes de calcul par seconde de vidéo**, par étape, pour chaque vidéo, chaque partie et l'ensemble.
Il les écrit dans `score.json` (`temps`, et `calcul_par_s_video` pour l'analyse entière), dans `score.md` (tableau « Temps de
calcul ») et dans le classement de la factory (colonnes `mode`, `calcul s/s vidéo`, `attente tel 1 min`). Des analyses
d'avant #25 n'ont que la conversion et l'analyse entière.

`rapport_temps` de `score.json` donne la médiane et le pire, sur les vidéos, du rapport temps d'analyse / durée de la vidéo (#50).

**Le mode** : `mode: serveur` dans le bloc d'une expérience de la factory, ou `make banc … MODE=serveur` (`banc.py --mode`) ; « tel » par défaut, et toutes les expériences actuelles sont en mode
« tel ».

**L'attente sur téléphone** (mode « tel ») = analyse du serveur par seconde de vidéo × **facteur serveur → téléphone** du
moteur, donnée pour une vidéo d'une minute. Le facteur se mesure une fois sur un vrai iPhone (ci-dessous) et s'inscrit dans
`FACTEUR_TEL` de `tools/reference/banc.py`. Tant qu'il manque, le banc écrit « non estimée » (`--facteur-tel` le force pour un essai).

## Premiers chiffres (serveur du banc, 11/12)

Jeu figé du 10/12, 17 vidéos, 334 s de vidéo analysée :

| version                               | score | calcul par s de vidéo | soit pour 1 min de vidéo |
| ------------------------------------- | ----- | --------------------- | ------------------------ |
| prod (mediapipe)                      | 29,2  | 5,8 s                 | environ 6 min            |
| dernier retenu (humanart + relecture) | 52,4  | 20,6 s                | environ 21 min           |

Découpage par étape, sur une vidéo du club de 15 s (une seule mesure, à confirmer sur le jeu entier au prochain banc) :

| étape (s par s de vidéo) | prod         | dernier retenu |
| ------------------------ | ------------ | -------------- |
| modèle                   | 0,06         | 0,4            |
| lecture                  | 0,35         | 0,14           |
| détection                | dans la pose | **13,6**       |
| pose                     | 4,7          | 6,1            |
| relecture                | 0            | 1,8            |
| reste                    | 0,6          | 0,5            |
| **analyse**              | 5,7          | 22,6           |

Le détecteur HumanArt (yolox-s, sur chaque image lue, à 10 images par seconde) prend 60 % du temps du dernier retenu : c'est la
première piste pour l'accélérer.

## Mesure sur iPhone (Nicolas, une fois)

But : un facteur serveur → téléphone par moteur. Trois clips de 15 s, identiques à ce que le serveur a analysé, sont préparés
hors du dépôt ; leurs temps sur le serveur sont notés à côté.

1. Mettre les trois clips sur l'iPhone (dossier indiqué hors du dépôt), dans l'app Fichiers.
2. iPhone branché, écran allumé, autres apps fermées.
3. Ouvrir dans Safari la version d'essai du club, **https://paristrampo12.com/trampovision/** (bandeau « version d'essai
   Paris Trampo 12 » en haut ; pas le lien « vision » du site, qui ouvre l'appli de l'auteur d'origine). Les deux moteurs
   se mesurent dans cette même version. **Prod** : réglages par défaut (MediaPipe).
4. Ouvrir le premier clip, puis lancer le chrono de l'iPhone au moment de toucher **Analyser la vidéo**. L'arrêter quand les
   résultats s'affichent. Le temps restant que montre l'appli sert de contrôle, pas de mesure.
5. Noter la durée (en s), puis passer au clip suivant. Recommencer une fois le premier clip : le modèle est alors déjà chargé.
6. **Dernier retenu** : dans les réglages, activer « Afficher les outils avancés », Modèle de pose = « RTMPose-m + détecteur
   HumanArt », puis refaire les étapes 4 et 5. Ce moteur n'est pas le défaut de l'appli : le choix reste en mémoire dans
   Safari. Il charge deux modèles (90 Mo environ) à la première analyse : le premier passage compte ce téléchargement, d'où
   l'intérêt de refaire le premier clip.
7. Envoyer les 6 ou 7 durées et le modèle de l'iPhone.

Facteur d'un moteur = somme des durées sur l'iPhone / somme des durées du serveur sur les mêmes clips. Un facteur par moteur :
MediaPipe et ONNX Runtime (humanart) n'ont pas le même moteur d'exécution, et l'écart avec le serveur peut différer.

## Mode « serveur » : les éléments, sans rien construire

Ordres de grandeur, **non mesurés** sauf le calcul :

| élément                                                          | estimation pour 1 min de vidéo                                                                                       |
| ---------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| taille de la vidéo                                               | 1080p 30 i/s HEVC ≈ 60 Mo ; 4K ≈ 170 à 190 Mo                                                                        |
| envoi en 4G (5 à 20 Mbit/s montants)                             | 1080p : 25 s à 1 min 40 s ; 4K : 1 min 10 s à 5 min                                                                  |
| envoi en wifi (10 à 50 Mbit/s montants)                          | 1080p : 10 à 50 s ; 4K : 30 s à 2 min 30 s                                                                           |
| calcul sur le serveur du banc (processeur, sans carte graphique) | prod 6 min, dernier retenu 21 min : trop lent tel quel ; une carte graphique le réduirait fortement (gain à mesurer) |
| retour du résultat                                               | analyse ≈ 2 Mo (0,5 Mo compressée) : moins de 2 s                                                                    |

Variantes à chiffrer plus tard : réduire la vidéo sur le téléphone avant l'envoi (720p, seulement les images lues), ce qui
déplace une partie du temps sur le téléphone ; ou envoyer les points de pose, ce qui laisse le calcul lourd sur le téléphone.

**Questions qui relèveront d'une décision de Nicolas** :

1. **Hébergement** : un serveur du club, ce serveur, ou un service en ligne avec carte graphique (et dans l'Union européenne) ?
2. **Coût** : budget mensuel acceptable (une carte graphique louée à l'heure, ou une machine achetée) ; qui paie (club) ?
3. **Vidéos d'adhérents mineurs qui quittent le téléphone** : accord des parents, durée de conservation (effacer dès le
   résultat rendu ?), hébergement dans l'UE, accès. Le partage de clips existe déjà (stockage UE, effacement à 90 jours) : le
   même cadre suffit-il ?
4. **Budget d'attente** : combien de temps un coach attend-il au bord du trampoline, en mode « tel » et en mode « serveur » ?
