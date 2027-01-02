"""Les sauts de synthèse mesurés d'avance (synthese.npz) : toujours les mêmes, ils sont calculés une fois et livrés avec le code.

    python tools/nommage/livraison.py

refait le fichier. Il ne contient que des nombres calculés par synthese.py et mesurés par scripts/nommage-traits.ts : rien ne vient d'une vidéo
ni d'une note. Il porte l'empreinte du code qui l'a produit. Un test échoue s'il n'est plus à jour ; nommer.py, lui, refait alors la mesure.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import zipfile
import zlib
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # avant numpy, comme nommer.py
import numpy as np  # noqa: E402
import paquet  # noqa: E402
import synthese  # noqa: E402

FICHIER = Path(__file__).with_name("synthese.npz")
MESURE = "scripts/nommage-traits.ts"
LECTEURS = ("synthese.py", "serie.py", "classifieur.py")  # ce qui fabrique les séries, les note et en lit les traits
TEXTES = "src/i18n/messages/"  # les mots affichés, sans effet sur une mesure
IMPORT = re.compile(r"^\s*(?:import|export)\b(?!\s+type\b)[^;'\"]*?\bfrom\s*['\"]([^'\"]+)|\bimport\s*\(?\s*['\"]([^'\"]+)", re.MULTILINE)


def sources(depart: str = MESURE, racine: Path = paquet.RACINE) -> list[Path]:
    """Le script `depart` et tout ce qu'il importe du dépôt, de proche en proche, sauf les mots affichés."""
    vues, a_lire = set(), [(racine / depart).resolve()]
    while a_lire:
        f = a_lire.pop()
        if f in vues or f.relative_to(racine.resolve()).as_posix().startswith(TEXTES):
            continue
        vues.add(f)
        for m in IMPORT.finditer(f.read_text(encoding="utf-8")):
            nom = m[1] or m[2]
            if not nom.startswith("."):
                continue
            but = f.parent / nom
            essais = [but.with_name(but.name + ".ts"), but.with_name(but.name + ".tsx"), but / "index.ts", but]
            trouve = next((e for e in essais if e.is_file()), None)
            if trouve is None:
                raise FileNotFoundError(f"{nom}, importé par {f.name}")
            a_lire.append(trouve.resolve())
    return sorted(vues, key=lambda f: f.relative_to(racine.resolve()).as_posix())


def empreinte() -> str:
    """Celle du code dont dépendent les sauts livrés, la même quelles que soient les fins de ligne de la copie."""
    h, racine = hashlib.sha256(), paquet.RACINE.resolve()
    for f in [*sources(), *(Path(__file__).resolve().with_name(n) for n in LECTEURS)]:
        h.update(f.relative_to(racine).as_posix().encode() + b"\0" + f.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return h.hexdigest()[:20]


def lire(fichier: Path = FICHIER) -> list[tuple[list[float], dict]] | None:
    """Les sauts livrés, (traits, figure) ; None s'ils manquent ou viennent d'un autre code."""
    try:
        with open(fichier, "rb") as f, np.load(f, allow_pickle=False) as z:
            if str(z["empreinte"]) != empreinte():
                return None
            return [(x, synthese.CATALOGUE[k]) for x, k in zip(z["traits"].tolist(), z["figures"].tolist())]
    except (OSError, EOFError, ValueError, KeyError, IndexError, zipfile.BadZipFile, zlib.error):
        return None


def ecrire(sauts: list[tuple[list[float], dict]], fichier: Path = FICHIER) -> None:
    figures = np.array([synthese.CATALOGUE.index(f) for _, f in sauts], np.int16)
    np.savez_compressed(fichier, empreinte=np.array(empreinte()), traits=np.array([x for x, _ in sauts], float), figures=figures)


def main() -> None:
    import nommer  # ici : nommer lit ce module

    sauts = nommer.mesurer_synthese(paquet.empreinte())
    ecrire(sauts)
    print(f"{FICHIER.name} : {len(sauts)} sauts, {FICHIER.stat().st_size // 1024} Ko")


if __name__ == "__main__":
    sys.exit(main())
