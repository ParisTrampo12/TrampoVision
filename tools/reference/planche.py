"""Planches d'images : le sauteur que choisit la référence, à vérifier à l'œil avant de juger une vidéo sur elle.

Par vidéo d'un jeu du banc (jugées et de réglage), une image : une grille d'instants pris dans toute la vidéo, avec le sauteur
de la référence encadré en rouge, chaque autre personne en gris, chacune avec le numéro de sa piste (« x » : écartée par
la correction du jeu) ; en bas, la hauteur des hanches du sauteur au fil du temps et ses vols. Le sauteur suivi est-il le bon,
sur toute la vidéo ? Sinon, on corrige à la main dans le jeu (« sauteurs », voir le README, « Banc d'essai ») et on refait la
planche pour vérifier.

  python planche.py --jeu <jeu.json> --out <dossier hors du dépôt> [--parties aqa] [--ids <id>,<id>] [--instants 16]
  python planche.py --jeu <jeu.json> --out <dossier> --points <id> 12,40,57      les points « sauteur » de ces pistes

Les planches montrent des personnes filmées : elles restent sur la machine, jamais dans le dépôt.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

from banc import CADENCE_REFERENCE, fichier_reference, lire_jeu

ROUGE = (40, 40, 230)
GRIS = (170, 170, 170)
JAUNE = (0, 220, 255)


def instants_planche(ref: dict, n: int, max_s: float | None = None) -> list[int]:
    """Les index d'image de la planche : `n` instants répartis sur la vidéo, ou sur ses `max_s` premières secondes (ce que
    juge le banc), et non sur les seules images où le sauteur est vu : un trou du suivi doit se voir."""
    total = sum(1 for im in ref["images"] if max_s is None or im["t"] <= max_s)
    if total <= n:
        return list(range(total))
    return [int(round(k * (total - 1) / (n - 1))) for k in range(n)]


def pistes_par_image(ref: dict, indication: dict | None) -> tuple[list[dict[int, int]], list]:
    """Pour chaque image, index de la personne dans l'image de la référence -> numéro de sa piste (les personnes écartées
    n'y sont pas), et les pistes elles-mêmes (reference.preparer)."""
    from reference import preparer

    _, gardees, _, images, pistes = preparer(ref, indication)
    numeros: list[dict[int, int]] = [{} for _ in images]
    for piste in pistes:
        for i, personne in piste.personnes.items():
            k = next(j for j, p in enumerate(images[i]) if p is personne)
            numeros[i][gardees[i][k]] = piste.ident
    return numeros, pistes


def points_des_pistes(ref: dict, indication: dict | None, numeros: list[int]) -> list[dict]:
    """Les points « sauteur » qui désignent ces pistes : pour chacune, le centre de sa boîte dans l'image, à l'image du milieu
    de la piste."""
    from analyse import piste_touchee
    from reference import preparer

    par_image, pistes = pistes_par_image(ref, indication)
    camera = preparer(ref, indication)[2]
    points = []
    for n in numeros:
        piste = next((p for p in pistes if p.ident == n), None)
        if piste is None:
            sys.exit(f"pas de piste {n}")
        vues = sorted(piste.personnes)
        # Du milieu de la piste vers ses bords : la première image où le point (centre de la boîte, puis hanches) désigne
        # bien cette piste, et non une plus petite boîte posée dessus (un juge assis derrière le sauteur).
        for i in sorted(vues, key=lambda j: abs(j - vues[len(vues) // 2])):
            k = next(k for k, m in par_image[i].items() if m == n)
            p = ref["images"][i]["personnes"][k]
            x1, y1, x2, y2 = p["boite"]
            pts = np.array(p["points"], float)
            hanches = (pts[11, :2] + pts[12, :2]) / 2
            for x, y in (((x1 + x2) / 2, (y1 + y2) / 2), (float(hanches[0]), float(hanches[1]))):
                cx, cy = x - camera[i][0], y - camera[i][1]
                if piste_touchee(pistes, i, (cx, cy)) is piste:
                    points.append({"t": round(ref["images"][i]["t"], 2), "x": round(x, 1), "y": round(y, 1)})
                    break
            else:
                continue
            break
        else:
            sys.exit(f"aucun point ne désigne la piste {n} seule")
    return points


def courbe(ref: dict, choix: dict, largeur: int, hauteur: int, max_s: float | None = None):
    """La hauteur des hanches du sauteur choisi (mouvement de la caméra retiré) sur la vidéo ou ses `max_s` premières
    secondes, ses vols sur fond ocre."""
    import cv2

    img = np.full((hauteur, largeur, 3), 30, np.uint8)
    t_fin = max(min(ref["images"][-1]["t"], max_s or float("inf")), 1e-6)
    pts = []
    for im, k in zip(ref["images"], choix["sauteur"]):
        if k is None or im["t"] > t_fin:
            continue
        p = np.array(im["personnes"][k]["points"], float)
        y = (p[11, 1] + p[12, 1]) / 2 - im["camera"][1]
        pts.append((im["t"], y))
    for v in [v for v in choix["vols"] if v["debut_s"] <= t_fin]:
        x1, x2 = int(v["debut_s"] / t_fin * (largeur - 1)), int(min(v["fin_s"], t_fin) / t_fin * (largeur - 1))
        cv2.rectangle(img, (x1, 0), (x2, hauteur - 1), (60, 90, 110), -1)
    if pts:
        ys = np.array([y for _, y in pts])
        bas, haut = np.percentile(ys, 99), np.percentile(ys, 1)
        etendue = max(bas - haut, 1.0)
        trace = [
            (int(t / t_fin * (largeur - 1)), int(np.clip((y - haut) / etendue, 0, 1) * (hauteur - 12) + 6)) for t, y in pts
        ]
        for a, b in zip(trace, trace[1:]):
            cv2.line(img, a, b, ROUGE, 1)
    cv2.putText(img, f"vols : {len(choix['vols'])}   vu : {choix['sauteur_vu']:.0%}", (6, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45, JAUNE, 1)
    return img


def images_aux_instants(lecteur, instants: list[float], ref: dict):
    """Les images de la vidéo aux instants donnés (croissants), lues dans l'ordre comme le fait la référence
    (reference.analyser_video) : les vidéos de téléphone ont souvent une cadence variable, et un saut direct à un instant
    (CAP_PROP_POS_MSEC) tombe alors sur une autre image que celle que la référence a analysée. Une image manquante est noire."""
    import cv2

    noire = np.zeros((int(ref.get("hauteur") or 720), int(ref.get("largeur") or 1280), 3), np.uint8)
    fini = False
    for t in instants:
        image = None
        while not fini:
            if not lecteur.grab():
                fini = True
                break
            # Les instants de la référence sont ceux de CAP_PROP_POS_MSEC, arrondis : une demi-milliseconde de marge.
            if lecteur.get(cv2.CAP_PROP_POS_MSEC) / 1000 >= t - 0.0015:
                ok, image = lecteur.retrieve()
                image = image if ok else None
                break
        yield noire.copy() if image is None else image


def planche(
    video: Path,
    ref: dict,
    choix: dict,
    numeros: list[dict[int, int]],
    n: int,
    titre: str,
    max_s: float | None = None,
    colonnes: int = 4,
    largeur_case: int = 480,
):
    """L'image de la planche (tableau numpy BGR) ; `numeros` : pistes_par_image."""
    import cv2

    # Décodage logiciel, écrit : sans cela, le lecteur de secours d'OpenCV sous Windows (MSMF) prend le matériel (#81).
    lecteur = cv2.VideoCapture(str(video), cv2.CAP_ANY, [cv2.CAP_PROP_HW_ACCELERATION, cv2.VIDEO_ACCELERATION_NONE])
    if not lecteur.isOpened():
        raise OSError(f"vidéo illisible : {video.name}")
    cases = []
    choisies = instants_planche(ref, n, max_s)
    for i, image in zip(choisies, images_aux_instants(lecteur, [ref["images"][i]["t"] for i in choisies], ref)):
        im = ref["images"][i]
        epais = max(2, image.shape[0] // 300)
        for k, p in enumerate(im["personnes"]):
            x1, y1, x2, y2 = (int(v) for v in p["boite"])
            choisi = choix["sauteur"][i] == k
            cv2.rectangle(image, (x1, y1), (x2, y2), ROUGE if choisi else GRIS, epais * (2 if choisi else 1))
            cv2.putText(
                image, str(numeros[i].get(k, "x")), (x1, max(0, y1 - 4)), cv2.FONT_HERSHEY_SIMPLEX, image.shape[0] / 700, ROUGE if choisi else GRIS, epais
            )
        echelle = largeur_case / image.shape[1]
        case = cv2.resize(image, (largeur_case, int(image.shape[0] * echelle)))
        etat = "sauteur" if choix["sauteur"][i] is not None else "perdu"
        cv2.putText(case, f"{im['t']:.1f} s  {etat}", (6, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.55, JAUNE, 2)
        cases.append(case)
    lecteur.release()
    h = max(c.shape[0] for c in cases)
    cases = [cv2.copyMakeBorder(c, 0, h - c.shape[0], 0, 0, cv2.BORDER_CONSTANT) for c in cases]
    while len(cases) % colonnes:
        cases.append(np.zeros_like(cases[0]))
    lignes = [np.hstack(cases[r : r + colonnes]) for r in range(0, len(cases), colonnes)]
    grille = np.vstack(lignes)
    bandeau = np.full((28, grille.shape[1], 3), 0, np.uint8)
    cv2.putText(bandeau, titre, (6, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)
    return np.vstack([bandeau, grille, courbe(ref, choix, grille.shape[1], 120, max_s)])


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--jeu", type=Path, required=True, help="le jeu du banc (JSON hors du dépôt)")
    p.add_argument("--out", type=Path, required=True, help="dossier des planches, hors du dépôt")
    p.add_argument("--parties", help="parties du jeu, séparées par des virgules (toutes)")
    p.add_argument("--ids", help="vidéos, séparées par des virgules (jugées et de réglage)")
    p.add_argument("--instants", type=int, default=16, help="images par planche (16)")
    p.add_argument("--toute", action="store_true", help="toute la vidéo, même quand le banc n'en juge que le début (max_s)")
    p.add_argument("--auto", action="store_true", help="le choix automatique de la référence, sans les corrections du jeu")
    p.add_argument("--points", nargs=2, metavar=("ID", "PISTES"), help="écrit les points « sauteur » des pistes (12,40,57)")
    a = p.parse_args()

    from reference import deduire, lire_cache, lire_manifeste

    jeu = lire_jeu(a.jeu)
    parties = [x for x in jeu["parties"] if not a.parties or x["nom"] in a.parties.split(",")]
    voulus = set(a.ids.split(",")) if a.ids else None
    if a.points:
        voulus = {a.points[0]}
    a.out.mkdir(parents=True, exist_ok=True)
    for partie in parties:
        ids = [i for i in [*partie["ids"], *(partie.get("reglage") or [])] if voulus is None or i in voulus]
        if not ids:
            continue
        cadence = float(partie.get("cadence") or CADENCE_REFERENCE)
        manifeste = {l["id"]: l for l in lire_manifeste(Path(partie["base"]), ids)}
        for i in ids:
            ref = lire_cache(fichier_reference(partie, i), cadence, None)
            if ref is None:
                print(f"[planche] {partie['nom']} {i} : pas de référence à {cadence:g} i/s", flush=True)
                continue
            indication = None if a.auto else (partie.get("sauteurs") or {}).get(i)
            if indication and indication.get("inutilisable"):
                print(f"[planche] {partie['nom']} {i} : référence inutilisable ({indication['inutilisable']}), choix automatique montré", flush=True)
                indication = None
            if a.points:
                exclusions = {"exclure": (indication or {}).get("exclure")}
                print(json.dumps(points_des_pistes(ref, exclusions, [int(n) for n in a.points[1].split(",")])))
                return
            try:
                choix = deduire(ref, indication=indication)
                numeros, _ = pistes_par_image(ref, indication)
            except ValueError as e:
                print(f"[planche] {partie['nom']} {i} : correction à revoir : {e}", flush=True)
                continue
            role = "jugée" if i in partie["ids"] else "réglage"
            titre = f"{partie['nom']} {i} ({role}) : sauteur {'corrigé' if indication else 'automatique'}"
            if partie.get("max_s") and not a.toute:
                titre += f", {partie['max_s']:g} premières s (jugées par le banc)"
            import cv2

            chemin = a.out / partie["nom"] / f"{i}.jpg"
            chemin.parent.mkdir(parents=True, exist_ok=True)
            try:
                max_s = None if a.toute else partie.get("max_s")
                image = planche(Path(manifeste[i]["chemin"]), ref, choix, numeros, a.instants, titre, max_s)
            except OSError as e:
                print(f"[planche] {partie['nom']} {i} : {e}", flush=True)
                continue
            # imencode puis write_bytes : cv2.imwrite échoue sans rien dire sur un chemin non ASCII sous Windows.
            ok, tampon = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if not ok:
                print(f"[planche] {partie['nom']} {i} : image non encodée", flush=True)
                continue
            chemin.write_bytes(tampon.tobytes())
            print(f"[planche] {partie['nom']} {i} : vu {choix['sauteur_vu']:.0%}, {len(choix['vols'])} vol(s)", flush=True)


if __name__ == "__main__":
    main()
