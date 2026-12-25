"""Nomme les sauts de vidéos déjà analysées : le point d'entrée que la factory appelle (contrat : README.md de ce dossier).

    python nommer.py --demande <demande.json> --sortie <predictions.json>

scripts/nommage-traits.ts relance l'appli sur les poses et rend ce qu'elle mesure de chaque saut, avec ce que dit l'enchaînement entier
du mode ultra (#54) ; classifieur.py apprend des notes de la demande et nomme (E2, #53). Sans assez de notes, les règles complétées par
l'enchaînement (#63) restent.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # avant numpy : le même calcul à chaque fois, et sans prendre tout le poste
from classifieur import repondre  # noqa: E402

RACINE = Path(__file__).resolve().parents[2]


def mesurer(demande: Path) -> dict[str, list[dict]]:
    npx = shutil.which("npx.cmd") or shutil.which("npx")
    if not npx:
        sys.exit("npx introuvable (Node.js)")
    with tempfile.TemporaryDirectory() as d:
        sortie = Path(d) / "traits.json"
        cmd = [npx, "vite-node", "scripts/nommage-traits.ts", "--demande", str(demande.resolve()), "--sortie", str(sortie)]
        code = subprocess.run(cmd, cwd=RACINE, check=False).returncode
        if code:
            sys.exit(code)
        return json.loads(sortie.read_text(encoding="utf-8"))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--demande", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    demande = json.loads(a.demande.read_text(encoding="utf-8"))
    a.sortie.write_text(json.dumps(repondre(demande, mesurer(a.demande)), ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
