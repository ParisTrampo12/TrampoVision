"""Suivi quotidien de l'amont (le dépôt d'origine) : fusion dans `main` du fork et expériences pour la factory (#28).

Deux étapes, lancées chaque jour avant le créneau de la factory par le workflow `.github/workflows/amont.yml`, chacune dans
son propre job :

- `verifier` (job **sans aucun droit d'écriture**, car il exécute le code de l'amont : `npm ci`, tests, build) : récupère
  `origin/main` et l'amont, essaie la fusion dans une tête détachée et lance les vérifications de la CI. Rend l'état
  (`a-jour`, `conflit`, `echec`, `ok`) et les deux commits jugés. N'écrit rien nulle part et remet le dépôt local comme il
  était (`make amont` le lance à la main) ;
- `publier` (job avec le jeton, qui n'exécute aucun code de l'amont : git et gh seulement) : refait la fusion des **mêmes**
  commits (s'ils ont bougé entre-temps, ne publie rien : le passage suivant reprendra), puis
  - `ok` : crée les expériences de la factory (chaque commit qui touche l'analyse devient une issue `factory` + `claude:ok`
    à préparer, mode « tel »), pousse sur `main` du fork, **jamais** sur l'amont (le script refuse un `origin` qui pointe
    vers lui), et rend compte dans l'issue de suivi ;
  - `conflit` ou `echec` (ou un push refusé) : ne pousse rien, ouvre ou complète l'issue « amont : conflit ».

Bibliothèque standard seule ; `git` et `gh` sont appelés en sous-processus.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field

# Les chemins dont un changement touche la qualité de l'analyse : il mérite un passage au banc.
PERTINENTS = ("src/pose/", "src/pose3d/", "src/analysis/", "src/motion/", "src/skills/", "tools/reference/")
# Les outils de mesure rangés sous ces chemins, que l'appli n'exécute pas (banc de pose de l'amont, `make pose-bench`).
EXCLUS = ("src/pose/bench/",)
# Détecteur, modèle, choix et suivi du sauteur : l'étage « amont » de la factory (tools/factory/README.md).
CHANGE_LES_POSES = ("src/pose/", "src/motion/", "src/analysis/extractPoseTrack", "src/analysis/flightReread", "src/analysis/jumperTracks")
# Ce que déploie deploy-worker.yml : un push fait avec le jeton du workflow ne le déclenche pas.
WORKER = ("worker/", "src/skills/", "src/i18n/", "package.json", "package-lock.json")
TITRE_CONFLIT = "amont : conflit"
LABELS_EXPERIENCE = ("factory", "claude:ok")
ETATS = ("a-jour", "conflit", "echec", "ok")


@dataclass
class Commit:
    sha: str
    sujet: str
    fichiers: list[str] = field(default_factory=list)
    fusion: bool = False

    @property
    def court(self) -> str:
        return self.sha[:7]


def pertinent(commit: Commit) -> bool:
    """Un commit (hors commit de fusion) qui change du code de l'analyse, tests et outils de mesure exclus."""
    if commit.fusion:
        return False
    return any(f.startswith(PERTINENTS) and not f.startswith(EXCLUS) and ".test." not in f for f in commit.fichiers)


def lancer(commande: list[str], verifier: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(commande, capture_output=True, text=True, encoding="utf-8", check=verifier)


def git(*args: str, verifier: bool = True) -> str:
    return lancer(["git", *args], verifier).stdout.strip()


def nouveaux_commits(base: str, amont: str) -> list[Commit]:
    """Les commits de l'amont absents de la base, du plus ancien au plus récent, avec leurs fichiers."""
    sortie = git("log", "--reverse", "--format=%H%x1f%P%x1f%s", f"{base}..{amont}")
    commits = []
    for ligne in filter(None, sortie.splitlines()):
        sha, parents, sujet = ligne.split("\x1f", 2)
        fichiers = git("show", "--name-only", "--format=", sha).splitlines()
        commits.append(Commit(sha, sujet, [f for f in fichiers if f], fusion=len(parents.split()) > 1))
    return commits


def url(distant: str) -> str:
    return git("remote", "get-url", distant).removesuffix(".git").rstrip("/").lower()


def recuperer(distant: str, branche: str) -> tuple[str, str]:
    """Récupère le fork et l'amont ; rend (base, amont) : les têtes de `origin/<branche>` et `<distant>/<branche>`."""
    if url(distant) == url("origin"):
        raise SystemExit("origin pointe vers l'amont : refus de travailler (on ne pousse jamais chez l'auteur d'origine)")
    git("fetch", "--quiet", "origin", branche)
    git("fetch", "--quiet", distant, branche)
    return git("rev-parse", f"origin/{branche}"), git("rev-parse", f"{distant}/{branche}")


class TeteDetachee:
    """Travaille sur une tête détachée posée sur `base`, puis remet le dépôt sur ce qu'il avait (branche ou commit)."""

    def __init__(self, base: str):
        self.base = base

    def __enter__(self):
        if git("status", "--porcelain", "--untracked-files=no"):
            raise SystemExit("des fichiers suivis sont modifiés : commiter ou mettre de côté avant le suivi de l'amont")
        self.avant = git("symbolic-ref", "--quiet", "--short", "HEAD", verifier=False) or git("rev-parse", "HEAD")
        git("checkout", "--quiet", "--detach", self.base)
        return self

    def __exit__(self, *_):
        git("merge", "--abort", verifier=False)
        git("reset", "--quiet", "--hard", verifier=False)
        git("checkout", "--quiet", self.avant)


def fusionner(amont: str, message: str) -> list[str] | None:
    """Fusionne `amont` dans la tête ; rend None si la fusion est propre, sinon les fichiers en conflit (fusion annulée)."""
    if lancer(["git", "merge", "--no-ff", "-m", message, amont], verifier=False).returncode == 0:
        return None
    conflits = git("diff", "--name-only", "--diff-filter=U", verifier=False).splitlines()
    git("merge", "--abort", verifier=False)
    return conflits or ["(fusion refusée sans fichier en conflit, voir le journal)"]


def message_fusion(commits: list[Commit], suivi: int) -> str:
    return f"Fusion de l'amont ({len(commits)} commit(s), suivi quotidien #{suivi})"


def verifier(args: argparse.Namespace) -> dict:
    """Étape sans droits : fusion d'essai et vérifications. Rend {etat, base, amont}."""
    if not args.verifier:
        raise SystemExit("--verifier est obligatoire : rien ne se fusionne sans les vérifications")
    base, amont = recuperer(args.distant, args.branche)
    resultat = {"etat": "a-jour", "base": base, "amont": amont}
    if lancer(["git", "merge-base", "--is-ancestor", amont, base], verifier=False).returncode == 0:
        print("Amont : rien de neuf.")
        return resultat
    commits = nouveaux_commits(base, amont)
    print(f"Amont : {len(commits)} nouveau(x) commit(s) :\n{liste(commits)}")
    with TeteDetachee(base):
        if fusionner(amont, message_fusion(commits, args.suivi)) is not None:
            resultat["etat"] = "conflit"
            return resultat
        print(f"Vérifications : {args.verifier}", flush=True)
        resultat["etat"] = "ok" if subprocess.run(args.verifier, shell=True).returncode == 0 else "echec"
    return resultat


def liste(commits: list[Commit]) -> str:
    return "\n".join(f"- `{c.court}` {c.sujet}" for c in commits)


def bloc_experience(commit: Commit) -> str:
    touches = [f for f in commit.fichiers if f.startswith(PERTINENTS) and not f.startswith(EXCLUS)]
    fichiers = "\n".join(f"- `{f}`" for f in touches)
    # Ce qui change les poses se rejuge en les recalculant ; le reste relit celles du cache.
    etage = "amont" if any(f.startswith(CHANGE_LES_POSES) and ".test." not in f for f in touches) else "nommage"
    return (
        f"Nouveauté de l'amont, ajoutée par le suivi quotidien (#28) : `{commit.sha}`, « {commit.sujet} ».\n\n"
        f"Fichiers de l'analyse touchés :\n{fichiers}\n\n"
        "**À préparer** (session Claude) : lire `tools/nommage/README.md`, décider ce qui se compare au dernier retenu et à quel "
        "étage (`nommage` : poses en cache ; `amont` : poses recalculées par la chaîne native), écrire le code sur la branche ci-dessous et la pousser ; corriger le bloc de réglages s'il le faut. Si la nouveauté "
        "ne change rien à l'analyse, fermer l'issue en le disant.\n\n"
        "```factory\n"
        f"branche: factory/amont-{commit.court}\n"
        f"etage: {etage}\n"
        "```\n"
    )


class GitHub:
    """Les écritures sur GitHub ; en essai, elles sont seulement affichées."""

    def __init__(self, depot: str, essai: bool):
        self.depot, self.essai = depot, essai

    def gh(self, *args: str) -> str:
        return lancer(["gh", *args, "-R", self.depot]).stdout.strip()

    def ecrire(self, *args: str) -> str:
        if self.essai:
            print("[essai] gh " + " ".join(args)[:300])
            return ""
        return self.gh(*args)

    def commenter(self, numero: int, texte: str) -> None:
        self.ecrire("issue", "comment", str(numero), "--body", texte)

    def issue_ouverte(self, titre: str) -> int | None:
        recherche = f'"{titre}" in:title'
        trouvees = json.loads(self.gh("issue", "list", "--state", "open", "--search", recherche, "--json", "number,title"))
        return next((i["number"] for i in trouvees if i["title"] == titre), None)

    def experience_existe(self, commit: Commit) -> bool:
        trouvees = json.loads(self.gh("issue", "list", "--state", "all", "--search", f"amont {commit.court} in:title", "--json", "title"))
        return any(commit.court in i["title"] for i in trouvees)

    def creer(self, titre: str, corps: str, labels: tuple[str, ...] = ()) -> str:
        args = ["issue", "create", "--title", titre, "--body", corps]
        for label in labels:
            args += ["--label", label]
        return self.ecrire(*args)


def signaler_conflit(github: GitHub, cause: str, commits: list[Commit], detail: str, suivi: int) -> None:
    texte = f"**{cause}** : rien n'est fusionné.\n\nCommits de l'amont en attente :\n{liste(commits)}\n\n{detail}".strip()
    numero = github.issue_ouverte(TITRE_CONFLIT)
    if numero:
        github.commenter(numero, texte)
        lien = f"#{numero}"
    else:
        corps = texte + "\n\nÀ régler par une session : fusionner l'amont à la main sans perdre nos changements, puis fermer cette issue."
        lien = github.creer(TITRE_CONFLIT, corps) or "(issue à créer)"
    github.commenter(suivi, f"Suivi de l'amont : {cause[0].lower() + cause[1:]}, {len(commits)} commit(s) en attente, voir {lien}.")


def creer_experiences(github: GitHub, commits: list[Commit]) -> tuple[list[str], list[str]]:
    """Une issue d'expérience par commit qui touche l'analyse ; rend (créées, manquées). Une erreur n'arrête pas le reste."""
    creees, manquees = [], []
    for commit in filter(pertinent, commits):
        try:
            if github.experience_existe(commit):
                continue
            titre = f"Factory : amont {commit.court}, {commit.sujet}"[:250]
            lien = github.creer(titre, bloc_experience(commit), LABELS_EXPERIENCE)
            creees.append(f"- `{commit.court}` : {lien or '(essai)'}")
        except (subprocess.CalledProcessError, json.JSONDecodeError) as e:
            manquees.append(f"- `{commit.court}` {commit.sujet} ({type(e).__name__})")
    return creees, manquees


def publier(args: argparse.Namespace, github: GitHub) -> str:
    """Étape avec le jeton : publie le résultat de `verifier` sans exécuter de code de l'amont."""
    base, amont = recuperer(args.distant, args.branche)
    if (base, amont) != (args.base, args.amont):
        print("Le fork ou l'amont a bougé depuis la vérification : rien de publié, le passage suivant reprendra.")
        return "bouge"
    if args.etat == "a-jour":
        print("Amont : rien de neuf.")
        return "a-jour"
    commits = nouveaux_commits(base, amont)
    with TeteDetachee(base):
        conflits = fusionner(amont, message_fusion(commits, args.suivi))
        if conflits is not None:
            detail = "Fichiers en conflit :\n" + "\n".join(f"- `{f}`" for f in conflits)
            signaler_conflit(github, "Conflit de fusion", commits, detail, args.suivi)
            return "conflit"
        if args.etat != "ok":
            detail = "Les vérifications de la CI ont échoué sur la fusion (voir le journal du job « verifier » du workflow Amont)."
            signaler_conflit(github, "Vérifications en échec après fusion", commits, detail, args.suivi)
            return "echec"
        if github.essai:
            print("[essai] fusion faite en local, rien de poussé")
        else:
            push = lancer(["git", "push", "origin", f"HEAD:refs/heads/{args.branche}"], verifier=False)
            if push.returncode:
                signaler_conflit(github, "Push refusé", commits, "```\n" + push.stderr[-1500:] + "\n```", args.suivi)
                return "push"
        # Après le push seulement : une expérience ne vise que du code arrivé dans main.
        creees, manquees = creer_experiences(github, commits)

    texte = f"Suivi de l'amont : **{len(commits)} commit(s) fusionné(s)** dans `{args.branche}`, vérifications de la CI vertes.\n\n"
    texte += liste(commits) + "\n\n"
    texte += ("Expériences ajoutées à la file de la factory :\n" + "\n".join(creees)) if creees else "Pas de nouvelle expérience pour la factory."
    if manquees:
        texte += "\n\n**Expériences pas créées (erreur GitHub), à créer à la main** :\n" + "\n".join(manquees)
    if any(f.startswith(WORKER) for c in commits for f in c.fichiers):
        texte += (
            "\n\n**Worker pas redéployé** : ces commits touchent ce que déploie `deploy-worker.yml`, qu'un push du workflow ne "
            "déclenche pas. Le relancer à la main (Actions, « Deploy review Worker ») après relecture."
        )
    github.commenter(args.suivi, texte)
    return "fusionne"


def ecrire_sorties(resultat: dict) -> None:
    """Pour le job suivant du workflow (GITHUB_OUTPUT), et à l'écran."""
    print(json.dumps(resultat))
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.writelines(f"{k}={v}\n" for k, v in resultat.items())


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("etape", choices=("verifier", "publier"))
    p.add_argument("--distant", default="upstream", help="le remote de l'amont")
    p.add_argument("--branche", default="main")
    p.add_argument("--depot", default="ParisTrampo12/TrampoVision", help="le fork, où vont issues et commentaires")
    p.add_argument("--suivi", type=int, default=28, help="l'issue qui reçoit les comptes rendus")
    p.add_argument("--verifier", default="", help="verifier : les vérifications de la CI, lancées sur la fusion")
    p.add_argument("--etat", choices=ETATS, help="publier : l'état rendu par verifier")
    p.add_argument("--base", help="publier : le commit du fork jugé par verifier")
    p.add_argument("--amont", help="publier : le commit de l'amont jugé par verifier")
    p.add_argument("--pousser", action="store_true", help="publier : pousse et écrit sur GitHub ; sans lui, essai")
    args = p.parse_args(argv)
    if args.etape == "verifier":
        ecrire_sorties(verifier(args))
        return 0
    if not (args.etat and args.base and args.amont):
        p.error("publier demande --etat, --base et --amont (les sorties de verifier)")
    print(f"etat={publier(args, GitHub(args.depot, essai=not args.pousser))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
