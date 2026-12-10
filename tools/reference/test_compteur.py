"""Tests du compteur de figures, sur des listes de vols synthétiques : python -m unittest discover."""

import unittest

from compteur import compter_figures


def vols(durees: list[float], tours: list[float | None]) -> list[dict]:
    """Des vols à la suite, séparés de 0,3 s de contact avec la toile."""
    sortie, t = [], 0.0
    for d, r in zip(durees, tours):
        sortie.append({"debut_s": t, "fin_s": t + d, "duree_s": d, "tours": r})
        t += d + 0.3
    return sortie


# 4 sauts d'élan qui montent, 10 figures, 2 rebonds d'arrêt.
ELAN = [0.8, 1.0, 1.2, 1.6]
FIGURES = [1.7, 1.6, 1.5, 1.6, 1.5, 1.4, 1.5, 1.4, 1.5, 1.4]
ARRET = [0.4, 0.2]
COMPLET = vols(ELAN + FIGURES + ARRET, [0, 0, 0, 0] + [1.5, 2, 1, 3, 1.5, 2, 1, 2.5, 1, 3] + [0, 0])


class CompterFigures(unittest.TestCase):
    def test_enchainement_complet_regle_rotation(self):
        r = compter_figures(COMPLET, "rotation")
        self.assertEqual(r["figures"], 10)
        self.assertAlmostEqual(r["temps_vol"], sum(FIGURES), places=2)

    def test_enchainement_complet_regle_hauteur(self):
        # Le dernier élan (1,6 s) atteint déjà 80 % du plus long vol : la règle « hauteur » le prend pour une figure.
        r = compter_figures(COMPLET, "hauteur")
        self.assertEqual(r["figures"], 11)

    def test_routine_interrompue(self):
        r = compter_figures(vols(ELAN + FIGURES[:2] + [0.5], [0, 0, 0, 0, 1.5, 2, 0]), "rotation")
        self.assertEqual(r["figures"], 2)
        self.assertAlmostEqual(r["temps_vol"], 3.3, places=2)

    def test_tours_inconnus_comptent_apres_la_premiere_figure(self):
        r = compter_figures(vols([1.0, 1.6, 1.5, 1.5], [0, 1.0, None, 2.0]), "rotation")
        self.assertEqual(r["figures"], 3)

    def test_aucune_rotation(self):
        self.assertEqual(compter_figures(vols([1.0, 1.2], [0, 0.2]), "rotation")["figures"], 0)

    def test_aucun_vol(self):
        self.assertEqual(compter_figures([], "hauteur"), {"figures": 0, "temps_vol": 0.0, "premiere": None})

    def test_ordre_des_vols_indifferent(self):
        self.assertEqual(compter_figures(list(reversed(COMPLET)), "rotation")["figures"], 10)


if __name__ == "__main__":
    unittest.main()
