"""Tests du contrôle d'envoi du clone de la factory (#60, tools/factory/pre-push) : seules passent la création et l'avance d'une
branche factory/<nom-court> du fork. Le crochet est lancé comme git le lance (arguments et références sur l'entrée)."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import envoi  # noqa: E402

CROCHET = Path(__file__).with_name("pre-push")
FORK = "https://github.com/ParisTrampo12/TrampoVision.git"
ZERO = "0" * 40


def trouver_sh() -> str | None:
    """Le sh de Git (sous Windows, à côté de git.exe : un autre bash du PATH peut être celui de WSL)."""
    if os.name != "nt":
        return shutil.which("sh")
    git = shutil.which("git")
    for parent in Path(git).resolve().parents if git else ():
        for sh in (parent / "bin" / "sh.exe", parent / "usr" / "bin" / "sh.exe"):
            if sh.exists():
                return str(sh)
    return None


class AvecDepot(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.depot = Path(d.name)
        self.sh = trouver_sh()
        self.assertIsNotNone(self.sh, "sh introuvable")
        self.git("init", "--quiet")
        self.premier = self.commit("un")
        self.second = self.commit("deux")
        self.git("checkout", "--quiet", "--detach", self.premier)
        self.ecart = self.commit("ailleurs")

    def git(self, *args: str) -> str:
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        reglages = ("-c", "user.name=t", "-c", "user.email=t@example.com")
        return subprocess.run(["git", *reglages, *args], cwd=self.depot, env=env, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, message: str) -> str:
        self.git("commit", "--quiet", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")


class PrePush(AvecDepot):
    def envoi(self, *refs: tuple[str, str, str], url: str = FORK) -> subprocess.CompletedProcess:
        lignes = "".join(f"HEAD {local} {distante} {distant}\n" for local, distante, distant in refs)
        return subprocess.run(
            [self.sh, str(CROCHET), "origin", url], cwd=self.depot, input=lignes.encode(), capture_output=True, check=False
        )

    def accepte(self, *refs, **k):
        r = self.envoi(*refs, **k)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))

    def refuse(self, motif: str, *refs, **k):
        r = self.envoi(*refs, **k)
        self.assertEqual(r.returncode, 1)
        self.assertIn(motif, r.stderr.decode("utf-8"))

    def test_creation_et_avance_d_une_branche_d_essai(self):
        self.accepte((self.second, "refs/heads/factory/serie-entiere", ZERO))
        self.accepte((self.second, "refs/heads/factory/serie-entiere", self.premier))

    def test_main_et_autres_branches_refusees(self):
        for ref in ("main", "factory", "factory-x", "autre", "amont/suivi", "factory/", "factory/a/b", "factory/X", "Factory/x", "factory/main x"):
            with self.subTest(ref=ref):
                self.refuse("refusé", (self.second, f"refs/heads/{ref}", ZERO))
        self.refuse("pas une branche d'essai", (self.second, "refs/heads/main", self.premier))

    def test_etiquettes_et_autres_references_refusees(self):
        self.refuse("pas une branche d'essai", (self.second, "refs/tags/v1", ZERO))
        self.refuse("pas une branche d'essai", (self.second, "refs/tags/factory/x", ZERO))
        self.refuse("pas une branche d'essai", (self.second, "refs/notes/commits", ZERO))

    def test_suppression_refusee(self):
        self.refuse("suppression", (ZERO, "refs/heads/factory/x", self.premier))
        self.refuse("refusé", (ZERO, "refs/heads/main", self.premier))

    def test_reecriture_refusee(self):
        self.refuse("réécrite", (self.ecart, "refs/heads/factory/x", self.second))
        self.refuse("réécrite", (self.premier, "refs/heads/factory/x", self.second))
        self.refuse("réécrite", (self.second, "refs/heads/factory/x", "1" * 40))  # commit distant inconnu ici

    def test_une_seule_reference_interdite_refuse_tout_l_envoi(self):
        bonne = (self.second, "refs/heads/factory/x", ZERO)
        self.refuse("refusé", bonne, (self.second, "refs/heads/main", self.premier))
        self.refuse("refusé", (self.second, "refs/heads/main", self.premier), bonne)

    def test_autre_depot_refuse(self):
        bonne = (self.second, "refs/heads/factory/x", ZERO)
        for url in ("https://github.com/autre/TrampoVision.git", "DISABLED", "", FORK + "/x", "https://exemple.org/ParisTrampo12/TrampoVision.git"):
            with self.subTest(url=url):
                self.refuse("pas le dépôt du club", bonne, url=url)
        self.accepte(bonne, url="https://github.com/ParisTrampo12/TrampoVision")

    def test_fins_de_ligne_unix(self):
        self.assertNotIn(b"\r", CROCHET.read_bytes())

    def test_entree_vide_ou_sans_fin_de_ligne(self):
        def lancer(entree: str) -> int:
            cmd = [self.sh, str(CROCHET), "origin", FORK]
            return subprocess.run(cmd, cwd=self.depot, input=entree.encode(), capture_output=True, check=False).returncode

        self.assertEqual(lancer(""), 1)
        self.assertEqual(lancer(f"HEAD {self.second} refs/heads/main {ZERO}"), 1)
        self.assertEqual(lancer(f"HEAD {self.second} refs/heads/factory/x {ZERO}"), 0)


class Pose(AvecDepot):
    """envoi.py : la pose, et la preuve que git exécute bien ce crochet."""

    def setUp(self):
        super().setUp()
        self.crochets = self.depot / "communs"
        self.crochets.mkdir()
        self.git("config", "core.hooksPath", str(self.depot / ".git" / "hooks"))

    def test_absent_puis_pose_puis_altere(self):
        self.assertIn("absent", envoi.manque(self.depot))
        envoi.poser(self.depot)
        self.assertIsNone(envoi.manque(self.depot))
        cible = envoi.emplacement(self.depot)
        cible.write_text(cible.read_text(encoding="utf-8") + "# altéré\n", encoding="utf-8")
        self.assertIn("différent", envoi.manque(self.depot))
        envoi.poser(self.depot)
        self.assertIsNone(envoi.manque(self.depot))

    def test_autre_crochet_pas_ecrase(self):
        cible = envoi.emplacement(self.depot)
        cible.parent.mkdir(exist_ok=True)
        cible.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            envoi.poser(self.depot)
        self.assertEqual(cible.read_text(encoding="utf-8"), "#!/bin/sh\nexit 0\n")

    def test_dossier_de_crochets_commun(self):
        envoi.poser(self.depot)
        self.git("config", "core.hooksPath", str(self.crochets))
        self.assertIn("sans effet", envoi.manque(self.depot))  # aucun relais : git n'exécute pas le nôtre
        relais = self.crochets / "pre-push"
        relais.write_bytes(b'#!/bin/sh\nexec "$(git rev-parse --git-common-dir)/hooks/pre-push" "$@"\n')
        relais.chmod(0o755)
        self.assertIsNone(envoi.manque(self.depot))


if __name__ == "__main__":
    unittest.main()
