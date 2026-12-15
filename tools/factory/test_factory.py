"""Tests de la factory : bloc de réglages, règle de décision, file, ligne de score, état hors du dépôt (stdlib seule)."""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import factory  # noqa: E402
import suivi  # noqa: E402

BASE = {"suivi": 0.70, "pas_autre": 0.88, "vols": 0.76, "tours": 0.45, "figures": 0.27, "temps_vol": 0.17}


def score(points: float, **composantes: float) -> dict:
    return {"score": points, "composantes": {**BASE, **composantes}, "videos": 17, "analysees": 17, "calcul_par_s_video": 20.6}


def chrono(points: float, mediane: float, pire: float = 40.0, **composantes: float) -> dict:
    lignes = [{"id": f"t{i}", "temps": {"analyse": x}} for i, x in enumerate((mediane - 1, mediane, pire))]
    rapport = {"mediane": mediane, "pire": pire, "videos": 3}
    return {**score(points, **composantes), "rapport_temps": rapport, "parties": [{"nom": "club", "lignes": lignes}]}


def issue(numero: int, corps: str, *labels: str) -> dict:
    return {"number": numero, "title": f"essai {numero}", "body": corps, "labels": [{"name": l} for l in labels]}


BLOC = "Contexte.\n\n```factory\nbranche: factory/choix-sauteur-aqa  # le code\nmoteur: rtmpose-humanart\nrelecture: non\n```\n"


class LireSpec(unittest.TestCase):
    def test_bloc_complet(self):
        self.assertEqual(
            factory.lire_spec(BLOC), {"branche": "factory/choix-sauteur-aqa", "moteur": "rtmpose-humanart", "relecture": False, "mode": "tel", "but": "justesse"}
        )

    def test_defauts(self):
        self.assertEqual(factory.lire_spec("```factory\n```"), {"branche": "main", "moteur": "rtmpose-humanart", "relecture": True, "mode": "tel", "but": "justesse"})

    def test_mode(self):
        self.assertEqual(factory.lire_spec("```factory\nmode: Serveur\n```")["mode"], "serveur")
        with self.assertRaises(ValueError):
            factory.lire_spec("```factory\nmode: cloud\n```")

    def test_but(self):
        self.assertEqual(factory.lire_spec("```factory\nbut: Vitesse\n```")["but"], "vitesse")
        with self.assertRaises(ValueError):
            factory.lire_spec("```factory\nbut: rapide\n```")

    def test_minutes(self):
        self.assertEqual([factory.en_minutes(x) for x in (45, 60, 90, 3706)], ["45 s", "1 min", "90 s", "62 min"])

    def test_sans_bloc(self):
        self.assertIsNone(factory.lire_spec("rien ici"))
        self.assertIsNone(factory.lire_spec(None))

    def test_refuse_ce_qui_passerait_sur_une_ligne_de_commande(self):
        for ligne in ("branche: x; rm -rf /", "branche: --upload-pack=x", "moteur: a b", "branche: ../x", "relecture: peut-être", "cible: x"):
            with self.subTest(ligne=ligne), self.assertRaises(ValueError):
                factory.lire_spec(f"```factory\n{ligne}\n```")


class Decider(unittest.TestCase):
    def test_retenue_a_deux_points(self):
        d = factory.decider(score(57.1), score(55.1))
        self.assertTrue(d["retenue"])
        self.assertEqual(d["ecart"], 2.0)

    def test_gain_trop_petit(self):
        d = factory.decider(score(56.9), score(55.1))
        self.assertFalse(d["retenue"])
        self.assertIn("< 2", d["raison"])

    def test_recul_d_une_composante(self):
        d = factory.decider(score(60.0, tours=0.39), score(55.1))
        self.assertFalse(d["retenue"])
        self.assertEqual([r["composante"] for r in d["reculs"]], ["tours"])

    def test_recul_tolere_jusqu_a_0_05(self):
        self.assertTrue(factory.decider(score(60.0, tours=0.40), score(55.1))["retenue"])

    def test_composante_disparue_compte_comme_recul(self):
        nouveau = score(60.0)
        del nouveau["composantes"]["figures"]
        d = factory.decider(nouveau, score(55.1))
        self.assertFalse(d["retenue"])
        self.assertEqual(d["reculs"][0]["apres"], None)

    def test_premiere_mesure(self):
        self.assertTrue(factory.decider(score(30.0), None)["retenue"])

    def test_jeu_different_pas_comparable(self):
        nouveau, contre = score(60.0), score(55.1)
        nouveau["jeu"], contre["jeu"] = "banc-2026-12-10-sauteurs", "banc-2026-12-10"
        d = factory.decider(nouveau, contre)
        self.assertFalse(d["retenue"])
        self.assertIn("pas comparable", d["raison"])


class Temps(unittest.TestCase):
    """Le temps de calcul dans la règle (#50) : médiane du rapport temps d'analyse / durée de la vidéo."""

    def test_ralentir_de_plus_de_20_pour_cent_n_est_pas_retenu(self):
        d = factory.decider(chrono(60.0, 24.2), chrono(55.0, 20.0))
        self.assertFalse(d["retenue"])
        self.assertIn("+21.0 %", d["raison"])
        self.assertTrue(factory.decider(chrono(60.0, 24.0), chrono(55.0, 20.0))["retenue"])  # 20 % juste

    def test_sans_mesure_la_regle_des_points_reste_seule(self):
        d = factory.decider(chrono(60.0, 24.2), score(55.0))
        self.assertTrue(d["retenue"])
        self.assertIsNone(d["variation_temps"])
        self.assertIn("non comparé", d["raison"])

    def test_vitesse(self):
        contre = chrono(55.0, 20.0)
        cas = [
            (chrono(54.5, 16.0), True),  # 20 % et 0,5 point juste
            (chrono(54.4, 10.0), False),  # perd trop
            (chrono(55.0, 16.1), False),  # pas assez rapide
            (chrono(60.0, 20.0), False),  # gagne des points, n'accélère pas
            (chrono(55.0, 10.0, tours=0.39), False),  # une composante recule
            (score(55.0), False),  # temps inconnu
        ]
        for nouveau, retenue in cas:
            with self.subTest(nouveau=nouveau):
                self.assertEqual(factory.decider(nouveau, contre, but="vitesse")["retenue"], retenue)
        self.assertFalse(factory.decider(chrono(54.5, 16.0), contre)["retenue"])  # sans `but: vitesse`, la règle ordinaire

    def test_seules_les_videos_communes_sont_comparees(self):
        # Le dernier retenu n'avait pas fini deux vidéos lentes : les analyser n'est pas un ralentissement.
        contre, nouveau = chrono(55.0, 20.0), chrono(60.0, 20.0)
        nouveau["parties"][0]["lignes"] += [{"id": f"lente{i}", "temps": {"analyse": 90.0}} for i in range(4)]
        self.assertEqual(factory.variation_temps(nouveau, contre), 0)
        self.assertTrue(factory.decider(nouveau, contre)["retenue"])
        contre["parties"][0]["lignes"] = []
        self.assertIsNone(factory.variation_temps(nouveau, contre))

    def test_perte_comptee_contre_le_meilleur_score(self):
        contre = chrono(54.5, 20.0)  # déjà 0,5 point sous le meilleur
        self.assertTrue(factory.decider(chrono(54.5, 16.0), contre, but="vitesse", meilleur=55.0)["retenue"])
        d = factory.decider(chrono(54.4, 10.0), contre, but="vitesse", meilleur=55.0)
        self.assertFalse(d["retenue"])
        self.assertIn("perte de 0.6 point(s) sur le meilleur score (55.0)", d["raison"])
        # La règle ordinaire, elle, reste contre le dernier retenu.
        self.assertTrue(factory.decider(chrono(56.5, 20.0), contre, meilleur=55.0)["retenue"])

    def test_rapport_recalcule_d_un_banc_d_avant(self):
        lignes = [{"id": f"t{x:g}", "temps": {"analyse": x}} for x in (10.0, 30.0)] + [{"id": "t0", "statut": "échec"}]
        ancien = {"parties": [{"nom": "club", "lignes": lignes}, {"nom": "aqa", "lignes": [{"id": "t10", "temps": {"analyse": 14.0}}]}]}
        self.assertEqual(factory.rapport_temps(ancien), {"mediane": 14.0, "pire": 30.0, "videos": 3})
        self.assertIsNone(factory.rapport_temps({"parties": [{"lignes": [{"statut": "ok"}]}]}))
        self.assertIsNone(factory.rapport_temps(None))


class File(unittest.TestCase):
    def test_tri_et_filtre(self):
        pretes, signalees = factory.candidates(
            [
                issue(15, BLOC, "factory", "claude:ok"),
                issue(14, BLOC, "factory", "claude:ok"),
                issue(16, BLOC, "factory"),  # pas encore confiée
                issue(17, BLOC, "factory", "claude:ok", "statut:à-valider"),  # déjà rapportée
                issue(18, "pas de bloc", "factory", "claude:ok"),
                issue(19, "```factory\nrelecture: bof\n```", "factory", "claude:ok"),
            ]
        )
        self.assertEqual([p["issue"] for p in pretes], [14, 15])
        self.assertEqual([s["issue"] for s in signalees], [18, 19])


class LigneScore(unittest.TestCase):
    def resultat(self, **plus):
        return {
            "issue": 14,
            "commit": "0123456789abcdef",
            "nuit": "2026-12-11",
            "moteur": "rtmpose-humanart",
            "relecture": True,
            "duree_min": 118,
            "memoire_go": 3.2,
            "score": score(57.1),
            "contre": {"score": 55.1, "composantes": BASE, "issue": None},
            "decision": factory.decider(score(57.1), score(55.1)),
            **plus,
        }

    def test_contenu(self):
        texte = factory.ligne_score(self.resultat())
        self.assertIn("**57.1/100** contre 55.1", texte)
        self.assertIn("écart +2.0", texte)
        self.assertIn("**retenue**", texte)
        self.assertIn("`0123456`", texte)
        self.assertIn("| tours | 0.450 | 0.450 |", texte)
        self.assertNotIn("ne contient pas le dernier retenu", texte)

    def test_avertit_hors_lignee(self):
        self.assertIn("ne contient pas le dernier retenu", factory.ligne_score(self.resultat(hors_lignee=True)))

    def test_contre_la_prod(self):
        prod = factory.contre_prod(score(57.1), {**score(29.2), "jeu": None})
        texte = factory.ligne_score(self.resultat(prod=prod))
        self.assertIn("**+27.9**", texte)
        self.assertIn("| composante | mesure | dernier retenu | prod |", texte)
        self.assertIn("| tours | 0.450 | 0.450 | 0.450 |", texte)
        self.assertIn("+27.9 contre la prod (29.2)", factory.resume(self.resultat(prod=prod)))
        self.assertIn("+2.0 contre le dernier retenu (55.1)", factory.resume(self.resultat(prod=prod)))

    def test_rapport_de_temps(self):
        contre = {"score": 55.1, "composantes": BASE, "issue": 42, "rapport_temps": {"mediane": 25.7, "pire": 31.8, "videos": 17}}
        texte = factory.ligne_score(self.resultat(score=chrono(57.1, 23.0), contre=contre, prod=factory.contre_prod(score(57.1), score(29.2))))
        self.assertIn("cette expérience 23 (pire 40), dernier retenu 25.7 (pire 31.8), prod non mesuré", texte)
        self.assertIn("pas sur iPhone", texte)
        self.assertNotIn("iPhone", factory.ligne_score(self.resultat()))

    def test_prod_sur_un_autre_jeu_sans_ecart(self):
        prod = factory.contre_prod({**score(57.1), "jeu": "b"}, {**score(29.2), "jeu": "a"})
        self.assertIsNone(prod["ecart"])
        self.assertIn("autre jeu", factory.ligne_score(self.resultat(prod=prod)))
        self.assertIn("autre jeu", factory.resume(self.resultat(prod=prod)))

    def test_sans_prod_rien_ne_change(self):
        self.assertIsNone(factory.contre_prod(score(57.1), None))
        texte = factory.ligne_score(self.resultat(prod=None))
        self.assertNotIn("prod", texte)

    def test_rien_de_prive(self):
        # Le fork est public : ni chemin, ni id de vidéo dans le commentaire.
        texte = factory.ligne_score(self.resultat(sortie="C:\\donnees\\nuit"))
        self.assertNotIn("C:\\", texte)
        self.assertNotRegex(texte, r"\b[va]\d{3}\b")


class Creneaux(unittest.TestCase):
    """Décision du 11/12 (#24) : en semaine 18 h-8 h le lendemain, du vendredi 18 h au lundi 8 h en continu."""

    def situer(self, texte: str, reglage=None) -> dict:
        return factory.creneau(datetime.fromisoformat(texte), reglage)

    def test_soir_de_semaine(self):
        c = self.situer("2026-12-15T22:00")  # mardi
        self.assertTrue(c["en_cours"])
        self.assertEqual((c["debut"], c["fin"]), (datetime(2026, 12, 15, 18), datetime(2026, 12, 16, 8)))
        self.assertEqual(c["bilans"], [])

    def test_matin_avant_la_fin(self):
        c = self.situer("2026-12-16T07:59")  # mercredi matin : le créneau de mardi
        self.assertEqual((c["en_cours"], c["debut"]), (True, datetime(2026, 12, 15, 18)))

    def test_journee_hors_creneau(self):
        c = self.situer("2026-12-16T08:00")  # mercredi 8 h : fini, le prochain est mercredi 18 h
        self.assertFalse(c["en_cours"])
        self.assertEqual(c["debut"], datetime(2026, 12, 16, 18))

    def test_week_end_continu(self):
        for moment in ("2026-12-11T18:00", "2026-12-12T13:00", "2026-12-13T08:30", "2026-12-14T07:59"):
            c = self.situer(moment)
            self.assertTrue(c["en_cours"], moment)
            self.assertEqual((c["debut"], c["fin"]), (datetime(2026, 12, 11, 18), datetime(2026, 12, 14, 8)), moment)
            self.assertEqual(c["bilans"], [datetime(2026, 12, 12, 8), datetime(2026, 12, 13, 8)])

    def test_lundi(self):
        self.assertFalse(self.situer("2026-12-14T08:00")["en_cours"])
        c = self.situer("2026-12-14T18:30")
        self.assertEqual((c["debut"], c["fin"]), (datetime(2026, 12, 14, 18), datetime(2026, 12, 15, 8)))

    def test_vendredi_journee_attend_le_soir(self):
        c = self.situer("2026-12-11T09:00")
        self.assertEqual((c["en_cours"], c["debut"], c["fin"]), (False, datetime(2026, 12, 11, 18), datetime(2026, 12, 14, 8)))

    def test_sans_week_end_continu(self):
        reglage = {"week_end_continu": False}
        self.assertFalse(self.situer("2026-12-12T13:00", reglage)["en_cours"])
        self.assertEqual(self.situer("2026-12-12T13:00", reglage)["debut"], datetime(2026, 12, 14, 18))
        self.assertEqual(self.situer("2026-12-11T20:00", reglage)["fin"], datetime(2026, 12, 12, 8))

    def test_changement_d_heure(self):
        # Nuit du passage à l'heure d'été (dimanche 29/03/2026, puis lundi) : heures locales, pas de décalage.
        c = self.situer("2026-03-30T23:00")
        self.assertEqual(c["fin"], datetime(2026, 3, 31, 8))

    def test_reglage_de_la_config(self):
        self.assertEqual(factory.reglage_creneaux({"creneaux": {"debut": "19:30"}})["fin"], "08:00")
        with self.assertRaises(ValueError):
            factory.reglage_creneaux({"creneaux": {"debut": "07:00", "fin": "08:00"}})
        with self.assertRaises(ValueError):
            factory.reglage_creneaux({"creneaux": {"debut": "18h"}})


def effacer(dossier: Path) -> None:
    # Les objets git sont en lecture seule sous Windows.
    shutil.rmtree(dossier, onerror=lambda f, p, _: (os.chmod(p, stat.S_IWRITE), f(p)))


class Etat(unittest.TestCase):
    def setUp(self):
        self.dossier = Path(tempfile.mkdtemp())
        self.addCleanup(effacer, self.dossier)
        initial = self.dossier / "initial.json"
        initial.write_text(json.dumps(score(55.1)), encoding="utf-8")
        cfg = self.dossier / "config.json"
        cfg.write_text(
            json.dumps({"depot": "o/r", "donnees": str(self.dossier / "donnees"), "champion_initial": str(initial)}), encoding="utf-8"
        )
        self.config = factory.lire_config(cfg)

    def fin(
        self, points: float, issue_n: int, commit: str, ecrire: bool = True, hors: str | None = None, jeu: dict | None = None, poste: bool = False,
        but: str = "justesse",
    ) -> Path:
        sortie = self.dossier / f"banc-{issue_n}-{commit}"
        sortie.mkdir()
        if ecrire:
            (sortie / "score.json").write_text(json.dumps({**score(points), **(jeu or {})}), encoding="utf-8")
        a = Namespace(
            issue=issue_n,
            titre=f"essai {issue_n}",
            sortie=sortie,
            commit=commit,
            nuit="2026-12-11",
            duree_min=100,
            memoire_go=3.0,
            moteur="rtmpose-humanart",
            relecture=True,
            but=but,
            contient_champion=False,
            hors_experience=hors,
            poste=poste,
        )
        with mock.patch("builtins.print"), mock.patch.object(factory, "gh", lambda *a, **k: ""):
            factory.cmd_fin(self.config, a)
        return sortie

    def test_retenue_devient_le_dernier_retenu(self):
        self.fin(58.0, 14, "aaa")
        champ = factory.champion(self.config)
        self.assertEqual((champ["issue"], champ["commit"]), (14, "aaa"))
        # La suivante est jugée contre celle-ci, pas contre le départ.
        sortie = self.fin(59.0, 15, "bbb")
        r = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
        self.assertEqual(r["contre"]["score"], 58.0)
        self.assertFalse(r["decision"]["retenue"])
        self.assertTrue(r["hors_lignee"])
        self.assertEqual(factory.champion(self.config)["issue"], 14)

    def test_vitesse_jugee_sur_le_temps(self):
        self.fin(58.0, 14, "aaa", jeu=chrono(58.0, 20.0))
        sortie = self.fin(57.8, 15, "bbb", jeu=chrono(57.8, 15.0), but="vitesse")
        resultat = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
        self.assertTrue(resultat["decision"]["retenue"])
        self.assertEqual((resultat["but"], resultat["decision"]["variation_temps"]), ("vitesse", -25.0))
        self.assertEqual(resultat["contre"]["rapport_temps"]["mediane"], 20.0)
        self.assertEqual(factory.champion(self.config)["issue"], 15)

    def test_pertes_de_vitesse_non_cumulees(self):
        self.fin(58.0, 14, "aaa", jeu=chrono(58.0, 20.0))
        self.fin(57.5, 15, "bbb", jeu=chrono(57.5, 15.0), but="vitesse")
        champ = factory.champion(self.config)
        self.assertEqual((champ["issue"], champ["meilleur"]), (15, 58.0))
        self.fin(57.4, 16, "ccc", jeu=chrono(57.4, 10.0), but="vitesse")  # -0,1 sur le dernier, -0,6 sur le meilleur
        self.assertEqual(factory.champion(self.config)["issue"], 15)
        self.fin(60.0, 17, "ddd", jeu=chrono(60.0, 15.0))
        self.assertEqual(factory.champion(self.config)["meilleur"], 60.0)

    def test_champion_d_avant_sans_meilleur(self):
        self.fin(58.0, 14, "aaa", jeu=chrono(58.0, 20.0))
        fichier = self.config["donnees"] / "champion.json"
        etat = json.loads(fichier.read_text(encoding="utf-8"))
        del etat["meilleur"]
        fichier.write_text(json.dumps(etat), encoding="utf-8")
        self.fin(57.5, 15, "bbb", jeu=chrono(57.5, 15.0), but="vitesse")
        self.assertEqual(factory.champion(self.config)["meilleur"], 58.0)

    def test_but_de_l_issue_transmis_au_verdict(self):
        # nuit.ps1 relaie les réglages de `file` à `fin` : sans lui, une expérience de vitesse serait jugée sur les points.
        self.assertIn("'--but', $suivante.but", (Path(factory.__file__).parent / "nuit.ps1").read_text(encoding="utf-8-sig"))

    def test_prod_affichee_jamais_decisive(self):
        prod = self.dossier / "prod.json"
        prod.write_text(json.dumps(score(29.2)), encoding="utf-8")
        self.config["prod"] = str(prod)
        sortie = self.fin(56.0, 14, "fff")
        r = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
        self.assertEqual(r["prod"]["ecart"], 26.8)
        # +26,8 sur la prod mais +0,9 sur le dernier retenu : non retenue.
        self.assertFalse(r["decision"]["retenue"])

    def test_prod_illisible_ne_bloque_pas(self):
        for contenu in ("pas du json", json.dumps({"autre": 1})):
            with self.subTest(contenu=contenu):
                prod = self.dossier / "prod.json"
                prod.write_text(contenu, encoding="utf-8")
                self.config["prod"] = str(prod)
                with mock.patch("sys.stderr"):
                    sortie = self.fin(56.0, 14, f"g{len(contenu)}")
                r = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
                self.assertIsNone(r["prod"])

    def test_sans_score_repasse_une_fois_puis_echec(self):
        sortie = self.fin(0, 14, "ccc", ecrire=False)
        r = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
        self.assertIn("hors_experience", r)
        self.assertFalse((self.config["donnees"] / "faits.json").exists())
        (sortie / "resultat.json").unlink()
        sortie.rename(sortie.with_name("banc-14-ccc-1"))
        sortie = self.fin(0, 14, "ccc", ecrire=False)
        r = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
        self.assertIn("deux bancs", r["echec"])
        faits = json.loads((self.config["donnees"] / "faits.json").read_text(encoding="utf-8"))
        self.assertIn("14@ccc", faits)

    def test_cause_hors_experience_ni_rapportee_ni_faite(self):
        sortie = self.fin(0, 14, "ddd", ecrire=False, hors="banc arrêté à 07:30, créneau dépassé")
        r = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
        self.assertIn("créneau", r["hors_experience"])
        self.assertFalse((self.config["donnees"] / "faits.json").exists())
        self.assertFalse((self.config["donnees"] / "a-rapporter.json").exists())

    def test_cause_du_poste_jamais_rangee_en_echec(self):
        # Mémoire manquante plusieurs nuits de suite (factory photo en parallèle, #22) : l'expérience repasse encore.
        for n in range(factory.POSTE_MAX):
            sortie = self.fin(0, 14, "ppp", ecrire=False, hors="banc arrêté, mémoire libre sous 1.5 Go", poste=True)
            r = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
            self.assertIn("mémoire", r["hors_experience"])
            sortie.rename(sortie.with_name(f"banc-14-ppp-{n}"))
        self.assertFalse((self.config["donnees"] / "faits.json").exists())
        self.assertFalse((self.config["donnees"] / "essais.json").exists())

    def test_cause_du_poste_durable_finit_en_cas_ordinaire(self):
        # Au-delà de POSTE_MAX nuits, la cause n'exempte plus : deux essais comptés, puis l'échec rapporté.
        for n in range(factory.POSTE_MAX + 2):
            sortie = self.fin(0, 14, "rrr", ecrire=False, hors="banc arrêté, mémoire libre sous 1.5 Go", poste=True)
            sortie.rename(sortie.with_name(f"banc-14-rrr-{n}"))
        faits = json.loads((self.config["donnees"] / "faits.json").read_text(encoding="utf-8"))
        self.assertIn("14@rrr", faits)

    def test_analyse_coupee_sous_charge_ni_verdict_ni_retenue(self):
        # Un score existe, mais des vidéos n'ont pas été analysées sous la charge du poste : pas de verdict.
        sortie = self.fin(70.0, 14, "qqq", hors="2 vidéo(s) non analysée(s), processeur à 95 %", poste=True)
        r = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
        self.assertIn("processeur", r["hors_experience"])
        self.assertNotIn("decision", r)
        self.assertFalse((self.config["donnees"] / "champion.json").exists())

    def test_dernier_retenu_illisible_jamais_retenu(self):
        Path(self.config["champion_initial"]).unlink()
        sortie = self.fin(40.0, 14, "eee")
        r = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
        self.assertIn("illisible", r["hors_experience"])
        self.assertFalse((self.config["donnees"] / "champion.json").exists())
        with mock.patch("builtins.print"), self.assertRaises(SystemExit):
            factory.cmd_file(self.config)

    def test_commentaire_ecrit_une_seule_fois(self):
        self.fin(58.0, 14, "aaa")
        commentaires = []

        def gh(*args, entree=None):
            if args[1] == "comment":
                commentaires.append(args)
            elif args[1] == "edit" and len(commentaires) == 1 and not getattr(gh, "repris", False):
                gh.repris = True
                raise RuntimeError("label refusé")
            return ""

        with mock.patch.object(factory, "gh", gh), mock.patch("builtins.print"):
            factory.cmd_rapport(self.config)
            factory.cmd_rapport(self.config)
        self.assertEqual(len(commentaires), 1)
        self.assertEqual(json.loads((self.config["donnees"] / "a-rapporter.json").read_text(encoding="utf-8")), [])

    def test_rapport_garde_ce_qui_echoue(self):
        self.fin(58.0, 14, "aaa")
        self.fin(50.0, 15, "bbb")
        appels = []

        def gh(*args, entree=None):
            appels.append(args)
            if args[2] == "15":
                raise RuntimeError("réseau")
            return ""

        with mock.patch.object(factory, "gh", gh), mock.patch("builtins.print"):
            factory.cmd_rapport(self.config)
        restants = json.loads((self.config["donnees"] / "a-rapporter.json").read_text(encoding="utf-8"))
        self.assertEqual(len(restants), 1)
        self.assertIn("banc-15-bbb", restants[0])
        self.assertIn(("issue", "edit", "14", "-R", "o/r", "--add-label", "statut:à-valider", "--remove-label", "statut:en-cours"), appels)



JEU = {"jeu": "banc-2026-12-10-sauteurs", "poids": {"suivi": 0.2, "vols": 0.25}}


class Suivi(unittest.TestCase):
    """Le suivi au format photo-factory (#20) : plus haut = mieux, rien de local, jamais dans le fork public."""

    def test_probleme_le_jeu_et_ses_poids(self):
        self.assertEqual(suivi.probleme({**score(50), **JEU}), suivi.probleme({**score(60), **JEU}))
        self.assertNotEqual(suivi.probleme(JEU), suivi.probleme({**JEU, "jeu": "banc-2027-01-05"}))
        self.assertNotEqual(suivi.probleme(JEU), suivi.probleme({**JEU, "poids": {"suivi": 0.3, "vols": 0.25}}))
        self.assertRegex(suivi.probleme(JEU), r"^[0-9a-f]{12}$")

    def test_classement_plus_haut_en_tete(self):
        h = suivi.probleme(JEU)
        mesures = [
            suivi.mesure("prod", "mediapipe", "prod", {**score(29.2), **JEU}, "2026-12-10T10:00:00Z"),
            suivi.mesure("#15", "3e8852e", "choix | sauteur", {**score(55.0), **JEU}, "2026-12-11T03:00:00Z"),
            suivi.mesure("retenu", "rtmpose-humanart", "départ", {**score(52.4), **JEU}, "2026-12-10T11:00:00Z"),
            suivi.mesure("#9", "abcdef0", "autre jeu", {**score(70.0), "jeu": "ancien", "poids": {}}, "2026-12-01T00:00:00Z"),
            suivi.echec("#16", "1234567", "cassée", "2026-12-11T05:00:00Z", "pas de score"),
        ]
        md = suivi.leaderboard(mesures, h)
        self.assertIn(f"problem `{h}`. Higher is better", md)
        self.assertIn("1 score lines at other hashes not shown", md)
        lignes = [l for l in md.splitlines() if l.startswith("| ") and l[2].isdigit()]
        self.assertEqual([l.split(" | ")[1] for l in lignes], ["#15/3e8852e", "retenu/rtmpose-humanart", "prod/mediapipe"])
        self.assertIn("choix / sauteur", lignes[0])  # un « | » du titre ne casse pas le tableau
        # Le collecteur de la page lit ces colonnes-là.
        entete = next(l for l in md.splitlines() if l.startswith("| #"))
        for col in ("#", "model", "what", "value", "at"):
            self.assertIn(f" {col} |", entete)

    def test_temps_et_mode_au_classement(self):
        # #25 : le mode, le calcul par seconde de vidéo et l'attente sur tel, à côté du score, sans changer l'ordre.
        h = suivi.probleme(JEU)
        lent = {**score(55.0), **JEU, "mode": "tel", "temps": {"video_s": 30, "analyse": 20.6}, "attente_tel": {"attente_s": 3708}}
        mesures = [
            suivi.mesure("#15", "3e8852e", "lent", lent, "2026-12-11T03:00:00Z"),
            suivi.mesure("prod", "mediapipe", "prod", {**score(29.2), **JEU, "calcul_par_s_video": 5.8}, "2026-12-10T10:00:00Z"),
        ]
        self.assertEqual((mesures[0]["mode"], mesures[0]["compute_per_s"], mesures[0]["phone_wait_s"]), ("tel", 20.6, 3708))
        self.assertEqual(mesures[0]["groups"]["temps"], {"video_s": 30, "analyse": 20.6})
        self.assertIsNone(mesures[1]["phone_wait_s"])  # facteur pas encore mesuré
        md = suivi.leaderboard(mesures, h)
        entete = next(l for l in md.splitlines() if l.startswith("| #"))
        self.assertIn(" mode | calcul s/s vidéo | attente tel 1 min (s) | n |", entete)
        lignes = [l for l in md.splitlines() if l.startswith("| ") and l[2].isdigit()]
        self.assertIn("| tel | 20.6 | 3708 | 17 |", lignes[0])
        self.assertIn("| tel | 5.8 |  | 17 |", lignes[1])
        self.assertEqual(len(entete.split("|")), len(lignes[0].split("|")))

    def test_aucun_chemin_local(self):
        for texte in (r"banc non lancé : C:\trampovision-data\banc\x.json absent", "lu dans /home/x/jeu.json", r"\\nas\partage\v.mp4"):
            with self.subTest(texte=texte):
                propre = suivi.sans_chemin(texte)
                self.assertIn("<chemin>", propre)
                self.assertNotRegex(propre, r"trampovision-data|/home/|nas")
        self.assertEqual(suivi.sans_chemin("gain +2.5 points, 17/17 vidéos"), "gain +2.5 points, 17/17 vidéos")
        # Un dossier avec une espace (nom d'utilisateur) est masqué en entier ; une URL n'est pas un chemin.
        self.assertEqual(suivi.sans_chemin(r"banc non lancé : C:\Users\Jean Dupont\x.json absent"), "banc non lancé : <chemin>")
        self.assertEqual(suivi.sans_chemin("voir https://github.com/o/r/issues/1"), "voir https://github.com/o/r/issues/1")


class Publication(unittest.TestCase):
    fin = Etat.fin  # pas de sous-classe : les tests d'Etat ne repassent pas avec ce jeu

    def setUp(self):
        Etat.setUp(self)
        Path(self.config["champion_initial"]).write_text(json.dumps({**score(52.4), **JEU}), encoding="utf-8")
        prod = self.dossier / "prod.json"
        prod.write_text(json.dumps({**score(29.2), **JEU}), encoding="utf-8")
        self.config["prod"] = str(prod)

    def fin_jeu(self, points: float, issue_n: int, commit: str) -> Path:
        return self.fin(points, issue_n, commit, jeu=JEU)

    def test_temps_de_l_experience_jusqu_au_classement(self):
        # #25 : le temps et le mode du banc passent par le résultat de la nuit jusqu'à l'issue et au classement.
        temps = {"mode": "tel", "temps": {"video_s": 334, "analyse": 20.6}, "attente_tel": {"attente_s": 3708, "video_type_s": 60.0}}
        sortie = self.fin(58.0, 14, "a" * 40, jeu={**JEU, **temps})
        resultat = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
        self.assertEqual({k: resultat["score"][k] for k in temps}, temps)
        self.assertIn("mode tel (attente estimée sur tel : 62 min pour 1 min de vidéo)", factory.ligne_score(resultat))
        md = factory.fichiers_suivi(self.config)["tester/leaderboard.md"]
        self.assertIn("| tel | 20.6 | 3708 |", md)

    def test_reperes_et_dernier_retenu(self):
        fichiers = factory.fichiers_suivi(self.config)
        md = fichiers["tester/leaderboard.md"]
        self.assertIn(f"problem `{suivi.probleme(JEU)}`", md)
        self.assertIn("| 1 | retenu/rtmpose-humanart | dernier retenu avant la factory (rtmpose-humanart + relecture) : dernier retenu | 52.4 |", md)
        self.assertIn("| 2 | prod/mediapipe |", md)
        self.assertEqual(len(fichiers["tester/scores.jsonl"].splitlines()), 2)
        self.assertIsNone(fichiers["clock/stopped"])

    def test_experience_retenue_et_journal(self):
        self.fin_jeu(58.0, 14, "a" * 40)
        self.fin_jeu(57.0, 15, "b" * 40)
        fichiers = factory.fichiers_suivi(self.config)
        md = fichiers["tester/leaderboard.md"]
        self.assertIn("| 1 | #14/aaaaaaa | essai 14 : dernier retenu | 58 |", md)
        self.assertIn("| 2 | #15/bbbbbbb | essai 15 | 57 |", md)
        self.assertIn("retenu avant la factory", md)
        self.assertNotIn("avant la factory (rtmpose-humanart + relecture) : dernier retenu", md)
        journal = [json.loads(l) for l in fichiers["clock/log.jsonl"].splitlines()]
        self.assertEqual([(j["run"], j["experiment"], j["outcome"]) for j in journal], [("banc", "#14", "retenue"), ("banc", "#15", "non retenue")])
        self.assertEqual(journal[0]["duration_s"], 6000)
        tout = "".join(v or "" for v in fichiers.values())
        self.assertNotIn(str(self.dossier), tout)
        self.assertNotIn(str(self.dossier).replace("\\", "\\\\"), tout)

    def test_banc_qui_repasse_au_journal(self):
        self.fin(0, 14, "ccc", ecrire=False, hors=r"banc non lancé : C:\x\y.json")
        journal = factory.fichiers_suivi(self.config)["clock/log.jsonl"]
        self.assertIn('"outcome": "repasse"', journal)
        self.assertNotIn(r"C:\\x", journal)

    def test_arret_publie_stopped(self):
        (self.config["donnees"] / "arret").write_text("", encoding="utf-8")
        self.assertIn("suspendue", factory.fichiers_suivi(self.config)["clock/stopped"])

    def test_jamais_dans_le_fork_public(self):
        for depot in ("O/R", "https://github.com/o/r.git", "o/r.git"):
            with self.subTest(depot=depot), self.assertRaises(SystemExit):
                self.config["publication"] = depot
                factory.cmd_publier(self.config, Namespace(nuit_debut=None, bilan=None, sans_pousser=False))

    def publication(self) -> tuple[Path, Path]:
        """Un dépôt « distant » nu et son clone, comme le clone de publication du serveur."""
        origine = self.dossier / "origine.git"
        subprocess.run(["git", "init", "--quiet", "--bare", "--initial-branch=main", str(origine)], check=True)
        clone = self.dossier / "clone"
        subprocess.run(["git", "clone", "--quiet", str(origine), str(clone)], check=True, capture_output=True)
        # L'origine du clone dit le dépôt : on la nomme comme sur GitHub, en gardant le dossier local derrière.
        subprocess.run(["git", "-C", str(clone), "remote", "set-url", "origin", "https://github.com/o/trampovision-factory.git"], check=True)
        subprocess.run(["git", "-C", str(clone), "config", f"url.{origine.as_posix()}.insteadOf", "https://github.com/o/trampovision-factory.git"], check=True)
        self.config.update({"publication": "o/trampovision-factory", "publication_clone": str(clone)})
        return origine, clone

    def publier(self, prive: bool = True, **a) -> None:
        identite = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        args = Namespace(**{"nuit_debut": None, "bilan": None, "sans_pousser": False, **a})
        gh = lambda *x, **k: json.dumps({"isPrivate": prive})  # noqa: E731
        with mock.patch.dict(os.environ, identite), mock.patch.object(factory, "gh", gh), mock.patch("builtins.print"):
            factory.cmd_publier(self.config, args)

    def test_depot_public_refuse(self):
        origine, _ = self.publication()
        with self.assertRaises(SystemExit):
            self.publier(prive=False)
        self.assertEqual(subprocess.run(["git", "-C", str(origine), "branch"], capture_output=True, text=True).stdout, "")

    def test_clone_d_un_autre_depot_refuse(self):
        self.publication()
        self.config["publication"] = "o/autre"
        with self.assertRaises(SystemExit):
            self.publier()

    def test_essai_ne_note_pas_de_nuit(self):
        self.publication()
        self.publier(nuit_debut="2026-12-11T01:00:00+01:00", bilan="essai", sans_pousser=True)
        self.assertFalse((self.config["donnees"] / factory.JOURNAL).exists())

    def test_clone_sale_repris(self):
        origine, clone = self.publication()
        self.publier(bilan="premier")
        (clone / "tester" / "leaderboard.md").write_text("abîmé", encoding="utf-8")
        (clone / "reste.txt").write_text("x", encoding="utf-8")
        subprocess.run(["git", "-C", str(clone), "add", "-A"], check=True)
        self.publier(bilan="second")
        arbre = subprocess.run(["git", "-C", str(origine), "ls-tree", "-r", "--name-only", "main"], capture_output=True, text=True, check=True)
        self.assertNotIn("reste.txt", arbre.stdout)
        self.assertIn("problem `", (clone / "tester" / "leaderboard.md").read_text(encoding="utf-8"))

    def test_nuit_notee_meme_si_github_injoignable(self):
        self.publication()

        def gh(*x, **k):
            raise RuntimeError("réseau")

        a = Namespace(nuit_debut="2026-12-11T01:00:00+01:00", bilan="nuit", sans_pousser=False)
        with mock.patch.object(factory, "gh", gh), self.assertRaises(RuntimeError):
            factory.cmd_publier(self.config, a)
        journal = (self.config["donnees"] / factory.JOURNAL).read_text(encoding="utf-8")
        self.assertIn('"run": "nuit"', journal)

    def test_commande_qui_ne_repond_pas(self):
        with self.assertRaises(TimeoutError):
            factory.lancer([sys.executable, "-c", "import time; time.sleep(30)"], delai=1)
        code, sortie, _ = factory.lancer([sys.executable, "-c", "print(input())"], entree="ok")
        self.assertEqual((code, sortie.strip()), (0, "ok"))

    def test_publie_et_pousse(self):
        origine, clone = self.publication()
        self.publier(nuit_debut="2026-12-11T01:00:00+01:00", bilan="nuit du 2026-12-11 : 0 passée(s)")
        # Un second passage sans changement ne fait pas de commit vide.
        self.publier()
        log = subprocess.run(["git", "-C", str(origine), "log", "--format=%s", "main"], capture_output=True, text=True, encoding="utf-8", check=True)
        self.assertEqual(log.stdout.splitlines(), ["Suivi : nuit du 2026-12-11 : 0 passée(s)"])
        arbre = subprocess.run(["git", "-C", str(origine), "ls-tree", "-r", "--name-only", "main"], capture_output=True, text=True, check=True)
        self.assertEqual(sorted(arbre.stdout.split()), ["README.md", "clock/log.jsonl", "tester/leaderboard.md", "tester/scores.jsonl"])
        nuit = json.loads((clone / "clock" / "log.jsonl").read_text(encoding="utf-8"))
        self.assertEqual((nuit["run"], nuit["at"]), ("nuit", "2026-12-11T00:00:00Z"))


class Installeur(unittest.TestCase):
    def test_repetition_sans_arret_a_la_fin(self) -> None:
        # Un déclencheur hebdomadaire avec StopAtDurationEnd (défaut de New-ScheduledTaskTrigger) tue la passe en cours à la
        # fin de sa répétition (0x41306, samedi 12/12) : installer.ps1 doit le désactiver sur chaque répétition (#13).
        texte = (Path(__file__).parent / "installer.ps1").read_text(encoding="utf-8")
        horaire = texte[texte.index("function Horaire") :]
        horaire = horaire[: horaire.index("\n}\n")]
        self.assertIn("$Trigger.Repetition.StopAtDurationEnd = $false", horaire)
        # Les déclencheurs répétés passent tous par Horaire : semaine, week-end et researcher (#39).
        self.assertEqual(texte.count("Horaire (New-ScheduledTaskTrigger"), 3)


if __name__ == "__main__":
    unittest.main()
