"""Suivi quotidien de l'amont (le dépôt d'origine) : fusion dans `main` du fork et expériences pour la factory (#28).

Lancé chaque jour avant le créneau de la factory par le workflow `.github/workflows/amont.yml` (à la main : `make amont`, qui
ne pousse rien et n'écrit rien sur GitHub sans `POUSSER=1`) :

1. récupère la branche de l'amont et liste les commits qui ne sont pas encore dans le fork ;
2. rien de neuf : s'arrête sans rien écrire ;
3. fusionne ; un conflit, ou des vérifications en échec (`--verifier`, les mêmes que la CI), ou un push refusé : ne pousse rien,
   ouvre (ou complète) l'issue « amont : conflit » ;
4. fusion propre et vérifications vertes : pousse sur `main` du fork, **jamais** sur l'amont (le script refuse un `origin` qui
   pointe vers l'amont) ;
5. chaque nouveau commit de l'amont qui touche l'analyse (moteur de pose, détecteur, choix du sauteur, sauts, figures) devient
   une expérience « à préparer » de la factory : une issue `factory` + `claude:ok` avec son bloc de réglages, mode « tel » ;
6. rend compte dans l'issue de suivi (`--suivi`).

Bibliothèque standard seule ; `git` et `gh` sont appelés en sous-processus.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass, field

# Les chemins dont un changement touche la qualité de l'analyse : il mérite un passage au banc.
PERTINENTS = ("src/pose/", "src/pose3d/", "src/analysis/", "src/motion/", "src/skills/", "tools/reference/")
TITRE_CONFLIT = "amont : conflit"
LABELS_EXPERIENCE = ("factory", "claude:ok")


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
    """Un commit (hors commit de fusion) qui change du code de l'analyse, tests exclus."""
    if commit.fusion:
        return False
    return any(f.startswith(PERTINENTS) and ".test." not in f for f in commit.fichiers)


def lancer(commande: list[str], verifier: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(commande, capture_output=True, text=True, encoding="utf-8", check=verifier)


def git(*args: str, verifier: bool = True) -> str:
    return lancer(["git", *args], verifier).stdout.strip()


def nouveaux_commits(distant: str, branche: str) -> list[Commit]:
    """Les commits de l'amont absents du fork, du plus ancien au plus récent, avec leurs fichiers."""
    sortie = git("log", "--reverse", "--format=%H%x1f%P%x1f%s", f"{branche}..{distant}/{branche}")
    commits = []
    for ligne in filter(None, sortie.splitlines()):
        sha, parents, sujet = ligne.split("\x1f", 2)
        fichiers = git("show", "--name-only", "--format=", sha).splitlines()
        commits.append(Commit(sha, sujet, [f for f in fichiers if f], fusion=len(parents.split()) > 1))
    return commits


def url(distant: str) -> str:
    return git("remote", "get-url", distant).removesuffix(".git").rstrip("/").lower()


def liste(commits: list[Commit]) -> str:
    return "\n".join(f"- `{c.court}` {c.sujet}" for c in commits)


def bloc_experience(commit: Commit) -> str:
    fichiers = "\n".join(f"- `{f}`" for f in commit.fichiers if f.startswith(PERTINENTS))
    return (
        f"Nouveauté de l'amont, fusionnée dans `main` par le suivi quotidien (#28) : `{commit.sha}`, « {commit.sujet} ».\n\n"
        f"Fichiers de l'analyse touchés :\n{fichiers}\n\n"
        "**À préparer** (session Claude) : décider ce qui se compare au dernier retenu (moteur, choix du sauteur #15, relecture des "
        "vols), écrire le code sur la branche ci-dessous et la pousser ; corriger le bloc de réglages s'il le faut. Si la nouveauté "
        "ne change rien à l'analyse, fermer l'issue en le disant.\n\n"
        "```factory\n"
        f"branche: factory/amont-{commit.court}\n"
        "moteur: rtmpose-humanart\n"
        "relecture: oui\n"
        "mode: tel\n"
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
    github.commenter(suivi, f"Suivi de l'amont : {cause.lower()}, {len(commits)} commit(s) en attente, voir {lien}.")


def suivre(args: argparse.Namespace, github: GitHub) -> str:
    """Un passage du suivi. Rend l'état : a-jour, conflit, verification, push ou fusionne."""
    if url(args.distant) == url("origin"):
        raise SystemExit("origin pointe vers l'amont : refus de pousser chez l'auteur d'origine")
    git("fetch", "--quiet", args.distant, args.branche)
    commits = nouveaux_commits(args.distant, args.branche)
    if not commits:
        print("Amont : rien de neuf.")
        return "a-jour"
    print(f"Amont : {len(commits)} nouveau(x) commit(s) :\n{liste(commits)}")

    message = f"Fusion de l'amont ({len(commits)} commit(s), suivi quotidien #{args.suivi})"
    fusion = lancer(["git", "merge", "--no-ff", "-m", message, f"{args.distant}/{args.branche}"], verifier=False)
    if fusion.returncode:
        conflits = git("diff", "--name-only", "--diff-filter=U", verifier=False).splitlines()
        git("merge", "--abort", verifier=False)
        detail = "Fichiers en conflit :\n" + "\n".join(f"- `{f}`" for f in conflits) if conflits else fusion.stdout[-1500:]
        signaler_conflit(github, "Conflit de fusion", commits, detail, args.suivi)
        return "conflit"

    if args.verifier:
        print(f"Vérifications : {args.verifier}", flush=True)
        verif = subprocess.run(args.verifier, shell=True)
        if verif.returncode:
            git("reset", "--hard", "ORIG_HEAD")
            detail = f"Commande : `{args.verifier}` (voir le journal du workflow)."
            signaler_conflit(github, "Vérifications en échec après fusion", commits, detail, args.suivi)
            return "verification"

    if args.pousser and not github.essai:
        push = lancer(["git", "push", "origin", f"HEAD:{args.branche}"], verifier=False)
        if push.returncode:
            signaler_conflit(github, "Push refusé", commits, "```\n" + push.stderr[-1500:] + "\n```", args.suivi)
            return "push"
    else:
        print("[essai] fusion faite en local, rien de poussé")

    experiences = []
    for commit in filter(pertinent, commits):
        if github.experience_existe(commit):
            continue
        lien = github.creer(f"Factory : amont {commit.court}, {commit.sujet}"[:250], bloc_experience(commit), LABELS_EXPERIENCE)
        experiences.append(f"- `{commit.court}` : {lien or '(issue à créer)'}")
    compte_rendu = f"Suivi de l'amont : **{len(commits)} commit(s) fusionné(s)** dans `{args.branche}`, vérifications vertes."
    compte_rendu += f"\n\n{liste(commits)}\n\n"
    if experiences:
        compte_rendu += "Expériences ajoutées à la file de la factory :\n" + "\n".join(experiences)
    else:
        compte_rendu += "Aucun ne touche l'analyse : pas d'expérience."
    github.commenter(args.suivi, compte_rendu)
    return "fusionne"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--distant", default="upstream", help="le remote de l'amont")
    p.add_argument("--branche", default="main")
    p.add_argument("--depot", default="ParisTrampo12/TrampoVision", help="le fork, où vont issues et commentaires")
    p.add_argument("--suivi", type=int, default=28, help="l'issue qui reçoit les comptes rendus")
    p.add_argument("--verifier", default="", help="commande lancée après la fusion (celles de la CI) ; un échec annule tout")
    p.add_argument("--pousser", action="store_true", help="pousse la fusion et écrit sur GitHub ; sans lui, essai")
    args = p.parse_args(argv)
    etat = suivre(args, GitHub(args.depot, essai=not args.pousser))
    print(f"etat={etat}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
