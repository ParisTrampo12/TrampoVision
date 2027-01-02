"""Lecture des vols de l'appli contre celle de la chaîne native, sur les mêmes poses du navigateur (#108).

    python tools/factory/vols.py --config <config.json>

Juge avec figures.py les sauts que scripts/vols-eval.ts rend, sur l'entraînement et le réglage seulement (jamais le test scellé), et
n'affiche que des totaux. Ne décode aucune vidéo, ne change rien à l'appli, n'écrit que dans un dossier temporaire.
"""

import argparse
import json
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import figures
import jeux

RACINE = Path(__file__).resolve().parents[2]
VARIANTES = ("eteinte", "allumee", "profil", "profil-trous", "profil-chute")
COLONNES = ("notees", "retrouves", "justes", "salto_ok", "vrille_ok", "rendus", "sans_note", "rates_rendus")


def lire(variante: str, demande: Path) -> dict:
    sortie = demande.with_name(f"{variante}.json")
    npx = shutil.which("npx") or "npx"
    options = ["--variante", variante, "--demande", str(demande), "--sortie", str(sortie)]
    subprocess.run([npx, "vite-node", "scripts/vols-eval.ts", *options], cwd=RACINE, check=True)
    return json.loads(sortie.read_text(encoding="utf-8"))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", type=Path, required=True)
    config = json.loads(p.parse_args().config.read_text(encoding="utf-8"))
    jeu, raison = jeux.charger(config)
    if jeu is None:
        raise SystemExit(raison)
    notes = {**jeu["entrainement"], **jeu["reglage"]}
    index = jeux.index_poses(config["figures"]["poses"])
    demande = {
        "videos": [{"videoId": v, "poses": index[v]["fichier"]} for v in notes if v in index],
        "sauts": [{"videoId": v, "apexS": s["apexS"]} for v, sauts in notes.items() for s in sauts],
    }
    with tempfile.TemporaryDirectory() as d:
        fichier = Path(d) / "demande.json"
        fichier.write_text(json.dumps(demande), encoding="utf-8")
        with ThreadPoolExecutor(len(VARIANTES)) as pool:
            lus = dict(zip(VARIANTES, pool.map(lambda v: lire(v, fichier), VARIANTES), strict=True))

    etats = {(v, s["apexS"]): s["etat"] for v, sauts in notes.items() for s in sauts}
    for nom, videos in (("réglage", jeu["reglage"]), ("entraînement", jeu["entrainement"]), ("les deux", notes)):
        print(f"\n{nom} : {len(videos)} vidéos, {sum(v in lus['eteinte']['appli'] for v in videos)} avec poses lisibles")
        for usage in ("appli", "notation"):
            comptes = {x: {v: figures.compter(videos[v], lus[x][usage].get(v, {"sauts": []})["sauts"]) for v in videos} for x in VARIANTES}
            for x, c in comptes.items():
                s, t = figures.somme(list(c.values())), figures.reechantillonner(c, comptes["eteinte"], graine="108")
                print(f"  {usage:8} {x:12} F1 {100 * figures.f1(s):.1f}  gain IC95 {t['gain']}  " + "  ".join(f"{k} {s[k]}" for k in COLONNES))
        for x in VARIANTES:
            pistes = [etats[q["videoId"], q["apexS"]] for q in lus[x]["pistes"] if q["videoId"] in videos]
            bruts = sum(len(lus[x]["notation"].get(v, {"sauts": []})["sauts"]) for v in videos)
            print(f"  {x:12} extraits découpés {bruts}  pistes " + "  ".join(f"{e} {pistes.count(e)}" for e in ("figure", "rate", "neutre")))


if __name__ == "__main__":
    main()
