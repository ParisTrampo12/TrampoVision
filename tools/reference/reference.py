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
import io
import json
import math
import os
import sys
import time
from pathlib import Path

import numpy as np

from analyse import (
    bilan_vols,
    ecart_coco,
    point_mediapipe_place,
    Personne,
    angle_tronc,
    centre_hanches,
    choisir_par_toucher,
    choisir_par_touchers,
    choisir_sauteur,
    corriger_camera,
    lisser_camera,
    ecart_points,
    exclure,
    personne_touchee,
    piste_touchee,
    suivre,
    trouver_vols,
    zone_exclue,
)

ONNX = "https://download.openmmlab.com/mmpose/v1/projects/rtmposev1/onnx_sdk/"
POSE_X = ONNX + "rtmpose-x_simcc-body7_pt-body7_700e-384x288-71d7b7e9_20230629.zip"
POSE_M = ONNX + "rtmpose-m_simcc-body7_pt-body7_420e-256x192-e48f03d0_20230504.zip"
# Préréglages : le détecteur (famille, fichier, taille d'entrée) et le modèle de pose (fichier, largeur x hauteur).
# « reference » est la pseudo-vérité terrain ; les autres sont de taille téléphone (Apache-2.0), à juger contre elle avec
# --contre. Pas de YOLO d'Ultralytics : sa licence AGPL ne va pas avec celle du projet.
MODELES = {
    "reference": {
        "nom": "RTMPose-x body7 384x288 + YOLOX-x HumanArt (rtmlib, onnxruntime CPU)",
        "detecteur": ("yolox", ONNX + "yolox_x_8xb8-300e_humanart-a39d44ed.zip", (640, 640)),
        "pose": (POSE_X, (288, 384)),
    },
    "yolox-s": {
        "nom": "RTMPose-m body7 256x192 + YOLOX-s HumanArt 640 (rtmlib, onnxruntime CPU)",
        "detecteur": ("yolox", ONNX + "yolox_s_8xb8-300e_humanart-3ef259a7.zip", (640, 640)),
        "pose": (POSE_M, (192, 256)),
    },
    "rtmdet-nano": {
        "nom": "RTMPose-m body7 256x192 + RTMDet-nano personnes 320 (rtmlib, onnxruntime CPU)",
        "detecteur": ("rtmdet", ONNX + "rtmdet_nano_8xb32-100e_coco-obj365-person-05d8511e.zip", (320, 320)),
        "pose": (POSE_M, (192, 256)),
    },
}
MODELE = MODELES["reference"]["nom"]


def charger_modeles(prereglage: str = "reference"):
    from rtmlib import RTMDet, YOLOX, RTMPose

    famille, fichier, taille = MODELES[prereglage]["detecteur"]
    classe = YOLOX if famille == "yolox" else RTMDet
    det = classe(fichier, model_input_size=taille, backend="onnxruntime", device="cpu")
    pose_fichier, pose_taille = MODELES[prereglage]["pose"]
    pose = RTMPose(pose_fichier, model_input_size=pose_taille, backend="onnxruntime", device="cpu")
    return det, pose


def decalage_camera(precedente: np.ndarray, image: np.ndarray, boites: list[np.ndarray]) -> tuple[float, float]:
    """Déplacement (dx, dy) du fond au centre de l'image entre deux images, en pixels : points suivis hors des personnes.

    `boites` : les personnes des deux images (le sauteur bouge beaucoup d'une image à l'autre). Le déplacement est celui du
    centre de l'image par la similitude estimée : la translation seule serait celle du coin haut gauche, fausse dès que la
    caméra zoome ou tourne."""
    import cv2  # ici et non en tête : deduire et preparer servent sans OpenCV (tests de la CI)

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
    centre = np.array([a.shape[1] / 2, a.shape[0] / 2, 1.0])
    dx, dy = m @ centre - centre[:2]
    return float(dx / echelle), float(dy / echelle)


def analyser_video(chemin: Path, det, pose, cadence: float, max_s: float | None, modele: str = MODELE) -> dict:
    """Passe le modèle sur la vidéo à `cadence` images par seconde ; rend les personnes, le sauteur, les vols."""
    import cv2  # ici et non en tête : deduire et preparer servent sans OpenCV (tests de la CI)

    # Décodage logiciel, écrit : sans cela, le lecteur de secours d'OpenCV sous Windows (MSMF) prend le matériel (#81).
    lecteur = cv2.VideoCapture(str(chemin), cv2.CAP_ANY, [cv2.CAP_PROP_HW_ACCELERATION, cv2.VIDEO_ACCELERATION_NONE])
    if not lecteur.isOpened():
        raise RuntimeError("vidéo illisible")
    fps = lecteur.get(cv2.CAP_PROP_FPS) or 30.0
    pas = max(1, round(fps / cadence))
    images: list[list[Personne]] = []
    instants: list[float] = []
    camera = [(0.0, 0.0)]
    precedente = None
    boites_precedentes: list[np.ndarray] = []
    debut = time.time()
    temps_det = temps_pose = 0.0
    recadrages = 0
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
            # L'instant réel de l'image : les vidéos de téléphone ont souvent une cadence variable.
            ms = lecteur.get(cv2.CAP_PROP_POS_MSEC)
            t = ms / 1000 if ms > 0 or n == 0 else n / fps
            if max_s is not None and t > max_s:
                break
            hauteur, largeur = image.shape[:2]
            t0 = time.perf_counter()
            boites = det(image)
            t1 = time.perf_counter()
            temps_det += t1 - t0
            personnes: list[Personne] = []
            if len(boites):
                points, scores = pose(image, bboxes=boites)
                temps_pose += time.perf_counter() - t1
                recadrages += len(boites)
                personnes = [
                    Personne(np.asarray(b, float), np.asarray(p, float), np.asarray(s, float))
                    for b, p, s in zip(boites, points, scores)
                ]
            if precedente is not None:
                dx, dy = decalage_camera(precedente, image, boites_precedentes + [p.boite for p in personnes])
                camera.append((camera[-1][0] + dx, camera[-1][1] + dy))
            precedente = image
            boites_precedentes = [p.boite for p in personnes]
            images.append(personnes)
            instants.append(t)
        n += 1
    lecteur.release()
    return {
        "schema": "trampovision.reference",
        "version": 1,
        "modele": modele,
        "cadence_hz": fps / pas,
        "cadence_demandee": cadence,
        "max_s": max_s,
        "fps": fps,
        "largeur": largeur,
        "hauteur": hauteur,
        "calcul_s": round(time.time() - debut, 1),
        # Temps par image du détecteur, et par recadrage du modèle de pose (CPU du serveur, ordre de grandeur seulement).
        "detecteur_ms": round(1000 * temps_det / max(1, len(instants)), 1),
        "pose_ms_par_personne": round(1000 * temps_pose / max(1, recadrages), 1),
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


def preparer(ref: dict, indication: dict | None = None):
    """Les pistes de la référence, sans les personnes écartées par `indication["exclure"]` (voir `deduire`) : instants,
    index gardés par image, mouvement de la caméra, personnes gardées par image (coordonnées du gymnase), pistes."""
    indication = indication or {}
    instants = [im["t"] for im in ref["images"]]

    def image_de(t: float) -> int:
        return min(range(len(instants)), key=lambda k: abs(instants[k] - t))

    brutes = [
        [
            Personne(
                np.array(p["boite"], float), np.array(p["points"], float)[:, :2], np.array(p["points"], float)[:, 2]
            )
            for p in im["personnes"]
        ]
        for im in ref["images"]
    ]
    # Tout se fait dans les coordonnées du gymnase (mouvement de la caméra retiré), exclusions comprises : un juge assis ne
    # bouge pas dans le gymnase, mais glisse dans l'image quand la caméra suit le sauteur. Les index restent ceux de l'image.
    camera = lisser_camera([tuple(im["camera"]) for im in ref["images"]], 0.15 * float(ref["hauteur"] or 1000))
    gymnase = corriger_camera(brutes, camera)
    zones = []
    for z in indication.get("exclure") or []:
        i = image_de(float(z["t"]))
        personne = personne_touchee(gymnase[i], (float(z["x"]) - camera[i][0], float(z["y"]) - camera[i][1]))
        if personne is None:
            raise ValueError(f"personne à exclure : {z} ne tombe sur aucune personne de la référence")
        zones.append(zone_exclue(personne, float(z.get("de", -math.inf)), float(z.get("a", math.inf))))
    # `gardees[i]` : index, dans l'image de la référence, des personnes gardées (le choix rendu garde ces index-là).
    gardees = exclure(gymnase, instants, zones)
    images = [[personnes[k] for k in g] for personnes, g in zip(gymnase, gardees)]
    pistes = suivre(images)
    return instants, gardees, camera, images, pistes


def deduire(
    ref: dict, toucher: tuple[float, tuple[float, float]] | None = None, indication: dict | None = None
) -> dict:
    """Le sauteur et ses vols, à partir de ce que le modèle a trouvé : rejouable sans le modèle, à chaque lancement.

    `toucher` : (instant en s, point en pixels de l'image) où l'on a touché l'athlète ; le sauteur est alors la personne touchée,
    et non celle que choisit le score de piste (repli sur le score si personne n'est là).
    `indication` : la correction à la main, vérifiée sur planche (« sauteurs » du jeu du banc, planche.py), avec deux clés
    facultatives :
    - `exclure` : des personnes à écarter, [{"t", "x", "y", "de", "a"}] : la personne touchée en (x, y) de l'image à t s, et
      toute personne qui a les hanches au même endroit entre `de` et `a` s (toute la vidéo par défaut) ; voir `analyse.exclure` ;
    - `sauteur` : le sauteur, [{"t", "x", "y", "de", "a"}], un point par morceau de sa piste (`choisir_par_touchers`), dont
      seules les images entre `de` et `a` s sont gardées (toute la piste par défaut : bornes pour une piste qui part ensuite
      sur une autre personne) ; sans, le choix automatique, fait sans les personnes écartées.
    Elle prime sur `toucher`. Un point qui ne tombe sur personne arrête tout : une correction vérifiée ne se perd pas en silence."""
    indication = indication or {}
    instants, gardees, camera, images, pistes = preparer(ref, indication)

    def image_de(t: float) -> int:
        return min(range(len(instants)), key=lambda k: abs(instants[k] - t))

    sauteur = None
    if indication.get("sauteur"):
        touches = []
        for point in indication["sauteur"]:
            i = image_de(float(point["t"]))
            xy = (float(point["x"]) - camera[i][0], float(point["y"]) - camera[i][1])
            debut = image_de(float(point["de"])) if "de" in point else 0
            fin = image_de(float(point["a"])) if "a" in point else len(instants) - 1
            touches.append((i, xy, debut, fin))
        for pt, (i, xy, debut, fin) in zip(indication["sauteur"], touches):
            piste = piste_touchee(pistes, i, xy)
            if piste is None:
                raise ValueError(f"sauteur indiqué : {pt} ne tombe sur aucune personne gardée de la référence")
            if not any(debut <= j <= fin for j in piste.personnes):
                raise ValueError(f"sauteur indiqué : {pt} ne garde aucune image de sa piste (de, a)")
        sauteur = choisir_par_touchers(pistes, touches)
    elif toucher is not None:
        t_touche, point = toucher
        i = image_de(t_touche)
        # Le point est dans l'image ; les personnes sont dans les coordonnées du gymnase (caméra retirée).
        sauteur = choisir_par_toucher(pistes, i, (point[0] - camera[i][0], point[1] - camera[i][1]))
    if sauteur is None:
        sauteur = choisir_sauteur(pistes, None, float(ref["hauteur"] or 1000))
    vols = []
    choix: list[int | None] = [None] * len(images)
    if sauteur is not None:
        indices = sorted(sauteur.personnes)
        for i in indices:
            choix[i] = gardees[i][next(k for k, p in enumerate(images[i]) if p is sauteur.personnes[i])]
        t = np.array([ref["images"][i]["t"] for i in indices])
        y = np.array([centre_hanches(sauteur.personnes[i])[1] for i in indices])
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
        "liste_vols": [
            {"debut_s": s["takeoffTimeS"], "fin_s": s["landingTimeS"], "tours": s.get("turns") or 0.0}
            for s in complets
            if s.get("takeoffTimeS") is not None and s.get("landingTimeS") is not None
        ],
        "points": [(f["t"], f["joints"]) for f in images if f["detected"] and f["joints"]],
        # make base-eval MAX=s n'analyse que le début : la référence est coupée au même instant pour comparer.
        "fin_s": max((f["t"] for f in images), default=0.0),
    }


def comparer(ref: dict, choix: dict, appli: dict | None) -> dict:
    vols = choix["vols"]
    vu = choix["sauteur_vu"]
    # Une appli qui n'a rien rendu (aucune image) ne coupe pas la référence : elle n'a rien vu, la référence le montre.
    if appli is not None and appli["fin_s"] > 0:
        fin = appli["fin_s"] + 0.05
        vols = [v for v in vols if v["fin_s"] <= fin]
        dedans = [k for im, k in zip(ref["images"], choix["sauteur"]) if im["t"] <= fin]
        vu = round(sum(k is not None for k in dedans) / max(1, len(dedans)), 3)
    ligne = {
        "ref_vu": vu,
        "ref_vols": len(vols),
        "ref_tournants": sum(1 for v in vols if v["tours"] is not None and abs(v["tours"]) >= 0.5),
        "ref_tours": " ".join(f"{v['tours']:+.1f}" for v in vols if v["tours"] is not None),
    }
    if appli is None:
        return ligne
    bilan = bilan_vols(vols, appli["liste_vols"])
    ligne.update(
        appli_vu=round(appli["vu"], 3),
        appli_vols=appli["vols"],
        appli_tournants=appli["tournants"],
        appli_tours=" ".join(f"{t:+.1f}" for t in appli["tours"]),
        appli_vols_trouves=bilan["trouves"],
        appli_vols_en_trop=bilan["en_trop"],
        appli_tournants_trouves=bilan["tournants_trouves"],
    )
    # Écart des points et choix de la mauvaise personne, aux instants où les deux voient le sauteur.
    images_ref = [(im["t"], im["personnes"][k]) for im, k in zip(ref["images"], choix["sauteur"]) if k is not None]
    if appli["points"] and images_ref:
        t_appli = np.array([t for t, _ in appli["points"]])
        ecarts, autre, places = [], 0, 0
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
            # Hanches de l'appli non placées : l'instant compte dans l'écart, pas dans « autre personne ».
            if not all(point_mediapipe_place(mp[h]) for h in (23, 24)):
                continue
            places += 1
            x1, y1, x2, y2 = personne["boite"]
            hx, hy = mp[[23, 24], :2].mean(axis=0)
            if not (x1 <= hx <= x2 and y1 <= hy <= y2):
                autre += 1
        if ecarts:
            ligne["ecart_median_troncs"] = round(float(np.median(ecarts)), 2)
            ligne["appli_autre_personne"] = round(autre / max(1, places), 3)
            ligne["instants_communs"] = len(ecarts)
    return ligne


def toucher_simule(ref: dict, choix: dict) -> tuple[float, tuple[float, float]] | None:
    """Où l'utilisateur toucherait l'athlète : le centre des hanches du sauteur de la référence, à la première image où elle le
    voit. None si elle ne le voit jamais."""
    for im, k in zip(ref["images"], choix["sauteur"]):
        if k is not None:
            pts = np.array(im["personnes"][k]["points"], float)
            x, y = pts[[11, 12], :2].mean(axis=0)
            return im["t"], (float(x), float(y))
    return None


def confronter(ref: dict, choix_ref: dict, cand: dict, choix_cand: dict) -> dict:
    """Un modèle candidat (léger) jugé contre la référence, sur les mêmes images (même cadence, même durée).

    cand_vu : part des images où la référence voit le sauteur et où le candidat le voit aussi (son sauteur a les hanches dans
    la boîte du sauteur de la référence) ; cand_autre_personne : part de celles où il suit quelqu'un d'autre ; cand_ecart :
    écart médian des points, en longueurs de tronc, aux instants où les deux suivent le même sauteur."""
    instants_cand = {round(im["t"], 2): (im, k) for im, k in zip(cand["images"], choix_cand["sauteur"])}
    vus = vus_meme = autre = 0
    ecarts = []
    for im, k in zip(ref["images"], choix_ref["sauteur"]):
        if k is None:
            continue
        vus += 1
        trouve = instants_cand.get(round(im["t"], 2))
        if trouve is None or trouve[1] is None:
            continue
        p_ref = np.array(im["personnes"][k]["points"], float)
        p_cand = np.array(trouve[0]["personnes"][trouve[1]]["points"], float)
        x1, y1, x2, y2 = im["personnes"][k]["boite"]
        hx, hy = p_cand[[11, 12], :2].mean(axis=0)
        if not (x1 <= hx <= x2 and y1 <= hy <= y2):
            autre += 1
            continue
        vus_meme += 1
        e = ecart_coco(p_ref[:, :2], p_ref[:, 2], p_cand[:, :2], p_cand[:, 2])
        if e is not None:
            ecarts.append(e)
    bilan = bilan_vols(choix_ref["vols"], choix_cand["vols"])
    return {
        "cand_vu": round(vus_meme / max(1, vus), 3),
        "cand_autre_personne": round(autre / max(1, vus), 3),
        "cand_ecart": round(float(np.median(ecarts)), 2) if ecarts else "",
        "cand_vols": len(choix_cand["vols"]),
        # Les vols de la référence sur lesquels le candidat est jugé (tous : ref_vols est coupé à la fin de l'analyse de l'appli).
        "cand_ref_vols": len(choix_ref["vols"]),
        "cand_ref_tournants": bilan["tournants"],
        "cand_vols_trouves": bilan["trouves"],
        "cand_vols_en_trop": bilan["en_trop"],
        "cand_tournants_trouves": bilan["tournants_trouves"],
        "cand_detecteur_ms": cand.get("detecteur_ms", ""),
        "cand_pose_ms": cand.get("pose_ms_par_personne", ""),
    }


def lire_cache(sortie: Path, cadence: float, max_s: float | None, modele: str = MODELE) -> dict | None:
    """Le résultat déjà calculé, s'il l'a été par le même modèle, à la même cadence et sur la même durée ; sinon None (à
    recalculer)."""
    if not sortie.exists():
        return None
    try:
        ref = json.loads(sortie.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if ref.get("cadence_demandee") != cadence or ref.get("max_s") != max_s or ref.get("modele", MODELE) != modele:
        return None
    return ref


def lire_manifeste(base: Path, ids: list[str] | None) -> list[dict]:
    with open(base / "base" / "manifeste.csv", encoding="utf-8-sig", newline="") as f:
        texte = f.read()
    # Comme detectSeparator (src/eval/videoBase.ts) : « ; » quand la première ligne en a plus que de « , ».
    entete = texte.split("\n", 1)[0]
    separateur = ";" if entete.count(";") > entete.count(",") else ","
    lignes = [l for l in csv.DictReader(io.StringIO(texte, newline=""), delimiter=separateur) if l.get("id")]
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
    p.add_argument("--modele", choices=sorted(MODELES), default="reference", help="préréglage de modèles (reference)")
    p.add_argument("--contre", type=Path, help="dossier des <id>.reference.json de la référence, pour juger un autre modèle")
    p.add_argument(
        "--toucher",
        action="store_true",
        help="avec --contre : simule « touchez l'athlète » sur la première image où la référence voit le sauteur",
    )
    a = p.parse_args()
    if a.toucher and not a.contre:
        p.error("--toucher demande --contre")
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
        try:
            nom = MODELES[a.modele]["nom"]
            ref = lire_cache(sortie, a.rate, a.max, nom)
            if ref is None:
                if det is None:
                    det, pose = charger_modeles(a.modele)
                ref = analyser_video(Path(v["chemin"]), det, pose, a.rate, a.max, nom)
                # Écrit à côté puis renommé : un lancement interrompu ne laisse pas de fichier à moitié écrit.
                provisoire = sortie.with_suffix(".tmp")
                provisoire.write_text(json.dumps(ref), encoding="utf-8")
                os.replace(provisoire, sortie)
        except Exception as e:  # noqa: BLE001 — une vidéo illisible n'arrête pas les autres
            print(f"[reference] {v['id']} : échec ({e})", flush=True)
            lignes.append({"id": v["id"], "statut": f"échec : {e}"})
            continue
        choix = deduire(ref)
        (a.out / f"{v['id']}.vols.json").write_text(json.dumps(choix), encoding="utf-8")
        if a.contre:
            forte = lire_cache(a.contre / f"{v['id']}.reference.json", a.rate, a.max)
            if forte is None:
                print(f"[reference] {v['id']} : pas de référence à la même cadence dans --contre", flush=True)
                lignes.append({"id": v["id"], "statut": "sans référence"})
                continue
            choix_forte = deduire(forte)
            if a.toucher:
                choix = deduire(ref, toucher_simule(forte, choix_forte))
                (a.out / f"{v['id']}.vols.json").write_text(json.dumps(choix), encoding="utf-8")
            ligne = {
                "id": v["id"],
                "statut": "ok",
                "calcul_s": ref["calcul_s"],
                **comparer(forte, choix_forte, resume_appli(a.app / f"{v['id']}.pose.json") if a.app else None),
                **confronter(forte, choix_forte, ref, choix),
            }
        else:
            appli = resume_appli(a.app / f"{v['id']}.pose.json") if a.app else None
            ligne = {"id": v["id"], "statut": "ok", "calcul_s": ref["calcul_s"], **comparer(ref, choix, appli)}
        lignes.append(ligne)
        print(f"[reference] {n}/{len(videos)} {json.dumps(ligne, ensure_ascii=False)}", flush=True)
    colonnes = list(dict.fromkeys(k for l in lignes for k in l))
    with open(a.out / "comparaison.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=colonnes, delimiter=";")
        w.writeheader()
        w.writerows(lignes)
    ecrire_resume(a.out / "comparaison.md", lignes, MODELES[a.modele]["nom"])


def resume_candidat(ok: list[dict], avec_appli: list[dict]) -> list[str]:
    """Le candidat (--contre) et l'appli (--app) contre la référence, vol par vol : les lignes du résumé."""
    cand = [l for l in ok if "cand_vu" in l]
    if not cand:
        return []
    ref_vols = sum(l["cand_ref_vols"] for l in cand)
    ref_tournants = sum(l["cand_ref_tournants"] for l in cand)
    texte = [
        "",
        f"## Modèle candidat contre référence, {len(cand)} vidéo(s)",
        "",
        f"- sauteur de la référence vu par le candidat : {np.mean([l['cand_vu'] for l in cand]):.0%} des images en moyenne ;"
        f" une autre personne : {np.mean([l['cand_autre_personne'] for l in cand]):.0%}",
        f"- vols de la référence trouvés : {sum(l['cand_vols_trouves'] for l in cand)}/{ref_vols}, vols en trop :"
        f" {sum(l['cand_vols_en_trop'] for l in cand)}",
        f"- vols tournants trouvés avec le bon nombre de tours (± 0,25) : {sum(l['cand_tournants_trouves'] for l in cand)}/{ref_tournants}",
        f"- vidéos à 0 vol : candidat {sum(1 for l in cand if l['cand_vols'] == 0)}, référence {sum(1 for l in cand if l['cand_ref_vols'] == 0)}",
    ]
    e = [l["cand_ecart"] for l in cand if l["cand_ecart"] != ""]
    if e:
        texte.append(f"- écart médian des points quand les deux suivent le même sauteur : {np.median(e):.2f} longueur de tronc")
    d = [l["cand_detecteur_ms"] for l in cand if l["cand_detecteur_ms"] != ""]
    if d:
        texte.append(
            f"- temps sur le CPU du serveur : détecteur {np.median(d):.0f} ms par image, pose"
            f" {np.median([l['cand_pose_ms'] for l in cand if l['cand_pose_ms'] != '']):.0f} ms par personne (médianes)"
        )
    if avec_appli and all("appli_vols_trouves" in l for l in avec_appli):
        texte.append(
            f"- appli, pour comparer : vols trouvés {sum(l['appli_vols_trouves'] for l in avec_appli)}/{sum(l['ref_vols'] for l in avec_appli)},"
            f" en trop {sum(l['appli_vols_en_trop'] for l in avec_appli)}, tournants avec le bon nombre de tours"
            f" {sum(l['appli_tournants_trouves'] for l in avec_appli)}/{sum(l['ref_tournants'] for l in avec_appli)}"
        )
    return texte


def ecrire_resume(chemin: Path, lignes: list[dict], nom: str = MODELE) -> None:
    ok = [l for l in lignes if l.get("statut") == "ok"]
    avec_appli = [l for l in ok if "appli_vols" in l]
    texte = [f"# {nom}", "", f"{len(ok)}/{len(lignes)} vidéo(s) analysée(s)."]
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
    texte += resume_candidat(ok, avec_appli)
    texte += ["", "| " + " | ".join(lignes[0].keys()) + " |" if lignes else ""]
    if lignes:
        cles = list(dict.fromkeys(k for l in lignes for k in l))
        texte[-1] = "| " + " | ".join(cles) + " |"
        texte.append("|" + "---|" * len(cles))
        texte += ["| " + " | ".join(str(l.get(k, "")) for k in cles) + " |" for l in lignes]
    chemin.write_text("\n".join(texte) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
