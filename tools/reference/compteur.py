"""Compteur de figures d'un enchaînement de compétition, à partir des vols trouvés (appli ou référence).

Un enchaînement commence par des sauts d'élan (sans figure, de plus en plus hauts), puis enchaîne ses figures (10 pour un
enchaînement complet) et finit par un arrêt. On compare, par vidéo, le nombre de vols comptés après la première figure à
`nb_actions` du manifeste, et la somme de leurs durées à `temps_vol` (temps de vol officiel).

Deux règles pour trouver la première figure, sans regarder l'étiquette :
- « rotation » : le premier vol qui tourne d'au moins `TOURS_FIGURE` tour (presque toutes les figures d'élite tournent) ;
- « hauteur » : le premier vol qui dure au moins `PART_HAUTEUR` du plus long (l'élan monte jusqu'à la hauteur de routine).
Les vols trop courts devant ceux de la routine (rebonds d'arrêt, saut amorti) ne comptent pas.

Usage : python compteur.py --base <base> --ids a128,a168 [--app <dossier des .pose.json>] [--ref <dossier des .vols.json>]
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from statistics import median

TOURS_FIGURE = 0.5
PART_HAUTEUR = 0.8
# Un vol de moins de cette part de la durée médiane de la routine est un rebond d'arrêt ou un saut amorti.
PART_COURT = 0.5


def compter_figures(vols: list[dict], regle: str = "rotation") -> dict:
    """Les figures d'une liste de vols {debut_s, fin_s, duree_s, tours} : nombre, temps de vol, vol de la première figure.

    `tours` peut manquer (None) : un tel vol ne marque pas la première figure pour la règle « rotation », mais compte ensuite."""
    vols = sorted((v for v in vols if v.get("duree_s")), key=lambda v: v["debut_s"])
    if not vols:
        return {"figures": 0, "temps_vol": 0.0, "premiere": None}
    if regle == "rotation":
        premiere = next((i for i, v in enumerate(vols) if abs(v.get("tours") or 0) >= TOURS_FIGURE), None)
    elif regle == "hauteur":
        plus_long = max(v["duree_s"] for v in vols)
        premiere = next(i for i, v in enumerate(vols) if v["duree_s"] >= PART_HAUTEUR * plus_long)
    else:
        raise ValueError(f"règle inconnue : {regle}")
    if premiere is None:
        return {"figures": 0, "temps_vol": 0.0, "premiere": None}
    routine = vols[premiere:]
    seuil = PART_COURT * median(v["duree_s"] for v in routine)
    routine = [v for v in routine if v["duree_s"] >= seuil]
    return {
        "figures": len(routine),
        "temps_vol": round(sum(v["duree_s"] for v in routine), 2),
        "premiere": round(vols[premiere]["debut_s"], 2),
    }


def vols_appli(chemin: Path) -> list[dict] | None:
    """Les vols complets d'une série de poses de l'appli (<id>.pose.json)."""
    if not chemin.exists():
        return None
    serie = json.loads(chemin.read_text(encoding="utf-8"))
    return [
        {"debut_s": s["takeoffTimeS"], "fin_s": s["landingTimeS"], "duree_s": s["flightTimeS"], "tours": s.get("turns")}
        for s in serie.get("jumps") or []
        if s.get("complete") and s.get("flightTimeS")
    ]


def vols_reference(chemin: Path) -> list[dict] | None:
    """Les vols du sauteur choisi par la référence (<id>.vols.json de reference.py)."""
    if not chemin.exists():
        return None
    return json.loads(chemin.read_text(encoding="utf-8"))["vols"]


def nombre(texte: str) -> float | None:
    try:
        return float(texte.replace(",", "."))
    except (AttributeError, ValueError):
        return None


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base", type=Path, required=True)
    p.add_argument("--ids", required=True)
    p.add_argument("--app", type=Path, help="dossier des <id>.pose.json de l'appli (make base-eval)")
    p.add_argument("--ref", type=Path, help="dossier des <id>.vols.json de la référence (reference.py)")
    p.add_argument("--out", type=Path, help="fichier CSV du détail (sinon : à l'écran seulement)")
    a = p.parse_args()
    ids = [i.strip() for i in a.ids.split(",")]
    with open(a.base / "manifeste.csv", encoding="utf-8-sig") as f:
        manifeste = {l["id"]: l for l in csv.DictReader(f, delimiter=";")}
    lignes = []
    for i in ids:
        m = manifeste.get(i, {})
        ligne = {"id": i, "nb_actions": m.get("nb_actions"), "temps_vol": m.get("temps_vol")}
        for nom, vols in (
            ("appli", vols_appli(a.app / f"{i}.pose.json") if a.app else None),
            ("ref", vols_reference(a.ref / f"{i}.vols.json") if a.ref else None),
        ):
            if vols is None:
                continue
            ligne[f"{nom}_vols"] = len(vols)
            for regle in ("rotation", "hauteur"):
                r = compter_figures(vols, regle)
                ligne[f"{nom}_{regle}_figures"] = r["figures"]
                ligne[f"{nom}_{regle}_temps_vol"] = r["temps_vol"]
        lignes.append(ligne)
        print(json.dumps(ligne, ensure_ascii=False), flush=True)
    # Bilan : figures exactes (à une près) et écart médian du temps de vol, par source et par règle.
    for nom in ("appli", "ref"):
        for regle in ("rotation", "hauteur"):
            cle = f"{nom}_{regle}"
            n = [l for l in lignes if f"{cle}_figures" in l and nombre(l["nb_actions"] or "") is not None]
            if not n:
                continue
            exactes = sum(1 for l in n if l[f"{cle}_figures"] == int(nombre(l["nb_actions"])))
            proches = sum(1 for l in n if abs(l[f"{cle}_figures"] - int(nombre(l["nb_actions"]))) <= 1)
            ecarts = [
                abs(l[f"{cle}_temps_vol"] - nombre(l["temps_vol"])) for l in n if nombre(l["temps_vol"] or "") is not None
            ]
            temps = f", écart médian du temps de vol {median(ecarts):.2f} s" if ecarts else ""
            print(f"{cle} : figures exactes {exactes}/{len(n)}, à une près {proches}/{len(n)}{temps}", flush=True)
    if a.out:
        colonnes = list(dict.fromkeys(k for l in lignes for k in l))
        with open(a.out, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=colonnes, delimiter=";")
            w.writeheader()
            w.writerows(lignes)


if __name__ == "__main__":
    main()
