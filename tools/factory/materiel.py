"""Décodage logiciel seulement (#81) : le serveur s'est figé deux fois, quelques secondes après un essai de décodage vidéo matériel
(cause probable, pas prouvée). Aucune accélération matérielle ou graphique n'y est essayée, même pour mesurer. Ce module le tient sans compter
sur la lecture de la règle :

- `env_logiciel` : l'environnement donné aux expériences (juge.py) et aux passes de recherche (recherche.py) ;
- `refus_commit`, `refus_arbre` : le code qu'une branche ajoute à main, relu avant l'accord, avant la file et avant le banc ;
- `crochet` : le contrôle des commandes et des fichiers écrits pendant une passe (crochet PreToolUse de Claude Code).

    python materiel.py verifier [--racine <arbre>] <commit ou branche>...    ce que chaque branche ajoute (code 1 si refusée)
    python materiel.py crochet                                               appelé par Claude Code, l'appel d'outil sur l'entrée

Une lecture de texte trouve ce qui est écrit, pas ce qui est caché : voir « Décodage logiciel seulement » du README. Rien ici ne
lance de décodage.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
GARDE_PYTHON = Path(__file__).resolve().parent / "logiciel"  # son sitecustomize.py impose le décodage logiciel à OpenCV
MARQUE = "trampovision-decodage-logiciel"
REFUS = "décodage logiciel seulement (#81)"
SANS_DECODAGE_CHROME = "disable-accelerated-video-decode"

VARIABLES = {
    # Les lecteurs de secours d'OpenCV, qui peuvent décoder par le matériel sans qu'on le demande (MSMF sous Windows) : retirés.
    "OPENCV_VIDEOIO_PRIORITY_MSMF": "0",
    "OPENCV_VIDEOIO_PRIORITY_GSTREAMER": "0",
    "OPENCV_VIDEOIO_PRIORITY_INTEL_MFX": "0",
    "OPENCV_VIDEOIO_MSMF_ENABLE_HW_TRANSFORMS": "0",
    "OPENCV_OPENCL_RUNTIME": "disabled",
    "CUDA_VISIBLE_DEVICES": "-1",
}


def env_logiciel(env: dict[str, str]) -> dict[str, str]:
    """`env` complété : OpenCV décode par le processeur dans tout python lancé avec."""
    chemins = [str(GARDE_PYTHON), *(p for p in (env.get("PYTHONPATH") or "").split(os.pathsep) if p and p != str(GARDE_PYTHON))]
    return {**env, **VARIABLES, "PYTHONPATH": os.pathsep.join(chemins)}


# --- ce qui demande le matériel, dans un texte ----------------------------------------------------------------------------

CODECS = r"(?:h264|hevc|h265|av1|vp8|vp9|mjpeg|mpeg1|mpeg2|mpeg4|vc1)"
REGLES = [
    (nom, re.compile(motif, re.I))
    for nom, motif in (
        ("option hwaccel", r"(?<![a-z0-9])hw_?accel(?!eration)(?!\w*[\"',\s=\[\]:]+none\b)"),
        ("accélération OpenCV", r"(?<!\.get\(cv2\.CAP_PROP_)HW_ACCELERATION(?!\w*\s*[,:=]\s*(?:cv2\.)?(?:VIDEO_ACCELERATION_NONE|0)\b)"),
        ("accélération OpenCV", r"VIDEO_ACCELERATION_(?:ANY|D3D11|VAAPI|MFX|DRM)\b"),
        ("lecteur matériel d'OpenCV", r"\bCAP_(?:MSMF|INTEL_MFX)\b"),
        ("réglage du décodage d'OpenCV", r"OPENCV_(?:VIDEOIO_|FFMPEG_CAPTURE_OPTIONS|FFMPEG_WRITER_OPTIONS)"),
        ("garde du décodage logiciel", r"\bsitecustomize\b"),
        ("codec matériel", rf"\b{CODECS}_(?:cuvid|qsv|nvenc|nvdec|amf|mf|vaapi|d3d11va|d3d12va|vulkan|videotoolbox)\b"),
        ("interface de décodage matériel", r"\b(?:d3d11va|d3d12va|dxva2?|nvdec|nvcuvid|cuvid|vaapi|vdpau|videotoolbox|PyNvVideoCodec|nvh26[45]dec|d3d11h26[45]dec)\b"),
        ("carte graphique de ffmpeg", r"\b(?:init_hw_device|filter_hw_device|hwupload|scale_(?:cuda|qsv|vaapi|d3d11))"),
        ("décodage matériel du navigateur", r"prefer-hardware|enable-accelerated-video"),
        ("carte graphique du navigateur", r"--(?:ignore-gpu-blocklist|enable-unsafe-webgpu|enable-gpu\b|use-(?:angle|gl)=(?!swiftshader|disabled))"),
        ("calcul sur carte graphique", r"\b(?:Dml|CUDA|Tensorrt|ROCM|MIGraphX)ExecutionProvider\b|\bdirectml\b|[\"']cuda(?::\d+)?[\"']|\.cuda\(\)"),
        ("calcul sur carte graphique", r"executionProviders[^\n]*[\"'](?:webgpu|webgl|webnn|dml|cuda)"),
        ("calcul sur carte graphique", r"\bdevice(?:_name|_type)?[\"']?\s*[=:]\s*[\"'](?:gpu|dml|mps)|setUseOpenCL\(\s*True"),
    )
]  # fmt: skip
# Chrome décode par le matériel dès qu'il le peut : le lancer demande l'option qui l'en empêche.
# De même pour OpenVINO, qui choisit lui-même la carte graphique si l'appel ne nomme pas le processeur.
COMPILE_OPENVINO = re.compile(r"\bcompile_model\s*\(")
LANCE_CHROME = re.compile(r"\b(?:chromium|puppeteer)\s*\.\s*launch(?:PersistentContext)?\s*\(")
# Une commande, en plus : les outils du dépôt qui prennent la carte graphique, et ce qui écarterait la garde de Python.
REGLES_COMMANDE = [
    ("carte graphique du navigateur", re.compile(r"\bGPU\s*=\s*[\"']?[^\s\"']|--gpu\b")),
    ("carte graphique du navigateur (pose-bench sans CPU=1)", re.compile(r"\bpose-bench\b(?!.*(?:\bCPU=1|--cpu\b))", re.S)),
    ("garde de Python écartée", re.compile(r"\benv\s+-i\b")),
    ("garde de Python écartée", re.compile(r"\bpy(?:thon[\d.]*)?(?:\.exe)?[\"']?(?:\s+-[XW]\s*\S+|\s+-(?!c\b|m\b|[XW])[a-zA-Z]+)*\s+-(?!c\b|m\b|[XW])[a-zA-Z]*[IES]")),
]  # fmt: skip
# La seule façon permise de toucher à PYTHONPATH, sous Bash : entre guillemets doubles, l'ancienne valeur en dernière entrée.
GARDE_PYTHONPATH = re.compile(rf'\bPYTHONPATH="[^"$`]*{re.escape(os.pathsep)}\$(?:PYTHONPATH|\{{PYTHONPATH\}})"')
TOUCHE_PYTHONPATH = re.compile(r"PYTHONPATH\s*\+?=|env:\\?PYTHONPATH|\bunset\b[^\n;&|]*PYTHONPATH|-u\s*PYTHONPATH|--unset=PYTHONPATH", re.I)
# Les protections écrites dans le code : en retirer une est une demande de matériel.
PROTECTIONS = (SANS_DECODAGE_CHROME, "VIDEO_ACCELERATION_NONE")
# Un document ne s'exécute pas : il peut nommer ce qui est interdit.
DOCUMENTS = (".md",)
SCRIPTS = (".py", ".pyw", ".ps1", ".psm1", ".sh", ".bat", ".cmd", ".js", ".mjs", ".cjs", ".ts", ".mts", ".tsx", ".jsx", ".html", ".json", ".mk")
SCRIPT_MAX = 2_000_000


def _arguments(motif: re.Pattern, texte: str) -> list[str]:
    """Les arguments de chaque appel trouvé (motif fini par « ( »), jusqu'à sa parenthèse fermante."""
    sorties = []
    for m in motif.finditer(texte):
        ouvertes, fin = 1, m.end()
        while fin < len(texte) and ouvertes:
            ouvertes += {"(": 1, ")": -1}.get(texte[fin], 0)
            fin += 1
        sorties.append(texte[m.end() : fin])
    return sorties


def retraits(avant: str, apres: str) -> list[str]:
    """Les protections que ce changement enlève."""
    return [f"protection retirée (« {p} »)" for p in PROTECTIONS if avant.count(p) > apres.count(p)]


def fautes(texte: str) -> list[str]:
    """Ce qui, dans ce texte, demande le matériel : « raison (« extrait ») », une fois par raison."""
    sorties: dict[str, str] = {}
    for nom, motif in REGLES:
        if nom not in sorties and (m := motif.search(texte)):
            sorties[nom] = f"{nom} (« {m.group(0)[:60]} »)"
    if any(not re.search(r"[\"']CPU[\"']", x) or re.search(r"[\"'](?:GPU|AUTO|NPU|HETERO|MULTI)", x, re.I) for x in _arguments(COMPILE_OPENVINO, texte)):
        sorties["openvino"] = "compile_model sans nommer « CPU » seul"
    if any(SANS_DECODAGE_CHROME not in x for x in _arguments(LANCE_CHROME, texte)):
        sorties["chrome"] = f"navigateur lancé sans --{SANS_DECODAGE_CHROME}"
    return list(sorties.values())


# --- ce qu'une branche ajoute ---------------------------------------------------------------------------------------------


def _git(racine: Path, *args: str) -> str:
    import factory  # ici : factory importe ce module

    try:
        code, sortie, _ = factory.lancer(["git", "-C", str(racine), *args])  # délai tenu même si un petit-enfant de git reste en vie
    except OSError as e:  # TimeoutError compris
        raise RuntimeError(f"contrôle du décodage : git {args[0]} ({type(e).__name__})") from None
    if code:
        raise RuntimeError(f"contrôle du décodage : git {args[0]} a échoué")
    return sortie


def changements(diff: str) -> dict[str, tuple[str, str]]:
    """{fichier: (lignes retirées, lignes ajoutées)} d'un diff sans contexte."""
    sorties: dict[str, tuple[list[str], list[str]]] = {}
    fichier, entete = None, True
    for ligne in diff.split("\n"):
        if ligne.startswith("diff --git "):
            fichier, entete = None, True
        elif entete and ligne.startswith("+++ "):
            nom = ligne[4:].rstrip("\t\r").strip('"')
            fichier = nom.removeprefix("b/")
        elif ligne.startswith("@@"):
            entete = False
        elif not entete and fichier and ligne[:1] in ("-", "+"):
            sorties.setdefault(fichier, ([], []))[ligne[0] == "+"].append(ligne[1:])
    return {f: ("\n".join(moins), "\n".join(plus)) for f, (moins, plus) in sorties.items()}


def _refus(textes: dict[str, tuple[str, str]]) -> str | None:
    trouves = [
        f"{f} : {', '.join(x)}"
        for f, (moins, plus) in sorted(textes.items())
        if not f.lower().endswith(DOCUMENTS) and "\0" not in plus and (x := fautes(plus) + retraits(moins, plus))
    ]
    if not trouves:
        return None
    return f"{REFUS}, accélération matérielle demandée dans " + " ; ".join(trouves[:5]) + (" ; …" if len(trouves) > 5 else "")


# --text : un .gitattributes de la branche ne peut pas cacher un script en le disant binaire.
DIFF = ("diff", "--text", "--no-ext-diff", "--no-textconv", "--no-renames", "--no-color", "--src-prefix=a/", "--dst-prefix=b/", "--diff-filter=d", "-U0")


def refus_commit(commit: str, racine: Path = RACINE) -> str | None:
    """Pourquoi ce commit ne passe pas : ce qu'il ajoute à origin/main demande le matériel. None : rien trouvé. RuntimeError si git
    ne permet pas de le dire (l'appelant ne lance alors rien)."""
    try:
        _git(racine, "cat-file", "-e", f"{commit}^{{commit}}")
    except RuntimeError:
        _git(racine, "fetch", "--quiet", "origin")
    base = _git(racine, "merge-base", "origin/main", commit).strip()
    return _refus(changements(_git(racine, *DIFF, base, commit, "--")))


def refus_arbre(racine: Path) -> str | None:
    """La même chose pour un arbre de travail tel qu'il est sur le disque, fichiers modifiés ou pas encore suivis compris."""
    base = _git(racine, "merge-base", "origin/main", "HEAD").strip()
    textes = changements(_git(racine, *DIFF, base, "--"))
    for nom in _git(racine, "ls-files", "-z", "--others", "--exclude-standard", "--full-name", ":/").split("\0"):
        if nom:
            textes[nom] = ("", _lire(Path(_git(racine, "rev-parse", "--show-toplevel").strip()) / nom))
    return _refus(textes)


def _lire(chemin: Path) -> str:
    try:
        return chemin.read_bytes()[:SCRIPT_MAX].decode("utf-8", "replace")
    except OSError:
        return ""


# --- le crochet d'une passe -----------------------------------------------------------------------------------------------


def _chemin(mot: str, dossier: Path) -> Path:
    if os.name == "nt" and (m := re.match(r"^/([a-zA-Z])/(.*)", mot)):  # Git Bash : /c/dossier
        mot = f"{m.group(1)}:/{m.group(2)}"
    return dossier / mot


def _dossiers(commande: str, dossier: Path) -> list[Path]:
    """Les dossiers où la commande peut chercher ses scripts : le sien, puis ceux où elle se place (cd, pushd, -C)."""
    sorties = [dossier]
    for m in re.finditer(r"(?:\b(?:cd|pushd|chdir|Set-Location|sl)(?:\s+(?:--|-P|-L|/d|-Path|-LiteralPath))?|\s-C)\s+(\"[^\"]+\"|'[^']+'|[^\s;&|]+)", commande):
        sorties += [_chemin(m.group(1).strip("\"'"), d) for d in sorties[-4:]]
    return sorties


def _pythonpath_perdu(commande: str, powershell: bool) -> bool:
    """Vrai si la commande touche à PYTHONPATH autrement que par la forme permise (sous PowerShell : aucune)."""
    if powershell:
        return "PYTHONPATH" in commande.upper()
    return bool(TOUCHE_PYTHONPATH.search(GARDE_PYTHONPATH.sub("", commande)))


def fautes_commande(commande: str, dossier: Path, powershell: bool = False) -> list[str]:
    """Ce qu'une commande demande au matériel, elle-même ou par un script qu'elle nomme."""
    sorties = fautes(commande) + [nom for nom, motif in REGLES_COMMANDE if motif.search(commande)]
    if _pythonpath_perdu(commande, powershell):
        sorties.append(f'garde de Python écartée (sous Bash seulement : PYTHONPATH="<dossier>{os.pathsep}$PYTHONPATH")')
    dossiers = _dossiers(commande, dossier)
    for mot in dict.fromkeys(re.split(r"[\s\"'`;|&<>()=]+", commande)):
        if not mot.lower().endswith(SCRIPTS):
            continue
        try:
            for f in dict.fromkeys(_chemin(mot, d) for d in dossiers):
                if f.is_file():
                    sorties += [f"{f.name} : {x}" for x in fautes(_lire(f))]
        except (OSError, ValueError):
            continue
    return sorties


def fautes_appel(appel: dict) -> list[str]:
    """Ce qu'un appel d'outil de Claude Code demande au matériel."""
    outil, entree = appel.get("tool_name"), appel.get("tool_input") or {}
    if outil in ("Bash", "PowerShell", "Monitor"):
        return fautes_commande(str(entree.get("command") or ""), Path(appel.get("cwd") or "."), outil == "PowerShell")
    fichier = str(entree.get("file_path") or entree.get("notebook_path") or "")
    if fichier.lower().endswith(DOCUMENTS):
        return []
    morceaux = [entree.get("content"), entree.get("new_string"), entree.get("new_source")]
    morceaux += [e.get("new_string") for e in entree.get("edits") or [] if isinstance(e, dict)]
    avant = [entree.get("old_string"), *(e.get("old_string") for e in entree.get("edits") or [] if isinstance(e, dict))]
    texte = "\n".join(str(m) for m in morceaux if m)
    return fautes(texte) + retraits("\n".join(str(m) for m in avant if m), texte)


def crochet(entree: bytes) -> tuple[int, str]:
    """(code, message) pour Claude Code : 2 bloque l'appel et rend le message à la session. Un appel illisible est bloqué aussi :
    tout autre code laisserait passer."""
    try:
        trouvees = fautes_appel(json.loads(entree.decode("utf-8")))
    except Exception as e:  # noqa: BLE001 : une erreur du contrôle ne doit jamais laisser passer
        return 2, f"{REFUS} : appel non contrôlé ({type(e).__name__}), bloqué"
    if not trouvees:
        return 0, ""
    return 2, (
        f"{REFUS} : bloqué, {' ; '.join(dict.fromkeys(trouvees))}. Aucun essai d'accélération matérielle ou graphique sur ce poste, même pour "
        "mesurer (il s'est figé deux fois). Ne pas contourner : noter l'idée dans les findings. Pour lire du code qui en parle : outil Grep."
    )


def _argv_crochet() -> list[str]:
    return [Path(sys.executable).as_posix(), "-X", "utf8", Path(__file__).resolve().as_posix(), "crochet"]


def reglages_passe() -> dict:
    """Les réglages Claude Code d'une passe (--settings) : le crochet, pris dans le clone de la factory et pas dans l'arbre de la passe."""
    commande = " ".join(f'"{a}"' for a in _argv_crochet())
    outils = "Bash|PowerShell|Monitor|Write|Edit|MultiEdit|NotebookEdit"
    return {"hooks": {"PreToolUse": [{"matcher": outils, "hooks": [{"type": "command", "command": commande, "timeout": 60}]}]}}


def manque_crochet() -> str | None:
    """Pourquoi le crochet ne protège pas ; None s'il bloque une demande interdite (qui n'est pas lancée) et laisse passer le reste."""
    for commande, attendu in (("ffmpeg -hwaccel auto -i essai.mp4 -f null -", 2), ("git status", 0)):
        appel = {"tool_name": "Bash", "tool_input": {"command": commande}, "cwd": str(RACINE)}
        try:
            code = subprocess.run(_argv_crochet(), input=json.dumps(appel).encode(), capture_output=True, check=False, timeout=60).returncode
        except (OSError, subprocess.TimeoutExpired) as e:
            return f"contrôle du décodage pas vérifiable ({type(e).__name__})"
        if code != attendu:
            return "contrôle du décodage sans effet : le crochet de la passe ne répond pas comme prévu"
    return None


def manque_python(python: list[str]) -> str | None:
    """Pourquoi la garde d'OpenCV ne se charge pas dans ce python ; None si elle est en place (cv2 n'est pas chargé)."""
    essai = "import sitecustomize; print(sitecustomize.MARQUE)"
    try:
        r = subprocess.run([*python, "-c", essai], env=env_logiciel(dict(os.environ)), capture_output=True, text=True, check=False, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"garde du décodage logiciel pas vérifiable ({type(e).__name__})"
    return None if r.stdout.strip() == MARQUE else "garde du décodage logiciel absente du python des expériences"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("commande", choices=("verifier", "crochet"))
    p.add_argument("commits", nargs="*")
    p.add_argument("--racine", type=Path, default=RACINE)
    a = p.parse_args()
    if a.commande == "crochet":
        code, message = crochet(sys.stdin.buffer.read())
        if message:
            print(message, file=sys.stderr)
        sys.exit(code)
    refuses = 0
    for commit in a.commits or ["HEAD"]:
        try:
            refus = refus_commit(commit, a.racine)
        except RuntimeError as e:
            refus = str(e)
        refuses += bool(refus)
        print(f"{commit} : {refus or 'rien trouvé'}")
    sys.exit(1 if refuses else 0)


if __name__ == "__main__":
    main()
