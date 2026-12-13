"""Tests du researcher de la factory (#39) : quand une passe part, plafonds, verrou, arrêt après deux passes vides (stdlib seule)."""

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import factory  # noqa: E402
import recherche  # noqa: E402

R = recherche.reglage({"recherche": {"compte": "robot"}})
LUNDI_MIDI = datetime(2026, 12, 14, 12, 0)  # hors créneau, le prochain à 18 h
LUNDI_9H = datetime(2026, 12, 14, 9, 0)
LUNDI_20H = datetime(2026, 12, 14, 20, 0)  # créneau en cours
SAMEDI = datetime(2026, 12, 12, 15, 0)  # créneau du week-end


def cren(maintenant: datetime) -> dict:
    return factory.creneau(maintenant)


class Decider(unittest.TestCase):
    def test_file_fournie(self):
        lancer, raison = recherche.decider(LUNDI_20H, [], 2, cren(LUNDI_20H), R)
        self.assertFalse(lancer)
        self.assertIn("file fournie", raison)

    def test_creneau_en_cours_file_courte(self):
        self.assertTrue(recherche.decider(LUNDI_20H, [], 1, cren(LUNDI_20H), R)[0])
        self.assertTrue(recherche.decider(SAMEDI, [], 0, cren(SAMEDI), R)[0])

    def test_hors_creneau_presse_si_le_creneau_approche(self):
        lancer, raison = recherche.decider(LUNDI_MIDI, [], 0, cren(LUNDI_MIDI), R)  # 18 h dans 6 h
        self.assertTrue(lancer, raison)

    def test_hors_creneau_rien_ne_presse(self):
        lancer, raison = recherche.decider(LUNDI_9H, [], 0, cren(LUNDI_9H), R)  # 18 h dans 9 h
        self.assertFalse(lancer)
        self.assertIn("rien ne presse", raison)

    def test_plafond_du_jour(self):
        passes = [{"debut": "2026-12-14T19:00:00"}, {"debut": "2026-12-14T08:00:00"}]
        lancer, raison = recherche.decider(datetime(2026, 12, 14, 23, 0), passes, 0, cren(LUNDI_20H), R)
        self.assertFalse(lancer)
        self.assertIn("plafond", raison)
        # Le lendemain, le compte repart.
        self.assertTrue(recherche.decider(datetime(2026, 12, 15, 1, 0), passes, 0, cren(datetime(2026, 12, 15, 1, 0)), R)[0])

    def test_propositions_a_relire(self):
        lancer, raison = recherche.decider(LUNDI_20H, [], 0, cren(LUNDI_20H), R, a_relire=2)
        self.assertFalse(lancer)
        self.assertIn("relecture", raison)
        self.assertTrue(recherche.decider(LUNDI_20H, [], 0, cren(LUNDI_20H), R, a_relire=1)[0])

    def test_ecart_minimal(self):
        passes = [{"debut": "2026-12-14T19:00:00"}]
        self.assertFalse(recherche.decider(datetime(2026, 12, 14, 20, 30), passes, 0, cren(LUNDI_20H), R)[0])
        self.assertTrue(recherche.decider(datetime(2026, 12, 14, 21, 0), passes, 0, cren(LUNDI_20H), R)[0])


class Reglage(unittest.TestCase):
    def test_defauts_et_surcharge(self):
        r = recherche.reglage({"recherche": {"seuil": 3, "commande": "claude", "compte": "robot"}})
        self.assertEqual((r["seuil"], r["commande"], r["max_par_jour"]), (3, ["claude"], 2))

    def test_valeurs_refusees(self):
        for mauvais in ({"seuil": 0}, {"max_par_jour": -1}, {"duree_max_min": "long"}, {"commande": []}, {"ecart_min_h": True}, {"file_auto": "oui"}, {"env": {"A": 1}}):
            with self.assertRaises(ValueError, msg=mauvais):
                recherche.reglage({"recherche": {"compte": "robot", **mauvais}})

    def test_compte_exige_sans_file_auto(self):
        with self.assertRaises(ValueError):
            recherche.reglage({})
        self.assertTrue(recherche.reglage({"recherche": {"file_auto": True}})["file_auto"])

    def test_demande_selon_file_auto(self):
        config = {"chemin": "c.json", "donnees": Path("d")}
        sans = recherche.demande(config, R, Path("f.md"), [])
        self.assertIn("labels de leurs issues : factory, recherche (un humain ajoutera claude:ok", sans)
        avec = recherche.demande(config, {**R, "file_auto": True}, Path("f.md"), [])
        self.assertIn("factory, recherche, claude:ok (elles entrent seules en file)", avec)

    def test_commande(self):
        cmd = recherche.commande({**R, "commande": ["claude-introuvable", "--x"], "modele": "opus"}, "-demande")
        self.assertEqual(
            cmd,
            ["claude-introuvable", "--x", "--agent", "factory-researcher", "--permission-mode", "bypassPermissions", "--model", "opus", "-p", "--", "-demande"],
        )


class Issues(unittest.TestCase):
    def test_issue_passe(self):
        self.assertEqual(recherche.issue_passe(0, [41]), "ok")
        self.assertEqual(recherche.issue_passe(0, []), "vide")
        self.assertEqual(recherche.issue_passe(1, [41]), "echec")
        self.assertEqual(recherche.issue_passe(None, []), "echec")

    def test_vides_de_suite(self):
        self.assertEqual(recherche.vides_de_suite([{"issue": "vide"}, {"issue": "ok"}, {"issue": "vide"}, {"issue": "echec"}, {"issue": "vide"}]), 2)
        self.assertEqual(recherche.vides_de_suite([{"issue": "vide"}, {"issue": "ok"}]), 0)
        self.assertEqual(recherche.vides_de_suite([{"issue": "echec"}, {"issue": "echec"}, {}]), 0)  # une panne n'est pas une passe vide

    def test_a_relire(self):
        issues = [
            {"number": 1, "labels": [{"name": "factory"}, {"name": "recherche"}]},
            {"number": 2, "labels": [{"name": "factory"}, {"name": "recherche"}, {"name": "claude:ok"}]},
            {"number": 3, "labels": [{"name": "factory"}, {"name": "recherche"}, {"name": "statut:à-valider"}]},
            {"number": 4, "labels": [{"name": "factory"}, {"name": "recherche"}], "state": "CLOSED"},
            {"number": 5, "labels": [{"name": "factory"}]},
        ]
        self.assertEqual(recherche.a_relire(issues), [1])


def spec(branche: str) -> str:
    return f"```factory\nbranche: {branche}\n```\n"


class Passe(unittest.TestCase):
    """La passe de bout en bout, GitHub, git et la session Claude simulés."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.donnees = Path(self.tmp.name)
        self.config = {"depot": "ParisTrampo12/TrampoVision", "donnees": self.donnees, "chemin": "config.json", "recherche": {"compte": "robot"}}
        self.poseurs = {}
        self.issues = [{"number": 36, "title": "a", "body": spec("factory/a"), "labels": [{"name": "factory"}, {"name": "claude:ok"}]}]
        self.branches = {"factory/a": "aaa"}
        self.lancees = []
        patches = [
            mock.patch.object(factory, "gh", side_effect=lambda *a, **k: json.dumps(self.issues)),
            mock.patch.object(factory, "branche_existe", side_effect=lambda depot, b: self.branches.get(b)),
            mock.patch.object(recherche, "preparer_arbre", return_value=self.donnees),
            mock.patch.object(factory, "poseurs_ok", side_effect=lambda depot, n: self.poseurs.get(n, [])),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def executer_qui_prepare(self, n: int, code: int = 0):
        def executer(cmd, arbre, journal, delai_s, config_chemin, env_passe=None):
            self.lancees.append(cmd)
            for k in range(n):
                numero = 50 + k
                self.issues.append(
                    {"number": numero, "title": "n", "body": spec(f"factory/n{k}"), "labels": [{"name": "factory"}, {"name": "claude:ok"}]}
                )
                self.branches[f"factory/n{k}"] = f"c{k}"
            (self.donnees / "recherche" / "findings.md").write_text(f"# Findings {len(self.lancees)}\n", encoding="utf-8")
            return code

        return executer

    def test_passe_reussie(self):
        res = recherche.cmd_passe(self.config, R, essai=False, maintenant=LUNDI_20H, executer=self.executer_qui_prepare(2))
        self.assertTrue(res["lancer"])
        self.assertEqual(res["passe"]["issue"], "ok")
        self.assertEqual(res["passe"]["nouvelles"], [50, 51])
        self.assertEqual(res["passe"]["file_avant"], 1)
        self.assertTrue(res["passe"]["findings_modifie"])
        self.assertIn("--", self.lancees[0])
        self.assertFalse((self.donnees / "recherche" / "verrou.json").exists())
        journal = [json.loads(l) for l in (self.donnees / factory.JOURNAL).read_text(encoding="utf-8").splitlines()]
        self.assertEqual((journal[-1]["run"], journal[-1]["outcome"]), ("research-agent", "ok"))
        self.assertIn("#50, #51", journal[-1]["entry"])
        # Désormais la file est fournie : rien ne repart.
        res = recherche.cmd_passe(self.config, R, essai=False, maintenant=datetime(2026, 12, 14, 23, 0), executer=self.executer_qui_prepare(1))
        self.assertFalse(res["lancer"])
        self.assertEqual(len(self.lancees), 1)

    def test_essai_ne_lance_rien(self):
        res = recherche.cmd_passe(self.config, R, essai=True, maintenant=LUNDI_20H, executer=self.executer_qui_prepare(2))
        self.assertTrue(res["lancer"] and res["essai"])
        self.assertEqual(self.lancees, [])
        self.assertFalse((self.donnees / "recherche" / "etat.json").exists())

    def test_deux_passes_vides_arretent(self):
        recherche.cmd_passe(self.config, R, essai=False, maintenant=LUNDI_20H, executer=self.executer_qui_prepare(0))
        res = recherche.cmd_passe(self.config, R, essai=False, maintenant=datetime(2026, 12, 14, 22, 30), executer=self.executer_qui_prepare(0))
        self.assertEqual(res["passe"]["issue"], "vide")
        self.assertTrue((self.donnees / "recherche" / "arret").exists())
        res = recherche.cmd_passe(self.config, R, essai=False, maintenant=datetime(2026, 12, 15, 2, 0), executer=self.executer_qui_prepare(2))
        self.assertFalse(res["lancer"])
        self.assertIn("researcher arrêté", res["raison"])
        self.assertEqual(len(self.lancees), 2)

    def test_les_pannes_n_arretent_pas(self):
        for heure in (20, 23):
            res = recherche.cmd_passe(self.config, R, essai=False, maintenant=datetime(2026, 12, 14, heure, 0), executer=self.executer_qui_prepare(0, code=1))
            self.assertEqual(res["passe"]["issue"], "echec")
        self.assertFalse((self.donnees / "recherche" / "arret").exists())

    def test_nouvelle_deja_jugee_compte(self):
        # La factory juge #50 avant la fin de la passe (faits.json, statut:à-valider) : la passe l'a quand même préparée.
        executer = self.executer_qui_prepare(1)

        def executer_puis_banc(*a):
            code = executer(*a)
            factory.ecrire_json(self.donnees / "faits.json", {"50@c0": "banc"})
            self.issues[-1]["labels"].append({"name": "statut:à-valider"})
            return code

        res = recherche.cmd_passe(self.config, R, essai=False, maintenant=LUNDI_20H, executer=executer_puis_banc)
        self.assertEqual((res["passe"]["issue"], res["passe"]["nouvelles"]), ("ok", [50]))

    def test_proposition_a_relire_compte_et_bloque_la_suivante(self):
        def executer(*a):
            for n in (70, 71):
                self.issues.append({"number": n, "title": "p", "body": spec(f"factory/p{n}"), "labels": [{"name": "factory"}, {"name": "recherche"}]})
                self.branches[f"factory/p{n}"] = f"p{n}"
            return 0

        res = recherche.cmd_passe(self.config, R, essai=False, maintenant=LUNDI_20H, executer=executer)
        self.assertEqual((res["passe"]["issue"], res["passe"]["nouvelles"]), ("ok", [70, 71]))
        res = recherche.cmd_passe(self.config, R, essai=False, maintenant=datetime(2026, 12, 14, 23, 0), executer=executer)
        self.assertFalse(res["lancer"])
        self.assertEqual(res["a_relire"], [70, 71])

    def test_label_pose_par_la_passe_ne_compte_pas_comme_pret(self):
        self.issues.append(
            {"number": 80, "title": "p", "body": spec("factory/p80"), "labels": [{"name": "factory"}, {"name": "recherche"}, {"name": "claude:ok"}]}
        )
        self.branches["factory/p80"] = "p80"
        self.poseurs[80] = ["robot"]
        res = recherche.cmd_passe(self.config, R, essai=True, maintenant=LUNDI_20H)
        self.assertEqual((res["pretes"], res["a_relire"]), ([36], [80]))
        self.poseurs[80] = ["robot", "humain"]
        res = recherche.cmd_passe(self.config, R, essai=True, maintenant=LUNDI_20H)
        self.assertEqual((res["pretes"], res["a_relire"]), ([36, 80], []))

    def test_une_branche_non_poussee_ne_compte_pas(self):
        def executer(cmd, arbre, journal, delai_s, config_chemin, env_passe=None):
            self.issues.append({"number": 60, "title": "x", "body": spec("factory/pas-poussee"), "labels": [{"name": "factory"}, {"name": "claude:ok"}]})
            return 0

        res = recherche.cmd_passe(self.config, R, essai=False, maintenant=LUNDI_20H, executer=executer)
        self.assertEqual((res["passe"]["issue"], res["passe"]["nouvelles"]), ("vide", []))

    def test_delai_depasse(self):
        res = recherche.cmd_passe(self.config, R, essai=False, maintenant=LUNDI_20H, executer=lambda *a: None)
        self.assertEqual(res["passe"]["issue"], "echec")
        self.assertIn("arrêtée après 240 min", res["passe"]["erreur"])

    def test_verrou_vivant_bloque_verrou_mort_libere(self):
        d = recherche.dossier(self.config)
        factory.ecrire_json(d / "verrou.json", {"pid": 4242, "debut": "2026-12-14T19:30:00"})
        res = recherche.cmd_passe(self.config, R, essai=False, maintenant=LUNDI_20H, executer=self.executer_qui_prepare(2), vivant=lambda pid: True)
        self.assertFalse(res["lancer"])
        self.assertIn("en cours", res["raison"])
        res = recherche.cmd_passe(self.config, R, essai=False, maintenant=LUNDI_20H, executer=self.executer_qui_prepare(2), vivant=lambda pid: False)
        self.assertTrue(res["lancer"])
        self.assertEqual(res["passe"]["issue"], "ok")

    def test_verrou_trop_vieux_libere(self):
        d = recherche.dossier(self.config)
        factory.ecrire_json(d / "verrou.json", {"pid": 4242, "debut": "2026-12-14T10:00:00"})
        res = recherche.cmd_passe(self.config, R, essai=True, maintenant=LUNDI_20H, vivant=lambda pid: True)
        self.assertTrue(res["lancer"])

    def test_factory_suspendue(self):
        (self.donnees / "arret").write_text("", encoding="utf-8")
        res = recherche.cmd_passe(self.config, R, essai=False, maintenant=LUNDI_20H, executer=self.executer_qui_prepare(2))
        self.assertFalse(res["lancer"])
        self.assertIn("suspendue", res["raison"])

    def test_findings_publies(self):
        d = recherche.dossier(self.config)
        (d / "findings.md").write_text("# Findings\n\n## Questions pour Nicolas\n", encoding="utf-8")
        with mock.patch.object(factory, "mesures_suivi", return_value=([], None)):
            fichiers = factory.fichiers_suivi(self.config)
        self.assertIn("Questions pour Nicolas", fichiers["research-agent/findings.md"])


class RefusRelecture(unittest.TestCase):
    """La garde de la factory : une proposition du researcher n'entre en file que relue par un autre compte."""

    def issue(self, *labels):
        return {"number": 9, "labels": [{"name": l} for l in ("factory", "claude:ok", *labels)]}

    def test_issue_ordinaire_acceptee(self):
        self.assertIsNone(factory.refus_relecture({"depot": "d"}, self.issue(), poseurs=lambda d, n: []))

    def test_proposition(self):
        config = {"depot": "d", "recherche": {"compte": "Robot"}}
        prop = self.issue("recherche")
        self.assertIn("humain", factory.refus_relecture(config, prop, poseurs=lambda d, n: ["robot"]))
        self.assertIn("humain", factory.refus_relecture(config, prop, poseurs=lambda d, n: ["humain", "robot"]))
        self.assertIsNone(factory.refus_relecture(config, prop, poseurs=lambda d, n: ["robot", "humain"]))
        self.assertIn("compte absent", factory.refus_relecture({"depot": "d"}, prop, poseurs=lambda d, n: ["humain"]))
        self.assertIsNone(factory.refus_relecture({"depot": "d", "recherche": {"file_auto": True}}, prop, poseurs=lambda d, n: []))

        def panne(d, n):
            raise RuntimeError("réseau")

        self.assertIn("invérifiable", factory.refus_relecture(config, prop, poseurs=panne))

    def test_cmd_file_met_en_attente(self):
        issues = [
            {"number": 5, "title": "p", "body": spec("factory/p"), "labels": [{"name": "factory"}, {"name": "claude:ok"}, {"name": "recherche"}]},
            {"number": 6, "title": "o", "body": spec("factory/o"), "labels": [{"name": "factory"}, {"name": "claude:ok"}]},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            config = {"depot": "d", "donnees": Path(tmp), "recherche": {"compte": "robot"}}
            with (
                mock.patch.object(factory, "gh", return_value=json.dumps(issues)),
                mock.patch.object(factory, "poseurs_ok", return_value=["robot"]),
                mock.patch.object(factory, "branche_existe", return_value="abc"),
                mock.patch("builtins.print") as sortie,
            ):
                factory.cmd_file(config)
        choix = json.loads(sortie.call_args[0][0])
        self.assertEqual(choix["issue"], 6)
        self.assertEqual([a["issue"] for a in choix["attente"]], [5])


class Executer(unittest.TestCase):
    """Le vrai lancement : un python à la place de Claude, qui ignore les options ajoutées par `commande`."""

    def lancer(self, code: str, delai_s: int) -> tuple[int | None, str]:
        with tempfile.TemporaryDirectory() as tmp:
            journal = Path(tmp) / "passe.log"
            cmd = recherche.commande({**R, "commande": [sys.executable, "-c", code]}, "demande")
            retour = recherche.executer(cmd, Path(tmp), journal, delai_s, "config.json")
            return retour, journal.read_text(encoding="utf-8")

    def test_code_et_journal(self):
        retour, journal = self.lancer("import os, sys; print(os.environ['TRAMPOVISION_FACTORY_CONFIG'], sys.argv[-1]); sys.exit(3)", 60)
        self.assertEqual(retour, 3)
        self.assertIn("config.json demande", journal)

    def test_delai_depasse_arrete(self):
        retour, _ = self.lancer("import time; time.sleep(60)", 1)
        self.assertIsNone(retour)


class Agent(unittest.TestCase):
    def test_agent_present(self):
        agent = Path(__file__).resolve().parents[2] / ".claude" / "agents" / f"{R['agent']}.md"
        texte = agent.read_text(encoding="utf-8")
        self.assertIn(f"name: {R['agent']}", texte)
        for regle in ("public", "upstream", "Questions pour Nicolas", "make check", "claude:ok"):
            self.assertIn(regle, texte)


if __name__ == "__main__":
    unittest.main()
