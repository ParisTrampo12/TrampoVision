"""Nomme les sauts de vidéos déjà analysées : le point d'entrée que la factory appelle (contrat : README.md de ce dossier).

    python nommer.py --demande <demande.json> --sortie <predictions.json>

Version de départ (E0, #53) : les règles actuelles de l'appli (src/skills/), relancées sur les poses par
scripts/nommage-regles.ts. Elles n'apprennent rien : « apprentissage » n'est pas lu. Une expérience de l'étage « nommage »
remplace ou complète ce fichier.
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--demande", type=Path, required=True)
    p.add_argument("--sortie", type=Path, required=True)
    a = p.parse_args()
    npx = shutil.which("npx.cmd") or shutil.which("npx")
    if not npx:
        sys.exit("npx introuvable (Node.js)")
    cmd = [npx, "vite-node", "scripts/nommage-regles.ts", "--demande", str(a.demande.resolve()), "--sortie", str(a.sortie.resolve())]
    sys.exit(subprocess.run(cmd, cwd=RACINE, check=False).returncode)


if __name__ == "__main__":
    main()
