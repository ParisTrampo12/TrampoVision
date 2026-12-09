"""Tests de l'import Trampoline-AQA (ni xlrd, ni vidéo, ni ffmpeg) : python -m unittest discover."""

import csv
import tempfile
import unittest
from pathlib import Path

from aqa_import import ECHEC, classer, instants_coupures, ecrire_manifeste, etiquettes_depuis_lignes, technique

TITRES = ["ID", "Trampoline Competition ID", "Competition Stages", "Serial Number", "Name", "Gender", "Nation",
          "Difficulty", "Execution", "Flight Time", "Horizontal", "Penalties", "Score", "Rank", "Action Count", "", "ID"]


def ligne(n: float, actions: float = 10.0, sexe: str = "woman") -> list:
    return [n, "2020_Tokyo_Olympics", "Final Round", 1.0, "UNE ATHLETE", sexe, "FRA",
            15.5, 16.2, 15.135, 9.4, -0.2, 56.035, 1.0, actions, "", n]


TECH = {"duree_s": "30", "largeur": "1920", "hauteur": "1080"}


class Etiquettes(unittest.TestCase):
    def test_lit_les_colonnes_sans_le_nom(self):
        e = etiquettes_depuis_lignes([TITRES, ligne(3.0), ligne(4.0, 7.0, "man")])
        self.assertEqual(sorted(e), [3, 4])
        self.assertEqual(e[3]["nb_actions"], "10")
        self.assertEqual(e[3]["temps_vol"], "15.135")
        self.assertEqual(e[3]["penalites"], "-0.2")
        self.assertEqual(e[3]["sexe"], "F")
        self.assertEqual(e[4]["sexe"], "H")
        self.assertNotIn("UNE ATHLETE", e[3].values())

    def test_colonne_absente(self):
        with self.assertRaises(ValueError):
            etiquettes_depuis_lignes([TITRES[:5], ligne(1.0)[:5]])

    def test_ignore_les_lignes_vides(self):
        self.assertEqual(len(etiquettes_depuis_lignes([TITRES, ligne(1.0), [""] * len(TITRES)])), 1)


class Classer(unittest.TestCase):
    def setUp(self):
        self.e = etiquettes_depuis_lignes([TITRES, ligne(1.0), ligne(2.0, 4.0)])

    def test_routine_complete_et_plan_stable(self):
        self.assertEqual(classer(TECH, self.e[1], [1.0, 28.5])[0], "oui")

    def test_routine_interrompue(self):
        u, raison = classer(TECH, self.e[2], [])
        self.assertEqual(u, "partiel")
        self.assertIn("4 actions", raison)

    def test_actions_ecrites_en_decimal(self):
        self.assertEqual(classer(TECH, {**self.e[1], "nb_actions": "10.0"}, [])[0], "oui")

    def test_ffmpeg_en_echec_n_est_pas_oui(self):
        u, raison = classer(TECH, self.e[1], ECHEC)
        self.assertEqual(u, "partiel")
        self.assertIn("non comptés", raison)

    def test_trop_de_plans(self):
        u, raison = classer(TECH, self.e[1], [0.5, 12.0, 15.0])
        self.assertEqual(u, "partiel")
        self.assertIn("2 changement(s)", raison)

    def test_sans_video_ni_etiquette(self):
        self.assertEqual(classer(None, self.e[1], [])[0], "non")
        self.assertEqual(classer(TECH, None, [])[0], "non")
        self.assertEqual(classer({**TECH, "duree_s": "4"}, self.e[1], [])[0], "non")


class Technique(unittest.TestCase):
    def test_video_de_diffusion(self):
        t = technique({"streams": [{"codec_type": "audio"}, {"codec_type": "video", "codec_name": "h264", "width": 1920,
                                    "height": 1080, "avg_frame_rate": "25/1"}], "format": {"duration": "27.04"}})
        self.assertEqual((t["largeur"], t["hauteur"], t["fps"], t["duree_s"], t["orientation"]), ("1920", "1080", "25", "27", "paysage"))

    def test_tournee(self):
        t = technique({"streams": [{"codec_type": "video", "width": 1920, "height": 1080, "avg_frame_rate": "30000/1001",
                                    "side_data_list": [{"rotation": -90}]}], "format": {"duration": "3"}})
        self.assertEqual((t["largeur"], t["fps"], t["orientation"]), ("1080", "29.97", "portrait"))

    def test_sans_video(self):
        self.assertIsNone(technique({"streams": [{"codec_type": "audio"}]}))


class Divers(unittest.TestCase):
    def test_coupures(self):
        sortie = "[Parsed_showinfo_2 @ 0] n:   0 pts: 1 pts_time:12.4 \n[Parsed_showinfo_2 @ 0] n:   1 pts: 2 pts_time:20.1 \n"
        self.assertEqual(instants_coupures(sortie), [12.4, 20.1])
        self.assertEqual(instants_coupures("rien"), [])

    def test_manifeste_lisible_comme_videoBase(self):
        with tempfile.TemporaryDirectory() as d:
            chemin = Path(d) / "base" / "manifeste.csv"
            ecrire_manifeste(chemin, [{"id": "a001", "chemin": r"C:\x;y\1.mp4", "utilisable": "oui"}])
            brut = chemin.read_bytes()
            self.assertTrue(brut.startswith("\ufeff".encode()))
            self.assertIn(b"\r\n", brut)
            lignes = list(csv.DictReader(chemin.open(encoding="utf-8-sig", newline=""), delimiter=";"))
            self.assertEqual((lignes[0]["id"], lignes[0]["chemin"], lignes[0]["utilisable"]), ("a001", r"C:\x;y\1.mp4", "oui"))


if __name__ == "__main__":
    unittest.main()
