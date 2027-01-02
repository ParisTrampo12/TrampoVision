"""Researcher de la factory TrampoVision (#39) : quand la file a moins d'expériences prêtes que le seuil, une passe de recherche
part seule (une session Claude sans surveillance, agent `factory-researcher` de .claude/agents), qui relit les résultats, fait
une revue d'erreurs sur le jeu du banc, regarde l'amont et la littérature, puis prépare de nouvelles expériences (issue +
branche testée). Elle tient un fichier findings hors du dépôt, publié dans le dépôt privé du suivi.

    python recherche.py doit  --config <config.json> [--maintenant ISO]   faut-il une passe maintenant ? (JSON, ne lance rien)
    python recherche.py passe --config <config.json> [--essai]            lance une passe si elle est due, et attend sa fin

Le coût est borné : une passe à la fois (verrou et tâche planifiée IgnoreNew), un plafond par jour, un écart minimal entre
deux passes, et hors créneau une passe seulement si le prochain créneau approche avec une file trop courte. Deux passes vides
de suite (finies sans expérience nouvelle) arrêtent le researcher (fichier `recherche/arret` des données) jusqu'à ce qu'un humain le retire.
La passe ne fusionne rien. Voir tools/factory/README.md, « Le researcher ».
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import accords  # noqa: E402
import envoi  # noqa: E402
import factory  # noqa: E402
import figures  # noqa: E402
import jeux  # noqa: E402
import materiel  # noqa: E402
import suivi  # noqa: E402

RACINE = Path(__file__).resolve().parents[2]  # le clone réservé à la factory

REGLAGE = {
    "actif": False,  # la tâche planifiée n'est inscrite que si « actif » est vrai (installer.ps1)
    "seuil": 2,  # une passe part quand la file a moins d'expériences prêtes que cela
    "a_preparer": 3,  # combien la passe en prépare (2 à 3 demandées par #39)
    "max_par_jour": 2,  # passes commencées par jour (heure locale du poste)
    "ecart_min_h": 2,  # entre le début de deux passes
    "avance_h": 6,  # hors créneau : une passe seulement si le prochain créneau commence dans ce délai
    "duree_max_min": 240,  # au-delà, la passe est arrêtée (tout l'arbre de processus)
    "commande": ["claude"],  # la commande Claude Code du poste
    "modele": None,  # sinon celui de l'agent
    "permissions": "bypassPermissions",  # personne ne répond aux demandes : la passe tourne sans
    "agent": "factory-researcher",
    # Faux : les expériences du researcher (label `recherche`) attendent l'accord du relecteur pour le commit relu
    # (tools/factory/accords.py, `factory.py accorder`). Vrai : il pose `claude:ok` lui-même et elles passent au banc sans
    # relecture. Une session sans surveillance qui lit le web pousse du code que le serveur exécute (#39).
    "file_auto": False,
    "relecteur": accords.RELECTEUR,  # la session Claude Code qui relit et accorde (décision de Nicolas du 14/12)
    "env": {},  # variables ajoutées à la passe
    "arbre": None,  # l'arbre de travail de la passe, par défaut .claude/worktrees/recherche du clone
}
ENTIERS = ("seuil", "a_preparer", "max_par_jour", "ecart_min_h", "avance_h", "duree_max_min")
LABEL_RECHERCHE = factory.LABEL_RECHERCHE  # les issues ouvertes par le researcher
VIDES_MAX = 2  # passes de suite finies sans expérience nouvelle avant l'arrêt


def reglage(config: dict) -> dict:
    r = {**REGLAGE, **(config.get("recherche") or {})}
    for cle in ENTIERS:
        if not isinstance(r[cle], (int, float)) or isinstance(r[cle], bool) or r[cle] < 0:
            raise ValueError(f"recherche.{cle} : un nombre positif attendu, pas {r[cle]!r}")
    if not isinstance(r["file_auto"], bool):
        raise ValueError("recherche.file_auto : vrai ou faux")
    if not isinstance(r["relecteur"], str) or not r["relecteur"].strip():
        raise ValueError("recherche.relecteur : le nom de la session Claude Code qui relit et accorde")
    if not isinstance(r["env"], dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in r["env"].items()):
        raise ValueError("recherche.env : des variables texte")
    if r["seuil"] < 1 or r["a_preparer"] < 1 or r["duree_max_min"] < 10:
        raise ValueError("recherche : seuil et a_preparer au moins 1, duree_max_min au moins 10")
    if isinstance(r["commande"], str):
        r["commande"] = [r["commande"]]
    if not r["commande"] or not all(isinstance(c, str) and c for c in r["commande"]):
        raise ValueError("recherche.commande : une liste de mots non vide")
    return r


def dossier(config: dict) -> Path:
    d = config["donnees"] / "recherche"
    d.mkdir(parents=True, exist_ok=True)
    return d


# --- la décision (pure, testée) -------------------------------------------------------------------------------------------


def decider(maintenant: datetime, passes: list[dict], pretes: int, cren: dict, r: dict, a_relire: int = 0) -> tuple[bool, str]:
    """(lancer, raison). `passes` : les passes déjà faites ({"debut": ISO local, ...}), `pretes` : expériences prêtes et pas
    encore passées au banc, `a_relire` : propositions du researcher qui attendent `claude:ok`, `cren` : factory.creneau(maintenant).
    Les arrêts et le verrou sont vus avant, par `etat_bloquant`."""
    if pretes >= r["seuil"]:
        return False, f"file fournie : {pretes} expérience(s) prête(s), seuil {r['seuil']}"
    if pretes + a_relire >= r["seuil"]:
        return False, f"{a_relire} proposition(s) du researcher attendent {factory.LABEL_OK} (relecture humaine)"
    debuts = sorted(datetime.fromisoformat(p["debut"]) for p in passes if p.get("debut"))
    du_jour = [d for d in debuts if d.date() == maintenant.date()]
    if len(du_jour) >= r["max_par_jour"]:
        return False, f"plafond du jour atteint : {len(du_jour)} passe(s) sur {r['max_par_jour']}"
    if debuts and maintenant - debuts[-1] < timedelta(hours=r["ecart_min_h"]):
        return False, f"dernière passe commencée à {debuts[-1]:%H:%M}, écart minimal {r['ecart_min_h']} h"
    if cren["en_cours"]:
        return True, f"créneau en cours, {pretes} expérience(s) prête(s) pour un seuil de {r['seuil']}"
    reste = cren["debut"] - maintenant
    heures = reste.total_seconds() / 3600
    if reste <= timedelta(hours=r["avance_h"]):
        return True, f"créneau dans {heures:.1f} h, {pretes} expérience(s) prête(s) pour un seuil de {r['seuil']}"
    return False, f"hors créneau, rien ne presse : prochain créneau dans {heures:.1f} h (passe à moins de {r['avance_h']} h)"


def issue_passe(code: int | None, nouvelles: list[int]) -> str:
    """ok : au moins une expérience nouvelle (issue + branche poussée) ; vide : la passe a fini sans en préparer ; echec : erreur ou délai dépassé."""
    if code != 0:
        return "echec"
    return "ok" if nouvelles else "vide"


def vides_de_suite(passes: list[dict]) -> int:
    """Les dernières passes vides de suite. Une passe en échec (réseau, Claude introuvable, délai) n'en est pas une et ne remet
    pas le compte à zéro : le plafond du jour borne déjà son coût, et une panne passagère n'arrête pas le researcher."""
    n = 0
    for p in reversed(passes):
        if p.get("issue") == "ok":
            break
        if p.get("issue") == "vide":
            n += 1
    return n


def commande(r: dict, prompt: str, reglages: Path) -> list[str]:
    exe = shutil.which(r["commande"][0]) or r["commande"][0]
    modele = ["--model", r["modele"]] if r.get("modele") else []
    # « -- » termine les options : le texte de la demande n'est jamais lu comme une option.
    return [exe, *r["commande"][1:], "--agent", r["agent"], "--permission-mode", r["permissions"], "--settings", str(reglages), *modele, "-p", "--", prompt]


def mediane_retenue(config: dict) -> float | None:
    """La médiane du temps de calcul natif / durée de la vidéo du dernier retenu (#53) ; None si elle n'est pas mesurée."""
    champ = factory.champion_figures(config)
    try:
        rapport = (factory.lire_json(Path(champ["score_json"]), None) or {}).get("rapport_temps") if champ else None
    except (OSError, ValueError):
        return None  # la factory, elle, refuse de rien lancer sans ce fichier : la passe n'a pas à en mourir
    return rapport["mediane"] if rapport else None


def consigne_vitesse(mediane: float | None) -> str:
    """La part de la vitesse dans la passe (#53) : le temps est une contrainte, une proposition au moins tant qu'elle n'est pas tenue."""
    if mediane is not None and mediane <= 1:
        return f"Temps de calcul natif / durée de la vidéo du dernier retenu : médiane {mediane:g}, la cible (1) est tenue : vitesse facultative. "
    mesure = "pas encore mesuré en natif" if mediane is None else f"médiane {mediane:g}, au-dessus de la cible (1)"
    return (
        f"Temps de calcul natif / durée de la vidéo du dernier retenu : {mesure}. Au moins une de ces expériences vise le temps de calcul "
        "(`etage: amont` et `but: vitesse` dans le bloc factory, piste E5). "
    )


def consigne_rotations(config: dict) -> str:
    """Le garde-fou sur les saltos et les vrilles (#73), avec les nombres à tenir contre le dernier retenu."""
    champ = factory.champion_figures(config)
    try:
        contre = json.loads(Path(champ["score_json"]).read_text(encoding="utf-8")) if champ else None
        planchers = figures.planchers_rotations(contre, factory.plus_hauts_rotations(config, champ["jeu"])) if contre else {}
        nombres = " et ".join(
            f"{planchers[k]} figures avec {quoi} bien nommées sur {contre['effectifs'][figures.ROTATIONS[k][1]]}"
            for k, quoi in (("salto_ok", "salto"), ("vrille_ok", "vrille"))
            if k in planchers
        )
    except (OSError, ValueError, KeyError, TypeError):
        nombres = ""  # la factory, elle, refuse de rien lancer sans ces fichiers : la passe n'a pas à en mourir
    regle = "Un essai qui perd des saltos ou des vrilles est refusé, même si son F1 monte (justesse comme vitesse)"
    return f"{regle} : au réglage, au moins {nombres}. " if nombres else f"{regle}. "


ARRET_NOMMAGE = 5  # expériences de nommage de suite non retenues : le critère d'arrêt se vérifie avant d'en proposer d'autres


def nommages_non_retenus(config: dict) -> int:
    """Les dernières expériences de nommage jugées de suite sans être retenues (échecs exclus)."""
    resultats = [factory.lire_json(Path(d) / "resultat.json", None) for d in factory.lire_json(config["donnees"] / "faits-figures.json", {}).values()]
    n = 0
    for x in sorted((x for x in resultats if x and x.get("decision") and x.get("etage") == "nommage"), key=lambda x: str(x.get("at")), reverse=True):
        if x["decision"]["retenue"]:
            break
        n += 1
    return n


def consigne_arret(n: int) -> str:
    if n < ARRET_NOMMAGE:
        return ""
    return (
        f"{n} expériences de nommage de suite non retenues : avant toute autre, trace la courbe d'apprentissage sur le jeu d'entraînement. "
        "Si elle monte encore, ce sont les notes qui manquent ; si elle est plate, c'est le capteur : écris-le en tête des findings et ne "
        "propose plus de nommage (critère d'arrêt). "
    )


def demande(config: dict, r: dict, findings: Path, pretes: list[dict]) -> str:
    file = ", ".join(f"#{e['issue']} ({e['branche']})" for e in pretes) or "aucune"
    labels = f"{factory.LABEL_FILE}, {LABEL_RECHERCHE}" + (f", {factory.LABEL_OK}" if r["file_auto"] else "")
    entree = (
        "elles entrent seules en file"
        if r["file_auto"]
        else f"la session « {r['relecteur']} » les relira et les accordera ; ne pose jamais {factory.LABEL_OK} et ne touche pas aux accords"
    )
    return (
        "Passe de recherche de la factory (tools/factory/README.md, « Le researcher »). "
        f"Configuration de la factory : {config['chemin']}. Données : {config['donnees']}. Findings : {findings}. "
        f"Expériences prêtes en file : {file}. Prépare {r['a_preparer']} expérience(s) nouvelle(s), "
        f"labels de leurs issues : {labels} ({entree}). Notes d'entraînement, les seules que tu lis : "
        f"{jeux.dossier(config) / 'entrainement.json'}. {consigne_vitesse(mediane_retenue(config))}{consigne_rotations(config)}{consigne_arret(nommages_non_retenus(config))}"
        "Puis mets les findings à jour."
    )


# --- l'état et le verrou --------------------------------------------------------------------------------------------------


def vivant(pid: int) -> bool:
    """Le processus existe et c'est un python (un pid est réutilisé après un redémarrage). Jamais os.kill(pid, 0) sous
    Windows : il y termine le processus. Une réponse absente ou en erreur laisse un doute : la passe est dite vivante."""
    if os.name == "nt":
        try:
            # En octets : tasklist écrit dans la page de code du poste, que python -X utf8 ne sait pas lire.
            lu = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, check=False)
        except OSError:
            return True
        sortie = lu.stdout or b""
        return lu.returncode != 0 or not sortie.strip() or b"python" in sortie.lower()
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def passe_vivante(config: dict, maintenant: datetime | None = None, vivant=None, par_recherche: bool = False) -> str | None:
    """Une passe tourne : sa description. Sinon, nettoie ce qu'une passe morte a pu laisser (verrou, même illisible ;
    contrôle des accords contre la copie, qui arrête le researcher s'ils ont changé) et rend None. Appelée par recherche.py
    (`par_recherche`) et par la factory (`file`, `accorder`) : le nettoyage ne dépend pas de la tâche du researcher, retirée
    quand il est désactivé. Un processus encore vivant au-delà de la durée maximale n'est libéré que par recherche.py."""
    maintenant = maintenant or datetime.now()
    vivant = vivant or globals()["vivant"]
    d = dossier(config)
    f = d / "verrou.json"
    try:
        duree = reglage(config)["duree_max_min"]
    except ValueError:
        duree = REGLAGE["duree_max_min"]  # une config fautive ne fait pas passer une passe vivante pour morte
    if f.exists():
        try:
            texte_lu = f.read_bytes()
        except FileNotFoundError:
            texte_lu = None
        try:
            verrou = json.loads(texte_lu)
            pid, debut = int(verrou["pid"]), datetime.fromisoformat(verrou["debut"])
        except (KeyError, TypeError, ValueError):
            pid = debut = None  # verrou illisible (ou disparu) : passe morte
        if pid is not None and vivant(pid):
            if maintenant - debut < timedelta(minutes=duree + 30) or not par_recherche:
                return f"une passe de recherche est en cours depuis {debut:%H:%M}"
        try:
            if f.read_bytes() != texte_lu:  # réécrit entre-temps par une passe qui démarre
                return "une passe de recherche démarre"
        except FileNotFoundError:
            pass
        f.unlink(missing_ok=True)  # passe morte (redémarrage, tâche tuée) : elle ne bloque plus
    elif accords.chemin_avant(config).exists() and f.exists():
        return "une passe de recherche démarre"  # verrou écrit avant la copie : ils sont apparus entre nos deux regards
    surveiller_accords(config, maintenant)
    return None


def etat_bloquant(config: dict, r: dict, maintenant: datetime, vivant=vivant) -> str | None:
    """La raison de ne rien lancer avant même de regarder la file : passe en cours, factory suspendue, researcher arrêté.
    Une passe morte est nettoyée d'abord, même researcher arrêté."""
    en_cours = passe_vivante(config, maintenant, vivant, par_recherche=True)
    if en_cours:
        return en_cours
    if (Path(config["donnees"]) / "arret").exists():
        return "factory suspendue (fichier arret)"
    arret = dossier(config) / "arret"
    if arret.exists():
        return "researcher arrêté : " + arret.read_text(encoding="utf-8").strip().splitlines()[0]
    if accords.accord_en_cours(config):
        return "un accord du relecteur est en cours"
    return metrique_absente(config)


def metrique_absente(config: dict) -> str | None:
    """Pas de passe tant que la mesure n'est pas en place (#53) : jeux de figures importés et mesure de départ (E0) faite. Sans elle,
    le researcher viserait à l'aveugle."""
    jeu, raison = jeux.charger(config)
    if jeu is None:
        return raison
    champ = factory.champion_figures(config)
    return None if champ and champ.get("jeu") == jeu["nom"] else "mesure de départ (E0) pas encore faite sur le jeu de figures actuel"


def surveiller_accords(config: dict, maintenant: datetime, memoire: dict | None = None) -> bool:
    """Si le fichier des accords a changé pendant la passe (copie du début), remet le contenu d'avant, garde la version
    modifiée à part et arrête le researcher. Vrai si c'était le cas."""
    garde = accords.retablir_apres_passe(config, maintenant, memoire)
    if not garde:
        return False
    (dossier(config) / "arret").write_text(
        f"Le fichier des accords a changé pendant une passe ({maintenant:%Y-%m-%d %H:%M}) : contenu d'avant remis, version "
        f"modifiée gardée dans {garde.name}. Lire le journal de la passe, puis supprimer ce fichier pour reprendre.\n",
        encoding="utf-8",
    )
    return True


def refusee(commit: str) -> bool:
    """La branche demande le décodage matériel (#81) : la factory ne la prendra jamais. Quand git ne permet pas de le dire, elle garde
    sa place dans les comptes (une panne ne fait pas croire la file vide) ; la factory, elle, ne la lancera pas sans contrôle."""
    try:
        return materiel.refus_commit(commit) is not None
    except RuntimeError:
        return False


def nouvelles(config: dict, avant: set[int], issues: list[dict]) -> list[int]:
    """Les issues factory ouvertes pendant la passe dont la branche est sur GitHub, qu'elles soient déjà passées au banc ou en
    attente de `claude:ok` : la factory peut en avoir jugé une avant la fin de la passe."""
    sorties = []
    for issue in sorted(issues, key=lambda i: i["number"]):
        if issue["number"] in avant:
            continue
        try:
            spec = factory.lire_spec(issue.get("body") or "")
        except ValueError:
            continue
        commit = factory.branche_existe(config["depot"], spec["branche"]) if spec else None
        if commit and not refusee(commit):  # une branche refusée (#81) n'est pas une expérience prête
            sorties.append(issue["number"])
    return sorties


def issues_factory(config: dict, etat: str = "all") -> list[dict]:
    """Les issues factory (les plus récentes d'abord) : `open` pour la file, `all` pour repérer celles qu'ouvre une passe."""
    return json.loads(
        factory.gh(
            "issue", "list", "-R", config["depot"], "--state", etat, "--label", factory.LABEL_FILE,
            "--limit", "200", "--json", "number,title,body,labels,state",
        )  # fmt: skip
    )


def a_relire(issues: list[dict]) -> list[int]:
    """Les propositions ouvertes du researcher qui attendent `claude:ok` (et pas encore jugées)."""
    sorties = []
    for issue in issues:
        labels = {l["name"] for l in issue.get("labels") or []}
        ouverte = issue.get("state", "OPEN").upper() == "OPEN"
        if ouverte and LABEL_RECHERCHE in labels and not labels & {factory.LABEL_OK, factory.LABEL_A_VALIDER}:
            sorties.append(issue["number"])
    return sorted(sorties)


def proposition_refusee(config: dict, issue: dict) -> bool:
    """Une proposition que `accorder` refusera toujours (#81) n'attend pas de relecture : elle ne retient pas la passe suivante."""
    try:
        spec = factory.lire_spec(issue.get("body") or "")
    except ValueError:
        return False
    commit = factory.branche_existe(config["depot"], spec["branche"]) if spec else None
    return bool(commit) and refusee(commit)


def experiences(config: dict) -> tuple[list[dict], set[int], list[int]]:
    """(les expériences prêtes pas encore passées au banc, les numéros de toutes les issues factory, fermées comprises, les
    propositions du researcher à relire)."""
    toutes = issues_factory(config)
    issues = issues_factory(config, "open")
    nom_jeu = (jeux.charger(config)[0] or {}).get("nom")
    candidates, _ = factory.candidates(issues)
    par_numero = {i["number"]: i for i in issues}
    pretes, relire = [], [n for n in a_relire(issues) if not proposition_refusee(config, par_numero[n])]
    lus = accords.lire(config)
    for exp in candidates:
        commit = factory.branche_existe(config["depot"], exp["branche"])
        if not commit:
            continue  # branche pas encore poussée : ni prête ni à relire
        if refusee(commit):
            continue  # elle demande le décodage matériel (#81) : la file la refuse, elle ne la remplit pas
        if factory.refus_relecture(config, par_numero[exp["issue"]], commit, lus):
            relire.append(exp["issue"])  # pas d'accord du relecteur pour ce commit : la factory ne la prendra pas
            continue
        if not factory.deja_jugee(config, exp["issue"], commit, nom_jeu):
            pretes.append({**exp, "commit": commit})
    return pretes, {i["number"] for i in toutes}, sorted(relire)


def empreinte(chemin: Path) -> str | None:
    return hashlib.sha256(chemin.read_bytes()).hexdigest() if chemin.exists() else None


# --- la passe -------------------------------------------------------------------------------------------------------------


def preparer_arbre(r: dict) -> Path:
    """Un arbre de travail détaché sur origin/main, propre (les dépendances ignorées par git restent)."""
    arbre = Path(r["arbre"]) if r.get("arbre") else RACINE / ".claude" / "worktrees" / "recherche"
    factory.git("-C", str(RACINE), "fetch", "--quiet", "origin")
    if not (arbre / ".git").exists():
        factory.git("-C", str(RACINE), "worktree", "prune")
        factory.git("-C", str(RACINE), "worktree", "add", "--quiet", "--detach", "--force", str(arbre), "origin/main")
    else:
        factory.git("-C", str(arbre), "checkout", "--quiet", "--detach", "--force", "origin/main")
        factory.git("-C", str(arbre), "reset", "--quiet", "--hard")
        factory.git("-C", str(arbre), "clean", "-fdq")
    return arbre


class Tache:
    """Un objet tâche Windows (Job Object) qui tue tous ses processus quand il se ferme : un processus que la passe laisserait
    tourner après sa fin (pour écrire les accords, par exemple) meurt avec elle. Ailleurs, rien."""

    def __init__(self):
        self.h = None
        if os.name != "nt":
            return
        import ctypes
        from ctypes import wintypes

        class Limites(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
            ]  # fmt: skip

        class Compteurs(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("R", "W", "O", "RT", "WT", "OT")]

        class Etendues(ctypes.Structure):
            _fields_ = [
                ("Basic", Limites), ("Io", Compteurs), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]  # fmt: skip

        k = ctypes.windll.kernel32
        k.CreateJobObjectW.restype = wintypes.HANDLE
        h = k.CreateJobObjectW(None, None)
        if not h:
            return
        e = Etendues()
        e.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, sans BREAKAWAY_OK : aucun enfant ne s'en échappe
        if not k.SetInformationJobObject(wintypes.HANDLE(h), 9, ctypes.byref(e), ctypes.sizeof(e)):
            k.CloseHandle(wintypes.HANDLE(h))
            return
        self.h, self.k, self.wt = h, k, wintypes

    def ajouter(self, pid: int) -> bool:
        if not self.h:
            return False
        p = self.k.OpenProcess(0x1F0FFF, False, pid)  # PROCESS_ALL_ACCESS
        if not p:
            return False
        try:
            return bool(self.k.AssignProcessToJobObject(self.wt.HANDLE(self.h), self.wt.HANDLE(p)))
        finally:
            self.k.CloseHandle(self.wt.HANDLE(p))

    def fermer(self) -> None:
        if self.h:
            self.k.CloseHandle(self.wt.HANDLE(self.h))  # tue tout ce qui reste de la passe
            self.h = None


def executer(cmd: list[str], arbre: Path, journal: Path, delai_s: int, config_chemin: str, env_passe: dict | None = None) -> int | None:
    """Lance la session et attend sa fin, en priorité basse (héritée par ses enfants), dans un objet tâche : à la fin, tout ce
    qu'elle a lancé est arrêté. None : délai dépassé, arbre tué."""
    env = {**os.environ, **(env_passe or {}), **factory.SANS_INVITE, "TRAMPOVISION_FACTORY_CONFIG": config_chemin}
    env = materiel.env_logiciel(env)  # en dernier : la configuration ne peut pas le défaire
    options = {}
    if os.name == "nt":
        # Suspendu le temps d'entrer dans l'objet tâche : aucun enfant ne naît avant.
        options["creationflags"] = subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.CREATE_NEW_PROCESS_GROUP | 0x4  # CREATE_SUSPENDED
    tache = Tache()
    with open(journal, "w", encoding="utf-8") as sortie:
        p = subprocess.Popen(cmd, cwd=arbre, env=env, stdin=subprocess.DEVNULL, stdout=sortie, stderr=subprocess.STDOUT, **options)
        try:
            if os.name == "nt":
                if not tache.ajouter(p.pid):
                    p.kill()
                    p.wait()
                    raise OSError("objet tâche indisponible : passe non lancée")
                try:
                    reprendre(p.pid)
                except OSError:
                    p.kill()
                    p.wait()
                    raise
            try:
                return p.wait(timeout=delai_s)
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, check=False)
                p.kill()
                p.wait()
                return None
        finally:
            tache.fermer()


def reprendre(pid: int) -> None:
    """Relance les fils d'exécution d'un processus créé suspendu."""
    import ctypes
    from ctypes import wintypes

    class TE(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ThreadID", wintypes.DWORD),
            ("th32OwnerProcessID", wintypes.DWORD), ("tpBasePri", ctypes.c_long), ("tpDeltaPri", ctypes.c_long), ("dwFlags", wintypes.DWORD),
        ]  # fmt: skip

    k = ctypes.windll.kernel32
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.OpenThread.restype = wintypes.HANDLE
    k.ResumeThread.restype = wintypes.DWORD
    snap = k.CreateToolhelp32Snapshot(0x4, 0)  # TH32CS_SNAPTHREAD
    if not snap or snap == wintypes.HANDLE(-1).value:
        raise OSError("passe : liste des fils d'exécution illisible")
    repris = 0
    try:
        e = TE()
        e.dwSize = ctypes.sizeof(TE)
        ok = k.Thread32First(snap, ctypes.byref(e))
        while ok:
            if e.th32OwnerProcessID == pid:
                t = k.OpenThread(0x0002, False, e.th32ThreadID)  # THREAD_SUSPEND_RESUME
                if t:
                    repris += k.ResumeThread(wintypes.HANDLE(t)) != 0xFFFFFFFF
                    k.CloseHandle(wintypes.HANDLE(t))
            ok = k.Thread32Next(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(wintypes.HANDLE(snap))
    if not repris:
        raise OSError("passe : impossible de la relancer après son entrée dans l'objet tâche")


def resume_passe(passe: dict) -> str:
    nouvelles = ", ".join(f"#{n}" for n in passe.get("nouvelles") or []) or "aucune"
    texte = {"ok": "expériences prêtes", "vide": "aucune expérience prête", "echec": "échec"}[passe["issue"]]
    return f"recherche : {texte} ({nouvelles}) ; file avant : {passe.get('file_avant', 0)}" + (f" ; {passe['erreur']}" if passe.get("erreur") else "")


def cmd_passe(config: dict, r: dict, essai: bool, maintenant: datetime | None = None, executer=executer, vivant=vivant) -> dict:
    maintenant = maintenant or datetime.now()
    d = dossier(config)
    bloque = etat_bloquant(config, r, maintenant, vivant) or envoi.manque(RACINE) or materiel.manque_crochet()
    if bloque:
        return {"lancer": False, "raison": bloque}
    etat = factory.lire_json(d / "etat.json", {"passes": []})
    pretes, ouvertes, relire = experiences(config)
    cren = factory.creneau(maintenant, factory.reglage_creneaux(config))
    lancer, raison = decider(maintenant, etat["passes"], len(pretes), cren, r, len(relire))
    if not lancer or essai:
        sortie = {"lancer": lancer, "raison": raison, "pretes": [e["issue"] for e in pretes], "a_relire": relire}
        return {**sortie, **({"essai": True} if essai else {})}

    findings = d / "findings.md"
    passe = {"debut": maintenant.isoformat(timespec="seconds"), "file_avant": len(pretes), "raison": raison}
    factory.ecrire_json(d / "verrou.json", {"pid": os.getpid(), "debut": passe["debut"]})
    etat["passes"].append(passe)
    factory.ecrire_json(d / "etat.json", etat)  # le plafond compte la passe dès son début, même si elle meurt
    avant = empreinte(findings)
    memoire = None
    code = None
    try:
        memoire = accords.garder_avant_passe(config)  # `accorder` refuse pendant la passe : le fichier ne doit pas bouger
        arbre = preparer_arbre(r)
        reglages = d / "reglages-passe.json"  # le crochet qui bloque une demande de décodage matériel (#81)
        factory.ecrire_json(reglages, materiel.reglages_passe())
        cmd = commande(r, demande(config, r, findings, pretes), reglages)
        journal = d / f"passe-{maintenant:%Y-%m-%d-%H%M}.log"
        code = executer(cmd, arbre, journal, int(r["duree_max_min"] * 60), str(config["chemin"]), r["env"])
        if code is None:
            passe["erreur"] = f"arrêtée après {r['duree_max_min']} min"
        elif code:
            passe["erreur"] = f"code de sortie {code}"
        passe["nouvelles"] = nouvelles(config, ouvertes, issues_factory(config))
    except (RuntimeError, OSError, ValueError) as e:
        passe["erreur"] = suivi.sans_chemin(str(e))[:300]
        passe.setdefault("nouvelles", [])
        if code == 0:
            code = 1  # une passe dont on ne peut pas lire le résultat n'est pas réussie
    finally:
        fin = datetime.now()
        modifies = surveiller_accords(config, fin, memoire)
    if modifies:
        passe["erreur"] = "accords modifiés pendant la passe : contenu d'avant remis, researcher arrêté"
        code = code or 1
    passe.update(
        {
            "fin": fin.isoformat(timespec="seconds"),
            "issue": issue_passe(code, passe.get("nouvelles") or []),
            "findings_modifie": empreinte(findings) != avant,
        }
    )
    factory.ecrire_json(d / "etat.json", etat)
    (d / "verrou.json").unlink(missing_ok=True)
    factory.noter_journal(
        config["donnees"],
        {
            "at": suivi.iso(maintenant.astimezone(timezone.utc)),
            "run": "research-agent",
            "outcome": passe["issue"],
            "duration_s": max(0, int((fin - maintenant).total_seconds())),
            "entry": suivi.sans_chemin(resume_passe(passe))[:400],
        },
    )
    if vides_de_suite(etat["passes"]) >= VIDES_MAX:
        (d / "arret").write_text(
            f"{VIDES_MAX} passes vides de suite (dernière : {passe['debut']}). Lire les findings et le journal de la "
            "passe, puis supprimer ce fichier pour reprendre.\n",
            encoding="utf-8",
        )
    return {"lancer": True, "raison": raison, "passe": passe}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("commande", choices=("doit", "passe"))
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--essai", action="store_true", help="passe : montre la décision sans rien lancer")
    p.add_argument("--maintenant", help="l'heure locale à juger (ISO 8601), maintenant sinon")
    a = p.parse_args()
    config = factory.lire_config(a.config)
    config["chemin"] = str(a.config.resolve())
    try:
        r = reglage(config)
    except ValueError as e:
        sys.exit(f"config : {e}")
    maintenant = datetime.fromisoformat(a.maintenant).replace(tzinfo=None) if a.maintenant else None
    if a.commande == "passe" and not a.essai and r["actif"] is not True:
        # Le nettoyage d'une passe morte (verrou, contrôle des accords) se fait quand même.
        etat_bloquant(config, r, maintenant or datetime.now())
        sys.exit("[recherche] researcher inactif (recherche.actif de la config) : aucune passe")
    try:
        resultat = cmd_passe(config, r, essai=a.essai or a.commande == "doit", maintenant=maintenant)
    except RuntimeError as e:  # GitHub injoignable : rien n'est lancé, la passe suivante réessaie
        sys.exit(f"[recherche] {suivi.sans_chemin(str(e))}")
    print(json.dumps(resultat, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
