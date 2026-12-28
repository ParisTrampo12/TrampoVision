"""Nomme les sauts de vidéos déjà analysées : le point d'entrée que la factory appelle (contrat : README.md de ce dossier).

    python nommer.py --demande <demande.json> --sortie <predictions.json>

scripts/nommage-traits.ts relance l'appli sur les poses et rend ce qu'elle mesure de chaque saut, avec ce que dit l'enchaînement entier
du mode ultra (#54) ; classifieur.py apprend des notes de la demande à reconnaître un saut (E2, #53) et serie.py nomme la série entière, d'un
contact avec la toile au suivant (E3). Sans assez de notes, les règles complétées par l'enchaînement (#63) restent.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # avant numpy : le même calcul à chaque fois, et sans prendre tout le poste
import paquet  # noqa: E402
from serie import repondre  # noqa: E402

PROCESSUS = 6  # lectures en même temps, au plus


def parts(videos: list[dict], n: int) -> list[list[dict]]:
    """Les vidéos en `n` parts au plus, les plus gros fichiers de poses répartis d'abord : chaque part dure à peu près autant."""
    taille = lambda v: Path(v["poses"]).stat().st_size if Path(v["poses"]).exists() else 0  # noqa: E731
    lots: list[list[dict]] = [[] for _ in range(max(1, min(n, len(videos))))]
    poids = [0] * len(lots)
    for v in sorted(videos, key=lambda v: (-taille(v), v["videoId"])):
        k = poids.index(min(poids))
        lots[k].append(v)
        poids[k] += taille(v) + 1
    return lots


def deja_lus(poses: Path, marque: str) -> list[dict] | None:
    """Ce que la chaîne native a déjà mesuré des sauts et rangé à la fin de ses poses, si c'est avec le même code ; None sinon."""
    try:
        texte = poses.read_text(encoding="utf-8")
        debut = texte.rfind(',"nommage":{"empreinte":')
        if debut < 0:
            return None
        lus = json.loads("{" + texte[debut + 1 :])["nommage"]
        return lus["sauts"] if lus["empreinte"] == marque else None
    except (OSError, ValueError, KeyError):
        return None


def mesurer(demande: dict) -> dict[str, list[dict]]:
    """Ce que scripts/nommage-traits.ts rend de chaque vidéo, à nommer ou pour apprendre. Une vidéo ne dépend pas des autres : plusieurs
    processus les lisent en même temps, avec le même résultat."""
    marque, connus, videos = paquet.empreinte(), {}, []
    for v in [*demande["videos"], *(demande.get("apprentissage") or [])]:
        lus = deja_lus(Path(v["poses"]), marque)
        if lus is None:
            videos.append({"videoId": v["videoId"], "poses": v["poses"]})
        else:
            connus[v["videoId"]] = lus
    if not videos:
        return connus
    commande = paquet.script("traits", marque)
    with tempfile.TemporaryDirectory() as d:

        def lire(k: int, lot: list[dict]) -> dict:
            entree, sortie = Path(d) / f"part{k}.json", Path(d) / f"traits{k}.json"
            entree.write_text(json.dumps({"videos": lot}, ensure_ascii=False), encoding="utf-8")
            cmd = [*commande, "--demande", str(entree), "--sortie", str(sortie)]
            code = subprocess.run(cmd, cwd=paquet.RACINE, check=False).returncode
            if code:
                raise SystemExit(code)
            return json.loads(sortie.read_text(encoding="utf-8"))

        lots = parts(videos, min(PROCESSUS, max(1, (os.cpu_count() or 2) // 2)))
        with ThreadPoolExecutor(len(lots)) as pool:
            lus = [r for part in pool.map(lire, range(len(lots)), lots) for r in part.items()]
        return {**connus, **dict(lus)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--demande", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    demande = json.loads(a.demande.read_text(encoding="utf-8"))
    a.sortie.write_text(json.dumps(repondre(demande, mesurer(demande)), ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
