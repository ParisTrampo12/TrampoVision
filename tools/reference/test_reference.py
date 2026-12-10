"""Tests de la correction du sauteur dans `reference.deduire` et `reference.preparer` (issue #18)."""

import unittest

from reference import deduire, preparer


def personne_ref(cx: float, cy: float, taille: float = 100.0) -> dict:
    """Une personne de la référence (boîte, 17 points x, y, score) debout, hanches en (cx, cy)."""
    points = [[cx, cy - 0.3 * taille, 1.0]] * 17
    points[11] = points[12] = [cx, cy, 1.0]
    points[15] = points[16] = [cx, cy + 0.45 * taille, 1.0]
    return {"boite": [cx - taille / 4, cy - taille / 2, cx + taille / 4, cy + taille / 2], "points": points}


def reference(images: list[list[dict]], camera=None, cadence: float = 10.0) -> dict:
    camera = camera or [(0.0, 0.0)] * len(images)
    return {
        "hauteur": 1000,
        "largeur": 1600,
        "images": [
            {"t": i / cadence, "camera": list(c), "personnes": personnes}
            for i, (personnes, c) in enumerate(zip(images, camera))
        ],
    }


class Exclusion(unittest.TestCase):
    def test_le_juge_suit_la_camera(self):
        # La caméra glisse de 10 pixels par image : le juge, immobile dans le gymnase, glisse dans l'image ; un panneau de
        # l'incrustation (fixe dans l'image) passe là où le juge était au départ et ne doit pas être retiré à sa place.
        n = 20
        camera = [(10.0 * i, 0.0) for i in range(n)]
        images = [[personne_ref(500 + 10 * i, 500), personne_ref(500, 505)] for i in range(n)]
        _, gardees, _, _, _ = preparer(reference(images, camera), {"exclure": [{"t": 0.0, "x": 500, "y": 500}]})
        self.assertEqual(gardees[0], [1])  # au départ, le juge (au centre exact) est retiré, pas le panneau
        self.assertTrue(all(g == [1] for g in gardees))

    def test_point_dans_le_vide_refuse(self):
        images = [[personne_ref(500, 500)] for _ in range(5)]
        with self.assertRaises(ValueError):
            preparer(reference(images), {"exclure": [{"t": 0.0, "x": 50, "y": 50}]})


class Sauteur(unittest.TestCase):
    def setUp(self):
        # Une personne immobile de 0 à 2 s, puis rien : sa piste ne couvre que les 20 premières images.
        self.ref = reference([[personne_ref(500, 500)] for _ in range(20)] + [[] for _ in range(20)])

    def test_point_valide(self):
        choix = deduire(self.ref, indication={"sauteur": [{"t": 1.0, "x": 500, "y": 500}]})
        self.assertEqual(choix["sauteur"][:20], [0] * 20)
        self.assertEqual(choix["sauteur"][20:], [None] * 20)

    def test_point_dans_le_vide_refuse(self):
        with self.assertRaises(ValueError):
            deduire(self.ref, indication={"sauteur": [{"t": 1.0, "x": 50, "y": 50}]})

    def test_fenetre_qui_ne_garde_rien_refusee(self):
        # « de » après la fin de la piste touchée : la correction ne garderait rien, elle ne doit pas se perdre en silence.
        with self.assertRaises(ValueError):
            deduire(self.ref, indication={"sauteur": [{"t": 1.0, "x": 500, "y": 500, "de": 3.0}]})


if __name__ == "__main__":
    unittest.main()
