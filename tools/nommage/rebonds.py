"""Les rebonds qui ne sont pas des figures : la chaîne rend aussi des petits sauts d'élan ou d'arrêt, que les coachs ne notent pas.

Une régression apprend, sur les vidéos d'apprentissage, ce qui sépare les sauts notés des autres (sans note en face, ou ratés). Elle ne lit que
ce que le corps fait : durée et hauteur du vol, appuis, rotation, qualité de la pose. Avec tous les traits, elle apprend la séance au lieu du
saut et jette les vrais sauts d'une séance inconnue. Les deux sortes de sauts pèsent autant l'une que l'autre, pour que la part de rebonds d'une
séance ne compte pas. Un saut nommé avec un salto ou une vrille n'est jamais écarté.
"""

from __future__ import annotations

import numpy as np
from classifieur import MINIMUM, avec_constante, paires, regresser, softmax

CHANCE = 0.2  # un saut est écarté si sa chance d'être une figure est sous ce seuil
# Parmi les traits de classifieur.py : vol et appuis du saut, rotation du corps, tours, qualité de la pose et temps dans chaque position.
LUS = [*range(13), *range(31, 34), *range(52, 62)]


def avec_salto_ou_vrille(p: dict) -> bool:
    return (p["somersaults"] or 0) >= 0.75 or (p["halfTwists"] or 0) > 0 or "demi-vrille" in (p["figure_simple"] or "")


class Rebonds:
    def __init__(self):
        self.x, self.figure = [], []
        self.poids = None

    def noter(self, lus: list[list[float]], apex: list[float], notes: list[dict]) -> None:
        """Une vidéo d'apprentissage : les traits et le sommet de chaque saut, et les notes. Un avis partagé n'apprend rien."""
        etats = {j: notes[i]["etat"] for i, j in paires([n["apexS"] for n in notes], apex)}
        for j, x in enumerate(lus):
            if etats.get(j) != "neutre":
                self.x.append(x)
                self.figure.append(etats.get(j) == "figure")

    def apprendre(self) -> None:
        y = np.array(self.figure, int)
        nombres = np.bincount(y, minlength=2)
        if nombres.min() >= MINIMUM:
            self.poids = regresser(np.array(self.x, float)[:, LUS], y, 2, compte=(len(y) / 2 / nombres)[y])

    def garder(self, lus: list[list[float]], noms: list[list[dict]]) -> list[bool]:
        """Pour chaque saut d'une vidéo, s'il faut le rendre."""
        if self.poids is None or not lus:
            return [True] * len(lus)
        chances = softmax(avec_constante(np.array(lus, float)[:, LUS]) @ self.poids)[:, 1]
        return [bool(c >= CHANCE) or (bool(n) and avec_salto_ou_vrille(n[0])) for c, n in zip(chances, noms)]
