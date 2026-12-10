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

La configuration et tous les résultats sont hors du dépôt (fork public) : voir tools/factory/README.md.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

# Règle de la décision du 10/12 (ParisTrampo12/TrampoVision#13) : une expérience est retenue si elle gagne au moins 2 points
# sur le dernier retenu, sans qu'aucune composante recule de plus de 0,05. Moins de 2 points ne départagent pas deux versions
# (bruit du jeu, tools/reference/README.md).
GAIN_MIN = 2.0
RECUL_MAX = 0.05

LABEL_FILE = "factory"
LABEL_OK = "claude:ok"
LABEL_EN_COURS = "statut:en-cours"
LABEL_A_VALIDER = "statut:à-valider"

DEFAUTS = {"branche": "main", "moteur": "rtmpose-humanart", "relecture": "oui"}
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
    return spec


def decider(nouveau: dict, contre: dict | None, gain_min: float = GAIN_MIN, recul_max: float = RECUL_MAX) -> dict:
    """Retenue ou non, contre le score.json du dernier retenu (`contre`). Sans dernier retenu, la première mesure est retenue.
    Une composante du dernier retenu absente de la nouvelle mesure compte comme un recul : elle ne peut pas être vérifiée."""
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
    if reculs:
        raison = "recul de " + ", ".join(r["composante"] for r in reculs)
    elif ecart < gain_min - 1e-9:
        raison = f"gain {ecart:+.1f} < {gain_min:g} points"
    else:
        raison = f"gain {ecart:+.1f} points, aucune composante en recul de plus de {recul_max:g}"
    return {"retenue": not reculs and ecart >= gain_min - 1e-9, "ecart": ecart, "reculs": reculs, "raison": raison}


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
    }


def resume(resultat: dict) -> str:
    """Une ligne pour le compte rendu de la nuit : le score, contre le dernier retenu (le verdict) et contre la prod (le progrès réel)."""
    if resultat.get("echec"):
        return f"échec : {resultat['echec']}"
    if resultat.get("hors_experience"):
        return f"repasse la nuit suivante : {resultat['hors_experience']}"
    s, c, d, p = resultat["score"], resultat.get("contre"), resultat["decision"], resultat.get("prod")
    texte = f"{s['score']}/100"
    texte += f", {d['ecart']:+.1f} contre le dernier retenu ({c['score']})" if c else ""
    texte += f" : {'retenue' if d['retenue'] else 'non retenue'} ({d['raison']})"
    if p:
        texte += f" ; {p['ecart']:+.1f} contre la prod ({p['score']})" if p["ecart"] is not None else f" ; prod mesurée sur un autre jeu ({p['jeu']})"
    return texte


def ligne_score(resultat: dict) -> str:
    """Le commentaire du matin dans l'issue : score, écart, composantes, verdict. Rien que des agrégats : ni id de vidéo, ni
    chemin, ni nom (le fork est public)."""
    s, c, d, p = resultat["score"], resultat.get("contre"), resultat["decision"], resultat.get("prod")
    verdict = "**retenue**" if d["retenue"] else "non retenue"
    texte = [
        f"**Factory, nuit du {resultat['nuit']}** : score **{s['score']}/100**"
        + (f" contre {c['score']} (dernier retenu{', #' + str(c['issue']) if c.get('issue') else ''}), écart {d['ecart']:+.1f}" if c else "")
        + f" : {verdict} ({d['raison']}).",
        "",
    ]
    if p:
        texte += [
            (
                f"Contre la version en prod (mediapipe, {p['score']}/100 sur le même jeu) : **{p['ecart']:+.1f}**, le progrès réel ;"
                " le verdict, lui, se prend contre le dernier retenu (+2 points au moins, pour ne pas reculer)."
            )
            if p["ecart"] is not None
            else f"Version en prod mesurée sur un autre jeu ({p['jeu']}) : pas d'écart."
        ]
        texte += [""]
    texte += [
        f"Commit `{resultat['commit'][:7]}`, moteur {resultat['moteur']}" + (" + relecture des vols" if resultat["relecture"] else "")
        + f", {s['analysees']}/{s['videos']} vidéos analysées"
        + (f", {s['calcul_par_s_video']} s de calcul par s de vidéo" if s.get("calcul_par_s_video") else "")
        + (f", {resultat['duree_min']} min" if resultat.get("duree_min") else "")
        + (f", mémoire {resultat['memoire_go']} Go au plus" if resultat.get("memoire_go") else "")
        + ".",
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
    """Le dernier retenu : {score_json, commit, issue}. Au départ, celui de la config (`champion_initial`)."""
    etat = lire_json(config["donnees"] / "champion.json", None)
    if etat is None and config.get("champion_initial"):
        etat = {"score_json": config["champion_initial"], "commit": None, "issue": None}
    return etat


def gh(*args: str, entree: str | None = None) -> str:
    fin = subprocess.run(["gh", *args], input=entree, capture_output=True, text=True, encoding="utf-8", check=False)
    if fin.returncode:
        raise RuntimeError(f"gh {args[0]} {args[1] if len(args) > 1 else ''} : {fin.stderr.strip()}")
    return fin.stdout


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


def cmd_file(config: dict) -> None:
    champ = champion(config)
    if champ and not Path(champ["score_json"]).exists():
        # Rien ne se lance sans le dernier retenu : la mesure serait jugée contre rien.
        sys.exit(f"dernier retenu introuvable : {champ['score_json']}")
    sortie = json.loads(
        gh("issue", "list", "-R", config["depot"], "--state", "open", "--label", LABEL_FILE, "--limit", "100", "--json", "number,title,body,labels")
    )
    faits = lire_json(config["donnees"] / "faits.json", {})
    pretes, signalees = candidates(sortie)
    attente = list(signalees)
    for exp in pretes:
        commit = branche_existe(config["depot"], exp["branche"])
        if not commit:
            attente.append({"issue": exp["issue"], "titre": exp["titre"], "raison": f"branche {exp['branche']} absente : à préparer"})
            continue
        if f"{exp['issue']}@{commit}" in faits:
            continue
        print(json.dumps({**exp, "commit": commit, "attente": attente}, ensure_ascii=False))
        return
    print(json.dumps({"attente": attente}, ensure_ascii=False))


def cmd_debut(config: dict, issue: int) -> None:
    gh("issue", "edit", str(issue), "-R", config["depot"], "--add-label", LABEL_EN_COURS)


def cmd_fin(config: dict, a: argparse.Namespace) -> None:
    """Décide, met à jour le dernier retenu et range le résultat pour le rapport du matin. Un banc sans score.json (échec du
    code ou du poste) repasse une fois la nuit suivante ; à la deuxième sur le même commit, il est rangé comme échec : le rapport
    le dit, et l'expérience n'est pas relancée sur ce commit. Jusque-là (et quand le dernier retenu est illisible), rien n'est
    rapporté ni retenu contre elle."""
    donnees = config["donnees"]
    score_json = a.sortie / "score.json"
    champ = champion(config)
    contre = lire_json(Path(champ["score_json"]), None) if champ else None
    hors = a.hors_experience
    if champ and contre is None and not hors:
        # Sans le dernier retenu, la mesure serait retenue d'office (« première mesure ») : jamais.
        hors = f"dernier retenu illisible ({Path(champ['score_json']).name})"
    elif not score_json.exists():
        # Un banc sans score peut venir du poste (base absente, port pris, créneau dépassé) autant que du code : la première
        # fois, l'expérience repasse la nuit suivante ; la deuxième sur le même commit, c'est un échec rapporté.
        essais = lire_json(donnees / "essais.json", {})
        cle = f"{a.issue}@{a.commit}"
        essais[cle] = essais.get(cle, 0) + 1
        ecrire_json(donnees / "essais.json", essais)
        if essais[cle] < 2:
            hors = hors or "le banc n'a pas écrit de score"
        else:
            hors = None
            a.cause = a.hors_experience or "le banc n'a pas écrit de score"
    resultat = {
        "issue": a.issue,
        "commit": a.commit,
        "nuit": a.nuit or datetime.now().strftime("%Y-%m-%d"),
        "sortie": str(a.sortie),
        "duree_min": a.duree_min,
        "memoire_go": a.memoire_go,
        "moteur": a.moteur,
        "relecture": a.relecture,
    }
    if hors:
        resultat["hors_experience"] = hors
        ecrire_json(a.sortie / "resultat.json", resultat)
        try:
            gh("issue", "edit", str(a.issue), "-R", config["depot"], "--remove-label", LABEL_EN_COURS)
        except RuntimeError as e:
            print(f"[factory] issue {a.issue} : {e}", file=sys.stderr, flush=True)
        print(json.dumps({"issue": a.issue, "hors_experience": hors, "resume": resume(resultat)}, ensure_ascii=False))
        return
    if not score_json.exists():
        resultat["echec"] = f"{getattr(a, 'cause', None) or 'pas de score'}, deux nuits de suite (voir le journal de la nuit)"
    else:
        score = json.loads(score_json.read_text(encoding="utf-8"))
        resultat["score"] = {k: score[k] for k in ("score", "composantes", "videos", "analysees", "calcul_par_s_video")}
        resultat["contre"] = (
            {"score": contre["score"], "composantes": contre["composantes"], "issue": champ.get("issue")} if contre else None
        )
        resultat["decision"] = decider(score, contre)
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
            ecrire_json(donnees / "champion.json", {"score_json": str(score_json), "commit": a.commit, "issue": a.issue})
    ecrire_json(a.sortie / "resultat.json", resultat)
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
                f"**Factory, nuit du {resultat['nuit']}** : échec sur le commit `{resultat['commit'][:7]}` : {resultat['echec']}. "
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


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("commande", choices=("file", "debut", "fin", "rapport"))
    p.add_argument("--config", type=Path, required=True, help="la configuration de la factory (JSON hors du dépôt)")
    p.add_argument("--issue", type=int)
    p.add_argument("--sortie", type=Path, help="fin : le dossier du banc de l'expérience")
    p.add_argument("--commit")
    p.add_argument("--moteur", default=DEFAUTS["moteur"])
    p.add_argument("--relecture", action="store_true")
    p.add_argument("--contient-champion", action="store_true", help="fin : le commit contient celui du dernier retenu")
    p.add_argument("--memoire-go", type=float)
    p.add_argument("--duree-min", type=int)
    p.add_argument("--hors-experience", help="fin : une cause qui ne tient pas au code de l'expérience (elle repassera)")
    p.add_argument("--nuit", help="fin : la date de la nuit (AAAA-MM-JJ), aujourd'hui sinon")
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
    else:
        cmd_rapport(config)


if __name__ == "__main__":
    main()
