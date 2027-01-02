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

    def test_le_genre_d_avant_et_celui_d_apres_departagent(self):
        # Les notes : des sauts droits d'élan, puis des saltos à la suite. Entre deux saltos, un saut qui hésite en est un ; entre deux droits, non.
        salto = figure(4, "back")
        notes = [{"apexS": 1.5 * i, "etat": "figure", "figure": f} for i, f in enumerate([TENDU] * 6 + [salto] * 6)]
        suites = serie.suites_de_genres([{"sauts": notes}] * 4)
        self.assertGreater(suites["droit", "droit"], 0)
        self.assertLess(suites["salto", "droit"], 0)
        doute, sur_droit, sur_salto = valeurs((TENDU, 0.0), (salto, 0.0)), valeurs((TENDU, 0.0)), valeurs((salto, 0.0))
        sauts = [touche(t) for t in (1, 2.5, 4)]
        milieu = lambda *autour: serie.decoder(sauts, [autour[0], doute, autour[1]], SANS_POSTURE, suites)[1][0]["somersaults"]  # noqa: E731
        self.assertEqual((milieu(sur_salto, sur_salto), milieu(sur_droit, sur_droit)), (1, 0))

    def test_sans_notes_l_ordre_des_genres_ne_compte_pas(self):
        self.assertEqual(set(serie.suites_de_genres([]).values()), {0.0})
        # Un saut raté entre deux figures, ou un long repos : elles ne se suivent pas.
        rate, loin = {"apexS": 2, "etat": "rate"}, {"apexS": 9, "etat": "figure", "figure": TENDU}
        notes = [{"apexS": 1, "etat": "figure", "figure": TENDU}, rate, {"apexS": 3, "etat": "figure", "figure": TENDU}, loin]
        self.assertEqual(set(serie.suites_de_genres([{"sauts": notes}]).values()), {0.0})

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

    def test_a_l_envers_l_autre_sens_et_l_arrivee_devient_le_depart(self):
        self.assertEqual(serie.a_l_envers(figure(4, "back", 2)), figure(4, "front", 2))
        # Une demi-vrille retourne le corps : un barani lu à l'envers est encore un salto avant.
        self.assertEqual(serie.a_l_envers(figure(4, "front", 1)), figure(4, "front", 1))
        self.assertEqual(serie.a_l_envers(TENDU), TENDU)
        self.assertEqual(serie.a_l_envers(simple("demi-vrille-dos"))["simple"], "dos-demi-vrille-debout")
        connues = [figure(q, s, d) for q in (3, 4, 5, 8) for s in ("front", "back") for d in (0, 1, 2)] + [simple(n) for n in serie.SIMPLES]
        for f in connues:
            self.assertEqual(serie.a_l_envers(serie.a_l_envers(f)), f)
            self.assertEqual(set(serie.passages(serie.a_l_envers(f))), {(b, a) for a, b in serie.passages(f)})

    def test_un_saut_a_l_envers_apprend_la_figure_inverse(self):
        # Les notes n'ont que des saltos arrière, et un seul avant : les mêmes sauts lus à l'envers montrent l'avant.
        arriere, avant = figure(4, "back"), figure(4, "front")
        tourne = lambda sens: saut(1, sens, 60)  # noqa: E731
        demande = {"videos": [{"videoId": "v", "poses": "x"}], "apprentissage": []}
        mesures, envers = {"v": [tourne(1)]}, {}
        for i in range(20):
            sens, f = (1, avant) if i == 0 else (-1, arriere)
            mesures[f"v{i}"] = [tourne(sens)]
            # Lue à l'envers, la vidéo de 5 s a son saut à 4 s ; `endroitS` dit où il est dans la vidéo.
            envers[f"v{i}"] = serie.retournes([{**tourne(-sens), "apexS": 4, "endroitS": 1}])
            demande["apprentissage"].append({"videoId": f"v{i}", "poses": "x", "sauts": [{"apexS": 1, "etat": "figure", "figure": f}]})
        valeur = lambda e: serie.repondre(demande, mesures, None, e)["videos"]["v"]["sauts"][0]["propositions"][0]["direction"]  # noqa: E731
        self.assertEqual(valeur(envers), "front")
        # Une figure que personne n'a notée ne s'apprend pas ainsi.
        demande["apprentissage"] = demande["apprentissage"][1:] * 2
        self.assertEqual(valeur(envers), "back")

    def test_des_contacts_en_plus_ne_changent_pas_la_frequence(self):
        x, y = [[0.0], [1.0]] * 6, ["debout", "assis"] * 6
        sans, avec = serie.Contacts(x, y), serie.Contacts(x, y, [([2.0], "dos", 0.5)] * 6)
        self.assertEqual(sans.part, avec.part)
        v = avec.valeurs([2.0])
        self.assertEqual(max(v, key=v.get), "dos")

    def test_poses_sans_postures_et_serie_vide(self):
        self.assertEqual(serie.posture(saut(1), "landing"), [0.0] * 51)
        self.assertEqual(serie.posture({**saut(1), "postures": {"landing": None, "takeoff": None}}, "landing"), [0.0] * 51)
        self.assertEqual({len(x) for paire in serie.contacts([touche(1), saut(9)]) for x in paire}, {102})
        self.assertEqual(serie.decoder([], [], SANS_POSTURE), [])


if __name__ == "__main__":
    unittest.main()
