import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import nommer
import paquet
from test_classifieur import saut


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


class TestAlEnvers(unittest.TestCase):
    def test_une_video_n_est_lue_qu_une_fois(self):
        with tempfile.TemporaryDirectory() as d:
            poses = Path(d) / "v.pose.json"
            poses.write_text("{}")
            demande = {"videos": [], "apprentissage": [{"videoId": "v", "poses": str(poses), "sauts": []}, {"videoId": "w", "poses": "absent", "sauts": []}]}
            lu = {**saut(4), "endroitS": 1.0}
            lire = mock.patch.object(nommer, "lire_sauts", side_effect=lambda videos, _: {v["videoId"]: [lu] for v in videos})
            with mock.patch.object(paquet, "CACHE", Path(d) / "cache"), mock.patch.object(paquet, "empreinte", lambda: "abc"), lire as lecture:
                premier, second = nommer.sauts_a_l_envers(demande), nommer.sauts_a_l_envers(demande)
                self.assertEqual([a.args[0] for a in lecture.call_args_list], [[{"videoId": "v", "poses": str(poses), "envers": True}], []])
                poses.write_text("{ }")  # d'autres poses : à relire
                nommer.sauts_a_l_envers(demande)
                self.assertEqual(len(lecture.call_args_list[-1].args[0]), 1)
            self.assertEqual(json.dumps(premier), json.dumps(second))
            self.assertEqual(second["v"][0][0], 1.0)


class TestReglesSeules(unittest.TestCase):
    def entiers(self, retrouvees: int) -> list[bool]:
        """Les lectures faites (avec l'enchaînement entier ou non) pour 20 figures notées, dont `retrouvees` ont un saut mesuré en face."""
        figure = {"quarts": 4, "sens": "back", "demi": 0, "position": "tuck", "simple": None}
        notes = [{"apexS": 2.0 * k, "etat": "figure", "figure": figure} for k in range(20)]
        demande = {"videos": [{"videoId": "v", "poses": "x"}], "apprentissage": [{"videoId": "w", "poses": "y", "sauts": notes}]}
        lues = []

        def mesurer(d, _, entier=False):
            lues.append(entier)
            return {"v": [], **({"w": [{"apexS": n["apexS"]} for n in notes[:retrouvees]]} if d.get("apprentissage") else {})}

        with tempfile.TemporaryDirectory() as d:
            entree, sortie = Path(d) / "demande.json", Path(d) / "sortie.json"
            entree.write_text(json.dumps(demande), encoding="utf-8")
            faux = {"sauts_de_synthese": lambda _: [], "sauts_a_l_envers": lambda *_: {}, "mesurer": mesurer, "repondre": lambda *_: {"videos": {}}}
            argv = ["nommer.py", "--demande", str(entree), "--sortie", str(sortie)]
            with mock.patch.multiple(nommer, **faux), mock.patch.object(sys, "argv", argv), mock.patch.object(paquet, "empreinte", lambda: "abc"):
                nommer.main()
        return lues

    def test_trop_peu_de_notes_retrouvees_l_enchainement_entier_est_lu(self):
        self.assertEqual(self.entiers(20), [False])
        self.assertEqual(self.entiers(19), [False, True])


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
