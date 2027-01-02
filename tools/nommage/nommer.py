"""Nomme les sauts de vidéos déjà analysées : le point d'entrée que la factory appelle (contrat : README.md de ce dossier).

    python nommer.py --demande <demande.json> --sortie <predictions.json>

scripts/nommage-traits.ts relance l'appli sur les poses et rend ce qu'elle mesure de chaque saut ; classifieur.py apprend des
notes de la demande à reconnaître un saut (E2, #53) et serie.py nomme la série entière, d'un contact avec la toile au suivant (E3). Des sauts de
synthèse (synthese.py) complètent les notes. Sans assez de notes, les règles complétées par l'enchaînement entier du mode ultra (#63) restent :
lui n'est lu que dans ce cas, c'est la lecture la plus longue.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # avant numpy : le même calcul à chaque fois, et sans prendre tout le poste
import livraison  # noqa: E402
import paquet  # noqa: E402
import synthese  # noqa: E402
from classifieur import MINIMUM, paires  # noqa: E402
from serie import exemples, passages, repondre, retournes  # noqa: E402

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
        texte = poses.read_bytes()
        debut = texte.rfind(b',"nommage":{"empreinte":')
        if debut < 0:
            return None
        lus = json.loads(b"{" + texte[debut + 1 :])["nommage"]
        return lus["sauts"] if lus["empreinte"] == marque else None
    except (OSError, ValueError, KeyError):
        return None


def mesurer(demande: dict, marque: str | None = None, entier: bool = False) -> dict[str, list[dict]]:
    """Ce que scripts/nommage-traits.ts rend de chaque vidéo, à nommer ou pour apprendre ; `entier` : avec l'enchaînement entier du
    mode ultra. Une vidéo ne dépend pas des autres : plusieurs processus les lisent en même temps, avec le même résultat."""
    marque, connus, videos = marque or paquet.empreinte(), {}, []
    for v in [*demande["videos"], *(demande.get("apprentissage") or [])]:
        lus = None if entier else deja_lus(Path(v["poses"]), marque)
        if lus is None:
            videos.append({"videoId": v["videoId"], "poses": v["poses"], "sansEnchainement": not entier})
        else:
            connus[v["videoId"]] = lus
    return {**connus, **lire_sauts(videos, marque)}


def lire_sauts(videos: list[dict], marque: str) -> dict[str, list[dict]]:
    """Ce que scripts/nommage-traits.ts rend de `videos`."""
    if not videos:
        return {}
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
        return dict(lus)


def code(marque: str, *fichiers: str) -> bytes:
    """De quoi nommer un résultat gardé : le code qui l'a mesuré (`marque`) et celui qui l'a lu."""
    return marque.encode() + b"".join((Path(__file__).parent / f).read_bytes() for f in fichiers)


def du_cache(nom: str, cles: bytes):
    """(ce qui y est rangé ou None, comment y ranger). Le nom dit tout ce dont le contenu dépend."""
    cache = paquet.CACHE / f"{nom}-{hashlib.sha256(cles).hexdigest()[:20]}.json"

    def ranger(valeur) -> None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        essai = cache.with_suffix(f".{os.getpid()}")
        essai.write_text(json.dumps(valeur), encoding="utf-8")
        try:
            os.replace(essai, cache)
        except OSError:  # un autre processus le lit ou vient de le poser
            essai.unlink(missing_ok=True)

    try:
        return json.loads(cache.read_text(encoding="utf-8")), ranger
    except (OSError, ValueError):
        return None, ranger


def sauts_a_l_envers(demande: dict, marque: str | None = None) -> dict[str, list]:
    """Les sauts des vidéos d'apprentissage, lues de la fin au début (`retournes` de serie.py). Gardés d'une demande à l'autre."""
    marque, connus, a_lire = marque or paquet.empreinte(), {}, {}
    lecteurs = code(marque, "serie.py", "classifieur.py")
    for v in demande.get("apprentissage") or []:
        try:
            lus, ranger = du_cache("envers", lecteurs + Path(v["poses"]).read_bytes())
        except OSError:
            continue
        if lus is None:
            a_lire[v["videoId"]] = (v["poses"], ranger)
        else:
            connus[v["videoId"]] = lus
    for v, sauts in lire_sauts([{"videoId": v, "poses": p, "envers": True} for v, (p, _) in a_lire.items()], marque).items():
        connus[v] = retournes(sauts)
        a_lire[v][1](connus[v])
    return connus


def sauts_de_synthese(marque: str | None = None) -> list[tuple[list[float], dict]]:
    """(traits, figure) des sauts de synthese.py : ceux livrés avec le code (livraison.py), ou, s'ils viennent d'un autre code, mesurés une
    fois puis repris du cache."""
    sauts = livraison.lire()
    if sauts is not None:
        return sauts
    marque = marque or paquet.empreinte()
    sauts, ranger = du_cache("synthese", code(marque, "synthese.py", "serie.py", "classifieur.py"))
    if sauts is None:
        print("sauts de synthèse livrés périmés (tools/nommage/livraison.py) : mesurés ici", file=sys.stderr)
        sauts = mesurer_synthese(marque)
        ranger(sauts)
    return sauts


def mesurer_synthese(marque: str, series: int | None = None) -> list[tuple[list[float], dict]]:
    """Les sauts de synthese.py, mesurés comme les vrais. `series` : seulement les premières."""
    with tempfile.TemporaryDirectory() as d:
        videos, notes = [], {}
        for k, (poses, notees) in enumerate(islice(synthese.fabriquer(passages), series)):
            fichier = Path(d) / f"synthese-{k}.pose.json"
            fichier.write_text(json.dumps(poses), encoding="utf-8")
            videos.append({"videoId": str(k), "poses": str(fichier), "sansEnchainement": True})
            notes[str(k)] = notees
        mesures = lire_sauts(videos, marque)
    return [e for k, n in notes.items() for e in exemples(mesures.get(k) or [], n)]


def assez_de_figures(demande: dict, mesures: dict[str, list[dict]]) -> bool:
    """Assez de figures notées retrouvées parmi les sauts mesurés pour que `repondre` (serie.py) apprenne : une note sans saut en face ne
    compte pas."""
    n = 0
    for v in demande.get("apprentissage") or []:
        apparies = paires([s["apexS"] for s in v["sauts"]], [s["apexS"] for s in mesures.get(v["videoId"]) or []])
        n += sum(v["sauts"][i]["etat"] == "figure" for i, _ in apparies)
    return n >= MINIMUM


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--demande", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    demande = json.loads(a.demande.read_text(encoding="utf-8"))
    notees = sum(n["etat"] == "figure" for v in demande.get("apprentissage") or [] for n in v["sauts"])
    marque = paquet.empreinte()
    apprend = notees >= MINIMUM
    aides = (sauts_de_synthese(marque), sauts_a_l_envers(demande, marque)) if apprend else ()
    mesures = mesurer(demande, marque, not apprend)
    if apprend and not assez_de_figures(demande, mesures):  # les règles répondront : elles ont besoin de l'enchaînement entier
        mesures |= mesurer({"videos": demande["videos"]}, marque, entier=True)
    a.sortie.write_text(json.dumps(repondre(demande, mesures, *aides), ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
