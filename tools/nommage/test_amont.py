import base64
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import amont
import numpy as np


def ordre(grises, bande) -> list:
    return list(amont.ordre_de_lecture(grises, bande))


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

    def test_image_illisible_remplacee_par_la_precedente(self):
        class Lecteur:
            n = -1

            def grab(self):
                self.n += 1
                return self.n < 6

            def get(self, _):
                return self.n * 100.0

            def retrieve(self):
                return (False, None) if self.n == 2 else (True, self.n)

            def release(self):
                pass

        with mock.patch.dict("sys.modules", cv2=SimpleNamespace(CAP_PROP_POS_MSEC=0)), mock.patch.object(amont, "ouvrir", lambda _: Lecteur()):
            rendues = list(amont.images(Path("film"), 10, lambda k: k % 2 == 0, None))
        self.assertEqual(rendues, [(0, 0), (2, 0), (4, 4), (6, None)])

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
        # L'image d'indice 3 est comparée à celle d'avant, la 2 et la 4 à la dernière image paire lue.
        self.assertEqual(ordre(grises, (0.3, 0.7)), [0, 0, 2, 2, 2])
        self.assertEqual(ordre(grises, None), [0, 0, 2, 2, 4])
        self.assertEqual(ordre(grises[:0], None), [])

    def test_une_image_sur_deux_d_abord(self):
        bouge = np.random.default_rng(0).random((6, 90, 160)).astype(np.float32).round()
        for n in range(6):
            bouge[n, 40:48, 80:88] = n % 2  # chaque image change
        self.assertEqual(ordre(bouge, None), [0, None, 2, None, 4, None])
        # Rien ne bouge : les images suivantes prennent les personnes de la première.
        self.assertEqual(ordre(np.zeros((5, 90, 160), np.float32), None), [0, 0, 0, 0, 0])
        self.assertEqual(ordre(bouge[:0], None), [])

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

    def test_film_en_hauteur_sans_couloir(self):
        self.assertIsNone(amont.largeur_couloir(*amont.en_gris(np.zeros((1920, 1080, 3), np.uint8)).shape))
        self.assertEqual(amont.en_gris(np.zeros((1080, 1920, 3), np.uint8)).shape, (90, 160))
        self.assertIsNotNone(amont.largeur_couloir(90, 160))

    def gardees(self, taille: tuple[int, int]) -> amont.Gardees:
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        g = amont.Gardees(taille, Path(d.name))
        self.addCleanup(g.fermer)
        return g

    def test_images_gardees_en_memoire_puis_sur_disque(self):
        avant, amont.MEMOIRE_MAX = amont.MEMOIRE_MAX, 4000
        self.addCleanup(setattr, amont, "MEMOIRE_MAX", avant)
        g = self.gardees((360, 640))
        for n in range(4):
            g.garder(3 * n, np.full((640, 360, 3), 50 * n, np.uint8))
        for n in range(4):
            image = g.image(3 * n)
            self.assertEqual(image.shape, (640, 360, 3))
            self.assertLess(np.abs(image.astype(int) - 50 * n).max(), 4)
        self.assertGreater(len(list(g.dossier.glob("*.jpg"))), 0)

    def test_une_image_4k_est_gardee_de_moitie(self):
        self.assertEqual([self.gardees(t).facteur for t in ((1080, 1920), (1080, 2368), (3840, 2160))], [1, 1, 2])
        g = self.gardees((3840, 2160))
        g.garder(0, np.zeros((2160, 3840, 3), np.uint8))
        self.assertEqual(g.image(0).shape, (1080, 1920, 3))

    def test_le_detecteur_lit_pareil_une_image_reduite(self):
        vus = []

        class Modele:
            def result(self):
                return self

            def get_inputs(self):
                return [type("Entree", (), {"name": "x"})]

            def run(self, _, entree):
                vus.append(entree["x"])
                return [np.zeros((1, 0, 5), np.float32)]

        image = np.zeros((2160, 3840, 3), np.uint8)
        image[800:1200, 1900:2300] = 255
        detecteur = amont.Detecteur(Modele(), (3840, 2160), (0.4, 0.7))
        for vue in (image, image[::2, ::2]):
            self.assertEqual(detecteur.lire([(7, lambda vue=vue: vue)]), {7: []})
        self.assertLess(np.abs(vus[0] - vus[1]).mean(), 0.5)

    def test_pose_sur_image_reduite_au_meme_endroit(self):
        class Modele:
            """Rend le point le plus clair de ce qu'on lui donne."""

            def result(self):
                return self

            def get_inputs(self):
                return [type("Entree", (), {"name": "x"})]

            def run(self, _, entree):
                vue = entree["x"][0].sum(0)
                sx, sy = np.zeros((1, 26, 384)), np.zeros((1, 26, 512))
                sx[..., 2 * vue.max(0).argmax()] = sy[..., 2 * vue.max(1).argmax()] = 1
                return sx, sy

        image = np.zeros((800, 600, 3), np.uint8)
        image[396:404, 296:304] = 255
        travaux = [{"frame": 3, "box": {"x1": 200, "y1": 200, "x2": 400, "y2": 610}}]
        petite = image.reshape(400, 2, 300, 2, 3).mean((1, 3)).astype(np.uint8)
        for vue, facteur in ((image, 1), (petite, 2)):
            gardees = type("Gardees", (), {"facteur": facteur, "promises": {3: None}, "image": lambda self, k, vue=vue: vue})()
            lecture = amont.Poses(Modele(), gardees)
            self.addCleanup(lecture.fermer)
            (points,) = lecture.lire(travaux)
            self.assertLess(abs(points[0][0] - 300), 6)
            self.assertLess(abs(points[0][1] - 400), 6)
        # Une pose déjà connue n'est pas relue ; une image que le décodage n'a pas rendue n'a pas de pose.
        self.assertEqual(lecture.lire(travaux, {3: [[1, 2, 3]]}), [[[1, 2, 3]]])
        self.assertEqual(lecture.lire([{**travaux[0], "frame": 6}]), [[[0.0, 0.0, 0.0]] * 26])

    def test_poses_lues_d_avance(self):
        lues = []
        boite = {"x1": 0, "y1": 0, "x2": 10, "y2": 20}
        travaux = [{"frame": k, "box": boite} for k in range(4)]
        gardees = type("Gardees", (), {"facteur": 1, "promises": dict.fromkeys(range(4)), "image": lambda self, k: k})()
        lire = lambda modele, image, c, facteur: lues.append((image, c[0])) or [[image, c[0], 1.0]]  # noqa: E731
        with mock.patch.object(amont, "lire_pose", lire):
            lecture = amont.Poses(SimpleNamespace(result=lambda: None), gardees)
            lecture.d_avance(travaux[:3])
            for promise in lecture.promises.values():
                promise.result()
            # La boîte de la place 1 a changé, la 2 a été suivie : seules la 1 et la 3 restent à lire.
            change = [travaux[0], {"frame": 1, "box": {**boite, "x2": 30}}, *travaux[2:]]
            rendues = lecture.lire(change, {2: [[9, 9, 9]]})
            lecture.fermer()
        self.assertEqual(rendues, [[[0, 5.0, 1.0]], [[1, 15.0, 1.0]], [[9, 9, 9]], [[3, 5.0, 1.0]]])
        self.assertEqual(sorted(lues[3:]), [(1, 15.0), (3, 5.0)])

    def test_une_image_part_quand_ses_personnes_sont_connues(self):
        dites = []
        vues = amont.Vues(SimpleNamespace(dire=lambda q: dites.append(q["seen"])))
        vues.grises = [np.full((2, 2), k / 255, np.float32) for k in range(5)]
        vues.source = [0, None, 2, 2, 4]
        vues.envoyer({})
        self.assertEqual(dites, [])
        vues.envoyer({0: [[1, 2, 3, 4]]})
        self.assertEqual([q["boxes"] for q in dites], [[{"x1": 1, "y1": 2, "x2": 3, "y2": 4}], None])
        vues.envoyer({0: [[1, 2, 3, 4]], 2: [], 4: []})
        self.assertEqual([base64.b64decode(q["gray"]) for q in dites], [bytes([k] * 4) for k in range(5)])
        self.assertEqual([q["boxes"] for q in dites[2:]], [[], [], []])

    def test_en_parallele_garde_l_ordre(self):
        self.assertEqual(list(amont.en_parallele(range(20), lambda n: n * n, 3)), [n * n for n in range(20)])

    def test_meme_pas_que_l_appli(self):
        cadences = (8, 25, 29.97, 50, 60, 240)
        self.assertEqual([amont.pas_detecteur(f) for f in cadences], [1, 3, 3, 5, 6, 8])


class TestTrous(unittest.TestCase):
    """Un corps qui fait un salto, et des lectures qui le trouvent si on regarde au bon endroit."""

    PLACES = list(range(0, 21))
    TAILLE = 200

    def corps(self, k: int) -> np.ndarray:
        """Les 26 points à la place `k` : une parabole, et un tour complet."""
        x, y, a = 500 + 5 * k, 600 - 12 * k * (20 - k) / 4, 2 * np.pi * k / 20
        debout = np.zeros((26, 2))
        debout[[0, 5, 6, 11, 12, 13, 14, 15, 16]] = [(0, -80), (-20, -50), (20, -50), (-15, 0), (15, 0), (-15, 40), (15, 40), (-15, 80), (15, 80)]
        return debout @ np.array([[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]]) + (x, y)

    def lecteur(self, illisibles=(), corps=None):
        self.lues = []

        def lire(k, c):
            self.lues.append(k)
            points = (corps or self.corps)(k)
            centre = points[[11, 12]].mean(0)
            la = abs(centre[0] - c[0]) < c[2] / 2 and abs(centre[1] - c[1]) < c[3] / 2
            return np.c_[points, np.full(26, 0.7 if la and k not in illisibles else 0.1)].tolist()

        return lire

    def boite(self, k: int) -> dict:
        x, y = self.corps(k)[[11, 12]].mean(0)
        return {"x1": x - 50, "y1": y - 100, "x2": x + 50, "y2": y + 100}

    def trou(self) -> dict:
        return {"from": 0, "to": 20, "before": self.boite(0), "after": self.boite(20), "next": []}

    def test_le_salto_est_suivi_des_deux_bords(self):
        rendu = amont.combler(self.PLACES, self.lecteur(), self.trou())
        self.assertEqual(sorted(rendu), self.PLACES[1:-1])
        for k, (_, pose) in rendu.items():
            self.assertTrue(np.allclose(np.array(pose)[:, :2], self.corps(k)))
        self.assertLessEqual(len(self.lues), len(self.PLACES) + 2 * amont.COMMUNES)

    def test_une_image_illisible_au_milieu(self):
        # À dix images par seconde, une image sans lecture entre les deux suivis : deux dixièmes de seconde, pas plus.
        rendu = amont.combler(self.PLACES, self.lecteur({10}), self.trou())
        self.assertEqual(sorted(rendu), [k for k in self.PLACES[1:-1] if k != 10])
        self.assertEqual(amont.combler(self.PLACES, self.lecteur({9, 10, 11}), self.trou()), {})

    def test_trop_d_images_illisibles_rien(self):
        self.assertEqual(amont.combler(self.PLACES, self.lecteur(set(range(6, 15))), self.trou()), {})
        self.assertEqual(amont.combler(self.PLACES, self.lecteur(set(self.PLACES)), self.trou()), {})

    def test_video_arretee_au_bord_d_un_trou(self):
        for places in ([], [0]):
            self.assertEqual(amont.combler(places, self.lecteur(), self.trou()), {})

    def test_quelqu_un_d_autre_au_bout_rien(self):
        # Après le trou, le détecteur a pris quelqu'un d'assis plus loin : les deux suivis ne se rejoignent pas.
        trou = {**self.trou(), "after": {"x1": 1150, "y1": 500, "x2": 1250, "y2": 700}}
        assis = self.corps(0) - self.corps(0)[[11, 12]].mean(0) + (1200, 600)
        ici = self.lecteur()
        la_bas = self.lecteur(corps=lambda k: assis)
        self.assertEqual(amont.combler(self.PLACES, lambda k, c: (la_bas if c[0] > 900 else ici)(k, c), trou), {})

    def test_le_suivi_continue_jusqu_a_retrouver_le_sauteur(self):
        # Au bout du trou, le détecteur a pris un juge assis ; le sauteur n'est revu qu'aux places 26, 28 et 30.
        juge = {"x1": 1150, "y1": 500, "x2": 1250, "y2": 700}
        vues = [{"frame": k, "box": juge if k < 26 else self.boite(k)} for k in (22, 24, 26, 28, 30)]
        trou = {**self.trou(), "after": juge, "next": vues}
        rendu = amont.combler(list(range(31)), self.lecteur(), trou)
        self.assertEqual(sorted(rendu), list(range(1, 29)))
        # Il ne le retrouve jamais : rien.
        self.assertEqual(amont.combler(list(range(31)), self.lecteur(), {**trou, "next": [{**v, "box": juge} for v in vues]}), {})

    def test_chaque_trou_a_ses_images(self):
        vues_par_trou = []

        def combler(places, lire, trou):
            vues_par_trou.append(places)
            return {k: (trou["from"], k) for k in places}

        avant, amont.combler = amont.combler, combler
        self.addCleanup(setattr, amont, "combler", avant)
        modele = type("Modele", (), {"result": lambda self: self})()
        boite = {"x1": 900, "y1": 0, "x2": 1000, "y2": 10}
        # Le second trou commence où le premier finit : l'image commune revient au premier.
        suite = [{"frame": 8, "box": boite}]
        trous = [{"from": a, "to": b, "before": boite, "after": boite, "next": n} for a, b, n in ((6, 10, []), (2, 6, suite))]
        suivies = amont.suivre_dans_les_trous(modele, None, list(range(0, 12, 2)), trous)
        self.assertEqual(sorted(vues_par_trou), [[2, 4, 6, 8], [6, 8, 10]])
        self.assertEqual({k: v[0] for k, v in suivies.items()}, {2: 2, 4: 2, 6: 2, 8: 2, 10: 6})
        self.assertEqual(amont.suivre_dans_les_trous(modele, None, [], []), {})


if __name__ == "__main__":
    unittest.main()
