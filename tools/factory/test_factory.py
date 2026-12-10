"""Tests de la factory : bloc de réglages, règle de décision, file, ligne de score, état hors du dépôt (stdlib seule)."""

import json
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import factory  # noqa: E402

BASE = {"suivi": 0.70, "pas_autre": 0.88, "vols": 0.76, "tours": 0.45, "figures": 0.27, "temps_vol": 0.17}


def score(points: float, **composantes: float) -> dict:
    return {"score": points, "composantes": {**BASE, **composantes}, "videos": 17, "analysees": 17, "calcul_par_s_video": 20.6}


def issue(numero: int, corps: str, *labels: str) -> dict:
    return {"number": numero, "title": f"essai {numero}", "body": corps, "labels": [{"name": l} for l in labels]}


BLOC = "Contexte.\n\n```factory\nbranche: factory/choix-sauteur-aqa  # le code\nmoteur: rtmpose-humanart\nrelecture: non\n```\n"


class LireSpec(unittest.TestCase):
    def test_bloc_complet(self):
        self.assertEqual(
            factory.lire_spec(BLOC), {"branche": "factory/choix-sauteur-aqa", "moteur": "rtmpose-humanart", "relecture": False}
        )

    def test_defauts(self):
        self.assertEqual(factory.lire_spec("```factory\n```"), {"branche": "main", "moteur": "rtmpose-humanart", "relecture": True})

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


class Etat(unittest.TestCase):
    def setUp(self):
        self.dossier = Path(tempfile.mkdtemp())
        initial = self.dossier / "initial.json"
        initial.write_text(json.dumps(score(55.1)), encoding="utf-8")
        cfg = self.dossier / "config.json"
        cfg.write_text(
            json.dumps({"depot": "o/r", "donnees": str(self.dossier / "donnees"), "champion_initial": str(initial)}), encoding="utf-8"
        )
        self.config = factory.lire_config(cfg)

    def fin(self, points: float, issue_n: int, commit: str, ecrire: bool = True, hors: str | None = None) -> Path:
        sortie = self.dossier / f"banc-{issue_n}-{commit}"
        sortie.mkdir()
        if ecrire:
            (sortie / "score.json").write_text(json.dumps(score(points)), encoding="utf-8")
        a = Namespace(
            issue=issue_n,
            sortie=sortie,
            commit=commit,
            nuit="2026-12-11",
            duree_min=100,
            memoire_go=3.0,
            moteur="rtmpose-humanart",
            relecture=True,
            contient_champion=False,
            hors_experience=hors,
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
        self.assertIn("deux nuits", r["echec"])
        faits = json.loads((self.config["donnees"] / "faits.json").read_text(encoding="utf-8"))
        self.assertIn("14@ccc", faits)

    def test_cause_hors_experience_ni_rapportee_ni_faite(self):
        sortie = self.fin(0, 14, "ddd", ecrire=False, hors="banc arrêté à 07:30, créneau dépassé")
        r = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
        self.assertIn("créneau", r["hors_experience"])
        self.assertFalse((self.config["donnees"] / "faits.json").exists())
        self.assertFalse((self.config["donnees"] / "a-rapporter.json").exists())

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


if __name__ == "__main__":
    unittest.main()
