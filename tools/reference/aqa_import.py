"""Import du jeu Trampoline-AQA (Lin et al., Sensors 2025, 25(18) 5824) comme base locale de test séparée.

Le jeu (206 vidéos de compétition, notes D, E, temps de vol, H, nombre d'actions) se télécharge à la main depuis le
Google Drive indiqué par https://github.com/mlxger/Trampoline : l'archive Trampoline-AQA.7z, à extraire dans un dossier,
et Label.csv (un classeur Excel 97 malgré son extension). Pas de licence sur les vidéos : usage interne seulement, rien
dans ce dépôt ni sur une page publique. Ce script n'écrit que dans --base, hors du dépôt.

    python tools/reference/aqa_import.py --videos <dossier des N.mp4> --etiquettes <Label.csv> --base <dossier>

Il écrit <base>/base/manifeste.csv au format de src/eval/videoBase.ts (UTF-8 avec BOM, « ; », CRLF), une ligne par vidéo,
id a001…a206 (le numéro AQA), avec les étiquettes en colonnes de plus. Les noms des athlètes ne sont pas recopiés.
`make reference BASE=<dossier>` et `make base-eval BASE=<dossier>` s'en servent ensuite tels quels.

Classement (colonne utilisable) :
- non : pas de flux vidéo, pas d'étiquette, ou moins de 10 s ;
- partiel : routine interrompue (moins de 10 actions) ou changement de plan pendant la routine, hors des MARGE_S premières et dernières secondes (plans de coupe de la
  réalisation : gros plan, tableau des scores, ralenti) ;
- oui : sinon.
Les changements de plan viennent de la détection de scènes de ffmpeg (seuil SEUIL_SCENE), sur une image réduite.

Lire Label.csv demande xlrd (pip install xlrd==2.0.1), seulement pour ce script. Rien n'est désérialisé avec pickle :
les fichiers .pkl du jeu ne sont pas lus (ils ne servent qu'à leur découpage apprentissage / test).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

# Colonnes de src/eval/videoBase.ts (MANIFEST_COLUMNS), dans l'ordre, puis celles du jeu.
COLONNES = [
    "id", "chemin", "date", "duree_s", "largeur", "hauteur", "fps", "codec", "orientation", "angle", "personnes",
    "contexte", "utilisable", "raison", "indice", "ajoute_le",
]
COLONNES_AQA = [
    "source", "aqa_id", "competition", "tour", "sexe", "D", "E", "temps_vol", "H", "penalites", "total", "rang",
    "nb_actions", "coupures_plan",
]
# Colonnes de Label.csv, par leur titre ; « Name » n'est pas repris.
TITRES = {
    "ID": "aqa_id",
    "Trampoline Competition ID": "competition",
    "Competition Stages": "tour",
    "Gender": "sexe",
    "Difficulty": "D",
    "Execution": "E",
    "Flight Time": "temps_vol",
    "Horizontal": "H",
    "Penalties": "penalites",
    "Score": "total",
    "Rank": "rang",
    "Action Count": "nb_actions",
}
SEXES = {"man": "H", "woman": "F"}
ACTIONS_ROUTINE = 10
DUREE_MIN_S = 10.0
# Changements de plan tolérés pendant la routine ; ceux des MARGE_S premières et dernières secondes (générique, tableau
# des scores) ne comptent pas.
COUPURES_MAX = 0
MARGE_S = 3.0
SEUIL_SCENE = 0.4
# coupures_de quand ffmpeg échoue (None : pas compté, à la demande).
ECHEC = "échec"


def nombre(v) -> str:
    """Un nombre lu dans le classeur, sans « .0 » quand il est entier : 10.0 -> « 10 », 8.85 -> « 8.85 »."""
    if v in ("", None):
        return ""
    if isinstance(v, str):
        return v.strip()
    return str(int(v)) if float(v).is_integer() else repr(float(v))


def etiquettes_depuis_lignes(lignes: list[list]) -> dict[int, dict]:
    """Étiquettes par numéro AQA, depuis les lignes du classeur (titres en première ligne)."""
    titres = [str(t).strip() for t in lignes[0]]
    # Le classeur répète « ID » en dernière colonne : on prend la première.
    index = {}
    for i, t in enumerate(titres):
        if t in TITRES and TITRES[t] not in index:
            index[TITRES[t]] = i
    manquants = [c for c in TITRES.values() if c not in index]
    if manquants:
        raise ValueError(f"colonnes absentes du fichier d'étiquettes : {', '.join(manquants)}")
    resultat = {}
    for ligne in lignes[1:]:
        brut = ligne[index["aqa_id"]]
        if brut in ("", None):
            continue
        e = {c: nombre(ligne[i]) if c not in ("competition", "tour", "sexe") else str(ligne[i]).strip() for c, i in index.items()}
        e["sexe"] = SEXES.get(e["sexe"].lower(), e["sexe"])
        resultat[int(float(brut))] = e
    return resultat


def lire_etiquettes(chemin: Path) -> dict[int, dict]:
    """Label.csv : un classeur Excel 97 (OLE) malgré son nom ; un vrai CSV est lu aussi."""
    contenu = chemin.read_bytes()
    if contenu[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        import xlrd  # seulement pour ce script, voir l'en-tête

        feuille = xlrd.open_workbook(file_contents=contenu).sheet_by_index(0)
        return etiquettes_depuis_lignes([feuille.row_values(r) for r in range(feuille.nrows)])
    return etiquettes_depuis_lignes(list(csv.reader(io.StringIO(contenu.decode("utf-8-sig")))))


def cadence(r: str | None) -> float:
    n, _, d = (r or "0/1").partition("/")
    return float(n) / float(d or 1) if float(d or 1) else 0.0


def technique(probe: dict) -> dict | None:
    """Colonnes techniques depuis ffprobe -show_format -show_streams, comme technicalColumns (src/eval/videoBase.ts)."""
    video = next((s for s in probe.get("streams", []) if s.get("codec_type") == "video"), None)
    if not video:
        return None
    rotation = abs(float(next((d["rotation"] for d in video.get("side_data_list", []) if "rotation" in d), video.get("tags", {}).get("rotate", 0))))
    de_cote = rotation % 180 == 90
    largeur = (video.get("height") if de_cote else video.get("width")) or 0
    hauteur = (video.get("width") if de_cote else video.get("height")) or 0
    fps = cadence(video.get("avg_frame_rate")) or cadence(video.get("r_frame_rate"))
    tags = probe.get("format", {}).get("tags", {})
    quand = tags.get("creation_time") or video.get("tags", {}).get("creation_time") or ""
    return {
        "date": quand if re.fullmatch(r"[0-9][0-9TZ:.+\- ]*", quand) else "",
        "duree_s": f"{round(float(probe.get('format', {}).get('duration', 0)), 1):g}",
        "largeur": str(largeur),
        "hauteur": str(hauteur),
        "fps": f"{round(fps, 2):g}",
        "codec": video.get("codec_name", ""),
        "orientation": "paysage" if largeur >= hauteur else "portrait",
    }


def pendant_routine(coupures: list[float], duree_s: float) -> list[float]:
    """Les changements de plan à plus de MARGE_S secondes du début et de la fin."""
    return [t for t in coupures if MARGE_S <= t <= duree_s - MARGE_S]


def classer(tech: dict | None, etiquette: dict | None, coupures: list[float] | str | None) -> tuple[str, str]:
    """(utilisable, raison) d'une vidéo du jeu ; coupures : instants des changements de plan, ECHEC ou None."""
    if not tech:
        return "non", "pas de flux vidéo"
    if not etiquette:
        return "non", "pas d'étiquette dans Label.csv"
    if float(tech["duree_s"] or 0) < DUREE_MIN_S:
        return "non", f"trop courte ({tech['duree_s']} s)"
    raisons = []
    actions = int(float(etiquette["nb_actions"] or 0))
    if actions < ACTIONS_ROUTINE:
        raisons.append(f"routine interrompue ({actions} actions)")
    if coupures == ECHEC:
        raisons.append("changements de plan non comptés (ffmpeg a échoué)")
    elif coupures is not None:
        milieu = pendant_routine(coupures, float(tech["duree_s"]))
        if len(milieu) > COUPURES_MAX:
            raisons.append(f"{len(milieu)} changement(s) de plan pendant la routine (plan de coupe)")
    if raisons:
        return "partiel", ", ".join(raisons)
    return "oui", f"routine de {actions} actions, plan large de diffusion"


def instants_coupures(sortie_ffmpeg: str) -> list[float]:
    """Instants (s) des changements de plan dans la sortie de showinfo (un « pts_time: » par image choisie)."""
    return [float(t) for t in re.findall(r"\bpts_time:\s*([0-9.]+)", sortie_ffmpeg)]


def coupures_de(video: Path) -> list[float] | str:
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-threads", "2", "-i", str(video), "-an",
         "-vf", f"scale=320:-2,select='gt(scene,{SEUIL_SCENE})',showinfo", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return instants_coupures(r.stderr) if r.returncode == 0 else ECHEC


def sonder(video: Path) -> dict:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(video)],
        capture_output=True, text=True, encoding="utf-8",
    )
    return json.loads(r.stdout) if r.returncode == 0 and r.stdout else {}


def ecrire_manifeste(chemin: Path, lignes: list[dict]) -> None:
    """Comme formatManifest (src/eval/videoBase.ts) : BOM, « ; », CRLF ; écrit à côté puis renommé."""
    tampon = io.StringIO()
    w = csv.writer(tampon, delimiter=";", lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    colonnes = COLONNES + COLONNES_AQA
    w.writerow(colonnes)
    for l in lignes:
        w.writerow([l.get(c, "") for c in colonnes])
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_suffix(".csv.tmp")
    tmp.write_text("﻿" + tampon.getvalue(), encoding="utf-8", newline="")
    tmp.replace(chemin)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--videos", type=Path, required=True, help="dossier des vidéos extraites (1.mp4 … 206.mp4)")
    p.add_argument("--etiquettes", type=Path, required=True, help="Label.csv du jeu")
    p.add_argument("--base", type=Path, required=True, help="dossier de la base (le manifeste va dans base/)")
    p.add_argument("--sans-coupures", action="store_true", help="ne pas compter les changements de plan (plus rapide)")
    a = p.parse_args()

    etiquettes = lire_etiquettes(a.etiquettes)
    videos = sorted((v for v in a.videos.glob("*.mp4") if v.stem.isdigit()), key=lambda v: int(v.stem))
    aujourd_hui = date.today().isoformat()
    lignes = []
    for v in videos:
        n = int(v.stem)
        tech = technique(sonder(v))
        coupures = None if a.sans_coupures or not tech else coupures_de(v)
        etiquette = etiquettes.get(n)
        utilisable, raison = classer(tech, etiquette, coupures)
        lignes.append({
            "id": f"a{n:03d}", "chemin": str(v.resolve()), **(tech or {}),
            "angle": "plongée", "personnes": "plusieurs", "contexte": "compétition",
            "utilisable": utilisable, "raison": raison, "indice": "jeu Trampoline-AQA", "ajoute_le": aujourd_hui,
            "source": "trampoline-aqa", **(etiquette or {"aqa_id": str(n)}),
            # Instants de tous les changements de plan, en secondes, bords compris.
            "coupures_plan": "" if coupures is None else "?" if coupures == ECHEC else " ".join(f"{t:.1f}" for t in coupures),
        })
        print(f"[aqa] a{n:03d} {utilisable} : {raison}", flush=True)
    sans_video = sorted(set(etiquettes) - {int(v.stem) for v in videos})
    ecrire_manifeste(a.base / "base" / "manifeste.csv", lignes)
    compte = {u: sum(1 for l in lignes if l["utilisable"] == u) for u in ("oui", "partiel", "non")}
    print(f"[aqa] {len(lignes)} vidéo(s) : {compte} ; étiquettes sans vidéo : {sans_video or 'aucune'}")


if __name__ == "__main__":
    sys.exit(main())
