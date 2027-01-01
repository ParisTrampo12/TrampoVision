import copy
import unittest

import classifieur as c
import serie
from rebonds import LUS, Rebonds
from test_classifieur import saut, situation

NOM = {"somersaults": 0, "direction": None, "halfTwists": 0, "position": "straight", "figure_simple": None}


def petit(apex: float) -> dict:
    """Un rebond : il ne monte presque pas, son vol n'est pas entier et sa position ne se lit pas."""
    s = saut(apex)
    s["traits"]["timing"] = {"flightTimeS": 0.4}
    s["traits"]["trajectory"] = {"riseBodyLengths": 0.1, "horizontalDisplacementBodyLengths": None}
    s["traits"]["complete"] = False
    s["traits"]["position"] = {"timeShare": {"straight": 0, "tuck": 0, "pike": 0, "unknown": 1}}
    s["traits"]["rotation"]["confidence"] = 0.2
    return s


def appris(videos: int = 60) -> Rebonds:
    r = Rebonds()
    for _ in range(videos):
        sauts = [saut(1), petit(3)]
        r.noter(c.traits_video(sauts), [1, 3], [{"apexS": 1, "etat": "figure"}])
    r.apprendre()
    return r


class TestRebonds(unittest.TestCase):
    def test_un_rebond_sans_note_s_ecarte(self):
        lus = c.traits_video([saut(1), petit(3)])
        self.assertEqual(appris().garder(lus, [[NOM], [NOM]]), [True, False])

    def test_un_salto_ou_une_vrille_restent(self):
        lus = c.traits_video([petit(3)])
        noms = [{"somersaults": 1}, {"halfTwists": 1}, {"figure_simple": "assis-demi-vrille-debout", "position": None}]
        for n in noms:
            self.assertEqual(appris().garder(lus, [[{**NOM, **n}]]), [True])
        self.assertEqual(appris().garder(lus, [[{**NOM, "figure_simple": "assis", "position": None}]]), [False])
        self.assertEqual(appris().garder(lus, [[]]), [False])

    def test_trop_peu_d_exemples_tout_reste(self):
        lus = c.traits_video([petit(3)])
        self.assertEqual(appris(5).garder(lus, [[NOM]]), [True])
        self.assertEqual(appris().garder([], []), [])

    def test_un_avis_partage_n_apprend_rien(self):
        r = Rebonds()
        r.noter(c.traits_video([saut(1), saut(2), saut(3)]), [1, 2, 3], [{"apexS": 1, "etat": "neutre"}, {"apexS": 2, "etat": "rate"}])
        self.assertEqual(r.figure, [False, False])

    def test_la_part_de_rebonds_ne_change_pas_la_reponse(self):
        # Deux fois plus de rebonds dans les vidéos d'apprentissage : un vrai saut reste un vrai saut.
        r = Rebonds()
        for _ in range(60):
            r.noter(c.traits_video([saut(1), petit(3), petit(5), petit(7), petit(9)]), [1, 3, 5, 7, 9], [{"apexS": 1, "etat": "figure"}])
        r.apprendre()
        self.assertEqual(r.garder(c.traits_video([saut(1), petit(3)]), [[NOM], [NOM]]), [True, False])

    def test_les_mesures_lues(self):
        # Le rang des traits est écrit en dur : changer un trait lu doit changer la bonne colonne, et le saut d'avant n'y est jamais.
        base = c.traits(saut(1), None, None)
        tours, autre = saut(1), saut(1)
        tours["traits"]["rotation"]["confidence"] = 0.1
        autre["traits"]["shape"]["hipAngle"]["mean"] = 10.0
        change = lambda x: [k for k, (a, b) in enumerate(zip(base, x, strict=True)) if a != b]  # noqa: E731
        self.assertEqual(change(c.traits(tours, None, None)), [LUS[18]])
        self.assertFalse(set(change(c.traits(autre, None, None))) & set(LUS))
        self.assertFalse(set(change(c.traits(saut(1), saut(0), saut(2)))) & set(LUS))

    def test_dans_la_serie(self):
        demande, mesures = situation()
        for v in mesures:
            mesures[v] = [*mesures[v], *(petit(t) for t in range(6, 16))]
        avant = copy.deepcopy(mesures)
        self.assertEqual([s["apexS"] for s in serie.repondre(demande, mesures)["videos"]["v10"]["sauts"]], [1, 2.5, 4])
        self.assertEqual(mesures, avant)


if __name__ == "__main__":
    unittest.main()
