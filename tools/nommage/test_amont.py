import unittest

import amont
import numpy as np


class TestAmont(unittest.TestCase):
    def test_places_cadence_reguliere(self):
        suivante, prises = 0, []
        for n in range(5):
            p = amont.places(n / 25, 25, suivante)
            suivante = p.stop
            prises.append(list(p))
        self.assertEqual(prises, [[0], [1], [2], [3], [4]])

    def test_places_cadence_variable(self):
        # Une image en double ne prend pas de place ; un trou est rempli par l'image qui suit.
        suivante, prises = 0, []
        for t in (0, 0.04, 0.045, 0.16):
            p = amont.places(t, 25, suivante)
            suivante = p.stop
            prises.append(list(p))
        self.assertEqual(prises, [[0], [1], [], [2, 3, 4]])

    def test_deux_images_par_passage(self):
        echelle, coins = amont.rangement(1920, 1080)
        self.assertEqual(coins, [(0, 0), (0, 320)])
        self.assertAlmostEqual(echelle, 320 / 1080)
        self.assertEqual(amont.rangement(1080, 1920)[1], [(0, 0), (320, 0)])
        # Un film 4:3 perdrait trop : une image à la fois.
        self.assertEqual(amont.rangement(1440, 1080), (640 / 1440, [(0, 0)]))

    def test_images_ou_rien_ne_change(self):
        grises = np.zeros((5, 90, 160), np.float32)
        grises[2:, 40:48, 80:88] = 1  # quelqu'un arrive dans le couloir à la troisième image, puis ne bouge plus
        grises[4, 40:48, 0:8] = 1  # quelqu'un passe à côté du couloir
        self.assertEqual(amont.a_lire(grises, (0.3, 0.7)), [True, False, True, False, False])
        self.assertEqual(amont.a_lire(grises, None), [True, False, True, False, True])
        self.assertEqual(amont.a_lire(grises[:0], None), [])

    def test_une_image_sur_deux_d_abord(self):
        bouge = np.random.default_rng(0).random((6, 90, 160)).astype(np.float32).round()
        for n in range(6):
            bouge[n, 40:48, 80:88] = n % 2  # chaque image change
        self.assertEqual(amont.ordre_de_lecture(bouge, None), [0, None, 2, None, 4, None])
        # Rien ne bouge : les images suivantes prennent les personnes de la première.
        self.assertEqual(amont.ordre_de_lecture(np.zeros((5, 90, 160), np.float32), None), [0, 0, 0, 0, 0])
        self.assertEqual(amont.ordre_de_lecture(bouge[:0], None), [])

    def test_trop_d_images_a_garder_elles_sont_lues(self):
        bouge = np.zeros((6, 90, 160), np.float32)
        bouge[1::2] = 1
        avant, amont.GARDEES_MAX = amont.GARDEES_MAX, 1
        self.addCleanup(setattr, amont, "GARDEES_MAX", avant)
        self.assertEqual(amont.ordre_de_lecture(bouge, None), [0, None, 0, 3, 0, 5])

    def test_boites_rendues_a_leur_image(self):
        echelle, coins = amont.rangement(1920, 1080)
        dets = np.array([[10, 330, 40, 400, 0.5], [100, 20, 130, 90, 0.9], [5, 5, 9, 9, 0.2], [200, 20, 230, 90, 0.95]])
        haut, bas = amont.trier_boites(dets, echelle, coins, 1920, 1080)
        self.assertEqual([round(b[0] * echelle) for b in haut], [200, 100])  # la plus sûre d'abord, les faibles écartées
        self.assertEqual([round(v * echelle) for v in bas[0]], [10, 10, 40, 80])

    def test_boites_d_un_couloir(self):
        # Le détecteur n'a vu que 600 colonnes à partir de la 400e : les boîtes sont rendues en pixels de la vidéo entière.
        dets = np.array([[10, 20, 40, 100, 0.9], [580, 20, 700, 100, 0.8]])
        self.assertEqual(amont.trier_boites(dets, 1.0, [(0, 0)], 600, 640, 400), [[[410, 20, 440, 100], [980, 20, 1000, 100]]])

    def test_couloir_la_ou_ca_bouge(self):
        grises = np.zeros((10, 90, 160), np.float32)
        for n in range(10):
            grises[n, 5 * n : 5 * n + 20, 100:110] = 1
        x0, x1 = amont.couloir(grises)
        self.assertLessEqual(x0 * 160, 100)
        self.assertGreaterEqual(x1 * 160, 110)
        self.assertAlmostEqual((x1 - x0) * 160, 51)

    def test_pas_de_couloir(self):
        self.assertIsNone(amont.couloir(np.zeros((10, 90, 160), np.float32)))  # rien ne bouge
        self.assertIsNone(amont.couloir(np.random.default_rng(0).random((10, 90, 160))))  # tout bouge
        self.assertIsNone(amont.couloir(np.random.default_rng(0).random((10, 284, 160))))  # film en hauteur

    def test_cadre_et_points(self):
        c = amont.cadre([100, 100, 200, 300])
        self.assertEqual(c, (150, 200, 187.5, 250))
        sx, sy = np.zeros((26, 384)), np.zeros((26, 512))
        sx[:, 192], sy[:, 256] = 0.8, 0.6
        points = amont.decoder(sx, sy, c)
        self.assertEqual(len(points), 26)
        self.assertEqual(points[0], [150, 200, 0.7])

    def test_en_parallele_garde_l_ordre(self):
        self.assertEqual(list(amont.en_parallele(range(20), lambda n: n * n, 3)), [n * n for n in range(20)])

    def test_meme_pas_que_l_appli(self):
        self.assertEqual([amont.pas_detecteur(f) for f in (8, 25, 29.97, 50, 60, 240)], [1, 3, 3, 5, 6, 8])


if __name__ == "__main__":
    unittest.main()
