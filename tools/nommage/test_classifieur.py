import copy
import json
import math
import unittest

import classifieur as c
import nommer
import numpy as np
import serie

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

    def test_l_enchainement_tranche_ce_que_les_traits_ne_voient_pas(self):
        vrille = {**TENDU, "demi": 2}
        figures = [TENDU] * 6 + [vrille] * 6
        vols, x = [vol()] * 6 + [vol(demi=2)] * 6, [0.0] * (c.VRILLE + 1)
        modele = c.Classifieur([x] * 12, figures, vols)
        meilleure = lambda v: max(modele.valeurs(x, [], v).values(), key=lambda fv: fv[1])[0]  # noqa: E731
        self.assertEqual([meilleure(vol(demi=2)), meilleure(vol())], [vrille, TENDU])

    def test_la_vrille_se_lit_sur_le_tour_du_corps(self):
        # Rien d'autre ne change d'un saut à l'autre, et seules les demi-vrilles lisent ces mesures.
        lu = lambda tours: c.traits({**saut(1), "vrille": [tours] * c.VRILLE}, None, None)  # noqa: E731
        vrille = {**TENDU, "demi": 1}
        modele = c.Classifieur([lu(0.0)] * 8 + [lu(1.0)] * 8, [TENDU] * 8 + [vrille] * 8)
        meilleure = lambda x: max(modele.valeurs(x, []).values(), key=lambda fv: fv[1])[0]  # noqa: E731
        self.assertEqual([meilleure(lu(0.0)), meilleure(lu(1.0))], [TENDU, vrille])
        x = np.array([lu(1.0)])
        self.assertEqual([c.lus_pour(q, x).shape[1] - x.shape[1] for q in ("demi", "sens", "nature")], [0, -c.VRILLE, -c.VRILLE])
        # Des poses mesurées sans elles restent lisibles.
        self.assertEqual(len(c.traits(saut(1), None, None)), x.shape[1])

    def test_deux_groupes_de_sauts_qu_une_droite_ne_separe_pas(self):
        # Un « ou exclusif » : aucun trait seul, ni leur somme, ne dit la figure ; les sauts notés les plus proches la disent.
        point = lambda a, b: [a, b] + [0.0] * (c.VRILLE + 1)  # noqa: E731
        coins = [(1.0, 1.0, TENDU), (-1.0, -1.0, TENDU), (1.0, -1.0, ARRIERE), (-1.0, 1.0, ARRIERE)]
        modele = c.Classifieur([point(a, b) for a, b, _ in coins] * 6, [f for *_, f in coins] * 6)
        for a, b, f in coins:
            v = {k: valeur for k, (_, valeur) in modele.valeurs(point(0.8 * a, 0.9 * b), []).items()}
            autre = ARRIERE if f is TENDU else TENDU
            self.assertGreater(v[c.cle(f)] - v[c.cle(autre)], 1)

    def test_les_chances_des_figures_du_catalogue_font_un(self):
        _, mesures = situation()
        x = [t for i in range(10) for t in c.traits_video(mesures[f"v{i}"])]
        modele = c.Classifieur(x, [TENDU, ARRIERE, ASSIS] * 10)
        sans_frequence = [math.exp(v - c.FREQUENCE * math.log(10.5)) for _, v in modele.valeurs(x[1], []).values()]
        self.assertAlmostEqual(sum(sans_frequence), 1, places=5)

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
