import copy
import json
import unittest

import classifieur as c

TENDU = {"quarts": 0, "sens": None, "demi": 0, "position": "straight", "simple": None}
ARRIERE = {"quarts": 4, "sens": "back", "demi": 0, "position": "tuck", "simple": None}
ASSIS = {"quarts": None, "sens": None, "demi": None, "position": None, "simple": "assis"}
REGLES_TENDU = {"somersaults": 0, "direction": None, "halfTwists": 0, "position": "straight"}


def saut(apex: float, tours: float = 0.0, hanche: float = 175.0, reception: float = 0.0, regles: dict | None = None, suite: bool = True) -> dict:
    """Un saut tel que scripts/nommage-traits.ts le rend."""
    stat = lambda v: {"atPeak": v, "min": v, "max": v, "mean": v}
    return {
        "apexS": apex,
        "regles": REGLES_TENDU if regles is None else regles,
        "traits": {
            "complete": True,
            "timing": {"flightTimeS": 1.2},
            "trajectory": {"riseBodyLengths": 1.0, "horizontalDisplacementBodyLengths": None},
            "orientation": {
                "takeoffDeg": 0,
                "apexDeg": 180 * tours,
                "landingDeg": reception,
                "maxDeviationDeg": 360 * abs(tours),
                "peakAngularVelocityDps": 400 * abs(tours),
                "meanAbsAngularVelocityDps": 300 * abs(tours),
            },
            "shape": {k: stat(hanche if k == "hipAngle" else 0.1) for k in c.STATS},
            "position": {"timeShare": {"straight": 1, "tuck": 0, "pike": 0, "unknown": 0}},
            "rotation": {"turns": tours, "confidence": 0.9},
            "facing": {"sign": 1},
            "quality": {"pose": 1, "trunkLengthVariation": 0.1},
        },
        "suite": {"columns": list(c.SUITE), "data": [[0.0] * len(c.SUITE)] * 32} if suite else None,
    }


def situation() -> tuple[dict, dict]:
    """Dix séries de trois sauts : tendu, salto arrière groupé que les règles prennent pour un tendu, assis."""
    mesures = {f"v{i}": [saut(1), saut(2.5, -1, 60 + i), saut(4, 0, 100, 85 - i)] for i in range(11)}
    notes = [{"apexS": t, "etat": "figure", "figure": f} for t, f in ((1.1, TENDU), (2.5, ARRIERE), (3.9, ASSIS))]
    demande = {
        "videos": [{"videoId": "v10", "poses": "x"}],
        "apprentissage": [{"videoId": f"v{i}", "poses": "x", "sauts": notes} for i in range(10)],
    }
    return demande, mesures


class TestClassifieur(unittest.TestCase):
    def test_apprend_ce_que_les_regles_manquent(self):
        demande, mesures = situation()
        sauts = c.repondre(demande, mesures)["videos"]["v10"]["sauts"]
        self.assertEqual([s["apexS"] for s in sauts], [1, 2.5, 4])
        self.assertEqual([s["propositions"][0] for s in sauts], [c.proposition(f) for f in (TENDU, ARRIERE, ASSIS)])
        self.assertTrue(all(len(s["propositions"]) == 3 for s in sauts))

    def test_meme_demande_meme_reponse(self):
        demande, mesures = situation()
        avant = copy.deepcopy(demande)
        self.assertEqual(json.dumps(c.repondre(demande, mesures)), json.dumps(c.repondre(demande, mesures)))
        self.assertEqual(demande, avant)

    def test_sans_assez_de_notes_les_regles(self):
        demande, mesures = situation()
        demande["apprentissage"] = demande["apprentissage"][:2]
        mesures["v10"][2]["regles"] = {}
        propositions = [s["propositions"] for s in c.repondre(demande, mesures)["videos"]["v10"]["sauts"]]
        self.assertEqual(propositions, [[REGLES_TENDU], [REGLES_TENDU], []])

    def test_seules_les_figures_notees_apprennent(self):
        demande, mesures = situation()
        for v in demande["apprentissage"]:
            v["sauts"] = [{"apexS": n["apexS"], "etat": "neutre" if i % 2 else "rate"} for i, n in enumerate(v["sauts"])]
        self.assertEqual(c.repondre(demande, mesures)["videos"]["v10"]["sauts"][0]["propositions"], [REGLES_TENDU])

    def test_video_non_lue_absente(self):
        demande, mesures = situation()
        del mesures["v10"], mesures["v3"]
        self.assertEqual(c.repondre(demande, mesures), {"videos": {}})

    def test_figure_des_regles_hors_catalogue_reste_possible(self):
        demande, mesures = situation()
        double = {"somersaults": 2, "direction": "back", "halfTwists": 0, "position": "pike"}
        x, figures = [[0.0]] * 4, [TENDU, TENDU, ARRIERE, ARRIERE]
        noms = c.Classifieur(x, figures).nommer([0.0], double)
        self.assertIn(c.proposition(c.figure_des_regles(double)), noms)

    def test_saut_coupe_sans_suite(self):
        coupe = saut(1, suite=False)
        coupe["traits"]["timing"]["flightTimeS"] = None
        self.assertEqual(len(c.traits(coupe, None, None)), len(c.traits(saut(1), saut(0), saut(2))))

    def test_paires_un_pour_un(self):
        self.assertEqual(sorted(c.paires([1.0, 1.2, 9.0], [1.15, 5.0])), [(1, 0)])


if __name__ == "__main__":
    unittest.main()
