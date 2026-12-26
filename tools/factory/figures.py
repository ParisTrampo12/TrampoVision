"""Le juge des figures nommées (#53) : ce que la chaîne nomme contre ce que les coachs ont noté. Bibliothèque standard seule.

La mesure qui décide est le **F1 des figures nommées** :
- un saut noté est **retrouvé** si la chaîne rend un saut dont le sommet est à 0,3 s au plus (appariement un pour un) ;
- une figure est **juste** si quarts de salto, sens, demi-vrilles et position sont identiques, ou si c'est la même figure simple ;
- rappel = figures justes / figures notées ; précision = figures justes / sauts rendus ; F1 des deux ;
- un extrait noté « raté / pas un saut » sort des figures notées, et compte comme un saut en trop si la chaîne le rend.

À côté, sans entrer dans le F1 : top 3, sauts retrouvés, justesse par étage, sous-ensembles « avec salto » et « avec vrille »,
effectifs. Ce module ne lit ni n'écrit aucun fichier de données : jeux.py les range, juge.py lance l'expérience.
"""

from __future__ import annotations

import math
import random
import statistics
from collections import Counter

REGLE = "figures-1"  # à changer dès que le compte change : deux scores de règles différentes ne se comparent pas
TOLERANCE_S = 0.3
TIRAGES = 2000
GAIN_MIN = 2.0  # points de F1
PART_POSITIVE_MIN = 0.95  # part des rééchantillonnages où le gain est positif
RECUL_POINTS_MAX = 1.0  # top 3 et sauts retrouvés
TEMPS_MAX = 1.0  # médiane du temps de calcul natif / durée de la vidéo
ACCELERE_MIN = 20.0  # % ; expérience de vitesse, sur chacune de ses deux mesures
PERTE_VITESSE_MAX = 0.5  # points de F1, contre le meilleur atteint
BORNE_VITESSE = -2.0  # points : borne basse (2,5 %) du gain rééchantillonné d'une expérience de vitesse
GARDE_FOU_RECUL_MAX = 0.05
GARDE_FOU = ("suivi", "vols")  # les composantes de l'ancien banc, partie club, qui ne doivent pas reculer
# Les figures avec salto et avec vrille bien nommées : un essai n'en perd pas, même si son F1 monte (#73).
ROTATIONS = {"salto_ok": ("saltos", "salto_n"), "vrille_ok": ("vrilles", "vrille_n")}
EPS = 1e-9

POSITIONS = ("tuck", "pike", "straight")
SENS = ("front", "back")


# --- la figure ------------------------------------------------------------------------------------------------------------


def _vide(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def _nombre(v, quoi: str) -> float:
    if isinstance(v, bool):
        raise ValueError(f"{quoi} illisible")
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{quoi} illisible") from None
    if not math.isfinite(x) or x < 0:
        raise ValueError(f"{quoi} hors limites")
    return x


def figure(brut: dict) -> dict | None:
    """La figure d'une note ou d'une proposition ({somersaults, direction, halfTwists, position, figure_simple}), normalisée :
    {quarts, sens, demi, position, simple}, ou None si elle est incomplète. Mêmes règles que la page de notation du site : la
    figure simple (assis, ventre, dos, écart…) ne sert de nom que quand les champs ne la disent pas (position vide)."""
    simple = None if _vide(brut.get("figure_simple")) else str(brut["figure_simple"]).strip()
    position = None if _vide(brut.get("position")) else str(brut["position"]).strip()
    sens = None if _vide(brut.get("direction")) else str(brut["direction"]).strip()
    if position is not None and position not in POSITIONS:
        raise ValueError("position inconnue")
    if sens is not None and sens not in SENS:
        raise ValueError("sens inconnu")
    quarts = demi = None
    if not _vide(brut.get("somersaults")):
        q = _nombre(brut["somersaults"], "saltos") * 4
        quarts = round(q)
        if abs(q - quarts) > 0.01:
            raise ValueError("saltos : des quarts attendus")
    if not _vide(brut.get("halfTwists")):
        d = _nombre(brut["halfTwists"], "demi-vrilles")
        demi = round(d)
        if abs(d - demi) > 0.01:
            raise ValueError("demi-vrilles : un entier attendu")
    if quarts == 0:
        sens = None  # sans salto, pas de sens
    if position is not None:
        simple = None
    if simple is None and (quarts is None or demi is None or position is None or (quarts > 0 and sens is None)):
        return None
    return {"quarts": quarts, "sens": sens, "demi": demi, "position": position, "simple": simple}


def cle(f: dict) -> str:
    if f["simple"]:
        return f"simple:{f['simple']}"
    return f"{f['quarts']}|{f['sens'] or '-'}|{f['demi']}|{f['position']}"


def etiquette(notes: list[dict]) -> dict:
    """Ce que disent les notes d'un même saut, toutes personnes confondues : {"etat": "figure", "figure": …}, {"etat": "rate"}
    ou {"etat": "neutre"}. L'avis le plus donné l'emporte ; à égalité, ou sans figure complète, le saut est neutre : ni figure
    à trouver, ni saut en trop (un arbitrage le tranchera). Une note « pas sûr » compte si ses champs sont remplis."""
    voix: Counter = Counter()
    figures: dict[str, dict] = {}
    for n in notes:
        if n.get("rate"):
            voix["rate"] += 1
            continue
        f = figure(n)
        if f is None:
            continue
        voix[cle(f)] += 1
        figures[cle(f)] = f
    tete = voix.most_common(2)
    if not tete or (len(tete) == 2 and tete[0][1] == tete[1][1]):
        return {"etat": "neutre"}
    return {"etat": "rate"} if tete[0][0] == "rate" else {"etat": "figure", "figure": figures[tete[0][0]]}


# --- l'appariement et le compte -------------------------------------------------------------------------------------------


def apparier(a: list[float], b: list[float], tolerance: float = TOLERANCE_S) -> list[tuple[int, int]]:
    """Les paires (indice de a, indice de b) un pour un à `tolerance` s au plus : le plus de paires possible, puis l'écart total
    le plus petit. Sur une ligne de temps, un tel appariement existe toujours sans croisement : programmation dynamique."""
    ia, ib = sorted(range(len(a)), key=lambda i: a[i]), sorted(range(len(b)), key=lambda j: b[j])
    n, m = len(ia), len(ib)
    t = [[(0, 0.0)] * (m + 1) for _ in range(n + 1)]  # (-paires, écart total) : le plus petit est le meilleur
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            t[i][j] = min(t[i - 1][j], t[i][j - 1])
            d = abs(a[ia[i - 1]] - b[ib[j - 1]])
            if d <= tolerance + EPS:
                p = t[i - 1][j - 1]
                t[i][j] = min(t[i][j], (p[0] - 1, p[1] + d))
    paires, i, j = [], n, m
    while i and j:
        if t[i][j] == t[i - 1][j]:
            i -= 1
        elif t[i][j] == t[i][j - 1]:
            j -= 1
        else:
            i, j = i - 1, j - 1
            paires.append((ia[i], ib[j]))
    return paires[::-1]


COMPTES = (
    "notees", "retrouves", "justes", "top3", "rendus", "rates", "rates_rendus", "neutres", "sans_note",
    "saltos_n", "saltos_ok", "sens_n", "sens_ok", "vrilles_n", "vrilles_ok", "position_n", "position_ok",
    "salto_n", "salto_ok", "vrille_n", "vrille_ok",
)  # fmt: skip


def compter(etiquettes: list[dict], sauts: list[dict]) -> dict:
    """Les comptes d'une vidéo. `etiquettes` : {"apexS", "etat", "figure"?} ; `sauts` : ce que la chaîne rend, {"apexS",
    "propositions": [figure brute, la plus probable d'abord]}. Un saut rendu sans figure nommée est un saut rendu, jamais juste.
    Un saut rendu sur un extrait neutre ne compte nulle part."""
    c = dict.fromkeys(COMPTES, 0)
    figures = [e for e in etiquettes if e["etat"] == "figure"]
    c["notees"], c["rates"] = len(figures), sum(1 for e in etiquettes if e["etat"] == "rate")
    c["neutres"] = len(etiquettes) - c["notees"] - c["rates"]
    for e in figures:
        c["salto_n"] += (e["figure"]["quarts"] or 0) >= 3
        c["vrille_n"] += (e["figure"]["demi"] or 0) > 0
    paires = apparier([e["apexS"] for e in etiquettes], [s["apexS"] for s in sauts])
    c["rendus"], c["sans_note"] = len(sauts), len(sauts) - len(paires)
    for i, j in paires:
        e = etiquettes[i]
        if e["etat"] == "neutre":
            c["rendus"] -= 1
            continue
        if e["etat"] == "rate":
            c["rates_rendus"] += 1
            continue
        c["retrouves"] += 1
        voulue = e["figure"]
        noms = [figure(p) for p in (sauts[j].get("propositions") or [])[:3]]
        premiere = noms[0] if noms else None
        juste = premiere is not None and cle(premiere) == cle(voulue)
        c["justes"] += juste
        c["top3"] += any(f is not None and cle(f) == cle(voulue) for f in noms)
        c["salto_ok"] += juste and (voulue["quarts"] or 0) >= 3
        c["vrille_ok"] += juste and (voulue["demi"] or 0) > 0
        # Par étage, sur les sauts retrouvés dont la note dit cet étage (un assis n'a pas de position, un groupé pas de sens).
        for etage, champ in (("saltos", "quarts"), ("sens", "sens"), ("vrilles", "demi"), ("position", "position")):
            if voulue[champ] is not None:
                c[f"{etage}_n"] += 1
                c[f"{etage}_ok"] += premiere is not None and premiere[champ] == voulue[champ]
    return c


def somme(comptes: list[dict]) -> dict:
    return {k: sum(c[k] for c in comptes) for k in COMPTES}


def part(a: float, b: float) -> float | None:
    return a / b if b else None


def f1(c: dict) -> float:
    """F1 = 2 × justes / (rendus + notées) : la moyenne harmonique de la précision et du rappel."""
    return 2 * c["justes"] / (c["rendus"] + c["notees"]) if c["rendus"] + c["notees"] else 0.0


def mesurer(par_video: dict[str, dict]) -> dict:
    """Les mesures d'un jeu à partir des comptes par vidéo : F1 (score sur 100), composantes affichées et effectifs."""
    c = somme(list(par_video.values()))
    arrondi = lambda x: None if x is None else round(x, 4)  # noqa: E731
    composantes = {
        "rappel": part(c["justes"], c["notees"]),
        "precision": part(c["justes"], c["rendus"]),
        "top3": part(c["top3"], c["notees"]),
        "sauts": part(c["retrouves"], c["notees"]),
        **{e: part(c[f"{e}_ok"], c[f"{e}_n"]) for e in ("saltos", "sens", "vrilles", "position")},
        "avec_salto": part(c["salto_ok"], c["salto_n"]),
        "avec_vrille": part(c["vrille_ok"], c["vrille_n"]),
    }
    return {
        "score": round(100 * f1(c), 1),
        "f1": f1(c),
        "composantes": {k: arrondi(v) for k, v in composantes.items() if v is not None},
        "effectifs": c,
    }


# --- le rééchantillonnage ---------------------------------------------------------------------------------------------------


def _bornes(valeurs: list[float]) -> list[float]:
    v = sorted(valeurs)
    return [round(v[int(0.025 * (len(v) - 1))], 1), round(v[math.ceil(0.975 * (len(v) - 1))], 1)]


def reechantillonner(nouveau: dict[str, dict], contre: dict[str, dict] | None = None, tirages: int = TIRAGES, graine: str = REGLE) -> dict:
    """Tirages avec remise de vidéos entières, les mêmes pour les deux mesures : l'intervalle à 95 % du F1 et, avec `contre`,
    celui du gain (en points) et la part des tirages où il est positif. Même entrée, même résultat."""
    videos = sorted(nouveau)
    if contre is not None and sorted(contre) != videos:
        raise ValueError("les deux mesures ne portent pas sur les mêmes vidéos")
    if not videos:
        raise ValueError("aucune vidéo jugée")
    alea = random.Random(graine)
    # Le F1 ne demande que deux sommes : justes, et rendus + notées.
    paire = lambda c: (c["justes"], c["rendus"] + c["notees"])  # noqa: E731
    n = [paire(nouveau[v]) for v in videos]
    a = [paire(contre[v]) for v in videos] if contre is not None else None
    points = lambda t, tirage: 200 * sum(t[i][0] for i in tirage) / (sum(t[i][1] for i in tirage) or 1)  # noqa: E731
    scores, gains = [], []
    for _ in range(tirages):
        tirage = alea.choices(range(len(videos)), k=len(videos))
        s = points(n, tirage)
        scores.append(s)
        if a is not None:
            gains.append(s - points(a, tirage))
    sortie = {"tirages": tirages, "f1": _bornes(scores)}
    if a is not None:
        sortie.update(gain=_bornes(gains), part_positive=sum(g > EPS for g in gains) / tirages)
    return sortie


# --- la règle de retenue ----------------------------------------------------------------------------------------------------


def _temps(nouveau: dict) -> tuple[float | None, str]:
    r = nouveau.get("rapport_temps")
    if not r:
        return None, "temps natif non mesuré"
    return r["mediane"], f"temps de calcul médian {r['mediane']:g} fois la durée de la vidéo"


def _garde_fou(nouveau: dict, contre: dict) -> str | None:
    """Une expérience « amont » ne dégrade ni le suivi ni les vols de la partie club de l'ancien banc. Sans mesure d'un des deux
    côtés, elle n'est pas retenue : rien ne prouve qu'elle ne recule pas."""
    apres, avant = nouveau.get("garde_fou"), contre.get("garde_fou") or nouveau.get("garde_fou_reference")
    if not apres or not avant:
        return "garde-fou du club (suivi, vols) non mesuré"
    reculs = [k for k in GARDE_FOU if apres.get(k) is None or avant.get(k) is None or avant[k] - apres[k] > GARDE_FOU_RECUL_MAX + EPS]
    return f"garde-fou du club : recul de {', '.join(reculs)}" if reculs else None


def planchers_rotations(contre: dict, plus_hauts: dict | None = None) -> dict[str, int]:
    """Ce qu'un essai doit au moins atteindre en figures avec salto et avec vrille bien nommées : le plus haut des retenus du même
    jeu (`plus_hauts`), dernier retenu compris."""
    return {k: max(contre["effectifs"][k], (plus_hauts or {}).get(k, 0)) for k in ROTATIONS}


def decider(
    nouveau: dict, contre: dict | None, but: str = "justesse", meilleur: float | None = None, plus_hauts: dict | None = None
) -> dict:
    """Retenue ou non, contre le score.json du dernier retenu. `contre` à None : la mesure de départ, retenue d'office (factory.py
    n'y fait passer que le départ). `meilleur` : le plus haut F1 (0 à 1) atteint par un retenu, pour que les pertes des
    expériences de vitesse ne se cumulent pas ; `plus_hauts` : de même, le plus haut nombre de figures avec salto et avec vrille
    bien nommées par un retenu sur ce jeu ({"salto_ok", "vrille_ok"}, #73)."""
    if contre is None:
        return {"retenue": True, "ecart": None, "raison": "mesure de départ"}
    if (contre.get("jeu"), contre.get("regle")) != (nouveau.get("jeu"), nouveau.get("regle")):
        return {"retenue": False, "ecart": None, "raison": "jugée sur un autre jeu que le dernier retenu : pas comparable"}
    gain = 100 * (nouveau["f1"] - contre["f1"])
    tirages = reechantillonner(nouveau["par_video"], contre["par_video"], graine=str(nouveau.get("jeu")))
    d = {"ecart": round(gain, 1), "gain_ic95": tirages["gain"], "part_positive": round(tirages["part_positive"], 3)}
    mediane, temps = _temps(nouveau)
    amont = nouveau.get("etage") == "amont"
    refus = []
    if amont and (g := _garde_fou(nouveau, contre)):
        refus.append(g)
    for k, nom in (("top3", "top 3"), ("sauts", "sauts retrouvés")):
        n, a = (part(x["effectifs"][{"top3": "top3", "sauts": "retrouves"}[k]], x["effectifs"]["notees"]) or 0 for x in (nouveau, contre))
        if 100 * (a - n) > RECUL_POINTS_MAX + EPS:
            refus.append(f"{nom} : {100 * (n - a):+.1f} points, {RECUL_POINTS_MAX:g} de perte au plus")
    for k, plancher in planchers_rotations(contre, plus_hauts).items():
        nom, n = ROTATIONS[k]
        if nouveau["effectifs"][k] < plancher:
            refus.append(f"{nom} : {nouveau['effectifs'][k]} sur {nouveau['effectifs'][n]}, {plancher} au moins")
    if but == "vitesse":
        perte = 100 * (max(contre["f1"], meilleur or 0) - nouveau["f1"])
        if perte > PERTE_VITESSE_MAX + EPS:
            refus.append(f"perte de {perte:.1f} point(s) de F1 sur le meilleur atteint, {PERTE_VITESSE_MAX:g} au plus")
        if tirages["gain"][0] <= BORNE_VITESSE:
            refus.append(f"borne basse du gain à {tirages['gain'][0]:+.1f}, plus de {BORNE_VITESSE:g} demandé")
        refus += _accelere(nouveau, contre)
    else:
        if gain < GAIN_MIN - EPS:
            refus.append(f"gain {gain:+.1f} point(s) de F1, il en faut {GAIN_MIN:g}")
        if tirages["part_positive"] < PART_POSITIVE_MIN - EPS:
            refus.append(f"gain positif dans {100 * tirages['part_positive']:.1f} % des tirages, il en faut {100 * PART_POSITIVE_MIN:g} %")
        if mediane is None and amont:
            refus.append(temps)
        elif mediane is not None and mediane > TEMPS_MAX + EPS:
            refus.append(f"{temps}, {TEMPS_MAX:g} au plus")
        elif (nouveau.get("rapport_nommage") or 0) > TEMPS_MAX + EPS:  # poses sans temps natif : le nommage seul doit déjà tenir
            refus.append(f"le nommage seul prend {nouveau['rapport_nommage']:g} fois la durée des vidéos, {TEMPS_MAX:g} au plus")
    if refus:
        return {"retenue": False, **d, "raison": " ; ".join(refus)}
    return {"retenue": True, **d, "raison": f"gain {gain:+.1f} point(s) de F1, positif dans {100 * tirages['part_positive']:.1f} % des tirages, {temps}"}


def _accelere(nouveau: dict, contre: dict) -> list[str]:
    """Une expérience de vitesse est mesurée deux fois (le poste varie de 15 %) : chaque mesure doit gagner 20 %. Tant que le
    dernier retenu n'a pas de temps natif (poses venues du navigateur), il n'y a rien à battre : chaque mesure doit alors tenir
    la cible, la durée de la vidéo."""
    mesures = nouveau.get("rapports_temps") or []
    if len(mesures) < 2:
        return ["deux mesures du temps natif demandées"]
    reference = next(iter(contre.get("rapports_temps") or []), None)
    if reference is None:
        # Une vidéo que la chaîne n'analyse pas ne tient pas le temps.
        pire = max(statistics.median(math.inf if x is None else x for x in m.values()) for m in mesures)
        return [f"temps médian {pire:.2f} fois la durée de la vidéo, {TEMPS_MAX:g} au plus (dernier retenu sans temps natif)"] if pire > TEMPS_MAX + EPS else []
    gains = []
    for m in mesures:
        # Les mêmes vidéos des deux côtés : échouer sur les plus lentes n'accélère rien.
        communes = [v for v, x in m.items() if x is not None and reference.get(v) is not None]
        if not communes:
            return ["aucune vidéo chronométrée des deux côtés"]
        gains.append(100 * (1 - statistics.median(m[v] for v in communes) / statistics.median(reference[v] for v in communes)))
    return [] if min(gains) >= ACCELERE_MIN - EPS else [f"accélère de {min(gains):.0f} % à la moins bonne des deux mesures, {ACCELERE_MIN:g} % demandés"]
