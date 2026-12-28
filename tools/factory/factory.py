"""Factory TrampoVision : la file des expériences, la règle qui en retient une, et le compte rendu du matin.

Une expérience est une issue ouverte du dépôt avec les labels `factory` et `claude:ok`, sans `statut:à-valider`, dont le corps
porte un bloc de réglages :

    ```factory
    branche: factory/classifieur-facteurs
    etage: nommage
    ```

`branche` est la branche du dépôt qui porte le code à essayer (`main` si absente) ; `etage` dit ce qui change : « nommage » (poses
en cache, passage court) ou « amont » (poses recalculées en natif). L'expérience est prête quand la branche existe sur GitHub.
La nuit, tools/factory/nuit.ps1 la fait juger (tools/factory/juge.py : F1 des figures nommées contre les notes des coachs, #53)
contre le dernier retenu, puis ce script décide et écrit une ligne de score dans l'issue. Sans notes sur le poste, rien n'est
lancé et aucun score n'est annoncé. La factory ne fusionne rien : l'issue passe en `statut:à-valider`.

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
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import accords  # noqa: E402
import figures  # noqa: E402
import jeux  # noqa: E402
import materiel  # noqa: E402
import suivi  # noqa: E402

LABEL_FILE = "factory"
LABEL_OK = "claude:ok"
LABEL_EN_COURS = "statut:en-cours"
LABEL_A_VALIDER = "statut:à-valider"
LABEL_RECHERCHE = "recherche"  # issue ouverte par le researcher (#39, recherche.py)

DEFAUTS = {"branche": "main", "etage": "", "but": "justesse"}
# Ce qui change dans l'expérience (#53) : le nommage seul, sur des poses en cache, ou l'amont (détecteur, suivi, pose, découpage).
ETAGES = ("nommage", "amont")
# Ce que vise l'expérience, donc la règle qui la juge (#50) : les figures justes, ou le temps de calcul à justesse égale.
BUTS = ("justesse", "vitesse")
# Une branche passe sur une ligne de commande : rien d'autre que ces caractères.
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
    if not SUR.match(spec["branche"]) or spec["branche"].startswith("-") or ".." in spec["branche"]:
        raise ValueError(f"branche invalide : « {spec['branche']} »")
    spec["etage"] = spec["etage"].lower()
    if spec["etage"] not in ETAGES:
        raise ValueError(f"etage : nommage ou amont, à préciser (#53), pas « {spec['etage']} »")
    spec["but"] = spec["but"].lower()
    if spec["but"] not in BUTS:
        raise ValueError(f"but : justesse ou vitesse, pas « {spec['but']} »")
    if spec["but"] == "vitesse" and spec["etage"] != "amont":
        raise ValueError("but: vitesse demande l'étage amont : le nommage relit des poses en cache")
    return spec


def resume(resultat: dict) -> str:
    """Une ligne pour le compte rendu de la nuit : le F1, contre le dernier retenu."""
    if resultat.get("echec"):
        return f"échec : {resultat['echec']}"
    if resultat.get("hors_experience"):
        return f"repasse après la pause : {resultat['hors_experience']}"
    s, c, d = resultat["score"], resultat.get("contre"), resultat["decision"]
    texte = f"F1 des figures nommées {s['score']}/100"
    texte += f", {d['ecart']:+.1f} contre le dernier retenu ({c['score']})" if c and d["ecart"] is not None else ""
    return texte + f" : {'retenue' if d['retenue'] else 'non retenue'} ({d['raison']})"


NOMS_COMPOSANTES = {
    "rappel": "figures notées bien nommées",
    "precision": "sauts rendus bien nommés",
    "top3": "bonne figure dans les trois premières",
    "sauts": "sauts notés retrouvés",
    "saltos": "étage saltos",
    "sens": "étage sens",
    "vrilles": "étage vrilles",
    "position": "étage position",
    "avec_salto": "figures avec salto bien nommées",
    "avec_vrille": "figures avec vrille bien nommées",
}
# Le numérateur et le dénominateur de chaque composante dans les effectifs (figures.compter).
FRACTIONS = {
    "rappel": ("justes", "notees"),
    "precision": ("justes", "rendus"),
    "top3": ("top3", "notees"),
    "sauts": ("retrouves", "notees"),
    **{e: (f"{e}_ok", f"{e}_n") for e in ("saltos", "sens", "vrilles", "position")},
    "avec_salto": ("salto_ok", "salto_n"),
    "avec_vrille": ("vrille_ok", "vrille_n"),
}


def tableau_figures(s: dict, contre: dict | None = None) -> str:
    """Les composantes et leurs effectifs, en agrégats seulement : publiable."""
    pourcent = lambda x: "" if x is None else f"{100 * x:.1f} %"  # noqa: E731
    e, avant = s["effectifs"], (contre or {}).get("composantes") or {}
    texte = ["| mesure | valeur | effectif |" + (" dernier retenu |" if contre else ""), "|---|---|---|" + ("---|" if contre else "")]
    texte.append(f"| **F1 des figures nommées** | **{s['score']}** | {s['videos']} vidéos |" + (f" {contre['score']} |" if contre else ""))
    for k, nom in NOMS_COMPOSANTES.items():
        if k in s["composantes"]:
            ok, n = FRACTIONS[k]
            texte.append(f"| {nom} | {pourcent(s['composantes'][k])} | {e[ok]}/{e[n]} |" + (f" {pourcent(avant.get(k))} |" if contre else ""))
    texte += [
        "",
        f"Sauts rendus : {e['rendus']}, dont {e['rates_rendus']} sur un extrait noté raté et {e['sans_note']} sans note en face"
        " (la page de notation ne montre que les sauts qu'un moteur précédent avait découpés : un vrai saut jamais noté compte ici comme en trop).",
    ]
    if e["neutres"]:
        texte.append(f"Extraits neutres (avis partagés, pas sûr, figure incomplète) : {e['neutres']}, comptés nulle part.")
    return "\n".join(texte)


def ligne_temps(s: dict, contre: dict | None) -> str:
    """Le temps de calcul natif contre sa cible, la durée de la vidéo ; ou ce qui manque pour le dire."""
    r, avant = s.get("rapport_temps"), (contre or {}).get("rapport_temps")
    if r:
        texte = f"Temps de calcul natif / durée de la vidéo : médiane {r['mediane']:g} (pire {r['pire']:g}), cible {figures.TEMPS_MAX:g} au plus"
        return texte + (f" ; dernier retenu {avant['mediane']:g}." if avant else ".")
    seul = f" ; le nommage seul, apprentissage compris : {s['rapport_nommage']:g}" if s.get("rapport_nommage") is not None else ""
    return f"Temps de calcul natif non mesuré (poses en cache, calculées dans le navigateur){seul}."


def ligne_ancienne(resultat: dict) -> str:
    """Un résultat de l'ancien banc (avant #53) resté à rapporter."""
    d = resultat["decision"]
    return (
        f"**Factory, créneau du {resultat['nuit']}** : ancien banc, score {resultat['score']['score']}/100 sur le commit `{resultat['commit'][:7]}` : "
        f"{'**retenue**' if d['retenue'] else 'non retenue'} ({d['raison']}). La factory juge maintenant les figures nommées (#53)."
    )


def ligne_score(resultat: dict) -> str:
    """Le commentaire du matin dans l'issue : F1, écart, composantes, verdict. Rien que des agrégats : ni id de vidéo, ni
    chemin, ni nom (le fork est public)."""
    s, c, d = resultat["score"], resultat.get("contre"), resultat["decision"]
    texte = [
        f"**Factory, créneau du {resultat['nuit']}** : F1 des figures nommées **{s['score']}/100**"
        + (f" contre {c['score']} (dernier retenu{', #' + str(c['issue']) if c.get('issue') else ''})" if c else "")
        + (f", écart {d['ecart']:+.1f}" if d["ecart"] is not None else "")
        + f" : {'**retenue**' if d['retenue'] else 'non retenue'} ({d['raison']}).",
        "",
        f"Commit `{resultat['commit'][:7]}`, étage {s['etage']}, {s['analysees']}/{s['videos']} vidéos analysées, jugées au réglage en validation"
        " croisée par séance"
        + (f", {resultat['duree_min']} min" if resultat.get("duree_min") else "")
        + (f", mémoire {resultat['memoire_go']} Go au plus" if resultat.get("memoire_go") else "")
        + f". F1 rééchantillonné par vidéo, intervalle à 95 % : {s['ic95'][0]:g} à {s['ic95'][1]:g}"
        + (f" ; gain : {d['gain_ic95'][0]:+g} à {d['gain_ic95'][1]:+g}" if d.get("gain_ic95") else "")
        + ".",
        "",
        ligne_temps(s, c),
        "",
        tableau_figures(s, c),
    ]
    if s.get("garde_fou"):
        texte += ["", "Garde-fou du club (sans poids) : " + ", ".join(f"{k} {s['garde_fou'][k]:.3f}" for k in figures.GARDE_FOU if k in s["garde_fou"]) + "."]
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


def champion_figures(config: dict) -> dict | None:
    """Le dernier retenu sur les figures nommées (#53) : {score_json, commit, issue, jeu, meilleur, poses}. `meilleur` : le plus
    haut F1 (0 à 1) d'un retenu sur ce jeu ; `poses` : le dossier de ses poses natives, s'il vient de l'étage « amont »."""
    return lire_json(config["donnees"] / "champion-figures.json", None)


def plus_hauts_rotations(config: dict, jeu: str) -> dict[str, int]:
    """Le plus haut nombre de figures avec salto et avec vrille bien nommées par un essai retenu sur ce jeu, mesure de départ
    comprise (#73). Relu des résultats rangés : rien à tenir à jour à côté. Un résultat illisible lève ValueError : l'ignorer
    abaisserait le plancher sans le dire."""
    hauts = dict.fromkeys(figures.ROTATIONS, 0)
    for cle, sortie in lire_json(config["donnees"] / "faits-figures.json", {}).items():
        if not cle.endswith(f"@{jeu}"):
            continue
        try:
            resultat = json.loads((Path(sortie) / "resultat.json").read_text(encoding="utf-8"))
            if (resultat.get("decision") or {}).get("retenue"):
                hauts = {k: max(v, resultat["score"]["effectifs"][k]) for k, v in hauts.items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            raise ValueError(f"résultat d'un essai déjà jugé illisible ({Path(sortie).name})") from None
    return hauts


def cle_fait(issue: int, commit: str, jeu: str | None) -> str:
    return f"{issue}@{commit}@{jeu}"


def deja_jugee(config: dict, issue: int, commit: str, jeu: str | None) -> bool:
    return cle_fait(issue, commit, jeu) in lire_json(config["donnees"] / "faits-figures.json", {})


def attend_le_depart(champ: dict | None, jeu: str, exp: dict, commit: str) -> str | None:
    """Rien ne se juge contre rien : sur un jeu sans dernier retenu, seule passe la mesure de départ (`main`, ou le dernier retenu
    d'avant, remesuré)."""
    if champ and champ.get("jeu") == jeu:
        return None
    if exp["branche"] == "main" or (champ and champ.get("commit") == commit):
        return None
    return "attend la mesure de départ (E0 : une issue factory avec branche main) sur le jeu de figures actuel"


def champion(config: dict) -> dict | None:
    """Le dernier retenu de l'ancien banc (score sur 100, jusqu'au 23/12), gardé pour l'historique du suivi et le garde-fou du club : {score_json, commit, issue, meilleur}, `meilleur` étant le plus haut score des retenus jusqu'à lui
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


def cmd_file(config: dict, trop_longs: tuple[str, ...] = ()) -> None:
    """La prochaine expérience à juger. `trop_longs` : les étages qui ne tiennent plus avant la fin du créneau ; une expérience plus
    courte passe devant."""
    jeu, absent = jeux.charger(config)
    champ = champion_figures(config)
    if jeu and champ and champ.get("jeu") == jeu["nom"] and not Path(champ["score_json"]).exists():
        # Rien ne se lance sans le dernier retenu : la mesure serait jugée contre rien.
        sys.exit(f"dernier retenu introuvable : {champ['score_json']}")
    if jeu and champ and champ.get("jeu") == jeu["nom"]:
        try:
            plus_hauts_rotations(config, jeu["nom"])  # sans eux, `fin` ne rendrait pas de verdict : autant ne rien lancer
        except ValueError as e:
            sys.exit(str(e))
    sortie = json.loads(
        gh("issue", "list", "-R", config["depot"], "--state", "open", "--label", LABEL_FILE, "--limit", "100", "--json", "number,title,body,labels")
    )
    if accords.exige(config):
        _passe_en_cours(config)  # nettoie une passe morte : sinon aucun accord ne compterait
    pretes, signalees = candidates(sortie)
    attente = list(signalees)
    if jeu is None:
        # Le dire clairement, et n'annoncer aucun score (#53).
        attente += [{"issue": e["issue"], "titre": e["titre"], "raison": absent} for e in pretes]
        print(json.dumps({"attente": attente, "bloque": absent}, ensure_ascii=False))
        return
    par_numero = {i["number"]: i for i in sortie}
    lus, reportee = accords.lire(config), False
    for exp in pretes:
        commit = branche_existe(config["depot"], exp["branche"])
        refus = (
            f"branche {exp['branche']} absente : à préparer"
            if not commit
            else refus_relecture(config, par_numero[exp["issue"]], commit, lus) or attend_le_depart(champ, jeu["nom"], exp, commit)
        )
        if refus:
            attente.append({"issue": exp["issue"], "titre": exp["titre"], "raison": refus})
            continue
        if deja_jugee(config, exp["issue"], commit, jeu["nom"]):
            continue
        if exp["etage"] in trop_longs:
            attente.append({"issue": exp["issue"], "titre": exp["titre"], "raison": f"étage {exp['etage']} : ne tient plus avant la fin du créneau"})
            reportee = True
            continue
        try:
            refus = materiel.refus_commit(commit)
        except RuntimeError as e:
            refus = str(e)  # rien ne se lance sans ce contrôle
        if refus:
            attente.append({"issue": exp["issue"], "titre": exp["titre"], "raison": refus})
            continue
        print(json.dumps({**exp, "commit": commit, "attente": attente}, ensure_ascii=False))
        return
    print(json.dumps({"attente": attente, "trop_long": reportee}, ensure_ascii=False))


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
        try:
            refus = materiel.refus_commit(commit)
        except RuntimeError as e:
            refus = str(e)
        if refus:
            raise accords.Refus(f"accorder : {refus}")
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
    score = lire_json(score_json, None)
    champ = champion_figures(config)
    # La cause écrite par juge.py (publiable) quand il n'a pas pu juger.
    cause = lire_json(a.sortie / "cause.json", None) if score is None else None
    if cause and not a.hors_experience:
        a.hors_experience, a.poste = cause["cause"], bool(cause.get("poste")) or getattr(a, "poste", False)
    # Un dernier retenu sur un autre jeu ne juge rien : la file n'a laissé passer que la mesure de départ (attend_le_depart).
    depart = score is not None and (champ is None or champ.get("jeu") != score["jeu"])
    contre = None if champ is None or depart else lire_json(Path(champ["score_json"]), None)
    if contre and not contre.get("garde_fou"):
        # Un nommage est jugé sans garde-fou : la référence reste celle de la chaîne amont en place.
        contre["garde_fou"] = champ.get("garde_fou")
    plus_hauts, illisible = None, None
    if score and contre:
        try:
            plus_hauts = plus_hauts_rotations(config, score["jeu"])
        except ValueError as e:
            illisible = str(e)
    # Sans score, le jeu est celui du poste : essais et échec valent pour lui.
    nom_jeu = score["jeu"] if score else (jeux.charger(config)[0] or {}).get("nom")
    cle = cle_fait(a.issue, a.commit, nom_jeu)
    hors = a.hors_experience
    if depart and not hors and (refus := attend_le_depart(champ, score["jeu"], {"branche": a.branche}, a.commit)):
        hors = refus
    elif champ and not depart and contre is None and not hors:
        # Sans le dernier retenu, la mesure serait retenue d'office (« première mesure ») : jamais.
        hors = f"dernier retenu illisible ({Path(champ['score_json']).name})"
    elif illisible and not hors:
        hors = illisible
    elif getattr(a, "poste", False) and hors and compter_poste(donnees, cle) <= POSTE_MAX:
        pass  # le poste, pas l'expérience : ni essai compté, ni verdict (POSTE_MAX nuits au plus, puis le cas ordinaire)
    elif score is None:
        # Un banc sans score peut venir du poste (base absente, port pris, créneau dépassé) autant que du code : la première
        # fois, l'expérience repasse au passage suivant ; la deuxième sur le même commit, c'est un échec rapporté.
        essais = lire_json(donnees / "essais.json", {})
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
        "etage": a.etage,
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
    if score is None:
        resultat["echec"] = f"{getattr(a, 'cause', None) or 'pas de score'}, deux passages de suite"
    else:
        gardes = ("score", "f1", "composantes", "effectifs", "videos", "analysees", "etage", "ic95", "rapport_temps", "rapport_nommage", "garde_fou")
        resultat["score"] = {k: score[k] for k in gardes if score.get(k) is not None}
        resultat["contre"] = {k: contre.get(k) for k in ("score", "composantes", "rapport_temps")} | {"issue": champ.get("issue")} if contre else None
        resultat["decision"] = figures.decider(
            score, contre, but=resultat["but"], meilleur=champ.get("meilleur") if contre else None, plus_hauts=plus_hauts
        )
        resultat["hors_lignee"] = bool(contre and champ.get("commit") and not a.contient_champion)
        if resultat["decision"]["retenue"]:
            ecrire_json(
                donnees / "champion-figures.json",
                {
                    "score_json": str(score_json),
                    "commit": a.commit,
                    "issue": a.issue,
                    "jeu": score["jeu"],
                    "meilleur": max(score["f1"], (champ.get("meilleur") or contre["f1"]) if contre else 0),
                    # La chaîne amont en place, gardée d'un nommage retenu à l'autre.
                    "poses": score.get("poses") or (champ or {}).get("poses"),
                    "commit_amont": a.commit if score.get("poses") else (champ or {}).get("commit_amont"),
                    "garde_fou": score.get("garde_fou") or (champ or {}).get("garde_fou"),
                },
            )
    ecrire_json(a.sortie / "resultat.json", resultat)
    noter_journal(donnees, suivi.journal_banc(resultat, a.titre or f"#{a.issue}", resume(resultat), maintenant))
    faits = lire_json(donnees / "faits-figures.json", {})
    faits[cle] = str(a.sortie)
    ecrire_json(donnees / "faits-figures.json", faits)
    a_rapporter = lire_json(donnees / "a-rapporter.json", [])
    a_rapporter.append(str(a.sortie / "resultat.json"))
    ecrire_json(donnees / "a-rapporter.json", a_rapporter)
    print(json.dumps({**{k: resultat.get(k) for k in ("issue", "decision", "echec")}, "resume": resume(resultat)}, ensure_ascii=False))


def corps_rapport(resultat: dict) -> str:
    if resultat.get("echec"):
        return (
            f"**Factory, créneau du {resultat['nuit']}** : échec sur le commit `{resultat['commit'][:7]}` : {resultat['echec']}. "
            "Elle ne sera pas relancée sur ce commit."
        )
    return ligne_score(resultat) if resultat.get("etage") else ligne_ancienne(resultat)


def cmd_rapport(config: dict) -> None:
    """Écrit dans chaque issue la ligne de score pas encore écrite, puis la passe en statut:à-valider. Ce qui échoue (réseau)
    reste dans la liste pour le passage suivant."""
    donnees = config["donnees"]
    restants, illisibles = [], []
    for chemin in lire_json(donnees / "a-rapporter.json", []):
        try:
            resultat = lire_json(Path(chemin), None)
            corps = corps_rapport(resultat) if resultat else None
        except (KeyError, TypeError, ValueError) as e:
            # Une entrée illisible n'arrête pas les suivantes ; elle reste en attente, et la commande finit en erreur pour nuit.log.
            illisibles.append(f"{Path(chemin).parent.name} ({type(e).__name__})")
            restants.append(chemin)
            continue
        if corps is None:
            continue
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
    if illisibles:
        sys.exit(f"résultat(s) illisible(s), pas rapporté(s) : {', '.join(illisibles)}")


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
    champ, actuel = champion(config), champion_figures(config)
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
    for sortie in [*lire_json(donnees / "faits.json", {}).values(), *lire_json(donnees / "faits-figures.json", {}).values()]:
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
        retenu = actuel or champ
        if retenu and retenu.get("issue") == resultat["issue"] and retenu.get("commit") == resultat.get("commit"):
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
            "Format de photo-factory, **plus haut = mieux** : F1 des figures nommées sur 100 depuis #53, score du banc avant.\n"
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
    p.add_argument("--branche", default=DEFAUTS["branche"])
    p.add_argument("--etage", choices=ETAGES, default="nommage", help="fin : ce qui change dans l'expérience (#53)")
    p.add_argument("--but", choices=BUTS, default=DEFAUTS["but"], help="fin : ce que vise l'expérience, donc la règle qui la juge (#50)")
    p.add_argument("--contient-champion", action="store_true", help="fin : le commit contient celui du dernier retenu")
    p.add_argument("--memoire-go", type=float)
    p.add_argument("--duree-min", type=int)
    p.add_argument("--hors-experience", help="fin : une cause qui ne tient pas au code de l'expérience (elle repassera)")
    p.add_argument(
        "--poste", action="store_true", help="fin : la cause hors expérience tient au poste (mémoire, charge) ; pas comptée comme essai"
    )
    p.add_argument("--trop-long", action="append", default=[], choices=ETAGES, help="file : un étage qui ne tient plus avant la fin du créneau")
    p.add_argument("--nuit", help="fin : la date de la nuit (AAAA-MM-JJ), aujourd'hui sinon")
    p.add_argument("--titre", help="fin : le titre de l'issue (nom de l'expérience dans le suivi)")
    p.add_argument("--nuit-debut", help="publier : début de la nuit (ISO 8601), pour l'entrée de nuit du journal")
    p.add_argument("--bilan", help="publier : une ligne de bilan (journal, message du commit)")
    p.add_argument("--maintenant", help="creneau : l'heure locale à situer (ISO 8601), maintenant sinon")
    p.add_argument("--sans-pousser", action="store_true", help="publier : montre ce qui changerait, sans rien pousser")
    a = p.parse_args()
    config = lire_config(a.config)
    if a.commande == "file":
        cmd_file(config, tuple(a.trop_long))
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
