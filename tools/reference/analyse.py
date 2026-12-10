"""Analyse d'une série de poses de référence, sans modèle ni vidéo (fonctions pures, testées par test_analyse.py).

Les points sont au format COCO-17 (celui de RTMPose « body7 ») : 0 nez, 5/6 épaules, 7/8 coudes, 9/10 poignets, 11/12 hanches,
13/14 genoux, 15/16 chevilles. Les coordonnées sont en pixels de l'image, y vers le bas.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

EPAULES = (5, 6)
HANCHES = (11, 12)
CHEVILLES = (15, 16)
# Points MediaPipe (33) qui ont un équivalent COCO-17, dans l'ordre COCO.
MEDIAPIPE_VERS_COCO = {0: 0, 5: 11, 6: 12, 7: 13, 8: 14, 9: 15, 10: 16, 11: 23, 12: 24, 13: 25, 14: 26, 15: 27, 16: 28}


@dataclass
class Personne:
    """Une personne trouvée sur une image : sa boîte [x1, y1, x2, y2], ses 17 points (x, y) et leurs scores."""

    boite: np.ndarray
    points: np.ndarray
    scores: np.ndarray

    def centre(self) -> np.ndarray:
        return np.array([(self.boite[0] + self.boite[2]) / 2, (self.boite[1] + self.boite[3]) / 2])

    def hauteur(self) -> float:
        return float(max(self.boite[3] - self.boite[1], self.boite[2] - self.boite[0], 1.0))


@dataclass
class Piste:
    """Une personne suivie d'image en image : index d'image -> Personne."""

    ident: int
    personnes: dict[int, Personne] = field(default_factory=dict)

    def derniere(self) -> tuple[int, Personne]:
        i = max(self.personnes)
        return i, self.personnes[i]


DOUBLE_BOITE = 0.7


def retirer_doublons(personnes: list[Personne]) -> list[Personne]:
    """Les personnes d'une image sans les secondes boîtes d'une personne encadrée deux fois (recouvrement de plus de
    `DOUBLE_BOITE` de la plus petite) ; la première est gardée, le détecteur donne la meilleure d'abord. Une seconde boîte
    ouvrirait une piste qui prendrait la personne à tour de rôle avec la bonne, et les deux se couperaient."""
    gardees: list[Personne] = []
    for p in personnes:
        def aire(b: np.ndarray) -> float:
            return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])

        double = False
        for g in gardees:
            w = min(g.boite[2], p.boite[2]) - max(g.boite[0], p.boite[0])
            h = min(g.boite[3], p.boite[3]) - max(g.boite[1], p.boite[1])
            if w > 0 and h > 0 and w * h / max(1.0, min(aire(g.boite), aire(p.boite))) > DOUBLE_BOITE:
                double = True
                break
        if not double:
            gardees.append(p)
    return gardees


def suivre(images: list[list[Personne]], trou_max: int = 8) -> list[Piste]:
    """Relie les personnes d'image en image, au plus proche (distance des centres rapportée à la plus petite des deux boîtes),
    une personne encadrée deux fois prise une seule fois (`retirer_doublons`).

    Une piste qui n'a rien trouvé depuis plus de `trou_max` images est close. Glouton, suffisant pour une poignée de personnes.
    """
    pistes: list[Piste] = []
    ouvertes: list[Piste] = []
    for i, trouvees in enumerate(images):
        personnes = retirer_doublons(trouvees)
        ouvertes = [p for p in ouvertes if i - p.derniere()[0] <= trou_max]
        couples = []
        for a, piste in enumerate(ouvertes):
            j, derniere = piste.derniere()
            for b, personne in enumerate(personnes):
                d = distance_relative(derniere, personne)
                # Plus l'écart dure, plus on tolère de déplacement (un salto va vite).
                if d < 0.8 * (i - j) + 0.6:
                    couples.append((d, a, b))
        prises_a, prises_b = set(), set()
        for d, a, b in sorted(couples):
            if a in prises_a or b in prises_b:
                continue
            ouvertes[a].personnes[i] = personnes[b]
            prises_a.add(a)
            prises_b.add(b)
        for b, personne in enumerate(personnes):
            if b not in prises_b:
                piste = Piste(len(pistes), {i: personne})
                pistes.append(piste)
                ouvertes.append(piste)
    return pistes


def centre_hanches(personne: Personne) -> np.ndarray:
    return personne.points[list(HANCHES)].mean(axis=0)


def score_sauteur(piste: Piste, camera_y: list[float] | None = None, hauteur_image: float = 1000.0) -> float:
    """Le sauteur monte et descend : amplitude verticale des hanches (en hauteurs d'image, mouvement de la caméra retiré)
    fois le nombre d'images où il est vu. En hauteurs d'image et non en tailles de boîte, comme MIN_TRAVEL de l'appli
    (src/motion/jumperSelect.ts) : rapporté à sa boîte, le tremblement des points d'un spectateur minuscule au fond
    pèse autant qu'un saut. Un spectateur ne bouge que si la caméra bouge : sans la correction, un panoramique le ferait
    passer pour le sauteur."""
    if len(piste.personnes) < 5:
        return 0.0
    y = np.array([centre_hanches(p)[1] - (camera_y[i] if camera_y else 0.0) for i, p in piste.personnes.items()])
    amplitude = (np.percentile(y, 95) - np.percentile(y, 5)) / hauteur_image
    return float(amplitude * len(piste.personnes))


def choisir_sauteur(
    pistes: list[Piste], camera_y: list[float] | None = None, hauteur_image: float = 1000.0, candidates: int = 15
) -> Piste | None:
    """La piste du sauteur, avec les morceaux qui la prolongent (sauteur perdu un moment), ou None.

    Les morceaux sont joints avant de comparer : un sauteur flou dont la piste se coupe à chaque salto perdrait sinon contre
    un entraîneur suivi d'un seul tenant. Seules les `candidates` meilleures pistes seules sont essayées."""
    if not pistes:
        return None
    rang = sorted(pistes, key=lambda p: score_sauteur(p, camera_y, hauteur_image), reverse=True)[:candidates]
    meilleure, meilleur_score = None, 0.0
    for piste in rang:
        if score_sauteur(piste, camera_y, hauteur_image) <= 0:
            continue
        joint = joindre(piste, [p for p in pistes if p is not piste])
        score = score_sauteur(joint, camera_y, hauteur_image)
        if score > meilleur_score:
            meilleure, meilleur_score = joint, score
    return meilleure


def lisser_camera(camera: list[tuple[float, float]], pas_max: float) -> list[tuple[float, float]]:
    """Le mouvement cumulé de la caméra sans ses pas aberrants : un pas de plus de `pas_max` pixels entre deux images (fond
    flou, ou la toile prise pour le fond) est une erreur d'estimation, compté nul."""
    sortie = [camera[0]] if camera else []
    for (x0, y0), (x1, y1) in zip(camera, camera[1:]):
        dx, dy = x1 - x0, y1 - y0
        if math.hypot(dx, dy) > pas_max:
            dx = dy = 0.0
        sortie.append((sortie[-1][0] + dx, sortie[-1][1] + dy))
    return sortie


def corriger_camera(images: list[list[Personne]], camera: list[tuple[float, float]]) -> list[list[Personne]]:
    """Les personnes de chaque image déplacées du mouvement de la caméra : des coordonnées liées au gymnase, où le suivi d'une
    image à l'autre ne confond pas le basculement de la caméra avec le déplacement des gens."""
    return [
        [Personne(p.boite - np.array([dx, dy, dx, dy]), p.points - np.array([dx, dy]), p.scores) for p in personnes]
        for personnes, (dx, dy) in zip(images, camera)
    ]


def distance_relative(a: Personne, b: Personne) -> float:
    """Distance des centres rapportée à la plus petite des deux tailles : rapportée à la plus grande, un entraîneur au premier
    plan serait « près » de n'importe qui. La moyenne géométrique, essayée, relie le sauteur à d'autres et fait perdre des
    vols (v361, v024 de la base) ; le prix du minimum est une piste coupée quand le sauteur se groupe vite, que `joindre`
    recolle."""
    return float(np.linalg.norm(a.centre() - b.centre()) / min(a.hauteur(), b.hauteur()))


def tolerance(ecart_images: int) -> float:
    """Distance admise (en tailles) entre deux vues d'une même personne : celle de `suivre`, plafonnée à 3 tailles."""
    return min(0.8 * ecart_images + 0.6, 3.0)


def joindre(sauteur: Piste, autres: list[Piste], trou_max: int = 20, longueur_min: int = 3) -> Piste:
    """Joint au sauteur les pistes qui prolongent la sienne quand le détecteur l'a perdu (sauteur flou) : sans recouvrement
    dans le temps, à moins de `trou_max` images, près de l'endroit où il a été perdu ou retrouvé, et longues d'au moins
    `longueur_min` images (une fausse détection isolée n'est pas jointe). À chaque tour, la plus proche est jointe."""
    joint = Piste(sauteur.ident, dict(sauteur.personnes))
    restantes = [p for p in autres if len(p.personnes) >= longueur_min]
    while True:
        meilleure, meilleure_d = None, math.inf
        for piste in restantes:
            premiere, derniere = min(piste.personnes), max(piste.personnes)
            # La piste doit tenir dans un trou du sauteur, ou le prolonger, sans se mêler à lui.
            if any(premiere <= i <= derniere for i in joint.personnes):
                continue
            avant = [i for i in joint.personnes if i < premiere]
            apres = [i for i in joint.personnes if i > derniere]
            for ecart, d in (
                (premiere - max(avant), distance_relative(joint.personnes[max(avant)], piste.personnes[premiere]))
                if avant
                else (math.inf, math.inf),
                (min(apres) - derniere, distance_relative(piste.personnes[derniere], joint.personnes[min(apres)]))
                if apres
                else (math.inf, math.inf),
            ):
                if ecart <= trou_max and d < tolerance(ecart) and d / tolerance(ecart) < meilleure_d:
                    meilleure, meilleure_d = piste, d / tolerance(ecart)
        if meilleure is None:
            return joint
        joint.personnes.update(meilleure.personnes)
        restantes.remove(meilleure)


def angle_tronc(points: np.ndarray) -> float:
    """Angle (radians) du vecteur hanches -> épaules, 0 = debout, sens trigonométrique de l'image (y vers le haut)."""
    epaules = points[list(EPAULES)].mean(axis=0)
    hanches = points[list(HANCHES)].mean(axis=0)
    v = epaules - hanches
    return math.atan2(v[0], -v[1])


@dataclass
class Vol:
    debut_s: float
    fin_s: float
    montee_tailles: float
    tours: float | None
    couverture: float

    @property
    def duree_s(self) -> float:
        return self.fin_s - self.debut_s

    @property
    def tournant(self) -> bool:
        return self.tours is not None and abs(self.tours) >= 0.5


def lisser(y: np.ndarray, n: int = 3) -> np.ndarray:
    if len(y) < n:
        return y.copy()
    noyau = np.ones(n) / n
    bord = n // 2
    return np.convolve(np.pad(y, bord, mode="edge"), noyau, mode="valid")


def trouver_vols(
    t: np.ndarray,
    y: np.ndarray,
    angles: np.ndarray,
    taille: float,
    montee_min: float = 0.3,
    duree_min: float = 0.5,
    duree_max: float = 2.6,
    couverture_min: float = 0.6,
) -> list[Vol]:
    """Les vols d'une trajectoire de hanches.

    t : instants (s) des images où le sauteur est vu ; y : hauteur des hanches dans l'image (pixels, y vers le bas, mouvement de
    la caméra déjà retiré) ; angles : angle du tronc (radians) ; taille : taille du sauteur en pixels.
    Un contact avec la toile est un point bas local (y maximal) ; un vol va d'un contact au suivant, s'il monte d'au moins
    `montee_min` tailles, dure entre `duree_min` et `duree_max` s, et si le sauteur est vu sur au moins `couverture_min` du temps.
    """
    if len(t) < 5 or taille <= 0:
        return []
    ys = lisser(y)
    pas = float(np.median(np.diff(t)))
    # Points bas : maximum local de y sur une fenêtre de ± 0,25 s.
    demi = max(1, int(round(0.25 / pas)))
    bas = []
    for i in range(len(ys)):
        a, b = max(0, i - demi), min(len(ys), i + demi + 1)
        if ys[i] == ys[a:b].max() and (not bas or i - bas[-1] > demi):
            bas.append(i)
    vols = []
    # Un point bas peut être un plateau (sauteur posé sur la toile, ou qui en sort) : le vol part de la fin du plateau et
    # s'arrête à son début suivant, sinon le temps passé debout sur la toile s'ajoute au vol.
    plat = 0.1 * taille
    for a0, b0 in zip(bas, bas[1:]):
        sommet = a0 + int(np.argmin(ys[a0 : b0 + 1]))
        # Le dernier échantillon encore au niveau de la toile avant la montée, le premier après la descente : un point
        # bruité au milieu du temps posé ne coupe pas le plateau.
        a = a0 + int(np.nonzero(ys[a0 : sommet + 1] >= ys[a0] - plat)[0][-1])
        b = sommet + int(np.nonzero(ys[sommet : b0 + 1] >= ys[b0] - plat)[0][0])
        if b <= a:
            continue
        duree = t[b] - t[a]
        if not duree_min <= duree <= duree_max:
            continue
        # La montée se mesure depuis les vrais points bas, pas depuis les bords rognés du plateau.
        montee = (max(ys[a0], ys[b0]) - ys[sommet]) / taille
        if montee < montee_min:
            continue
        couverture = min(1.0, (b - a + 1) * pas / duree)
        if couverture < couverture_min:
            continue
        tours = None
        morceau = angles[a : b + 1]
        if np.all(np.isfinite(morceau)) and len(morceau) >= 3:
            deroule = np.unwrap(morceau)
            tours = float((deroule[-1] - deroule[0]) / (2 * math.pi))
        vols.append(Vol(float(t[a]), float(t[b]), float(montee), tours, float(couverture)))
    return vols


def point_mediapipe_place(point: np.ndarray) -> bool:
    """Un point de l'appli est placé si son état (4e colonne, stateCodes : 0 = missing) n'est pas « manquant » et s'il n'est
    pas (0, 0), ce que l'appli écrit pour un point non trouvé. La visibilité n'entre pas en compte : l'appli se sert aussi
    des points peu visibles, la comparaison doit donc les juger."""
    if len(point) > 3 and point[3] == 0:
        return False
    return bool(np.all(np.isfinite(point[:2])) and not (point[0] == 0 and point[1] == 0))


def ecart_points(ref: np.ndarray, ref_scores: np.ndarray, mp: np.ndarray, seuil: float = 0.3) -> float | None:
    """Écart médian entre les points de la référence (COCO-17) et ceux de MediaPipe (33), en longueurs de tronc.

    Seuls les points que la référence voit (score >= seuil) et que l'appli a placés comptent. None quand le tronc n'est pas mesurable.
    """
    tronc = np.linalg.norm(ref[list(EPAULES)].mean(axis=0) - ref[list(HANCHES)].mean(axis=0))
    if tronc < 1:
        return None
    ecarts = [
        np.linalg.norm(ref[c] - mp[m, :2]) / tronc
        for c, m in MEDIAPIPE_VERS_COCO.items()
        if ref_scores[c] >= seuil and m < len(mp) and point_mediapipe_place(mp[m])
    ]
    return float(np.median(ecarts)) if ecarts else None


def apparier_vols(a: list[tuple[float, float]], b: list[tuple[float, float]], recouvrement_min: float = 0.5) -> list[tuple[int, int]]:
    """Les vols de `a` et de `b` (début, fin en s) qui sont le même vol : paires (i, j), chaque vol pris une fois au plus.

    Deux vols sont le même s'ils se recouvrent sur au moins `recouvrement_min` de la durée du plus court ; les paires dont
    le recouvrement rapporté à leur réunion est le plus grand passent d'abord."""
    couples = []
    for i, (a0, a1) in enumerate(a):
        for j, (b0, b1) in enumerate(b):
            court = min(a1 - a0, b1 - b0)
            commun = min(a1, b1) - max(a0, b0)
            if court > 0 and commun / court >= recouvrement_min:
                couples.append((commun / (max(a1, b1) - min(a0, b0)), i, j))
    pris_a, pris_b, paires = set(), set(), []
    for _, i, j in sorted(couples, reverse=True):
        if i in pris_a or j in pris_b:
            continue
        pris_a.add(i)
        pris_b.add(j)
        paires.append((i, j))
    return sorted(paires)


def bilan_vols(reference: list[dict], candidat: list[dict], tolerance_tours: float = 0.25) -> dict:
    """Les vols d'un candidat (appli, modèle léger) jugés contre ceux de la référence ; chaque vol est un dict avec
    `debut_s`, `fin_s` et `tours` (None si non mesuré).

    trouves : vols de la référence que le candidat a aussi ; en_trop : vols du candidat absents de la référence ;
    tournants_trouves : vols tournants de la référence (au moins un demi-tour) trouvés par le candidat avec le même nombre de
    tours, à `tolerance_tours` près."""
    paires = apparier_vols(
        [(v["debut_s"], v["fin_s"]) for v in reference], [(v["debut_s"], v["fin_s"]) for v in candidat]
    )
    tournants = [i for i, v in enumerate(reference) if v["tours"] is not None and abs(v["tours"]) >= 0.5]
    justes = sum(
        1
        for i, j in paires
        if i in tournants
        and candidat[j]["tours"] is not None
        and abs(candidat[j]["tours"] - reference[i]["tours"]) <= tolerance_tours
    )
    return {
        "trouves": len(paires),
        "en_trop": len(candidat) - len(paires),
        "tournants": len(tournants),
        "tournants_trouves": justes,
    }


def ecart_coco(ref: np.ndarray, ref_scores: np.ndarray, cand: np.ndarray, cand_scores: np.ndarray, seuil: float = 0.3) -> float | None:
    """Écart médian entre deux jeux de points COCO-17, en longueurs de tronc de la référence ; seuls comptent les points que
    les deux voient (score >= seuil). None quand le tronc n'est pas mesurable ou qu'aucun point n'est commun."""
    tronc = np.linalg.norm(ref[list(EPAULES)].mean(axis=0) - ref[list(HANCHES)].mean(axis=0))
    if tronc < 1:
        return None
    vus = (ref_scores >= seuil) & (cand_scores >= seuil)
    if not vus.any():
        return None
    return float(np.median(np.linalg.norm(ref[vus] - cand[vus], axis=1)) / tronc)


def choisir_par_toucher(pistes: list[Piste], image: int, point: tuple[float, float]) -> Piste | None:
    """La piste de la personne qu'on a touchée sur l'image `image` (« touchez l'athlète ») : celle dont la boîte contient le
    point, la plus petite si plusieurs, sinon la plus proche à moins d'une taille ; avec les morceaux qui la prolongent
    (`joindre`). None si personne n'est là."""
    choisie = piste_touchee(pistes, image, point)
    if choisie is None:
        return None
    return joindre(choisie, [p for p in pistes if p is not choisie])


def choisir_par_touchers(
    pistes: list[Piste], touches: list[tuple[int, tuple[float, float]] | tuple[int, tuple[float, float], int, int]]
) -> Piste | None:
    """Le sauteur indiqué à la main en plusieurs points (image, point[, première, dernière image gardées]) : les pistes touchées
    sont réunies (le sauteur perdu à un changement de plan, ou dont la piste se fond avec celle d'un pareur, se désigne une
    fois par morceau), réduites à leurs bornes s'il y en a (une piste qui part ensuite sur une autre personne), puis les
    morceaux qui les prolongent sont joints (`joindre`). Quand deux pistes touchées ont la même image, la personne de la
    première touche est gardée. None si aucune touche ne tombe sur une personne."""
    touchees: list[Piste] = []
    reunie: Piste | None = None
    for touche in touches:
        image, point = touche[0], touche[1]
        debut, fin = (touche[2], touche[3]) if len(touche) > 2 else (-math.inf, math.inf)
        p = piste_touchee(pistes, image, point)
        if p is None:
            continue
        touchees.append(p)
        if reunie is None:
            reunie = Piste(p.ident, {})
        for i, personne in p.personnes.items():
            if debut <= i <= fin:
                reunie.personnes.setdefault(i, personne)
    if reunie is None or not reunie.personnes:
        return None
    return joindre(reunie, [p for p in pistes if all(p is not t for t in touchees)])


def piste_touchee(pistes: list[Piste], image: int, point: tuple[float, float]) -> Piste | None:
    """La piste (seule, sans `joindre`) de la personne touchée sur l'image `image` : voir `choisir_par_toucher`."""
    touchees = [p for p in pistes if image in p.personnes]
    if not touchees:
        return None
    x, y = point

    def contient(p: Piste) -> bool:
        x1, y1, x2, y2 = p.personnes[image].boite
        return x1 <= x <= x2 and y1 <= y <= y2

    dedans = [p for p in touchees if contient(p)]
    if dedans:
        choisie = min(dedans, key=lambda p: p.personnes[image].hauteur())
    else:
        choisie = min(touchees, key=lambda p: float(np.linalg.norm(p.personnes[image].centre() - np.array(point))))
        if np.linalg.norm(choisie.personnes[image].centre() - np.array(point)) > choisie.personnes[image].hauteur():
            return None
    return choisie


# Rayon d'exclusion autour des hanches d'une personne écartée, en hauteurs de sa boîte (au moins EXCLUSION_MIN_PX).
EXCLUSION_RAYON = 0.4
EXCLUSION_MIN_PX = 12.0


def personne_touchee(personnes: list[Personne], point: tuple[float, float]) -> Personne | None:
    """La personne touchée en `point` sur une image : la plus petite boîte qui le contient, sinon None."""
    x, y = point
    dedans = [p for p in personnes if p.boite[0] <= x <= p.boite[2] and p.boite[1] <= y <= p.boite[3]]
    if not dedans:
        return None
    return min(dedans, key=lambda p: p.hauteur())


def zone_exclue(personne: Personne, debut: float, fin: float) -> tuple[float, float, np.ndarray, float]:
    """La zone qu'occupe une personne immobile, de `debut` à `fin` (s) : ses hanches et un rayon."""
    return debut, fin, centre_hanches(personne), max(EXCLUSION_RAYON * personne.hauteur(), EXCLUSION_MIN_PX)


def exclure(
    images: list[list[Personne]], instants: list[float], zones: list[tuple[float, float, np.ndarray, float]]
) -> list[list[int]]:
    """Les index des personnes gardées sur chaque image, une fois retirée, pour chaque zone exclue (`zone_exclue`) active à
    cet instant, la personne dont les hanches sont dans la zone et au plus près de son centre.

    Sert à écarter une personne immobile (juge assis derrière la toile, pareur) que le suivi confond avec le sauteur quand il
    passe devant elle : la piste du sauteur saute alors sur elle et y reste. Les hanches et non la boîte : la boîte d'un juge
    assis change de taille d'une image à l'autre (table, jambes, de 60 à 450 pixels sur une même vidéo), ses hanches restent au
    même endroit, à quelques centièmes de sa taille près. Une seule personne par zone et par image : le sauteur qui touche la
    toile devant le juge a les hanches dans la zone lui aussi, mais plus loin du centre que le juge, et le retirer ferait perdre
    les contacts qui bornent ses vols. Il n'est retiré que si le juge, caché par lui, n'est pas vu sur cette image."""
    gardees = []
    for personnes, t in zip(images, instants):
        retirees = set()
        for t0, t1, c, r in zones:
            if not t0 <= t <= t1:
                continue
            dedans = [
                (float(np.linalg.norm(centre_hanches(p) - c)), k)
                for k, p in enumerate(personnes)
                if k not in retirees and np.linalg.norm(centre_hanches(p) - c) < r
            ]
            if dedans:
                retirees.add(min(dedans)[1])
        gardees.append([k for k in range(len(personnes)) if k not in retirees])
    return gardees
