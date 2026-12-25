"""Le contrôle d'envoi du clone de la factory (#60) : pose tools/factory/pre-push dans les crochets du clone, et prouve que git
l'exécute vraiment (core.hooksPath peut désigner un autre dossier) en lui présentant des envois, sans rien envoyer.

    python envoi.py poser     le pose puis le prouve (appelé par installer.ps1 avant d'inscrire la tâche du researcher)
    python envoi.py prouver   le prouve seulement

Code de sortie 1 et la raison si le contrôle manque. recherche.py refait la preuve avant chaque passe.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
CROCHET = Path(__file__).with_name("pre-push")
FORK = "https://github.com/ParisTrampo12/TrampoVision.git"
MARQUE = "contrôle d'envoi (factory) : refusé"  # ce que dit le crochet quand il refuse
SIGNATURE = "Contrôle d'envoi du clone de la factory"  # sa première ligne : le nôtre, pas un autre crochet
ZERO = "0" * 40


def _git(racine: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(racine), *args], capture_output=True, encoding="utf-8", errors="replace", check=False, timeout=60)


def emplacement(racine: Path) -> Path:
    r = _git(racine, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if r.returncode:
        raise RuntimeError("dossier git du clone introuvable")
    return Path(r.stdout.strip()) / "hooks" / "pre-push"


def poser(racine: Path = RACINE) -> None:
    cible = emplacement(racine)
    if cible.exists() and SIGNATURE not in cible.read_text(encoding="utf-8", errors="replace"):
        raise RuntimeError("un autre crochet pre-push est déjà posé dans ce clone")
    cible.parent.mkdir(parents=True, exist_ok=True)
    cible.write_bytes(CROCHET.read_bytes())
    cible.chmod(0o755)


def _presenter(racine: Path, distante: str, commit: str) -> subprocess.CompletedProcess:
    """Le crochet que git choisit lui-même, comme pour un envoi qui créerait `distante`."""
    with tempfile.TemporaryDirectory() as d:
        refs = Path(d) / "refs"
        refs.write_bytes(f"HEAD {commit} {distante} {ZERO}\n".encode())
        return _git(racine, "hook", "run", f"--to-stdin={refs}", "pre-push", "--", "origin", FORK)


def manque(racine: Path = RACINE) -> str | None:
    """Pourquoi le contrôle d'envoi ne protège pas ce clone ; None s'il est en place et refuse vraiment."""
    try:
        cible = emplacement(racine)
        if not cible.exists() or cible.read_bytes() != CROCHET.read_bytes():
            return "contrôle d'envoi absent ou différent de tools/factory/pre-push : relancer installer.ps1"
        commit = _git(racine, "rev-parse", "HEAD").stdout.strip()
        for ref in ("refs/heads/main", "refs/heads/autre", "refs/tags/v1"):
            r = _presenter(racine, ref, commit)
            if r.returncode == 0 or MARQUE not in r.stderr:
                return f"contrôle d'envoi sans effet : {ref} n'est pas refusé par le crochet que git exécute (core.hooksPath ?)"
        if _presenter(racine, "refs/heads/factory/essai-controle", commit).returncode:
            return "contrôle d'envoi : une branche d'essai est refusée"
    except (OSError, RuntimeError, subprocess.SubprocessError) as e:
        return f"contrôle d'envoi pas vérifiable ({type(e).__name__})"
    return None


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("commande", choices=("poser", "prouver"))
    a = p.parse_args()
    if a.commande == "poser":
        try:
            poser()
        except (OSError, RuntimeError) as e:
            sys.exit(f"contrôle d'envoi non posé : {e}")
    raison = manque()
    if raison:
        sys.exit(raison)
    print("contrôle d'envoi en place : branches factory/* du fork seulement")


if __name__ == "__main__":
    main()
