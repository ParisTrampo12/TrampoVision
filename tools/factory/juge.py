"""Lance une expérience et la juge sur les figures nommées (#53). Appelé par nuit.ps1 depuis `main` ; l'expérience, elle, est
dans son arbre de travail (--racine). Elle ne reçoit jamais les notes des vidéos sur lesquelles elle est jugée.

    python juge.py juger --config <config.json> --racine <arbre> --sortie <dossier> --etage nommage|amont [--but justesse|vitesse]
    python juge.py test  --config <config.json> --racine <arbre du dernier retenu> --scelle <dossier>          (pilote seulement)

Ce que l'expérience fournit (contrat, tools/nommage/README.md) :
- `tools/nommage/nommer.py --demande <json> --sortie <json>` : nomme les sauts des vidéos demandées, à partir des poses ;
- `tools/nommage/amont.py --video <fichier> --id <id> --sortie <dossier> [--max <s>]` (étage « amont ») : les poses d'une vidéo,
  en natif, dans `<dossier>/<id>.pose.json`.

`juger` écrit dans <sortie> : predictions.json, score.json, score.md, et pour l'étage « amont » poses/ (avec temps.json) et
garde-fou/. Un échec y laisse cause.json, sans chemin ni identifiant : il finit dans une issue publique.

`test` est la seule lecture du test scellé : réservée à la session du relecteur, sur le commit du dernier retenu, une fois par
semaine au plus, et journalisée avant toute lecture (consultations.jsonl du dossier scellé, et une ligne sans résultat au
journal de la factory).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import accords  # noqa: E402
import factory  # noqa: E402
import figures  # noqa: E402
import jeux  # noqa: E402
import materiel  # noqa: E402
import suivi  # noqa: E402

NOMMER = Path("tools") / "nommage" / "nommer.py"
AMONT = Path("tools") / "nommage" / "amont.py"
BANC = Path(__file__).resolve().parents[1] / "reference" / "banc.py"
DELAI_MIN = 30  # par pli à nommer et par vidéo de l'étage amont (config figures.delai_min)
TEST_ECART = timedelta(days=7)


# Part des vidéos que la mesure de départ doit avoir analysées.
DEPART_ANALYSEES_MIN = 0.8


class Echec(Exception):
    """L'expérience ne peut pas être jugée : la cause, publiable telle quelle. `poste` : elle ne tient pas au code essayé."""

    def __init__(self, cause: str, poste: bool = False):
        super().__init__(cause)
        self.poste = poste


def executer(cmd: list[str], racine: Path, delai_s: float) -> int | None:
    """Le code de sortie, ou None au-delà du délai (tout l'arbre de processus est alors arrêté). La configuration de la factory
    n'est pas donnée à l'expérience, et la vidéo s'y décode par le processeur (#81)."""
    env = materiel.env_logiciel({k: v for k, v in os.environ.items() if not k.startswith("TRAMPOVISION_FACTORY")})
    p = subprocess.Popen(cmd, cwd=racine, stdin=subprocess.DEVNULL, env=env, start_new_session=os.name != "nt")
    try:
        return p.wait(timeout=delai_s)
    except subprocess.TimeoutExpired:
        return None
    finally:
        if p.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, check=False)
            else:
                os.killpg(p.pid, 9)
            p.wait()


def reglage(config: dict) -> dict:
    return config.get("figures") or {}


def delai_s(config: dict) -> float:
    return 60 * float(reglage(config).get("delai_min") or DELAI_MIN)


def python(config: dict) -> list[str]:
    return [str(config.get("python") or sys.executable), "-X", "utf8"]


def controler_decodage(config: dict, *racines: Path | None) -> None:
    """Avant tout calcul (#81) : rien dans ces arbres ne demande le matériel, et la garde du décodage logiciel est en place."""
    try:
        for racine in filter(None, racines):
            if refus := materiel.refus_arbre(racine):
                raise Echec(refus)
    except RuntimeError as e:
        raise Echec(str(e), poste=True) from None
    if manque := materiel.manque_python(python(config)):
        raise Echec(manque, poste=True)


# --- nommer -------------------------------------------------------------------------------------------------------------


def lire_predictions(chemin: Path, demandees: set[str]) -> dict[str, list[dict]]:
    """{videoId: sauts rendus}. Une vidéo demandée mais absente compte comme non analysée. Tout le reste doit être en règle : une
    prédiction mal formée est un échec de l'expérience, jamais un saut ignoré."""
    try:
        videos = json.loads(chemin.read_text(encoding="utf-8"))["videos"]
        sortie = {}
        for v, contenu in videos.items():
            if v not in demandees:
                raise ValueError("vidéo non demandée")
            sauts = []
            for s in contenu["sauts"]:
                apex, noms = s["apexS"], s.get("propositions") or []
                if isinstance(apex, bool) or not isinstance(apex, (int, float)) or not math.isfinite(apex):
                    raise ValueError("sommet illisible")
                noms = [{k: p.get(k) for k in ("somersaults", "direction", "halfTwists", "position", "figure_simple")} for p in noms[:3]]
                for n in noms:
                    figures.figure(n)
                sauts.append({"apexS": float(apex), "propositions": noms})
            sortie[v] = sauts
        return sortie
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise Echec("prédictions absentes ou mal formées (tools/nommage/README.md)") from None


def nommer(config: dict, racine: Path, travail: Path, videos: list[str], notes: dict[str, list[dict]], poses: dict[str, dict], nom: str) -> tuple[dict, float]:
    """Les sauts nommés de `videos` par l'expérience, qui n'a pour apprendre que `notes`, et le temps pris (s)."""
    script = racine / NOMMER
    if not script.exists():
        raise Echec("la branche n'a pas de tools/nommage/nommer.py : la mettre à jour depuis main")
    if set(videos) & set(notes):
        raise AssertionError("fuite : des vidéos à nommer sont dans les notes d'apprentissage")
    travail.mkdir(parents=True, exist_ok=True)
    fichier = lambda v: (poses.get(v) or {}).get("fichier")  # noqa: E731
    demande = {
        "videos": [{"videoId": v, "poses": fichier(v)} for v in videos if fichier(v)],
        "apprentissage": [{"videoId": v, "poses": fichier(v), "sauts": s} for v, s in sorted(notes.items()) if fichier(v)],
    }
    entree, sortie = travail / f"demande-{nom}.json", travail / f"predictions-{nom}.json"
    sortie.unlink(missing_ok=True)
    entree.write_text(json.dumps(demande, ensure_ascii=False), encoding="utf-8")
    debut = time.monotonic()
    code = executer([*python(config), str(script), "--demande", str(entree), "--sortie", str(sortie)], racine, delai_s(config))
    duree = time.monotonic() - debut
    if code != 0:
        raise Echec("le nommage a dépassé son délai" if code is None else f"le nommage a échoué (code {code})")
    return lire_predictions(sortie, {v["videoId"] for v in demande["videos"]}), duree


# --- l'étage amont --------------------------------------------------------------------------------------------------------


def video_de(analyse: Path) -> str | None:
    try:
        return json.loads(analyse.read_text(encoding="utf-8"))["source"]["videoId"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def calculer_poses(config: dict, racine: Path, sources: dict[str, Path], sortie: Path, max_s: float | None = None) -> dict[str, float | None]:
    """Les poses de chaque vidéo par la chaîne native de l'expérience, une à la fois, et le temps pris par chacune (s), chronométré
    ici : chargement des modèles et décodage compris. Une vidéo en échec reste sans poses (tous ses sauts sont manqués), temps None."""
    script = racine / AMONT
    if not script.exists():
        raise Echec("étage amont : la branche n'a pas de tools/nommage/amont.py (la chaîne native)")
    absentes = sum(1 for f in sources.values() if not f.is_file())
    if absentes:
        raise Echec(f"{absentes} vidéo(s) source introuvable(s) sur le poste", poste=True)
    sortie.mkdir(parents=True, exist_ok=True)
    temps = {}
    for v, f in sorted(sources.items()):
        cible = sortie / f"{v}.pose.json"
        cible.unlink(missing_ok=True)
        debut = time.monotonic()
        cmd = [*python(config), str(script), "--video", str(f), "--id", v, "--sortie", str(sortie)]
        code = executer([*cmd, *(["--max", f"{max_s:g}"] if max_s else [])], racine, delai_s(config))
        if code == 0 and cible.exists():
            temps[v] = round(time.monotonic() - debut, 2)
            # Le cache se relit par source.videoId (jeux.index_poses) : sans lui, ces poses seraient ignorées plus tard en silence.
            if video_de(cible) != v:
                raise Echec("étage amont : une analyse ne porte pas l'identifiant demandé (source.videoId)")
        else:
            temps[v] = None
            cible.unlink(missing_ok=True)
            print(f"[juge] {v} : pas de poses (code {code})", flush=True)
    if all(t is None for t in temps.values()):
        raise Echec("étage amont : aucune vidéo analysée")
    return temps


def rapports(temps: dict[str, float | None], nommage: dict[str, float], fiches: dict[str, dict], videos) -> dict[str, float | None]:
    """{vidéo: temps de calcul (poses et nommage) / durée}, None pour une vidéo que la chaîne n'a pas su analyser."""
    connues = [v for v in videos if v in temps and (fiches.get(v) or {}).get("duree_s")]
    return {v: None if temps[v] is None else round((temps[v] + nommage.get(v, 0.0)) / fiches[v]["duree_s"], 4) for v in connues}


def manifeste_de(base: Path) -> dict[str, dict]:
    try:
        return jeux.lire_manifeste(base)
    except OSError:
        raise Echec("base de vidéos inaccessible sur le poste", poste=True) from None


def sources_videos(config: dict, fiches: dict[str, dict]) -> dict[str, Path]:
    """Le fichier de chaque vidéo. Une vidéo d'entraînement absente du manifeste est écartée ; il faut toutes celles qu'on juge."""
    base = Path(reglage(config)["base"])
    manifeste = manifeste_de(base)
    chemins = {v: (manifeste.get(x.get("id") or "") or {}).get("chemin") for v, x in fiches.items()}
    inconnues = [v for v, c in chemins.items() if not c]
    if any(fiches[v]["jeu"] != "entrainement" for v in inconnues):
        raise Echec("une vidéo à juger n'est pas au manifeste de la base", poste=True)
    if inconnues:
        print(f"[juge] {len(inconnues)} vidéo(s) d'entraînement absentes du manifeste, écartées", flush=True)
    return {v: base / c for v, c in chemins.items() if c}


def partie_club(config: dict) -> dict | None:
    """La partie club de l'ancien banc (config `jeu`), garde-fou du suivi et des vols."""
    try:
        chemin = Path(config["jeu"])
        partie = next(p for p in json.loads(chemin.read_text(encoding="utf-8"))["parties"] if p["nom"] == "club")
        return {**partie, "base": str((chemin.parent / partie["base"]).resolve())}
    except (KeyError, OSError, ValueError, StopIteration):
        return None


def garde_fou(config: dict, racine: Path, sortie: Path) -> dict | None:
    """Suivi et vols de la chaîne de l'expérience sur la partie club, jugés par banc.py (celui de main)."""
    partie = partie_club(config)
    if not partie:
        return None
    manifeste = manifeste_de(Path(partie["base"]))
    sources = {i: Path(partie["base"]) / (manifeste.get(i) or {}).get("chemin", "absente") for i in partie["ids"]}
    calculer_poses(config, racine, sources, sortie / "club", partie.get("max_s"))
    cmd = [*python(config), str(BANC), "--jeu", str(config["jeu"]), "--sortie", str(sortie), "--parties", "club"]
    if executer(cmd, BANC.parent, delai_s(config)) != 0:
        raise Echec("garde-fou du club : banc.py a échoué", poste=True)
    return composantes_club(sortie / "score.json")


def composantes_club(score_json: Path) -> dict | None:
    try:
        parties = json.loads(Path(score_json).read_text(encoding="utf-8"))["parties"]
        return next(p["composantes"] for p in parties if p["nom"] == "club")
    except (OSError, ValueError, KeyError, StopIteration):
        return None


def reference_garde_fou(config: dict) -> dict | None:
    """Le garde-fou de départ : la partie club du dernier retenu de l'ancien banc, tant qu'aucun retenu n'a le sien."""
    ancien = factory.lire_json(Path(config["donnees"]) / "champion.json", None) or {}
    f = ancien.get("score_json") or config.get("champion_initial")
    return composantes_club(Path(f)) if f else None


# --- juger --------------------------------------------------------------------------------------------------------------


def poses_en_cache(config: dict, champ: dict | None) -> tuple[dict[str, dict], dict[str, float]]:
    """Les poses que l'étage « nommage » relit, et leur temps natif quand il est connu : celles du dernier retenu si une expérience
    « amont » l'a été, sinon celles de la configuration (analyses du navigateur, sans temps natif)."""
    index, temps = jeux.index_poses(reglage(config).get("poses") or []), {}
    if champ and champ.get("poses"):
        # Une vidéo notée depuis n'a pas encore de poses natives : elle garde celles de la configuration.
        d = Path(champ["poses"])
        index.update(jeux.index_poses([d]))
        temps = factory.lire_json(d / "temps.json", {})
        # Tentée et manquée par la chaîne retenue : pas de poses du navigateur à la place, ce serait un gain sans mérite.
        for v in [v for v, t in temps.items() if t is None]:
            index.pop(v, None)
    return index, temps


def juger(config: dict, racine: Path, sortie: Path, etage: str, but: str = "justesse") -> dict:
    jeu, raison = jeux.charger(config)
    if jeu is None:
        raise Echec(raison, poste=True)
    fiches, sortie = jeu["videos"], Path(sortie)
    sortie.mkdir(parents=True, exist_ok=True)
    jugees = sorted(jeu["reglage"])
    resultat = {"regle": jeu["regle"], "jeu": jeu["nom"], "poids": {"f1": 1}, "etage": etage, "but": but}
    champ = factory.champion_figures(config)
    # Tout sera jugé contre la mesure de départ : à moitié ratée, elle ferait retenir n'importe quoi.
    depart = not champ or champ.get("jeu") != jeu["nom"]
    mesures = []
    if etage == "amont":
        dossier_poses = sortie / "poses"
        sources = sources_videos(config, fiches)
        temps = calculer_poses(config, racine, sources, dossier_poses)
        factory.ecrire_json(dossier_poses / "temps.json", temps)
        # calculer_poses nomme les fichiers par videoId : pas besoin de les relire tous.
        poses = {v: {"fichier": str(dossier_poses / f"{v}.pose.json")} for v, t in temps.items() if t is not None}
        mesures = [temps]
        if but == "vitesse":
            mesures.append(calculer_poses(config, racine, {v: sources[v] for v in jugees}, sortie / "poses-2"))
        resultat["garde_fou"] = garde_fou(config, racine, sortie / "garde-fou")
        resultat["garde_fou_reference"] = reference_garde_fou(config)
        resultat["poses"] = str(dossier_poses)
    else:
        poses, temps = poses_en_cache(config, champ)
        mesures = [temps]
        if not any(v in poses for v in jugees):
            raise Echec("aucune pose en cache pour les vidéos à juger", poste=True)
        en_cache = sum(1 for v in jugees if v in poses)
        if depart and en_cache < DEPART_ANALYSEES_MIN * len(jugees):
            raise Echec(f"mesure de départ : {en_cache}/{len(jugees)} vidéos à juger ont des poses en cache", poste=True)

    predictions, nommage, video_s = {}, {}, 0.0
    groupes = {v: fiches[v]["groupe"] for v in jugees}
    taille = {v: len(jeu["reglage"][v]) for v in jugees}
    for n, pli in enumerate(jeux.plis(groupes, taille), 1):
        notes = {**jeu["entrainement"], **{v: jeu["reglage"][v] for v in jugees if v not in pli}}
        rendues, duree = nommer(config, racine, sortie / "nommage", pli, notes, poses, f"pli{n}")
        predictions.update(rendues)
        # Le temps du pli, apprentissage compris, réparti sur ses vidéos au prorata de leur durée.
        durees = {v: fiches[v]["duree_s"] for v in pli if fiches[v].get("duree_s")}
        nommage.update({v: duree * d / sum(durees.values()) for v, d in durees.items()})
        video_s += sum(durees.values())
    factory.ecrire_json(sortie / "predictions.json", predictions)
    if not predictions:
        raise Echec("aucune vidéo analysée par le nommage")
    if depart and len(predictions) < DEPART_ANALYSEES_MIN * len(jugees):
        raise Echec(f"mesure de départ : {len(predictions)}/{len(jugees)} vidéos analysées seulement")
    par_video = {v: figures.compter(jeu["reglage"][v], predictions.get(v, [])) for v in jugees}
    resultat.update(figures.mesurer(par_video))
    resultat.update(videos=len(jugees), analysees=len(predictions), par_video=par_video)
    resultat["ic95"] = figures.reechantillonner(par_video, graine=jeu["nom"])["f1"]
    if video_s:
        resultat["rapport_nommage"] = round(sum(nommage.values()) / video_s, 3)
    r = [x for t in mesures if (x := rapports(t, nommage, fiches, jugees))]
    if r and (natif := [x for x in r[0].values() if x is not None]):
        resultat["rapport_temps"] = {"mediane": round(statistics.median(natif), 2), "pire": round(max(natif), 2), "videos": len(natif)}
        resultat["rapports_temps"] = r
    factory.ecrire_json(sortie / "score.json", resultat)
    (sortie / "score.md").write_text(factory.tableau_figures(resultat) + "\n", encoding="utf-8")
    return resultat


# --- le test scellé -------------------------------------------------------------------------------------------------------


def _arbre_au_commit(racine: Path, commit: str, quoi: str) -> Path:
    racine = Path(racine).resolve()
    if factory.git("-C", str(racine), "rev-parse", "HEAD").strip() != commit:
        raise Echec(f"test scellé : l'arbre donné n'est pas au commit {quoi} ({commit[:7]})")
    if factory.git("-C", str(racine), "status", "--porcelain", "--untracked-files=no").strip():
        raise Echec("test scellé : l'arbre donné a des fichiers modifiés")
    return racine


def tester(
    config: dict, racine: Path, scelle: Path, maintenant: datetime | None = None, session=accords.session_relecteur, racine_amont: Path | None = None
) -> dict:
    """Le dernier retenu, jugé une fois sur le test scellé. Rend des agrégats, comparés à la consultation précédente."""
    session(accords.relecteur(config), quoi="test scellé")
    maintenant = maintenant or datetime.now()
    scelle = jeux.verifier_scelle(config, scelle)
    jeu, raison = jeux.charger(config)
    if jeu is None:
        raise Echec(raison)
    champ = factory.champion_figures(config)
    if not champ or champ.get("jeu") != jeu["nom"]:
        raise Echec("test scellé : pas de dernier retenu sur le jeu actuel")
    racine = _arbre_au_commit(racine, champ["commit"], "du dernier retenu")
    # Un nommage retenu a été jugé sur les poses d'une chaîne amont retenue avant lui, que son commit n'a pas forcément.
    amont = racine
    if champ.get("poses") and champ.get("commit_amont") not in (None, champ["commit"]):
        if not racine_amont:
            raise Echec(f"test scellé : donner --racine-amont, l'arbre au commit de la chaîne amont ({champ['commit_amont'][:7]})")
        amont = _arbre_au_commit(racine_amont, champ["commit_amont"], "de la chaîne amont")
    registre = scelle / "consultations.jsonl"
    passees = [json.loads(l) for l in registre.read_text(encoding="utf-8").splitlines() if l.strip()] if registre.exists() else []
    finies = [c for c in passees if c.get("etat") == "finie"]
    if finies and maintenant - datetime.fromisoformat(finies[-1]["le"]) < TEST_ECART:
        raise Echec(f"test scellé : déjà consulté le {finies[-1]['le'][:10]}, une fois par semaine au plus")

    def noter(etat: str, **plus) -> None:
        with open(registre, "a", encoding="utf-8") as f:
            f.write(json.dumps({"le": maintenant.isoformat(timespec="seconds"), "etat": etat, "commit": champ["commit"], "issue": champ.get("issue"), "jeu": jeu["nom"], **plus}, ensure_ascii=False) + "\n")  # fmt: skip

    noter("ouverte")
    # Le journal de la factory est publié et lu par le researcher : qu'il y a eu consultation, jamais le résultat.
    entree = f"test scellé consulté pour le dernier retenu (#{champ.get('issue')})"
    factory.noter_journal(
        Path(config["donnees"]), {"at": suivi.iso(maintenant.astimezone(timezone.utc)), "run": "test-scelle", "outcome": "ok", "duration_s": 0, "entry": entree}
    )
    test = json.loads((scelle / "test.json").read_text(encoding="utf-8"))
    if jeux.empreinte(test) != jeu["test_empreinte"]:
        raise Echec("test scellé : il ne correspond pas au jeu importé (empreinte différente)")
    travail = scelle / f"consultation-{maintenant:%Y-%m-%d-%H%M%S}"
    poses, _ = poses_en_cache(config, champ)
    if champ.get("poses"):
        temps = calculer_poses(config, amont, sources_videos(config, test["videos"]), travail / "poses")
        poses = {v: p for v, p in poses.items() if v not in temps}
        poses.update({v: {"fichier": str(travail / "poses" / f"{v}.pose.json")} for v, t in temps.items() if t is not None})
    videos = sorted(test["etiquettes"])
    predictions, _ = nommer(config, racine, travail, videos, {**jeu["entrainement"], **jeu["reglage"]}, poses, "test")
    par_video = {v: figures.compter(test["etiquettes"][v], predictions.get(v, [])) for v in videos}
    mesure = figures.mesurer(par_video)
    resultat = {**mesure, "ic95": figures.reechantillonner(par_video, graine=jeu["test_empreinte"])["f1"], "commit": champ["commit"], "videos": len(videos)}
    avant = next((c for c in reversed(finies) if c.get("test_empreinte") == jeu["test_empreinte"]), None)
    if avant:
        t = figures.reechantillonner(par_video, avant["par_video"], graine=jeu["test_empreinte"])
        ecart = 100 * (mesure["f1"] - avant["f1"])
        resultat["contre_precedente"] = {"commit": avant["commit"], "ecart": round(ecart, 1), "gain_ic95": t["gain"], "recul": ecart < -figures.EPS}
    noter("finie", test_empreinte=jeu["test_empreinte"], f1=mesure["f1"], score=mesure["score"], par_video=par_video)
    return resultat


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("commande", choices=("juger", "test"))
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--racine", type=Path, required=True)
    p.add_argument("--sortie", type=Path)
    p.add_argument("--etage", choices=factory.ETAGES, default="nommage")
    p.add_argument("--but", choices=factory.BUTS, default="justesse")
    p.add_argument("--scelle", type=Path)
    p.add_argument("--racine-amont", type=Path, help="test : l'arbre au commit de la chaîne amont, si ce n'est pas celui du dernier retenu")
    a = p.parse_args()
    config = factory.lire_config(a.config)
    if a.commande == "test":
        if not a.scelle:
            sys.exit("test : --scelle, le dossier scellé")
        try:
            controler_decodage(config, a.racine, a.racine_amont)
            print(json.dumps(tester(config, a.racine, a.scelle, racine_amont=a.racine_amont), ensure_ascii=False, indent=1))
        except (Echec, accords.Refus, jeux.Erreur, OSError) as e:
            sys.exit(str(e))
        return
    if not a.sortie:
        sys.exit("juger : --sortie")
    a.sortie.mkdir(parents=True, exist_ok=True)
    try:
        controler_decodage(config, a.racine.resolve())
        r = juger(config, a.racine.resolve(), a.sortie.resolve(), a.etage, a.but)
    except Echec as e:
        factory.ecrire_json(a.sortie / "cause.json", {"cause": str(e), "poste": e.poste})
        sys.exit(f"[juge] {e}")
    print(f"[juge] F1 {r['score']}/100 {json.dumps(r['composantes'], ensure_ascii=False)}", flush=True)


if __name__ == "__main__":
    main()
