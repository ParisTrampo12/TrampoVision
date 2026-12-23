"""Suivi de la factory au format de photo-factory (#20), pour la page Factory du tableau de bord de Nicolas.

Ce module ne fait que construire le contenu des fichiers ; `factory.py publier` les écrit dans un clone du dépôt PRIVÉ de suivi
(config « publication ») et les pousse. Jamais dans ce fork public. Le format est celui que lit déjà le collecteur de la page :

    tester/leaderboard.md   le classement du problème courant ; l'en-tête porte son hash (le jeu du banc et ses poids)
    tester/scores.jsonl     une ligne par mesure jugée (expériences, prod, dernier retenu avant la factory)
    clock/log.jsonl         le journal des bancs et des nuits
    clock/stopped           présent quand la factory est suspendue (fichier « arret » des données)

Chaque mesure porte aussi son temps (#25) : le mode (« tel » ou « serveur »), les secondes de calcul par seconde de vidéo sur
le serveur du banc, et l'attente estimée sur téléphone pour une minute de vidéo (vide tant que le facteur serveur → téléphone
du moteur n'est pas mesuré). Le temps ne compte pas dans le score ni dans le classement.

Ici le score est sur 100 et **plus haut = mieux** (la factory photo, elle, mesure une erreur). Rien d'autre que des scores, des
noms d'expériences (titres d'issues, déjà publics), des commits et des dates : ni vidéo, ni image, ni nom, ni chemin local.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

# Les composantes du banc, dans l'ordre de tools/reference/banc.py (colonnes du classement).
COMPOSANTES = ("suivi", "pas_autre", "vols", "tours", "figures", "temps_vol")
# Celles du F1 des figures nommées (#53, figures.mesurer).
COMPOSANTES_FIGURES = ("rappel", "precision", "top3", "sauts", "avec_salto", "avec_vrille")
# Un chemin dans un message d'erreur ne sort pas du serveur.
# Un chemin Windows peut contenir des espaces (dossier utilisateur) : tout ce qui suit le lecteur est masqué, jusqu'à la fin de
# la ligne ou un guillemet. Un chemin Unix s'arrête au premier blanc ; une URL (« https://… ») n'est pas un chemin.
CHEMIN = re.compile(r"(?:(?<![\w])[A-Za-z]:[\\/]|\\\\)[^\n\"'`»]*|(?<![\w.:/])/(?:[\w.-]+/)+[^\s\"'`»)]*")


def probleme(score: dict) -> str:
    """Le hash du problème d'une mesure : le jeu du banc et les poids de ses composantes. Deux mesures de même hash sont
    comparables ; un jeu corrigé (nouveau jeu daté) ou des poids changés font un nouveau problème."""
    cle = json.dumps({"jeu": score.get("jeu") or "", "poids": score.get("poids") or {}}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(cle.encode("utf-8")).hexdigest()[:12]


def sans_chemin(texte: str | None) -> str:
    return CHEMIN.sub("<chemin>", texte or "")


def iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def mesure(experience: str, modele: str, quoi: str, score: dict, at: str, dataset: str | None = None) -> dict:
    """Une ligne de tester/scores.jsonl pour un score.json du banc."""
    return {
        "at": at,
        "experiment": experience,
        "model": modele,
        "ok": True,
        "value": score["score"],
        "n": score.get("videos"),
        "groups": {
            "composante": {k: v for k, v in (score.get("composantes") or {}).items()},
            **({"temps": score["temps"]} if score.get("temps") else {}),
        },
        "mode": "serveur" if score.get("etage") else score.get("mode") or "tel",
        "compute_per_s": (score.get("rapport_temps") or {}).get("mediane") if score.get("etage") else score.get("calcul_par_s_video"),
        "phone_wait_s": (score.get("attente_tel") or {}).get("attente_s"),
        "check": None,
        "problem": probleme(score),
        "dataset": dataset or score.get("jeu"),
        "what": sans_chemin(quoi),
    }


def echec(experience: str, modele: str, quoi: str, at: str, raison: str) -> dict:
    return {
        "at": at,
        "experiment": experience,
        "model": modele,
        "ok": False,
        "value": None,
        "n": None,
        "groups": {},
        "check": sans_chemin(raison),
        "problem": None,
        "dataset": None,
        "what": sans_chemin(quoi),
    }


def scores_jsonl(mesures: list[dict]) -> str:
    return "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in sorted(mesures, key=lambda m: str(m.get("at") or "")))


def leaderboard(mesures: list[dict], courant: str) -> str:
    """Le classement du problème courant, meilleur score en tête (plus haut = mieux)."""
    retenues = [m for m in mesures if m.get("ok") and m.get("problem") == courant and isinstance(m.get("value"), (int, float))]
    autres = sum(1 for m in mesures if m.get("ok") and m.get("problem") != courant)
    retenues.sort(key=lambda m: (-m["value"], str(m.get("at") or "")))
    nouvelles = any("top3" in ((m.get("groups") or {}).get("composante") or {}) for m in retenues)
    colonnes, quoi = (COMPOSANTES_FIGURES, "F1 des figures nommées, sur 100") if nouvelles else (COMPOSANTES, "score du banc sur 100")
    lignes = [
        "# Leaderboard",
        "",
        f"problem `{courant}`. Higher is better ({quoi}). {autres} score lines at other hashes not shown.",
        "",
        "| # | model | what | value | " + " | ".join(colonnes) + " | mode | calcul s/s vidéo | attente tel 1 min (s) | n | dataset | at |",
        "|---|---|---|---|" + "---|" * len(colonnes) + "---|---|---|---|---|---|",
    ]
    for rang, m in enumerate(retenues, 1):
        comp = (m.get("groups") or {}).get("composante") or {}
        cellules = [
            str(rang),
            f"{m['experiment']}/{m['model']}",
            (m.get("what") or "").replace("|", "/"),
            f"{m['value']:g}",
            *("" if comp.get(k) is None else f"{comp[k]:g}" for k in colonnes),
            m.get("mode") or "tel",
            "" if m.get("compute_per_s") is None else f"{m['compute_per_s']:g}",
            "" if m.get("phone_wait_s") is None else str(m["phone_wait_s"]),
            "" if m.get("n") is None else str(m["n"]),
            m.get("dataset") or "",
            m.get("at") or "",
        ]
        lignes.append("| " + " | ".join(cellules) + " |")
    return "\n".join(lignes) + "\n"


def journal_banc(resultat: dict, titre: str, texte: str, fin: datetime) -> dict:
    """L'entrée de clock/log.jsonl d'un banc (`texte` : son résumé, factory.resume) ; « at » en est le début (fin moins la
    durée), comme dans photo-factory."""
    duree_s = int(resultat.get("duree_min") or 0) * 60
    if resultat.get("echec"):
        issue_ = "échec"
    elif resultat.get("hors_experience"):
        issue_ = "repasse"
    else:
        issue_ = "retenue" if resultat["decision"]["retenue"] else "non retenue"
    return {
        "at": iso(datetime.fromtimestamp(fin.timestamp() - duree_s, timezone.utc)),
        "run": "banc",
        "experiment": f"#{resultat['issue']}",
        "model": str(resultat.get("commit") or "")[:7],
        "kind": str(resultat.get("etage") or ""),
        "outcome": issue_,
        "duration_s": duree_s,
        "entry": sans_chemin(f"{titre} : {texte}")[:400],
    }


def journal_nuit(debut: datetime, fin: datetime, bilan: str) -> dict:
    return {
        "at": iso(debut),
        "run": "nuit",
        "outcome": "ok",
        "duration_s": max(0, int((fin - debut).total_seconds())),
        "entry": sans_chemin(bilan)[:400],
    }
