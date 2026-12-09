"""Référence hors appli : les points du corps d'un modèle fort (RTMPose-x, détecteur YOLOX-x, ONNX sur le CPU), puis la
comparaison avec l'analyse de l'appli (MediaPipe).

Sert à juger TrampoVision sur la base locale de vidéos de test, pas à l'appli : rien ne sort de la machine, sinon le
téléchargement des modèles au premier lancement (OpenMMLab, licence Apache-2.0). Aucune vidéo, image ni chemin de la base
dans le dépôt : tout ce qui est produit va dans le dossier donné par --out.

  python reference.py --base <dossier> --out <dossier>                       les vidéos « oui » du manifeste
  python reference.py --base <dossier> --ids v009,v360 --out <dossier>       ces vidéos
  python reference.py --base <dossier> --out <dossier> --app <dossier>       compare aussi avec les <id>.pose.json de l'appli
  python reference.py --video clip.mp4 --out <dossier>                       une vidéo hors base

Par vidéo : <id>.reference.json (personnes par image échantillonnée, sauteur choisi, vols), puis comparaison.csv et
comparaison.md pour l'ensemble.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

from analyse import (
    Personne,
    angle_tronc,
    centre_hanches,
    choisir_sauteur,
    ecart_points,
    suivre,
    trouver_vols,
)

DETECTEUR = (
    "https://download.openmmlab.com/mmpose/v1/projects/rtmposev1/onnx_sdk/yolox_x_8xb8-300e_humanart-a39d44ed.zip"
)
POSE = (
    "https://download.openmmlab.com/mmpose/v1/projects/rtmposev1/onnx_sdk/"
    "rtmpose-x_simcc-body7_pt-body7_700e-384x288-71d7b7e9_20230629.zip"
)
MODELE = "RTMPose-x body7 384x288 + YOLOX-x HumanArt (rtmlib, onnxruntime CPU)"


def charger_modeles():
    from rtmlib import YOLOX, RTMPose

    det = YOLOX(DETECTEUR, model_input_size=(640, 640), backend="onnxruntime", device="cpu")
    pose = RTMPose(POSE, model_input_size=(288, 384), backend="onnxruntime", device="cpu")
    return det, pose


def decalage_camera(precedente: np.ndarray, image: np.ndarray, boites: list[np.ndarray]) -> tuple[float, float]:
    """Déplacement (dx, dy) du fond entre deux images, en pixels de l'image : points suivis hors des personnes."""
    echelle = 480 / max(image.shape[:2])
    a = cv2.cvtColor(cv2.resize(precedente, None, fx=echelle, fy=echelle), cv2.COLOR_BGR2GRAY)
    b = cv2.cvtColor(cv2.resize(image, None, fx=echelle, fy=echelle), cv2.COLOR_BGR2GRAY)
    masque = np.full(a.shape, 255, np.uint8)
    for x1, y1, x2, y2 in boites:
        masque[
            max(0, int(y1 * echelle) - 4) : int(y2 * echelle) + 4, max(0, int(x1 * echelle) - 4) : int(x2 * echelle) + 4
        ] = 0
    coins = cv2.goodFeaturesToTrack(a, maxCorners=300, qualityLevel=0.01, minDistance=8, mask=masque)
    if coins is None or len(coins) < 10:
        return 0.0, 0.0
    suivis, ok, _ = cv2.calcOpticalFlowPyrLK(a, b, coins, None)
    ok = ok.ravel() == 1
    if ok.sum() < 10:
        return 0.0, 0.0
    m, _ = cv2.estimateAffinePartial2D(coins[ok], suivis[ok], method=cv2.RANSAC, ransacReprojThreshold=2.0)
    if m is None:
        return 0.0, 0.0
    return float(m[0, 2] / echelle), float(m[1, 2] / echelle)


def analyser_video(chemin: Path, det, pose, cadence: float, max_s: float | None) -> dict:
    """Passe le modèle sur la vidéo à `cadence` images par seconde ; rend les personnes, le sauteur, les vols."""
    lecteur = cv2.VideoCapture(str(chemin))
    if not lecteur.isOpened():
        raise RuntimeError("vidéo illisible")
    fps = lecteur.get(cv2.CAP_PROP_FPS) or 30.0
    pas = max(1, round(fps / cadence))
    images: list[list[Personne]] = []
    instants: list[float] = []
    camera = [(0.0, 0.0)]
    precedente = None
    debut = time.time()
    n = 0
    largeur = hauteur = 0
    while True:
        ok = lecteur.grab()
        if not ok:
            break
        if n % pas == 0:
            ok, image = lecteur.retrieve()
            if not ok:
                break
            t = n / fps
            if max_s is not None and t > max_s:
                break
            hauteur, largeur = image.shape[:2]
            boites = det(image)
            personnes: list[Personne] = []
            if len(boites):
                points, scores = pose(image, bboxes=boites)
                personnes = [
                    Personne(np.asarray(b, float), np.asarray(p, float), np.asarray(s, float))
                    for b, p, s in zip(boites, points, scores)
                ]
            if precedente is not None:
                dx, dy = decalage_camera(precedente, image, [p.boite for p in personnes])
                camera.append((camera[-1][0] + dx, camera[-1][1] + dy))
            precedente = image
            images.append(personnes)
            instants.append(t)
        n += 1
    lecteur.release()
    return {
        "schema": "trampovision.reference",
        "version": 1,
        "modele": MODELE,
        "cadence_hz": fps / pas,
        "fps": fps,
        "largeur": largeur,
        "hauteur": hauteur,
        "calcul_s": round(time.time() - debut, 1),
        "images": [
            {
                "t": round(t, 3),
                "camera": [round(c, 1) for c in camera[i]],
                "personnes": [
                    {
                        "boite": [round(float(v), 1) for v in p.boite],
                        "points": [
                            [round(float(x), 1), round(float(y), 1), round(float(s), 3)]
                            for (x, y), s in zip(p.points, p.scores)
                        ],
                    }
                    for p in images[i]
                ],
            }
            for i, t in enumerate(instants)
        ],
    }


def deduire(ref: dict) -> dict:
    """Le sauteur et ses vols, à partir de ce que le modèle a trouvé : rejouable sans le modèle, à chaque lancement."""
    images = [
        [
            Personne(
                np.array(p["boite"], float), np.array(p["points"], float)[:, :2], np.array(p["points"], float)[:, 2]
            )
            for p in im["personnes"]
        ]
        for im in ref["images"]
    ]
    camera_y = [im["camera"][1] for im in ref["images"]]
    sauteur = choisir_sauteur(suivre(images), camera_y)
    vols = []
    choix: list[int | None] = [None] * len(images)
    if sauteur is not None:
        indices = sorted(sauteur.personnes)
        for i in indices:
            choix[i] = next(k for k, p in enumerate(images[i]) if p is sauteur.personnes[i])
        t = np.array([ref["images"][i]["t"] for i in indices])
        y = np.array([centre_hanches(sauteur.personnes[i])[1] - camera_y[i] for i in indices])
        angles = np.array([angle_tronc(sauteur.personnes[i].points) for i in indices])
        taille = float(np.median([sauteur.personnes[i].hauteur() for i in indices]))
        vols = trouver_vols(t, y, angles, taille)
    return {
        "sauteur": choix,
        "sauteur_vu": round(sum(c is not None for c in choix) / max(1, len(choix)), 3),
        "vols": [
            {
                "debut_s": round(v.debut_s, 2),
                "fin_s": round(v.fin_s, 2),
                "duree_s": round(v.duree_s, 2),
                "montee_tailles": round(v.montee_tailles, 2),
                "tours": None if v.tours is None else round(v.tours, 2),
                "couverture": round(v.couverture, 2),
            }
            for v in vols
        ],
    }


def resume_appli(chemin: Path) -> dict | None:
    """Ce que l'appli a trouvé : images où elle voit quelqu'un, vols complets, vols qui tournent, points par instant."""
    if not chemin.exists():
        return None
    serie = json.loads(chemin.read_text(encoding="utf-8"))
    images = serie["frames"]
    sauts = serie.get("jumps") or []
    complets = [s for s in sauts if s.get("complete")]
    return {
        "vu": sum(1 for f in images if f["detected"]) / max(1, len(images)),
        "vols": len(complets),
        "tournants": sum(1 for s in complets if abs(s.get("turns") or 0) >= 0.5),
        "tours": [round(s.get("turns") or 0, 2) for s in complets],
        "points": [(f["t"], f["joints"]) for f in images if f["detected"] and f["joints"]],
    }


def comparer(ref: dict, choix: dict, appli: dict | None) -> dict:
    vols = choix["vols"]
    ligne = {
        "ref_vu": choix["sauteur_vu"],
        "ref_vols": len(vols),
        "ref_tournants": sum(1 for v in vols if v["tours"] is not None and abs(v["tours"]) >= 0.5),
        "ref_tours": " ".join(f"{v['tours']:+.1f}" for v in vols if v["tours"] is not None),
    }
    if appli is None:
        return ligne
    ligne.update(
        appli_vu=round(appli["vu"], 3),
        appli_vols=appli["vols"],
        appli_tournants=appli["tournants"],
        appli_tours=" ".join(f"{t:+.1f}" for t in appli["tours"]),
    )
    # Écart des points et choix de la mauvaise personne, aux instants où les deux voient le sauteur.
    images_ref = [(im["t"], im["personnes"][k]) for im, k in zip(ref["images"], choix["sauteur"]) if k is not None]
    if appli["points"] and images_ref:
        t_appli = np.array([t for t, _ in appli["points"]])
        ecarts, autre = [], 0
        for t, personne in images_ref:
            k = int(np.argmin(np.abs(t_appli - t)))
            if abs(t_appli[k] - t) > 0.05:
                continue
            mp = np.array(appli["points"][k][1], float)
            pts = np.array(personne["points"], float)
            e = ecart_points(pts[:, :2], pts[:, 2], mp)
            if e is None:
                continue
            ecarts.append(e)
            x1, y1, x2, y2 = personne["boite"]
            hx, hy = mp[[23, 24], :2].mean(axis=0)
            if not (x1 <= hx <= x2 and y1 <= hy <= y2):
                autre += 1
        if ecarts:
            ligne["ecart_median_troncs"] = round(float(np.median(ecarts)), 2)
            ligne["appli_autre_personne"] = round(autre / len(ecarts), 3)
            ligne["instants_communs"] = len(ecarts)
    return ligne


def lire_manifeste(base: Path, ids: list[str] | None) -> list[dict]:
    with open(base / "base" / "manifeste.csv", encoding="utf-8-sig", newline="") as f:
        lignes = [l for l in csv.DictReader(f) if l.get("id")]
    if ids:
        par_id = {l["id"]: l for l in lignes}
        inconnus = [i for i in ids if i not in par_id]
        if inconnus:
            sys.exit(f"absents du manifeste : {', '.join(inconnus)}")
        return [par_id[i] for i in ids]
    return [l for l in lignes if l.get("utilisable") == "oui"]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base", type=Path)
    p.add_argument("--ids")
    p.add_argument("--video", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--app", type=Path, help="dossier des <id>.pose.json de l'appli (make base-eval)")
    p.add_argument("--rate", type=float, default=10.0, help="images analysées par seconde (10)")
    p.add_argument("--max", type=float, help="secondes analysées au plus par vidéo")
    a = p.parse_args()
    if not a.base and not a.video:
        p.error("--base ou --video")
    a.out.mkdir(parents=True, exist_ok=True)
    if a.video:
        videos = [{"id": a.video.stem, "chemin": str(a.video)}]
    else:
        videos = lire_manifeste(a.base, [i.strip() for i in a.ids.split(",")] if a.ids else None)
    det = pose = None
    lignes = []
    for n, v in enumerate(videos, 1):
        sortie = a.out / f"{v['id']}.reference.json"
        if sortie.exists():
            ref = json.loads(sortie.read_text(encoding="utf-8"))
        else:
            if det is None:
                det, pose = charger_modeles()
            try:
                ref = analyser_video(Path(v["chemin"]), det, pose, a.rate, a.max)
            except Exception as e:  # une vidéo illisible n'arrête pas les autres
                print(f"[reference] {v['id']} : échec ({e})", flush=True)
                lignes.append({"id": v["id"], "statut": f"échec : {e}"})
                continue
            sortie.write_text(json.dumps(ref), encoding="utf-8")
        choix = deduire(ref)
        (a.out / f"{v['id']}.vols.json").write_text(json.dumps(choix), encoding="utf-8")
        appli = resume_appli(a.app / f"{v['id']}.pose.json") if a.app else None
        ligne = {"id": v["id"], "statut": "ok", "calcul_s": ref["calcul_s"], **comparer(ref, choix, appli)}
        lignes.append(ligne)
        print(f"[reference] {n}/{len(videos)} {json.dumps(ligne, ensure_ascii=False)}", flush=True)
    colonnes = list(dict.fromkeys(k for l in lignes for k in l))
    with open(a.out / "comparaison.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=colonnes, delimiter=";")
        w.writeheader()
        w.writerows(lignes)
    ecrire_resume(a.out / "comparaison.md", lignes)


def ecrire_resume(chemin: Path, lignes: list[dict]) -> None:
    ok = [l for l in lignes if l.get("statut") == "ok"]
    avec_appli = [l for l in ok if "appli_vols" in l]
    texte = [f"# Référence {MODELE}", "", f"{len(ok)}/{len(lignes)} vidéo(s) analysée(s)."]
    if ok:
        texte.append(f"Sauteur vu par la référence : {np.mean([l['ref_vu'] for l in ok]):.0%} des images en moyenne.")
        texte.append(
            f"Vols trouvés par la référence : {sum(l['ref_vols'] for l in ok)}, dont {sum(l['ref_tournants'] for l in ok)} qui tournent."
        )
    if avec_appli:
        texte += [
            "",
            f"## Appli (MediaPipe) contre référence, {len(avec_appli)} vidéo(s)",
            "",
            f"- sauteur vu : appli {np.mean([l['appli_vu'] for l in avec_appli]):.0%}, référence {np.mean([l['ref_vu'] for l in avec_appli]):.0%}",
            f"- vols complets : appli {sum(l['appli_vols'] for l in avec_appli)}, référence {sum(l['ref_vols'] for l in avec_appli)}",
            f"- vols qui tournent : appli {sum(l['appli_tournants'] for l in avec_appli)}, référence {sum(l['ref_tournants'] for l in avec_appli)}",
            f"- vidéos à 0 vol : appli {sum(1 for l in avec_appli if l['appli_vols'] == 0)}, référence {sum(1 for l in avec_appli if l['ref_vols'] == 0)}",
        ]
        e = [l["ecart_median_troncs"] for l in avec_appli if "ecart_median_troncs" in l]
        if e:
            texte.append(f"- écart médian des points (en longueurs de tronc) : {np.median(e):.2f}")
            texte.append(
                f"- l'appli suit une autre personne : {np.mean([l['appli_autre_personne'] for l in avec_appli if 'appli_autre_personne' in l]):.0%} des instants communs en moyenne"
            )
    texte += ["", "| " + " | ".join(lignes[0].keys()) + " |" if lignes else ""]
    if lignes:
        cles = list(dict.fromkeys(k for l in lignes for k in l))
        texte[-1] = "| " + " | ".join(cles) + " |"
        texte.append("|" + "---|" * len(cles))
        texte += ["| " + " | ".join(str(l.get(k, "")) for k in cles) + " |" for l in lignes]
    chemin.write_text("\n".join(texte) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
