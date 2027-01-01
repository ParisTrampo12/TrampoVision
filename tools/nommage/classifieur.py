"""Le classifieur par facteurs (E2, #53) : apprend des notes des coachs à nommer un saut, à partir de ce que l'appli en mesure.

Un seul modèle note la figure entière : la somme de ce que valent ses facteurs (figure simple ou non, quarts de salto, sens, demi-vrilles,
position, et quarts avec demi-vrilles ensemble). Il apprend à mettre la bonne figure devant toutes les autres, pas à répondre à chaque
question séparément. Il lit les traits, réponse des règles comprise, et la ressemblance du saut à chacun des sauts notés. Des sauts de
synthèse (synthese.py) lui montrent, avec moins de poids, les figures que les notes ont peu ou pas. S'y ajoute un peu de la fréquence de la
figure dans les notes. Les figures possibles sont celles qu'il a apprises, celle que disent les règles et celle qu'elles donnent avec
l'enchaînement entier.

L'enchaînement entier (décodage du mode ultra, src/ultra/fromTrack.ts) donne un second avis sur le sens et les demi-vrilles. Il ne remplace
pas la réponse : il pèse autant que les notes d'apprentissage le montrent fiable. Calcul exact et sans hasard : même demande, même réponse.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import repeat

import numpy as np

TOLERANCE_S = 0.3  # une note et un saut mesuré à 0,3 s au plus sont le même saut (comme le juge)
MINIMUM = 20  # figures notées sous lesquelles on n'apprend rien : les règles restent
RIDGE = 10.0
FREQUENCE = 0.15  # poids de la fréquence des figures dans les notes
TOURS = 300
RESSEMBLANCE = 20.0  # poids de la ressemblance aux sauts notés, à côté des traits
NEGLIGE = 0.05  # une direction des traits où les exemples varient moins que cette part de la pénalité n'apprend rien
LISSAGE = 3.0  # notes fictives, réparties comme les réponses, ajoutées à chaque lecture de l'enchaînement
SUR = 0.5  # confiance de l'enchaînement dans ses vrilles, comme dans src/eval/routineNames.ts
PLANCHER = 1e-7  # une figure jamais apprise reste possible (celle des règles)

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
        return self.poids_lus(lecture(vol) if vol else {}, f)

    def poids_lus(self, lus: dict[str, tuple], f: dict) -> float:
        v = 0.0
        for question, lu in lus.items():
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


def regresser(x: np.ndarray, y: np.ndarray, classes: int, ridge: float = RIDGE, compte: np.ndarray | None = None) -> np.ndarray:
    """Les poids (traits + constante, classes) : descente accélérée à pas fixe, pénalité quadratique (faible sur la constante). `compte` : ce
    que vaut chaque exemple, 1 par défaut."""
    x = avec_constante(x)
    compte = np.ones((len(x), 1)) if compte is None else compte[:, None]
    penalite = np.full((x.shape[1], 1), ridge)
    penalite[-1] = ridge / 100
    pas = 1 / (norme2(x * np.sqrt(compte)) / 2 + ridge)
    poids = elan = np.zeros((x.shape[1], classes))
    cible, t = np.eye(classes)[y], 1.0
    for _ in range(TOURS):
        suivant = elan - pas * (x.T @ (compte * (softmax(x @ elan) - cible)) + penalite * elan)
        t2 = (1 + math.sqrt(1 + 4 * t * t)) / 2
        elan, poids, t = suivant + (t - 1) / t2 * (suivant - poids), suivant, t2
    return poids


def norme2(x: np.ndarray) -> float:
    """Le carré de la plus grande valeur singulière de `x`, qui a bien plus de lignes que de colonnes."""
    return float(np.linalg.eigvalsh(x.T @ x)[-1])


def ecarts(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Le carré de la distance de chaque ligne de `a` à chaque ligne de `b`."""
    return np.maximum((a * a).sum(axis=1)[:, None] + (b * b).sum(axis=1)[None] - 2 * a @ b.T, 0)


class Lecteur:
    """Les traits d'un saut, suivis de sa ressemblance aux sauts notés (noyau gaussien, à l'échelle de leur écart médian), ramenés aux
    directions où les exemples varient. La pénalité de la régression y vaut celle d'une régression à noyau : ce qu'une droite ne sépare pas
    se lit sur les exemples proches."""

    def __init__(self, x: np.ndarray, poids: np.ndarray, notes: int):
        self.notes = x[:notes]
        proches = ecarts(self.notes, self.notes)
        self.echelle = float(np.median(proches)) or 1.0
        noyau = np.exp(-proches / self.echelle) + 1e-3 * np.eye(notes)
        self.base = np.linalg.inv(np.linalg.cholesky(noyau)).T
        tous = self.complets(x) * np.sqrt(poids)[:, None]
        valeurs, axes = np.linalg.eigh(tous.T @ tous)
        self.axes = axes[:, valeurs > NEGLIGE * RIDGE]

    def complets(self, x: np.ndarray) -> np.ndarray:
        return np.c_[x, RESSEMBLANCE * np.exp(-ecarts(x, self.notes) / self.echelle) @ self.base]

    def lire(self, x: np.ndarray) -> np.ndarray:
        return avec_constante(self.complets(x) @ self.axes)


class Classifieur:
    """`aides` : des exemples en plus des notes (traits, figure, poids), pour le modèle seul ; ni la fréquence des figures ni l'avis de
    l'enchaînement ne les comptent."""

    def __init__(
        self, x: list[list[float]], figures: list[dict], vols: list[dict | None] | None = None, aides: list[tuple[list[float], dict, float]] | None = None
    ):
        aides = aides or []
        self.avis = Avis(vols or [], figures)
        self.vues = Counter(cle(f) for f in figures)
        toutes = [*figures, *(f for _, f, _ in aides)]
        self.catalogue = {cle(f): f for f in toutes}
        self.cles = sorted(self.catalogue, key=str)
        self.parts = {vrille: self.reponses([q for q in FACTEURS if (q in LISENT_VRILLE) == vrille]) for vrille in (True, False)}
        traits_, poids = np.array([*x, *(t for t, _, _ in aides)], float), np.array([1.0] * len(x) + [p for _, _, p in aides])
        self.lecteurs = {v: Lecteur(self.vus(v, traits_), poids, len(x)) for v in self.parts}
        rang = {k: i for i, k in enumerate(self.cles)}
        self.regresser(self.lire(traits_), np.eye(len(self.cles))[[rang[cle(f)] for f in toutes]], poids[:, None])

    def reponses(self, questions: list[str]) -> tuple[int, np.ndarray]:
        """Le nombre de questions, et ce que chaque figure du catalogue répond à chacune : une ligne par réponse, une colonne par figure."""
        figures, lignes = [self.catalogue[k] for k in self.cles], []
        for q in questions:
            dites = [(FACTEURS[q](f),) if concerne(q, f) else None for f in figures]
            lignes += [[float(d == r) for d in dites] for r in sorted({d for d in dites if d}, key=str)]
        return len(questions), np.array(lignes).reshape(len(lignes), len(figures))

    @staticmethod
    def vus(vrille: bool, x: np.ndarray) -> np.ndarray:
        return lus_pour("demi" if vrille else "nature", x)

    def lire(self, x: np.ndarray) -> dict[bool, np.ndarray]:
        return {v: lecteur.lire(self.vus(v, x)) for v, lecteur in self.lecteurs.items()}

    def regresser(self, lus: dict[bool, np.ndarray], cible: np.ndarray, poids: np.ndarray) -> None:
        """Toutes les questions apprises ensemble : une figure vaut la somme de ses réponses (descente accélérée, comme `regresser`).
        Les deux moitiés des traits se calculent en même temps, chacune sur son processeur : le même résultat qu'à la suite."""
        pas = 1 / (sum(self.parts[v][0] * norme2(z * np.sqrt(poids)) for v, z in lus.items()) / 2 + RIDGE)
        penalite = {v: np.r_[np.full(z.shape[1] - 1, RIDGE), RIDGE / 100][:, None] for v, z in lus.items()}
        self.poids = {v: np.zeros((z.shape[1], len(self.parts[v][1]))) for v, z in lus.items()}
        elan, t = dict(self.poids), 1.0

        def vaut(v: bool) -> np.ndarray:
            # Les réponses d'abord, bien moins nombreuses que les figures : moitié moins de calcul.
            return (lus[v] @ elan[v]) @ self.parts[v][1]

        def avancer(v: bool, ecart: np.ndarray, inertie: float) -> None:
            suivant = elan[v] - pas * (lus[v].T @ (ecart @ self.parts[v][1].T) + penalite[v] * elan[v])
            elan[v], self.poids[v] = suivant + inertie * (suivant - self.poids[v]), suivant

        with ThreadPoolExecutor(len(lus)) as pool:
            for _ in range(TOURS):
                ecart = poids * (softmax(sum(pool.map(vaut, lus))) - cible)
                t2 = (1 + math.sqrt(1 + 4 * t * t)) / 2
                list(pool.map(avancer, lus, repeat(ecart), repeat((t - 1) / t2)))
                t = t2

    def valeurs(self, x: list[float], dites: list[dict], vol: dict | None = None) -> dict[tuple, tuple[dict, float]]:
        """{clé: (figure, valeur)} de toutes les figures possibles, plus c'est haut plus c'est probable. `dites` : les réponses des règles et
        de l'enchaînement."""
        return self.valeurs_de([x], [dites], [vol])[0]

    def valeurs_de(self, x: list[list[float]], dites: list[list[dict]], vols: list[dict | None]) -> list[dict[tuple, tuple[dict, float]]]:
        """`valeurs` de plusieurs sauts, lus ensemble."""
        if not x:
            return []
        chances = softmax(sum((z @ self.poids[v]) @ self.parts[v][1] for v, z in self.lire(np.array(x, float)).items()))
        return [self._valeurs(dict(zip(self.cles, c)), d, lecture(v) if v else {}) for c, d, v in zip(chances.tolist(), dites, vols)]

    def _valeurs(self, chance: dict[tuple, float], dites: list[dict], lus: dict[str, tuple]) -> dict[tuple, tuple[dict, float]]:
        possibles = dict(self.catalogue)
        for f in filter(None, map(figure_des_regles, dites)):
            possibles.setdefault(cle(f), f)
        return {
            k: (f, math.log(max(PLANCHER, chance.get(k, 0.0))) + FREQUENCE * math.log(self.vues[k] + 0.5) + self.avis.poids_lus(lus, f))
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
