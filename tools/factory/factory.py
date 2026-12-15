"""Factory TrampoVision : la file des expériences, la règle qui en retient une, et le compte rendu du matin.

Une expérience est une issue ouverte du dépôt avec les labels `factory` et `claude:ok`, sans `statut:à-valider`, dont le corps
porte un bloc de réglages :

    ```factory
    branche: factory/choix-sauteur-aqa
    moteur: rtmpose-humanart
    relecture: oui
    ```

`branche` est la branche du dépôt qui porte le code à essayer (`main` si absente) ; `moteur` et `relecture` sont ceux de
`make banc` (rtmpose-humanart et oui si absents). L'expérience est prête quand la branche existe sur GitHub. La nuit,
tools/factory/nuit.ps1 la passe au banc (tools/reference/banc.py) contre le dernier retenu, puis ce script décide et écrit
une ligne de score dans l'issue : l'écart avec le dernier retenu (qui décide) et avec la version en prod (config `prod`, le
progrès réel). La factory ne fusionne rien : l'issue passe en `statut:à-valider`.

    python factory.py file --config <config.json>                 la prochaine expérience prête (JSON), ou rien
    python factory.py debut --config <config.json> --issue N        l'issue passe en statut:en-cours
    python factory.py fin --config <config.json> --issue N --sortie <dossier> --commit <sha> [--memoire-go X] [--duree-min M]
    python factory.py rapport --config <config.json>              écrit dans les issues les lignes pas encore écrites
    python factory.py publier --config <config.json> [--nuit-debut ISO --bilan TEXTE] [--sans-pousser]
                                                                  le suivi au format photo-factory, dans le dépôt PRIVÉ (#20)
    python factory.py creneau --config <config.json> [--maintenant ISO]
                                                                  le créneau en cours ou le prochain (JSON, #24)
    python factory.py accorder --config <config.json> --issue N --commit <sha>
                                                                  le relecteur accorde une proposition du researcher (#39)

Le researcher, qui remplit la file quand elle se vide, est tools/factory/recherche.py (#39).

La configuration et tous les résultats sont hors du dépôt (fork public) : voir tools/factory/README.md.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import accords  # noqa: E402
import suivi  # noqa: E402

# Règle de la décision du 10/12 (ParisTrampo12/TrampoVision#13) : une expérience est retenue si elle gagne au moins 2 points
# sur le dernier retenu, sans qu'aucune composante recule de plus de 0,05. Moins de 2 points ne départagent pas deux versions
# (bruit du jeu, tools/reference/README.md).
GAIN_MIN = 2.0
RECUL_MAX = 0.05
# Le temps de calcul dans la règle (15/12, #50) : variation de la médiane, sur les vidéos du jeu, du rapport temps d'analyse /
# durée de la vidéo, contre le dernier retenu. Mesuré sur le serveur du banc, pas sur iPhone.
RALENTI_MAX = 20.0  # % : au-delà, une expérience n'est pas retenue, même avec +2 points
ACCELERE_MIN = 20.0  # % : ce que doit gagner une expérience `but: vitesse` (10 % était dans le bruit du poste)
PERTE_VITESSE_MAX = 0.5  # points qu'une expérience `but: vitesse` peut perdre, contre le meilleur score atteint par un retenu

LABEL_FILE = "factory"
LABEL_OK = "claude:ok"
LABEL_EN_COURS = "statut:en-cours"
LABEL_A_VALIDER = "statut:à-valider"
LABEL_RECHERCHE = "recherche"  # issue ouverte par le researcher (#39, recherche.py)

DEFAUTS = {"branche": "main", "moteur": "rtmpose-humanart", "relecture": "oui", "mode": "tel", "but": "justesse"}
# Où tourne le calcul de l'expérience (#25, docs/attente-telephone.md) : affiché avec son temps, jamais un critère de décision.
MODES = ("tel", "serveur")
# Ce que vise l'expérience, donc la règle qui la juge (#50) : le score, ou le temps de calcul à score égal.
BUTS = ("justesse", "vitesse")
OUI = {"oui", "on", "1", "true", "vrai"}
NON = {"non", "off", "0", "false", "faux"}
# Une branche et un moteur passent sur une ligne de commande : rien d'autre que ces caractères.
SUR = re.compile(r"^[A-Za-z0-9._/-]+$")


def lire_spec(corps: str) -> dict | None:
    """Les réglages du bloc ```factory du corps d'une issue, complétés par les défauts ; None sans bloc. Une valeur invalide
    lève ValueError (l'expérience est signalée, pas lancée)."""
    m = re.search(r"```factory[ \t]*\r?\n(.*?)```", corps or "", re.S)
    if not m:
        return None
    spec = dict(DEFAUTS)
    for ligne in m.group(1).splitlines():
        ligne = ligne.split("#", 1)[0].strip()
        if not ligne:
            continue
        cle, sep, valeur = ligne.partition(":")
        cle, valeur = cle.strip().lower(), valeur.strip()
        if not sep or cle not in DEFAUTS:
            raise ValueError(f"ligne inconnue dans le bloc factory : « {ligne} »")
        spec[cle] = valeur
    for cle in ("branche", "moteur"):
        if not SUR.match(spec[cle]) or spec[cle].startswith("-") or ".." in spec[cle]:
            raise ValueError(f"{cle} invalide : « {spec[cle]} »")
    relecture = spec["relecture"].lower()
    if relecture not in OUI | NON:
        raise ValueError(f"relecture : oui ou non, pas « {spec['relecture']} »")
    spec["relecture"] = relecture in OUI
    spec["mode"] = spec["mode"].lower()
    if spec["mode"] not in MODES:
        raise ValueError(f"mode : tel ou serveur, pas « {spec['mode']} »")
    spec["but"] = spec["but"].lower()
    if spec["but"] not in BUTS:
        raise ValueError(f"but : justesse ou vitesse, pas « {spec['but']} »")
    return spec


def temps_par_video(score: dict | None) -> dict[tuple, float]:
    """Le rapport temps d'analyse / durée de la vidéo de chaque vidéo chronométrée d'un score.json, par (partie, id)."""
    return {
        (p.get("nom"), l.get("id")): l["temps"]["analyse"]
        for p in (score or {}).get("parties") or []
        for l in p.get("lignes") or []
        if (l.get("temps") or {}).get("analyse") is not None
    }


def rapport_temps(score: dict | None) -> dict | None:
    """Médiane et pire, sur les vidéos, du rapport temps d'analyse / durée de la vidéo : celui de score.json (`rapport_temps`,
    écrit par banc.py), ou recalculé du détail par vidéo d'un banc d'avant #50. None sans temps par vidéo."""
    if (score or {}).get("rapport_temps"):
        return score["rapport_temps"]
    rapports = list(temps_par_video(score).values())
    if not rapports:
        return None
    return {"mediane": round(statistics.median(rapports), 2), "pire": max(rapports), "videos": len(rapports)}


def variation_temps(nouveau: dict, contre: dict | None) -> float | None:
    """De combien la médiane du rapport de temps change, en % (positif : plus lent), sur les vidéos chronométrées des deux
    côtés : une vidéo lente analysée par une seule des deux versions ne doit pas passer pour un écart de vitesse. None sans
    vidéo commune."""
    avant, apres = temps_par_video(contre), temps_par_video(nouveau)
    communes = avant.keys() & apres.keys()
    reference = statistics.median(avant[v] for v in communes) if communes else 0
    if not reference:
        return None
    return (statistics.median(apres[v] for v in communes) / reference - 1) * 100


def decider(
    nouveau: dict,
    contre: dict | None,
    gain_min: float = GAIN_MIN,
    recul_max: float = RECUL_MAX,
    but: str = "justesse",
    meilleur: float | None = None,
) -> dict:
    """Retenue ou non, contre le score.json du dernier retenu (`contre`). Sans dernier retenu, la première mesure est retenue.
    Une composante du dernier retenu absente de la nouvelle mesure compte comme un recul : elle ne peut pas être vérifiée.
    Le temps de calcul (#50) : une expérience ordinaire ne ralentit pas la médiane de plus de RALENTI_MAX ; une expérience
    `but: vitesse` l'accélère d'au moins ACCELERE_MIN sans perdre plus de PERTE_VITESSE_MAX point sur le
    `meilleur` score atteint par un retenu (à défaut, celui du dernier) : d'une expérience de vitesse à l'autre, les pertes ne
    se cumulent pas."""
    if contre is None:
        return {"retenue": True, "ecart": None, "reculs": [], "raison": "première mesure"}
    ecart = round(nouveau["score"] - contre["score"], 1)
    if contre.get("jeu") != nouveau.get("jeu"):
        # Deux juges différents : l'écart ne dit rien du code. Changer de jeu, c'est changer aussi le dernier retenu.
        raison = f"jugé sur le jeu {nouveau.get('jeu')}, le dernier retenu sur {contre.get('jeu')} : pas comparable"
        return {"retenue": False, "ecart": ecart, "reculs": [], "raison": raison}
    reculs = []
    for cle, avant in (contre.get("composantes") or {}).items():
        apres = (nouveau.get("composantes") or {}).get(cle)
        if apres is None:
            reculs.append({"composante": cle, "avant": avant, "apres": None})
        elif avant - apres > recul_max + 1e-9:
            reculs.append({"composante": cle, "avant": avant, "apres": apres})
    variation = variation_temps(nouveau, contre)
    temps = "temps de calcul non comparé (mesure absente)" if variation is None else f"temps de calcul médian {variation:+.1f} %"
    retenue = False
    if reculs:
        raison = "recul de " + ", ".join(r["composante"] for r in reculs)
    elif but == "vitesse":
        sommet = max(contre["score"], meilleur or 0)
        perte = round(sommet - nouveau["score"], 1)
        if perte > PERTE_VITESSE_MAX + 1e-9:
            raison = f"perte de {perte:.1f} point(s) sur le meilleur score ({sommet}), {PERTE_VITESSE_MAX:g} au plus pour une expérience de vitesse"
        elif variation is None:
            raison = temps
        elif variation > -ACCELERE_MIN + 1e-9:
            raison = f"{temps}, il faut au moins {ACCELERE_MIN:g} % de moins"
        else:
            retenue, raison = True, f"{temps}, score {ecart:+.1f}, aucune composante en recul de plus de {recul_max:g}"
    elif ecart < gain_min - 1e-9:
        raison = f"gain {ecart:+.1f} < {gain_min:g} points"
    elif variation is not None and variation > RALENTI_MAX + 1e-9:
        raison = f"gain {ecart:+.1f} points mais {temps}, {RALENTI_MAX:g} % de plus au maximum"
    else:
        retenue, raison = True, f"gain {ecart:+.1f} points, aucune composante en recul de plus de {recul_max:g}, {temps}"
    variation = None if variation is None else round(variation, 1)
    return {"retenue": retenue, "ecart": ecart, "reculs": reculs, "raison": raison, "variation_temps": variation}


def contre_prod(nouveau: dict, prod: dict | None) -> dict | None:
    """L'écart avec la version en prod (décision du 10/12, #13 : le moteur par défaut de l'appli, mediapipe), mesurée sur le même
    jeu : le progrès réel, à côté de l'écart avec le dernier retenu qui, lui, décide. Sans mesure de la prod, None ; sur un autre
    jeu, pas d'écart (deux juges différents)."""
    if not isinstance(prod, dict) or not isinstance(prod.get("score"), (int, float)):
        return None
    comparable = prod.get("jeu") == nouveau.get("jeu")
    return {
        "score": prod["score"],
        "composantes": prod.get("composantes") or {},
        "ecart": round(nouveau["score"] - prod["score"], 1) if comparable else None,
        "jeu": prod.get("jeu"),
        "rapport_temps": rapport_temps(prod),
    }


def resume(resultat: dict) -> str:
    """Une ligne pour le compte rendu de la nuit : le score, contre le dernier retenu (le verdict) et contre la prod (le progrès réel)."""
    if resultat.get("echec"):
        return f"échec : {resultat['echec']}"
    if resultat.get("hors_experience"):
        return f"repasse après la pause : {resultat['hors_experience']}"
    s, c, d, p = resultat["score"], resultat.get("contre"), resultat["decision"], resultat.get("prod")
    texte = f"{s['score']}/100"
    texte += f", {d['ecart']:+.1f} contre le dernier retenu ({c['score']})" if c else ""
    texte += f" : {'retenue' if d['retenue'] else 'non retenue'} ({d['raison']})"
    if p:
        texte += f" ; {p['ecart']:+.1f} contre la prod ({p['score']})" if p["ecart"] is not None else f" ; prod mesurée sur un autre jeu ({p['jeu']})"
    return texte


def en_minutes(secondes: float) -> str:
    """« 45 s », « 1 min », « 62 min » (arrondi à la minute au-delà de 2 min)."""
    if secondes < 120:
        return "1 min" if secondes == 60 else f"{round(secondes)} s"
    return f"{round(secondes / 60)} min"


def ligne_temps(resultat: dict) -> str | None:
    """Le rapport temps d'analyse / durée de la vidéo (#50) : médiane et pire, pour l'expérience, le dernier retenu et la prod."""
    if not rapport_temps(resultat["score"]):
        return None
    mesures = [("cette expérience", resultat["score"]), ("dernier retenu", resultat.get("contre")), ("prod", resultat.get("prod"))]
    textes = []
    for nom, mesure in mesures:
        if mesure:
            r = rapport_temps(mesure)
            textes.append(f"{nom} {r['mediane']:g} (pire {r['pire']:g})" if r else f"{nom} non mesuré")
    return (
        "Temps d'analyse / durée de la vidéo, médiane des vidéos : " + ", ".join(textes)
        + ". Mesuré sur le serveur du banc, pas sur iPhone : un repère, pas l'attente réelle."
    )


def ligne_score(resultat: dict) -> str:
    """Le commentaire du matin dans l'issue : score, écart, composantes, verdict. Rien que des agrégats : ni id de vidéo, ni
    chemin, ni nom (le fork est public)."""
    s, c, d, p = resultat["score"], resultat.get("contre"), resultat["decision"], resultat.get("prod")
    verdict = "**retenue**" if d["retenue"] else "non retenue"
    texte = [
        f"**Factory, créneau du {resultat['nuit']}** : score **{s['score']}/100**"
        + (f" contre {c['score']} (dernier retenu{', #' + str(c['issue']) if c.get('issue') else ''}), écart {d['ecart']:+.1f}" if c else "")
        + f" : {verdict} ({d['raison']}).",
        "",
    ]
    if p:
        texte += [
            (
                f"Contre la version en prod (mediapipe, {p['score']}/100 sur le même jeu) : **{p['ecart']:+.1f}**, le progrès réel ;"
                " le verdict, lui, se prend contre le dernier retenu "
                + ("(`but: vitesse` : plus rapide à score égal)." if resultat.get("but") == "vitesse" else "(+2 points au moins, pour ne pas reculer).")
            )
            if p["ecart"] is not None
            else f"Version en prod mesurée sur un autre jeu ({p['jeu']}) : pas d'écart."
        ]
        texte += [""]
    texte += [
        f"Commit `{resultat['commit'][:7]}`, moteur {resultat['moteur']}" + (" + relecture des vols" if resultat["relecture"] else "")
        + f", {s['analysees']}/{s['videos']} vidéos analysées"
        + (f", {s['calcul_par_s_video']} s de calcul par s de vidéo" if s.get("calcul_par_s_video") else "")
        + f", mode {s.get('mode') or 'tel'}"
        + (
            f" (attente estimée sur tel : {en_minutes(s['attente_tel']['attente_s'])} pour {en_minutes(s['attente_tel']['video_type_s'])} de vidéo)"
            if s.get("attente_tel")
            else ""
        )
        + (f", {resultat['duree_min']} min" if resultat.get("duree_min") else "")
        + (f", mémoire {resultat['memoire_go']} Go au plus" if resultat.get("memoire_go") else "")
        + ".",
        *(["", temps] if (temps := ligne_temps(resultat)) else []),
        "",
        "| composante | mesure | dernier retenu |" + (" prod |" if p else ""),
        "|---|---|---|" + ("---|" if p else ""),
    ]
    avant = (c or {}).get("composantes") or {}
    enprod = (p or {}).get("composantes") or {}
    for cle in dict.fromkeys([*s["composantes"], *avant]):
        apres = s["composantes"].get(cle)
        ligne = f"| {cle} | {'' if apres is None else f'{apres:.3f}'} | {'' if cle not in avant else f'{avant[cle]:.3f}'} |"
        if p:
            ligne += f" {'' if cle not in enprod else f'{enprod[cle]:.3f}'} |"
        texte.append(ligne)
    if resultat.get("hors_lignee"):
        texte += ["", "Attention : ce commit ne contient pas le dernier retenu ; l'écart mêle les deux changements."]
    texte += ["", "La factory ne fusionne rien : à valider (`statut:à-valider`). Détail par vidéo hors du dépôt."]
    return "\n".join(texte)


# --- état hors du dépôt ------------------------------------------------------------------------------------------------


def lire_config(chemin: Path) -> dict:
    config = json.loads(chemin.read_text(encoding="utf-8"))
    for cle in ("depot", "donnees"):
        if not config.get(cle):
            sys.exit(f"config : « {cle} » manque")
    config["donnees"] = Path(config["donnees"])
    config["donnees"].mkdir(parents=True, exist_ok=True)
    return config


def lire_json(chemin: Path, defaut):
    return json.loads(chemin.read_text(encoding="utf-8")) if chemin.exists() else defaut


def ecrire_json(chemin: Path, valeur) -> None:
    tmp = chemin.with_suffix(".tmp")
    tmp.write_text(json.dumps(valeur, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(chemin)


def champion(config: dict) -> dict | None:
    """Le dernier retenu : {score_json, commit, issue, meilleur}, `meilleur` étant le plus haut score des retenus jusqu'à lui
    (absent avant le 15/12 : le sien, chaque retenu ayant alors battu le précédent). Au départ, celui de la config (`champion_initial`)."""
    etat = lire_json(config["donnees"] / "champion.json", None)
    if etat is None and config.get("champion_initial"):
        etat = {"score_json": config["champion_initial"], "commit": None, "issue": None}
    return etat


# En tâche planifiée, personne ne répond à une demande d'identifiants : git et gh échouent au lieu d'attendre, et une commande
# ne dure jamais plus de 5 min.
SANS_INVITE = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GH_PROMPT_DISABLED": "1"}
DELAI_S = 300


def lancer(cmd: list[str], entree: str | None = None, delai: int = DELAI_S) -> tuple[int, str, str]:
    """(code, sortie, erreurs) d'une commande, sorties dans des fichiers et non des tubes : un petit-enfant resté en vie
    (git-remote-https, gestionnaire d'identifiants) ne peut pas bloquer la lecture. Au-delà du délai, tout l'arbre de
    processus est tué et TimeoutError est levée."""
    with tempfile.TemporaryFile() as e, tempfile.TemporaryFile() as o, tempfile.TemporaryFile() as r:
        if entree is not None:
            e.write(entree.encode("utf-8"))
            e.seek(0)
        p = subprocess.Popen(cmd, stdin=e if entree is not None else subprocess.DEVNULL, stdout=o, stderr=r, env={**os.environ, **SANS_INVITE})
        try:
            p.wait(timeout=delai)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, check=False)
            p.kill()
            p.wait()
            raise TimeoutError(f"pas de réponse en {delai} s") from None
        o.seek(0)
        r.seek(0)
        return p.returncode, o.read().decode("utf-8", "replace"), r.read().decode("utf-8", "replace")


def gh(*args: str, entree: str | None = None) -> str:
    quoi = f"gh {args[0]} {args[1] if len(args) > 1 else ''}"
    try:
        code, sortie, erreurs = lancer(["gh", *args], entree)
    except TimeoutError as e:
        raise RuntimeError(f"{quoi} : {e}") from None
    if code:
        raise RuntimeError(f"{quoi} : {erreurs.strip()}")
    return sortie


def branche_existe(depot: str, branche: str) -> str | None:
    """Le commit de la branche sur GitHub, ou None."""
    fin = subprocess.run(
        ["git", "ls-remote", f"https://github.com/{depot}.git", f"refs/heads/{branche}"],
        capture_output=True,
        text=True,
        check=False,
    )
    return fin.stdout.split()[0] if fin.returncode == 0 and fin.stdout.strip() else None


def candidates(issues: list[dict]) -> tuple[list[dict], list[dict]]:
    """Les issues de la file, par numéro : (expériences à examiner, signalements). Une issue déjà passée au banc sur le même
    commit n'est pas relancée : `cmd_file` le vérifie une fois le commit de sa branche connu."""
    pretes, signalees = [], []
    for issue in sorted(issues, key=lambda i: i["number"]):
        labels = {l["name"] for l in issue.get("labels") or []}
        if LABEL_OK not in labels or LABEL_A_VALIDER in labels:
            continue
        try:
            spec = lire_spec(issue.get("body") or "")
        except ValueError as e:
            signalees.append({"issue": issue["number"], "titre": issue["title"], "raison": str(e)})
            continue
        if spec is None:
            signalees.append({"issue": issue["number"], "titre": issue["title"], "raison": "pas de bloc ```factory"})
            continue
        pretes.append({"issue": issue["number"], "titre": issue["title"], **spec})
    return pretes, signalees


def refus_relecture(config: dict, issue: dict, commit: str | None, lus: list[dict] | None = None) -> str | None:
    """Researcher actif sans `file_auto` : une expérience n'entre en file qu'avec un accord du relecteur pour le commit exact
    de sa branche (tools/factory/accords.py). Toutes les expériences, pas seulement celles du label `recherche` : la passe
    utilise le même compte GitHub que les humains, elle pourrait ouvrir une issue sans ce label ou pousser sur une autre
    branche, et une page web piégée pourrait le lui faire faire (#39). None : acceptée ; sinon la raison de l'attente."""
    if not accords.exige(config, {l["name"] for l in issue.get("labels") or []}):
        return None
    if accords.accorde(config, issue["number"], commit, lus):
        return None
    court = (commit or "?")[:7]
    return f"à relire par {accords.relecteur(config)} (factory.py accorder, commit {court})"


def cmd_file(config: dict) -> None:
    champ = champion(config)
    if champ and not Path(champ["score_json"]).exists():
        # Rien ne se lance sans le dernier retenu : la mesure serait jugée contre rien.
        sys.exit(f"dernier retenu introuvable : {champ['score_json']}")
    sortie = json.loads(
        gh("issue", "list", "-R", config["depot"], "--state", "open", "--label", LABEL_FILE, "--limit", "100", "--json", "number,title,body,labels")
    )
    faits = lire_json(config["donnees"] / "faits.json", {})
    if accords.exige(config):
        _passe_en_cours(config)  # nettoie une passe morte : sinon aucun accord ne compterait
    pretes, signalees = candidates(sortie)
    attente = list(signalees)
    par_numero = {i["number"]: i for i in sortie}
    lus = accords.lire(config)
    for exp in pretes:
        commit = branche_existe(config["depot"], exp["branche"])
        if not commit:
            attente.append({"issue": exp["issue"], "titre": exp["titre"], "raison": f"branche {exp['branche']} absente : à préparer"})
            continue
        refus = refus_relecture(config, par_numero[exp["issue"]], commit, lus)
        if refus:
            attente.append({"issue": exp["issue"], "titre": exp["titre"], "raison": refus})
            continue
        if f"{exp['issue']}@{commit}" in faits:
            continue
        print(json.dumps({**exp, "commit": commit, "attente": attente}, ensure_ascii=False))
        return
    print(json.dumps({"attente": attente}, ensure_ascii=False))


def cmd_accorder(config: dict, issue: int, commit: str, session=accords.session_relecteur, passe_en_cours=None) -> dict:
    """Le relecteur accorde une expérience : le commit qu'il a relu doit être celui de la branche sur GitHub. Pose aussi
    `claude:ok` (la file l'exige) et une ligne dans l'issue."""
    commit = (commit or "").strip().lower()
    if not accords.SHA.match(commit):
        raise accords.Refus("accorder : --commit attend l'empreinte complète du commit relu (40 caractères)")
    par = accords.relecteur(config)
    session(par)
    en_cours = passe_en_cours or _passe_en_cours
    with accords.verrou_accord(config):
        if en_cours(config):
            raise accords.Refus(f"accorder : {en_cours(config)} ; réessayer après sa fin")
        sortie = json.loads(gh("issue", "view", str(issue), "-R", config["depot"], "--json", "number,body,labels,state"))
        if sortie.get("state", "OPEN").upper() != "OPEN":
            raise accords.Refus(f"accorder : l'issue #{issue} est fermée")
        if LABEL_FILE not in {l["name"] for l in sortie.get("labels") or []}:
            raise accords.Refus(f"accorder : #{issue} n'est pas une expérience de la factory (label {LABEL_FILE})")
        spec = lire_spec(sortie.get("body") or "")
        if spec is None:
            raise accords.Refus(f"accorder : #{issue} n'a pas de bloc ```factory")
        actuel = branche_existe(config["depot"], spec["branche"])
        if not actuel:
            raise accords.Refus(f"accorder : branche {spec['branche']} absente de GitHub")
        if actuel != commit:
            raise accords.Refus(f"accorder : la branche {spec['branche']} est à {actuel[:7]}, pas au commit relu {commit[:7]} : relire à nouveau")
        if en_cours(config):  # une passe a pu partir pendant les appels à GitHub
            raise accords.Refus(f"accorder : {en_cours(config)} ; réessayer après sa fin")
        entree = accords.ajouter(config, issue, commit, spec["branche"], par)
    gh("issue", "edit", str(issue), "-R", config["depot"], "--add-label", LABEL_OK)
    gh("issue", "comment", str(issue), "-R", config["depot"], "--body", f"Relue et accordée par le relecteur : commit `{commit[:7]}` de `{spec['branche']}` (#39).")
    return entree


def _passe_en_cours(config: dict, maintenant: datetime | None = None) -> str | None:
    """Une passe de recherche tourne : sa description ; sinon None, après le nettoyage d'une passe morte
    (recherche.passe_vivante). Un accord pendant une passe serait indiscernable d'un faux."""
    import recherche

    return recherche.passe_vivante(config, maintenant)


def cmd_debut(config: dict, issue: int) -> None:
    gh("issue", "edit", str(issue), "-R", config["depot"], "--add-label", LABEL_EN_COURS)


POSTE_MAX = 3  # passages où une cause du poste (--poste) laisse repasser une expérience sans essai compté


def compter_poste(donnees: Path, cle: str) -> int:
    """Compte une nuit de plus où la cause tenait au poste pour cette expérience (issue@commit) et renvoie le total."""
    f = donnees / "essais-poste.json"
    compte = lire_json(f, {})
    compte[cle] = compte.get(cle, 0) + 1
    ecrire_json(f, compte)
    return compte[cle]


def cmd_fin(config: dict, a: argparse.Namespace) -> None:
    """Décide, met à jour le dernier retenu et range le résultat pour le rapport du matin. Un banc sans score.json (échec du
    code ou du poste) repasse une fois au passage suivant ; à la deuxième sur le même commit, il est rangé comme échec : le rapport
    le dit, et l'expérience n'est pas relancée sur ce commit. Jusque-là (et quand le dernier retenu est illisible), rien n'est
    rapporté ni retenu contre elle. Une cause qui tient au poste (`--poste` : mémoire manquante, analyse coupée sous la charge de
    la factory photo) ne compte pas parmi ces essais, POSTE_MAX nuits au plus sur le même commit : au-delà, la cause durable
    est traitée comme les autres (verdict sur le score, ou essai compté), pour qu'elle finisse au rapport (#22)."""
    donnees = config["donnees"]
    score_json = a.sortie / "score.json"
    champ = champion(config)
    contre = lire_json(Path(champ["score_json"]), None) if champ else None
    hors = a.hors_experience
    if champ and contre is None and not hors:
        # Sans le dernier retenu, la mesure serait retenue d'office (« première mesure ») : jamais.
        hors = f"dernier retenu illisible ({Path(champ['score_json']).name})"
    elif getattr(a, "poste", False) and hors and compter_poste(donnees, f"{a.issue}@{a.commit}") <= POSTE_MAX:
        pass  # le poste, pas l'expérience : ni essai compté, ni verdict (POSTE_MAX nuits au plus, puis le cas ordinaire)
    elif not score_json.exists():
        # Un banc sans score peut venir du poste (base absente, port pris, créneau dépassé) autant que du code : la première
        # fois, l'expérience repasse au passage suivant ; la deuxième sur le même commit, c'est un échec rapporté.
        essais = lire_json(donnees / "essais.json", {})
        cle = f"{a.issue}@{a.commit}"
        essais[cle] = essais.get(cle, 0) + 1
        ecrire_json(donnees / "essais.json", essais)
        if essais[cle] < 2:
            hors = hors or "le banc n'a pas écrit de score"
        else:
            hors = None
            a.cause = a.hors_experience or "le banc n'a pas écrit de score"
    maintenant = datetime.now(timezone.utc)
    resultat = {
        "issue": a.issue,
        "titre": a.titre,
        "commit": a.commit,
        "at": suivi.iso(maintenant),
        "nuit": a.nuit or datetime.now().strftime("%Y-%m-%d"),
        "sortie": str(a.sortie),
        "duree_min": a.duree_min,
        "memoire_go": a.memoire_go,
        "moteur": a.moteur,
        "relecture": a.relecture,
        "but": getattr(a, "but", None) or DEFAUTS["but"],
    }
    if hors:
        resultat["hors_experience"] = hors
        ecrire_json(a.sortie / "resultat.json", resultat)
        noter_journal(donnees, suivi.journal_banc(resultat, a.titre or f"#{a.issue}", resume(resultat), maintenant))
        try:
            gh("issue", "edit", str(a.issue), "-R", config["depot"], "--remove-label", LABEL_EN_COURS)
        except RuntimeError as e:
            print(f"[factory] issue {a.issue} : {e}", file=sys.stderr, flush=True)
        print(json.dumps({"issue": a.issue, "hors_experience": hors, "resume": resume(resultat)}, ensure_ascii=False))
        return
    if not score_json.exists():
        resultat["echec"] = f"{getattr(a, 'cause', None) or 'pas de score'}, deux bancs de suite (voir le journal de la factory)"
    else:
        score = json.loads(score_json.read_text(encoding="utf-8"))
        resultat["score"] = {k: score[k] for k in ("score", "composantes", "videos", "analysees", "calcul_par_s_video")}
        # Le temps par étape (#25) : affiché dans l'issue et au classement. Seule la médiane du rapport (#50) entre dans la décision.
        resultat["score"].update({k: score[k] for k in ("temps", "mode", "attente_tel") if score.get(k) is not None})
        resultat["score"]["rapport_temps"] = rapport_temps(score)
        resultat["contre"] = (
            {
                "score": contre["score"],
                "composantes": contre["composantes"],
                "issue": champ.get("issue"),
                "rapport_temps": rapport_temps(contre),
            }
            if contre
            else None
        )
        resultat["decision"] = decider(score, contre, but=resultat["but"], meilleur=champ.get("meilleur") if champ else None)
        # La version en prod (config « prod ») : un repère affiché, jamais un critère de décision.
        try:
            prod = lire_json(Path(config["prod"]), None) if config.get("prod") else None
        except (OSError, ValueError) as e:
            # Un repère illisible ne coûte pas la nuit : la ligne de score part sans lui.
            print(f"[factory] prod illisible : {e}", file=sys.stderr, flush=True)
            prod = None
        resultat["prod"] = contre_prod(score, prod)
        resultat["hors_lignee"] = bool(champ and champ.get("commit") and not a.contient_champion)
        if resultat["decision"]["retenue"]:
            meilleur = max(score["score"], contre["score"] if contre else 0, (champ or {}).get("meilleur") or 0)
            ecrire_json(
                donnees / "champion.json", {"score_json": str(score_json), "commit": a.commit, "issue": a.issue, "meilleur": meilleur}
            )
    ecrire_json(a.sortie / "resultat.json", resultat)
    noter_journal(donnees, suivi.journal_banc(resultat, a.titre or f"#{a.issue}", resume(resultat), maintenant))
    faits = lire_json(donnees / "faits.json", {})
    faits[f"{a.issue}@{a.commit}"] = str(a.sortie)
    ecrire_json(donnees / "faits.json", faits)
    a_rapporter = lire_json(donnees / "a-rapporter.json", [])
    a_rapporter.append(str(a.sortie / "resultat.json"))
    ecrire_json(donnees / "a-rapporter.json", a_rapporter)
    print(json.dumps({**{k: resultat.get(k) for k in ("issue", "decision", "echec")}, "resume": resume(resultat)}, ensure_ascii=False))


def cmd_rapport(config: dict) -> None:
    """Écrit dans chaque issue la ligne de score pas encore écrite, puis la passe en statut:à-valider. Ce qui échoue (réseau)
    reste dans la liste pour le passage suivant."""
    donnees = config["donnees"]
    restants = []
    for chemin in lire_json(donnees / "a-rapporter.json", []):
        resultat = lire_json(Path(chemin), None)
        if resultat is None:
            continue
        if resultat.get("echec"):
            corps = (
                f"**Factory, créneau du {resultat['nuit']}** : échec sur le commit `{resultat['commit'][:7]}` : {resultat['echec']}. "
                "Elle ne sera pas relancée sur ce commit."
            )
        else:
            corps = ligne_score(resultat)
        try:
            # Le commentaire n'est écrit qu'une fois : si seul le label échoue, le passage suivant ne refait que le label.
            if not resultat.get("commente"):
                gh("issue", "comment", str(resultat["issue"]), "-R", config["depot"], "--body-file", "-", entree=corps)
                resultat["commente"] = True
                ecrire_json(Path(chemin), resultat)
            gh(
                "issue", "edit", str(resultat["issue"]), "-R", config["depot"],
                "--add-label", LABEL_A_VALIDER, "--remove-label", LABEL_EN_COURS,
            )  # fmt: skip
        except RuntimeError as e:
            print(f"[factory] issue {resultat['issue']} : {e}", flush=True)
            restants.append(chemin)
    ecrire_json(donnees / "a-rapporter.json", restants)


# --- suivi au format photo-factory (#20) -------------------------------------------------------------------------------

# --- les créneaux (décision du 11/12, #24) -------------------------------------------------------------------------------
# En semaine, de 18 h à 8 h le lendemain ; le créneau du vendredi court tout le week-end, jusqu'au lundi 8 h. Heures locales
# du poste (naïves) : un changement d'heure ne décale ni le début ni la fin.
CRENEAUX = {"debut": "18:00", "fin": "08:00", "week_end_continu": True}
VENDREDI = 4


def lire_heure(texte: str) -> tuple[int, int]:
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(texte).strip())
    if not m:
        raise ValueError(f"heure « {texte} » : HH:MM attendu")
    return int(m.group(1)), int(m.group(2))


def reglage_creneaux(config: dict) -> dict:
    """Les créneaux de la config (« creneaux »), complétés par les défauts. La fin est le lendemain du début : elle doit venir
    avant lui dans la journée (sinon le créneau ferait plus de 24 h ou serait vide)."""
    r = {**CRENEAUX, **(config.get("creneaux") or {})}
    if lire_heure(r["fin"]) > lire_heure(r["debut"]):
        raise ValueError(f"creneaux : la fin ({r['fin']}) est le lendemain matin, avant le début ({r['debut']}) dans la journée")
    return r


def creneau(maintenant: datetime, reglage: dict | None = None) -> dict:
    """Le créneau qui contient `maintenant`, ou le prochain. Renvoie en_cours, debut, fin (datetime naïfs, heure locale) et
    bilans : les matins intermédiaires (à l'heure de fin) d'un créneau de plusieurs jours, ceux du week-end."""
    r = {**CRENEAUX, **(reglage or {})}
    hd, md = lire_heure(r["debut"])
    hf, mf = lire_heure(r["fin"])

    def fin_de(debut: datetime) -> datetime:
        jours = 3 if r["week_end_continu"] and debut.weekday() == VENDREDI else 1
        return (debut + timedelta(days=jours)).replace(hour=hf, minute=mf)

    def bornes(debut: datetime) -> dict:
        fin = fin_de(debut)
        bilans = [(debut + timedelta(days=j)).replace(hour=hf, minute=mf) for j in range(1, (fin.date() - debut.date()).days)]
        return {"debut": debut, "fin": fin, "bilans": bilans}

    jour = maintenant.replace(hour=hd, minute=md, second=0, microsecond=0)
    for recul in range(4):  # un créneau commencé au plus 3 jours avant (vendredi soir pour le lundi matin)
        debut = jour - timedelta(days=recul)
        if debut.weekday() <= VENDREDI and debut <= maintenant < fin_de(debut):
            return {"en_cours": True, **bornes(debut)}
    for avance in range(8):
        debut = jour + timedelta(days=avance)
        if debut.weekday() <= VENDREDI and debut > maintenant:
            return {"en_cours": False, **bornes(debut)}
    raise AssertionError("aucun créneau dans la semaine")  # impossible : il y en a un chaque jour ouvré


def cmd_creneau(config: dict, a: argparse.Namespace) -> None:
    maintenant = datetime.fromisoformat(a.maintenant) if a.maintenant else datetime.now()
    try:
        c = creneau(maintenant.replace(tzinfo=None), reglage_creneaux(config))
    except ValueError as e:
        sys.exit(f"config : {e}")
    if config.get("fin") and not config.get("creneaux"):
        print("config : « fin » n'est plus lue, remplacée par « creneaux » (#24)", file=sys.stderr)
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%S")  # noqa: E731
    print(json.dumps({"en_cours": c["en_cours"], "debut": iso(c["debut"]), "fin": iso(c["fin"]), "bilans": [iso(b) for b in c["bilans"]]}))


JOURNAL = "journal.jsonl"  # dans les données : le journal des bancs et des nuits, publié en clock/log.jsonl
JOURNAL_MAX = 500


def noter_journal(donnees: Path, entree: dict) -> None:
    chemin = donnees / JOURNAL
    with open(chemin, "a", encoding="utf-8") as f:
        f.write(json.dumps(entree, ensure_ascii=False) + "\n")
    lignes = chemin.read_text(encoding="utf-8").splitlines()
    if len(lignes) > 2 * JOURNAL_MAX:  # seule la fin est publiée : le journal ne grossit pas sans fin
        tmp = chemin.with_suffix(".tmp")
        tmp.write_text("".join(l + "\n" for l in lignes[-JOURNAL_MAX:]), encoding="utf-8")
        tmp.replace(chemin)


def date_fichier(chemin: Path) -> str:
    return suivi.iso(datetime.fromtimestamp(chemin.stat().st_mtime, timezone.utc))


def mesures_suivi(config: dict) -> tuple[list[dict], str | None]:
    """Toutes les mesures à publier et le hash du problème courant (celui du dernier retenu). Les repères (prod, dernier
    retenu avant la factory) en font partie, pour situer les expériences sur la page."""
    donnees = config["donnees"]
    champ = champion(config)
    mesures, courant = [], None
    reperes = [
        ("champion_initial", "retenu", "rtmpose-humanart", "dernier retenu avant la factory (rtmpose-humanart + relecture)"),
        ("prod", "prod", "mediapipe", "version en prod (mediapipe, sans relecture)"),
    ]
    for cle, experience, modele, quoi in reperes:
        chemin = Path(config[cle]) if config.get(cle) else None
        try:
            score = lire_json(chemin, None) if chemin else None
        except (OSError, ValueError) as e:
            # Un repère illisible ne coûte pas la publication : il manque au classement, c'est tout.
            print(f"[factory] {cle} illisible : {e}", file=sys.stderr, flush=True)
            continue
        if not isinstance(score, dict) or not isinstance(score.get("score"), (int, float)):
            continue
        if cle == "champion_initial" and champ and champ.get("issue"):
            quoi = quoi.replace("dernier retenu avant", "retenu avant")
        elif cle == "champion_initial":
            quoi += " : dernier retenu"
            courant = suivi.probleme(score)
        mesures.append(suivi.mesure(experience, modele, quoi, score, date_fichier(chemin)))
    for sortie in lire_json(donnees / "faits.json", {}).values():
        chemin = Path(sortie) / "resultat.json"
        try:
            resultat = lire_json(chemin, None)
            score_json = lire_json(Path(sortie) / "score.json", None) or {}
        except (OSError, ValueError) as e:
            # Un fichier abîmé ne bloque pas toute la publication : cette mesure manque, les autres partent.
            print(f"[factory] {Path(sortie).name} illisible : {e}", file=sys.stderr, flush=True)
            continue
        if not resultat:
            continue
        experience, modele = f"#{resultat['issue']}", str(resultat.get("commit") or "")[:7]
        quoi = resultat.get("titre") or f"expérience #{resultat['issue']}"
        at = resultat.get("at") or date_fichier(chemin)
        if resultat.get("echec"):
            mesures.append(suivi.echec(experience, modele, quoi, at, resultat["echec"]))
            continue
        score = {**resultat["score"], "jeu": score_json.get("jeu"), "poids": score_json.get("poids")}
        if champ and champ.get("issue") == resultat["issue"] and champ.get("commit") == resultat.get("commit"):
            quoi += " : dernier retenu"
            courant = suivi.probleme(score)
        mesures.append(suivi.mesure(experience, modele, quoi, score, at))
    if courant is None:
        # Sans dernier retenu connu : le problème de la mesure la plus récente (une expérience plutôt qu'un repère).
        recentes = sorted((m for m in mesures if m.get("problem")), key=lambda m: (m["experiment"].startswith("#"), str(m.get("at") or "")))
        courant = recentes[-1]["problem"] if recentes else None
    return mesures, courant


def fichiers_suivi(config: dict) -> dict[str, str | None]:
    """Le contenu de chaque fichier du dépôt de suivi (None : le fichier doit être absent)."""
    donnees = config["donnees"]
    mesures, courant = mesures_suivi(config)
    journal = (donnees / JOURNAL).read_text(encoding="utf-8").splitlines()[-JOURNAL_MAX:] if (donnees / JOURNAL).exists() else []
    arret = donnees / "arret"
    # Les findings du researcher (#39, tools/factory/recherche.py), au chemin de photo-factory : le pilote les relève là.
    findings = donnees / "recherche" / "findings.md"
    return {
        "research-agent/findings.md": suivi.sans_chemin(findings.read_text(encoding="utf-8")) if findings.exists() else None,
        "tester/leaderboard.md": suivi.leaderboard(mesures, courant or ""),
        "tester/scores.jsonl": suivi.scores_jsonl(mesures),
        "clock/log.jsonl": "".join(l + "\n" for l in journal if l.strip()),
        "clock/stopped": f"factory suspendue depuis le {date_fichier(arret)} (fichier arret)\n" if arret.exists() else None,
        "README.md": (
            "# Suivi de la factory TrampoVision\n\n"
            "Écrit par la factory du serveur (tools/factory du dépôt TrampoVision), ne pas modifier à la main.\n"
            "Format de photo-factory ; score du banc sur 100, **plus haut = mieux**.\n"
        ),
    }


def git(*args: str, tolere: bool = False) -> str:
    """git sans invite ni attente sans fin ; `tolere` : un code de retour non nul rend "" au lieu de lever."""
    quoi = " ".join(args[2:4] if args[0] == "-C" else args[:2])  # le message ne porte pas le chemin du clone
    try:
        code, sortie, erreurs = lancer(["git", *args])
    except TimeoutError as e:
        raise RuntimeError(f"git {quoi} : {e}") from None
    if code and tolere:
        return ""
    if code:
        raise RuntimeError(f"git {quoi} : {erreurs.strip()}")
    return sortie


def nom_depot(texte: str) -> str:
    """« Proprio/nom » d'un dépôt GitHub, quelle que soit la forme (URL https, .git, casse)."""
    t = texte.strip().removesuffix("/").removesuffix(".git")
    return re.sub(r"^(?:https://github\.com/|git@github\.com:)", "", t, flags=re.I).lower()


def verifier_prive(depot: str) -> None:
    """Le suivi ne part que vers un dépôt privé : jamais le fork public, jamais le dépôt d'Erwann."""
    try:
        prive = json.loads(gh("repo", "view", depot, "--json", "isPrivate"))["isPrivate"]
    except (RuntimeError, ValueError, KeyError) as e:
        raise RuntimeError(f"publication : visibilité de {depot} inconnue ({e})") from None
    if prive is not True:
        sys.exit(f"publication : {depot} n'est pas privé, rien n'est poussé")


def cmd_publier(config: dict, a: argparse.Namespace) -> None:
    """Réécrit tout le suivi depuis l'état des données (rien n'est perdu si un passage échoue : le suivant republie tout),
    dans un clone du dépôt privé de suivi (config « publication »), puis le pousse. La factory en est le seul rédacteur."""
    depot = config.get("publication")
    if not depot:
        print("[factory] pas de publication (config « publication » absente)")
        return
    if nom_depot(depot) == nom_depot(config["depot"]):
        sys.exit("publication : jamais dans le dépôt de la factory (fork public)")
    donnees = config["donnees"]
    if a.nuit_debut and not a.sans_pousser:
        # Noté avant tout appel réseau : une publication manquée (GitHub injoignable) est rattrapée par la suivante.
        debut = datetime.fromisoformat(a.nuit_debut)
        debut = debut if debut.tzinfo else debut.astimezone()  # sans fuseau : l'heure locale du serveur
        noter_journal(donnees, suivi.journal_nuit(debut, datetime.now(timezone.utc), a.bilan or ""))
    clone = Path(config.get("publication_clone") or donnees / "publication")
    c = str(clone)
    if not (clone / ".git").exists():
        git("clone", "--quiet", f"https://github.com/{depot}.git", c)
    # Le clone doit pointer sur ce dépôt-là (un clone d'un autre dépôt ne sert jamais), et ce dépôt doit être privé.
    origine = git("-C", c, "config", "--get", "remote.origin.url").strip()
    if nom_depot(origine) != nom_depot(depot):
        sys.exit(f"publication : le clone {clone.name} pointe sur {nom_depot(origine)}, pas sur {depot}")
    verifier_prive(depot)
    fichiers = fichiers_suivi(config)
    # Tout le contenu est régénéré : on repart de la version publiée, sans fusion ni reste d'un passage interrompu (un dépôt
    # neuf n'a pas encore de main).
    git("-C", c, "fetch", "--quiet", "origin")
    if git("-C", c, "ls-remote", "--heads", "origin", "main").strip():
        git("-C", c, "checkout", "--quiet", "--force", "-B", "main", "origin/main")
    else:
        git("-C", c, "checkout", "--quiet", "--force", "-B", "main")
        if git("-C", c, "rev-parse", "--verify", "--quiet", "HEAD", tolere=True).strip():
            # main local d'un passage qui n'a pas pu pousser : on refait tout depuis rien.
            git("-C", c, "update-ref", "-d", "HEAD")
    git("-C", c, "reset", "--quiet")
    git("-C", c, "clean", "-fdq")
    for nom, contenu in fichiers.items():
        chemin = clone / nom
        if contenu is None:
            chemin.unlink(missing_ok=True)
            continue
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text(contenu, encoding="utf-8", newline="\n")
    git("-C", c, "add", "-A")
    if not git("-C", c, "status", "--porcelain").strip():
        print("[factory] suivi déjà à jour")
        return
    if a.sans_pousser:
        print(git("-C", c, "diff", "--cached", "--stat"))
        return
    git("-C", c, "commit", "--quiet", "-m", f"Suivi : {a.bilan or 'mise à jour'}"[:200])
    git("-C", c, "push", "--quiet", "origin", "HEAD:main")
    print(f"[factory] suivi publié dans {depot}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("commande", choices=("file", "debut", "fin", "rapport", "publier", "creneau", "accorder"))
    p.add_argument("--config", type=Path, required=True, help="la configuration de la factory (JSON hors du dépôt)")
    p.add_argument("--issue", type=int)
    p.add_argument("--sortie", type=Path, help="fin : le dossier du banc de l'expérience")
    p.add_argument("--commit")
    p.add_argument("--moteur", default=DEFAUTS["moteur"])
    p.add_argument("--relecture", action="store_true")
    p.add_argument("--but", choices=BUTS, default=DEFAUTS["but"], help="fin : ce que vise l'expérience, donc la règle qui la juge (#50)")
    p.add_argument("--contient-champion", action="store_true", help="fin : le commit contient celui du dernier retenu")
    p.add_argument("--memoire-go", type=float)
    p.add_argument("--duree-min", type=int)
    p.add_argument("--hors-experience", help="fin : une cause qui ne tient pas au code de l'expérience (elle repassera)")
    p.add_argument(
        "--poste", action="store_true", help="fin : la cause hors expérience tient au poste (mémoire, charge) ; pas comptée comme essai"
    )
    p.add_argument("--nuit", help="fin : la date de la nuit (AAAA-MM-JJ), aujourd'hui sinon")
    p.add_argument("--titre", help="fin : le titre de l'issue (nom de l'expérience dans le suivi)")
    p.add_argument("--nuit-debut", help="publier : début de la nuit (ISO 8601), pour l'entrée de nuit du journal")
    p.add_argument("--bilan", help="publier : une ligne de bilan (journal, message du commit)")
    p.add_argument("--maintenant", help="creneau : l'heure locale à situer (ISO 8601), maintenant sinon")
    p.add_argument("--sans-pousser", action="store_true", help="publier : montre ce qui changerait, sans rien pousser")
    a = p.parse_args()
    config = lire_config(a.config)
    if a.commande == "file":
        cmd_file(config)
    elif a.commande == "debut":
        cmd_debut(config, a.issue)
    elif a.commande == "fin":
        if not (a.issue and a.sortie and a.commit):
            sys.exit("fin : --issue, --sortie et --commit")
        cmd_fin(config, a)
    elif a.commande == "publier":
        cmd_publier(config, a)
    elif a.commande == "creneau":
        cmd_creneau(config, a)
    elif a.commande == "accorder":
        if not (a.issue and a.commit):
            sys.exit("accorder : --issue et --commit (l'empreinte complète du commit relu)")
        try:
            entree = cmd_accorder(config, a.issue, a.commit)
        except (accords.Refus, ValueError) as e:
            sys.exit(str(e))
        print(f"accord posé : #{entree['issue']} au commit {entree['commit'][:7]} ({entree['branche']}), par {entree['par']}")
    else:
        cmd_rapport(config)


if __name__ == "__main__":
    main()
