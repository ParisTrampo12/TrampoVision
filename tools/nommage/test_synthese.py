import json
import math
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

import classifieur as c
import livraison
import nommer
import numpy as np
import paquet
import serie
import synthese as s
from test_classifieur import saut

DEVANT = np.array([1.0, 0.0, 0.0])
FIGURE = s.CATALOGUE[0]


def corps_droit(incline: float = 0, vrille: float = 0) -> np.ndarray:
    return s.images(DEVANT, [(incline, vrille, 0, 0, 0, 0, 0, 1)])[0]


def point(points: np.ndarray, nom: str) -> np.ndarray:
    return points[s.POINTS[nom]]


def tours(points: np.ndarray) -> float:
    """Ce dont le tronc tourne d'une image à la suivante, en tours, dans le plan de l'image (x, y vers le bas)."""
    tronc = points[:, s.POINTS["epaule_g"]] + points[:, s.POINTS["epaule_d"]] - points[:, s.POINTS["hanche_g"]] - points[:, s.POINTS["hanche_d"]]
    angles = np.unwrap(np.arctan2(tronc[:, 0], -tronc[:, 1]))
    return (angles[-1] - angles[0]) / (2 * math.pi)


class TestCorps(unittest.TestCase):
    def test_penche_vers_l_avant_la_tete_va_ou_il_regarde(self):
        debout, penche = corps_droit(), corps_droit(incline=math.pi / 2)
        self.assertGreater(point(debout, "nez")[2], 1.3)
        self.assertGreater(point(penche, "nez")[0], 0.5)
        self.assertAlmostEqual(point(penche, "epaule_g")[2], point(penche, "hanche_g")[2], places=1)

    def test_une_demi_vrille_echange_les_epaules(self):
        avant, apres = corps_droit(), corps_droit(vrille=math.pi)
        np.testing.assert_allclose(point(avant, "epaule_g")[:2], point(apres, "epaule_d")[:2], atol=0.1)

    def test_groupe_les_genoux_viennent_vers_les_epaules(self):
        ecart = lambda f: np.linalg.norm(np.subtract(*(s.corps(*(np.radians([v]) for v in s.FORMES[f]), np.array([np.nan]), np.zeros(1))[p] for p in ("genou_g", "epaule_g"))))  # noqa: E731
        self.assertLess(ecart("tuck"), 0.7 * ecart("straight"))

    def test_a_l_ecart_les_jambes_s_ouvrent_sans_s_allonger(self):
        hanches, genoux = (np.radians([v]) for v in s.FORMES["ecart"])
        serre, ouvert = (s.corps(hanches, genoux, np.array([np.nan]), np.array([e])) for e in (0.0, 0.9))
        pieds = lambda p: np.linalg.norm(p["cheville_g"] - p["cheville_d"])  # noqa: E731
        self.assertAlmostEqual(pieds(serre), 0.14, places=6)
        self.assertGreater(pieds(ouvert), 1.0)
        for p in (serre, ouvert):
            self.assertAlmostEqual(np.linalg.norm(p["genou_g"] - p["hanche_g"]), s.CUISSE, places=6)
            self.assertAlmostEqual(np.linalg.norm(p["cheville_g"] - p["genou_g"]), s.JAMBE, places=6)


class TestSeries(unittest.TestCase):
    def test_la_position_de_chaque_figure_est_prise(self):
        # Vu de côté, à mi-vol : un salto groupé se ferme, un saut droit reste ouvert, seul l'écart sépare les pieds.
        def mi_vol(f: dict, depart: str, arrivee: str) -> dict[str, np.ndarray]:
            vues = []
            with mock.patch.object(s, "images", side_effect=lambda regard, poses: vues.append(np.array(poses, float)) or np.zeros((len(poses), 33, 3))):
                s.serie([(f, depart, arrivee)], np.random.default_rng(3))
            return vues[0][len(vues[0]) * 3 // 10]

        groupe, droit = (mi_vol(f, "debout", "debout") for f in (s._f(4, "back", 0, "tuck"), s.DROIT))
        ecart = mi_vol(s.SIMPLES[-1], "debout", "debout")
        self.assertGreater(groupe[2], math.radians(60))
        self.assertLess(droit[2], math.radians(40))
        self.assertGreater(ecart[5], 0.3)
        self.assertEqual((groupe[5], droit[5]), (0, 0))

    def test_une_figure_simple_finit_ou_elle_arrive(self):
        for f in s.SIMPLES:
            ((depart, arrivee),) = serie.passages(f)
            points, _, _ = s.serie([(f, depart, arrivee)], np.random.default_rng(4))
            self.assertTrue(np.isfinite(points).all(), f["simple"])

    def test_le_salto_tourne_dans_son_sens_jusqu_au_contact_suivant(self):
        # Vu de côté (regard et plongée fixés) : un tour, moins l'élan déjà pris quand le premier vol commence.
        for sens, attendu in (("front", 1), ("back", -1)):
            rng = mock.Mock(wraps=np.random.default_rng(3))
            rng.random.return_value, rng.choice.side_effect = 1.0, lambda v: v[1] if len(v) == 4 else v[0]
            rng.normal.side_effect = lambda m, e, *_: m
            points, _, _ = s.serie([(s._f(4, sens, 0, "tuck"), "debout", "debout"), (s.DROIT, "debout", "debout")], rng)
            self.assertAlmostEqual(tours(points), attendu, delta=0.1)

    def test_toutes_les_figures_et_toujours_les_memes(self):
        plan = s.enchainements(serie.passages, np.random.default_rng(s.GRAINE), s.FIGURES)
        faites = Counter(c.cle(f) for vols in plan for (f, _, _), apprend in vols if apprend)
        self.assertEqual(len(faites), len(s.FIGURES))
        self.assertEqual(set(faites.values()), {s.EXEMPLES})
        # Chacun part d'où le précédent est arrivé, et la série commence et finit debout.
        for vols in plan:
            self.assertTrue(all(a[0][2] == b[0][1] for a, b in zip(vols, vols[1:])))
            self.assertEqual((vols[0][0][1], vols[-1][0][2]), ("debout", "debout"))
        with mock.patch.object(s, "CATALOGUE", s.CATALOGUE[:2]), mock.patch.object(s, "SIMPLES", s.SIMPLES[-1:]), mock.patch.object(s, "EXEMPLES", 2):
            self.assertEqual(json.dumps([*s.fabriquer(serie.passages)]), json.dumps([*s.fabriquer(serie.passages)]))

    def test_une_image_sur_trois_est_lue(self):
        points = np.cumsum(np.ones((31, 33, 2)), axis=0)
        rng = mock.Mock(wraps=np.random.default_rng(0))
        rng.normal.side_effect = lambda m, e, taille: np.zeros(taille)
        rng.random.side_effect = lambda taille: np.where(np.arange(taille) == 5, 0.05, 1.0)  # au rang 5 : gauche et droite échangées, rien de perdu
        lues = s.lire(points, 100, rng)
        self.assertTrue(all(p is not None for p in lues))
        self.assertAlmostEqual(lues[4][11, 0], points[4, 11, 0])
        self.assertEqual(lues[0][1].tolist(), [0, 0, 0])


class TestApprendre(unittest.TestCase):
    def test_une_figure_jamais_notee_se_reconnait(self):
        figures = [s._f(0, None, 0, "straight"), s._f(4, "back", 0, "tuck"), s._f(4, "front", 0, "tuck")]
        lu = lambda k: [float(k == i) * 2 for i in range(3)] + [0.0] * c.VRILLE  # noqa: E731
        sans = c.Classifieur([lu(0)] * 8 + [lu(1)] * 8, figures[:1] * 8 + figures[1:2] * 8)
        avec = c.Classifieur([lu(0)] * 8 + [lu(1)] * 8, figures[:1] * 8 + figures[1:2] * 8, [(lu(2), figures[2], 0.3)] * 12)
        self.assertNotIn(c.cle(figures[2]), sans.valeurs(lu(2), []))
        meilleure = lambda k: max(avec.valeurs(lu(k), []).values(), key=lambda fv: fv[1])[0]  # noqa: E731
        self.assertEqual([meilleure(k) for k in range(3)], figures)
        self.assertEqual(sum(avec.vues.values()), 16)

    def test_mesures_une_seule_fois(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(paquet, "CACHE", Path(d)), mock.patch.object(paquet, "empreinte", lambda: "abc"):
            fabrique = mock.patch.object(s, "fabriquer", return_value=[({"raw": []}, [{"apexS": 1.0, "etat": "figure", "figure": FIGURE}])])
            mesure = mock.patch.object(nommer, "lire_sauts", side_effect=lambda videos, _: {v["videoId"]: [saut(1.1)] for v in videos})
            # Ceux livrés viennent d'un autre code : ils ne servent pas.
            with fabrique as f, mesure, mock.patch.object(livraison, "lire", return_value=None):
                premier, second = nommer.sauts_de_synthese(), nommer.sauts_de_synthese()
            self.assertEqual(f.call_count, 1)
            self.assertEqual(json.dumps(premier), json.dumps(second))
            self.assertEqual(second, [[c.traits(saut(1.1), None, None), FIGURE]])


if __name__ == "__main__":
    unittest.main()
