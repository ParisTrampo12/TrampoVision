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


def lire_poses(modele, vues, travaux: list[dict], facteur: int) -> list[list[list[float]]]:
    """La pose du sauteur à chaque travail (place, boîte) du plan, dans l'ordre. `vues` : (place, image réduite de `facteur`)."""
    import cv2

    par_place = {t["frame"]: cadre_de(t) for t in travaux}
    modele = modele.result()
    entree = modele.get_inputs()[0].name

    def lire(tache):
        k, image = tache
        c = par_place[k]
        cx, cy, l, h = c
        # Un pixel de l'image réduite est le milieu de `facteur` pixels.
        ex, ey, d = POSE_L / l, POSE_H / h, (facteur - 1) / 2
        m = np.array([[ex * facteur, 0, POSE_L / 2 + ex * (d - cx)], [0, ey * facteur, POSE_H / 2 + ey * (d - cy)]])
        vue = cv2.warpAffine(image, m, (POSE_L, POSE_H), flags=cv2.INTER_LINEAR)[:, :, ::-1]
        x = ((vue - MOYENNE) / ECART).transpose(2, 0, 1)[None].astype(np.float32)
        sx, sy = modele.run(["simcc_x", "simcc_y"], {entree: x})
        return k, decoder(sx[0], sy[0], c)

    lues = dict(en_parallele(((k, i) for k, i in vues if i is not None and k in par_place), lire, ouvriers()))
    vide = [[0.0, 0.0, 0.0]] * 26  # une image que le second décodage n'a pas rendue
    return [lues.get(t["frame"], vide) for t in travaux]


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
        travaux = regles.demander({"plan": {"read": [[k, en_boites(b)] for k, b in relues.items()]}})["jobs"]
        if gardees and gardees.suffisent(travaux):
            poses = lire_poses(modele_pose, gardees.images.items(), travaux, gardees.facteur)
        else:
            voulues = {t["frame"] for t in travaux}
            poses = lire_poses(modele_pose, images(video, fps, voulues.__contains__, max_s), travaux, 1)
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
