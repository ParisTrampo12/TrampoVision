"""Accords du relecteur pour les expériences de la factory quand le researcher est actif (#39, décisions de Nicolas du 14/12).

La passe de recherche et les humains utilisent le même compte GitHub sur le serveur : un label `claude:ok` ne dit donc pas qui
a relu, et une passe détournée pourrait ouvrir une issue sans le label `recherche` ou pousser sur la branche d'une autre
expérience. Quand `recherche.actif` est vrai (et `file_auto` faux), **toute** expérience n'entre en file qu'avec un accord du
relecteur (la session « Trampo - Pilotage - srv » par défaut, `recherche.relecteur`), rangé hors du dépôt dans
`<données>/accords.json` et lié au commit exact relu : une branche poussée après l'accord n'est plus accordée.

    python factory.py accorder --config <config.json> --issue N --commit <sha relu>

Ce que la passe ne peut pas faire sans qu'on le voie :
- poser l'accord par la commande : `accorder` exige que le processus descende de la session du relecteur (fichier de session
  de Claude Code portant ce nom, pid ancêtre dont l'heure de création est celle du fichier), et refuse pendant une passe ;
- écrire le fichier elle-même : pendant une passe, aucun accord ne compte ; recherche.py garde une copie du fichier au début
  (`recherche/accords-avant-passe.json`, et en mémoire) et, à la fin (ou au nettoyage d'une passe morte), si le fichier a
  changé, remet le contenu d'avant, garde la version modifiée à part et arrête le researcher. La passe tourne dans un objet
  tâche Windows : rien de ce qu'elle lance ne lui survit.
Reste hors de portée de ces gardes une passe tuée après avoir effacé aussi le verrou et la copie, ou qui forge un fichier de
session. La relecture du diff par le pilote reste la vraie barrière.
"""

from __future__ import annotations

import json
import os
import re
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

RELECTEUR = "Trampo - Pilotage - srv"
FICHIER = "accords.json"
AVANT_PASSE = "accords-avant-passe.json"  # dans recherche/ des données
VERROU_ACCORD = "accords.verrou"
VERROU_ACCORD_MAX = timedelta(minutes=10)
SHA = re.compile(r"^[0-9a-f]{40}$")


class Refus(Exception):
    """L'accord ne peut pas être posé : la raison, à dire telle quelle."""


def chemin(config: dict) -> Path:
    return Path(config["donnees"]) / FICHIER


def _liste(texte: str | None) -> list[dict]:
    try:
        valeur = json.loads(texte or "")
    except ValueError:
        return []
    return [a for a in valeur if isinstance(a, dict)] if isinstance(valeur, list) else []


def lire(config: dict) -> list[dict]:
    """Les accords, du plus ancien au plus récent ; un fichier absent ou illisible n'accorde rien. Pendant une passe (verrou
    ou copie de début de passe présents), aucun : la passe pourrait réécrire le fichier et sa copie, les expériences
    attendent sa fin et le contrôle des accords qui la suit."""
    if passe_ouverte(config):
        return []
    try:
        return _liste(chemin(config).read_text(encoding="utf-8"))
    except OSError:
        return []


def passe_ouverte(config: dict) -> bool:
    d = Path(config["donnees"]) / "recherche"
    return (d / "verrou.json").exists() or (d / AVANT_PASSE).exists()


def accorde(config: dict, issue: int, commit: str | None, accords: list[dict] | None = None) -> bool:
    """Un accord porte sur cette issue et sur ce commit exact."""
    if not commit:
        return False
    return any(a.get("issue") == issue and a.get("commit") == commit for a in (lire(config) if accords is None else accords))


def exige(config: dict, labels: set[str] | None = None) -> bool:
    """Sans `file_auto`, un accord est exigé pour toute expérience quand le researcher est actif ou l'a été (le fichier des
    accords existe : une issue ouverte par une passe d'alors n'a pas forcément le label), et toujours pour une proposition du
    researcher (label `recherche`). Pour lever la garde après l'arrêt du researcher : retirer `accords.json` à la main."""
    r = config.get("recherche") or {}
    if r.get("file_auto") is True:
        return False
    return r.get("actif") is True or chemin(config).exists() or "recherche" in (labels or set())


def relecteur(config: dict) -> str:
    return ((config.get("recherche") or {}).get("relecteur") or RELECTEUR).strip()


# --- la session du relecteur ----------------------------------------------------------------------------------------------


def parents_windows() -> dict[int, int]:
    """{pid: pid parent} de tous les processus (Windows, ToolHelp32). {} ailleurs ou en cas d'échec."""
    if os.name != "nt":
        return {}
    import ctypes
    from ctypes import wintypes

    class PE(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_char * 260),
        ]  # fmt: skip

    k = ctypes.windll.kernel32
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    h = k.CreateToolhelp32Snapshot(0x2, 0)
    if not h or h == wintypes.HANDLE(-1).value:
        return {}
    sortie = {}
    try:
        e = PE()
        e.dwSize = ctypes.sizeof(PE)
        ok = k.Process32First(h, ctypes.byref(e))
        while ok:
            sortie[int(e.th32ProcessID)] = int(e.th32ParentProcessID)
            ok = k.Process32Next(h, ctypes.byref(e))
    finally:
        k.CloseHandle(h)
    return sortie


def creation_windows(pid: int) -> str | None:
    """L'heure de création du processus (FILETIME en texte, comme `procStart` des fichiers de session), ou None."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    k = ctypes.windll.kernel32
    k.OpenProcess.restype = wintypes.HANDLE
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        t = [wintypes.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h, *(ctypes.byref(x) for x in t)):
            return None
        return str((t[0].dwHighDateTime << 32) | t[0].dwLowDateTime)
    finally:
        k.CloseHandle(h)


def session_relecteur(nom: str, profil: Path | None = None, parents: dict[int, int] | None = None, pid: int | None = None, creation=None, quoi: str = "accorder") -> int:
    """Le pid de la session Claude Code nommée `nom` dont ce processus descend ; sinon Refus. Le pid doit encore être celui
    de la session : l'heure de création du processus est celle notée dans le fichier (`procStart`), un pid réutilisé après
    la fin de la session ne compte pas. `quoi` : la commande réservée (accorder, importer, test scellé), pour le message."""
    profil = Path(profil or os.environ.get("USERPROFILE") or Path.home())
    sessions: dict[int, str] = {}
    for d in profil.glob(".claude*"):
        for f in sorted((d / "sessions").glob("*.json")) if (d / "sessions").is_dir() else []:
            try:
                j = json.loads(f.read_text(encoding="utf-8-sig"))
                if isinstance(j, dict) and str(j.get("name") or "") == nom and j.get("procStart"):
                    sessions[int(j.get("pid") or f.stem)] = str(j["procStart"])
            except (OSError, ValueError):
                continue
    if not sessions:
        raise Refus(f"{quoi} : aucune session « {nom} » ouverte sur ce poste")
    creation = creation or creation_windows
    parents = parents_windows() if parents is None else parents
    n, vus = pid or os.getpid(), set()
    while n and n not in vus:
        if n in sessions and creation(n) == sessions[n]:
            return n
        vus.add(n)
        n = parents.get(n)
    raise Refus(f"{quoi} : ce processus ne descend pas de la session « {nom} » (réservé au relecteur)")


# --- écrire un accord -----------------------------------------------------------------------------------------------------


@contextmanager
def verrou_accord(config: dict, maintenant: datetime | None = None):
    """Un accord à la fois, et aucune passe ne démarre pendant ce temps (recherche.py lit `accord_en_cours`)."""
    f = Path(config["donnees"]) / VERROU_ACCORD
    f.parent.mkdir(parents=True, exist_ok=True)
    if accord_en_cours(config, maintenant):
        raise Refus("accorder : un autre accord est en cours ; réessayer dans un instant")
    f.unlink(missing_ok=True)  # verrou périmé
    try:
        with open(f, "x", encoding="utf-8") as h:
            h.write((maintenant or datetime.now()).isoformat(timespec="seconds"))
    except FileExistsError:
        raise Refus("accorder : un autre accord est en cours ; réessayer dans un instant") from None
    try:
        yield
    finally:
        f.unlink(missing_ok=True)


def accord_en_cours(config: dict, maintenant: datetime | None = None) -> bool:
    f = Path(config["donnees"]) / VERROU_ACCORD
    try:
        debut = datetime.fromisoformat(f.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return f.exists()
    return (maintenant or datetime.now()) - debut < VERROU_ACCORD_MAX


def ajouter(config: dict, issue: int, commit: str, branche: str, par: str, maintenant: datetime | None = None) -> dict:
    """Ajoute l'accord (une seule fois par issue et commit) et le rend."""
    if not SHA.match(commit or ""):
        raise Refus("accorder : --commit attend l'empreinte complète du commit relu (40 caractères)")
    f = chemin(config)
    try:
        accords = _liste(f.read_text(encoding="utf-8"))
    except OSError:
        accords = []
    entree = {
        "issue": issue,
        "commit": commit,
        "branche": branche,
        "par": par,
        "le": (maintenant or datetime.now()).astimezone().isoformat(timespec="seconds"),
    }
    if not accorde(config, issue, commit, accords):
        f.parent.mkdir(parents=True, exist_ok=True)
        provisoire = f.with_suffix(".tmp")
        provisoire.write_text(json.dumps([*accords, entree], ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        provisoire.replace(f)
    return entree


# --- la garde d'une passe -------------------------------------------------------------------------------------------------


def chemin_avant(config: dict) -> Path:
    return Path(config["donnees"]) / "recherche" / AVANT_PASSE


def lire_avant(config: dict) -> dict | None:
    try:
        valeur = json.loads(chemin_avant(config).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return valeur if isinstance(valeur, dict) else None


def garder_avant_passe(config: dict) -> dict:
    """Début de passe : la copie du fichier des accords (ou son absence), sur disque et rendue (recherche.py la garde aussi
    en mémoire : effacer la copie sur disque ne cache rien)."""
    f = chemin(config)
    contenu = f.read_text(encoding="utf-8") if f.exists() else None
    avant = {"existait": contenu is not None, "contenu": contenu}
    g = chemin_avant(config)
    g.parent.mkdir(parents=True, exist_ok=True)
    g.write_text(json.dumps(avant, ensure_ascii=False), encoding="utf-8")
    return avant


def retablir_apres_passe(config: dict, maintenant: datetime | None = None, memoire: dict | None = None) -> Path | None:
    """Fin de passe (ou nettoyage d'une passe morte) : si le fichier des accords a changé depuis le début de la passe
    (`memoire`, sinon la copie sur disque), remet le contenu d'avant et garde la version modifiée à part (rendue). Retire la
    copie. Copie illisible : tous les accords sont mis de côté (rien ne prouve qu'ils précèdent la passe)."""
    g = chemin_avant(config)
    if memoire is None and not g.exists():
        return None
    avant = memoire or lire_avant(config) or {"existait": False, "contenu": None}
    f = chemin(config)
    apres = f.read_text(encoding="utf-8") if f.exists() else None
    garde = None
    if apres != avant.get("contenu") or f.exists() != bool(avant.get("existait")):
        garde = f.with_name(f"accords-modifies-pendant-passe-{(maintenant or datetime.now()):%Y-%m-%d-%H%M%S}.json")
        garde.write_text(apres or "", encoding="utf-8")
        if avant.get("existait") and avant.get("contenu") is not None:
            f.write_text(avant["contenu"], encoding="utf-8")
        else:
            f.unlink(missing_ok=True)
    g.unlink(missing_ok=True)
    return garde
