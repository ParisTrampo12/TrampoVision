"""Tests du suivi de l'amont, sur de vrais dépôts git temporaires (stdlib seule ; GitHub est simulé)."""

import os
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[1] / "factory"))
import amont  # noqa: E402
import factory  # noqa: E402


class FauxGitHub(amont.GitHub):
    """Garde les écritures au lieu d'appeler gh."""

    def __init__(self, issues=None):
        super().__init__("x/y", essai=False)
        self.ecrits, self.issues = [], issues or []

    def gh(self, *args):
        raise AssertionError(f"appel réel de gh : {args}")

    def ecrire(self, *args):
        self.ecrits.append(args)
        return "https://github.com/x/y/issues/99" if args[:2] == ("issue", "create") else ""

    def issue_ouverte(self, titre):
        return next((i["number"] for i in self.issues if i["title"] == titre), None)

    def experience_existe(self, commit):
        return any(commit.court in i["title"] for i in self.issues)

    def crees(self):
        return [a for a in self.ecrits if a[:2] == ("issue", "create")]

    def commentaires(self, numero):
        return [a[a.index("--body") + 1] for a in self.ecrits if a[:3] == ("issue", "comment", str(numero))]


def sh(dossier, *args):
    return subprocess.run(["git", *args], cwd=dossier, check=True, capture_output=True, text=True).stdout.strip()


def ecrire(dossier, chemin, texte, message):
    f = Path(dossier, chemin)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(texte, encoding="utf-8")
    sh(dossier, "add", chemin)
    sh(dossier, "commit", "-q", "-m", message)


class Suivre(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        racine = Path(self.tmp.name)
        env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        self._env = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        self.amont, self.origine, self.fork = racine / "amont", racine / "origine.git", racine / "fork"
        sh(racine, "init", "-q", "-b", "main", str(self.amont))
        ecrire(self.amont, "README.md", "a\nb\nc\n", "départ")
        sh(racine, "clone", "-q", "--bare", str(self.amont), str(self.origine))
        sh(racine, "clone", "-q", str(self.origine), str(self.fork))
        sh(self.fork, "remote", "add", "upstream", str(self.amont))
        self._cwd = os.getcwd()
        os.chdir(self.fork)

    def tearDown(self):
        os.chdir(self._cwd)
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def args(self, **kw):
        return Namespace(**{"distant": "upstream", "branche": "main", "suivi": 28, "verifier": "git --version", **kw})

    def passer(self, github, verif="git --version", **kw):
        """Les deux étapes du workflow, comme dans amont.yml : verifier, puis publier avec ses sorties."""
        resultat = amont.verifier(self.args(verifier=verif))
        self.assertEqual(sh(self.fork, "status", "--porcelain", "--untracked-files=no"), "")
        self.assertEqual(sh(self.fork, "symbolic-ref", "--short", "HEAD"), "main")  # le dépôt est remis comme avant
        return resultat, amont.publier(self.args(**resultat, **kw), github)

    def test_rien_de_neuf(self):
        github = FauxGitHub()
        resultat, etat = self.passer(github)
        self.assertEqual((resultat["etat"], etat), ("a-jour", "a-jour"))
        self.assertEqual(github.ecrits, [])

    def test_fusion_propre_pousse_et_cree_l_experience(self):
        ecrire(self.fork, "notre.txt", "x\n", "notre changement")
        sh(self.fork, "push", "-q", "origin", "main")
        ecrire(self.amont, "src/pose/moteur.ts", "neuf\n", "Nouveau moteur")
        ecrire(self.amont, "src/pose/moteur.test.ts", "t\n", "Test seul")
        ecrire(self.amont, "src/ui/bouton.tsx", "b\n", "Bouton")
        github = FauxGitHub()
        resultat, etat = self.passer(github)
        self.assertEqual((resultat["etat"], etat), ("ok", "fusionne"))
        # La fusion est sur l'origine (le fork), avec nos changements et ceux de l'amont.
        sh(self.fork, "fetch", "-q", "origin")
        fichiers = sh(self.fork, "ls-tree", "-r", "--name-only", "origin/main").splitlines()
        self.assertIn("notre.txt", fichiers)
        self.assertIn("src/pose/moteur.ts", fichiers)
        # Une seule expérience : le commit qui touche l'analyse (pas le test seul, pas l'interface).
        crees = github.crees()
        self.assertEqual(len(crees), 1)
        self.assertIn("Nouveau moteur", crees[0][crees[0].index("--title") + 1])
        corps = crees[0][crees[0].index("--body") + 1]
        self.assertIn("```factory\nbranche: factory/amont-", corps)
        # Le bloc entre dans la file tel quel : la factory sait le lire.
        self.assertEqual(factory.lire_spec(corps)["etage"], "amont")
        self.assertEqual([crees[0][i + 1] for i, a in enumerate(crees[0]) if a == "--label"], ["factory", "claude:ok"])
        compte_rendu = github.commentaires(28)[0]
        self.assertIn("3 commit(s) fusionné(s)", compte_rendu)
        self.assertNotIn("Worker", compte_rendu)

    def test_changement_du_worker_signale(self):
        ecrire(self.amont, "worker/src/index.ts", "w\n", "Worker")
        github = FauxGitHub()
        self.assertEqual(self.passer(github)[1], "fusionne")
        self.assertIn("Worker pas redéployé", github.commentaires(28)[0])

    def test_experience_deja_creee_non_recreee(self):
        ecrire(self.amont, "src/analysis/sauts.ts", "s\n", "Sauts")
        court = sh(self.amont, "rev-parse", "--short=7", "HEAD")
        github = FauxGitHub(issues=[{"number": 40, "title": f"Factory : amont {court}, Sauts"}])
        self.assertEqual(self.passer(github)[1], "fusionne")
        self.assertEqual(github.crees(), [])

    def test_erreur_github_sur_une_experience_n_arrete_pas_la_fusion(self):
        ecrire(self.amont, "src/analysis/sauts.ts", "s\n", "Sauts")

        class Panne(FauxGitHub):
            def experience_existe(self, commit):
                raise subprocess.CalledProcessError(1, "gh")

        github = Panne()
        self.assertEqual(self.passer(github)[1], "fusionne")
        self.assertIn("pas créées", github.commentaires(28)[0])

    def test_conflit_ne_fusionne_rien(self):
        ecrire(self.fork, "README.md", "a\nNOUS\nc\n", "nous")
        sh(self.fork, "push", "-q", "origin", "main")
        ecrire(self.amont, "README.md", "a\nEUX\nc\n", "eux")
        avant = sh(self.fork, "rev-parse", "origin/main")
        github = FauxGitHub()
        resultat, etat = self.passer(github)
        self.assertEqual((resultat["etat"], etat), ("conflit", "conflit"))
        self.assertEqual(sh(self.fork, "rev-parse", "origin/main"), avant)
        crees = github.crees()
        self.assertEqual(crees[0][crees[0].index("--title") + 1], amont.TITRE_CONFLIT)
        self.assertIn("`README.md`", crees[0][crees[0].index("--body") + 1])
        self.assertIn("conflit de fusion", github.commentaires(28)[0])

    def test_conflit_deja_ouvert_complete_l_issue(self):
        ecrire(self.fork, "README.md", "a\nNOUS\nc\n", "nous")
        sh(self.fork, "push", "-q", "origin", "main")
        ecrire(self.amont, "README.md", "a\nEUX\nc\n", "eux")
        github = FauxGitHub(issues=[{"number": 31, "title": amont.TITRE_CONFLIT}])
        self.assertEqual(self.passer(github)[1], "conflit")
        self.assertEqual(github.crees(), [])
        self.assertEqual(len(github.commentaires(31)), 1)

    def test_verification_en_echec_ne_pousse_rien(self):
        ecrire(self.amont, "src/pose/moteur.ts", "neuf\n", "Nouveau moteur")
        avant = sh(self.fork, "rev-parse", "origin/main")
        github = FauxGitHub()
        resultat, etat = self.passer(github, verif="git n-existe-pas")
        self.assertEqual((resultat["etat"], etat), ("echec", "echec"))
        sh(self.fork, "fetch", "-q", "origin")
        self.assertEqual(sh(self.fork, "rev-parse", "origin/main"), avant)
        self.assertEqual(len(github.crees()), 1)  # l'issue « amont : conflit », pas d'expérience
        self.assertEqual(github.crees()[0][github.crees()[0].index("--title") + 1], amont.TITRE_CONFLIT)

    def test_amont_qui_bouge_entre_les_deux_etapes(self):
        ecrire(self.amont, "src/pose/moteur.ts", "neuf\n", "Nouveau moteur")
        resultat = amont.verifier(self.args())
        ecrire(self.amont, "src/pose/autre.ts", "x\n", "Pas vérifié")
        github = FauxGitHub()
        self.assertEqual(amont.publier(self.args(**resultat), github), "bouge")
        self.assertEqual(github.ecrits, [])

    def test_push_refuse_ne_cree_pas_d_experience(self):
        ecrire(self.amont, "src/pose/moteur.ts", "neuf\n", "Nouveau moteur")
        resultat = amont.verifier(self.args())
        sh(self.fork, "remote", "set-url", "--push", "origin", str(Path(self.tmp.name, "absent.git")))  # push refusé
        github = FauxGitHub()
        self.assertEqual(amont.publier(self.args(**resultat), github), "push")
        titres = [a[a.index("--title") + 1] for a in github.crees()]
        self.assertEqual(titres, [amont.TITRE_CONFLIT])

    def test_verifications_obligatoires(self):
        with self.assertRaises(SystemExit):
            amont.verifier(self.args(verifier=""))

    def test_refuse_un_origin_qui_pointe_vers_l_amont(self):
        sh(self.fork, "remote", "set-url", "origin", str(self.amont))
        with self.assertRaises(SystemExit):
            amont.verifier(self.args())

    def test_essai_ne_pousse_pas(self):
        ecrire(self.amont, "src/pose/moteur.ts", "neuf\n", "Nouveau moteur")
        avant = sh(self.fork, "rev-parse", "origin/main")
        github = FauxGitHub()
        github.essai = True
        self.assertEqual(self.passer(github)[1], "fusionne")
        sh(self.fork, "fetch", "-q", "origin")
        self.assertEqual(sh(self.fork, "rev-parse", "origin/main"), avant)

    def test_verifier_remet_une_branche_de_travail(self):
        sh(self.fork, "switch", "-q", "-c", "travail")
        ecrire(self.amont, "src/pose/moteur.ts", "neuf\n", "Nouveau moteur")
        avant = sh(self.fork, "rev-parse", "HEAD")
        self.assertEqual(amont.verifier(self.args())["etat"], "ok")
        self.assertEqual(sh(self.fork, "symbolic-ref", "--short", "HEAD"), "travail")
        self.assertEqual(sh(self.fork, "rev-parse", "HEAD"), avant)


class Pertinent(unittest.TestCase):
    def test_regles(self):
        self.assertTrue(amont.pertinent(amont.Commit("a" * 40, "x", ["src/analysis/jumperTracks.ts"])))
        self.assertFalse(amont.pertinent(amont.Commit("a" * 40, "x", ["src/analysis/jumperTracks.test.ts"])))
        self.assertFalse(amont.pertinent(amont.Commit("a" * 40, "x", ["src/ui/About.tsx", "README.md"])))
        self.assertFalse(amont.pertinent(amont.Commit("a" * 40, "x", ["src/pose/engines.ts"], fusion=True)))
        # Le banc de pose de l'amont (make pose-bench) mesure, il ne change pas l'analyse.
        self.assertFalse(amont.pertinent(amont.Commit("a" * 40, "x", ["src/pose/bench/score.ts", "scripts/pose-bench.ts"])))
        self.assertTrue(amont.pertinent(amont.Commit("a" * 40, "x", ["src/pose/bench/run.ts", "src/pose/fusion.ts"])))



class Etage(unittest.TestCase):
    def test_etage_selon_les_fichiers(self):
        for fichiers, attendu in (
            (["src/motion/a.ts"], "amont"),
            (["src/analysis/jumperTracks.ts"], "amont"),
            (["src/skills/x.ts", "src/pose/bench/y.ts"], "nommage"),
            (["src/skills/x.ts", "src/pose/a.test.ts"], "nommage"),
        ):
            commit = Namespace(sha="a" * 40, court="aaaaaaa", sujet="s", fichiers=fichiers)
            with self.subTest(fichiers=fichiers):
                self.assertEqual(factory.lire_spec(amont.bloc_experience(commit))["etage"], attendu)

if __name__ == "__main__":
    unittest.main()
