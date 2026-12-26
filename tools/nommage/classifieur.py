"""Le classifieur par facteurs (E2, #53) : apprend des notes des coachs à nommer un saut, à partir de ce que l'appli en mesure.

Une régression logistique par question (figure simple ou non, quarts de salto, sens, demi-vrilles, position), sur les mêmes traits,
la réponse des règles comprise. Une figure vaut la somme des log-probabilités de ses facteurs, plus un peu de sa fréquence. Les figures
possibles sont celles du catalogue appris, celle que disent les règles et celle qu'elles donnent avec l'enchaînement entier.

L'enchaînement entier (décodage du mode ultra, src/ultra/fromTrack.ts) donne un second avis sur le sens et les demi-vrilles. Il ne remplace
pas la réponse : il pèse autant que les notes d'apprentissage le montrent fiable.

Les questions qui font un salto (combien de quarts, dans quel sens, quelle position) ne lisent que les mesures qui les concernent : avec plus
de cent traits pour quelques dizaines de saltos notés, le modèle répondait « pas de salto » à un tour presque complet. La position d'un
salto s'apprend en plus sur les seuls saltos notés : celle des autres sauts se lit autrement. Calcul exact et sans hasard : même demande, même réponse.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict

import numpy as np

TOLERANCE_S = 0.3  # une note et un saut mesuré à 0,3 s au plus sont le même saut (comme le juge)
MINIMUM = 20  # figures notées sous lesquelles on n'apprend rien : les règles restent
RIDGE = 10.0
FREQUENCE = 0.15  # poids de la fréquence des figures dans les notes
RIDGE_PROPRE = 3.0  # quarts et sens, lus sur leurs seules mesures : peu de traits, moins de pénalité
RIDGE_SALTO = 1.0  # position des saltos
MINIMUM_SALTOS = 9  # saltos notés sous lesquels leur position reste lue avec celle des autres sauts
TOURS = 300
LISSAGE = 3.0  # notes fictives, réparties comme les réponses, ajoutées à chaque lecture de l'enchaînement
SUR = 0.5  # confiance de l'enchaînement dans ses vrilles, comme dans src/eval/routineNames.ts
PLANCHER = 1e-4  # une réponse jamais vue reste possible (la figure des règles)
SALTO = "position des saltos"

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
    return x + regles_en_traits(saut["regles"])


def forme_salto(saut: dict) -> list[float]:
    """Ce qui dit la position d'un salto : hanches et genoux au plus fermé et au sommet, corps ramassé, lecture de l'enchaînement."""
    forme, vol = saut["traits"]["shape"], saut["vol"]
    hanche, genou = forme["hipAngle"], forme["kneeAngle"]
    # Au plus fermé, l'enchaînement écarte les images mal lues ; sans pose en l'air (null), la mesure de l'appli.
    lus = [mesure["min"] if vol is None or vol[k] is None else vol[k] for k, mesure in (("hip", hanche), ("knee", genou))]
    x = [nombre(v) / 60 for v in (*lus, hanche["min"], genou["min"], hanche["atPeak"], genou["atPeak"])]
    x.append(nombre(forme["compactness"]["max"]) / 0.15)
    return x + [float(vol is not None and vol["movement"]["position"] == p) for p in ("tuck", "pike", "straight")]


def tour_mesure(saut: dict) -> float:
    """Les tours du corps d'un bout à l'autre de la suite normalisée, à côté de ceux que compte l'appli."""
    if not saut["suite"]:
        return 0.0
    j = saut["suite"]["columns"].index("orient_turns")
    lus = [ligne[j] for ligne in saut["suite"]["data"] if isinstance(ligne[j], (int, float)) and math.isfinite(ligne[j])]
    return lus[-1] - lus[0] if len(lus) > 1 else 0.0


def mesures_quarts(saut: dict) -> list[float]:
    """Ce qui dit combien le corps a tourné."""
    t, vol, regles = saut["traits"], saut["vol"], saut["regles"]
    n, corps, quarts = abs(nombre(t["rotation"]["turns"])), t["orientation"], round(4 * (regles.get("somersaults") or 0))
    x = [2 * n, 2 * min(1.0, n), 2 * abs(tour_mesure(saut)), 2.0 * (n > 0.5), 2.0 * (0.5 < n < 0.8), nombre(t["rotation"]["confidence"])]
    x += [nombre(corps["maxDeviationDeg"]) / 90, nombre(corps["peakAngularVelocityDps"]) / 400, nombre(corps["meanAbsAngularVelocityDps"]) / 200]
    saltos = vol["movement"]["somersaults"] if vol else 0
    x += [2.0 * (saltos >= 0.7), 2.0 * (saltos > 1), 2.0 * (quarts == 0), 2.0 * (quarts == 3), 2.0 * (quarts == 4), 2.0 * (quarts > 4)]
    return [*x, nombre(t["timing"]["flightTimeS"]), nombre(t["trajectory"]["riseBodyLengths"]), *appuis(saut), nombre(t["quality"]["pose"])]


def mesures_sens(saut: dict) -> list[float]:
    """Ce qui dit de quel côté : le tour, rapporté au côté où l'athlète regarde, et les deux lectures. Une demi-vrille retourne ce côté."""
    n, m = cote(saut) * nombre(saut["traits"]["rotation"]["turns"]), saut["vol"]["movement"] if saut["vol"] else {}
    x = [2 * n, 2 * cote(saut) * tour_mesure(saut), 2.0 * (n > 0.4), 2.0 * (n < -0.4)]
    x += [2.0 * (lu.get("direction") == s) for lu in (saut["regles"], m) for s in ("front", "back")]
    return x + [2.0 * (m.get("twists") == v) for v in (0, 0.5, 1)] + [2.0 * ((m.get("twists") or 0) > 1)]


PROPRES = {"quarts": mesures_quarts, "sens": mesures_sens, SALTO: forme_salto}


def mesures_propres(saut: dict) -> dict[str, list[float]]:
    return {nom: lire(saut) for nom, lire in PROPRES.items()}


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
}


def concerne(facteur: str, f: dict) -> bool:
    """Une figure simple n'a que son nom ; un saut sans salto n'a pas de sens."""
    return facteur == "nature" or (not f["simple"] and (facteur != "sens" or bool(f["quarts"])))


def est_salto(f: dict) -> bool:
    """Trois quarts de tour au moins, comme le juge."""
    return (f["quarts"] or 0) >= 3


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


def _softmax(s: np.ndarray) -> np.ndarray:
    p = np.exp(s - s.max(axis=1, keepdims=True))
    return p / p.sum(axis=1, keepdims=True)


def _avec_constante(x: np.ndarray) -> np.ndarray:
    return np.c_[x, np.ones(len(x))]


def regresser(x: np.ndarray, y: np.ndarray, classes: int, ridge: float = RIDGE) -> np.ndarray:
    """Les poids (traits + constante, classes) : descente accélérée à pas fixe, pénalité quadratique (faible sur la constante)."""
    x = _avec_constante(x)
    penalite = np.full((x.shape[1], 1), ridge)
    penalite[-1] = ridge / 100
    pas = 1 / (np.linalg.norm(x, 2) ** 2 / 2 + ridge)
    poids = elan = np.zeros((x.shape[1], classes))
    cible, t = np.eye(classes)[y], 1.0
    for _ in range(TOURS):
        suivant = elan - pas * (x.T @ (_softmax(x @ elan) - cible) + penalite * elan)
        t2 = (1 + math.sqrt(1 + 4 * t * t)) / 2
        elan, poids, t = suivant + (t - 1) / t2 * (suivant - poids), suivant, t2
    return poids


class Classifieur:
    def __init__(
        self, x: list[list[float]], figures: list[dict], vols: list[dict | None] | None = None, propres: list[dict[str, list[float]]] | None = None
    ):
        x = np.array(x)
        self.avis = Avis(vols or [], figures)
        self.vues = Counter(cle(f) for f in figures)
        self.catalogue = {cle(f): f for f in figures}
        self.modeles = {}
        lire = lambda nom: np.array([p[nom] for p in propres])  # noqa: E731
        self.propres = set()  # les questions lues sur leurs propres mesures
        for nom in FACTEURS:
            lignes = [i for i, f in enumerate(figures) if concerne(nom, f)]
            if propres and nom in PROPRES:
                self._apprendre(nom, lire(nom), figures, lignes, RIDGE_PROPRE, nom)
                self.propres.add(nom)
            else:
                self._apprendre(nom, x, figures, lignes, RIDGE, nom)
        saltos = [i for i, f in enumerate(figures) if est_salto(f)]
        if propres and len(saltos) >= MINIMUM_SALTOS:
            self._apprendre(SALTO, lire(SALTO), figures, saltos, RIDGE_SALTO, "position")
            self.propres.add(SALTO)

    def _apprendre(self, nom: str, x: np.ndarray, figures: list[dict], lignes: list[int], ridge: float, facteur: str) -> None:
        reponses = [FACTEURS[facteur](figures[i]) for i in lignes]
        classes = sorted(set(reponses), key=str)
        if len(classes) > 1:
            y = np.array([classes.index(r) for r in reponses])
            self.modeles[nom] = (classes, regresser(x[lignes], y, len(classes), ridge))

    def nommer(self, x: list[float], dites: list[dict], vol: dict | None = None, propres: dict[str, list[float]] | None = None) -> list[dict]:
        """Les trois figures les plus probables, la meilleure d'abord. `dites` : les réponses des règles et de l'enchaînement."""
        lignes = {nom: _avec_constante(np.array([propres[nom] if nom in self.propres else x])) for nom in self.modeles}
        chances = {nom: dict(zip(self.modeles[nom][0], _softmax(ligne @ self.modeles[nom][1])[0])) for nom, ligne in lignes.items()}
        des_saltos = chances.pop(SALTO, None)
        possibles = dict(self.catalogue)
        for f in filter(None, map(figure_des_regles, dites)):
            possibles.setdefault(cle(f), f)

        def valeur(k: tuple) -> float:
            f = possibles[k]
            v = FREQUENCE * math.log(self.vues[k] + 0.5) + self.avis.poids(vol, f)
            lues = {**chances, "position": des_saltos} if des_saltos and est_salto(f) else chances
            return v + sum(math.log(max(PLANCHER, c.get(FACTEURS[nom](f), 0.0))) for nom, c in lues.items() if concerne(nom, f))

        return [proposition(possibles[k]) for k in sorted(possibles, key=lambda k: (-valeur(k), str(k)))[:3]]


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


def repondre(demande: dict, mesures: dict[str, list[dict]]) -> dict:
    """La réponse du contrat (README.md) : `mesures` est ce que rend scripts/nommage-traits.ts, par vidéo."""
    x, figures, vols, propres = [], [], [], []
    for v in demande.get("apprentissage") or []:
        sauts = mesures.get(v["videoId"]) or []
        lus = traits_video(sauts)
        for i, j in paires([n["apexS"] for n in v["sauts"]], [s["apexS"] for s in sauts]):
            if v["sauts"][i]["etat"] == "figure":
                x.append(lus[j])
                figures.append(v["sauts"][i]["figure"])
                vols.append(sauts[j]["vol"])
                propres.append(mesures_propres(sauts[j]))
    modele = Classifieur(x, figures, vols, propres) if len(figures) >= MINIMUM else None
    videos = {}
    for v in demande["videos"]:
        sauts = mesures.get(v["videoId"])
        if sauts is None:
            continue
        videos[v["videoId"]] = {
            "sauts": [
                {
                    "apexS": s["apexS"],
                    "propositions": modele.nommer(t, [s["regles"], *s["ensemble"]], s["vol"], mesures_propres(s)) if modele else s["ensemble"],
                }
                for s, t in zip(sauts, traits_video(sauts))
            ]
        }
    return {"videos": videos}
