"""Banc d'essai : un seul score (sur 100) d'un moteur de l'appli, sur un jeu de vidéos figé, et ses composantes.

Le jeu (fichier JSON hors du dépôt : les ids et les chemins des bases sont des données internes) liste, par partie (base du
club, base Trampoline-AQA…), la base, le dossier de la référence RTMPose-x déjà calculée (`make reference`), les ids à juger,
et ceux qui servent à régler le moteur (jamais jugés : le banc refuse un id dans les deux listes).

  python banc.py --jeu <jeu.json> --sortie <dossier> --moteur rtmpose-humanart [--relecture on|off]   analyse (make base-eval) puis score
  python banc.py --jeu <jeu.json> --sortie <dossier>                                          score des analyses déjà dans <sortie>
  python banc.py ... --contre <autre dossier>/score.json                                      et l'écart avec un score précédent

Écrit dans <sortie> : <partie>/ (les .pose.json de l'appli, temps.csv), score.json et score.md. Rien ne sort de la machine.

La note ignore la durée du traitement ; le banc la mesure à part (#25) : secondes de calcul par seconde de vidéo, étape par
étape et par vidéo, le mode de l'expérience (« tel » : tout le calcul sur le téléphone ; « serveur ») et, en mode « tel » quand
le facteur serveur → téléphone du moteur est connu, l'attente estimée sur téléphone.

Les composantes (chacune de 0 à 1, plus haut = mieux) et leurs poids sont décrits dans tools/reference/README.md (« Banc d'essai »).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

from analyse import bilan_vols, point_mediapipe_place
from compteur import compter_figures

# reference.py (deduire, lire_cache, lire_manifeste) lit les vidéos avec OpenCV : importé à l'usage, pour que les tests du banc
# tournent avec numpy seul, comme en intégration continue.

RACINE = Path(__file__).resolve().parents[2]

# Poids des composantes dans le score (voir le README : pourquoi ceux-là). Une composante sans mesure sur le jeu (pas de vidéo
# étiquetée, pas de vol tournant) est retirée et les autres gardent leurs proportions.
POIDS = {
    "suivi": 0.20,
    "pas_autre": 0.10,
    "vols": 0.25,
    "tours": 0.15,
    "figures": 0.15,
    "temps_vol": 0.15,
}
NOMS = {
    "suivi": "sauteur suivi (part des instants où la référence le voit)",
    "pas_autre": "pas d'autre personne suivie (1 - part des instants)",
    "vols": "vols trouvés contre la référence (F1)",
    "tours": "vols tournants avec le bon nombre de tours (± 0,25)",
    "figures": "nombre de figures contre nb_actions (1 - écart relatif)",
    "temps_vol": "temps de vol contre temps_vol (1 - écart relatif)",
}
# Les étapes du temps de calcul (temps.csv de make base-eval, #25), en secondes de calcul par seconde de vidéo. « autre » : ce
# qui reste de l'analyse (page, fichier, choix du sauteur, sauts, export). « detection » est vide pour un moteur dont le détecteur
# tourne dans le modèle de pose (mediapipe) : son temps est dans « pose ». Des analyses d'avant #25 n'ont que conversion et analyse.
ETAPES = ("conversion", "modele", "lecture", "detection", "pose", "relecture", "autre")
NOMS_ETAPES = {
    "conversion": "conversion H.264 (ffmpeg, hors appli)",
    "modele": "chargement du modèle",
    "lecture": "lecture des images (décodage)",
    "detection": "détection des personnes",
    "pose": "pose",
    "relecture": "relecture des vols",
    "autre": "reste de l'analyse",
    "analyse": "analyse dans l'appli (sans la conversion)",
}
SOUS_ETAPES = ("modele", "lecture", "detection", "pose", "relecture")
# Le mode d'une expérience (#25) : « tel », tout le calcul sur le téléphone (toutes les expériences jusqu'ici) ; « serveur », la
# vidéo ou les points de pose partent sur un serveur.
MODES = ("tel", "serveur")
# Facteur serveur → téléphone, par moteur : durée de l'analyse sur un iPhone / durée sur le serveur du banc, pour les mêmes vidéos
# (docs/attente-telephone.md). Vide tant que la mesure sur iPhone n'est pas faite : pas d'estimation (--facteur-tel la force).
FACTEUR_TEL: dict[str, float] = {}
# L'attente sur téléphone est donnée pour une vidéo de cette durée (s).
VIDEO_TYPE_S = 60.0
# Cadence de la référence (make reference RATE=) quand la partie du jeu ne la donne pas (« cadence ») : celle de make reference.
CADENCE_REFERENCE = 10.0
# Écart de temps toléré (s) entre un instant de la référence et l'image de l'appli qui lui répond : une demi-image de la première
# lecture du moteur qui choisit le sauteur sur le clip (10 i/s au plus : 0,12 s entre deux images à 25 i/s, 0,13 s à 15 i/s).
# Pas plus : une image où les hanches sont vues ne répond pas pour un instant voisin où le sauteur est perdu.
TOLERANCE_S = 0.075


def lire_jeu(chemin: Path) -> dict:
    """Le jeu figé, vérifié : chaque partie a une base, une référence et des ids, aucun id à la fois jugé et de réglage."""
    jeu = json.loads(chemin.read_text(encoding="utf-8"))
    noms = set()
    for partie in jeu.get("parties") or []:
        for cle in ("nom", "base", "reference", "ids"):
            if not partie.get(cle):
                sys.exit(f"jeu : la partie {partie.get('nom', '?')} n'a pas de « {cle} »")
        if partie["nom"] in noms:
            sys.exit(f"jeu : deux parties s'appellent {partie['nom']}")
        noms.add(partie["nom"])
        communs = sorted(set(partie["ids"]) & set(partie.get("reglage") or []))
        if communs:
            sys.exit(f"jeu : {', '.join(communs)} à la fois jugés et de réglage ({partie['nom']})")
        verifier_sauteurs(partie)
    if not noms:
        sys.exit("jeu : aucune partie")
    # Les chemins du jeu sont pris depuis le dossier du jeu : base-eval tourne depuis la racine du dépôt, le banc d'ailleurs.
    for partie in jeu["parties"]:
        for cle in ("base", "reference", "reference_reglage"):
            if partie.get(cle):
                partie[cle] = str((chemin.parent / partie[cle]).resolve())
    return jeu


def garder_parties(parties: list[dict], noms: str) -> list[dict]:
    voulues = [n.strip() for n in noms.split(",") if n.strip()]
    inconnues = [n for n in voulues if n not in {p["nom"] for p in parties}]
    if inconnues or not voulues:
        sys.exit(f"jeu : partie(s) inconnue(s) : {', '.join(inconnues) or noms}")
    return [p for p in parties if p["nom"] in voulues]


def fichier_reference(partie: dict, i: str) -> Path:
    """Le `<id>.reference.json` d'une vidéo du jeu : `reference_reglage` (facultatif) pour une vidéo de réglage dont la
    référence a été calculée à part, `reference` sinon. Le banc ne juge que les vidéos jugées : il ne lit que `reference`."""
    reglage = partie.get("reference_reglage") if i in (partie.get("reglage") or []) else None
    return Path(reglage or partie["reference"]) / f"{i}.reference.json"


def verifier_sauteurs(partie: dict) -> None:
    """« sauteurs » (facultatif) : la correction à la main du sauteur de la référence, vérifiée sur planche (planche.py), par
    id de la partie (jugé ou de réglage) : {"exclure": [{"t", "x", "y", "de"?, "a"?}], "sauteur": [{"t", "x", "y", "de"?, "a"?}]},
    l'une ou l'autre clé ou les deux (voir reference.deduire), ou {"inutilisable": "<raison>"} quand la référence ne voit pas
    le sauteur (seules les étiquettes sont alors jugées : `juger_video`), et une « note » libre. Elle remplace le choix
    automatique, qui suit parfois un juge, un pareur ou un spectateur (README, « Banc d'essai »)."""
    sauteurs = partie.get("sauteurs") or {}
    if not isinstance(sauteurs, dict):
        sys.exit(f"jeu : « sauteurs » de {partie['nom']} n'est pas un objet id -> correction")
    connus = set(partie["ids"]) | set(partie.get("reglage") or [])
    for i, correction in sauteurs.items():
        if i not in connus:
            sys.exit(f"jeu : sauteur corrigé pour {i}, ni jugé ni de réglage ({partie['nom']})")
        if not isinstance(correction, dict) or not set(correction) <= {"exclure", "sauteur", "inutilisable", "note"}:
            sys.exit(f"jeu : la correction de {i} n'a que « exclure », « sauteur », « inutilisable » et « note » ({partie['nom']})")
        if correction.get("inutilisable"):
            if not isinstance(correction["inutilisable"], str) or correction.get("exclure") or correction.get("sauteur"):
                sys.exit(f"jeu : « inutilisable » de {i} : une raison (texte), sans « exclure » ni « sauteur » ({partie['nom']})")
            continue
        if not (correction.get("exclure") or correction.get("sauteur")):
            sys.exit(f"jeu : la correction de {i} doit avoir « exclure », « sauteur » ou « inutilisable » ({partie['nom']})")
        for cle, champs in (("exclure", ("t", "x", "y")), ("sauteur", ("t", "x", "y"))):
            points = correction.get(cle) or []
            if not isinstance(points, list):
                sys.exit(f"jeu : « {cle} » de {i} n'est pas une liste ({partie['nom']})")
            for point in points:
                facultatifs = ("de", "a")
                if (
                    not isinstance(point, dict)
                    or any(nombre(point.get(c)) is None for c in champs)
                    or any(c in point and nombre(point[c]) is None for c in facultatifs)
                    or not set(point) <= set(champs) | set(facultatifs)
                ):
                    sys.exit(f"jeu : « {cle} » de {i} : {point} n'est pas {{{', '.join(champs + facultatifs)}}} ({partie['nom']})")
                if nombre(point.get("de", 0)) > nombre(point.get("a", math.inf)):
                    sys.exit(f"jeu : « {cle} » de {i} : {point} finit avant de commencer (de > a) ({partie['nom']})")


def nombre(texte) -> float | None:
    try:
        return float(str(texte).replace(",", "."))
    except (TypeError, ValueError):
        return None


def lire_appli(chemin: Path) -> list[dict] | None:
    """Une analyse de l'appli (<id>.pose.json), un élément par athlète suivi (le fichier lui-même, puis `athletes`) : images
    (instant, vue ou non, hanches), vols complets, pas d'échantillonnage."""
    if not chemin.exists():
        return None
    serie = json.loads(chemin.read_text(encoding="utf-8"))
    return [lire_serie(s) for s in [serie, *(serie.get("athletes") or [])]]


def lire_serie(serie: dict) -> dict:
    images = []
    for f in serie["frames"]:
        hanches = None
        if f.get("detected") and f.get("joints"):
            pts = np.array(f["joints"], float)
            if all(point_mediapipe_place(pts[h]) for h in (23, 24)):
                hanches = pts[[23, 24], :2].mean(axis=0)
        images.append((f["t"], bool(f.get("detected")), hanches))
    vols = [
        {
            "debut_s": s["takeoffTimeS"],
            "fin_s": s["landingTimeS"],
            "duree_s": s.get("flightTimeS") or s["landingTimeS"] - s["takeoffTimeS"],
            "tours": s.get("turns") or 0.0,
        }
        for s in serie.get("jumps") or []
        if s.get("complete") and s.get("takeoffTimeS") is not None and s.get("landingTimeS") is not None
    ]
    fps = (serie.get("source") or {}).get("fps") or 10.0
    return {"images": images, "vols": vols, "pas_s": 1.0 / fps, "fin_s": max((t for t, _, _ in images), default=0.0)}


def suivi(ref: dict, choix: dict, appli: dict) -> dict:
    """Aux instants où la référence voit le sauteur (jusqu'à la fin de l'analyse de l'appli) : part où l'appli a les hanches dans
    la boîte du sauteur de la référence (suivi), part où elle les a ailleurs (autre personne). L'image de l'appli la plus proche
    est prise, parmi celles qui ont des hanches, à une demi-image près, et au moins à `TOLERANCE_S` : hors des vols, la
    relecture des vols ne garde que les images de la première lecture (une toutes les 0,1 s environ). Une appli qui n'y voit
    personne compte comme ne voyant pas le sauteur."""
    t_appli = np.array([t for t, _, _ in appli["images"]])
    if not len(t_appli):
        return {"instants": 0, "suivi": 0.0, "autre": 0.0}
    t_hanches = np.array([t for t, _, h in appli["images"] if h is not None])
    hanches_de = [h for _, _, h in appli["images"] if h is not None]
    tolerance = max(appli["pas_s"] / 2, TOLERANCE_S) + 1e-3
    instants = meme = autre = 0
    for im, k in zip(ref["images"], choix["sauteur"]):
        if k is None or im["t"] > appli["fin_s"] + tolerance:
            continue
        if np.min(np.abs(t_appli - im["t"])) > tolerance:
            continue
        instants += 1
        if not len(t_hanches):
            continue
        i = int(np.argmin(np.abs(t_hanches - im["t"])))
        if abs(t_hanches[i] - im["t"]) > tolerance:
            continue
        hanches = hanches_de[i]
        x1, y1, x2, y2 = im["personnes"][k]["boite"]
        if x1 <= hanches[0] <= x2 and y1 <= hanches[1] <= y2:
            meme += 1
        else:
            autre += 1
    return {
        "instants": instants,
        "suivi": round(meme / instants, 3) if instants else 0.0,
        "autre": round(autre / instants, 3) if instants else 0.0,
    }


def juger_video(
    ligne_manifeste: dict,
    ref: dict,
    choix: dict,
    athletes: list[dict] | None,
    regle: str,
    max_s: float | None = None,
    sans_reference: bool = False,
) -> dict:
    """Les mesures d'une vidéo : suivi, vols et tours contre la référence (`ref`, et `choix`, son sauteur et ses vols :
    reference.deduire) ; figures et temps de vol contre les étiquettes du manifeste s'il y en a. Quand l'appli a gardé plusieurs
    athlètes, celui qui est le plus souvent le sauteur de la référence est jugé.

    Une vidéo que l'appli n'a pas analysée (échec, délai dépassé) compte comme tout manqué : sinon un moteur qui échoue sur les
    vidéos difficiles serait mieux noté qu'un moteur qui les analyse mal. Les étiquettes (nombre de figures, temps de vol) portent
    sur tout l'enchaînement : elles ne sont pas jugées quand l'analyse est coupée à `max_s` secondes.

    `sans_reference` : la référence ne voit pas le sauteur (vérifié sur planche, « inutilisable » dans le jeu) ; le suivi, les
    vols et les tours ne sont pas jugés (aucun instant, aucun vol de part et d'autre), seules les étiquettes le sont."""
    out: dict = {"id": ligne_manifeste["id"]}
    if athletes:
        appli = max(athletes, key=lambda a: suivi(ref, choix, a)["suivi"])
        out["statut"] = "ok"
        if len(athletes) > 1:
            out["athletes"] = len(athletes)
        fin = appli["fin_s"] + 0.05 if appli["fin_s"] > 0 else float("inf")
        out.update(suivi(ref, choix, appli))
    else:
        appli = {"vols": []}
        out["statut"] = "pas d'analyse de l'appli"
        fin = max_s if max_s else float("inf")
        vus = sum(1 for im, k in zip(ref["images"], choix["sauteur"]) if k is not None and im["t"] <= fin)
        out.update(instants=vus, suivi=0.0, autre=0.0)
    vols_ref = [v for v in choix["vols"] if v["fin_s"] <= fin]
    bilan = bilan_vols(vols_ref, appli["vols"])
    out.update(
        ref_vols=len(vols_ref),
        vols=len(appli["vols"]),
        vols_trouves=bilan["trouves"],
        vols_en_trop=bilan["en_trop"],
        ref_tournants=bilan["tournants"],
        tournants_trouves=bilan["tournants_trouves"],
    )
    if sans_reference:
        out.update(
            reference="inutilisable",
            instants=0,
            suivi=0.0,
            autre=0.0,
            ref_vols=0,
            vols_trouves=0,
            vols_en_trop=0,
            ref_tournants=0,
            tournants_trouves=0,
        )
    nb = nombre(ligne_manifeste.get("nb_actions"))
    tv = nombre(ligne_manifeste.get("temps_vol"))
    if (nb or tv) and max_s:
        out["etiquettes"] = f"non jugées : analyse coupée à {max_s:g} s"
    elif nb or tv:
        compte = compter_figures(appli["vols"], regle)
        if nb:
            out.update(nb_actions=int(nb), figures=compte["figures"], figures_note=round(max(0.0, 1 - abs(compte["figures"] - nb) / nb), 3))
        if tv:
            out.update(temps_vol=tv, temps_vol_appli=compte["temps_vol"], temps_vol_note=round(max(0.0, 1 - abs(compte["temps_vol"] - tv) / tv), 3))
    return out


def composantes(lignes: list[dict]) -> dict:
    """Les composantes sur un ensemble de vidéos jugées : moyennes par vidéo pour les parts, sommes pour les vols (F1, tours)."""
    # Les vidéos jugées, analysées ou non (une vidéo sans analyse compte comme tout manqué) ; pas celles sans référence.
    ok = [l for l in lignes if "instants" in l]
    c: dict = {}
    vus = [l for l in ok if l["instants"]]
    if vus:
        c["suivi"] = float(np.mean([l["suivi"] for l in vus]))
        c["pas_autre"] = 1 - float(np.mean([l["autre"] for l in vus]))
    ref = sum(l["ref_vols"] for l in ok)
    trouves = sum(l["vols_trouves"] for l in ok)
    proposes = trouves + sum(l["vols_en_trop"] for l in ok)
    if ref:
        rappel = trouves / ref
        precision = trouves / proposes if proposes else 0.0
        c["vols"] = 2 * rappel * precision / (rappel + precision) if rappel + precision else 0.0
    tournants = sum(l["ref_tournants"] for l in ok)
    if tournants:
        c["tours"] = sum(l["tournants_trouves"] for l in ok) / tournants
    f = [l["figures_note"] for l in ok if "figures_note" in l]
    if f:
        c["figures"] = float(np.mean(f))
    t = [l["temps_vol_note"] for l in ok if "temps_vol_note" in l]
    if t:
        c["temps_vol"] = float(np.mean(t))
    return {k: round(v, 3) for k, v in c.items()}


def score(c: dict) -> float:
    """Moyenne pondérée des composantes présentes, sur 100."""
    poids = {k: w for k, w in POIDS.items() if k in c}
    if not poids:
        return 0.0
    return round(100 * sum(c[k] * w for k, w in poids.items()) / sum(poids.values()), 1)


def lire_temps(dossier: Path) -> dict[str, dict]:
    """Par id, les secondes de la vidéo analysée et celles de chaque étape (temps.csv de make base-eval), clips réussis seulement.
    Une étape absente (analyse d'avant #25, ou détection d'un moteur qui n'en a pas à part) n'est pas dans le dictionnaire."""
    chemin = dossier / "temps.csv"
    if not chemin.exists():
        return {}
    temps = {}
    with open(chemin, encoding="utf-8-sig", newline="") as f:
        for l in csv.DictReader(f, delimiter=";"):
            video = nombre(l.get("video_s"))
            analyse = nombre(l.get("analyse_s"))
            if l.get("statut") != "ok" or not video or analyse is None:
                continue
            t = {"video_s": video, "analyse": analyse}
            for e in ("conversion", *SOUS_ETAPES):
                v = nombre(l.get(f"{e}_s"))
                if v is not None and l.get(f"{e}_s", "").strip() != "":
                    t[e] = v
            # Le reste de l'analyse, quand toutes les étapes de l'appli sont chronométrées (la détection peut manquer : mediapipe).
            if all(e in t for e in ("modele", "lecture", "pose", "relecture")):
                t["autre"] = max(0.0, analyse - sum(t.get(e, 0.0) for e in SOUS_ETAPES))
            temps[l.get("id") or ""] = t
    return temps


def temps_par_s(temps: list[dict]) -> dict | None:
    """Secondes de calcul par seconde de vidéo, par étape et pour l'analyse, sur un ensemble de vidéos : sommes de calcul sur
    somme de vidéo. Une étape n'est donnée que si toutes les vidéos l'ont (sinon le rapport mêlerait deux ensembles)."""
    if not temps:
        return None
    video = sum(t["video_s"] for t in temps)
    out = {"video_s": round(video, 1)}
    for e in (*ETAPES, "analyse"):
        if all(e in t for t in temps):
            out[e] = round(sum(t[e] for t in temps) / video, 2)
    return out


def attente_tel(temps: dict | None, mode: str, facteur: float | None) -> dict | None:
    """L'attente estimée sur téléphone, en mode « tel » : l'analyse du serveur (sans la conversion : Safari lit le HEVC de
    l'iPhone tel quel) × le facteur serveur → téléphone du moteur, par seconde de vidéo et pour une vidéo de VIDEO_TYPE_S.
    None sans facteur connu ou hors du mode « tel » (le mode « serveur » a ses propres éléments : docs/attente-telephone.md)."""
    if mode != "tel" or not facteur or not temps or temps.get("analyse") is None:
        return None
    par_s = temps["analyse"] * facteur
    return {"facteur": facteur, "par_s_video": round(par_s, 1), "video_type_s": VIDEO_TYPE_S, "attente_s": round(par_s * VIDEO_TYPE_S)}


def relit_les_vols(moteur: str | None, relecture: str | None) -> bool | None:
    """Si l'appli relit les vols : forcé par --relecture, sinon son défaut (rereadsFlights, src/analysis/flightReread.ts).

    Sans --moteur ni --relecture (analyses déjà faites, rejugées), on ne sait pas : None, et non False.
    """
    if relecture:
        return relecture == "on"
    if not moteur:
        return None
    return moteur == "rtmpose-humanart"


def analyser(partie: dict, dossier: Path, moteur: str, relecture: str | None, port: int, racine: Path = RACINE) -> None:
    """Lance make base-eval (scripts/base-eval.ts de `racine`, ce dépôt par défaut) sur les ids de la partie, résultats dans
    `dossier`."""
    npx = shutil.which("npx") or shutil.which("npx.cmd")
    if not npx:
        sys.exit("npx introuvable (Node.js)")
    commande = [npx, "vite-node", "scripts/base-eval.ts", "--base", partie["base"], "--ids", ",".join(partie["ids"])]
    commande += ["--engine", moteur, "--out", str(dossier), "--port", str(port)]
    if partie.get("max_s"):
        commande += ["--max", str(partie["max_s"])]
    if relecture:
        commande += ["--reread", relecture]
    # Les analyses d'un passage précédent dans le même dossier ne doivent pas être jugées à la place de celles-ci.
    for i in partie["ids"]:
        (dossier / f"{i}.pose.json").unlink(missing_ok=True)
    (dossier / "temps.csv").unlink(missing_ok=True)
    print(f"[banc] {partie['nom']} : analyse de {len(partie['ids'])} vidéo(s) par l'appli ({moteur})", flush=True)
    # Un clip en échec ne fait pas échouer le banc (il est compté sans analyse) ; une analyse qui n'a rien produit, si.
    fin = subprocess.run(commande, cwd=racine, check=False)
    if not (dossier / "temps.csv").exists():
        sys.exit(f"[banc] {partie['nom']} : make base-eval a échoué (code {fin.returncode}) sans rien analyser")


def verifier_corrections(jeu: dict) -> None:
    """Applique chaque correction du sauteur (« sauteurs ») à sa référence avant de lancer l'appli : un jeu dont un point ne
    tombe sur personne est refusé tout de suite, et non après des heures d'analyse (la factory prendrait l'échec pour celui de
    l'expérience)."""
    from reference import deduire, lire_cache

    for partie in jeu["parties"]:
        cadence = float(partie.get("cadence") or CADENCE_REFERENCE)
        for i, correction in (partie.get("sauteurs") or {}).items():
            if correction.get("inutilisable") or i not in partie["ids"]:
                continue
            ref = lire_cache(Path(partie["reference"]) / f"{i}.reference.json", cadence, None)
            if ref is None:
                continue
            try:
                deduire(ref, indication=correction)
            except ValueError as e:
                sys.exit(f"[banc] {partie['nom']} {i} : {e}")


def calcul_par_s(temps: list[dict]) -> float | None:
    """Secondes d'analyse dans l'appli par seconde de vidéo (sans la conversion), sur les vidéos réussies."""
    video = sum(t["video_s"] for t in temps)
    return round(sum(t["analyse"] for t in temps) / video, 1) if video else None


def rapport_temps(temps: list[dict]) -> dict | None:
    """Temps d'analyse / durée de la vidéo (#50) : la médiane et le pire des vidéos réussies. 1 = l'analyse dure autant que la
    vidéo. Mesuré sur le serveur du banc, pas sur iPhone. Le score n'en dépend pas ; la factory s'en sert pour sa règle."""
    rapports = [t["analyse"] / t["video_s"] for t in temps]
    if not rapports:
        return None
    return {"mediane": round(float(np.median(rapports)), 2), "pire": round(max(rapports), 2), "videos": len(rapports)}


def juger(jeu: dict, sortie: Path, regle: str) -> dict:
    from reference import deduire, lire_cache, lire_manifeste

    parties = []
    toutes: list[dict] = []
    tous_temps: list[dict] = []
    for partie in jeu["parties"]:
        dossier = sortie / partie["nom"]
        manifeste = {l["id"]: l for l in lire_manifeste(Path(partie["base"]), partie["ids"])}
        temps = lire_temps(dossier)
        lignes = []
        for i in partie["ids"]:
            cadence = float(partie.get("cadence") or CADENCE_REFERENCE)
            ref = lire_cache(Path(partie["reference"]) / f"{i}.reference.json", cadence, None)
            if ref is None:
                lignes.append({"id": i, "statut": f"pas de référence à {cadence:g} i/s (make reference RATE={cadence:g})"})
                continue
            appli = lire_appli(dossier / f"{i}.pose.json")
            indication = (partie.get("sauteurs") or {}).get(i)
            inutilisable = bool((indication or {}).get("inutilisable"))
            try:
                choix = {"sauteur": [None] * len(ref["images"]), "vols": []} if inutilisable else deduire(ref, indication=indication)
            except ValueError as e:
                sys.exit(f"[banc] {partie['nom']} {i} : {e}")
            ligne = juger_video(manifeste[i], ref, choix, appli, regle, partie.get("max_s"), inutilisable)
            if indication:
                ligne["sauteur"] = "corrigé"
            if i in temps:
                ligne["calcul_par_s"] = round(temps[i]["analyse"] / temps[i]["video_s"], 1)
                ligne["temps"] = temps_par_s([temps[i]])
            lignes.append(ligne)
        temps_partie = [temps[i] for i in partie["ids"] if i in temps]
        tous_temps += temps_partie
        c = composantes(lignes)
        parties.append(
            {
                "nom": partie["nom"],
                "videos": len(lignes),
                "analysees": sum(1 for l in lignes if l.get("statut") == "ok"),
                "sauteurs_corriges": sum(1 for l in lignes if l.get("sauteur") == "corrigé"),
                "composantes": c,
                "score": score(c),
                "calcul_par_s_video": calcul_par_s(temps_partie),
                "temps": temps_par_s(temps_partie),
                "lignes": lignes,
            }
        )
        toutes += lignes
    c = composantes(toutes)
    return {
        "jeu": jeu.get("nom", ""),
        "score": score(c),
        "composantes": c,
        "poids": {k: w for k, w in POIDS.items() if k in c},
        "videos": len(toutes),
        "analysees": sum(1 for l in toutes if l.get("statut") == "ok"),
        "calcul_par_s_video": calcul_par_s(tous_temps),
        "temps": temps_par_s(tous_temps),
        "rapport_temps": rapport_temps(tous_temps),
        "regle_figures": regle,
        "parties": parties,
    }


def duree(secondes: float) -> str:
    """« 45 s », « 1 min », « 61 min 46 s »."""
    secondes = int(round(secondes))
    if secondes < 60:
        return f"{secondes} s"
    m, s = divmod(secondes, 60)
    return f"{m} min {s} s" if s else f"{m} min"


def ligne_attente(resultat: dict, contre: dict | None) -> str:
    """Le mode et l'attente estimée sur téléphone (#25), ou pourquoi il n'y en a pas."""
    mode = resultat.get("mode") or "tel"
    a = resultat.get("attente_tel")
    if mode != "tel":
        texte = f"Mode « {mode} » : l'attente se compose de l'envoi, du calcul sur le serveur et du retour (docs/attente-telephone.md)."
    elif a:
        texte = (
            f"Mode « tel » : attente estimée sur téléphone **{duree(a['attente_s'])} pour {duree(a['video_type_s'])} de vidéo** "
            f"({a['par_s_video']} s par s de vidéo, facteur serveur → téléphone {a['facteur']:g})."
        )
    else:
        texte = "Mode « tel » : attente sur téléphone non estimée (facteur serveur → téléphone du moteur pas encore mesuré)."
    avant = (contre or {}).get("attente_tel")
    if a and avant:
        texte += f" Avant : {duree(avant['attente_s'])}."
    return texte


def ligne_rapport(resultat: dict, contre: dict | None) -> list[str]:
    r, avant = resultat.get("rapport_temps"), (contre or {}).get("rapport_temps")
    if not r:
        return []
    return [
        "",
        f"Temps d'analyse / durée de la vidéo : médiane **{r['mediane']:g}**, pire {r['pire']:g} ({r['videos']} vidéo(s))"
        + (f" ; avant : médiane {avant['mediane']:g}, pire {avant['pire']:g}" if avant else "")
        + ". Mesuré sur le serveur du banc, pas sur iPhone.",
    ]


def tableau_temps(resultat: dict) -> list[str]:
    """Secondes de calcul par seconde de vidéo, étape par étape : l'ensemble, chaque partie, chaque vidéo."""
    rangs = [("ensemble", resultat.get("temps"))]
    for p in resultat["parties"]:
        rangs.append((p["nom"], p.get("temps")))
        rangs += [(f"{p['nom']} {l['id']}", l.get("temps")) for l in p["lignes"]]
    etapes = [e for e in (*ETAPES, "analyse") if any(t and e in t for _, t in rangs)]
    if not etapes:
        return []
    texte = [
        "",
        "## Temps de calcul (s par seconde de vidéo, serveur du banc)",
        "",
        "| vidéos | s de vidéo | " + " | ".join(NOMS_ETAPES[e] for e in etapes) + " |",
        "|---|---|" + "---|" * len(etapes),
    ]
    for nom, t in rangs:
        if t:
            texte.append(f"| {nom} | {t['video_s']:g} | " + " | ".join("" if e not in t else f"{t[e]:g}" for e in etapes) + " |")
    return texte


def ecrire_md(resultat: dict, chemin: Path, contre: dict | None, titre: str) -> None:
    ecart = lambda a, b: "" if b is None else f" ({a - b:+.3f})"  # noqa: E731
    texte = [
        f"# Banc d'essai : {titre}",
        "",
        f"Jeu {resultat['jeu']} : {resultat['analysees']}/{resultat['videos']} vidéo(s) analysée(s)."
        + (f" Calcul : {resultat['calcul_par_s_video']} s par seconde de vidéo." if resultat["calcul_par_s_video"] else ""),
        "",
        ligne_attente(resultat, contre),
        *ligne_rapport(resultat, contre),
        "",
        f"**Score : {resultat['score']}/100**"
        + (f" (avant : {contre['score']}, écart {resultat['score'] - contre['score']:+.1f})" if contre else ""),
        "",
        "| composante | poids | ensemble | " + " | ".join(p["nom"] for p in resultat["parties"]) + " |",
        "|---|---|---|" + "---|" * len(resultat["parties"]),
    ]
    for k in POIDS:
        if k not in resultat["composantes"]:
            continue
        avant = (contre or {}).get("composantes", {}).get(k)
        texte.append(
            f"| {NOMS[k]} | {POIDS[k]:.2f} | {resultat['composantes'][k]:.3f}{ecart(resultat['composantes'][k], avant)} | "
            + " | ".join(f"{p['composantes'][k]:.3f}" if k in p["composantes"] else "" for p in resultat["parties"])
            + " |"
        )
    texte.append(
        "| score | | "
        + f"{resultat['score']} | "
        + " | ".join(str(p["score"]) for p in resultat["parties"])
        + " |"
    )
    texte += tableau_temps(resultat)
    for p in resultat["parties"]:
        cles = list(dict.fromkeys(k for l in p["lignes"] for k in l if k != "temps"))
        texte += ["", f"## {p['nom']}", "", "| " + " | ".join(cles) + " |", "|" + "---|" * len(cles)]
        texte += ["| " + " | ".join(str(l.get(k, "")) for k in cles) + " |" for l in p["lignes"]]
    chemin.write_text("\n".join(texte) + "\n", encoding="utf-8")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--jeu", type=Path, required=True, help="le jeu figé (JSON hors du dépôt)")
    p.add_argument("--sortie", type=Path, required=True, help="dossier des analyses de l'appli et du score")
    p.add_argument("--moteur", help="lance d'abord l'appli avec ce moteur (src/pose/engines.ts) ; sinon juge ce qui est déjà dans --sortie")
    p.add_argument(
        "--relecture",
        choices=("on", "off"),
        help="avec --moteur : force la relecture des vols (on) ou la coupe (off) ; sans : le défaut de l'appli (avec rtmpose-humanart seulement)",
    )
    p.add_argument("--contre", type=Path, help="score.json d'un passage précédent, pour l'écart")
    p.add_argument("--regle", default="rotation", choices=("rotation", "hauteur"), help="règle de la première figure (compteur.py)")
    p.add_argument("--mode", choices=MODES, default="tel", help="où tourne le calcul de l'expérience (#25) : tel (défaut) ou serveur")
    p.add_argument(
        "--facteur-tel",
        type=float,
        help="facteur serveur → téléphone pour l'attente estimée (défaut : FACTEUR_TEL du moteur, s'il est mesuré)",
    )
    p.add_argument("--parties", help="seulement ces parties du jeu, séparées par des virgules (la factory : club, son garde-fou)")
    p.add_argument("--port", type=int, default=5192)
    p.add_argument(
        "--racine",
        type=Path,
        default=RACINE,
        help="avec --moteur : le dépôt dont l'appli est analysée (la factory : le code de l'expérience, jugé par ce banc-ci)",
    )
    a = p.parse_args()
    jeu = lire_jeu(a.jeu)
    if a.parties:
        jeu["parties"] = garder_parties(jeu["parties"], a.parties)
    a.sortie = a.sortie.resolve()
    a.sortie.mkdir(parents=True, exist_ok=True)
    verifier_corrections(jeu)
    if a.moteur:
        for partie in jeu["parties"]:
            analyser(partie, a.sortie / partie["nom"], a.moteur, a.relecture, a.port, a.racine.resolve())
    resultat = juger(jeu, a.sortie, a.regle)
    resultat["moteur"] = a.moteur or ""
    resultat["relecture"] = relit_les_vols(a.moteur, a.relecture)
    resultat["mode"] = a.mode
    resultat["attente_tel"] = attente_tel(resultat["temps"], a.mode, a.facteur_tel or FACTEUR_TEL.get(a.moteur or ""))
    contre = None
    if a.contre and a.contre.exists():
        contre = json.loads(a.contre.read_text(encoding="utf-8"))
    elif a.contre:
        print(f"[banc] {a.contre} absent : pas d'écart", flush=True)
    (a.sortie / "score.json").write_text(json.dumps(resultat, ensure_ascii=False, indent=1), encoding="utf-8")
    titre = (a.moteur or a.sortie.name) + (" + relecture des vols" if resultat["relecture"] else "")
    ecrire_md(resultat, a.sortie / "score.md", contre, titre)
    print(f"[banc] score {resultat['score']}/100 {json.dumps(resultat['composantes'], ensure_ascii=False)}", flush=True)


if __name__ == "__main__":
    main()
