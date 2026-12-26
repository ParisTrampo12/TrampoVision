"""La chaîne native (E5, #54) : les poses d'une vidéo sans navigateur, au plus près de la durée de la vidéo sur un processeur.

    python amont.py --video <fichier> --id <id> --sortie <dossier> [--max <secondes>]

Écrit <dossier>/<id>.pose.json (contrat : README.md de ce dossier). Les modèles sont ceux de l'appli (public/models : YOLOX-s
HumanArt, RTMPose-m Halpe26), les règles aussi (scripts/natif.ts, src/analysis/nativeChain.ts). Ce qui la rend économe :
- le détecteur lit deux images par passage : seulement le couloir où ça bouge, trouvé sans modèle en comparant de petites images grises.
  Le sauteur y est plus grand que dans l'image entière. Sans couloir net (caméra qui bouge), l'image entière ;
- il lit d'abord une image sur deux ; les personnes des images sautées sont placées à mi-chemin. Il ne relit ces images que là où le
  sauteur est perdu, sans redécoder la vidéo : elles attendent en mémoire, réduites à sa taille ;
- il ne relit pas une image où rien n'a changé depuis la dernière lue : les personnes y sont aux mêmes places ;
- un film en hauteur, sans couloir possible, n'est décodé qu'une fois : ses images attendent la pose en mémoire, réduites si le sauteur y
  reste plus grand que ce que lit le modèle ;
- le sauteur est choisi sur les boîtes ; la pose n'est lue que pour lui, à pleine cadence pendant ses vols seulement ;
- là où le détecteur perd le sauteur entre deux vues (surtout en plein salto, la tête en bas), la pose le suit d'une image à la suivante,
  depuis les deux bords du trou ; le trou n'est comblé que si les deux suivis se rejoignent sur le même corps, ou si celui qui vient
  d'avant retrouve plus loin le sauteur vu par le détecteur ;
- décodage et modèles travaillent en même temps.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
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
COULOIR_PART = 0.4  # part du mouvement de l'image qu'il doit contenir (une caméra qui bouge le répartit partout : 0,32 en 16:9)
BRUIT, FORT = 0.05, 0.25  # écart de gris entre deux images qui commence à compter, et au-delà duquel il ne compte pas plus
CARREAU, CHANGE = 4, 0.08  # côté des carreaux des images grises, et écart moyen d'un carreau au-delà duquel l'image a changé
GARDEES_MAX = 1200  # images sautées gardées en mémoire (0,5 à 0,7 Mo chacune) : 4 à 5 min de film ; au-delà, elles sont lues d'office
BASSIN, EPAULES = [11, 12], [5, 6]
TRONC = [0, 5, 6, 11, 12, 13, 14, 15, 16]  # nez, épaules, hanches, genoux, chevilles : ce qui dit si une lecture tient
SUIVI_SUR = 0.4  # score moyen de ces points sous lequel une image d'un trou est mal lue
MANQUANTES = 5  # images que ni l'un ni l'autre n'a su lire entre les deux suivis d'un trou, au plus
COMMUNES = 3  # images lues par les deux suivis d'un trou, au plus, une fois croisés
TROUS_EN_VOL = 4  # leurs images attendent en mémoire
COTE_GARDE = 960  # hauteur au plus d'une image gardée pour la pose (réduite d'un facteur entier)
GARDEES_POSE_MAX = 800e6  # octets d'images gardées pour la pose ; au-delà, la vidéo est décodée une seconde fois


# --- la grille d'images ------------------------------------------------------------------------------------------------------


def places(pts_s: float, fps: float, suivante: int) -> range:
    """Les places de la grille régulière (k / fps) que prend l'image montrée à `pts_s`, à partir de la prochaine libre : aucune
    pour une image de trop, plusieurs après un trou (cadence variable des téléphones)."""
    return range(suivante, max(suivante, math.floor(pts_s * fps + 0.5) + 1))


def images(chemin: Path, fps: float, voulues, max_s: float | None):
    """(place, image) pour chaque place voulue (`voulues(k)`), dans l'ordre, puis (nombre de places, None)."""
    import cv2

    lecteur = cv2.VideoCapture(str(chemin))
    suivante, debut, n = 0, None, 0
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
            if ok:
                yield from ((k, image) for k in gardees)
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
            yield k if k >= 2 * GARDEES_MAX else None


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
    """scripts/natif.ts, lancé d'avance : il démarre pendant que la vidéo se décode."""

    def __init__(self, marque: str):
        self.p = subprocess.Popen(paquet.script("natif", marque), cwd=RACINE, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")

    def demander(self, question: dict) -> dict:
        self.p.stdin.write(json.dumps(question) + "\n")
        self.p.stdin.flush()
        ligne = self.p.stdout.readline()
        if not ligne:
            sys.exit("scripts/natif.ts s'est arrêté")
        return json.loads(ligne)

    def finir(self) -> None:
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
    import cv2

    haut, large = image.shape[:2]
    echelle = COTE_GRIS / max(haut, large)
    dim = (max(16, math.floor(large * echelle + 0.5)), max(16, math.floor(haut * echelle + 0.5)))
    return cv2.cvtColor(cv2.resize(image, dim, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY).astype(np.float32) / 255


class Detecteur:
    """Le détecteur sur les images d'une vidéo, dans le couloir s'il y en a un."""

    def __init__(self, modele, taille: tuple[int, int], bande: tuple[float, float] | None):
        largeur, self.hauteur = taille
        self.x0, self.x1 = (round(bande[0] * largeur), round(bande[1] * largeur)) if bande else (0, largeur)
        self.echelle, self.coins = rangement(self.x1 - self.x0, self.hauteur)
        self.dim = (max(1, int((self.x1 - self.x0) * self.echelle)), max(1, int(self.hauteur * self.echelle)))
        self.modele = modele
        self.gardees: dict[int, np.ndarray] = {}

    def _lire(self, lot: list[tuple[int, np.ndarray]]) -> list[tuple[int, list[list[float]]]]:
        toile = np.full((ENTREE, ENTREE, 3), GRIS, np.uint8)
        for (_, petite), (x, y) in zip(lot, self.coins):
            toile[y : y + self.dim[1], x : x + self.dim[0]] = petite
        modele = self.modele.result()
        entree = {modele.get_inputs()[0].name: toile.transpose(2, 0, 1)[None].astype(np.float32)}
        dets = modele.run(["dets"], entree)[0].reshape(-1, 5)
        vues = trier_boites(dets, self.echelle, self.coins, self.x1 - self.x0, self.hauteur, self.x0)
        return [(k, boites) for (k, _), boites in zip(lot, vues)]

    def _passages(self, petites) -> dict[int, list[list[float]]]:
        def lots():
            lot = []
            for petite in petites:
                lot.append(petite)
                if len(lot) == len(self.coins):
                    yield lot
                    lot = []
            if lot:
                yield lot

        return {k: b for passage in en_parallele(lots(), self._lire, ouvriers()) for k, b in passage}

    def premier_passage(self, vues) -> dict[int, list[list[float]]]:
        """Les personnes des images à lire, de (rang, image, rang de celle dont elle prend les personnes) ; les images sautées sont
        gardées, réduites, pour `relire`."""
        import cv2

        def petites():
            for k, image, source in vues:
                if source not in (None, k):
                    continue
                petite = cv2.resize(image[:, self.x0 : self.x1], self.dim, interpolation=cv2.INTER_AREA)
                if source is None:
                    self.gardees[k] = petite
                else:
                    yield k, petite

        return self._passages(petites())

    def relire(self, places: list[int]) -> dict[int, list[list[float]]]:
        vues = self._passages((k, self.gardees[k]) for k in places if k in self.gardees)
        self.gardees.clear()
        return vues


def en_boites(liste: list[list[float]]) -> list[dict]:
    """Les personnes d'une image pour scripts/natif.ts."""
    return [dict(zip(("x1", "y1", "x2", "y2"), b)) for b in liste]


class Gardees:
    """Les images d'un film en hauteur, réduites, en attendant qu'on sache où est le sauteur. Trop d'images : aucune n'est gardée."""

    def __init__(self, hauteur: int):
        self.facteur = max(1, math.ceil(hauteur / COTE_GARDE))
        self.images: dict[int, np.ndarray] | None = {}
        self.octets = 0

    def garder(self, place: int, image: np.ndarray) -> None:
        import cv2

        if self.images is None:
            return
        if self.facteur > 1:
            image = cv2.resize(image, (image.shape[1] // self.facteur, image.shape[0] // self.facteur), interpolation=cv2.INTER_AREA)
        self.octets += image.nbytes
        self.images[place] = image
        if self.octets > GARDEES_POSE_MAX:
            self.images = None

    def suffisent(self, travaux: list[dict]) -> bool:
        """Vrai si, presque partout, le modèle de pose rapetisse encore ce qu'il lit dans l'image gardée : la réduire n'a rien ôté."""
        if self.images is None or not travaux:
            return False
        grands = sum(cadre_de(t)[3] >= self.facteur * POSE_H for t in travaux) if self.facteur > 1 else len(travaux)
        return grands >= 0.9 * len(travaux)


def cadre_de(travail: dict) -> tuple[float, float, float, float]:
    b = travail["box"]
    return cadre([b["x1"], b["y1"], b["x2"], b["y2"]])


def lire_pose(modele, image: np.ndarray, c: tuple[float, float, float, float], facteur: int, x0: int = 0) -> list[list[float]]:
    """Les 26 points lus dans le cadre `c` (en pixels de la vidéo). `image` : réduite de `facteur`, à partir de sa colonne `x0`."""
    import cv2

    cx, cy, l, h = c
    # Un pixel de l'image réduite est le milieu de `facteur` pixels.
    ex, ey, d = POSE_L / l, POSE_H / h, (facteur - 1) / 2
    m = np.array([[ex * facteur, 0, POSE_L / 2 + ex * (d + x0 * facteur - cx)], [0, ey * facteur, POSE_H / 2 + ey * (d - cy)]])
    vue = cv2.warpAffine(image, m, (POSE_L, POSE_H), flags=cv2.INTER_LINEAR)[:, :, ::-1]
    x = ((vue - MOYENNE) / ECART).transpose(2, 0, 1)[None].astype(np.float32)
    sx, sy = modele.run(["simcc_x", "simcc_y"], {modele.get_inputs()[0].name: x})
    return decoder(sx[0], sy[0], c)


def lire_poses(modele, vues, facteur: int, travaux: list[dict], connues: dict[int, list[list[float]]] | None = None) -> list[list[list[float]]]:
    """La pose du sauteur à chaque travail (place, boîte) du plan, dans l'ordre. `vues` : (place, image réduite de `facteur`).
    `connues` : celles déjà lues en suivant le sauteur dans un trou."""
    connues = connues or {}
    par_place = {t["frame"]: cadre_de(t) for t in travaux if t["frame"] not in connues}
    modele = modele.result()

    def lire(tache):
        k, image = tache
        return k, lire_pose(modele, image, par_place[k], facteur)

    lues = {**connues, **dict(en_parallele(((k, i) for k, i in vues if i is not None and k in par_place), lire, ouvriers()))}
    vide = [[0.0, 0.0, 0.0]] * 26  # une image que le second décodage n'a pas rendue
    return [lues.get(t["frame"], vide) for t in travaux]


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


def images_des_trous(vues, trous: list[dict], fin: int, facteur: int):
    """(trou, images, première colonne) de chaque trou dès qu'elles sont toutes là : les images de sa durée et celles de ses vues suivantes,
    réduites aux colonnes où le sauteur peut être."""
    attente = deque(sorted(trous, key=lambda t: t["from"]))
    ouverts: list[tuple[int, dict, dict[int, np.ndarray], int, int]] = []
    for k, image in vues:
        if image is None or not (attente or ouverts):
            break
        while attente and attente[0]["from"] <= k:
            t = attente.popleft()
            bords = (t["before"], t["after"])
            marge = 1.5 * max(max(b["x2"] - b["x1"], b["y2"] - b["y1"]) for b in bords)
            x0 = max(0, int((min(b["x1"] for b in bords) - marge) / facteur))
            x1 = math.ceil((max(b["x2"] for b in bords) + marge) / facteur)
            ouverts.append((fin_du_trou(t), t, {}, x0, x1))
        if k % fin == 0:
            for _, _, images, x0, x1 in ouverts:
                images[k] = image[:, x0:x1].copy()
        for ouvert in [o for o in ouverts if o[0] <= k]:
            ouverts.remove(ouvert)
            yield ouvert[1], ouvert[2], ouvert[3]
    for _, t, images, x0, _ in ouverts:  # la vidéo s'est arrêtée avant
        yield t, images, x0


def suivre_dans_les_trous(modele, vues, facteur: int, trous: list[dict], fin: int) -> dict[int, tuple[list[float], list[list[float]]]]:
    """{place: (boîte, pose)} du sauteur là où le détecteur l'a perdu. Une image que deux trous partagent : le premier l'emporte, il vient
    d'un moment où le détecteur voyait bien le sauteur."""
    modele = modele.result()

    def travail(lot):
        trou, images, x0 = lot
        return combler(sorted(images), lambda k, c: lire_pose(modele, images[k], c, facteur, x0), trou)

    suivies: dict[int, tuple[list[float], list[list[float]]]] = {}
    for comble in en_parallele(images_des_trous(vues, trous, fin, facteur), travail, TROUS_EN_VOL):
        for k, v in comble.items():
            suivies.setdefault(k, v)
    return suivies


class Vues:
    """Ce que le premier regard sur la vidéo a donné : les petites images grises, l'ordre de lecture, le nombre de places de la grille."""

    def __init__(self):
        self.grises: list[np.ndarray] = []
        self.source: list[int | None] = []
        self.nombre = 0


def detecter_en_hauteur(video: Path, fps: float, pas: int, taille: tuple[int, int], max_s: float | None, modele) -> tuple[Vues, Detecteur, dict, Gardees]:
    """Tout en un décodage : sans couloir à chercher, chaque image va au détecteur dès qu'elle est là."""
    vues, gardees, fin = Vues(), Gardees(taille[1]), pas_pose(fps)
    detecteur = Detecteur(modele, taille, None)

    def arrivees():
        for n, image in images(video, fps, lambda n: n % fin == 0, max_s):  # `fin` divise `pas`
            if image is None:
                vues.nombre = n
                continue
            gardees.garder(n, image)
            if n % pas == 0:
                vues.grises.append(en_gris(image))
                yield n // pas, image

    # L'ordre se décide image par image : il en demande une grise, `arrivees` vient de la ranger.
    ordre = ordre_de_lecture((vues.grises[k] for k in count()), None)

    def ordonnees():
        for k, image in arrivees():
            vues.source.append(next(ordre))
            yield k, image, vues.source[k]

    return vues, detecteur, detecteur.premier_passage(ordonnees()), gardees


def detecter_en_largeur(video: Path, fps: float, pas: int, taille: tuple[int, int], max_s: float | None, modele) -> tuple[Vues, Detecteur, dict, None]:
    """Deux décodages : le couloir se cherche sur toute la vidéo avant que le détecteur commence."""
    vues = Vues()
    for n, image in images(video, fps, lambda n: n % pas == 0, max_s):
        if image is None:
            vues.nombre = n
        else:
            vues.grises.append(en_gris(image))
    bande = couloir(np.stack(vues.grises)) if vues.grises else None
    vues.source = list(ordre_de_lecture(vues.grises, bande))
    detecteur = Detecteur(modele, taille, bande)
    utiles = lambda n: n % pas == 0 and n // pas < len(vues.source) and vues.source[n // pas] in (None, n // pas)  # noqa: E731
    arrivees = ((n // pas, i, vues.source[n // pas]) for n, i in images(video, fps, utiles, max_s) if i is not None)
    return vues, detecteur, detecteur.premier_passage(arrivees), None


def analyser(video: Path, identifiant: str, sortie: Path, max_s: float | None) -> None:
    import cv2

    lecteur = cv2.VideoCapture(str(video))
    ok, premiere = lecteur.read()
    fps = lecteur.get(cv2.CAP_PROP_FPS) or 30.0
    lecteur.release()
    if not ok:
        sys.exit("vidéo illisible")
    hauteur, largeur = premiere.shape[:2]
    pas, taille = pas_detecteur(fps), (largeur, hauteur)
    with ThreadPoolExecutor(3) as pool, tempfile.TemporaryDirectory() as d:
        marque = paquet.empreinte()
        attente, modele_pose = pool.submit(Regles, marque), pool.submit(session, POSE)
        detecter = detecter_en_largeur if largeur_couloir(*en_gris(premiere).shape) else detecter_en_hauteur
        vues, detecteur, lues, gardees = detecter(video, fps, pas, taille, max_s, pool.submit(session, DETECTEUR))
        regles = attente.result()
        fichier = Path(d) / "gris.f32"
        haut, large = en_gris(premiere).shape
        fichier.write_bytes(b"".join(g.astype("<f4").tobytes() for g in vues.grises))
        clip = {"width": largeur, "height": hauteur, "fps": fps, "count": vues.nombre}
        boites = [None if k is None else en_boites(lues.get(k, [])) for k in vues.source]
        perdues = regles.demander({"look": {"clip": clip, "boxes": boites, "grays": str(fichier), "gray": {"width": large, "height": haut}}})["look"]
        relues = detecteur.relire(perdues)
        trous = regles.demander({"gaps": {"read": [[k, en_boites(b)] for k, b in relues.items()]}})["gaps"]
        travaux = regles.demander({"plan": {"carried": []}})["jobs"]
        # Les images gardées en mémoire suffisent, ou la vidéo est décodée de nouveau.
        en_memoire = gardees is not None and gardees.suffisent([*travaux, *({"box": t[b]} for t in trous for b in ("before", "after"))])

        def vues_de(voulues) -> tuple:
            return (gardees.images.items(), gardees.facteur) if en_memoire else (images(video, fps, voulues, max_s), 1)

        connues: dict[int, list[list[float]]] = {}
        if trous:
            pendant = lambda k: any(t["from"] <= k <= fin_du_trou(t) for t in trous)  # noqa: E731
            suivi = pool.submit(suivre_dans_les_trous, modele_pose, *vues_de(pendant), trous, pas_pose(fps))
            if en_memoire:  # pendant ce temps, les poses que les trous ne changeront pas
                surs = [t for t in travaux if not pendant(t["frame"])]
                deja = {t["frame"]: (t["box"], p) for t, p in zip(surs, lire_poses(modele_pose, *vues_de(None), surs))}
            else:
                deja = {}
            suivies = suivi.result()
            travaux = regles.demander({"plan": {"carried": [{"frame": k, "box": en_boites([b])[0]} for k, (b, _) in sorted(suivies.items())]}})["jobs"]
            connues = {t["frame"]: deja[t["frame"]][1] for t in travaux if deja.get(t["frame"], (None,))[0] == t["box"]}
            connues.update({k: p for k, (_, p) in suivies.items()})
        voulues = {t["frame"] for t in travaux} - set(connues)
        poses = lire_poses(modele_pose, *vues_de(voulues.__contains__), travaux, connues)
        sortie.mkdir(parents=True, exist_ok=True)
        regles.demander({"serie": {"id": identifiant, "poses": poses, "sortie": str((sortie / f"{identifiant}.pose.json").resolve()), "empreinte": marque}})
        regles.finir()


def pas_detecteur(fps: float) -> int:
    """Une image sur combien pour le détecteur : 10 par seconde environ (stridesOf de src/analysis/nativeChain.ts)."""
    return 1 if fps <= 10 else min(8, max(1, math.floor(fps / 10 + 0.5)))


def pas_pose(fps: float) -> int:
    """Une image sur combien pour la pose : 30 par seconde au plus, sur la grille du détecteur (`fine` de stridesOf)."""
    pas = pas_detecteur(fps)
    voulu = 1 if fps <= 30 else min(8, max(1, math.floor(fps / 30 + 0.5)))
    return next(d for d in range(min(voulu, pas), 0, -1) if pas % d == 0)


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
