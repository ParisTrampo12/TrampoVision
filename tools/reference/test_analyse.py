"""Tests de l'analyse de référence, sur des trajectoires synthétiques (ni modèle ni vidéo) : python -m unittest discover."""

import math
import unittest

import numpy as np

from analyse import (
    Personne,
    apparier_vols,
    bilan_vols,
    choisir_par_toucher,
    choisir_par_touchers,
    choisir_sauteur,
    ecart_coco,
    ecart_points,
    exclure,
    personne_touchee,
    retirer_doublons,
    suivre,
    trouver_vols,
    zone_exclue,
)


def personne(cx: float, cy: float, taille: float = 100.0, angle: float = 0.0) -> Personne:
    """Une personne debout (ou tournée de `angle`) centrée sur ses hanches en (cx, cy)."""
    points = np.zeros((17, 2))
    haut = np.array([math.sin(angle), -math.cos(angle)]) * taille * 0.3
    points[[11, 12]] = [cx, cy]
    points[[5, 6]] = [cx + haut[0], cy + haut[1]]
    points[0] = [cx + 1.3 * haut[0], cy + 1.3 * haut[1]]
    points[[15, 16]] = [cx - 1.5 * haut[0], cy - 1.5 * haut[1]]
    boite = np.array([cx - taille / 4, cy - taille / 2, cx + taille / 4, cy + taille / 2])
    return Personne(boite, points, np.ones(17))


def sauts(n: int, duree: float = 1.2, cadence: float = 10.0, hauteur: float = 300.0, tours: float = 0.0):
    """n sauts paraboliques à la suite : instants, y des hanches (y vers le bas), angle du tronc."""
    t = np.arange(0, n * duree + 1e-9, 1 / cadence)
    phase = (t % duree) / duree
    y = 500 - hauteur * 4 * phase * (1 - phase)
    angle = 2 * math.pi * tours * phase
    return t, y, angle


class TrouverVols(unittest.TestCase):
    def test_compte_les_sauts(self):
        t, y, angle = sauts(5)
        vols = trouver_vols(t, y, angle, taille=100)
        self.assertEqual(len(vols), 5)
        for v in vols:
            self.assertAlmostEqual(v.duree_s, 1.2, delta=0.15)
            self.assertFalse(v.tournant)

    def test_mesure_les_tours(self):
        t, y, angle = sauts(3, tours=-1.0)
        # L'angle mesuré est enroulé dans ]-pi, pi], comme atan2 le rend.
        angle = np.angle(np.exp(1j * angle))
        vols = trouver_vols(t, y, angle, taille=100)
        self.assertEqual(len(vols), 3)
        for v in vols:
            self.assertTrue(v.tournant)
            self.assertAlmostEqual(v.tours, -1.0, delta=0.15)

    def test_temps_pose_sur_la_toile_hors_du_vol(self):
        t, y, angle = sauts(2)
        # Après le dernier saut, le sauteur reste 2 s sur la toile (hanches au plus bas, à peine bruitées).
        pose = np.arange(t[-1] + 0.1, t[-1] + 2.05, 0.1)
        t = np.concatenate([t, pose])
        y = np.concatenate([y, 500 + np.resize([0.0, 2.0, -1.0, 3.0], len(pose))])
        angle = np.concatenate([angle, np.zeros(len(pose))])
        vols = trouver_vols(t, y, angle, taille=100)
        self.assertEqual(len(vols), 2)
        self.assertAlmostEqual(vols[-1].duree_s, 1.2, delta=0.15)

    def test_bruit_pendant_le_temps_pose(self):
        t, y, angle = sauts(2)
        pose = np.arange(t[-1] + 0.1, t[-1] + 2.05, 0.1)
        t = np.concatenate([t, pose])
        # Hanches qui tremblent de ± 12 pixels (sauteur de 100) pendant 2 s posé : un pic ne coupe pas le plateau.
        y = np.concatenate([y, 500 + np.resize([0.0, -12.0, 3.0, 12.0, -2.0], len(pose))])
        angle = np.concatenate([angle, np.zeros(len(pose))])
        vols = trouver_vols(t, y, angle, taille=100)
        self.assertEqual(len(vols), 2)
        self.assertAlmostEqual(vols[-1].duree_s, 1.2, delta=0.25)

    def test_montee_depuis_le_vrai_point_bas(self):
        # Montée de 0,4 taille, environ 0,31 après le lissage du point bas ; mesurée depuis les bords rognés du plateau
        # (0,1 taille plus haut), elle tomberait vers 0,2.
        t, y, angle = sauts(3, hauteur=40)
        vols = trouver_vols(t, y, angle, taille=100)
        self.assertEqual(len(vols), 3)
        for v in vols:
            self.assertGreater(v.montee_tailles, 0.28)

    def test_ignore_les_petits_rebonds(self):
        t, y, angle = sauts(5, hauteur=15)
        self.assertEqual(trouver_vols(t, y, angle, taille=100), [])

    def test_trou_dans_le_suivi(self):
        t, y, angle = sauts(4)
        # Le sauteur n'est pas vu pendant la majeure partie du 2e saut : ce vol-là ne compte pas.
        garde = ~((t > 1.3) & (t < 2.3))
        vols = trouver_vols(t[garde], y[garde], angle[garde], taille=100)
        self.assertLessEqual(len(vols), 3)
        self.assertTrue(all(v.couverture >= 0.6 for v in vols))


class ChoisirSauteur(unittest.TestCase):
    def test_le_sauteur_plutot_que_le_pareur(self):
        t, y, _ = sauts(3)
        images = [[personne(200, 600), personne(500, yi)] for yi in y]
        sauteur = choisir_sauteur(suivre(images))
        self.assertIsNotNone(sauteur)
        self.assertAlmostEqual(next(iter(sauteur.personnes.values())).centre()[0], 500, delta=1)

    def test_le_panoramique_ne_fait_pas_d_un_spectateur_un_sauteur(self):
        # La caméra suit le sauteur : à l'image, le sauteur bouge peu et le spectateur monte et descend.
        t, y, _ = sauts(3)
        camera_y = list(500 - y)
        images = [[personne(200, 600 + c, taille=150), personne(500, 500)] for c in camera_y]
        sauteur = choisir_sauteur(suivre(images), camera_y)
        # Sans la caméra, le spectateur serait choisi ; avec, c'est le sauteur (x = 500).
        self.assertAlmostEqual(next(iter(sauteur.personnes.values())).centre()[0], 500, delta=1)


class JoindreMorceaux(unittest.TestCase):
    def test_sauteur_perdu_une_seconde(self):
        t, y, _ = sauts(4)
        # Le détecteur perd le sauteur 1,2 s (12 images) : deux pistes ; le pareur reste immobile à côté.
        images = [[personne(200, 600)] + ([] if 15 <= i < 27 else [personne(500, yi)]) for i, yi in enumerate(y)]
        sauteur = choisir_sauteur(suivre(images))
        vus = [i for i in sauteur.personnes if abs(sauteur.personnes[i].centre()[0] - 500) < 1]
        self.assertEqual(len(vus), len(y) - 12)
        # Le pareur n'est pas joint.
        self.assertTrue(all(abs(p.centre()[0] - 500) < 1 for p in sauteur.personnes.values()))


class PetitSpectateur(unittest.TestCase):
    def test_le_tremblement_d_un_spectateur_minuscule_ne_bat_pas_le_sauteur(self):
        t, y, _ = sauts(3, hauteur=150)
        rng = np.random.default_rng(1)
        # Spectateur de 10 pixels dont les points tremblent de ± 5 pixels ; sauteur de 100 pixels qui monte de 150.
        images = [[personne(800, 900 + rng.uniform(-5, 5), taille=10), personne(500, yi)] for yi in y]
        sauteur = choisir_sauteur(suivre(images))
        self.assertAlmostEqual(next(iter(sauteur.personnes.values())).centre()[0], 500, delta=1)


class JoindreAutrui(unittest.TestCase):
    def test_un_autre_loin_n_est_pas_joint(self):
        t, y, _ = sauts(4)
        # Le sauteur disparaît à mi-clip ; 1 s plus tard quelqu'un apparaît à l'autre bout de l'image et y reste.
        images = [
            [personne(500, yi)] if i < 24 else ([] if i < 32 else [personne(1500, 600)]) for i, yi in enumerate(y)
        ]
        sauteur = choisir_sauteur(suivre(images))
        self.assertTrue(all(abs(p.centre()[0] - 500) < 1 for p in sauteur.personnes.values()))


class Camera(unittest.TestCase):
    def test_pas_aberrant_ecarte(self):
        from analyse import lisser_camera

        camera = [(0.0, 0.0), (0.0, 5.0), (300.0, 5.0), (300.0, 10.0)]
        self.assertEqual(lisser_camera(camera, 100), [(0.0, 0.0), (0.0, 5.0), (0.0, 5.0), (0.0, 10.0)])


class EcartPoints(unittest.TestCase):
    def test_memes_points(self):
        ref = personne(300, 400)
        mp = np.zeros((33, 4))
        from analyse import MEDIAPIPE_VERS_COCO

        for c, m in MEDIAPIPE_VERS_COCO.items():
            mp[m, :2] = ref.points[c]
            mp[m, 2:] = 1
        self.assertAlmostEqual(ecart_points(ref.points, ref.scores, mp), 0.0)
        mp[:, 0] += 30  # tronc de 30 pixels : un tronc d'écart
        self.assertAlmostEqual(ecart_points(ref.points, ref.scores, mp), 1.0, delta=0.01)

    def test_points_non_places_de_l_appli_ignores(self):
        ref = personne(300, 400)
        mp = np.zeros((33, 4))
        from analyse import MEDIAPIPE_VERS_COCO

        for c, m in MEDIAPIPE_VERS_COCO.items():
            mp[m, :2] = ref.points[c]
            mp[m, 2] = 1
        mp[:, 3] = 1  # état « measured »
        mp[27] = [0, 0, 0, 0]  # cheville gauche non trouvée : écrite (0, 0)
        mp[28, 3] = 0  # cheville droite « missing »
        self.assertAlmostEqual(ecart_points(ref.points, ref.scores, mp), 0.0)
        # Des points peu visibles mais placés loin comptent : l'appli s'en sert.
        for m in (0, 11, 12, 13, 14, 15, 16, 23):
            mp[m, 2] = 0.1
            mp[m, :2] += 300
        self.assertGreater(ecart_points(ref.points, ref.scores, mp), 0.0)


if __name__ == "__main__":
    unittest.main()


class BilanVols(unittest.TestCase):
    def vol(self, debut, fin, tours=0.0):
        return {"debut_s": debut, "fin_s": fin, "tours": tours}

    def test_apparie_les_vols_qui_se_recouvrent(self):
        self.assertEqual(apparier_vols([(0, 1), (2, 3)], [(2.1, 3.1), (0.6, 1.6)]), [(1, 0)])

    def test_un_vol_n_est_pris_qu_une_fois(self):
        self.assertEqual(apparier_vols([(0, 1)], [(0, 1), (0.1, 1.0)]), [(0, 0)])

    def test_bilan(self):
        ref = [self.vol(0, 1), self.vol(2, 3, -1.0), self.vol(4, 5, 2.0)]
        cand = [self.vol(0.05, 1.0), self.vol(2.0, 3.0, -0.9), self.vol(4.0, 5.0, 1.4), self.vol(7, 8)]
        self.assertEqual(
            bilan_vols(ref, cand), {"trouves": 3, "en_trop": 1, "tournants": 2, "tournants_trouves": 1}
        )


class EcartCoco(unittest.TestCase):
    def test_en_longueurs_de_tronc(self):
        ref = personne(100, 100, taille=100)
        cand = ref.points + np.array([3.0, 0.0])
        # Tronc de 30 px : un décalage de 3 px vaut 0,1 tronc.
        self.assertAlmostEqual(ecart_coco(ref.points, ref.scores, cand, np.ones(17)), 0.1)

    def test_points_non_vus_ignores(self):
        ref = personne(100, 100, taille=100)
        cand = ref.points.copy()
        cand[0] += 300
        scores = np.ones(17)
        scores[0] = 0.1
        self.assertAlmostEqual(ecart_coco(ref.points, ref.scores, cand, scores), 0.0)
        self.assertIsNone(ecart_coco(ref.points, ref.scores, cand, np.zeros(17)))


class RetirerDoublons(unittest.TestCase):
    def test_une_personne_encadree_deux_fois(self):
        a = personne(500, 500)
        self.assertEqual(retirer_doublons([a, personne(505, 502)]), [a])
        self.assertEqual(len(retirer_doublons([a, personne(560, 500)])), 2)


class ChoisirParToucher(unittest.TestCase):
    def test_prend_la_personne_touchee(self):
        # Deux personnes immobiles, loin l'une de l'autre : on touche celle de droite.
        images = [[personne(100, 500), personne(600, 500)] for _ in range(10)]
        piste = choisir_par_toucher(suivre(images), 3, (600, 500))
        self.assertIsNotNone(piste)
        self.assertEqual(len(piste.personnes), 10)
        self.assertTrue(all(p.centre()[0] > 500 for p in piste.personnes.values()))

    def test_personne_la_ou_l_on_touche(self):
        images = [[personne(100, 500)] for _ in range(5)]
        self.assertIsNone(choisir_par_toucher(suivre(images), 2, (900, 100)))


class CorrectionALaMain(unittest.TestCase):
    """Le sauteur de la référence corrigé à la main (« sauteurs » du jeu du banc, issue #18)."""

    def test_juge_immobile_exclu_par_ses_hanches(self):
        # Un juge assis (hanches fixes, boîte qui change de taille) et un sauteur qui passe devant lui une image sur dix.
        juge = [personne(500, 500, taille=60 if i % 2 else 160) for i in range(20)]
        sauteur = [personne(500, 500) if i % 10 == 0 else personne(520, 300 - 10 * (i % 10)) for i in range(20)]
        images = [[j, s] for j, s in zip(juge, sauteur)]
        instants = [i / 10 for i in range(20)]
        zone = zone_exclue(personne_touchee(images[3], (500, 500)), -math.inf, math.inf)
        gardees = exclure(images, instants, [zone])
        # Le juge est retiré de toutes les images, quelle que soit sa boîte ; le sauteur reste partout, même quand il touche
        # la toile devant le juge (une seule personne retirée par zone : les contacts qui bornent ses vols restent).
        self.assertTrue(all(0 not in g for g in gardees))
        self.assertTrue(all(1 in g for g in gardees))

    def test_sauteur_retire_seulement_si_le_juge_est_cache(self):
        juge = personne(500, 500)
        sauteur = personne(510, 505)
        images = [[juge, personne(520, 200)], [sauteur]]
        zone = zone_exclue(juge, -math.inf, math.inf)
        self.assertEqual(exclure(images, [0.0, 0.1], [zone]), [[1], []])

    def test_exclusion_bornee_dans_le_temps(self):
        images = [[personne(500, 500)] for _ in range(10)]
        instants = [i / 10 for i in range(10)]
        zone = zone_exclue(images[0][0], 0.3, 0.6)
        gardees = exclure(images, instants, [zone])
        self.assertEqual([len(g) for g in gardees], [1, 1, 1, 0, 0, 0, 0, 1, 1, 1])

    def test_personne_touchee_la_plus_petite(self):
        grande, petite = personne(500, 500, taille=400), personne(500, 500, taille=100)
        self.assertIs(personne_touchee([grande, petite], (500, 500)), petite)
        self.assertIsNone(personne_touchee([petite], (900, 900)))

    def test_pistes_touchees_reunies(self):
        # Le sauteur perdu à mi-chemin (changement de plan) : deux pistes loin l'une de l'autre, désignées chacune.
        images = [[personne(100, 500), personne(800, 200)] for _ in range(5)] + [[personne(400, 300), personne(800, 200)] for _ in range(5)]
        pistes = suivre(images)
        piste = choisir_par_touchers(pistes, [(2, (100, 500)), (7, (400, 300))])
        self.assertEqual(len(piste.personnes), 10)
        self.assertTrue(all(p.centre()[0] < 700 for p in piste.personnes.values()))

    def test_bornes_d_une_piste_touchee(self):
        # Une piste qui part sur une autre personne après l'image 5 : seules ses images 0 à 5 sont gardées.
        images = [[personne(100, 500)] for _ in range(10)]
        pistes = suivre(images)
        piste = choisir_par_touchers(pistes, [(2, (100, 500), 0, 5)])
        self.assertEqual(sorted(piste.personnes), [0, 1, 2, 3, 4, 5])

    def test_touches_dans_le_vide(self):
        images = [[personne(100, 500)] for _ in range(5)]
        self.assertIsNone(choisir_par_touchers(suivre(images), [(2, (900, 100))]))
