"""Tests du banc d'essai, sur des données synthétiques (ni modèle ni vidéo) : python -m unittest discover tools/reference."""

import json
import tempfile
import unittest
from pathlib import Path

from banc import (
    POIDS,
    attente_tel,
    composantes,
    duree,
    ecrire_md,
    fichier_reference,
    garder_parties,
    juger_video,
    lire_appli,
    lire_jeu,
    lire_temps,
    rapport_temps,
    relit_les_vols,
    score,
    suivi,
    temps_par_s,
)


def image_ref(t: float, boite=(100, 100, 200, 300)) -> dict:
    return {"t": t, "personnes": [{"boite": list(boite), "points": [[0, 0, 1]] * 17}]}


def frame(t: float, hanches: tuple[float, float] | None) -> dict:
    joints = [[0, 0, 0, 0]] * 33
    if hanches is not None:
        joints = [[hanches[0], hanches[1], 0.9, 1]] * 33
    return {"t": t, "detected": hanches is not None, "joints": joints}


def saut(debut: float, fin: float, tours: float = 0.0) -> dict:
    return {"complete": True, "takeoffTimeS": debut, "landingTimeS": fin, "flightTimeS": fin - debut, "turns": tours}


def ecrire_appli(dossier: Path, nom: str, frames: list[dict], jumps: list[dict], fps: float = 10.0, autres: list | None = None) -> Path:
    chemin = dossier / f"{nom}.pose.json"
    serie = {"source": {"fps": fps}, "frames": frames, "jumps": jumps}
    if autres:
        serie["athletes"] = [{"source": {"fps": fps}, "frames": f, "jumps": j} for f, j in autres]
    chemin.write_text(json.dumps(serie), encoding="utf-8")
    return chemin



class Parties(unittest.TestCase):
    def test_garder_la_partie_club(self):
        parties = [{"nom": "club"}, {"nom": "aqa"}]
        self.assertEqual(garder_parties(parties, "club"), [{"nom": "club"}])
        for noms in ("tele", " , "):
            with self.assertRaises(SystemExit):
                garder_parties(parties, noms)

class Jeu(unittest.TestCase):
    def ecrire(self, jeu: dict) -> Path:
        d = Path(tempfile.mkdtemp())
        chemin = d / "jeu.json"
        chemin.write_text(json.dumps(jeu), encoding="utf-8")
        return chemin

    def test_refuse_un_id_juge_et_de_reglage(self):
        jeu = {"parties": [{"nom": "club", "base": "b", "reference": "r", "ids": ["v1", "v2"], "reglage": ["v2"]}]}
        with self.assertRaises(SystemExit):
            lire_jeu(self.ecrire(jeu))

    def test_refuse_une_partie_incomplete(self):
        with self.assertRaises(SystemExit):
            lire_jeu(self.ecrire({"parties": [{"nom": "club", "base": "b", "ids": ["v1"]}]}))

    def test_accepte_un_jeu_correct_chemins_depuis_le_jeu(self):
        jeu = {"parties": [{"nom": "club", "base": "b", "reference": "r", "ids": ["v1"], "reglage": ["v2"]}]}
        chemin = self.ecrire(jeu)
        partie = lire_jeu(chemin)["parties"][0]
        self.assertEqual(partie["ids"], ["v1"])
        self.assertEqual(Path(partie["base"]), (chemin.parent / "b").resolve())

    def test_reference_a_part_pour_le_reglage(self):
        jeu = {"parties": [{"nom": "aqa", "base": "b", "reference": "r", "reference_reglage": "rr", "ids": ["a1"], "reglage": ["a2"]}]}
        chemin = self.ecrire(jeu)
        partie = lire_jeu(chemin)["parties"][0]
        self.assertEqual(fichier_reference(partie, "a1"), (chemin.parent / "r").resolve() / "a1.reference.json")
        self.assertEqual(fichier_reference(partie, "a2"), (chemin.parent / "rr").resolve() / "a2.reference.json")

    def test_sans_reference_a_part_le_reglage_lit_reference(self):
        jeu = {"parties": [{"nom": "club", "base": "b", "reference": "r", "ids": ["v1"], "reglage": ["v2"]}]}
        partie = lire_jeu(self.ecrire(jeu))["parties"][0]
        self.assertEqual(fichier_reference(partie, "v2").parent, Path(partie["reference"]))

    def partie(self, sauteurs) -> dict:
        return {"parties": [{"nom": "aqa", "base": "b", "reference": "r", "ids": ["a1"], "reglage": ["a2"], "sauteurs": sauteurs}]}

    def test_accepte_les_corrections_du_sauteur(self):
        sauteurs = {
            "a1": {"exclure": [{"t": 1.0, "x": 5, "y": 6, "de": 0, "a": 3}], "sauteur": [{"t": 2, "x": 1, "y": 2, "a": 4.5}], "note": "juge"},
            "a2": {"inutilisable": "la référence ne voit pas le sauteur"},
        }
        self.assertEqual(lire_jeu(self.ecrire(self.partie(sauteurs)))["parties"][0]["sauteurs"], sauteurs)

    def test_refuse_une_correction_mal_formee(self):
        for sauteurs in (
            {"a3": {"sauteur": [{"t": 1, "x": 1, "y": 1}]}},  # ni jugée ni de réglage
            {"a1": {}},  # vide
            {"a1": {"sauteur": [{"t": 1, "x": 1}]}},  # point incomplet
            {"a1": {"sauteur": [{"t": 1, "x": 1, "y": 1, "k": 2}]}},  # clé inconnue
            {"a1": {"inutilisable": "raison", "sauteur": [{"t": 1, "x": 1, "y": 1}]}},  # inutilisable et corrigé
            {"a1": {"autre": 1}},
            {"a1": [{"t": 1, "x": 1, "y": 1}]},  # ancienne forme
            {"a1": {"exclure": [{"t": 1, "x": 1, "y": 1, "de": 5, "a": 2}]}},  # finit avant de commencer
        ):
            with self.subTest(sauteurs=sauteurs), self.assertRaises(SystemExit):
                lire_jeu(self.ecrire(self.partie(sauteurs)))


class Suivi(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.ref = {"images": [image_ref(i / 10) for i in range(10)]}
        self.choix = {"sauteur": [0] * 10, "vols": []}

    def test_meme_personne_autre_et_personne(self):
        # 5 instants dans la boîte, 3 ailleurs, 2 sans personne.
        frames = [frame(i / 10, (150, 200) if i < 5 else (500, 200) if i < 8 else None) for i in range(10)]
        appli = lire_appli(ecrire_appli(self.d, "a", frames, []))[0]
        s = suivi(self.ref, self.choix, appli)
        self.assertEqual(s["instants"], 10)
        self.assertAlmostEqual(s["suivi"], 0.5)
        self.assertAlmostEqual(s["autre"], 0.3)

    def test_cadences_differentes(self):
        # L'appli à 25/3 i/s : chaque instant de la référence trouve l'image la plus proche à une demi-image près.
        frames = [frame(i * 0.12, (150, 200)) for i in range(7)]
        appli = lire_appli(ecrire_appli(self.d, "b", frames, [], fps=25 / 3))[0]
        s = suivi(self.ref, self.choix, appli)
        self.assertEqual(s["instants"], 8)  # 0,8 s est après la fin de l'appli (0,72 s) plus une demi-image
        self.assertAlmostEqual(s["suivi"], 1.0)

    def test_instants_sans_sauteur_de_reference_ignores(self):
        frames = [frame(i / 10, (500, 200)) for i in range(10)]
        appli = lire_appli(ecrire_appli(self.d, "c", frames, []))[0]
        choix = {"sauteur": [None] * 10, "vols": []}
        self.assertEqual(suivi(self.ref, choix, appli)["instants"], 0)

    def test_trous_de_la_relecture_hors_des_vols(self):
        # Relecture à 25 i/s : hors des vols, seules les images de la première lecture (toutes les 0,12 s) ont un sauteur.
        frames = [frame(k * 0.04, (150, 200) if k % 3 == 0 else None) for k in range(23)]
        appli = lire_appli(ecrire_appli(self.d, "d", frames, [], fps=25))[0]
        s = suivi(self.ref, self.choix, appli)
        self.assertEqual(s["instants"], 10)
        self.assertAlmostEqual(s["suivi"], 1.0)


class Juger(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.ref = {"images": [image_ref(i / 10) for i in range(60)]}
        vols = [{"debut_s": a, "fin_s": a + 1.0, "duree_s": 1.0, "tours": t} for a, t in ((0.5, 0.0), (2.0, 1.0), (3.5, 1.0))]
        self.choix = {"sauteur": [0] * 60, "vols": vols}

    def test_vols_tours_et_etiquettes(self):
        frames = [frame(i / 10, (150, 200)) for i in range(60)]
        # Trouve le 1er et le 2e vol (bons tours), rate le 3e, un vol en trop ; deux figures (2e et vol en trop).
        jumps = [saut(0.5, 1.5), saut(2.0, 3.0, 1.0), saut(4.8, 5.8, 1.5)]
        appli = lire_appli(ecrire_appli(self.d, "a", frames, jumps))
        ligne = juger_video({"id": "a1", "nb_actions": "3", "temps_vol": "3,0"}, self.ref, self.choix, appli, "rotation")
        self.assertEqual((ligne["ref_vols"], ligne["vols_trouves"], ligne["vols_en_trop"]), (3, 2, 1))
        self.assertEqual((ligne["ref_tournants"], ligne["tournants_trouves"]), (2, 1))
        self.assertEqual(ligne["figures"], 2)
        self.assertAlmostEqual(ligne["figures_note"], 1 - 1 / 3, places=3)
        self.assertAlmostEqual(ligne["temps_vol_note"], 1 - 1 / 3, places=3)

    def test_sans_etiquettes_ni_analyse(self):
        frames = [frame(i / 10, (150, 200)) for i in range(60)]
        appli = lire_appli(ecrire_appli(self.d, "b", frames, []))
        ligne = juger_video({"id": "v1"}, self.ref, self.choix, appli, "rotation")
        self.assertNotIn("figures_note", ligne)
        self.assertEqual(juger_video({"id": "v2"}, self.ref, self.choix, None, "rotation")["statut"], "pas d'analyse de l'appli")

    def test_sans_analyse_tout_manque(self):
        # Une vidéo que l'appli n'a pas analysée compte : instants vus, vols et tours de la référence, étiquettes à 0.
        ligne = juger_video({"id": "v5", "nb_actions": "3", "temps_vol": "3,0"}, self.ref, self.choix, None, "rotation")
        self.assertEqual((ligne["instants"], ligne["suivi"], ligne["ref_vols"], ligne["vols_trouves"]), (60, 0.0, 3, 0))
        self.assertEqual((ligne["ref_tournants"], ligne["tournants_trouves"], ligne["figures_note"]), (2, 0, 0.0))
        c = composantes([ligne])
        self.assertEqual((c["suivi"], c["vols"], c["tours"], c["figures"]), (0.0, 0.0, 0.0, 0.0))

    def test_etiquettes_non_jugees_si_analyse_coupee(self):
        # nb_actions et temps_vol portent sur tout l'enchaînement : pas jugés quand l'analyse s'arrête à max_s.
        frames = [frame(i / 10, (150, 200)) for i in range(20)]
        appli = lire_appli(ecrire_appli(self.d, "e", frames, [saut(0.5, 1.5)]))
        ligne = juger_video({"id": "a2", "nb_actions": "3", "temps_vol": "3,0"}, self.ref, self.choix, appli, "rotation", 2.0)
        self.assertNotIn("figures_note", ligne)
        self.assertIn("etiquettes", ligne)
        sans = juger_video({"id": "a3", "nb_actions": "3"}, self.ref, self.choix, None, "rotation", 2.0)
        self.assertEqual((sans["instants"], sans["ref_vols"]), (21, 1))

    def test_vols_coupes_a_la_fin_de_l_appli(self):
        # Analyse limitée aux 2 premières secondes (MAX=) : seuls les vols de la référence finis avant comptent.
        frames = [frame(i / 10, (150, 200)) for i in range(20)]
        appli = lire_appli(ecrire_appli(self.d, "c", frames, [saut(0.5, 1.5)]))
        ligne = juger_video({"id": "v3"}, self.ref, self.choix, appli, "rotation")
        self.assertEqual((ligne["ref_vols"], ligne["vols_trouves"]), (1, 1))

    def test_plusieurs_athletes_juge_le_sauteur_de_la_reference(self):
        # Le premier athlète de l'appli est ailleurs ; le second est le sauteur de la référence et trouve ses vols.
        ailleurs = [frame(i / 10, (500, 200)) for i in range(60)]
        sauteur = [frame(i / 10, (150, 200)) for i in range(60)]
        appli = lire_appli(ecrire_appli(self.d, "d", ailleurs, [], autres=[(sauteur, [saut(0.5, 1.5)])]))
        ligne = juger_video({"id": "v4"}, self.ref, self.choix, appli, "rotation")
        self.assertEqual((ligne["athletes"], ligne["suivi"], ligne["vols_trouves"]), (2, 1.0, 1))

    def test_reference_inutilisable_seules_les_etiquettes(self):
        # La référence ne voit pas le sauteur : ni suivi, ni vols, ni tours ; les étiquettes restent jugées.
        frames = [frame(i / 10, (150, 200)) for i in range(60)]
        appli = lire_appli(ecrire_appli(self.d, "f", frames, [saut(0.5, 1.5), saut(2.0, 3.0, 1.0)]))
        vide = {"sauteur": [None] * 60, "vols": []}
        ligne = juger_video({"id": "a4", "nb_actions": "2", "temps_vol": "2,0"}, self.ref, vide, appli, "rotation", None, True)
        self.assertEqual(ligne["reference"], "inutilisable")
        self.assertEqual((ligne["instants"], ligne["ref_vols"], ligne["vols_en_trop"], ligne["ref_tournants"]), (0, 0, 0, 0))
        self.assertIn("figures_note", ligne)
        c = composantes([ligne])
        self.assertNotIn("suivi", c)
        self.assertNotIn("vols", c)
        self.assertIn("temps_vol", c)


class Score(unittest.TestCase):
    def test_composantes_et_score(self):
        lignes = [
            {"statut": "ok", "instants": 10, "suivi": 0.8, "autre": 0.1, "ref_vols": 4, "vols_trouves": 3, "vols_en_trop": 1,
             "ref_tournants": 2, "tournants_trouves": 1, "figures_note": 0.9, "temps_vol_note": 0.7},
            {"statut": "ok", "instants": 10, "suivi": 0.6, "autre": 0.3, "ref_vols": 4, "vols_trouves": 3, "vols_en_trop": 1,
             "ref_tournants": 0, "tournants_trouves": 0},
            {"statut": "pas d'analyse de l'appli"},
        ]
        c = composantes(lignes)
        self.assertAlmostEqual(c["suivi"], 0.7)
        self.assertAlmostEqual(c["pas_autre"], 0.8)
        self.assertAlmostEqual(c["vols"], 0.75)
        self.assertAlmostEqual(c["tours"], 0.5)
        self.assertAlmostEqual(c["figures"], 0.9)
        attendu = 100 * sum(c[k] * w for k, w in POIDS.items()) / sum(POIDS.values())
        self.assertAlmostEqual(score(c), round(attendu, 1))

    def test_composante_absente_retiree(self):
        # Sans étiquettes (base du club seule) : le score est la moyenne pondérée des quatre autres.
        c = {"suivi": 1.0, "pas_autre": 1.0, "vols": 1.0, "tours": 0.0}
        self.assertAlmostEqual(score(c), round(100 * 0.55 / 0.70, 1))
        self.assertEqual(score({}), 0.0)

    def test_resume_ecrit(self):
        d = Path(tempfile.mkdtemp())
        resultat = {
            "jeu": "essai", "score": 50.0, "composantes": {"vols": 0.5}, "videos": 1, "analysees": 1, "calcul_par_s_video": 2.0,
            "parties": [{"nom": "club", "composantes": {"vols": 0.5}, "score": 50.0, "lignes": [{"id": "v1", "statut": "ok"}]}],
        }
        ecrire_md(resultat, d / "score.md", {"score": 40.0, "composantes": {"vols": 0.4}}, "essai")
        texte = (d / "score.md").read_text(encoding="utf-8")
        self.assertIn("**Score : 50.0/100** (avant : 40.0, écart +10.0)", texte)
        self.assertIn("0.500 (+0.100)", texte)


ENTETE_TEMPS = "id;video_s;conversion_s;analyse_s;modele_s;lecture_s;detection_s;pose_s;relecture_s;consistance_s;statut;detail"


class Temps(unittest.TestCase):
    """Le temps de calcul par étape (#25) : temps.csv de make base-eval, par vidéo, par seconde de vidéo, et l'attente sur tel."""

    def ecrire(self, *lignes: str) -> Path:
        d = Path(tempfile.mkdtemp())
        (d / "temps.csv").write_text("\ufeff" + "\r\n".join(lignes) + "\r\n", encoding="utf-8")
        return d

    def test_etapes_par_video_et_reste(self):
        d = self.ecrire(
            ENTETE_TEMPS,
            "v1;10;5;200;5;2;120;60;10;1;ok;",
            "v2;20;8;100;1;5;;90;0;1;ok;",  # mediapipe : pas de détection à part
            "v3;15;6;30;;;;;;;échec analyse;délai",
        )
        t = lire_temps(d)
        self.assertEqual(sorted(t), ["v1", "v2"])
        self.assertEqual(t["v1"]["autre"], 3.0)
        self.assertNotIn("detection", t["v2"])
        self.assertEqual(t["v2"]["autre"], 4.0)
        ensemble = temps_par_s(list(t.values()))
        self.assertEqual(ensemble["video_s"], 30)
        self.assertEqual(ensemble["analyse"], 10.0)
        self.assertEqual(ensemble["pose"], 5.0)
        self.assertNotIn("detection", ensemble)  # une étape qui manque à une vidéo n'est pas donnée
        self.assertEqual(temps_par_s([t["v1"]])["detection"], 12.0)
        self.assertIsNone(temps_par_s([]))

    def test_analyses_d_avant_les_etapes(self):
        d = self.ecrire("id;video_s;conversion_s;analyse_s;consistance_s;statut;detail", "v1;15;12;90;1;ok;")
        self.assertEqual(lire_temps(d), {"v1": {"video_s": 15.0, "analyse": 90.0, "conversion": 12.0}})
        self.assertEqual(temps_par_s(list(lire_temps(d).values())), {"video_s": 15.0, "conversion": 0.8, "analyse": 6.0})
        self.assertEqual(lire_temps(Path(tempfile.mkdtemp())), {})

    def test_rapport_median_et_pire(self):
        t = [{"video_s": 10, "analyse": 50.0}, {"video_s": 20, "analyse": 40.0}, {"video_s": 10, "analyse": 300.0}]
        self.assertEqual(rapport_temps(t), {"mediane": 5.0, "pire": 30.0, "videos": 3})
        self.assertIsNone(rapport_temps([]))

    def test_attente_sur_tel(self):
        temps = {"video_s": 30, "conversion": 0.8, "analyse": 6.0}
        # La conversion ne compte pas : Safari lit la vidéo de l'iPhone telle quelle.
        self.assertEqual(attente_tel(temps, "tel", 2.5), {"facteur": 2.5, "par_s_video": 15.0, "video_type_s": 60.0, "attente_s": 900})
        self.assertIsNone(attente_tel(temps, "tel", None))  # facteur pas encore mesuré
        self.assertIsNone(attente_tel(temps, "serveur", 2.5))
        self.assertIsNone(attente_tel(None, "tel", 2.5))

    def test_durees_lisibles(self):
        self.assertEqual([duree(45), duree(60), duree(3706)], ["45 s", "1 min", "61 min 46 s"])

    def test_compte_rendu_du_temps(self):
        d = Path(tempfile.mkdtemp())
        t = {"video_s": 10, "analyse": 20.0, "pose": 6.0, "detection": 12.0}
        resultat = {
            "jeu": "essai", "score": 50.0, "composantes": {"vols": 0.5}, "videos": 1, "analysees": 1, "calcul_par_s_video": 20.0,
            "temps": t, "mode": "tel", "attente_tel": attente_tel(t, "tel", 3.0),
            "parties": [
                {"nom": "club", "composantes": {"vols": 0.5}, "score": 50.0, "temps": t,
                 "lignes": [{"id": "v1", "statut": "ok", "calcul_par_s": 20.0, "temps": t}]},
            ],
        }  # fmt: skip
        ecrire_md(resultat, d / "score.md", {"score": 40.0, "composantes": {}, "attente_tel": {"attente_s": 600}}, "essai")
        texte = (d / "score.md").read_text(encoding="utf-8")
        self.assertIn("attente estimée sur téléphone **60 min pour 1 min de vidéo**", texte)
        self.assertIn("Avant : 10 min.", texte)
        self.assertNotIn("médiane", texte)
        resultat["rapport_temps"] = {"mediane": 5.0, "pire": 30.0, "videos": 3}
        ecrire_md(resultat, d / "score.md", {"score": 40.0, "composantes": {}, "rapport_temps": {"mediane": 6.5, "pire": 9, "videos": 3}}, "essai")
        self.assertIn("médiane **5**, pire 30 (3 vidéo(s)) ; avant : médiane 6.5, pire 9", (d / "score.md").read_text(encoding="utf-8"))
        self.assertIn("| vidéos | s de vidéo | détection des personnes | pose | analyse dans l'appli (sans la conversion) |", texte)
        self.assertIn("| club v1 | 10 | 12 | 6 | 20 |", texte)
        self.assertNotIn("{", texte)  # le détail du temps par vidéo n'est pas recopié brut dans le tableau des vidéos
        resultat.update(attente_tel=None)
        ecrire_md(resultat, d / "score.md", None, "essai")
        self.assertIn("non estimée", (d / "score.md").read_text(encoding="utf-8"))
        resultat.update(mode="serveur")
        ecrire_md(resultat, d / "score.md", None, "essai")
        self.assertIn("Mode « serveur »", (d / "score.md").read_text(encoding="utf-8"))


class RelectureParDefaut(unittest.TestCase):
    def test_defaut_de_l_appli(self):
        # Même règle que rereadsFlights (src/analysis/flightReread.ts) : relecture par défaut avec rtmpose-humanart seulement.
        self.assertTrue(relit_les_vols("rtmpose-humanart", None))
        self.assertFalse(relit_les_vols("mediapipe", None))
        # Analyses rejugées sans --moteur : on ne sait pas comment elles ont été faites.
        self.assertIsNone(relit_les_vols(None, None))

    def test_forcee_ou_coupee(self):
        self.assertFalse(relit_les_vols("rtmpose-humanart", "off"))
        self.assertTrue(relit_les_vols("rtmpose", "on"))


if __name__ == "__main__":
    unittest.main()
