import copy
import json
import unittest
from unittest import mock

import classifieur as c
import nommer
import numpy as np
import serie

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
        "ensemble": [REGLES_TENDU if regles is None else regles],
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


def tourne(tronc: tuple | None, regards: tuple = (2, 2)) -> dict:
    return {**saut(1), "traits": {**saut(1)["traits"], "facing": {"sign": 0}}, "tour": {"regards": list(regards), "tronc": tronc and list(tronc)}}


class TestTourDuSaut(unittest.TestCase):
    def test_le_sens_du_salto_suit_le_regard_au_depart(self):
        avant = lambda *a: c.rotation(tourne(*a))[1]  # noqa: E731
        # Le même tour dans l'image : avant pour qui regarde à droite, arrière pour qui regarde à gauche.
        self.assertGreater(avant((0, 0.9)), 0)
        self.assertLess(avant((0, 0.9), (-2, -2)), 0)
        # Un barani : le corps regarde de l'autre côté à l'arrivée, le salto reste avant.
        self.assertEqual(avant((0, 0.9), (2, -2)), avant((0, 0.9), (2, 2)))

    def test_sans_mesure_rien_et_le_regard_du_saut_entier(self):
        for s in (saut(1), tourne(None)):
            self.assertEqual(set(c.rotation(s)), {0.0})
        self.assertEqual((c.cote(saut(1)), c.cote(tourne(None, (0.1, -1)))), (1, 0))
        self.assertEqual(c.cote(tourne(None, (0.1, -1)), c.RECEPTION), -1)

    def test_toujours_autant_de_traits(self):
        self.assertEqual({len(c.traits(s, None, s)) for s in (saut(1), tourne(None), tourne((0, 1)))}, {len(c.traits(saut(1), None, None))})
        self.assertEqual(len(c.traits(tourne((0, 1), (1, -1)), None, None)[-c.VRILLE :]), c.VRILLE)
        self.assertEqual(c.traits(tourne((0, 1), (1, -1)), None, None)[-c.VRILLE :][:3], [-1, 1, 0])


class TestClassifieur(unittest.TestCase):
    def test_apprend_ce_que_les_regles_manquent(self):
        demande, mesures = situation()
        sauts = serie.repondre(demande, mesures)["videos"]["v10"]["sauts"]
        self.assertEqual([s["apexS"] for s in sauts], [1, 2.5, 4])
        self.assertEqual([s["propositions"][0] for s in sauts], [c.proposition(f) for f in (TENDU, ARRIERE, ASSIS)])
        self.assertTrue(all(len(s["propositions"]) == 3 for s in sauts))

    def test_meme_demande_meme_reponse(self):
        demande, mesures = situation()
        avant = copy.deepcopy(demande)
        self.assertEqual(json.dumps(serie.repondre(demande, mesures)), json.dumps(serie.repondre(demande, mesures)))
        self.assertEqual(demande, avant)

    def test_sans_assez_de_notes_les_regles(self):
        demande, mesures = situation()
        demande["apprentissage"] = demande["apprentissage"][:2]
        mesures["v10"][2].update(regles={}, ensemble=[])
        propositions = [s["propositions"] for s in serie.repondre(demande, mesures)["videos"]["v10"]["sauts"]]
        self.assertEqual(propositions, [[REGLES_TENDU], [REGLES_TENDU], []])

    def test_seules_les_figures_notees_apprennent(self):
        demande, mesures = situation()
        for v in demande["apprentissage"]:
            v["sauts"] = [{"apexS": n["apexS"], "etat": "neutre" if i % 2 else "rate"} for i, n in enumerate(v["sauts"])]
        self.assertEqual(serie.repondre(demande, mesures)["videos"]["v10"]["sauts"][0]["propositions"], [REGLES_TENDU])

    def test_video_non_lue_absente(self):
        demande, mesures = situation()
        del mesures["v10"], mesures["v3"]
        self.assertEqual(serie.repondre(demande, mesures), {"videos": {}})

    def test_figure_des_regles_hors_catalogue_reste_possible(self):
        demande, mesures = situation()
        double = {"somersaults": 2, "direction": "back", "halfTwists": 0, "position": "pike"}
        x, figures = [[0.0] * (c.VRILLE + 1)] * 4, [TENDU, TENDU, ARRIERE, ARRIERE]
        self.assertIn((8, "back", 0, "pike"), c.Classifieur(x, figures).valeurs(x[0], [double]))

    def test_plusieurs_sauts_lus_ensemble_valent_comme_un_par_un(self):
        r = np.random.default_rng(0)
        x = r.normal(size=(24, c.VRILLE + 8)).tolist()
        modele = c.Classifieur(x, [TENDU, ARRIERE, {**TENDU, "demi": 2}] * 8)
        ensemble = modele.valeurs_de(x[:3], [[REGLES_TENDU]] * 3)
        for a, b in zip(x, ensemble, strict=False):
            seul = modele.valeurs(a, [REGLES_TENDU])
            self.assertEqual(list(seul), list(b))
            np.testing.assert_allclose([n for _, n in seul.values()], [n for _, n in b.values()])
        self.assertEqual(modele.valeurs_de([], []), [])

    def test_l_apprentissage_va_au_bout(self):
        # Des traits d'ordres de grandeur très différents : vingt fois plus de tours n'y changent presque plus rien.
        r = np.random.default_rng(1)
        x = r.normal(size=(200, c.VRILLE + 60)) * np.geomspace(0.3, 30, c.VRILLE + 60)
        figures = [(TENDU, ARRIERE, {**TENDU, "demi": 2})[k] for k in r.integers(0, 3, 200)]

        def chances() -> np.ndarray:
            modele = c.Classifieur(x.tolist(), figures)
            return c.softmax(sum((z @ modele.poids[v]) @ modele.parts[v][1] for v, z in modele.lire(x).items()))

        court = chances()
        with mock.patch.object(c, "TOURS", 20 * c.TOURS):
            self.assertLess(np.abs(chances() - court).max(), 0.005)

    def test_la_vrille_se_lit_sur_le_tour_du_corps(self):
        # Rien d'autre ne change d'un saut à l'autre, et seules les demi-vrilles lisent ces mesures.
        lu = lambda tours: c.traits({**saut(1), "vrille": [tours] * c.TOUR_DU_CORPS}, None, None)  # noqa: E731
        vrille = {**TENDU, "demi": 1}
        modele = c.Classifieur([lu(0.0)] * 8 + [lu(1.0)] * 8, [TENDU] * 8 + [vrille] * 8)
        meilleure = lambda x: max(modele.valeurs(x, []).values(), key=lambda fv: fv[1])[0]  # noqa: E731
        self.assertEqual([meilleure(lu(0.0)), meilleure(lu(1.0))], [TENDU, vrille])
        x = np.array([lu(1.0)])
        self.assertEqual([c.lus_pour(q, x).shape[1] - x.shape[1] for q in ("demi", "sens", "nature")], [0, -c.VRILLE, -c.VRILLE])
        # Des poses mesurées sans elles restent lisibles.
        self.assertEqual(len(c.traits(saut(1), None, None)), x.shape[1])

    def test_saut_coupe_sans_suite(self):
        coupe = saut(1, suite=False)
        coupe["traits"]["timing"]["flightTimeS"] = None
        self.assertEqual(len(c.traits(coupe, None, None)), len(c.traits(saut(1), saut(0), saut(2))))

    def test_paires_un_pour_un(self):
        self.assertEqual(sorted(c.paires([1.0, 1.2, 9.0], [1.15, 5.0])), [(1, 0)])

    def test_sans_assez_de_notes_l_enchainement_entier_est_relu(self):
        # Les mesures rangées par la chaîne native ne l'ont pas : elles ne servent qu'au classifieur.
        demandees = []
        with mock.patch.multiple(nommer, deja_lus=lambda *_: [], lire_sauts=lambda videos, _: demandees.extend(videos) or {}):
            demande = {"videos": [{"videoId": "v", "poses": "x"}]}
            self.assertEqual(nommer.mesurer(demande, "m"), {"v": []})
            self.assertEqual(demandees, [])
            nommer.mesurer(demande, "m", entier=True)
        self.assertEqual(demandees, [{"videoId": "v", "poses": "x", "sansEnchainement": False}])

    def test_chaque_video_dans_une_seule_part(self):
        videos = [{"videoId": f"v{i}", "poses": "absent"} for i in range(7)]
        lots = nommer.parts(videos, 3)
        self.assertEqual(sorted(v["videoId"] for lot in lots for v in lot), [v["videoId"] for v in videos])
        self.assertEqual(sorted(map(len, lots)), [2, 2, 3])
        self.assertEqual(len(nommer.parts(videos[:2], 6)), 2)


if __name__ == "__main__":
    unittest.main()
