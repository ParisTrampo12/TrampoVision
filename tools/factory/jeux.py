"""Les jeux de la factory (#53) : les notes des coachs, découpées en entraînement, réglage et test scellé, sans fuite.

    python jeux.py importer --config <config.json> --export <notation-sauts-AAAA-MM-JJ.csv> --scelle <dossier>
                            [--athletes <codes.csv>] [--repartition <prévue.json>] [--nouveau-tirage] [--a-blanc]
    python jeux.py etat --config <config.json>

`importer` est une commande du **pilote** (la session du relecteur, comme `factory.py accorder`) : elle lit toutes les notes. Elle
range dans `<données>/figures/` de quoi régler et juger (jeu.json, entrainement.json, reglage.json), et dans le dossier scellé,
choisi par le pilote et inscrit nulle part ailleurs, les notes du test et la copie de l'export. La factory et le researcher ne
connaissent du test que ses effectifs et son empreinte.

La découpe se fait par **groupe**, jamais par saut : une vidéo entière, et toutes celles de la même séance (date et source du
manifeste de la base). Quand toutes les vidéos d'une séance portent un code d'athlète (--athletes, deux colonnes videoId et
athlete, hors du dépôt), le groupe est l'athlète. Le tirage est reproductible, et stable : une vidéo garde son jeu d'un import à
l'autre, et une vidéo déjà vue à l'entraînement ou au réglage n'entre jamais au test.

Une répartition prévue d'avance peut être donnée (--repartition, hors du dépôt) : les séances neuves la suivent (`decouper`). Le tirage
cherche aussi un minimum de figures simples au réglage, et l'import dit s'il manque. --a-blanc fait tout sauf écrire.

Bibliothèque standard seule. Toutes ces données restent hors du dépôt (fork public).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import random
import shutil
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import accords  # noqa: E402
import figures  # noqa: E402

RACINE = Path(__file__).resolve().parents[2]
JEUX = ("entrainement", "reglage", "test")
# Part des sauts notés visée par jeu : 60 % pour entraîner et régler, 40 % scellés (rapport du 23/12, § 7.3).
PARTS = {"entrainement": 0.25, "reglage": 0.35, "test": 0.40}
GRAINE = "figures-2026-12"
ESSAIS = 4000  # découpes tirées, la plus proche des parts visées est gardée
PLIS = 5
# Figures simples (assis, dos, ventre) au réglage (#75) : 12 à 15 visées, sur 3 séances au moins.
SIMPLES_MIN = 12
SIMPLES_SEANCES_MIN = 3
TEST_GARDE = 0.75  # ce que le test garde au moins de sa part (figures, saltos, vrilles) quand le réglage prend des figures simples
COLONNES = ("videoId", "apexS", "personne", "somersaults", "direction", "halfTwists", "position", "cannotTell", "badSegmentation", "figure_simple")


class Erreur(Exception):
    """Un import ou un jeu inutilisable : la raison, sans identifiant de vidéo ni chemin."""


# --- lire ---------------------------------------------------------------------------------------------------------------


def lire_export(texte: str) -> list[dict]:
    """Les notes de l'export CSV de la page Notation. Le commentaire libre n'est pas gardé."""
    lignes = csv.DictReader(io.StringIO(texte.lstrip("\ufeff"), newline=""))
    manquent = [c for c in COLONNES if c not in (lignes.fieldnames or [])]
    if manquent:
        raise Erreur(f"export : colonnes absentes : {', '.join(manquent)}")
    notes = []
    for n, l in enumerate(lignes, 2):
        try:
            note = {
                "videoId": l["videoId"].strip(),
                "apexS": figures._nombre(l["apexS"], "sommet"),
                "personne": l["personne"],
                "rate": str(l["badSegmentation"]).strip().lower() in ("1", "true"),
                "origine": (l.get("origine") or "").strip(),
                **{c: l[c] for c in ("somersaults", "direction", "halfTwists", "position", "figure_simple")},
            }
            figures.figure(note)
        except (ValueError, AttributeError) as e:
            raise Erreur(f"export : ligne {n} : {e}") from None
        if not note["videoId"]:
            raise Erreur(f"export : ligne {n} : vidéo absente")
        notes.append(note)
    if not notes:
        raise Erreur("export : aucune note")
    return notes


def etiqueter(notes: list[dict]) -> dict[str, list[dict]]:
    """{videoId: [{"apexS", "etat", "figure"?, "origines"}]}, une étiquette par saut noté (figures.etiquette)."""
    sauts = defaultdict(list)
    for n in notes:
        sauts[(n["videoId"], round(n["apexS"], 3))].append(n)
    videos = defaultdict(list)
    for (video, apex), siennes in sorted(sauts.items()):
        videos[video].append({"apexS": apex, **figures.etiquette(siennes), "origines": sorted({n["origine"] for n in siennes})})
    return dict(videos)


def index_poses(dossiers: list[str | Path]) -> dict[str, dict]:
    """{videoId: {"fichier", "id"}} des analyses `<id>.pose.json` rangées sous ces dossiers ; le dernier dossier l'emporte."""
    index = {}
    for d in dossiers:
        for f in sorted(Path(d).rglob("*.pose.json")):
            try:
                source = json.loads(f.read_text(encoding="utf-8")).get("source") or {}
            except (OSError, ValueError, AttributeError):
                continue
            if source.get("videoId"):
                index[source["videoId"]] = {"fichier": str(f), "id": Path(str(source.get("fileName") or f.name)).name.split(".")[0]}
    return index


def lire_manifeste(base: Path) -> dict[str, dict]:
    """Les lignes du manifeste de la base de vidéos, par id (même séparateur que tools/reference/reference.py)."""
    texte = (Path(base) / "base" / "manifeste.csv").read_text(encoding="utf-8-sig")
    entete = texte.split("\n", 1)[0]
    separateur = ";" if entete.count(";") > entete.count(",") else ","
    return {l["id"]: l for l in csv.DictReader(io.StringIO(texte, newline=""), delimiter=separateur) if l.get("id")}


# --- découper -----------------------------------------------------------------------------------------------------------


def grouper(videos: list[str], seances: dict[str, str | None], athletes: dict[str, str] | None = None) -> dict[str, str]:
    """{videoId: groupe}. Le groupe est la séance, ou l'athlète quand toutes les vidéos de la séance ont un code ; un athlète vu
    aussi dans une séance sans codes complets entraîne toute cette séance avec lui. Les vidéos sans séance connue forment un seul groupe."""
    athletes = athletes or {}
    parent: dict[str, str] = {}

    def racine(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            x = parent[x]
        return x

    def lier(a: str, b: str) -> None:
        a, b = sorted((racine(a), racine(b)))
        parent[b] = a

    par_seance = defaultdict(list)
    for v in sorted(videos):
        par_seance[seances.get(v) or "inconnue"].append(v)
    for s, siennes in sorted(par_seance.items()):
        codee = s != "inconnue" and all(athletes.get(v) for v in siennes)
        for v in siennes:
            if not codee:
                lier(f"v:{v}", f"s:{s}")
            if athletes.get(v):
                lier(f"v:{v}", f"a:{athletes[v]}")
    membres = defaultdict(list)
    for v in sorted(videos):
        membres[racine(f"v:{v}")].append(v)
    # Un nom de groupe neutre : ni date de séance ni code d'athlète.
    return {v: "g-" + hashlib.sha256("|".join(m).encode()).hexdigest()[:8] for m in membres.values() for v in m}


def simples(etiquettes: list[dict]) -> int:
    """Les figures simples notées : assis, dos, ventre et leurs suites. L'écart, un saut de forme, n'en est pas une ici."""
    return sum(1 for e in etiquettes if e["etat"] == "figure" and e["figure"]["simple"] not in (None, "ecart"))


def poids_video(etiquettes: list[dict]) -> tuple[int, int, int, int]:
    """Ce que pèse une vidéo dans la découpe : figures notées, avec salto, avec vrille, simples."""
    c = figures.compter(etiquettes, [])
    return c["notees"], c["salto_n"], c["vrille_n"], simples(etiquettes)


def decouper(
    groupes: dict[str, str],
    poids: dict[str, tuple[int, int, int, int]],
    avant: dict[str, str] | None = None,
    inconnues: set[str] | None = None,
    graine: str = GRAINE,
    prevue: dict[str, str] | None = None,
    seances: dict[str, str | None] | None = None,
) -> dict[str, str]:
    """{videoId: jeu}. Un groupe entier va dans un seul jeu. Déjà fixés : le groupe qui a une vidéo vue à l'entraînement ou au
    réglage (`avant`) y reste (à l'entraînement s'il a des deux : ce qui a été étudié ne juge pas), celui dont les vidéos étaient au test y reste ; un groupe plus gros que la part du réglage, ou de séance
    inconnue, ne sert qu'à entraîner (un jeu jugé sur une seule séance ne dirait rien des autres). Ensuite vient la répartition prévue
    (`prevue`, {videoId: jeu}) : un groupe prévu à l'entraînement y va, un groupe prévu au réglage aussi, un groupe prévu au test est
    tiré entre réglage et test. Le reste est tiré entre les trois. `ESSAIS` tirages : ceux qui tiennent le minimum de figures simples
    au réglage sans trop réduire le test (`TEST_GARDE`) passent devant, puis la découpe la plus proche des parts visées (figures,
    saltos, vrilles, simples) est gardée. `seances` : la séance de chaque vidéo, quand le groupe est l'athlète."""
    avant, inconnues, prevue = avant or {}, inconnues or set(), prevue or {}
    membres = defaultdict(list)
    for v, g in groupes.items():
        membres[g].append(v)
    criteres = range(4)
    masse = {g: [sum(poids[v][k] for v in m) for k in criteres] for g, m in membres.items()}
    totaux = [sum(m[k] for m in masse.values()) for k in criteres]
    fixe: dict[str, str] = {}
    permis: dict[str, tuple[str, ...]] = {}
    porteuses = {g: {(seances or groupes).get(v) or g for v in m if poids[v][3]} for g, m in membres.items()}
    for g, m in sorted(membres.items()):
        vus = {avant[v] for v in m if v in avant}
        if vus - {"test"}:
            fixe[g] = "entrainement" if "entrainement" in vus else "reglage"
        elif vus:
            fixe[g] = "test"
        elif set(m) & inconnues or masse[g][0] > PARTS["reglage"] * totaux[0]:
            fixe[g] = "entrainement"
        elif prevus := {prevue[v] for v in m if v in prevue}:
            if prevus == {"test"}:
                permis[g] = ("reglage", "test")
            else:
                fixe[g] = "entrainement" if "entrainement" in prevus else "reglage"
    libres = sorted(set(membres) - set(fixe))
    # Ce que les groupes fixés prennent en trop à un jeu est retiré aux autres, en gardant leurs proportions.
    cibles = []
    for k in criteres:
        pris = {j: sum(masse[g][k] for g, x in fixe.items() if x == j) for j in JEUX}
        pleins = {j for j in JEUX if pris[j] >= PARTS[j] * totaux[k]}
        reste = totaux[k] - sum(pris[j] for j in pleins)
        parts = sum(PARTS[j] for j in JEUX if j not in pleins) or 1
        cibles.append({j: pris[j] if j in pleins else reste * PARTS[j] / parts for j in JEUX})

    def cout(tirage: dict[str, str]) -> tuple[int, bool, bool, float]:
        total = 0.0
        for k in criteres:
            if totaux[k]:
                for j in JEUX:
                    total += ((sum(masse[g][k] for g, x in tirage.items() if x == j) - cibles[k][j]) / totaux[k]) ** 2
        # Un jeu jugé sur moins de deux groupes ne dit rien d'une autre séance.
        seuls = sum(sum(1 for x in tirage.values() if x == j) < 2 for j in ("reglage", "test"))
        regles = [g for g, x in tirage.items() if x == "reglage"]
        portent = set().union(*(porteuses[g] for g in regles))
        manque = max(0, 1 - sum(masse[g][3] for g in regles) / SIMPLES_MIN) + max(0, 1 - len(portent) / SIMPLES_SEANCES_MIN)
        reduit = any(sum(masse[g][k] for g, x in tirage.items() if x == "test") < TEST_GARDE * cibles[k]["test"] for k in range(3))
        # Le test d'abord, puis le minimum. Hors d'atteinte, il ne pèse que comme un écart de parts : il ne vide pas les autres jeux.
        return seuls, reduit, manque > 0, total + (manque / 10 if totaux[3] else 0)

    alea = random.Random(graine + "|" + "|".join(libres))
    meilleur = None
    for _ in range(ESSAIS if libres else 1):
        tirage = {**fixe, **{g: alea.choice(permis.get(g, JEUX)) for g in libres}}
        c = cout(tirage)
        if meilleur is None or c < meilleur[0]:
            meilleur = (c, tirage)
    return {v: meilleur[1][g] for v, g in groupes.items()}


def plis(groupes: dict[str, str], poids: dict[str, int], n: int = PLIS) -> list[list[str]]:
    """Les vidéos du réglage en `n` plis au plus, un groupe entier par pli, de tailles proches : chaque pli est nommé par un modèle
    qui n'a vu ni ses vidéos ni leur séance."""
    membres = defaultdict(list)
    for v, g in sorted(groupes.items()):
        membres[g].append(v)
    paquets = [[0, []] for _ in range(min(n, len(membres)))]
    for g in sorted(membres, key=lambda g: (-sum(poids[v] for v in membres[g]), g)):
        leger = min(paquets, key=lambda p: p[0])
        leger[0] += sum(poids[v] for v in membres[g])
        leger[1] += membres[g]
    return [sorted(p[1]) for p in paquets]


# --- ranger -------------------------------------------------------------------------------------------------------------


def dossier(config: dict) -> Path:
    return Path(config["donnees"]) / "figures"


def _ecrire(chemin: Path, valeur) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_suffix(".tmp")
    tmp.write_text(json.dumps(valeur, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(chemin)


def empreinte(valeur) -> str:
    return hashlib.sha256(json.dumps(valeur, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def effectifs(videos: dict[str, list[dict]], groupes: dict[str, str], seances: dict[str, str | None]) -> dict:
    c = figures.somme([figures.compter(e, []) for e in videos.values()])
    figs = [figures.cle(e["figure"]) for l in videos.values() for e in l if e["etat"] == "figure"]
    return {
        "videos": len(videos),
        "groupes": len({groupes[v] for v in videos}),
        "figures_notees": c["notees"],
        "avec_salto": c["salto_n"],
        "avec_vrille": c["vrille_n"],
        "figures_simples": sum(simples(e) for e in videos.values()),
        "seances_avec_simples": len({seances[v] or groupes[v] for v, e in videos.items() if simples(e)}),
        "figures_differentes": len(set(figs)),
        "rates": c["rates"],
        "neutres": c["neutres"],
        "saisies_sans_piste": sum(1 for l in videos.values() for e in l if e["etat"] == "figure" and e.get("origines") == ["saisie"]),
    }


def verifier_scelle(config: dict, scelle: Path) -> Path:
    """Le dossier scellé n'est ni dans les données de la factory, ni dans sa copie, ni dans le dépôt, ni nommé dans la config."""
    scelle = Path(scelle).resolve()
    interdits = [Path(config["donnees"]), RACINE, *([Path(config["copie"])] if config.get("copie") else [])]
    for i in interdits:
        i = i.resolve()
        if scelle == i or i in scelle.parents or scelle in i.parents:
            raise Erreur("dossier scellé : ni dans les données de la factory, sa copie ou le dépôt, ni au-dessus")
    texte = json.dumps(config, default=str, ensure_ascii=False).replace("\\\\", "/").lower()
    if scelle.as_posix().lower() in texte:
        raise Erreur("dossier scellé : il est nommé dans la configuration de la factory, l'en retirer")
    return scelle


def avertir(effectif: dict, choix: dict[str, str], index: dict, seances: dict[str, str | None], prevue: dict[str, str] | None) -> list[str]:
    """Ce que l'import doit dire, en nombres seulement : aucune vidéo, aucune séance, rien de ce qui va au test."""
    dits = []
    r = effectif["reglage"]
    if r["figures_simples"] < SIMPLES_MIN or r["seances_avec_simples"] < SIMPLES_SEANCES_MIN:
        dits.append(
            f"réglage : {r['figures_simples']} figure(s) simple(s) sur {r['seances_avec_simples']} séance(s), "
            f"il en faut {SIMPLES_MIN} sur {SIMPLES_SEANCES_MIN} au moins : minimum pas atteint"
        )
    if n := sum(1 for v in choix if v not in index):
        dits.append(f"{n} vidéo(s) notée(s) sur {len(choix)} sans analyse : à l'entraînement si aucune autre règle ne la place, et sans poses, donc sans effet")
    if n := sum(1 for v in choix if v in index and not seances[v]):
        dits.append(f"{n} vidéo(s) analysée(s) sans date au manifeste : gardées à l'entraînement")
    prevue = prevue or {}
    if n := sum(1 for v in prevue if v not in choix):
        dits.append(f"répartition prévue : {n} vidéo(s) sur {len(prevue)} sans note dans cet export")
    if n := sum(1 for v, j in prevue.items() if v in choix and choix[v] != j and (j, choix[v]) != ("test", "reglage")):
        dits.append(f"répartition prévue : pas suivie pour {n} vidéo(s) sur {len(prevue)} (séance déjà placée, sans date, trop grosse ou prévue dans plusieurs jeux)")
    return dits


def importer(
    config: dict,
    export: Path,
    scelle: Path,
    athletes: dict[str, str] | None = None,
    nouveau_tirage: bool = False,
    maintenant: datetime | None = None,
    prevue: dict[str, str] | None = None,
    a_blanc: bool = False,
) -> dict:
    """Lit l'export, découpe et range. Rend jeu.json. L'ancien jeu est gardé à part, daté : rien n'est écrasé. `a_blanc` : tout se
    calcule, rien ne s'écrit."""
    maintenant = maintenant or datetime.now()
    scelle = verifier_scelle(config, scelle)
    reglage = config.get("figures") or {}
    if not reglage.get("base") or not reglage.get("poses"):
        raise Erreur("config : « figures » attend « base » (base de vidéos) et « poses » (dossiers d'analyses)")
    texte = Path(export).read_text(encoding="utf-8-sig")
    videos = etiqueter(lire_export(texte))
    index = index_poses(reglage["poses"])
    manifeste = lire_manifeste(Path(reglage["base"]))
    seances, lignes = {}, {}
    for v in videos:
        l = lignes[v] = manifeste.get((index.get(v) or {}).get("id") or "") or {}
        seances[v] = f"{l['date'][:10]}|{l.get('source') or ''}" if l.get("date") else None
    d = dossier(config)
    avant = {}
    if not nouveau_tirage:
        # Les registres cumulent tous les imports : une vidéo sortie d'un export puis revenue garde son jeu. Celui des jeux visibles
        # l'emporte : une vidéo déjà vue n'entre pas au test.
        for f in (scelle / "test.json", scelle / "vues.json", d / "jeu.json", d / "vues.json"):
            if f.exists():
                lu = json.loads(f.read_text(encoding="utf-8"))
                avant.update(lu if f.name == "vues.json" else {v: x["jeu"] for v, x in lu["videos"].items()})
        if (d / "jeu.json").exists() and not (scelle / "test.json").exists():
            raise Erreur("un jeu existe déjà, mais pas son test dans ce dossier scellé : donner le même dossier, ou --nouveau-tirage")
    groupes = grouper(list(videos), seances, athletes)
    choix = decouper(groupes, {v: poids_video(e) for v, e in videos.items()}, avant, {v for v in videos if not seances[v]}, prevue=prevue, seances=seances)
    par_jeu = {j: {v: videos[v] for v in sorted(videos) if choix[v] == j} for j in JEUX}
    for j in ("reglage", "test"):
        if not any(e["etat"] == "figure" for l in par_jeu[j].values() for e in l):
            raise Erreur(f"découpe impossible : aucune figure notée au jeu « {j} » ({len(set(groupes.values()))} groupe(s) en tout)")

    def fiche(v: str) -> dict:
        try:
            duree = float(str(lignes[v].get("duree_s") or "").replace(",", ".")) or None
        except ValueError:
            duree = None
        return {"jeu": choix[v], "groupe": groupes[v], "id": (index.get(v) or {}).get("id"), "duree_s": duree}

    test = {"videos": {v: fiche(v) for v in par_jeu["test"]}, "etiquettes": par_jeu["test"]}
    visibles = {v: fiche(v) for j in ("entrainement", "reglage") for v in par_jeu[j]}
    contenu = {"regle": figures.REGLE, "videos": visibles, "entrainement": par_jeu["entrainement"], "reglage": par_jeu["reglage"]}
    jeu = {
        "nom": f"figures-{maintenant:%Y-%m-%d}-{empreinte(contenu)[:8]}",
        "regle": figures.REGLE,
        "graine": GRAINE,
        "importe_le": maintenant.isoformat(timespec="seconds"),
        "videos": visibles,
        "effectifs": {j: effectifs(par_jeu[j], groupes, seances) for j in JEUX},
        "empreinte": empreinte(contenu),
        "test_empreinte": empreinte(test),
    }
    jeu["avertissements"] = avertir(jeu["effectifs"], choix, index, seances, prevue)
    if a_blanc:
        return jeu
    marque = f"{maintenant:%Y-%m-%d-%H%M%S}"
    for f in (*(d / f"{n}.json" for n in ("jeu", "entrainement", "reglage", "vues")), scelle / "test.json", scelle / "vues.json"):
        if f.exists():
            (f.parent / "OLD").mkdir(exist_ok=True)
            shutil.copy2(f, f.parent / "OLD" / f"{f.stem}-avant-{marque}.json")
    scelle.mkdir(parents=True, exist_ok=True)
    (scelle / f"notes-{marque}.csv").write_text(texte, encoding="utf-8")
    _ecrire(scelle / "test.json", test)
    tous = {**avant, **choix}
    _ecrire(scelle / "vues.json", {v: j for v, j in tous.items() if j == "test"})
    _ecrire(d / "vues.json", {v: j for v, j in tous.items() if j != "test"})
    _ecrire(d / "entrainement.json", par_jeu["entrainement"])
    _ecrire(d / "reglage.json", par_jeu["reglage"])
    _ecrire(d / "jeu.json", jeu)  # en dernier : son empreinte dit que le reste est complet
    return jeu


def charger(config: dict) -> tuple[dict | None, str | None]:
    """(jeu, None), le jeu portant en plus ses étiquettes (« entrainement », « reglage »), ou (None, la raison) : sans notes sur le
    poste, la factory ne juge rien et n'annonce aucun score."""
    d = dossier(config)
    if any(Path(config["donnees"]).rglob("notation-sauts-*.csv")):
        return None, "un export complet des notes traîne dans les données de la factory : il contient le test scellé, le ranger ailleurs"
    if not (d / "jeu.json").exists():
        return None, "notes des coachs absentes : export pas encore importé (tools/factory/jeux.py importer, par le pilote) ; aucun score"
    try:
        jeu = json.loads((d / "jeu.json").read_text(encoding="utf-8"))
        for j in ("entrainement", "reglage"):
            jeu[j] = json.loads((d / f"{j}.json").read_text(encoding="utf-8"))
        contenu = {"regle": jeu["regle"], "videos": jeu["videos"], "entrainement": jeu["entrainement"], "reglage": jeu["reglage"]}
        if empreinte(contenu) != jeu["empreinte"]:
            return None, "jeux de figures modifiés depuis l'import (empreinte différente) : réimporter l'export"
        if jeu["regle"] != figures.REGLE:
            return None, f"jeux importés pour la règle {jeu['regle']}, le juge en est à {figures.REGLE} : réimporter l'export"
    except (OSError, ValueError, KeyError, TypeError):
        return None, "jeux de figures illisibles : réimporter l'export"
    return jeu, None


def lire_athletes(chemin: Path) -> dict[str, str]:
    lignes = csv.DictReader(io.StringIO(Path(chemin).read_text(encoding="utf-8-sig"), newline=""))
    if not {"videoId", "athlete"} <= set(lignes.fieldnames or []):
        raise Erreur("codes d'athlète : colonnes videoId et athlete attendues")
    return {l["videoId"].strip(): l["athlete"].strip() for l in lignes if (l["athlete"] or "").strip()}


def lire_repartition(chemin: Path) -> dict[str, str]:
    """{videoId: jeu} d'une répartition prévue : une liste JSON de {"videoId", "jeu"}, une ligne par saut ou par vidéo."""
    try:
        lignes = json.loads(Path(chemin).read_text(encoding="utf-8-sig"))
        prevue: dict[str, str] = {}
        for n, l in enumerate(lignes, 1):
            v, j = str(l["videoId"]).strip(), l["jeu"]
            if not v or j not in JEUX:
                raise Erreur(f"répartition prévue : ligne {n} : vidéo absente ou jeu inconnu")
            if prevue.setdefault(v, j) != j:
                raise Erreur(f"répartition prévue : ligne {n} : une même vidéo est prévue dans deux jeux")
    except (ValueError, KeyError, TypeError):
        raise Erreur("répartition prévue : liste JSON de videoId et jeu attendue") from None
    if not prevue:
        raise Erreur("répartition prévue : vide")
    return prevue


def main() -> None:
    import factory

    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("commande", choices=("importer", "etat"))
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--export", type=Path)
    p.add_argument("--scelle", type=Path, help="le dossier du test scellé, connu du pilote seul")
    p.add_argument("--athletes", type=Path)
    p.add_argument("--repartition", type=Path, help="la répartition prévue des séances neuves, .json hors du dépôt")
    p.add_argument("--a-blanc", action="store_true", help="fait tout sauf écrire : les effectifs et les avertissements")
    p.add_argument("--nouveau-tirage", action="store_true", help="refait toute la découpe : des vidéos déjà vues peuvent alors entrer au test")
    a = p.parse_args()
    config = factory.lire_config(a.config)
    if a.commande == "etat":
        jeu, raison = charger(config)
        print(json.dumps({"nom": jeu["nom"], "effectifs": jeu["effectifs"]} if jeu else {"absent": raison}, ensure_ascii=False, indent=1))
        return
    if not a.export or not a.scelle:
        sys.exit("importer : --export et --scelle")
    try:
        accords.session_relecteur(accords.relecteur(config), quoi="importer")
        athletes = lire_athletes(a.athletes) if a.athletes else None
        prevue = lire_repartition(a.repartition) if a.repartition else None
        jeu = importer(config, a.export, a.scelle, athletes, a.nouveau_tirage, prevue=prevue, a_blanc=a.a_blanc)
    except (accords.Refus, Erreur, OSError) as e:
        sys.exit(str(e))
    print(json.dumps({"nom": jeu["nom"], "effectifs": jeu["effectifs"]}, ensure_ascii=False, indent=1))
    for x in jeu["avertissements"]:
        print(f"ATTENTION : {x}")
    if a.a_blanc:
        print("Essai à blanc : rien n'a été écrit.")
        return
    print("L'export contient les notes du test scellé : une copie est au dossier scellé, retirer l'original de son emplacement.")


if __name__ == "__main__":
    main()
