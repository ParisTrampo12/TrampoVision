import math
import unittest

import classifieur as c
import serie
from test_classifieur import ASSIS, TENDU, saut

DEBOUT = {"quarts": None, "sens": None, "demi": None, "position": None, "simple": "assis-debout"}


def figure(quarts: int = 0, sens: str | None = None, demi: int = 0) -> dict:
    return {"quarts": quarts, "sens": sens, "demi": demi, "position": "straight", "simple": None}


def simple(nom: str) -> dict:
    return {**ASSIS, "simple": nom}


def touche(apex: float, position: str = "debout", regard: int = 1, **postures) -> dict:
    """Un saut dont la réception (landing) ou le départ (takeoff) se lit sur la posture : tronc droit et cuisses à plat, assis."""
    lu = lambda p: [[regard * (p == "assis"), 0, 0] + [0] * 13 + [1]] * 3  # noqa: E731
    s = saut(apex)
    s["traits"]["timing"].update(takeoffTimeS=apex - 0.6, landingTimeS=apex + 0.6)
    s["traits"]["facing"]["sign"] = regard
    s["postures"] = {"takeoff": lu(postures.get("depart", "debout")), "landing": lu(position)}
    return s


def valeurs(*figures: tuple[dict, float]) -> dict:
    return {c.cle(f): (f, v) for f, v in figures}


SANS_POSTURE = serie.Contacts([], [])


class TestSerie(unittest.TestCase):
    def test_passages(self):
        self.assertEqual(serie.passages(figure(4, "back")), [("debout", "debout")])
        self.assertEqual(serie.passages(figure(3, "front")), [("debout", "dos"), ("ventre", "debout")])
        self.assertEqual(serie.passages(figure(3, "back")), [("debout", "ventre"), ("dos", "debout")])
        self.assertEqual(serie.passages(figure(5, "front")), [("debout", "ventre"), ("dos", "debout")])
        # Une demi-vrille retourne le corps : l'arrivée comme le départ peuvent être des deux côtés.
        self.assertEqual(set(serie.passages(figure(3, "front", 1))), {("debout", "dos"), ("debout", "ventre"), ("ventre", "debout"), ("dos", "debout")})
        self.assertEqual(serie.passages(simple("dos")), [("debout", "dos")])
        self.assertEqual(len(serie.passages(simple("nouveau nom"))), 16)

    def test_une_figure_part_de_la_ou_la_precedente_est_arrivee(self):
        # Le second saut est sûr : il part assis. Le premier hésitait : il est donc arrivé assis.
        sauts = [touche(1), touche(2.5)]
        doutes = [valeurs((TENDU, 0.0), (ASSIS, -0.5)), valeurs((DEBOUT, 0.0), (TENDU, -5.0))]
        noms = serie.decoder(sauts, doutes, SANS_POSTURE)
        self.assertEqual([n[0]["figure_simple"] for n in noms], ["assis", "assis-debout"])
        # Loin l'un de l'autre, l'athlète a pu se relever : chacun garde sa meilleure figure.
        noms = serie.decoder([touche(1), touche(6)], doutes, SANS_POSTURE)
        self.assertEqual([n[0]["figure_simple"] for n in noms], [None, "assis-debout"])

    def test_un_enchainement_impossible_reste_possible(self):
        doutes = [valeurs((TENDU, 0.0), (ASSIS, -9.0)), valeurs((DEBOUT, 0.0), (TENDU, -9.0))]
        noms = serie.decoder([touche(1), touche(2.5)], doutes, SANS_POSTURE)
        self.assertEqual([n[0]["figure_simple"] for n in noms], [None, "assis-debout"])

    def test_la_posture_au_contact_dit_l_arrivee(self):
        demande = {"videos": [{"videoId": "v", "poses": "x"}], "apprentissage": []}
        mesures = {"v": [touche(1, "assis", -1), touche(2.5, depart="assis"), touche(4)]}
        for i in range(10):
            # L'athlète regarde d'un côté ou de l'autre : la même posture, retournée.
            regard = 1 if i % 2 else -1
            mesures[f"v{i}"] = [touche(1, "assis", regard), touche(2.5, regard=regard, depart="assis"), touche(4, regard=regard)]
            notes = [{"apexS": t, "etat": "figure", "figure": f} for t, f in ((1, ASSIS), (2.5, DEBOUT), (4, TENDU))]
            demande["apprentissage"].append({"videoId": f"v{i}", "poses": "x", "sauts": notes})
        noms = serie.repondre(demande, mesures)["videos"]["v"]["sauts"]
        self.assertEqual([n["propositions"][0]["figure_simple"] for n in noms], ["assis", "assis-debout", None])

    def test_une_position_rare_vaut_mieux_que_sa_frequence(self):
        # Rien à lire : le modèle ne rend que la fréquence, dont une part est retirée.
        toile = serie.Contacts([[0.0]] * 20, ["debout"] * 18 + ["assis"] * 2)
        v = toile.valeurs([0.0])
        self.assertGreater(v["debout"], v["assis"])
        self.assertLess(v["debout"] - v["assis"], 0.75 * serie.POIDS_CONTACT * math.log(18 / 2))

    def test_poses_sans_postures_et_serie_vide(self):
        self.assertEqual(serie.posture(saut(1), "landing"), [0.0] * 51)
        self.assertEqual(serie.posture({**saut(1), "postures": {"landing": None, "takeoff": None}}, "landing"), [0.0] * 51)
        self.assertEqual({len(x) for paire in serie.contacts([touche(1), saut(9)]) for x in paire}, {102})
        self.assertEqual(serie.decoder([], [], SANS_POSTURE), [])


if __name__ == "__main__":
    unittest.main()
