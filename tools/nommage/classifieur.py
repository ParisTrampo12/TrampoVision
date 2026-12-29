"""Le classifieur par facteurs (E2, #53) : apprend des notes des coachs à nommer un saut, à partir de ce que l'appli en mesure.

Un seul modèle note la figure entière : la somme de ce que valent ses facteurs (figure simple ou non, quarts de salto, sens, demi-vrilles,
position, et quarts avec demi-vrilles ensemble). Il apprend à mettre la bonne figure devant les autres figures du catalogue, pas à répondre à
chaque question séparément. Chaque question lit les traits, réponse des règles comprise, et la ressemblance du saut à chacun des sauts notés.
S'y ajoute un peu de la fréquence de la figure. Les figures possibles sont celles du catalogue appris, celle que disent les règles et celle
qu'elles donnent avec l'enchaînement entier.

L'enchaînement entier (décodage du mode ultra, src/ultra/fromTrack.ts) donne un second avis sur le sens et les demi-vrilles. Il ne remplace
pas la réponse : il pèse autant que les notes d'apprentissage le montrent fiable. Calcul exact et sans hasard : même demande, même réponse.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict

import numpy as np

TOLERANCE_S = 0.3  # une note et un saut mesuré à 0,3 s au plus sont le même saut (comme le juge)
MINIMUM = 20  # figures notées sous lesquelles on n'apprend rien : les règles restent
RIDGE = 10.0
FREQUENCE = 0.15  # poids de la fréquence des figures dans les notes
TOURS = 300
TOURS_FIGURES = 400
LISSAGE = 3.0  # notes fictives, réparties comme les réponses, ajoutées à chaque lecture de l'enchaînement
SUR = 0.5  # confiance de l'enchaînement dans ses vrilles, comme dans src/eval/routineNames.ts
PLANCHER = 1e-7  # une figure jamais notée reste possible (celle des règles)
RESSEMBLANCE = 20.0  # poids de la ressemblance aux sauts notés, à côté des traits

STATS = {  # mesure de la forme : (diviseur, statistiques lues)
    "hipAngle": (60, ("atPeak", "min", "mean")),
    "kneeAngle": (60, ("atPeak", "min", "mean")),
    "shoulderHipAxis": (30, ("atPeak", "max", "mean")),
    "legSeparation": (0.3, ("atPeak", "max", "mean")),
    "kneeTorsoDistance": (0.3, ("atPeak", "max", "mean")),
    "compactness": (0.15, ("atPeak", "max", "mean")),
}
SUITE = {  # colonne de la suite normalisée : diviseur
    "orient_turns": 0.5,
    "orient_sin": 0.5,
    "orient_cos": 0.5,
    "hip_angle_deg": 60,
    "knee_angle_deg": 60,
    "leg_separation": 0.3,
    "compactness": 0.15,
    "com_h_body": 0.5,
    "shoulder_hip_axis_deg": 30,
    "knee_torso": 0.3,
}
INSTANTS = (1, 6, 11, 16, 21, 26, 30)  # des 32 du vol
VRILLE = 66  # mesures du tour du corps autour de sa longueur (src/eval/bodyTurn.ts), lues pour les demi-vrilles seulement
COTES = ("orient_turns", "orient_sin")  # changent de signe selon le côté où l'athlète regarde


def nombre(v) -> float:
    return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else 0.0


def regles_en_traits(p: dict) -> list[float]:
    saltos, demi = p.get("somersaults"), p.get("halfTwists") or 0
    quarts = None if saltos is None else round(4 * saltos)
    oui = [quarts is not None, quarts == 0, quarts == 3, quarts == 4, (quarts or 0) > 4]
    oui += [p.get("direction") == s for s in ("front", "back")] + [demi == 1, demi >= 2]
    return [2.0 * o for o in oui + [p.get("position") == q for q in ("tuck", "pike", "straight")]]


def cote(saut: dict) -> float:
    return nombre(saut["traits"]["facing"]["sign"])


def appuis(saut: dict | None) -> list[float]:
    """Comment le corps est tourné au départ, au sommet et à la réception : une arrivée assis, dos ou ventre s'y lit."""
    if saut is None:
        return [0.0] * 9
    x = []
    for k in ("takeoffDeg", "apexDeg", "landingDeg"):
        a = math.radians(nombre(saut["traits"]["orientation"][k]))
        x += [math.cos(a), abs(math.sin(a)), cote(saut) * math.sin(a)]
    return x


def traits(saut: dict, avant: dict | None, apres: dict | None) -> list[float]:
    """Les nombres qui décrivent un saut, dans son enchaînement, tous de l'ordre de l'unité."""
    t, s = saut["traits"], cote(saut)
    vol, chemin, corps, tours = t["timing"], t["trajectory"], t["orientation"], t["rotation"]
    x = [nombre(vol["flightTimeS"]), nombre(chemin["riseBodyLengths"]), abs(nombre(chemin["horizontalDisplacementBodyLengths"]))]
    x += [float(bool(t["complete"])), *appuis(saut), *appuis(avant), *appuis(apres)]
    x += [nombre(corps["maxDeviationDeg"]) / 90, nombre(corps["peakAngularVelocityDps"]) / 400, nombre(corps["meanAbsAngularVelocityDps"]) / 200]
    x += [nombre(t["shape"][k][m]) / div for k, (div, stats) in STATS.items() for m in stats]
    n = nombre(tours["turns"])
    x += [2 * abs(n), 2 * s * n, nombre(tours["confidence"]), 2 * min(1.0, abs(n))]
    x += [nombre(t["quality"]["pose"]), nombre(t["quality"]["trunkLengthVariation"])]
    x += [2 * nombre(t["position"]["timeShare"][k]) for k in ("straight", "tuck", "pike", "unknown")]
    suite = saut["suite"]
    for c, div in SUITE.items():
        signe = s if c in COTES and s else 1.0
        j = suite["columns"].index(c) if suite else 0
        x += [signe * nombre(suite["data"][i][j]) / div if suite else 0.0 for i in INSTANTS]
    vrille = [nombre(v) for v in saut.get("vrille") or [0.0] * VRILLE]
    return x + regles_en_traits(saut["regles"]) + vrille


def traits_video(sauts: list[dict]) -> list[list[float]]:
    return [traits(r, sauts[i - 1] if i else None, sauts[i + 1] if i + 1 < len(sauts) else None) for i, r in enumerate(sauts)]


# --- la figure : {quarts, sens, demi, position, simple}, comme dans la demande ----------------------------------------------


def cle(f: dict) -> tuple:
    return ("simple", f["simple"]) if f["simple"] else (f["quarts"], f["sens"], f["demi"], f["position"])


def figure_des_regles(p: dict) -> dict | None:
    if p.get("somersaults") is None or p.get("position") is None or p.get("halfTwists") is None:
        return None
    quarts = round(4 * p["somersaults"])
    if quarts and not p.get("direction"):
        return None
    return {"quarts": quarts, "sens": p["direction"] if quarts else None, "demi": round(p["halfTwists"]), "position": p["position"], "simple": None}


def proposition(f: dict) -> dict:
    saltos = None if f["quarts"] is None else f["quarts"] / 4
    return {"somersaults": saltos, "direction": f["sens"], "halfTwists": f["demi"], "position": f["position"], "figure_simple": f["simple"]}


FACTEURS = {
    "nature": lambda f: f["simple"] or "",
    "quarts": lambda f: f["quarts"],
    "sens": lambda f: f["sens"],
    "demi": lambda f: f["demi"],
    "position": lambda f: f["position"],
    "couple": lambda f: (f["quarts"], f["demi"]),
}
LISENT_VRILLE = ("demi", "couple")


def concerne(facteur: str, f: dict) -> bool:
    """Une figure simple n'a que son nom ; un saut sans salto n'a pas de sens."""
    return facteur == "nature" or (not f["simple"] and (facteur != "sens" or bool(f["quarts"])))


# --- le second avis : l'enchaînement entier -----------------------------------------------------------------------------------


def lecture(vol: dict) -> dict[str, tuple]:
    """Ce que l'enchaînement dit d'un vol, par question ; ses vrilles ne valent pas pareil avec ou sans salto, sûres ou non."""
    m = vol["movement"]
    demi = min(round(2 * m["twists"]), 3)
    return {"sens": (m["direction"],), "demi": (m["somersaults"] >= 0.75, demi, vol["parts"]["twists"] >= SUR)}


class Avis:
    """Ce que les coachs ont noté en face de chaque lecture de l'enchaînement. `poids` dit de combien une lecture change la
    chance d'une réponse : positif si elle va avec, nul si la lecture n'a jamais été vue."""

    def __init__(self, vols: list[dict | None], figures: list[dict]):
        self.vus: dict[tuple, Counter] = defaultdict(Counter)
        self.total: dict[str, Counter] = defaultdict(Counter)
        for vol, f in zip(vols, figures):
            for question, lu in (lecture(vol) if vol else {}).items():
                if concerne(question, f):
                    self.vus[question, lu][FACTEURS[question](f)] += 1
                    self.total[question][FACTEURS[question](f)] += 1

    def poids(self, vol: dict | None, f: dict) -> float:
        v = 0.0
        for question, lu in (lecture(vol) if vol else {}).items():
            total, vus = self.total[question], self.vus.get((question, lu), Counter())
            if not concerne(question, f):
                continue
            reponse = FACTEURS[question](f)
            attendu = (total[reponse] + 0.5) / (sum(total.values()) + 0.5 * (len(total) + 1))
            v += math.log((vus[reponse] / attendu + LISSAGE) / (sum(vus.values()) + LISSAGE))
        return v


# --- la régression logistique ------------------------------------------------------------------------------------------------


def softmax(s: np.ndarray) -> np.ndarray:
    p = np.exp(s - s.max(axis=1, keepdims=True))
    return p / p.sum(axis=1, keepdims=True)


def lus_pour(facteur: str, x: np.ndarray) -> np.ndarray:
    """Les traits que lit cette question : le tour du corps autour de sa longueur n'apprend rien aux autres."""
    return x if facteur in LISENT_VRILLE else x[..., :-VRILLE]


def avec_constante(x: np.ndarray) -> np.ndarray:
    return np.c_[x, np.ones(len(x))]


def regresser(x: np.ndarray, y: np.ndarray, classes: int, ridge: float = RIDGE) -> np.ndarray:
    """Les poids (traits + constante, classes) : descente accélérée à pas fixe, pénalité quadratique (faible sur la constante)."""
    x = avec_constante(x)
    penalite = np.full((x.shape[1], 1), ridge)
    penalite[-1] = ridge / 100
    pas = 1 / (np.linalg.norm(x, 2) ** 2 / 2 + ridge)
    poids = elan = np.zeros((x.shape[1], classes))
    cible, t = np.eye(classes)[y], 1.0
    for _ in range(TOURS):
        suivant = elan - pas * (x.T @ (softmax(x @ elan) - cible) + penalite * elan)
        t2 = (1 + math.sqrt(1 + 4 * t * t)) / 2
        elan, poids, t = suivant + (t - 1) / t2 * (suivant - poids), suivant, t2
    return poids


class Ressemblance:
    """Les traits d'un saut, suivis de sa ressemblance aux sauts notés (noyau gaussien, à l'échelle de leur écart médian). La pénalité de la
    régression y vaut celle d'une régression à noyau : ce qu'une droite ne sépare pas se lit sur les exemples proches."""

    def __init__(self, notes: np.ndarray):
        self.notes = notes
        ecarts = self.ecarts(notes)
        self.echelle = float(np.median(ecarts)) or 1.0
        noyau = np.exp(-ecarts / self.echelle) + 1e-3 * np.eye(len(notes))
        self.base = np.linalg.inv(np.linalg.cholesky(noyau)).T

    def ecarts(self, x: np.ndarray) -> np.ndarray:
        a = self.notes
        return np.maximum((x * x).sum(axis=1)[:, None] + (a * a).sum(axis=1)[None] - 2 * x @ a.T, 0)

    def lire(self, x: np.ndarray) -> np.ndarray:
        return avec_constante(np.c_[x, RESSEMBLANCE * np.exp(-self.ecarts(x) / self.echelle) @ self.base])


def regresser_figures(lus: dict[str, np.ndarray], parts: dict[str, np.ndarray], y: np.ndarray) -> dict[str, np.ndarray]:
    """Les poids de chaque question, appris ensemble : une figure vaut la somme de ses réponses. `lus` : ce que lit chaque question (sauts,
    traits) ; `parts` : la réponse de chaque figure du catalogue (réponses, figures) ; `y` : la figure notée de chaque saut."""
    penalite = {q: np.r_[np.full(z.shape[1] - 1, RIDGE), RIDGE / 100][:, None] for q, z in lus.items()}
    pas = 1 / (sum(np.linalg.norm(z, 2) ** 2 for z in lus.values()) / 2 + RIDGE)
    poids = {q: np.zeros((z.shape[1], len(parts[q]))) for q, z in lus.items()}
    elan, t = dict(poids), 1.0
    cible = np.eye(next(iter(parts.values())).shape[1])[y]
    for _ in range(TOURS_FIGURES):
        ecart = softmax(sum(z @ elan[q] @ parts[q] for q, z in lus.items())) - cible
        t2 = (1 + math.sqrt(1 + 4 * t * t)) / 2
        for q, z in lus.items():
            suivant = elan[q] - pas * (z.T @ (ecart @ parts[q].T) + penalite[q] * elan[q])
            elan[q], poids[q] = suivant + (t - 1) / t2 * (suivant - poids[q]), suivant
        t = t2
    return poids


class Classifieur:
    def __init__(self, x: list[list[float]], figures: list[dict], vols: list[dict | None] | None = None):
        notes = np.array(x)
        self.avis = Avis(vols or [], figures)
        self.vues = Counter(cle(f) for f in figures)
        self.catalogue = {cle(f): f for f in figures}
        self.cles = sorted(self.catalogue, key=str)
        self.lecteurs = {vrille: Ressemblance(lus_pour("demi" if vrille else "nature", notes)) for vrille in (True, False)}
        self.parts = {}
        for q, lire in FACTEURS.items():
            reponses = [lire(self.catalogue[k]) if concerne(q, self.catalogue[k]) else None for k in self.cles]
            classes = sorted({r for k, r in zip(self.cles, reponses) if concerne(q, self.catalogue[k])}, key=str)
            if classes:
                self.parts[q] = np.array([[float(r == c and concerne(q, self.catalogue[k])) for k, r in zip(self.cles, reponses)] for c in classes])
        self.poids = regresser_figures(self.lire(notes), self.parts, np.array([self.cles.index(cle(f)) for f in figures]))

    def lire(self, x: np.ndarray) -> dict[str, np.ndarray]:
        lus = {vrille: lecteur.lire(lus_pour("demi" if vrille else "nature", x)) for vrille, lecteur in self.lecteurs.items()}
        return {q: lus[q in LISENT_VRILLE] for q in self.parts}

    def valeurs(self, x: list[float], dites: list[dict], vol: dict | None = None) -> dict[tuple, tuple[dict, float]]:
        """{clé: (figure, valeur)} de toutes les figures possibles, plus c'est haut plus c'est probable. `dites` : les réponses des règles et
        de l'enchaînement."""
        chances = softmax(sum(z @ self.poids[q] @ self.parts[q] for q, z in self.lire(np.array([x])).items()))[0]
        chance = dict(zip(self.cles, chances))
        possibles = dict(self.catalogue)
        for f in filter(None, map(figure_des_regles, dites)):
            possibles.setdefault(cle(f), f)
        return {
            k: (f, math.log(max(PLANCHER, chance.get(k, 0.0))) + FREQUENCE * math.log(self.vues[k] + 0.5) + self.avis.poids(vol, f))
            for k, f in possibles.items()
        }


# --- la demande ----------------------------------------------------------------------------------------------------------------


def paires(notes: list[float], sauts: list[float]) -> list[tuple[int, int]]:
    """Chaque note avec le saut mesuré le plus proche, un pour un, les plus proches d'abord."""
    ecarts = sorted((abs(a - b), i, j) for i, a in enumerate(notes) for j, b in enumerate(sauts) if abs(a - b) <= TOLERANCE_S)
    pris_i, pris_j, sortie = set(), set(), []
    for _, i, j in ecarts:
        if i not in pris_i and j not in pris_j:
            pris_i.add(i)
            pris_j.add(j)
            sortie.append((i, j))
    return sortie
