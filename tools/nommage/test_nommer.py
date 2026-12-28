import json
import tempfile
import unittest
from pathlib import Path

import nommer
import paquet


class TestDejaLus(unittest.TestCase):
    def ecrire(self, texte: str) -> Path:
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        f = Path(d.name) / "v.pose.json"
        f.write_text(texte, encoding="utf-8")
        return f

    def test_mesures_rangees_a_la_fin_des_poses(self):
        f = self.ecrire('{"schema":"x","frames":[],"nommage":{"empreinte":"abc","sauts":[{"apexS":1.5}]}}')
        self.assertEqual(nommer.deja_lus(f, "abc"), [{"apexS": 1.5}])
        # Lues par un autre code : à refaire.
        self.assertIsNone(nommer.deja_lus(f, "abd"))
        self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["schema"], "x")

    def test_poses_sans_mesures(self):
        self.assertIsNone(nommer.deja_lus(self.ecrire('{"schema":"x","frames":[]}'), "abc"))
        self.assertIsNone(nommer.deja_lus(self.ecrire('{"a":1,"nommage":{"empreinte":"abc","sauts":[{"ap'), "abc"))
        self.assertIsNone(nommer.deja_lus(Path("absent.pose.json"), "abc"))


class TestEmpreinte(unittest.TestCase):
    def test_un_fichier_change_un_autre_paquet(self):
        with tempfile.TemporaryDirectory() as d:
            racine = Path(d)
            (racine / "src").mkdir()
            (racine / "scripts").mkdir()
            (racine / "package-lock.json").write_text("{}")
            (racine / "src" / "a.ts").write_text("1")
            avant = paquet.empreinte(racine)
            self.assertEqual(paquet.empreinte(racine), avant)
            (racine / "src" / "a.ts").write_text("2")
            self.assertNotEqual(paquet.empreinte(racine), avant)


if __name__ == "__main__":
    unittest.main()
