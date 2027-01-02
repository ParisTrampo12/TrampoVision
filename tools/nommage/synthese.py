"""Des sauts de synthèse, pour les figures que les notes montrent trop peu : un corps articulé saute, tourne et vrille devant une caméra.

Les notes n'ont que quelques exemples de chaque salto. Ici, la figure est choisie et le mouvement calculé : chute libre, rotation autour de
l'axe des hanches, vrille autour de la longueur du corps, hanches et genoux qui se ferment puis s'ouvrent. La caméra, la durée, l'élan et le
corps changent d'une série à l'autre. Les points sont ensuite abîmés comme la chaîne les lit : une image sur trois, des erreurs, des trous,
la gauche prise pour la droite. Ces séries passent par les mêmes mesures que les vraies (scripts/nommage-traits.ts). Les grandeurs (angles,
instants, tours qui manquent à la réception) sont réglées pour ressembler aux sauts de l'entraînement.

Aucune note n'est lue : les figures sont celles du code de pointage et les figures simples du site, écrites ci-dessous. Le tirage est fixé :
toujours les mêmes séries.
"""

from __future__ import annotations

import math
from collections.abc import Iterator

import numpy as np

GRAINE = 1
EXEMPLES = 12  # de chaque figure
PAR_SERIE = 4  # figures par série, des sauts droits en plus
GRAVITE, FPS = 9.81, 30.0
LUES = 3  # la pose est lue une image sur trois, comme dans la chaîne native
LARGEUR, HAUTEUR = 1280, 720

POINTS = {  # point du corps : rang parmi les 33 de l'appli (src/pose/landmarks.ts) ; g : gauche, d : droite
    "nez": 0, "oeil_g": 2, "oeil_d": 5, "oreille_g": 7, "oreille_d": 8, "epaule_g": 11, "epaule_d": 12, "coude_g": 13, "coude_d": 14,
    "poignet_g": 15, "poignet_d": 16, "hanche_g": 23, "hanche_d": 24, "genou_g": 25, "genou_d": 26, "cheville_g": 27, "cheville_d": 28,
    "talon_g": 29, "talon_d": 30, "pied_g": 31, "pied_d": 32,
}  # fmt: skip
VUS = sorted(POINTS.values())
COTES = [(POINTS[n], POINTS[n[:-1] + "d"]) for n in POINTS if n.endswith("_g")]
MASSES = {"nez": 0.08, "epaule": 0.17, "hanche": 0.14, "genou": 0.09, "cheville": 0.03, "poignet": 0.03}
CUISSE = JAMBE = 0.42  # mètres, comme tout ce qui suit
BRAS, AVANT_BRAS = 0.28, 0.24

FORMES = {"tuck": (108, 112), "pike": (108, 18), "straight": (14, 10), None: (16, 12), "ecart": (98, 14)}  # hanches et genoux fermés de, degrés
TRONC = {"debout": 0.0, "assis": 0.0, "dos": -90.0, "ventre": 90.0}  # incliné vers l'avant de, sur la toile
CENTRE = {"debout": 1.0, "assis": 0.35, "dos": 0.2, "ventre": 0.15}  # hauteur du centre de masse au contact
JAMBES = {"debout": (0.5, 0.3), "assis": (1.48, 0.05), "dos": (0.7, 0.3), "ventre": (0.25, 0.2)}  # hanches et genoux au contact, radians


def _f(quarts: int, sens: str | None, demi: int, position: str | None) -> dict:
    return {"quarts": quarts, "sens": sens, "demi": demi, "position": position, "simple": None}


FORMES_SAUT = ("tuck", "pike", "straight")
CATALOGUE = [
    *(_f(0, None, 0, p) for p in FORMES_SAUT),
    *(_f(0, None, d, "straight") for d in (1, 2, 3)),
    *(_f(q, s, 0, p) for q in (3, 4) for s in ("front", "back") for p in FORMES_SAUT),
    *(_f(4, "front", 1, p) for p in FORMES_SAUT),
    *(_f(4, "back", d, "straight") for d in (1, 2, 4)),
    _f(4, "back", 2, "tuck"),
    *(_f(4, "front", d, "straight") for d in (2, 3)),
    *(_f(5, "front", d, "tuck") for d in (0, 1)),
    _f(5, "front", 0, "pike"),
    _f(5, "back", 0, "tuck"),
    *(_f(8, "back", 0, p) for p in ("tuck", "pike")),
    *(_f(8, "front", 1, p) for p in ("tuck", "pike")),
    _f(8, "front", 0, "tuck"),
    _f(8, "back", 2, "tuck"),
    _f(12, "back", 0, "tuck"),
    _f(12, "front", 1, "tuck"),
]
SIMPLES = [  # assis, dos, ventre et leurs suites, écart : quarts, sens et demi-vrilles comme dans les notes
    {"quarts": quarts, "sens": sens, "demi": demi, "position": None, "simple": nom}
    for nom, quarts, sens, demi in (
        ("assis", 0, None, 0), ("assis-debout", 0, None, 0), ("demi-vrille-assis", 0, None, 1), ("assis-demi-vrille-debout", 0, None, 1),
        ("dos", 1, "back", 0), ("dos-debout", 1, "front", 0), ("demi-vrille-dos", 1, "front", 1), ("dos-demi-vrille-debout", 1, "front", 1),
        ("ventre", 1, "front", 0), ("ventre-debout", 1, "back", 0), ("demi-vrille-ventre", 1, "back", 1), ("ventre-demi-vrille-debout", 1, "back", 1),
        ("ecart", 0, None, 0),
    )
]  # fmt: skip
FIGURES = [*CATALOGUE, *SIMPLES]
DROIT, AUTRE = CATALOGUE[2], _f(0, None, 0, None)  # AUTRE : le saut qui amène à la position de départ, ou en ramène ; il n'apprend rien

Vol = tuple[dict, str, str]  # la figure, d'où elle part, où elle arrive


def lisse(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


def tourner(axe: np.ndarray, angles: np.ndarray) -> np.ndarray:
    """Les rotations de `angles` autour de `axe` (unitaire), une matrice par angle."""
    x, y, z = axe
    croix = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    return np.eye(3) + np.sin(angles)[:, None, None] * croix + (1 - np.cos(angles))[:, None, None] * croix @ croix


def corps(hanches: np.ndarray, genoux: np.ndarray, bras: np.ndarray, ecart: np.ndarray) -> dict[str, np.ndarray]:
    """Les points à chaque instant dans le repère du corps (devant, à gauche, vers la tête), depuis le milieu des hanches. `bras` : 0 le long
    du corps, 1 en l'air, NaN les mains aux jambes. `ecart` : l'angle de chaque jambe fléchie vers son côté, 0 les jambes serrées."""
    en = lambda devant, gauche, haut: np.stack(np.broadcast_arrays(devant, gauche, haut, hanches)[:3], -1).astype(float)  # noqa: E731
    p = {"nez": en(0.11, 0, 0.72)}
    jambe = hanches - genoux
    bas, devant = en(np.sin(jambe), 0, -np.cos(jambe)), en(np.cos(jambe), 0, np.sin(jambe))
    vers_cote = lambda angle, s: en(np.sin(angle) * np.cos(ecart), np.abs(np.sin(angle)) * np.sin(ecart) * s, -np.cos(angle))  # noqa: E731
    for c, s in (("_g", 1), ("_d", -1)):
        epaule = en(0, 0.16 * s, 0.5)
        genou = en(0, 0.07 * s, 0) + CUISSE * vers_cote(hanches, s)
        cheville = genou + JAMBE * vers_cote(jambe, s)
        aux_jambes = (genou + cheville) / 2 - epaule
        aux_jambes *= np.minimum(1, (BRAS + AVANT_BRAS) / np.linalg.norm(aux_jambes, axis=1))[:, None]
        leve = np.pi * np.nan_to_num(bras)
        vers = en(0.6 * np.sin(leve), 0.12 * s, -np.cos(leve))
        vers /= np.linalg.norm(vers, axis=1)[:, None]
        tient = np.isnan(bras)[:, None]
        coude = epaule + np.where(tient, aux_jambes / 2 + [-0.03, 0.06 * s, 0], BRAS * vers)
        p |= {"oeil" + c: en(0.09, 0.035 * s, 0.75), "oreille" + c: en(0, 0.08 * s, 0.73), "epaule" + c: epaule, "coude" + c: coude}
        p |= {"poignet" + c: epaule + np.where(tient, aux_jambes, (BRAS + AVANT_BRAS) * vers), "hanche" + c: en(0, 0.07 * s, 0)}
        p |= {"genou" + c: genou, "cheville" + c: cheville, "pied" + c: cheville + 0.13 * bas + 0.08 * devant, "talon" + c: cheville + 0.05 * bas - 0.05 * devant}
    return p


def images(regard: np.ndarray, poses: np.ndarray) -> np.ndarray:
    """Les 33 points dans la salle, à chaque instant. `regard` : où le corps regarde, debout. `poses` : par instant, l'inclinaison vers
    l'avant, la vrille, les flexions des hanches et des genoux, les bras, l'écart des jambes, le centre de masse en x et en hauteur."""
    incline, vrille, hanches, genoux, bras, ecart, x, z = np.array(poses, float).T
    haut = np.array([0.0, 0.0, 1.0])
    gauche = np.cross(haut, regard)
    reperes = tourner(gauche, incline) @ np.stack([regard, gauche, haut], 1) @ tourner(haut, vrille)
    points = np.zeros((len(incline), 33, 3))
    centre, masse = np.zeros((len(incline), 3)), 0.0
    for nom, v in corps(hanches, genoux, bras, ecart).items():
        points[:, POINTS[nom]] = ici = (reperes @ v[..., None])[..., 0]
        m = MASSES.get(nom.split("_")[0], 0.0)
        centre, masse = centre + m * ici, masse + m
    return points + (np.stack([x, 0 * x, z], -1) - centre / masse)[:, None]


def serie(vols: list[Vol], rng: np.random.Generator) -> tuple[np.ndarray, list[float], float]:
    """Les figures à la suite : (images × 33 × 2 points en pixels, sommet de chaque vol en secondes, pixels par mètre)."""
    face = rng.uniform(0, 2 * math.pi) if rng.random() < 0.35 else rng.choice([-0.5, 0.0, 0.5, 1.0]) * math.pi + rng.normal(0, 0.45)
    regard = np.array([math.cos(face), math.sin(face), 0.0])
    plongee, echelle = rng.normal(0, 0.1), rng.uniform(100, 185)
    salle: list[np.ndarray] = []  # les images, un contact ou un vol à la fois
    sommets: list[float] = []
    x, t0, toile = 0.0, 0, None  # `toile` : les poses du dernier contact, où se prend l'élan du vol suivant
    for figure, depart, arrivee in vols:
        # Une figure simple ne fait pas de tour : elle va d'une position sur la toile à l'autre.
        demi, tours = figure["demi"], 0 if figure["simple"] else figure["quarts"] * math.pi / 2
        position = "ecart" if figure["simple"] == "ecart" else figure["position"]
        salto, avant = figure["quarts"] > 2, 1 if figure["sens"] == "front" else -1
        duree = rng.uniform(0.95, 1.5) if salto else rng.uniform(0.7, 1.4)
        n = round(duree * FPS)
        duree = n / FPS
        # Une demi-vrille retourne le corps : ce qui penchait vers l'avant penche vers l'arrière.
        retourne = -1 if demi % 2 else 1
        de = math.radians(TRONC[depart])
        a = de + avant * tours if tours else retourne * math.radians(TRONC[arrivee])
        # Le vol commence et finit penché : le reste du tour se fait sur la toile.
        elan = avant * math.radians(max(0, rng.normal(20, 9))) if salto else math.radians(rng.normal(0, 4))
        manque = avant * math.radians(max(0, rng.normal(30, 12))) if salto else math.radians(rng.normal(0, 5))
        if toile is not None:
            toile[:, 0] += [elan * lisse(i / len(toile)) for i in range(len(toile))]
            salle.append(images(regard, toile))
        fermeture = [math.radians(v + rng.normal(0, 8 if v > 20 else 3)) for v in FORMES[position]]
        ferme = position in ("tuck", "pike", "ecart")
        ouverture = rng.uniform(0.6, 1.1) if position == "ecart" else 0.0
        debut, fin = rng.uniform(0.04, 0.18), rng.uniform(0.34, 0.6)
        vrille_de, vrille_a = (rng.uniform(0.3, 0.5), rng.uniform(0.75, 0.95)) if salto and demi == 1 and avant == 1 else (rng.uniform(0.02, 0.2), rng.uniform(0.75, 0.98))
        cote, derive = rng.choice([-1, 1]), rng.normal(0, 0.25)
        t = np.arange(n + 1) / n
        serre = np.array([lisse((u - debut) / 0.18) * (1 - lisse((u - fin) / 0.18)) if ferme else lisse(u / 0.2) * (1 - lisse((u - 0.8) / 0.2)) for u in t])
        # Corps fermé, il tourne plus vite.
        vitesse = 1 / (1 - 0.55 * serre) if ferme else np.ones(n + 1)
        fait = np.r_[0, np.cumsum(vitesse[1:] + vitesse[:-1])]
        fait /= fait[-1]
        z0, z1 = CENTRE[depart], CENTRE[arrivee]
        montee = (z1 - z0) / duree + GRAVITE * duree / 2
        vol = []
        for i in range(n):
            u, s, passe = t[i], serre[i], i / FPS
            part, pres = 1 - lisse(u / 0.2), lisse((u - 0.8) / 0.2)
            flexions = [d * part + r * pres + f * s for d, r, f in zip(JAMBES[depart], JAMBES[arrivee], fermeture)]
            bras = math.nan if ferme and s > 0.4 else min(1.0, max(0.0, 1 - 4.75 * u if u < 0.5 else 3 * (u - 0.8)))
            incline = de + elan + (a - manque - de - elan) * fait[i]
            vrille = cote * demi * math.pi * lisse((u - vrille_de) / (vrille_a - vrille_de))
            vol.append((incline, vrille, *flexions, bras, ouverture * s, x + derive * passe, z0 + montee * passe - GRAVITE * passe * passe / 2))
        salle.append(images(regard, vol))
        sommets.append(t0 / FPS + montee / GRAVITE)
        x += derive * duree
        regard, a, manque = regard * retourne, a * retourne, manque * retourne
        contact = rng.uniform(0.28, 0.4)
        m = round(contact * FPS)
        t0 += n + m
        toile, debout = [], arrivee == "debout"
        for i in range(m):
            creux = math.sin(math.pi * i / m)
            flexions = JAMBES[arrivee][0] + 0.25 * creux, JAMBES[arrivee][1] + 0.5 * creux * debout
            z = z1 + (montee - GRAVITE * duree) * contact / math.pi * creux
            toile.append((a - manque * (1 - lisse(i / m / 0.6)), 0, *flexions, 0.05 + 0.8 * i / m if debout else 0.3, 0, x, z))
        toile = np.array(toile, float)
    salle = np.concatenate([*salle, images(regard, toile)])
    hauteur = salle[..., 2] * math.cos(plongee) + salle[..., 1] * math.sin(plongee)
    return np.stack([LARGEUR / 2 + echelle * salle[..., 0], HAUTEUR - 80 - echelle * hauteur], -1), sommets, echelle


def lire(points: np.ndarray, echelle: float, rng: np.random.Generator) -> list[np.ndarray | None]:
    """Ce que la chaîne en lirait : (x, y, score) des 33 points, une droite entre deux images lues, rien dans un trou."""
    rangs = np.arange(0, len(points), LUES)
    lues = np.zeros((len(rangs), 33, 3))
    erreur = echelle * rng.uniform(0.01, 0.045)
    lues[:, VUS, :2] = points[rangs][:, VUS] + rng.normal(0, erreur, (len(rangs), len(VUS), 2))
    lues[:, VUS, 2] = np.clip(0.92 + rng.normal(0, 0.05, (len(rangs), len(VUS))), 0.3, 1)
    for k in np.flatnonzero(rng.random(len(rangs)) < 0.06):  # la gauche prise pour la droite
        for g, d in COTES:
            lues[k, [g, d]] = lues[k, [d, g]]
    perdue = rng.random(len(rangs)) < 0.04
    sortie: list[np.ndarray | None] = [None] * len(points)
    for k, rang in enumerate(rangs):
        if perdue[k]:
            continue
        sortie[rang] = lues[k]
        if k + 1 < len(rangs) and not perdue[k + 1]:
            for j in range(1, LUES):
                sortie[rang + j] = lues[k] + (lues[k + 1] - lues[k]) * j / LUES
    return sortie


def fichier(images: list[np.ndarray | None]) -> dict:
    """Au format des analyses de l'appli (parsePoseSeries)."""
    source = {"fileName": "", "width": LARGEUR, "height": HAUTEUR, "fps": FPS, "sourceFps": FPS, "stride": 1, "backend": "synthese", "videoId": None}
    return {
        "schema": "trampovision.pose-series",
        "version": 1,
        "source": source,
        "settings": {"athleteHeightM": 1.75, "scaleSource": "athlete", "minVisibility": 0.4},
        "calibration": None,
        "frames": [{"t": i / FPS} for i in range(len(images))],
        "raw": [None if p is None else np.round(p, 2).tolist() for p in images],
    }


def enchainements(passages, rng: np.random.Generator, figures: list[dict]) -> list[list[tuple[Vol, bool]]]:
    """Toutes les `figures`, `EXEMPLES` fois chacune, dans le désordre, `PAR_SERIE` par série : (vol, à apprendre). `passages` : les (départ, arrivée)
    possibles d'une figure (serie.py)."""
    a_faire = [figures[k] for k in rng.permutation(np.repeat(np.arange(len(figures)), EXEMPLES))]
    droit = ((DROIT, "debout", "debout"), False)
    series = []
    for i in range(0, len(a_faire), PAR_SERIE):
        vols = [droit]
        for f in a_faire[i : i + PAR_SERIE]:
            possibles = passages(f)
            depart, arrivee = possibles[rng.integers(len(possibles))]
            vols += [((AUTRE, "debout", depart), False)] if depart != "debout" else []
            vols.append(((f, depart, arrivee), True))
            vols += [((AUTRE, arrivee, "debout"), False)] if arrivee != "debout" else []
            vols += [droit] if rng.random() < 0.5 else []
        series.append([*vols, droit])
    return series


def fabriquer(passages) -> Iterator[tuple[dict, list[dict]]]:
    """(poses au format de l'appli, notes au format de la demande) de chaque série, l'une après l'autre."""
    for graine, figures in ((GRAINE, CATALOGUE), (GRAINE + 1, SIMPLES)):
        rng = np.random.default_rng(graine)
        for vols in enchainements(passages, rng, figures):
            points, sommets, echelle = serie([v for v, _ in vols], rng)
            notes = [{"apexS": t, "etat": "figure", "figure": v[0]} for t, (v, apprend) in zip(sommets, vols) if apprend]
            yield fichier(lire(points, echelle, rng)), notes
