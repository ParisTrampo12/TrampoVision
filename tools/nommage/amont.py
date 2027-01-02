"""La chaîne native (E5, #54) : les poses d'une vidéo sans navigateur, au plus près de la durée de la vidéo sur un processeur.

    python amont.py --video <fichier> --id <id> --sortie <dossier> [--max <secondes>]

Écrit <dossier>/<id>.pose.json (contrat : README.md de ce dossier). Les modèles sont ceux de l'appli (public/models : YOLOX-s
HumanArt, RTMPose-m Halpe26), les règles aussi (scripts/natif.ts, src/analysis/nativeChain.ts). Ce qui la rend économe :
- le détecteur lit deux images par passage : seulement le couloir où ça bouge, trouvé sans modèle en comparant de petites images grises.
  Le sauteur y est plus grand que dans l'image entière. Sans couloir net (caméra qui bouge), l'image entière ;
- il lit d'abord une image sur deux ; les personnes des images sautées sont placées à mi-chemin. Il ne relit ces images que là où le
  sauteur est perdu ;
- il ne relit pas une image où rien n'a changé depuis la dernière lue : les personnes y sont aux mêmes places ;
- la vidéo n'est décodée qu'une fois, ce qui coûte le plus sur un film de téléphone : les images utiles (dix par seconde) sont gardées en
  JPEG, et le détecteur, le suivi et la pose les y reprennent ;
- le sauteur est choisi sur les boîtes ; la pose n'est lue que pour lui, sur les images du détecteur (dix par seconde) ; entre deux, ses points
  avancent en ligne droite ;
- là où le détecteur perd le sauteur entre deux vues (surtout en plein salto, la tête en bas), la pose le suit d'une image à la suivante,
  depuis les deux bords du trou ; le trou n'est comblé que si les deux suivis se rejoignent sur le même corps, ou si celui qui vient
  d'avant retrouve plus loin le sauteur vu par le détecteur ;
- décodage et modèles travaillent en même temps. Rien n'attend son tour : le mouvement de la caméra se mesure au fil du détecteur, et la
  pose du sauteur se lit déjà aux places connues pendant que le détecteur relit et que les trous se comblent.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import subprocess
import sys
import tempfile
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from itertools import count, pairwise
from pathlib import Path

import numpy as np
import paquet

RACINE = Path(__file__).resolve().parents[2]
MODELES = RACINE / "public" / "models"
DETECTEUR, POSE = "yolox_s_humanart.onnx", "rtmpose_m_halpe26.onnx"
ENTREE = 640  # côté de l'entrée du détecteur
GRIS = 114  # ce qui entoure l'image, comme à l'entraînement du détecteur
SCORE_MIN = 0.3
PERSONNES_MAX = 16
ECHELLE_MIN = 0.8  # deux images par passage si elles gardent au moins cette part de leur échelle seule
POSE_L, POSE_H, MARGE = 192, 256, 1.25
MOYENNE = np.array([123.675, 116.28, 103.53], np.float32)
ECART = np.array([58.395, 57.12, 57.375], np.float32)
COTE_GRIS = 160  # le plus grand côté des petites images grises
COULOIR = 0.5625  # largeur du couloir, en hauteurs d'image
COULOIR_PART = 0.6  # part du mouvement de l'image qu'il doit contenir ; en dessous, quelqu'un d'autre bouge autant que le sauteur, ou la caméra
BRUIT, FORT = 0.05, 0.25  # écart de gris entre deux images qui commence à compter, et au-delà duquel il ne compte pas plus
CARREAU, CHANGE = 4, 0.08  # côté des carreaux des images grises, et écart moyen d'un carreau au-delà duquel l'image a changé
BASSIN, EPAULES = [11, 12], [5, 6]
TRONC = [0, 5, 6, 11, 12, 13, 14, 15, 16]  # nez, épaules, hanches, genoux, chevilles : ce qui dit si une lecture tient
SUIVI_SUR = 0.4  # score moyen de ces points sous lequel une image d'un trou est mal lue
MANQUANTES = 2  # images que ni l'un ni l'autre n'a su lire entre les deux suivis d'un trou, au plus
COMMUNES = 1  # images lues par les deux suivis d'un trou, au plus, une fois croisés
COTE_GARDE = 1920  # plus grand côté au-delà duquel une image est gardée réduite, d'un facteur entier (un film en 4K : de moitié)
QUALITE = 95  # des images gardées : 0,5 à 0,7 Mo chacune en 1080p
MEMOIRE_MAX = 500e6  # octets d'images gardées en mémoire ; au-delà, elles vont dans le dossier temporaire


# --- la grille d'images ------------------------------------------------------------------------------------------------------


def places(pts_s: float, fps: float, suivante: int) -> range:
    """Les places de la grille régulière (k / fps) que prend l'image montrée à `pts_s`, à partir de la prochaine libre : aucune
    pour une image de trop, plusieurs après un trou (cadence variable des téléphones)."""
    return range(suivante, max(suivante, math.floor(pts_s * fps + 0.5) + 1))


def ouvrir(chemin: Path):
    """La vidéo, décodée par le processeur seulement (#81)."""
    import cv2

    return cv2.VideoCapture(str(chemin), cv2.CAP_FFMPEG, [cv2.CAP_PROP_HW_ACCELERATION, cv2.VIDEO_ACCELERATION_NONE])


def images(chemin: Path, fps: float, voulues, max_s: float | None):
    """(place, image) pour chaque place voulue (`voulues(k)`), dans l'ordre, puis (nombre de places, None). Une image que le décodage ne rend pas est
    remplacée par la précédente : une place sautée décalerait toutes les suivantes."""
    import cv2

    lecteur = ouvrir(chemin)
    suivante, debut, n, derniere = 0, None, 0, None
    while lecteur.grab():
        ms = lecteur.get(cv2.CAP_PROP_POS_MSEC)
        t = ms / 1000 if ms > 0 or n == 0 else n / fps
        debut = t if debut is None else debut
        n += 1
        if max_s is not None and t - debut > max_s:
            break
        prises = places(t - debut, fps, suivante)
        suivante = prises.stop
        gardees = [k for k in prises if voulues(k)]
        if gardees:
            ok, image = lecteur.retrieve()
            derniere = image if ok else derniere
            if derniere is not None:
                yield from ((k, derniere) for k in gardees)
    lecteur.release()
    yield suivante, None


def en_parallele(taches, travail, ouvriers: int):
    """travail(tâche) pour chaque tâche, dans l'ordre ; peu de tâches attendent à la fois, pour ne pas garder la vidéo en mémoire."""
    with ThreadPoolExecutor(ouvriers) as pool:
        attente: deque = deque()
        for tache in taches:
            attente.append(pool.submit(travail, tache))
            if len(attente) > 2 * ouvriers:
                yield attente.popleft().result()
        while attente:
            yield attente.popleft().result()


# --- le détecteur ------------------------------------------------------------------------------------------------------------


def rangement(largeur: int, hauteur: int) -> tuple[float, list[tuple[int, int]]]:
    """L'échelle et le coin de chaque image dans l'entrée du détecteur : deux images quand elles y tiennent sans trop rapetisser."""
    seule = min(ENTREE / largeur, ENTREE / hauteur)
    moitie = ENTREE // 2
    if largeur >= hauteur:
        double, coins = min(ENTREE / largeur, moitie / hauteur), [(0, 0), (0, moitie)]
    else:
        double, coins = min(moitie / largeur, ENTREE / hauteur), [(0, 0), (moitie, 0)]
    return (double, coins) if double >= ECHELLE_MIN * seule else (seule, [(0, 0)])


def largeur_couloir(haut: int, large: int) -> int | None:
    """En colonnes ; None quand l'image n'est pas assez large pour y gagner."""
    bande = round(COULOIR * haut)
    return bande if bande <= 0.75 * large else None


def couloir(grises: np.ndarray) -> tuple[float, float] | None:
    """La bande verticale où ça bouge le plus, d'un bord à l'autre en part de la largeur : le trampoline, quand la caméra est fixe.
    None quand l'image n'est pas assez large pour y gagner, ou que le mouvement est partout."""
    n, haut, large = grises.shape
    bande = largeur_couloir(haut, large)
    if n < 2 or bande is None:
        return None
    colonnes = np.zeros(large)
    for avant, apres in pairwise(grises):
        colonnes += np.clip(np.abs(apres - avant) - BRUIT, 0, FORT - BRUIT).sum(0)
    if not colonnes.sum():
        return None
    sommes = np.convolve(colonnes, np.ones(bande), "valid")
    x = int(sommes.argmax())
    return (x / large, (x + bande) / large) if sommes[x] >= COULOIR_PART * colonnes.sum() else None


def carreaux(grise: np.ndarray, bande: tuple[float, float] | None) -> np.ndarray:
    """Le gris moyen de chaque carreau de la bande."""
    haut, large = grise.shape
    x0, x1 = (round(bande[0] * large), round(bande[1] * large)) if bande else (0, large)
    h, l = haut // CARREAU, (x1 - x0) // CARREAU
    return grise[: h * CARREAU, x0 : x0 + l * CARREAU].reshape(h, CARREAU, l, CARREAU).mean((1, 3))


def ordre_de_lecture(grises, bande: tuple[float, float] | None):
    """Pour chaque image du détecteur, au fil de l'eau, celle dont elle prend les personnes : elle-même s'il doit la lire, une plus
    ancienne si aucun carreau n'a changé depuis, None si elle est sautée au premier passage (une sur deux)."""
    change = lambda a, b: bool(np.abs(a - b).max() >= CHANGE)  # noqa: E731
    lue = paire = None  # la dernière image paire à lire, et la dernière image paire
    prise = 0  # l'image dont la dernière paire prend les personnes
    for k, grise in enumerate(grises):
        vue = carreaux(grise, bande)
        if k % 2 == 0:
            paire = vue
            if lue is None or change(vue, lue):
                lue, prise = vue, k
            yield prise
        elif not change(vue, paire):
            yield prise
        else:
            yield None


def trier_boites(dets: np.ndarray, echelle: float, coins: list[tuple[int, int]], largeur: int, hauteur: int, x_vue: int = 0) -> list[list[list[float]]]:
    """Les personnes de chaque image d'un passage, les plus sûres d'abord, en pixels de la vidéo. `largeur`, `hauteur` : ce que le
    détecteur a vu de l'image, à partir de la colonne `x_vue`."""
    sortie: list[list[list[float]]] = [[] for _ in coins]
    for x1, y1, x2, y2, score in sorted(dets.tolist(), key=lambda d: -d[4]):
        if score < SCORE_MIN:
            continue
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        i = max((k for k, (x, y) in enumerate(coins) if cx >= x and cy >= y), default=0)
        x0, y0 = coins[i]
        boite = [
            min(max((x1 - x0) / echelle, 0), largeur),
            min(max((y1 - y0) / echelle, 0), hauteur),
            min(max((x2 - x0) / echelle, 0), largeur),
            min(max((y2 - y0) / echelle, 0), hauteur),
        ]
        if boite[2] > boite[0] and boite[3] > boite[1] and len(sortie[i]) < PERSONNES_MAX:
            sortie[i].append([round(v + (0 if k % 2 else x_vue), 1) for k, v in enumerate(boite)])
    return sortie


# --- la pose -----------------------------------------------------------------------------------------------------------------


def cadre(boite: list[float]) -> tuple[float, float, float, float]:
    """Centre, largeur et hauteur de ce que lit le modèle de pose autour d'une boîte (cropAround de l'appli)."""
    x1, y1, x2, y2 = boite
    l, h, rapport = (x2 - x1) * MARGE, (y2 - y1) * MARGE, POSE_L / POSE_H
    large = l > h * rapport
    return (x1 + x2) / 2, (y1 + y2) / 2, l if large else h * rapport, l / rapport if large else h


def decoder(sx: np.ndarray, sy: np.ndarray, c: tuple[float, float, float, float]) -> list[list[float]]:
    """Les 26 points [x, y, score] en pixels de la vidéo : la meilleure case de chaque axe (deux par pixel d'entrée)."""
    cx, cy, l, h = c
    x = cx - l / 2 + sx.argmax(1) / 2 / POSE_L * l
    y = cy - h / 2 + sy.argmax(1) / 2 / POSE_H * h
    score = np.clip((sx.max(1) + sy.max(1)) / 2, 0, 1)
    return np.round(np.stack([x, y, score], 1), 3).tolist()


# --- la chaîne ----------------------------------------------------------------------------------------------------------------


class Regles:
    """scripts/natif.ts, lancé d'avance : il démarre pendant que la vidéo se décode. Un seul fil lui parle, dans l'ordre : dire n'attend pas."""

    def __init__(self):
        self.fil = ThreadPoolExecutor(1)
        self.demarrage = self.fil.submit(self._demarrer)

    def _demarrer(self) -> None:
        self.marque = paquet.empreinte()
        commande = paquet.script("natif", self.marque)
        self.p = subprocess.Popen(commande, cwd=RACINE, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")

    def _ecrire(self, question: dict) -> None:
        self.p.stdin.write(json.dumps(question) + "\n")
        self.p.stdin.flush()

    def _demander(self, question: dict) -> dict:
        self._ecrire(question)
        ligne = self.p.stdout.readline()
        if not ligne:
            sys.exit("scripts/natif.ts s'est arrêté")
        return json.loads(ligne)

    def dire(self, question: dict) -> None:
        """Ce qui n'a pas de réponse. Un échec se voit à la prochaine demande."""
        self.fil.submit(self._ecrire, question)

    def demander(self, question: dict) -> dict:
        self.demarrage.result()
        return self.fil.submit(self._demander, question).result()

    def finir(self) -> None:
        self.fil.shutdown()
        self.p.stdin.close()
        self.p.wait(30)


def ouvriers() -> int:
    """Passages d'un modèle en même temps, un cœur chacun : sur un poste chargé, un passage partagé attend toujours son cœur le plus lent."""
    return os.cpu_count() or 4


def session(nom: str):
    import onnxruntime as ort

    fichier = MODELES / nom
    if not fichier.exists():
        sys.exit(f"modèle absent : public/models/{nom} (npm run fetch-assets)")
    o = ort.SessionOptions()
    o.intra_op_num_threads = 1
    return ort.InferenceSession(str(fichier), o, providers=["CPUExecutionProvider"])


def en_gris(image: np.ndarray) -> np.ndarray:
    """La petite image grise, de 0 à 1."""
    import cv2

    haut, large = image.shape[:2]
    echelle = COTE_GRIS / max(haut, large)
    dim = (max(16, math.floor(large * echelle + 0.5)), max(16, math.floor(haut * echelle + 0.5)))
    return cv2.cvtColor(cv2.resize(image, dim, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY).astype(np.float32) / 255


class Detecteur:
    """Le détecteur sur les images d'une vidéo, dans le couloir s'il y en a un."""

    def __init__(self, modele, taille: tuple[int, int], bande: tuple[float, float] | None):
        self.largeur, self.hauteur = taille
        self.x0, self.x1 = (round(bande[0] * self.largeur), round(bande[1] * self.largeur)) if bande else (0, self.largeur)
        self.echelle, self.coins = rangement(self.x1 - self.x0, self.hauteur)
        self.dim = (max(1, int((self.x1 - self.x0) * self.echelle)), max(1, int(self.hauteur * self.echelle)))
        self.modele = modele

    def _lire(self, lot: list[tuple[int, object]]) -> list[tuple[int, list[list[float]]]]:
        """`lot` : (rang, de quoi obtenir l'image) de chaque image du passage."""
        import cv2

        toile = np.full((ENTREE, ENTREE, 3), GRIS, np.uint8)
        for (_, obtenir), (x, y) in zip(lot, self.coins):
            image = obtenir()
            part = image.shape[1] / self.largeur  # une image gardée peut être réduite
            vue = image[:, round(self.x0 * part) : round(self.x1 * part)]
            toile[y : y + self.dim[1], x : x + self.dim[0]] = cv2.resize(vue, self.dim, interpolation=cv2.INTER_AREA)
        modele = self.modele.result()
        entree = {modele.get_inputs()[0].name: toile.transpose(2, 0, 1)[None].astype(np.float32)}
        dets = modele.run(["dets"], entree)[0].reshape(-1, 5)
        vues = trier_boites(dets, self.echelle, self.coins, self.x1 - self.x0, self.hauteur, self.x0)
        return [(k, boites) for (k, _), boites in zip(lot, vues)]

    def lire(self, images, au_fur=None) -> dict[int, list[list[float]]]:
        """Les personnes de chaque image, de (rang, de quoi obtenir l'image). `au_fur` est appelé avec ce qui est lu, après chaque passage."""

        def lots():
            lot = []
            for image in images:
                lot.append(image)
                if len(lot) == len(self.coins):
                    yield lot
                    lot = []
            if lot:
                yield lot

        lues: dict[int, list[list[float]]] = {}
        for passage in en_parallele(lots(), self._lire, ouvriers()):
            lues.update(passage)
            if au_fur:
                au_fur(lues)
        return lues


def en_boites(liste: list[list[float]]) -> list[dict]:
    """Les personnes d'une image pour scripts/natif.ts."""
    return [dict(zip(("x1", "y1", "x2", "y2"), b)) for b in liste]


class Gardees:
    """Les images utiles de la vidéo (celles du détecteur), en JPEG : en mémoire, puis dans `dossier` quand il y en a trop. Compressées par
    plusieurs fils pendant que la vidéo se décode."""

    def __init__(self, taille: tuple[int, int], dossier: Path):
        self.taille = taille
        self.facteur = max(1, math.ceil(max(taille) / COTE_GARDE - 0.5))
        self.dossier = dossier
        self.fils = ThreadPoolExecutor(max(2, ouvriers() // 3))
        self.attente = threading.Semaphore(2 * ouvriers())  # images entières en mémoire, au plus
        self.promises: dict[int, object] = {}
        self.octets, self.verrou = 0, threading.Lock()

    def garder(self, place: int, image: np.ndarray) -> None:
        self.attente.acquire()
        self.promises[place] = self.fils.submit(self._comprimer, place, image)

    def _comprimer(self, place: int, image: np.ndarray):
        import cv2

        try:
            if self.facteur > 1:
                haut, large = image.shape[:2]
                image = cv2.resize(image, (large // self.facteur, haut // self.facteur), interpolation=cv2.INTER_AREA)
            octets = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, QUALITE])[1]
        finally:
            self.attente.release()
        with self.verrou:
            self.octets += len(octets)
            tient = self.octets <= MEMOIRE_MAX
        if tient:
            return octets
        fichier = self.dossier / f"{place}.jpg"
        fichier.write_bytes(octets.tobytes())
        return fichier

    def image(self, place: int) -> np.ndarray:
        import cv2

        garde = self.promises[place].result()
        return cv2.imdecode(np.fromfile(garde, np.uint8) if isinstance(garde, Path) else garde, cv2.IMREAD_COLOR)

    def fermer(self) -> None:
        self.fils.shutdown()


def cadre_de(travail: dict) -> tuple[float, float, float, float]:
    b = travail["box"]
    return cadre([b["x1"], b["y1"], b["x2"], b["y2"]])


def lire_pose(modele, image: np.ndarray, c: tuple[float, float, float, float], facteur: int) -> list[list[float]]:
    """Les 26 points lus dans le cadre `c` (en pixels de la vidéo). `image` : réduite de `facteur`."""
    import cv2

    cx, cy, l, h = c
    # Un pixel de l'image réduite est le milieu de `facteur` pixels.
    ex, ey, d = POSE_L / l, POSE_H / h, (facteur - 1) / 2
    m = np.array([[ex * facteur, 0, POSE_L / 2 + ex * (d - cx)], [0, ey * facteur, POSE_H / 2 + ey * (d - cy)]])
    vue = cv2.warpAffine(image, m, (POSE_L, POSE_H), flags=cv2.INTER_LINEAR)[:, :, ::-1]
    x = ((vue - MOYENNE) / ECART).transpose(2, 0, 1)[None].astype(np.float32)
    sx, sy = modele.run(["simcc_x", "simcc_y"], {modele.get_inputs()[0].name: x})
    return decoder(sx[0], sy[0], c)


class Poses:
    """La pose du sauteur à chaque travail (place, boîte) du plan. Un plan provisoire se lit d'avance, pendant que le détecteur relit : une pose
    dont la place et la boîte n'ont pas changé dans le plan définitif est celle qu'on aurait lue, les autres sont oubliées."""

    def __init__(self, modele, gardees: Gardees):
        self.modele, self.gardees = modele, gardees
        # D'avance, sur la moitié des processeurs : ce que le détecteur relit et le suivi dans les trous passent d'abord.
        self.avance, self.fils = ThreadPoolExecutor(max(1, ouvriers() // 2)), ThreadPoolExecutor(ouvriers())
        self.promises: dict[tuple, object] = {}

    @staticmethod
    def _cle(t: dict) -> tuple:
        return (t["frame"], *cadre_de(t))

    def _lire(self, t: dict) -> list[list[float]]:
        k = t["frame"]
        if k not in self.gardees.promises:  # une image que le décodage n'a pas rendue
            return [[0.0, 0.0, 0.0]] * 26
        return lire_pose(self.modele.result(), self.gardees.image(k), cadre_de(t), self.gardees.facteur)

    def d_avance(self, travaux: list[dict]) -> None:
        for t in travaux:
            self.promises[self._cle(t)] = self.avance.submit(self._lire, t)

    def lire(self, travaux: list[dict], connues: dict[int, list[list[float]]] | None = None) -> list[list[list[float]]]:
        """Dans l'ordre des travaux. `connues` : les poses déjà lues en suivant le sauteur."""
        connues = connues or {}
        # Ce qui n'a pas commencé change de file, ou s'oublie.
        lues = {cle: promise for cle, promise in self.promises.items() if not promise.cancel()}
        self.promises = {self._cle(t): lues.get(self._cle(t)) or self.fils.submit(self._lire, t) for t in travaux if t["frame"] not in connues}
        return [connues[t["frame"]] if t["frame"] in connues else self.promises[self._cle(t)].result() for t in travaux]

    def fermer(self) -> None:
        self.avance.shutdown()
        self.fils.shutdown()


# --- les trous du détecteur ---------------------------------------------------------------------------------------------------


class Suivi:
    """Le sauteur suivi d'une image à la suivante par sa pose : chaque lecture dit où regarder ensuite."""

    def __init__(self, lire, boite: list[float], taille: float, pas: int):
        self.lire, self.taille, self.pas = lire, taille, pas  # `pas` : places d'une image à la suivante
        self.poses: dict[int, list[list[float]]] = {}
        self.boites: dict[int, list[float]] = {}
        self.boite, self.bassin, self.vitesse, self.perdu = boite, None, np.zeros(2), 0

    def avancer(self, k: int) -> None:
        """Lit l'image `k`, voisine de la précédente. Deux images de suite mal lues : le sauteur est perdu."""
        if self.perdu >= 2:
            return
        b = [v + d for v, d in zip(self.boite, (*self.vitesse, *self.vitesse))]
        points = np.array(self.lire(k, cadre(b)))
        if points[TRONC, 2].mean() < SUIVI_SUR:
            self.perdu, self.boite = self.perdu + 1, b
            return
        bassin = points[BASSIN, :2].mean(0)
        if self.bassin is not None:
            self.vitesse = (bassin - self.bassin) / (1 + self.perdu)
        self.perdu, self.bassin = 0, bassin
        vus = points[points[:, 2] >= SCORE_MIN, :2]
        bas, haut = vus.min(0), vus.max(0)
        demi = max(*(haut - bas) * 0.55, self.taille * 0.3)  # un carré : le corps tourne
        cx, cy = (bas + haut) / 2
        self.boite = [cx - demi, cy - demi, cx + demi, cy + demi]
        self.poses[k], self.boites[k] = points.tolist(), self.boite


def ensemble(a: list[list[float]], b: list[list[float]], taille: float) -> bool:
    """Les deux lectures d'une image sont celles du même corps, dans le même sens : bassin et cou au même endroit."""
    a, b = np.array(a), np.array(b)
    return all(np.hypot(*(a[p, :2].mean(0) - b[p, :2].mean(0))) < 0.2 * taille for p in (BASSIN, EPAULES))


def se_rejoignent(avant: Suivi, apres: Suivi) -> int | None:
    """La dernière place à prendre au suivi qui vient d'avant, si les deux suivent le même corps ; None sinon. Ou bien ils ont lu une même
    image pareil, ou bien il manque peu d'images entre eux et chacun, à sa vitesse, arrive où l'autre s'est arrêté."""
    communes = sorted(k for k in avant.poses if k in apres.poses and ensemble(avant.poses[k], apres.poses[k], avant.taille))
    if communes:
        return communes[len(communes) // 2]
    if not avant.poses or not apres.poses:
        return None
    k, l = max(avant.poses), min(apres.poses)
    if not 0 < l - k <= MANQUANTES * avant.pas:
        return None
    ecart = apres.bassin - avant.bassin
    # La vitesse change peu en si peu d'images : la moyenne des deux, quand les deux sont connues.
    vitesses = [v for v in (avant.vitesse, -apres.vitesse) if v.any()]
    prevu = np.mean(vitesses, axis=0) * (l - k) / avant.pas if vitesses else np.zeros(2)
    return k if np.hypot(*(ecart - prevu)) < 0.25 * avant.taille else None


def continuer(avant: Suivi, places: list[int], vues: list[dict]) -> dict[int, tuple[list[float], list[list[float]]]]:
    """Le détecteur a pu reprendre quelqu'un d'autre au bout du trou, un juge assis derrière la toile : le suivi qui vient d'avant continue
    jusqu'à être deux fois de suite là où le détecteur voit le sauteur. Rien s'il n'y arrive pas."""
    vu = {v["frame"]: [v["box"][k] for k in ("x1", "y1", "x2", "y2")] for v in vues}
    de_suite, debut = 0, min(avant.poses, default=None)
    for k in places:
        avant.avancer(k)
        if avant.perdu >= 2:
            return {}
        if k in vu and k in avant.poses:
            (x1, y1, x2, y2), (a1, b1, a2, b2) = vu[k], avant.boites[k]
            pres = np.hypot((x1 + x2 - a1 - a2) / 2, (y1 + y2 - b1 - b2) / 2) < 0.25 * avant.taille
            de_suite = de_suite + 1 if pres and max(x2 - x1, y2 - y1) > 0.4 * avant.taille else 0
            if de_suite == 2:
                return {k: (avant.boites[k], avant.poses[k]) for k in avant.poses if k != debut}
    return {}


def combler(places: list[int], lire, trou: dict) -> dict[int, tuple[list[float], list[list[float]]]]:
    """{place: (boîte, pose)} des images d'un trou, lues depuis ses deux bords ; rien si les deux suivis ne se rejoignent pas."""
    bords = [[trou[c][k] for k in ("x1", "y1", "x2", "y2")] for c in ("before", "after")]
    taille = max(max(b[2] - b[0], b[3] - b[1]) for b in bords)
    suite = [k for k in places if k > trou["to"]]
    places = [k for k in places if k <= trou["to"]]
    if len(places) < 2:  # la vidéo s'arrête là
        return {}
    avant, apres = (Suivi(lire, b, taille, places[1] - places[0]) for b in bords)
    i, j = 0, len(places) - 1
    # Chacun son tour, jusqu'à se croiser ; puis quelques images lues par les deux pour s'assurer que c'est le même corps.
    while i <= j + COMMUNES and i < len(places) and j >= 0 and min(avant.perdu, apres.perdu) < 2:
        if avant.perdu < 2:
            avant.avancer(places[i])
            i += 1
        if apres.perdu < 2 and i <= j + COMMUNES:
            apres.avancer(places[j])
            j -= 1
    milieu = se_rejoignent(avant, apres)
    if milieu is None:
        return continuer(avant, places[i:] + suite, trou["next"])
    choisi = lambda k: avant if k <= milieu else apres  # noqa: E731
    return {k: (choisi(k).boites[k], choisi(k).poses[k]) for k in places[1:-1] if k in choisi(k).poses}


def fin_du_trou(trou: dict) -> int:
    """La dernière image qui sert à le combler : la dernière vue du détecteur qui suit."""
    return max([trou["to"], *(v["frame"] for v in trou["next"])])


def suivre_dans_les_trous(modele, gardees: Gardees, places: list[int], trous: list[dict]) -> dict[int, tuple[list[float], list[list[float]]]]:
    """{place: (boîte, pose)} du sauteur là où le détecteur l'a perdu, parmi les `places` gardées. Une image que deux trous partagent : le
    premier l'emporte, il vient d'un moment où le détecteur voyait bien le sauteur."""
    modele = modele.result()

    def travail(trou: dict):
        dedans = [k for k in places if trou["from"] <= k <= fin_du_trou(trou)]
        return combler(dedans, lambda k, c: lire_pose(modele, gardees.image(k), c, gardees.facteur), trou)

    suivies: dict[int, tuple[list[float], list[list[float]]]] = {}
    for comble in en_parallele(sorted(trous, key=lambda t: t["from"]), travail, ouvriers()):
        for k, v in comble.items():
            suivies.setdefault(k, v)
    return suivies


class Vues:
    """Ce que le premier regard sur la vidéo donne : les petites images grises, l'ordre de lecture, le nombre de places de la grille. Chaque
    image part aux règles dès que ses personnes sont connues."""

    def __init__(self, regles: Regles):
        self.regles = regles
        self.grises: list[np.ndarray] = []
        self.source: list[int | None] = []
        self.nombre = self.parties = 0

    def envoyer(self, lues: dict[int, list[list[float]]]) -> None:
        """Les images, dans l'ordre, jusqu'à la première dont le détecteur n'a pas encore lu les personnes."""
        while self.parties < len(self.source):
            source = self.source[self.parties]
            if source is not None and source not in lues:
                return
            octets = (self.grises[self.parties] * 255).round().astype(np.uint8)
            boites = None if source is None else en_boites(lues[source])
            self.regles.dire({"seen": {"gray": base64.b64encode(octets.tobytes()).decode("ascii"), "boxes": boites}})
            self.parties += 1


def detecter_en_hauteur(video: Path, fps: float, pas: int, max_s: float | None, modele, gardees: Gardees, vues: Vues) -> Detecteur:
    """Sans couloir à chercher, chaque image va au détecteur dès qu'elle est là."""
    detecteur = Detecteur(modele, gardees.taille, None)

    def arrivees():
        for n, image in images(video, fps, lambda n: n % pas == 0, max_s):
            if image is None:
                vues.nombre = n
                continue
            gardees.garder(n, image)
            vues.grises.append(en_gris(image))
            yield n // pas, image

    # L'ordre se décide image par image : il en demande une grise, `arrivees` vient de la ranger.
    ordre = ordre_de_lecture((vues.grises[k] for k in count()), None)

    def a_lire():
        for k, image in arrivees():
            vues.source.append(next(ordre))
            if vues.source[k] == k:
                yield k, lambda image=image: image

    vues.envoyer(detecteur.lire(a_lire(), vues.envoyer))
    return detecteur


def detecter_en_largeur(video: Path, fps: float, pas: int, max_s: float | None, modele, gardees: Gardees, vues: Vues) -> Detecteur:
    """Le couloir se cherche sur toute la vidéo avant que le détecteur commence, sur les images gardées."""
    grises = []
    for n, image in images(video, fps, lambda n: n % pas == 0, max_s):
        if image is None:
            vues.nombre = n
        else:
            # Hors du fil qui décode : sur un film en 4K, réduire une image prend presque le temps de la décoder.
            grises.append(gardees.fils.submit(en_gris, image))
            gardees.garder(n, image)
    vues.grises = [g.result() for g in grises]
    bande = couloir(np.stack(vues.grises)) if vues.grises else None
    vues.source = list(ordre_de_lecture(vues.grises, bande))
    detecteur = Detecteur(modele, gardees.taille, bande)
    vues.envoyer(detecteur.lire(des_gardees(gardees, pas, [k for k, source in enumerate(vues.source) if source == k]), vues.envoyer))
    return detecteur


def des_gardees(gardees: Gardees, pas: int, rangs: list[int]):
    """(rang, de quoi obtenir l'image) pour le détecteur."""
    return ((k, lambda k=k: gardees.image(k * pas)) for k in rangs)


def analyser(video: Path, identifiant: str, sortie: Path, max_s: float | None) -> None:
    import cv2

    with ThreadPoolExecutor(2) as pool, tempfile.TemporaryDirectory() as d:
        # Ce qui ne dépend pas de la vidéo démarre avant qu'elle s'ouvre.
        regles, modele, modele_pose = Regles(), pool.submit(session, DETECTEUR), pool.submit(session, POSE)
        lecteur = ouvrir(video)
        ok, premiere = lecteur.read()
        fps = lecteur.get(cv2.CAP_PROP_FPS) or 30.0
        lecteur.release()
        if not ok:
            sys.exit("vidéo illisible")
        hauteur, largeur = premiere.shape[:2]
        pas = pas_detecteur(fps)
        haut, large = en_gris(premiere).shape
        regles.dire({"start": {"width": largeur, "height": hauteur, "gray": {"width": large, "height": haut}}})
        gardees, vues = Gardees((largeur, hauteur), Path(d)), Vues(regles)
        detecter = detecter_en_largeur if largeur_couloir(haut, large) else detecter_en_hauteur
        detecteur = detecter(video, fps, pas, max_s, modele, gardees, vues)
        suite = regles.demander({"look": {"clip": {"width": largeur, "height": hauteur, "fps": fps, "count": vues.nombre}}})
        lecture = Poses(modele_pose, gardees)
        lecture.d_avance(suite["jobs"])
        relues = detecteur.lire(des_gardees(gardees, pas, suite["look"]))
        trous = regles.demander({"gaps": {"read": [[k, en_boites(b)] for k, b in relues.items()]}})["gaps"]
        suivies = suivre_dans_les_trous(modele_pose, gardees, sorted(gardees.promises), trous)
        portees = [{"frame": k, "box": en_boites([b])[0]} for k, (b, _) in sorted(suivies.items())]
        travaux = regles.demander({"plan": {"carried": portees}})["jobs"]
        poses = lecture.lire(travaux, {k: p for k, (_, p) in suivies.items()})
        lecture.fermer()
        gardees.fermer()
        sortie.mkdir(parents=True, exist_ok=True)
        fichier = (sortie / f"{identifiant}.pose.json").resolve()
        regles.demander({"serie": {"id": identifiant, "poses": poses, "sortie": str(fichier), "empreinte": regles.marque}})
        regles.finir()


def pas_detecteur(fps: float) -> int:
    """Une image sur combien pour le détecteur : 10 par seconde environ (stridesOf de src/analysis/nativeChain.ts) ; la pose lit les mêmes."""
    return 1 if fps <= 10 else min(8, max(1, math.floor(fps / 10 + 0.5)))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--video", type=Path, required=True)
    p.add_argument("--id", required=True)
    p.add_argument("--sortie", type=Path, required=True)
    p.add_argument("--max", type=float)
    a = p.parse_args()
    analyser(a.video, a.id, a.sortie, a.max)


if __name__ == "__main__":
    main()
