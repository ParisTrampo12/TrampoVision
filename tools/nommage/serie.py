"""La série décodée d'un bout à l'autre (E3, #53) : une figure part de la position où la précédente est arrivée.

Quatre positions sur la toile : debout, assis, dos, ventre. Les notes d'apprentissage disent la position avant et après chaque figure ; une
régression apprend à la reconnaître à la posture du corps juste avant, pendant et juste après le contact (src/eval/bedPosture.ts). La suite
de figures retenue est celle qui va le mieux à la fois avec chaque saut, avec chaque contact, et d'un saut au suivant (programmation
dynamique, exacte). Un enchaînement impossible coûte sans être interdit : un saut a pu être manqué ou mal noté.

La suite des genres compte aussi un peu : après un saut droit d'élan vient souvent un autre saut droit, au milieu d'une série presque jamais. Ce
que les notes d'apprentissage montrent de ces suites s'ajoute à ce que chaque saut dit de lui-même.
"""

from __future__ import annotations

import math
from collections import Counter
from itertools import product

import numpy as np
from classifieur import DEPART, MINIMUM, RECEPTION, Classifieur, avec_constante, cle, cote, nombre, paires, proposition, regresser, softmax, traits_video

POSITIONS = ("debout", "assis", "dos", "ventre")
CONTACT_S = 1.0  # contact le plus long entre deux sauts qui se suivent ; au-delà, l'athlète a pu se relever
ECART_S = 2.5  # entre deux sommets, quand le départ ou la réception n'est pas connu
FENETRES, MESURES = 3, 17  # par contact et par côté, comme src/eval/bedPosture.ts
COTES = (0, 4, 8)  # les mesures qui changent de signe selon le côté où l'athlète regarde
RIDGE_CONTACT = 3.0
POIDS_CONTACT = 2.0  # de chaque bout d'une figure
RUPTURE = 1.5  # ce que coûte une position qui ne suit pas
RARETE = 0.5  # part de la fréquence des positions retirée : le classifieur la compte déjà, et une posture illisible ne doit pas dire « debout »
PLANCHER = 0.003

SIMPLES = {  # (départ, arrivée) des figures simples du site
    "assis": ("debout", "assis"),
    "demi-vrille-assis": ("debout", "assis"),
    "dos": ("debout", "dos"),
    "demi-vrille-dos": ("debout", "dos"),
    "ventre": ("debout", "ventre"),
    "demi-vrille-ventre": ("debout", "ventre"),
    "assis-debout": ("assis", "debout"),
    "assis-demi-vrille-debout": ("assis", "debout"),
    "dos-debout": ("dos", "debout"),
    "dos-demi-vrille-debout": ("dos", "debout"),
    "ventre-debout": ("ventre", "debout"),
    "ventre-demi-vrille-debout": ("ventre", "debout"),
    "ecart": ("debout", "debout"),
}
GENRES = ("droit", "forme", "vrille", "simple", "salto")
POIDS_GENRES = 0.6  # de ce que vaut un genre après un autre
LISSAGE = 5.0  # suites ajoutées à celles des notes, comme si l'ordre ne comptait pas : sans notes, aucun effet
AUTRE_FACE = {"dos": "ventre", "ventre": "dos"}


def passages(f: dict) -> list[tuple[str, str]]:
    """Les (départ, arrivée) possibles d'une figure."""
    if f["simple"]:
        connu = SIMPLES.get(f["simple"])
        return [connu] if connu else [(a, b) for a in POSITIONS for b in POSITIONS]
    quarts = (f["quarts"] or 0) % 4
    if quarts == 0:
        return [("debout", "debout")]
    if quarts == 2:
        return [("assis", "ventre"), ("assis", "dos"), ("ventre", "dos"), ("dos", "ventre")]
    # Un quart de tour vers l'avant, en plus des tours entiers, mène de debout au ventre et du dos à debout ; trois quarts, l'inverse.
    vers_avant = quarts if f["sens"] == "front" else 4 - quarts
    arrivee, depart = ("ventre", "dos") if vers_avant == 1 else ("dos", "ventre")
    if f["demi"] % 2:  # une demi-vrille retourne le corps, avant ou après le salto
        return [("debout", arrivee), ("debout", AUTRE_FACE[arrivee]), (depart, "debout"), (AUTRE_FACE[depart], "debout")]
    return [("debout", arrivee), (depart, "debout")]


def se_suivent(a: dict, b: dict) -> bool:
    fin, debut = a["traits"]["timing"].get("landingTimeS"), b["traits"]["timing"].get("takeoffTimeS")
    return debut - fin < CONTACT_S if fin is not None and debut is not None else b["apexS"] - a["apexS"] < ECART_S


def genre(f: dict) -> str:
    if f["simple"]:
        return "simple"
    if (f["quarts"] or 0) >= 3:
        return "salto"
    if f["demi"]:
        return "vrille"
    return "droit" if f["position"] == "straight" else "forme"


def suites_de_genres(videos: list[dict]) -> dict[tuple[str, str], float]:
    """Ce que vaut le genre b juste après le genre a, d'après les notes : le logarithme de sa fréquence après a sur sa fréquence partout. Deux notes
    séparées par un saut raté ou partagé, ou trop éloignées, ne disent rien."""
    vues: Counter = Counter()
    for v in videos:
        sauts = sorted(v["sauts"], key=lambda n: n["apexS"])
        for a, b in zip(sauts, sauts[1:]):
            if a["etat"] == b["etat"] == "figure" and b["apexS"] - a["apexS"] < ECART_S:
                vues[genre(a["figure"]), genre(b["figure"])] += 1
    apres = {b: (sum(vues[a, b] for a in GENRES) + 1) / (sum(vues.values()) + len(GENRES)) for b in GENRES}
    total = {a: sum(vues[a, b] for b in GENRES) for a in GENRES}
    return {(a, b): POIDS_GENRES * math.log((vues[a, b] / apres[b] + LISSAGE) / (total[a] + LISSAGE)) for a, b in product(GENRES, GENRES)}


def posture(saut: dict | None, bout: str) -> list[float]:
    """Les mesures de `bout` (takeoff ou landing), du côté où l'athlète regarde alors ; des zéros si elles manquent."""
    fenetres = (saut.get("postures") or {}).get(bout) if saut else None
    if not fenetres:
        return [0.0] * (FENETRES * MESURES)
    sens = cote(saut, DEPART if bout == "takeoff" else RECEPTION)
    return [nombre(v) * (sens if k in COTES else 1.0) for fenetre in fenetres for k, v in enumerate(fenetre)]


def contacts(sauts: list[dict]) -> list[tuple[list[float], list[float]]]:
    """(arrivée du saut d'avant, départ du saut d'après) autour de chaque saut : `[i][1]` est le départ du saut i, `[i + 1][0]` son arrivée.
    Quand deux sauts se suivent, c'est le même contact, lu des deux côtés."""
    sortie = []
    for i in range(len(sauts) + 1):
        avant, apres = sauts[i - 1] if i else None, sauts[i] if i < len(sauts) else None
        if avant and apres and not se_suivent(avant, apres):
            sortie.append((posture(avant, "landing") + posture(None, ""), posture(None, "") + posture(apres, "takeoff")))
        else:
            lu = posture(avant, "landing") + posture(apres, "takeoff")
            sortie.append((lu, lu))
    return sortie


class Contacts:
    """La position sur la toile, apprise de la posture autour du contact."""

    def __init__(self, x: list[list[float]], y: list[str], aides: list[tuple[list[float], str, float]] | None = None):
        """`aides` : des contacts en plus (posture, position, poids), sans effet sur la fréquence des positions."""
        aides = aides or []
        self.classes, self.poids = sorted({*y, *(p for _, p, _ in aides)}), None
        self.part = {e: (y.count(e) + 0.5) / (len(y) + 2) for e in POSITIONS}
        if len(self.classes) > 1:
            rangs = np.array([self.classes.index(v) for v in [*y, *(p for _, p, _ in aides)]])
            compte = np.array([1.0] * len(y) + [c for _, _, c in aides])
            self.poids = regresser(np.array([*x, *(a for a, _, _ in aides)]), rangs, len(self.classes), RIDGE_CONTACT, compte)

    def valeurs(self, x: list[float]) -> dict[str, float]:
        """Ce que vaut chaque position : sa log-probabilité, moins une part de ce que vaut sa fréquence seule."""
        if self.poids is None:
            return dict.fromkeys(POSITIONS, 0.0)
        p = dict(zip(self.classes, softmax(avec_constante(np.array([x])) @ self.poids)[0]))
        return {e: POIDS_CONTACT * (math.log(max(PLANCHER, p.get(e, 0.0))) - RARETE * math.log(self.part[e])) for e in POSITIONS}


Etat = tuple[str, str]  # position sur la toile, genre de la figure d'un côté du contact
ETATS = tuple(product(POSITIONS, GENRES))


def relier(m: dict[Etat, float], suivent: bool, suites: dict[tuple[str, str], float]) -> dict[Etat, float]:
    """Ce que vaut chaque état de l'autre côté d'un contact : `suites` donne ce que vaut le genre de ce côté-ci avec celui de l'autre. Deux sauts
    qui ne se suivent pas : on ne sait rien de l'un à l'autre."""
    if not suivent:
        return dict.fromkeys(ETATS, max(m.values()))
    sortie = {}
    for g in GENRES:
        ici = {e: max(m[e, h] + suites[h, g] for h in GENRES) for e in POSITIONS}
        haut = max(ici.values())
        sortie |= {(e, g): max(v, haut - RUPTURE) for e, v in ici.items()}
    return sortie


def decoder(
    sauts: list[dict], figures: list[dict[tuple, tuple[dict, float]]], modele: Contacts, suites: dict[tuple[str, str], float] | None = None
) -> list[list[dict]]:
    """Les trois meilleures figures de chaque saut, chacune notée par la meilleure série qui la contient. `figures` : par saut,
    {clé: (figure, valeur)}. `suites` : `suites_de_genres` ; sans elles, l'ordre des genres ne compte pas."""
    suites = suites or dict.fromkeys(product(GENRES, GENRES), 0.0)
    a_rebours = {(b, a): v for (a, b), v in suites.items()}
    n, lus = len(sauts), contacts(sauts)
    arcs = []
    for i, possibles in enumerate(figures):
        depart, arrivee = modele.valeurs(lus[i][1]), modele.valeurs(lus[i + 1][0])
        arcs.append([(k, (a, g), (b, g), v + depart[a] + arrivee[b]) for k, (f, v) in possibles.items() for g in [genre(f)] for a, b in passages(f)])
    suivent = [se_suivent(a, b) for a, b in zip(sauts, sauts[1:])]
    zero, rien = dict.fromkeys(ETATS, 0.0), dict.fromkeys(ETATS, -math.inf)
    avant, apres = [zero], [zero] * (n + 1)
    for i in range(n):
        m = dict(rien)
        for _, a, b, v in arcs[i]:
            m[b] = max(m[b], avant[i][a] + v)
        avant.append(relier(m, i + 1 < n and suivent[i], suites))
    for i in range(n - 1, -1, -1):
        m = dict(rien)
        for _, a, b, v in arcs[i]:
            m[a] = max(m[a], apres[i + 1][b] + v)
        apres[i] = relier(m, i > 0 and suivent[i - 1], a_rebours)
    sortie = []
    for i in range(n):
        notes: dict[tuple, float] = {}
        for k, a, b, v in arcs[i]:
            notes[k] = max(notes.get(k, -math.inf), avant[i][a] + v + apres[i + 1][b])
        sortie.append([proposition(figures[i][k][0]) for k in sorted(notes, key=lambda k: (-notes[k], str(k)))[:3]])
    return sortie


AUTRE_SENS = {"front": "back", "back": "front", None: None}
RETOURS = {"assis": "assis-debout", "dos": "dos-debout", "ventre": "ventre-debout"}
RETOURS |= {f"demi-vrille-{a}": f"{a}-demi-vrille-debout" for a in RETOURS}
RETOURS |= {b: a for a, b in RETOURS.items()}
POIDS_ENVERS = 0.5  # d'un saut lu à l'envers, quand un saut noté vaut 1


def a_l_envers(f: dict) -> dict:
    """La figure que l'on voit quand la vidéo est lue de la fin au début : l'arrivée devient le départ, et le sens change. Sauf avec un nombre
    impair de demi-vrilles : le corps regarde de l'autre côté à l'arrivée, et vu de là le salto tourne dans le même sens."""
    sens = f["sens"] if (f["demi"] or 0) % 2 else AUTRE_SENS[f["sens"]]
    return {**f, "sens": sens, "simple": RETOURS.get(f["simple"], f["simple"])}


def retournes(sauts: list[dict]) -> list[tuple[float, list[float], list[float], list[float]]]:
    """(sommet dans la vidéo, traits, posture au départ, posture à l'arrivée) de chaque saut d'une série lue à l'envers."""
    touches = contacts(sauts)
    return [(s["endroitS"], lu, touches[i][1], touches[i + 1][0]) for i, (s, lu) in enumerate(zip(sauts, traits_video(sauts)))]


POIDS_SYNTHESE = 0.5  # d'un saut de synthèse, quand un saut noté vaut 1


def exemples(sauts: list[dict], notes: list[dict]) -> list[tuple[list[float], dict]]:
    """(traits, figure) de chaque saut noté d'une série de synthèse."""
    lus = traits_video(sauts)
    return [(lus[j], notes[i]["figure"]) for i, j in paires([n["apexS"] for n in notes], [s["apexS"] for s in sauts])]


def repondre(
    demande: dict, mesures: dict[str, list[dict]], synthese: list[tuple[list[float], dict]] | None = None, envers: dict[str, list] | None = None
) -> dict:
    """La réponse du contrat (README.md) : `mesures` est ce que rend scripts/nommage-traits.ts, par vidéo. `synthese` : les exemples des
    séries de synthese.py, pour le classifieur seul. `envers` : par vidéo d'apprentissage, ses sauts lus à l'envers (`retournes`)."""
    x, figures, postures, positions, lus_a_l_envers = [], [], [], [], []
    for v in demande.get("apprentissage") or []:
        sauts = mesures.get(v["videoId"]) or []
        retour = (envers or {}).get(v["videoId"]) or []
        lus_a_l_envers += [
            (retour[j], a_l_envers(v["sauts"][i]["figure"]))
            for i, j in paires([n["apexS"] for n in v["sauts"]], [r[0] for r in retour])
            if v["sauts"][i]["etat"] == "figure"
        ]
        lus, touches = traits_video(sauts), contacts(sauts)
        for i, j in paires([n["apexS"] for n in v["sauts"]], [s["apexS"] for s in sauts]):
            if v["sauts"][i]["etat"] != "figure":
                continue
            f = v["sauts"][i]["figure"]
            x.append(lus[j])
            figures.append(f)
            if len(possibles := passages(f)) == 1:
                postures += [touches[j][1], touches[j + 1][0]]
                positions += possibles[0]
    aides = [(lu, f, POIDS_SYNTHESE) for lu, f in synthese or []]
    # Un salto avant à l'envers n'est pas toujours une figure que les athlètes font : seules celles déjà notées s'apprennent ainsi.
    notees = {cle(f) for f in figures}
    aides += [(lu, f, POIDS_ENVERS) for (_, lu, _, _), f in lus_a_l_envers if cle(f) in notees]
    modele = Classifieur(x, figures, aides) if len(figures) >= MINIMUM else None
    seuls = [(r, possibles[0]) for r, f in lus_a_l_envers if len(possibles := passages(f)) == 1]
    toile = Contacts(postures, positions, [(r[2 + k], bouts[k], POIDS_ENVERS) for r, bouts in seuls for k in (0, 1)])
    suites = suites_de_genres(demande.get("apprentissage") or [])
    videos = {}
    for v in demande["videos"]:
        sauts = mesures.get(v["videoId"])
        if sauts is None:
            continue
        if modele:
            valeurs = modele.valeurs_de(traits_video(sauts), [[s["regles"], *s["ensemble"]] for s in sauts])
            noms = decoder(sauts, valeurs, toile, suites)
        else:
            noms = [s["ensemble"] for s in sauts]
        videos[v["videoId"]] = {"sauts": [{"apexS": s["apexS"], "propositions": p} for s, p in zip(sauts, noms)]}
    return {"videos": videos}
