"""Les scripts Node de ce dossier, assemblés une fois pour toutes (scripts/paquet-nommage.mjs) : ils démarrent en 0,2 s au lieu de 2 à 3.

Le paquet est rangé sous node_modules/.cache, au nom de l'empreinte des sources : un fichier changé, un autre paquet.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
CACHE = RACINE / "node_modules" / ".cache" / "nommage"


def empreinte(racine: Path = RACINE) -> str:
    """Celle de tout ce dont les scripts sont faits : les sources, les dépendances et la façon de les assembler."""
    h = hashlib.sha256()
    sources = [f for d in ("src", "scripts") for f in (racine / d).rglob("*") if f.suffix in (".ts", ".mjs", ".json")]
    for f in sorted([*sources, racine / "package-lock.json"], key=lambda f: f.relative_to(racine).as_posix()):
        h.update(f.relative_to(racine).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()[:20]


def noeud() -> str:
    return shutil.which("node") or sys.exit("node introuvable (Node.js)")


def script(nom: str, marque: str | None = None) -> list[str]:
    """La commande qui lance `nom` (natif ou traits). `marque` : l'empreinte, si elle est déjà connue."""
    paquet = CACHE / (marque or empreinte())
    if not paquet.is_dir():
        CACHE.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=CACHE) as d:
            essai = Path(d) / "paquet"
            code = subprocess.run([noeud(), "scripts/paquet-nommage.mjs", str(essai)], cwd=RACINE, check=False).returncode
            if code:
                sys.exit(code)
            try:
                os.replace(essai, paquet)
            except OSError:
                if not paquet.is_dir():  # sinon un autre processus vient de le poser
                    raise
    return [noeud(), str(paquet / f"{nom}.mjs")]
