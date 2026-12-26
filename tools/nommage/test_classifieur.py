import copy
import json
import unittest

import classifieur as c
import nommer

TENDU = {"quarts": 0, "sens": None, "demi": 0, "position": "straight", "simple": None}
ARRIERE = {"quarts": 4, "sens": "back", "demi": 0, "position": "tuck", "simple": None}
ASSIS = {"quarts": None, "sens": None, "demi": None, "position": None, "simple": "assis"}
REGLES_TENDU = {"somersaults": 0, "direction": None, "halfTwists": 0, "position": "straight"}


def vol(saltos: float = 0, sens: str | None = None, demi: int = 0, sur: float = 0.9) -> dict:
    """Un vol de l'enchaînement entier (UltraSkill), pour ce qu'en lit le classifieur."""
    return {"movement": {"somersaults": saltos, "direction": sens, "twists": demi / 2, "position": "straight"}, "parts": {"twists": sur}}


def saut(apex: float, tours: float = 0.0, hanche: float = 175.0, reception: float = 0.0, regles: dict | None = None, suite: bool = True) -> dict:
    """Un saut tel que scripts/nommage-traits.ts le rend."""
    stat = lambda v: {"atPeak": v, "min": v, "max": v, "mean": v}
    return {
        "apexS": apex,
        "regles": REGLES_TENDU if regles is None else regles,
        "ensemble": [REGLES_TENDU if regles is None else regles],
        "vol": None,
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
        mesures["v10"][2].update(regles={}, ensemble=[])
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
        noms = c.Classifieur(x, figures).nommer([0.0], [double])
        self.assertIn(c.proposition(c.figure_des_regles(double)), noms)

    def test_l_enchainement_tranche_ce_que_les_traits_ne_voient_pas(self):
        vrille = {**TENDU, "demi": 2}
        figures = [TENDU] * 6 + [vrille] * 6
        vols = [vol()] * 6 + [vol(demi=2)] * 6
        modele = c.Classifieur([[0.0]] * 12, figures, vols)
        self.assertEqual(modele.nommer([0.0], [], vol(demi=2))[0], c.proposition(vrille))
        self.assertEqual(modele.nommer([0.0], [], vol())[0], c.proposition(TENDU))

    def test_la_position_d_un_salto_a_son_modele(self):
        carpe, tendu = {**ARRIERE, "position": "pike"}, {**ARRIERE, "position": "straight"}
        figures = [TENDU] * 20 + [ARRIERE] * 4 + [carpe] * 4 + [tendu] * 4
        x = [[0.0]] * 20 + [[1.0]] * 12
        propres = lambda quarts, forme: {"quarts": [quarts], "sens": [1.0], c.SALTO: forme}  # noqa: E731
        formes = [[0.0, 0.0]] * 20 + [[0.5, 0.8]] * 4 + [[0.8, 2.9]] * 4 + [[2.9, 2.9]] * 4
        modele = c.Classifieur(x, figures, None, [propres(4.0 * t[0], f) for t, f in zip(x, formes)])
        for f, forme in ((ARRIERE, [0.5, 0.8]), (carpe, [0.8, 2.9]), (tendu, [2.9, 2.9])):
            self.assertEqual(modele.nommer([1.0], [], None, propres(4.0, forme))[0], c.proposition(f))
        self.assertEqual(modele.nommer([0.0], [], None, propres(0.0, [0.5, 0.8]))[0], c.proposition(TENDU))

    def test_un_tour_mesure_l_emporte_sur_les_autres_traits(self):
        # Peu de saltos notés, et cent traits qui ressemblent à un saut simple : seul le tour, lu à part, dit le salto.
        demande, mesures = situation()
        mesures["v10"][1] = saut(2.5, -0.9, 175)
        nom = c.repondre(demande, mesures)["videos"]["v10"]["sauts"][1]["propositions"][0]
        self.assertEqual((nom["somersaults"], nom["direction"]), (1, "back"))

    def test_mesures_propres_toujours_completes(self):
        coupe = saut(1, suite=False)
        coupe["traits"]["timing"]["flightTimeS"] = None
        entier = {**saut(1, 1), "vol": {**vol(1, "back", 1), "hip": 90, "knee": 120}}
        tailles = [{nom: len(x) for nom, x in c.mesures_propres(s).items()} for s in (coupe, {**coupe, "regles": {}}, entier)]
        self.assertEqual(tailles[0], tailles[1])
        self.assertEqual(tailles[0], tailles[2])

    def test_tour_d_un_bout_a_l_autre(self):
        s = saut(1)
        j = s["suite"]["columns"].index("orient_turns")
        s["suite"]["data"] = [[None if i in (0, 31) else 0.0] * len(c.SUITE) for i in range(32)]
        for i in range(1, 31):
            s["suite"]["data"][i][j] = i / 30
        self.assertAlmostEqual(c.tour_mesure(s), 29 / 30)
        self.assertEqual(c.tour_mesure(saut(1, suite=False)), 0)

    def test_trop_peu_de_saltos_pas_de_modele_a_part(self):
        modele = c.Classifieur([[0.0]] * 24, [TENDU] * 20 + [ARRIERE] * 4, None, [{nom: [0.0] for nom in c.PROPRES}] * 24)
        self.assertNotIn(c.SALTO, modele.modeles)

    def test_forme_d_un_salto_sans_pose_en_l_air(self):
        sans = {**vol(1, "back"), "hip": None, "knee": None}
        self.assertEqual(c.forme_salto({**saut(1, hanche=60), "vol": sans})[0], 1.0)
        self.assertEqual(len(c.forme_salto(saut(1))), len(c.forme_salto({**saut(1), "vol": {**sans, "hip": 90, "knee": 120}})))

    def test_un_avis_souvent_faux_ne_pese_pas(self):
        vrille = {**TENDU, "demi": 2}
        avis = c.Avis([vol(demi=2)] * 6 + [vol()] * 6, [TENDU, TENDU, TENDU, vrille, vrille, vrille] * 2)
        self.assertAlmostEqual(avis.poids(vol(demi=2), vrille), avis.poids(vol(demi=2), TENDU))

    def test_un_avis_jamais_vu_ou_absent_ne_dit_rien(self):
        avis = c.Avis([vol()] * 4, [TENDU] * 4)
        self.assertEqual(avis.poids(vol(demi=3), TENDU), 0)
        self.assertEqual(avis.poids(None, TENDU), 0)
        self.assertEqual(avis.poids(vol(demi=2), ASSIS), 0)

    def test_saut_coupe_sans_suite(self):
        coupe = saut(1, suite=False)
        coupe["traits"]["timing"]["flightTimeS"] = None
        self.assertEqual(len(c.traits(coupe, None, None)), len(c.traits(saut(1), saut(0), saut(2))))

    def test_paires_un_pour_un(self):
        self.assertEqual(sorted(c.paires([1.0, 1.2, 9.0], [1.15, 5.0])), [(1, 0)])

    def test_chaque_video_dans_une_seule_part(self):
        videos = [{"videoId": f"v{i}", "poses": "absent"} for i in range(7)]
        lots = nommer.parts(videos, 3)
        self.assertEqual(sorted(v["videoId"] for lot in lots for v in lot), [v["videoId"] for v in videos])
        self.assertEqual(sorted(map(len, lots)), [2, 2, 3])
        self.assertEqual(len(nommer.parts(videos[:2], 6)), 2)


if __name__ == "__main__":
    unittest.main()
