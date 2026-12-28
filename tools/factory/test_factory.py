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
import figures  # noqa: E402
import jeux  # noqa: E402
import suivi  # noqa: E402


def setUpModule():
    # Le contrôle du décodage a ses propres tests (test_materiel.py) : les commits d'ici n'existent pas.
    p = mock.patch.object(factory.materiel, "refus_commit", return_value=None)
    p.start()
    unittest.addModuleCleanup(p.stop)

BASE = {"suivi": 0.70, "pas_autre": 0.88, "vols": 0.76, "tours": 0.45, "figures": 0.27, "temps_vol": 0.17}
JEU_F = "figures-2026-12-23-abcdef01"


def score(points: float, **composantes: float) -> dict:
    """Un score.json de l'ancien banc."""
    return {"score": points, "composantes": {**BASE, **composantes}, "videos": 17, "analysees": 17, "calcul_par_s_video": 20.6}


def score_figures(pourcent: int, jeu: str = JEU_F, saltos: int = 0, vrilles: int = 0, **plus) -> dict:
    """Un score.json de juge.py : 12 vidéos de 100 sauts notés et rendus, `pourcent` bien nommés, dont `saltos` et `vrilles` par vidéo."""
    c = {**dict.fromkeys(figures.COMPTES, 0), "notees": 100, "rendus": 100, "retrouves": 100, "justes": pourcent, "top3": pourcent}
    c.update(salto_n=10, salto_ok=saltos, vrille_n=5, vrille_ok=vrilles)
    par_video = {f"v{i}": dict(c) for i in range(12)}
    return {
        "jeu": jeu, "regle": figures.REGLE, "poids": {"f1": 1}, "etage": "nommage", "videos": 12, "analysees": 12, "par_video": par_video,
        "ic95": [10.0, 90.0], "rapport_nommage": 0.02, **figures.mesurer(par_video), **plus,
    }  # fmt: skip


def issue(numero: int, corps: str, *labels: str) -> dict:
    return {"number": numero, "title": f"essai {numero}", "body": corps, "labels": [{"name": l} for l in labels]}


BLOC = "Contexte.\n\n```factory\nbranche: factory/classifieur-facteurs  # le code\netage: nommage\n```\n"


class LireSpec(unittest.TestCase):
    def test_bloc_complet(self):
        self.assertEqual(factory.lire_spec(BLOC), {"branche": "factory/classifieur-facteurs", "etage": "nommage", "but": "justesse"})

    def test_defauts(self):
        self.assertEqual(factory.lire_spec("```factory\netage: Amont\n```"), {"branche": "main", "etage": "amont", "but": "justesse"})

    def test_etage_a_preciser(self):
        # Une expérience d'avant #53 (moteur, relecture) ne passe pas au nouveau juge par défaut.
        for corps in ("branche: main", "etage: pose", "etage: nommage\nmoteur: rtmpose-humanart"):
            with self.subTest(corps=corps), self.assertRaises(ValueError):
                factory.lire_spec(f"```factory\n{corps}\n```")

    def test_but(self):
        self.assertEqual(factory.lire_spec("```factory\netage: amont\nbut: Vitesse\n```")["but"], "vitesse")
        for corps in ("etage: amont\nbut: rapide", "etage: nommage\nbut: vitesse"):
            with self.subTest(corps=corps), self.assertRaises(ValueError):
                factory.lire_spec(f"```factory\n{corps}\n```")

    def test_sans_bloc(self):
        self.assertIsNone(factory.lire_spec("rien ici"))
        self.assertIsNone(factory.lire_spec(None))

    def test_refuse_ce_qui_passerait_sur_une_ligne_de_commande(self):
        for ligne in ("branche: x; rm -rf /", "branche: --upload-pack=x", "branche: ../x", "etage: a b", "cible: x"):
            with self.subTest(ligne=ligne), self.assertRaises(ValueError):
                factory.lire_spec(f"```factory\netage: nommage\n{ligne}\n```")


class File(unittest.TestCase):
    def test_tri_et_filtre(self):
        pretes, signalees = factory.candidates(
            [
                issue(15, BLOC, "factory", "claude:ok"),
                issue(14, BLOC, "factory", "claude:ok"),
                issue(16, BLOC, "factory"),  # pas encore confiée
                issue(17, BLOC, "factory", "claude:ok", "statut:à-valider"),  # déjà rapportée
                issue(18, "pas de bloc", "factory", "claude:ok"),
                issue(19, "```factory\netage: bof\n```", "factory", "claude:ok"),
            ]
        )
        self.assertEqual([p["issue"] for p in pretes], [14, 15])
        self.assertEqual([s["issue"] for s in signalees], [18, 19])


class CmdFile(unittest.TestCase):
    """Ce que la file laisse passer : rien sans notes, le départ d'abord, puis une fois par commit et par jeu."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = {"depot": "o/r", "donnees": Path(tmp.name)}
        depart = "```factory\netage: nommage\n```"
        self.issues = [issue(60, BLOC, "factory", "claude:ok"), issue(61, depart, "factory", "claude:ok")]
        self.jeu = ({"nom": JEU_F}, None)

    def file(self, *trop_longs: str) -> dict:
        with (
            mock.patch.object(factory, "gh", return_value=json.dumps(self.issues)),
            mock.patch.object(factory, "branche_existe", side_effect=lambda d, b: "c-" + b),
            mock.patch.object(jeux, "charger", side_effect=lambda c: self.jeu),
            mock.patch("builtins.print") as sortie,
        ):
            factory.cmd_file(self.config, trop_longs)
        return json.loads(sortie.call_args[0][0])

    def retenir(self, jeu: str = JEU_F, commit: str = "c-main") -> None:
        f = self.config["donnees"] / "score.json"
        f.write_text("{}", encoding="utf-8")
        factory.ecrire_json(self.config["donnees"] / "champion-figures.json", {"jeu": jeu, "commit": commit, "score_json": str(f)})

    def test_demande_de_decodage_materiel_jamais_lancee(self):
        self.retenir()
        self.issues = self.issues[:1]
        self.assertEqual(self.file()["issue"], 60)
        for effet, attendu in (({"return_value": "décodage logiciel seulement"}, "logiciel"), ({"side_effect": RuntimeError("git muet")}, "git muet")):
            with mock.patch.object(factory.materiel, "refus_commit", **effet):
                r = self.file()
            self.assertNotIn("issue", r)
            self.assertIn(attendu, r["attente"][0]["raison"])

    def test_sans_notes_la_raison_et_rien_a_lancer(self):
        self.jeu = (None, "notes des coachs absentes")
        r = self.file()
        self.assertNotIn("issue", r)
        self.assertEqual(r["bloque"], "notes des coachs absentes")
        self.assertEqual({a["raison"] for a in r["attente"]}, {"notes des coachs absentes"})

    def test_le_depart_passe_d_abord(self):
        r = self.file()
        self.assertEqual((r["issue"], r["etage"], r["branche"]), (61, "nommage", "main"))
        self.assertIn("E0", r["attente"][0]["raison"])
        self.retenir()
        self.assertEqual(self.file()["issue"], 60)

    def test_nouveau_jeu_nouveau_depart(self):
        self.retenir(jeu="figures-ancien")
        factory.ecrire_json(self.config["donnees"] / "faits-figures.json", {factory.cle_fait(61, "c-main", "figures-ancien"): "x"})
        self.assertEqual(self.file()["issue"], 61)
        # Le dernier retenu d'avant, pas encore fusionné, peut servir de départ.
        self.retenir(jeu="figures-ancien", commit="c-factory/classifieur-facteurs")
        self.assertEqual(self.file()["issue"], 60)

    def test_une_courte_passe_devant_une_trop_longue(self):
        self.retenir()
        self.issues[0]["body"] = BLOC.replace("etage: nommage", "etage: amont")
        self.assertEqual(self.file()["issue"], 60)
        r = self.file("amont")
        self.assertEqual(r["issue"], 61)
        self.assertIn("ne tient plus", r["attente"][0]["raison"])
        r = self.file("amont", "nommage")
        self.assertTrue(r["trop_long"])
        self.assertNotIn("issue", r)

    def test_deja_jugee_sur_ce_jeu(self):
        self.retenir()
        sortie = self.config["donnees"] / "x"
        sortie.mkdir()
        factory.ecrire_json(sortie / "resultat.json", {"decision": {"retenue": False}})
        factory.ecrire_json(self.config["donnees"] / "faits-figures.json", {factory.cle_fait(60, "c-factory/classifieur-facteurs", JEU_F): str(sortie)})
        self.assertEqual(self.file()["issue"], 61)
        # Un résultat perdu cacherait peut-être le plus haut en saltos : rien ne se lance, et la raison est dite.
        (sortie / "resultat.json").unlink()
        with self.assertRaisesRegex(SystemExit, "illisible"):
            self.file()


class LigneScore(unittest.TestCase):
    def resultat(self, nouveau=None, contre=None, **plus):
        nouveau, contre = nouveau or score_figures(60), contre or score_figures(55)
        return {
            "issue": 14, "commit": "0123456789abcdef", "nuit": "2026-12-11", "etage": "nommage", "duree_min": 3, "memoire_go": 0.4,
            "score": nouveau, "contre": {**contre, "issue": 12}, "decision": figures.decider(nouveau, contre), **plus,
        }  # fmt: skip

    def test_contenu(self):
        texte = factory.ligne_score(self.resultat())
        self.assertIn("F1 des figures nommées **60.0/100** contre 55.0 (dernier retenu, #12), écart +5.0 : **retenue**", texte)
        self.assertIn("`0123456`", texte)
        self.assertIn("| figures notées bien nommées | 60.0 % | 720/1200 | 55.0 % |", texte)
        self.assertIn("non mesuré", texte)  # poses du navigateur : pas de temps natif annoncé
        self.assertNotIn("ne contient pas le dernier retenu", texte)
        self.assertIn("+5.0 contre le dernier retenu (55.0) : retenue", factory.resume(self.resultat()))

    def test_depart(self):
        r = self.resultat()
        r.update(contre=None, decision=figures.decider(r["score"], None))
        self.assertIn("**retenue** (mesure de départ)", factory.ligne_score(r))
        self.assertIn("mesure de départ", factory.resume(r))

    def test_temps_natif_et_garde_fou(self):
        t = {"rapport_temps": {"mediane": 0.9, "pire": 1.4, "videos": 12}, "garde_fou": {"suivi": 0.86, "vols": 0.88, "tours": 0.5}}
        texte = factory.ligne_score(self.resultat(score_figures(60, **t), score_figures(55, rapport_temps={"mediane": 1.0, "pire": 2.0, "videos": 12})))
        self.assertIn("médiane 0.9 (pire 1.4), cible 1 au plus ; dernier retenu 1.", texte)
        self.assertIn("suivi 0.860, vols 0.880.", texte)

    def test_avertit_hors_lignee(self):
        self.assertIn("ne contient pas le dernier retenu", factory.ligne_score(self.resultat(hors_lignee=True)))

    def test_rien_de_prive(self):
        # Le fork est public : ni chemin, ni id de vidéo dans le commentaire.
        texte = factory.ligne_score(self.resultat(sortie="C:\\donnees\\nuit"))
        self.assertNotIn("C:\\", texte)
        self.assertNotRegex(texte, r"\bv-?\d+\b")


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
        self.preparer()
        # La mesure de départ, déjà rapportée.
        self.fin(55, 12, "depart", branche="main")
        factory.ecrire_json(self.config["donnees"] / "a-rapporter.json", [])

    def preparer(self):
        self.dossier = Path(tempfile.mkdtemp())
        self.addCleanup(effacer, self.dossier)
        initial = self.dossier / "initial.json"
        initial.write_text(json.dumps(score(55.1)), encoding="utf-8")
        cfg = self.dossier / "config.json"
        cfg.write_text(
            json.dumps({"depot": "o/r", "donnees": str(self.dossier / "donnees"), "champion_initial": str(initial)}), encoding="utf-8"
        )
        self.config = factory.lire_config(cfg)
        patch = mock.patch.object(jeux, "charger", return_value=({"nom": JEU_F}, None))
        patch.start()
        self.addCleanup(patch.stop)

    def fin(
        self, points: int, issue_n: int, commit: str, ecrire: bool = True, hors: str | None = None, jeu: dict | None = None, poste: bool = False,
        but: str = "justesse", branche: str = "factory/x", cause: dict | None = None,
    ) -> Path:
        sortie = self.dossier / f"banc-{issue_n}-{commit}"
        sortie.mkdir()
        if ecrire:
            (sortie / "score.json").write_text(json.dumps(score_figures(points, **(jeu or {}))), encoding="utf-8")
        if cause:
            (sortie / "cause.json").write_text(json.dumps(cause), encoding="utf-8")
        a = Namespace(
            issue=issue_n,
            titre=f"essai {issue_n}",
            sortie=sortie,
            commit=commit,
            nuit="2026-12-11",
            duree_min=100,
            memoire_go=3.0,
            branche=branche,
            etage="nommage",
            but=but,
            contient_champion=False,
            hors_experience=hors,
            poste=poste,
        )
        with mock.patch("builtins.print"), mock.patch.object(factory, "gh", lambda *a, **k: ""):
            factory.cmd_fin(self.config, a)
        return sortie

    def faits(self) -> str:
        return (self.config["donnees"] / "faits-figures.json").read_text(encoding="utf-8")

    def lire(self, sortie: Path) -> dict:
        return json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))

    def test_retenue_devient_le_dernier_retenu(self):
        self.fin(58, 14, "aaa")
        champ = factory.champion_figures(self.config)
        self.assertEqual((champ["issue"], champ["commit"], champ["jeu"]), (14, "aaa", JEU_F))
        # La suivante est jugée contre celle-ci, pas contre le départ.
        r = self.lire(self.fin(59, 15, "bbb"))
        self.assertEqual(r["contre"]["score"], 58.0)
        self.assertFalse(r["decision"]["retenue"])
        self.assertTrue(r["hors_lignee"])
        self.assertEqual(factory.champion_figures(self.config)["issue"], 14)

    def test_saltos_et_vrilles_sous_le_plus_haut_des_retenus(self):
        # Le cas de #63 puis #66 : un retenu d'avant la règle a pu en perdre ; le plancher reste le plus haut.
        self.fin(58, 14, "aaa", jeu={"saltos": 4, "vrilles": 2})
        with mock.patch.object(figures, "ROTATIONS", {}):
            self.fin(62, 15, "bbb", jeu={"saltos": 1, "vrilles": 1})
        self.assertEqual(factory.champion_figures(self.config)["issue"], 15)
        r = self.lire(self.fin(70, 16, "ccc", jeu={"saltos": 3, "vrilles": 2}))
        self.assertEqual(r["decision"]["raison"], "saltos : 36 sur 120, 48 au moins")
        # Un essai refusé ne relève pas le plancher.
        self.assertFalse(self.lire(self.fin(62, 17, "ddd", jeu={"saltos": 9, "vrilles": 5}))["decision"]["retenue"])
        self.assertEqual(factory.plus_hauts_rotations(self.config, JEU_F), {"salto_ok": 48, "vrille_ok": 24})
        self.assertTrue(self.lire(self.fin(70, 18, "eee", jeu={"saltos": 4, "vrilles": 2}))["decision"]["retenue"])

    def test_jeu_neuf_les_plus_hauts_repartent_du_depart(self):
        self.fin(58, 14, "aaa", jeu={"saltos": 4, "vrilles": 4})
        neuf = "figures-neuf"
        self.fin(50, 20, "nnn", jeu={"jeu": neuf, "saltos": 1}, branche="main")
        self.assertEqual(factory.plus_hauts_rotations(self.config, neuf), {"salto_ok": 12, "vrille_ok": 0})
        self.assertTrue(self.lire(self.fin(56, 21, "ooo", jeu={"jeu": neuf, "saltos": 1}))["decision"]["retenue"])

    def test_resultat_d_un_retenu_illisible_pas_de_verdict(self):
        (self.dossier / "banc-12-depart" / "resultat.json").write_text("{", encoding="utf-8")
        r = self.lire(self.fin(90, 14, "aaa"))
        self.assertIn("illisible", r["hors_experience"])
        self.assertNotIn("decision", r)
        self.assertEqual(factory.champion_figures(self.config)["issue"], 12)

    def test_poses_natives_gardees_d_un_retenu_a_l_autre(self):
        club = {"suivi": 0.9, "vols": 0.9}
        temps = {"mediane": 0.9, "pire": 1.0, "videos": 12}
        self.fin(58, 14, "aaa", jeu={"etage": "amont", "poses": "P", "garde_fou": club, "garde_fou_reference": club, "rapport_temps": temps})
        self.assertEqual(factory.champion_figures(self.config)["poses"], "P")
        self.fin(62, 15, "bbb", jeu={"rapport_temps": temps})
        champ = factory.champion_figures(self.config)
        self.assertEqual((champ["issue"], champ["poses"], champ["commit_amont"]), (15, "P", "aaa"))
        # Le garde-fou de cette chaîne reste la référence, pas celui, plus bas, de l'ancien banc.
        recul = {"garde_fou": {"suivi": 0.68, "vols": 0.9}, "garde_fou_reference": {"suivi": 0.7, "vols": 0.9}}
        r = self.lire(self.fin(70, 16, "ccc", jeu={"etage": "amont", "poses": "Q", "rapport_temps": temps, **recul}))
        self.assertIn("recul de suivi", r["decision"]["raison"])

    def test_essais_comptes_par_jeu(self):
        self.fin(0, 14, "aaa", ecrire=False)
        (self.dossier / "banc-14-aaa").rename(self.dossier / "banc-1")
        with mock.patch.object(jeux, "charger", return_value=({"nom": "figures-nouveau"}, None)):
            self.assertIn("hors_experience", self.lire(self.fin(0, 14, "aaa", ecrire=False)))

    def test_rapport_de_l_ancien_banc_et_entree_illisible(self):
        d, chemins = self.dossier, []
        ancien = {"issue": 9, "commit": "f" * 40, "nuit": "2026-12-22", "score": {"score": 61.0}, "decision": {"retenue": False, "raison": "x"}}
        for n, r in enumerate(({"issue": 8, "commit": "e"}, ancien)):
            f = d / f"r{n}.json"
            factory.ecrire_json(f, r)
            chemins.append(str(f))
        factory.ecrire_json(self.config["donnees"] / "a-rapporter.json", chemins)
        with mock.patch.object(factory, "gh") as gh, self.assertRaises(SystemExit) as e:
            factory.cmd_rapport(self.config)
        self.assertIn("illisible", str(e.exception))
        self.assertIn("ancien banc, score 61.0/100", gh.call_args_list[0].kwargs["entree"])
        self.assertEqual(json.loads((self.config["donnees"] / "a-rapporter.json").read_text(encoding="utf-8")), chemins[:1])

    def test_autre_jeu_seul_le_depart_est_retenu(self):
        r = self.lire(self.fin(90, 14, "aaa", jeu={"jeu": "figures-nouveau"}))
        self.assertIn("départ", r["hors_experience"])
        self.assertEqual(factory.champion_figures(self.config)["issue"], 12)
        self.fin(40, 16, "ccc", jeu={"jeu": "figures-nouveau"}, branche="main")
        champ = factory.champion_figures(self.config)
        self.assertEqual((champ["issue"], champ["jeu"], champ["meilleur"]), (16, "figures-nouveau", 0.4))

    def test_cause_du_juge(self):
        r = self.lire(self.fin(0, 14, "aaa", ecrire=False, cause={"cause": "le nommage a échoué (code 1)", "poste": False}))
        self.assertEqual(r["hors_experience"], "le nommage a échoué (code 1)")
        (self.dossier / "banc-14-aaa").rename(self.dossier / "banc-1")
        r = self.lire(self.fin(0, 14, "aaa", ecrire=False, cause={"cause": "le nommage a échoué (code 1)", "poste": False}))
        self.assertEqual(r["echec"], "le nommage a échoué (code 1), deux passages de suite")
        for n in range(factory.POSTE_MAX):
            s = self.fin(0, 15, "bbb", ecrire=False, cause={"cause": "1 vidéo(s) source introuvable(s) sur le poste", "poste": True})
            self.assertIn("hors_experience", self.lire(s))
            s.rename(s.with_name(f"banc-p{n}"))
        self.assertNotIn("15@bbb", (self.config["donnees"] / "essais.json").read_text(encoding="utf-8"))

    def test_reglages_de_l_issue_transmis_au_verdict(self):
        # nuit.ps1 relaie les réglages de `file` au juge puis à `fin`.
        texte = (Path(factory.__file__).parent / "nuit.ps1").read_text(encoding="utf-8-sig")
        for relais in ("'--but', $suivante.but", "'--branche', $suivante.branche, '--etage', $suivante.etage", "'--etage', $Exp.etage, '--but', $Exp.but"):
            self.assertIn(relais, texte)

    def test_sans_score_repasse_une_fois_puis_echec(self):
        sortie = self.fin(0, 14, "ccc", ecrire=False)
        r = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
        self.assertIn("hors_experience", r)
        self.assertNotIn("14@", self.faits())
        (sortie / "resultat.json").unlink()
        sortie.rename(sortie.with_name("banc-14-ccc-1"))
        sortie = self.fin(0, 14, "ccc", ecrire=False)
        r = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
        self.assertIn("deux passages", r["echec"])
        self.assertIn("14@ccc", self.faits())

    def test_cause_hors_experience_ni_rapportee_ni_faite(self):
        sortie = self.fin(0, 14, "ddd", ecrire=False, hors="banc arrêté à 07:30, créneau dépassé")
        r = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
        self.assertIn("créneau", r["hors_experience"])
        self.assertNotIn("14@", self.faits())
        self.assertEqual(json.loads((self.config["donnees"] / "a-rapporter.json").read_text(encoding="utf-8")), [])

    def test_cause_du_poste_jamais_rangee_en_echec(self):
        # Mémoire manquante plusieurs nuits de suite (factory photo en parallèle, #22) : l'expérience repasse encore.
        for n in range(factory.POSTE_MAX):
            sortie = self.fin(0, 14, "ppp", ecrire=False, hors="banc arrêté, mémoire libre sous 1.5 Go", poste=True)
            r = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
            self.assertIn("mémoire", r["hors_experience"])
            sortie.rename(sortie.with_name(f"banc-14-ppp-{n}"))
        self.assertNotIn("14@", self.faits())
        self.assertFalse((self.config["donnees"] / "essais.json").exists())

    def test_cause_du_poste_durable_finit_en_cas_ordinaire(self):
        # Au-delà de POSTE_MAX nuits, la cause n'exempte plus : deux essais comptés, puis l'échec rapporté.
        for n in range(factory.POSTE_MAX + 2):
            sortie = self.fin(0, 14, "rrr", ecrire=False, hors="banc arrêté, mémoire libre sous 1.5 Go", poste=True)
            sortie.rename(sortie.with_name(f"banc-14-rrr-{n}"))
        self.assertIn("14@rrr", self.faits())

    def test_analyse_coupee_sous_charge_ni_verdict_ni_retenue(self):
        # Un score existe, mais des vidéos n'ont pas été analysées sous la charge du poste : pas de verdict.
        sortie = self.fin(70, 14, "qqq", hors="2 vidéo(s) non analysée(s), processeur à 95 %", poste=True)
        r = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
        self.assertIn("processeur", r["hors_experience"])
        self.assertNotIn("decision", r)
        self.assertEqual(factory.champion_figures(self.config)["issue"], 12)

    def test_dernier_retenu_illisible_jamais_retenu(self):
        Path(factory.champion_figures(self.config)["score_json"]).unlink()
        sortie = self.fin(90, 14, "eee")
        r = json.loads((sortie / "resultat.json").read_text(encoding="utf-8"))
        self.assertIn("illisible", r["hors_experience"])
        self.assertEqual(factory.champion_figures(self.config)["issue"], 12)
        with mock.patch("builtins.print"), self.assertRaises(SystemExit):
            factory.cmd_file(self.config)

    def test_commentaire_ecrit_une_seule_fois(self):
        self.fin(58, 14, "aaa")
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
        self.fin(58, 14, "aaa")
        self.fin(50, 15, "bbb")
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
    preparer = Etat.preparer
    fin = Etat.fin  # pas de sous-classe : les tests d'Etat ne repassent pas avec ce jeu

    def setUp(self):
        self.preparer()
        Path(self.config["champion_initial"]).write_text(json.dumps({**score(52.4), **JEU}), encoding="utf-8")
        prod = self.dossier / "prod.json"
        prod.write_text(json.dumps({**score(29.2), **JEU}), encoding="utf-8")
        self.config["prod"] = str(prod)

    def test_classement_des_figures(self):
        temps = {"rapport_temps": {"mediane": 0.9, "pire": 1.4, "videos": 12}}
        self.fin(55, 12, "a" * 40, branche="main")
        self.fin(60, 14, "b" * 40, jeu=temps)
        self.fin(50, 15, "c" * 40)
        fichiers = factory.fichiers_suivi(self.config)
        md = fichiers["tester/leaderboard.md"]
        self.assertIn("F1 des figures nommées, sur 100", md)
        self.assertIn("2 score lines at other hashes", md)  # les repères de l'ancien banc ne se comparent pas
        self.assertIn("| rappel | precision | top3 | sauts | avec_salto | avec_vrille |", md)
        self.assertIn("| 1 | #14/bbbbbbb | essai 14 : dernier retenu | 60 |", md)
        self.assertIn("| serveur | 0.9 |", md)
        self.assertIn("| 3 | #15/ccccccc | essai 15 | 50 |", md)
        journal = [json.loads(l) for l in fichiers["clock/log.jsonl"].splitlines()]
        self.assertEqual([(j["experiment"], j["kind"], j["outcome"]) for j in journal], [("#12", "nommage", "retenue"), ("#14", "nommage", "retenue"), ("#15", "nommage", "non retenue")])
        self.assertEqual(journal[0]["duration_s"], 6000)
        tout = "".join(v or "" for v in fichiers.values())
        self.assertNotIn(str(self.dossier), tout)
        self.assertNotIn(str(self.dossier).replace("\\", "\\\\"), tout)
        self.assertNotIn('"v0"', tout)  # aucun compte par vidéo

    def test_reperes_et_dernier_retenu(self):
        fichiers = factory.fichiers_suivi(self.config)
        md = fichiers["tester/leaderboard.md"]
        self.assertIn(f"problem `{suivi.probleme(JEU)}`", md)
        self.assertIn("| 1 | retenu/rtmpose-humanart | dernier retenu avant la factory (rtmpose-humanart + relecture) : dernier retenu | 52.4 |", md)
        self.assertIn("| 2 | prod/mediapipe |", md)
        self.assertEqual(len(fichiers["tester/scores.jsonl"].splitlines()), 2)
        self.assertIsNone(fichiers["clock/stopped"])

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
