"""La chaîne native (E5, #54) : les poses d'une vidéo sans navigateur, au plus près de la durée de la vidéo sur un processeur.

    python amont.py --video <fichier> --id <id> --sortie <dossier> [--max <secondes>]

Écrit <dossier>/<id>.pose.json (contrat : README.md de ce dossier). Les modèles sont ceux de l'appli (public/models : YOLOX-s
HumanArt, RTMPose-m Halpe26), les règles aussi (scripts/natif.ts, src/analysis/nativeChain.ts). Ce qui la rend économe :
- le détecteur lit deux images par passage : seulement le couloir où ça bouge, trouvé sans modèle en comparant de petites images grises.
  Le sauteur y est plus grand que dans l'image entière. Sans couloir net (caméra qui bouge), l'image entière ;
- il lit d'abord une image sur deux ; les personnes des images sautées sont placées à mi-chemin. Il ne relit ces images que là où le
  sauteur est perdu, sans redécoder la vidéo : elles attendent en mémoire, réduites à sa taille ;
- il ne relit pas une image où rien n'a changé depuis la dernière lue : les personnes y sont aux mêmes places ;
- le sauteur est choisi sur les boîtes ; la pose n'est lue que pour lui, à pleine cadence pendant ses vols seulement ;
- décodage et modèles travaillent en même temps.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise
from pathlib import Path

import numpy as np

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
LARGEUR_GRISE = 160
COULOIR = 0.5625  # largeur du couloir, en hauteurs d'image
COULOIR_PART = 0.4  # part du mouvement de l'image qu'il doit contenir (une caméra qui bouge le répartit partout : 0,32 en 16:9)
BRUIT, FORT = 0.05, 0.25  # écart de gris entre deux images qui commence à compter, et au-delà duquel il ne compte pas plus
CARREAU, CHANGE = 4, 0.08  # côté des carreaux des images grises, et écart moyen d'un carreau au-delà duquel l'image a changé
GARDEES_MAX = 1200  # images sautées gardées en mémoire (0,5 à 0,7 Mo chacune) : 4 à 5 min de film ; au-delà, elles sont lues d'office
EN_VOL = 2  # passages du détecteur en même temps
EN_VOL_POSE = 4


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


def couloir(grises: np.ndarray) -> tuple[float, float] | None:
    """La bande verticale où ça bouge le plus, d'un bord à l'autre en part de la largeur : le trampoline, quand la caméra est fixe.
    None quand l'image n'est pas assez large pour y gagner, ou que le mouvement est partout."""
    n, haut, large = grises.shape
    bande = round(COULOIR * haut)
    if n < 2 or bande > 0.75 * large:
        return None
    colonnes = np.zeros(large)
    for avant, apres in pairwise(grises):
        colonnes += np.clip(np.abs(apres - avant) - BRUIT, 0, FORT - BRUIT).sum(0)
    if not colonnes.sum():
        return None
    sommes = np.convolve(colonnes, np.ones(bande), "valid")
    x = int(sommes.argmax())
    return (x / large, (x + bande) / large) if sommes[x] >= COULOIR_PART * colonnes.sum() else None


def a_lire(grises: np.ndarray, bande: tuple[float, float] | None) -> list[bool]:
    """Les images que le détecteur doit lire : celles où un carreau de la bande a changé depuis la dernière qu'il a lue."""
    n, haut, large = grises.shape
    x0, x1 = (round(bande[0] * large), round(bande[1] * large)) if bande else (0, large)
    h, l = haut // CARREAU, (x1 - x0) // CARREAU
    carreaux = grises[:, : h * CARREAU, x0 : x0 + l * CARREAU].reshape(n, h, CARREAU, l, CARREAU).mean((2, 4))
    lues, derniere = [], None
    for vue in carreaux:
        lues.append(derniere is None or bool(np.abs(vue - derniere).max() >= CHANGE))
        if lues[-1]:
            derniere = vue
    return lues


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
    """scripts/natif.ts, lancé d'avance : il démarre pendant que le détecteur travaille."""

    def __init__(self):
        npx = shutil.which("npx.cmd") or shutil.which("npx")
        if not npx:
            sys.exit("npx introuvable (Node.js)")
        cmd = [npx, "vite-node", "scripts/natif.ts"]
        self.p = subprocess.Popen(cmd, cwd=RACINE, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")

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


def session(nom: str, ouvriers: int):
    import onnxruntime as ort

    fichier = MODELES / nom
    if not fichier.exists():
        sys.exit(f"modèle absent : public/models/{nom} (npm run fetch-assets)")
    o = ort.SessionOptions()
    o.intra_op_num_threads = max(1, (os.cpu_count() or 4) // ouvriers)
    return ort.InferenceSession(str(fichier), o, providers=["CPUExecutionProvider"])


def regarder(video: Path, fps: float, pas: int, taille: tuple[int, int], max_s: float | None) -> tuple[np.ndarray, int]:
    """Une petite image grise sur `pas`, pour le couloir et le mouvement de la caméra, et le nombre de places de la grille."""
    import cv2

    largeur, hauteur = taille
    dim = (LARGEUR_GRISE, max(16, math.floor(LARGEUR_GRISE * hauteur / largeur + 0.5)))
    grises, nombre = [], 0
    for k, image in images(video, fps, lambda k: k % pas == 0, max_s):
        if image is None:
            nombre = k
        else:
            gris = cv2.cvtColor(cv2.resize(image, dim, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
            grises.append(gris.astype(np.float32) / 255)
    return np.stack(grises) if grises else np.zeros((0, dim[1], dim[0]), np.float32), nombre


def ordre_de_lecture(grises: np.ndarray, bande: tuple[float, float] | None) -> list[int | None]:
    """Pour chaque image du détecteur, celle dont elle prend les personnes : elle-même s'il doit la lire, une plus ancienne si rien n'a
    changé depuis, None si elle est sautée au premier passage (une sur deux)."""
    source: list[int | None] = []
    for k, lue in enumerate(a_lire(grises[::2], bande)):
        source.append(2 * k if lue else source[2 * k - 2])
        if 2 * k + 1 < len(grises):
            change = a_lire(grises[2 * k : 2 * k + 2], bande)[1]
            source.append((2 * k + 1 if 2 * k + 1 >= 2 * GARDEES_MAX else None) if change else source[2 * k])
    return source


class Detecteur:
    """Le détecteur sur les images d'une vidéo (une sur `pas`), dans le couloir s'il y en a un."""

    def __init__(self, video: Path, fps: float, pas: int, taille: tuple[int, int], bande: tuple[float, float] | None, max_s: float | None):
        self.video, self.fps, self.pas, self.max_s = video, fps, pas, max_s
        largeur, self.hauteur = taille
        self.x0, self.x1 = (round(bande[0] * largeur), round(bande[1] * largeur)) if bande else (0, largeur)
        self.echelle, self.coins = rangement(self.x1 - self.x0, self.hauteur)
        self.dim = (max(1, int((self.x1 - self.x0) * self.echelle)), max(1, int(self.hauteur * self.echelle)))
        self.modele = session(DETECTEUR, EN_VOL)
        self.gardees: dict[int, np.ndarray] = {}

    def _lire(self, lot: list[tuple[int, np.ndarray]]) -> list[tuple[int, list[list[float]]]]:
        toile = np.full((ENTREE, ENTREE, 3), GRIS, np.uint8)
        for (_, petite), (x, y) in zip(lot, self.coins):
            toile[y : y + self.dim[1], x : x + self.dim[0]] = petite
        entree = {self.modele.get_inputs()[0].name: toile.transpose(2, 0, 1)[None].astype(np.float32)}
        dets = self.modele.run(["dets"], entree)[0].reshape(-1, 5)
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

        return {k: b for passage in en_parallele(lots(), self._lire, EN_VOL) for k, b in passage}

    def premier_passage(self, source: list[int | None]) -> dict[int, list[list[float]]]:
        """Les personnes des images à lire ; les images sautées sont gardées, réduites, pour `relire`."""
        import cv2

        def petites():
            voulue = lambda n: n % self.pas == 0 and n // self.pas < len(source) and source[n // self.pas] in (None, n // self.pas)  # noqa: E731
            for n, image in images(self.video, self.fps, voulue, self.max_s):
                if image is None:
                    continue
                k = n // self.pas
                petite = cv2.resize(image[:, self.x0 : self.x1], self.dim, interpolation=cv2.INTER_AREA)
                if source[k] is None:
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


def lire_poses(video: Path, fps: float, travaux: list[dict], max_s: float | None) -> list[list[list[float]]]:
    """La pose du sauteur à chaque travail (place, boîte) du plan, dans l'ordre."""
    import cv2

    modele = session(POSE, EN_VOL_POSE)
    entree = modele.get_inputs()[0].name
    par_place = {t["frame"]: t["box"] for t in travaux}

    def lire(tache):
        k, image = tache
        b = par_place[k]
        c = cadre([b["x1"], b["y1"], b["x2"], b["y2"]])
        cx, cy, l, h = c
        m = np.array([[POSE_L / l, 0, POSE_L * (0.5 - cx / l)], [0, POSE_H / h, POSE_H * (0.5 - cy / h)]])
        vue = cv2.warpAffine(image, m, (POSE_L, POSE_H), flags=cv2.INTER_LINEAR)[:, :, ::-1]
        x = ((vue - MOYENNE) / ECART).transpose(2, 0, 1)[None].astype(np.float32)
        sx, sy = modele.run(["simcc_x", "simcc_y"], {entree: x})
        return k, decoder(sx[0], sy[0], c)

    taches = ((k, image) for k, image in images(video, fps, par_place.__contains__, max_s) if image is not None)
    lues = dict(en_parallele(taches, lire, EN_VOL_POSE))
    vide = [[0.0, 0.0, 0.0]] * 26  # une image que le second décodage n'a pas rendue
    return [lues.get(t["frame"], vide) for t in travaux]


def analyser(video: Path, identifiant: str, sortie: Path, max_s: float | None) -> None:
    import cv2

    lecteur = cv2.VideoCapture(str(video))
    ok, premiere = lecteur.read()
    fps = lecteur.get(cv2.CAP_PROP_FPS) or 30.0
    lecteur.release()
    if not ok:
        sys.exit("vidéo illisible")
    hauteur, largeur = premiere.shape[:2]
    regles = Regles()
    pas, taille = pas_detecteur(fps), (largeur, hauteur)
    grises, nombre = regarder(video, fps, pas, taille, max_s)
    bande = couloir(grises)
    source = ordre_de_lecture(grises, bande)
    detecteur = Detecteur(video, fps, pas, taille, bande, max_s)
    vues = detecteur.premier_passage(source)
    with tempfile.TemporaryDirectory() as d:
        fichier = Path(d) / "gris.f32"
        fichier.write_bytes(grises.astype("<f4").tobytes())
        clip = {"width": largeur, "height": hauteur, "fps": fps, "count": nombre}
        gris = {"width": grises.shape[2], "height": grises.shape[1]}
        boites = [None if k is None else en_boites(vues.get(k, [])) for k in source]
        perdues = regles.demander({"look": {"clip": clip, "boxes": boites, "grays": str(fichier), "gray": gris}})["look"]
    relues = detecteur.relire(perdues)
    plan = regles.demander({"plan": {"read": [[k, en_boites(b)] for k, b in relues.items()]}})
    poses = lire_poses(video, fps, plan["jobs"], max_s)
    sortie.mkdir(parents=True, exist_ok=True)
    regles.demander({"serie": {"id": identifiant, "poses": poses, "sortie": str((sortie / f"{identifiant}.pose.json").resolve())}})
    regles.finir()


def pas_detecteur(fps: float) -> int:
    """Une image sur combien pour le détecteur : 10 par seconde environ (stridesOf de src/analysis/nativeChain.ts)."""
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
