"""Tests du researcher de la factory (#39) : quand une passe part, plafonds, verrou, arrêt après deux passes vides (stdlib seule)."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import accords  # noqa: E402
import factory  # noqa: E402
import jeux  # noqa: E402
import recherche  # noqa: E402

R = recherche.reglage({})
SHA = "0123456789abcdef0123456789abcdef01234567"
ACTIF = {"actif": True}


def poser(config: dict, *paires) -> None:
    """Écrit des accords (issue, commit) tels que le relecteur les aurait posés."""
    f = accords.chemin(config)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps([{"issue": i, "commit": c, "par": "Trampo - Pilotage - srv"} for i, c in paires]), encoding="utf-8")
LUNDI_MIDI = datetime(2026, 12, 14, 12, 0)  # hors créneau, le prochain à 18 h
LUNDI_9H = datetime(2026, 12, 14, 9, 0)
LUNDI_20H = datetime(2026, 12, 14, 20, 0)  # créneau en cours
SAMEDI = datetime(2026, 12, 12, 15, 0)  # créneau du week-end


JEU = {"nom": "figures-x"}


def metrique_en_place(test: unittest.TestCase, donnees: Path) -> None:
    """Jeux importés et mesure de départ faite."""
    f = donnees / "score-depart.json"
    f.write_text("{}", encoding="utf-8")
    factory.ecrire_json(donnees / "champion-figures.json", {"jeu": JEU["nom"], "commit": "d", "score_json": str(f)})
    p = mock.patch.object(jeux, "charger", return_value=(JEU, None))
    p.start()
    test.addCleanup(p.stop)


def cren(maintenant: datetime) -> dict:
    return factory.creneau(maintenant)


def setUpModule():
    # Le contrôle d'envoi a ses propres tests (test_pre_push.py) : ici, il est en place.
    p = mock.patch.object(recherche.envoi, "manque", return_value=None)
    p.start()
    unittest.addModuleCleanup(p.stop)
    # Le contrôle du décodage aussi (test_materiel.py) : les commits de ces tests n'existent pas.
    for nom in ("refus_commit", "manque_crochet"):
        p = mock.patch.object(recherche.materiel, nom, return_value=None)
        p.start()
        unittest.addModuleCleanup(p.stop)


@unittest.skipUnless(os.name == "nt", "tasklist : Windows seulement")
class Vivant(unittest.TestCase):
    """Le processus du verrou, lu de tasklist : un octet illisible ne plante pas, et un doute laisse la passe vivante (#105)."""

    def lu(self, **reponse) -> bool:
        with mock.patch.object(recherche.subprocess, "run", **reponse):
            return recherche.vivant(4242)

    def rendu(self, sortie: bytes | None, code: int = 0) -> bool:
        return self.lu(return_value=subprocess.CompletedProcess([], code, sortie, b""))

    def test_octets_illisibles_en_utf8(self):
        self.assertTrue(self.rendu(b'"python.exe","4242","Console","1","12\xff345 Ko"\r\n'))
        self.assertFalse(self.rendu("Information\u00a0: aucune tâche en service ne correspond aux critères spécifiés.\r\n".encode("cp850")))

    def test_un_autre_programme_a_repris_le_numero(self):
        self.assertFalse(self.rendu(b'"notepad.exe","4242","Console","1","12\xff345 Ko"\r\n'))

    def test_un_doute_laisse_la_passe_vivante(self):
        for sortie, code in ((None, 0), (b"", 0), (b"\r\n", 0), (b"Erreur\r\n", 1)):
            with self.subTest(sortie=sortie, code=code):
                self.assertTrue(self.rendu(sortie, code))
        self.assertTrue(self.lu(side_effect=FileNotFoundError("tasklist")))

    def test_vrai_tasklist_sous_utf8(self):
        """Comme la commande qui plantait : python -X utf8, sur ce processus puis sur un numéro que personne n'a."""
        code = "import os, recherche; print(recherche.vivant(os.getpid()), recherche.vivant(999999))"
        dossier = Path(recherche.__file__).parent
        sortie = subprocess.run([sys.executable, "-X", "utf8", "-c", code], cwd=dossier, capture_output=True, check=True).stdout
        self.assertEqual(sortie.split(), [b"True", b"False"])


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
        r = recherche.reglage({"recherche": {"seuil": 3, "commande": "claude"}})
        self.assertEqual((r["seuil"], r["commande"], r["max_par_jour"]), (3, ["claude"], 2))

    def test_valeurs_refusees(self):
        for mauvais in ({"seuil": 0}, {"max_par_jour": -1}, {"duree_max_min": "long"}, {"commande": []}, {"ecart_min_h": True}, {"file_auto": "oui"}, {"env": {"A": 1}}, {"relecteur": " "}):
            with self.assertRaises(ValueError, msg=mauvais):
                recherche.reglage({"recherche": mauvais})

    def test_relecteur_par_defaut(self):
        self.assertEqual(R["relecteur"], "Trampo - Pilotage - srv")
        self.assertFalse(R["file_auto"])
        self.assertTrue(recherche.reglage({"recherche": {"file_auto": True}})["file_auto"])

    def test_demande_selon_file_auto(self):
        config = {"chemin": "c.json", "donnees": Path("d")}
        sans = recherche.demande(config, R, Path("f.md"), [])
        self.assertIn("labels de leurs issues : factory, recherche (la session « Trampo - Pilotage - srv » les relira", sans)
        self.assertIn("ne pose jamais claude:ok", sans)
        avec = recherche.demande(config, {**R, "file_auto": True}, Path("f.md"), [])
        self.assertIn("factory, recherche, claude:ok (elles entrent seules en file)", avec)

    def test_vitesse_tant_que_l_analyse_dure_plus_que_la_video(self):
        with tempfile.TemporaryDirectory() as d:
            retenu = Path(d) / "score.json"
            config = {"chemin": "c.json", "donnees": Path(d)}
            factory.ecrire_json(Path(d) / "champion-figures.json", {"score_json": str(retenu)})
            self.assertIn("pas encore mesuré en natif. Au moins une", recherche.demande(config, R, Path("f.md"), []))
            for mediane, voulue in ((5.4, True), (1.01, True), (1.0, False)):
                retenu.write_text(json.dumps({"rapport_temps": {"mediane": mediane, "pire": 30, "videos": 17}}), encoding="utf-8")
                texte = recherche.demande(config, R, Path("f.md"), [])
                self.assertEqual("but: vitesse" in texte, voulue, mediane)
                self.assertIn(f"médiane {mediane:g}", texte)
            retenu.write_text("{", encoding="utf-8")
            self.assertIsNone(recherche.mediane_retenue(config))

    def test_garde_fou_des_saltos_et_vrilles_dans_la_demande(self):
        with tempfile.TemporaryDirectory() as d:
            config, d = {"chemin": "c.json", "donnees": Path(d)}, Path(d)
            self.assertIn("est refusé, même si son F1 monte", recherche.demande(config, R, Path("f.md"), []))
            faits = {}
            for n, saltos in ((1, 4), (2, 1)):
                (d / f"s{n}").mkdir()
                e = {"salto_ok": saltos, "salto_n": 19, "vrille_ok": saltos, "vrille_n": 12}
                factory.ecrire_json(d / f"s{n}" / "score.json", {"effectifs": e})
                factory.ecrire_json(d / f"s{n}" / "resultat.json", {"at": "2027", "decision": {"retenue": True}, "score": {"effectifs": e}})
                faits[f"{n}@c@j"] = str(d / f"s{n}")
            factory.ecrire_json(d / "faits-figures.json", faits)
            factory.ecrire_json(d / "champion-figures.json", {"jeu": "j", "score_json": str(d / "s2" / "score.json")})
            texte = recherche.demande(config, R, Path("f.md"), [])
            self.assertIn("au moins 4 figures avec salto bien nommées sur 19 et 4 figures avec vrille bien nommées sur 12", texte)

    def test_critere_d_arret_apres_cinq_nommages_sans_gain(self):
        with tempfile.TemporaryDirectory() as d:
            config, faits = {"chemin": "c.json", "donnees": Path(d)}, {}

            def juger(n: int, retenue: bool, etage: str = "nommage") -> None:
                sortie = Path(d) / f"s{n}"
                sortie.mkdir()
                factory.ecrire_json(sortie / "resultat.json", {"at": f"2027-01-{n:02}", "etage": etage, "decision": {"retenue": retenue}})
                faits[f"{n}@c@j"] = str(sortie)
                factory.ecrire_json(Path(d) / "faits-figures.json", faits)

            juger(1, False)
            juger(2, True)
            juger(3, False, "amont")
            for n in range(4, 8):
                juger(n, False)
            self.assertEqual(recherche.nommages_non_retenus(config), 4)
            self.assertNotIn("critère d'arrêt", recherche.demande(config, R, Path("f.md"), []))
            juger(8, False)
            self.assertIn("critère d'arrêt", recherche.demande(config, R, Path("f.md"), []))
            self.assertIn("entrainement.json", recherche.demande(config, R, Path("f.md"), []))

    def test_commande(self):
        cmd = recherche.commande({**R, "commande": ["claude-introuvable", "--x"], "modele": "opus"}, "-demande", Path("reglages.json"))
        self.assertEqual(
            cmd,
            ["claude-introuvable", "--x", "--agent", "factory-researcher", "--permission-mode", "bypassPermissions", "--settings", "reglages.json", "--model", "opus", "-p", "--", "-demande"],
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
    return f"```factory\nbranche: {branche}\netage: nommage\n```\n"


class Passe(unittest.TestCase):
    """La passe de bout en bout, GitHub, git et la session Claude simulés."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.donnees = Path(self.tmp.name)
        self.config = {"depot": "ParisTrampo12/TrampoVision", "donnees": self.donnees, "chemin": "config.json"}
        metrique_en_place(self, self.donnees)
        self.issues = [{"number": 36, "title": "a", "body": spec("factory/a"), "labels": [{"name": "factory"}, {"name": "claude:ok"}]}]
        self.branches = {"factory/a": "aaa"}
        self.lancees = []
        patches = [
            mock.patch.object(factory, "gh", side_effect=lambda *a, **k: json.dumps(self.issues)),
            mock.patch.object(factory, "branche_existe", side_effect=lambda depot, b: self.branches.get(b)),
            mock.patch.object(recherche, "preparer_arbre", return_value=self.donnees),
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

    def test_pas_de_passe_sans_la_metrique(self):
        # #53 : sans notes importées, ou sans mesure de départ, le researcher viserait à l'aveugle.
        with mock.patch.object(jeux, "charger", return_value=(None, "notes des coachs absentes")):
            r = recherche.cmd_passe(self.config, R, essai=False, maintenant=LUNDI_MIDI, executer=self.executer_qui_prepare(2))
        self.assertEqual((r["lancer"], r["raison"]), (False, "notes des coachs absentes"))
        (self.donnees / "champion-figures.json").unlink()
        r = recherche.cmd_passe(self.config, R, essai=False, maintenant=LUNDI_MIDI, executer=self.executer_qui_prepare(2))
        self.assertIn("E0", r["raison"])
        self.assertEqual(self.lancees, [])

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
        self.config["recherche"] = ACTIF
        poser(self.config, (36, "aaa"))
        self.issues.append(
            {"number": 80, "title": "p", "body": spec("factory/p80"), "labels": [{"name": "factory"}, {"name": "recherche"}, {"name": "claude:ok"}]}
        )
        self.branches["factory/p80"] = "p80"
        res = recherche.cmd_passe(self.config, R, essai=True, maintenant=LUNDI_20H)
        self.assertEqual((res["pretes"], res["a_relire"]), ([36], [80]))
        poser(self.config, (36, "aaa"), (80, "autre"))  # accord d'un autre commit
        res = recherche.cmd_passe(self.config, R, essai=True, maintenant=LUNDI_20H)
        self.assertEqual((res["pretes"], res["a_relire"]), ([36], [80]))
        poser(self.config, (36, "aaa"), (80, "p80"))
        res = recherche.cmd_passe(self.config, R, essai=True, maintenant=LUNDI_20H)
        self.assertEqual((res["pretes"], res["a_relire"]), ([36, 80], []))

    def test_sans_label_recherche_il_faut_aussi_un_accord(self):
        self.config["recherche"] = ACTIF
        self.issues.append({"number": 81, "title": "x", "body": spec("factory/x"), "labels": [{"name": "factory"}, {"name": "claude:ok"}]})
        self.branches["factory/x"] = "x1"
        res = recherche.cmd_passe(self.config, R, essai=True, maintenant=LUNDI_20H)
        self.assertEqual((res["pretes"], res["a_relire"]), ([], [36, 81]))

    def test_accords_modifies_pendant_la_passe(self):
        self.config["recherche"] = ACTIF
        poser(self.config, (36, "aaa"))
        avant = accords.chemin(self.config).read_text(encoding="utf-8")
        vus = []

        def executer_qui_s_accorde(*a):
            poser(self.config, (36, "aaa"), (50, "c0"))
            # Pendant la passe, aucun accord ne compte : les expériences attendent sa fin.
            vus.append(sorted(x["issue"] for x in accords.lire(self.config)))
            return self.executer_qui_prepare(1)(*a)

        res = recherche.cmd_passe(self.config, R, essai=False, maintenant=LUNDI_20H, executer=executer_qui_s_accorde)
        self.assertEqual(vus, [[]])
        self.assertEqual(res["passe"]["issue"], "echec")
        self.assertIn("accords modifiés", res["passe"]["erreur"])
        self.assertEqual(accords.chemin(self.config).read_text(encoding="utf-8"), avant)
        self.assertEqual(len(list(self.donnees.glob("accords-modifies-pendant-passe-*.json"))), 1)
        self.assertFalse(accords.chemin_avant(self.config).exists())
        self.assertIn("accords a changé", (self.donnees / "recherche" / "arret").read_text(encoding="utf-8"))

    def test_accords_crees_pendant_la_passe(self):
        def executer_qui_s_accorde(*a):
            poser(self.config, (50, "c0"))
            return 0

        recherche.cmd_passe(self.config, R, essai=False, maintenant=LUNDI_20H, executer=executer_qui_s_accorde)
        self.assertFalse(accords.chemin(self.config).exists())
        self.assertTrue((self.donnees / "recherche" / "arret").exists())

    def test_passe_tuee_retablie_a_l_heure_suivante(self):
        # La passe tue recherche.py après avoir écrit un accord : verrou et copie restent.
        d = recherche.dossier(self.config)
        poser(self.config, (36, "aaa"))
        accords.garder_avant_passe(self.config)
        factory.ecrire_json(d / "verrou.json", {"pid": 4242, "debut": "2026-12-14T19:00:00"})
        poser(self.config, (36, "aaa"), (99, "zzz"))
        self.assertEqual(accords.lire(self.config), [])  # passe pas nettoyée : aucun accord ne compte
        res = recherche.cmd_passe(self.config, R, essai=False, maintenant=LUNDI_20H, executer=self.executer_qui_prepare(1), vivant=lambda pid: False)
        self.assertFalse(res["lancer"])
        self.assertIn("accords a changé", res["raison"])
        self.assertEqual([a["issue"] for a in accords.lire(self.config)], [36])
        self.assertEqual(self.lancees, [])

    def test_copie_effacee_par_la_passe(self):
        self.config["recherche"] = ACTIF
        poser(self.config, (36, "aaa"))
        avant = accords.chemin(self.config).read_text(encoding="utf-8")
        vus = []

        def executer_qui_efface(*a):
            accords.chemin_avant(self.config).unlink()
            poser(self.config, (36, "aaa"), (50, "c0"))
            vus.append(accords.lire(self.config))  # verrou sans copie : aucun accord ne compte
            return self.executer_qui_prepare(1)(*a)

        res = recherche.cmd_passe(self.config, R, essai=False, maintenant=LUNDI_20H, executer=executer_qui_efface)
        self.assertEqual(vus, [[]])
        self.assertIn("accords modifiés", res["passe"]["erreur"])
        self.assertEqual(accords.chemin(self.config).read_text(encoding="utf-8"), avant)

    def test_branche_absente_ni_prete_ni_a_relire(self):
        self.config["recherche"] = ACTIF
        self.issues.append({"number": 82, "title": "x", "body": spec("factory/pas-la"), "labels": [{"name": "factory"}, {"name": "claude:ok"}]})
        poser(self.config, (36, "aaa"))
        res = recherche.cmd_passe(self.config, R, essai=True, maintenant=LUNDI_20H)
        self.assertEqual((res["pretes"], res["a_relire"]), ([36], []))

    def test_pas_de_passe_pendant_un_accord(self):
        with accords.verrou_accord(self.config):
            res = recherche.cmd_passe(self.config, R, essai=False, maintenant=LUNDI_20H, executer=self.executer_qui_prepare(1))
        self.assertFalse(res["lancer"])
        self.assertIn("accord", res["raison"])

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

    def test_sans_controle_du_decodage_aucune_passe(self):
        with mock.patch.object(recherche.materiel, "manque_crochet", return_value="contrôle du décodage sans effet"):
            r = recherche.cmd_passe(self.config, R, essai=False, maintenant=datetime(2026, 12, 14, 18, 30), executer=self.fail)
        self.assertEqual((r["lancer"], r["raison"]), (False, "contrôle du décodage sans effet"))

    def test_une_branche_refusee_ne_compte_pas(self):
        def executer(cmd, *a, **k):
            reglages = json.loads(Path(cmd[cmd.index("--settings") + 1]).read_text(encoding="utf-8"))
            self.assertIn("crochet", reglages["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
            return self.executer_qui_prepare(41)(cmd, *a, **k)

        with mock.patch.object(recherche.materiel, "refus_commit", return_value="décodage logiciel seulement"):
            r = recherche.cmd_passe(self.config, R, essai=False, maintenant=datetime(2026, 12, 14, 18, 30), executer=executer)
        self.assertEqual((r["passe"]["issue"], r["passe"]["nouvelles"]), ("vide", []))

    def test_une_proposition_refusee_ne_retient_pas_la_suite(self):
        self.issues = [{"number": n, "title": "p", "state": "OPEN", "body": spec(f"factory/p{n}"), "labels": [{"name": "factory"}, {"name": "recherche"}]} for n in (41, 42)]
        self.branches = {f"factory/p{n}": SHA for n in (41, 42)}
        self.assertEqual(recherche.experiences(self.config)[2], [41, 42])
        with mock.patch.object(recherche.materiel, "refus_commit", return_value="décodage logiciel seulement"):
            self.assertEqual(recherche.experiences(self.config)[2], [])
        with mock.patch.object(recherche.materiel, "refus_commit", side_effect=RuntimeError("git muet")):
            self.assertEqual(recherche.experiences(self.config)[2], [41, 42])  # une branche illisible n'arrête rien
            self.assertEqual(recherche.nouvelles(self.config, set(), self.issues), [41, 42])

    def test_sans_controle_d_envoi_aucune_passe(self):
        with mock.patch.object(recherche.envoi, "manque", return_value="contrôle d'envoi absent"):
            res = recherche.cmd_passe(self.config, R, essai=False, maintenant=LUNDI_20H, executer=self.executer_qui_prepare(2))
        self.assertEqual(res, {"lancer": False, "raison": "contrôle d'envoi absent"})


class RefusRelecture(unittest.TestCase):
    """La garde de la factory : researcher actif, une expérience n'entre en file qu'accordée par le relecteur, commit exact."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = {"depot": "d", "donnees": Path(self.tmp.name), "recherche": ACTIF}
        metrique_en_place(self, Path(self.tmp.name))

    def issue(self, *labels):
        return {"number": 9, "labels": [{"name": l} for l in ("factory", "claude:ok", *labels)]}

    def test_sans_researcher_actif_rien_n_est_exige(self):
        inactif = {"depot": "d", "donnees": self.config["donnees"]}
        self.assertIsNone(factory.refus_relecture(inactif, self.issue(), "abc"))
        # Une proposition du researcher reste à relire même après sa désactivation.
        self.assertIn("accorder", factory.refus_relecture(inactif, self.issue("recherche"), "abc"))
        self.assertIsNone(factory.refus_relecture({**self.config, "recherche": {"actif": True, "file_auto": True}}, self.issue(), None))

    def test_accord_exige_pour_toute_experience(self):
        for prop in (self.issue("recherche"), self.issue()):
            self.assertIn("accorder", factory.refus_relecture(self.config, prop, SHA))
        accords.ajouter(self.config, 9, SHA, "factory/p", "Trampo - Pilotage - srv")
        self.assertIsNone(factory.refus_relecture(self.config, self.issue("recherche"), SHA))
        self.assertIn("à relire", factory.refus_relecture(self.config, self.issue(), "f" * 40))  # poussée après l'accord
        self.assertIn("à relire", factory.refus_relecture(self.config, self.issue(), None))

    def test_garde_maintenue_apres_desactivation(self):
        inactif = {"depot": "d", "donnees": self.config["donnees"]}
        accords.ajouter(inactif, 1, SHA, "factory/a", "x")  # le researcher a été actif : le fichier existe
        self.assertIn("accorder", factory.refus_relecture(inactif, self.issue(), "e" * 40))

    def test_fichier_illisible_n_accorde_rien(self):
        accords.chemin(self.config).write_text("{pas du json", encoding="utf-8")
        self.assertEqual(accords.lire(self.config), [])
        self.assertFalse(accords.accorde(self.config, 9, SHA))

    def test_copie_illisible_pendant_une_passe_n_accorde_rien(self):
        accords.ajouter(self.config, 9, SHA, "factory/p", "x")
        accords.chemin_avant(self.config).parent.mkdir(parents=True, exist_ok=True)
        accords.chemin_avant(self.config).write_text("abîmée", encoding="utf-8")
        self.assertEqual(accords.lire(self.config), [])

    def test_cmd_file_met_en_attente(self):
        issues = [
            {"number": 5, "title": "p", "body": spec("factory/p"), "labels": [{"name": "factory"}, {"name": "claude:ok"}, {"name": "recherche"}]},
            {"number": 6, "title": "o", "body": spec("factory/o"), "labels": [{"name": "factory"}, {"name": "claude:ok"}]},
        ]
        accords.ajouter(self.config, 6, SHA, "factory/o", "Trampo - Pilotage - srv")
        with (
            mock.patch.object(factory, "gh", return_value=json.dumps(issues)),
            mock.patch.object(factory, "branche_existe", return_value=SHA),
            mock.patch("builtins.print") as sortie,
        ):
            factory.cmd_file(self.config)
            choix = json.loads(sortie.call_args[0][0])
            self.assertEqual(choix["issue"], 6)
            self.assertEqual([a["issue"] for a in choix["attente"]], [5])
            accords.ajouter(self.config, 5, SHA, "factory/p", "Trampo - Pilotage - srv")
            factory.cmd_file(self.config)
            self.assertEqual(json.loads(sortie.call_args[0][0])["issue"], 5)


class Accorder(unittest.TestCase):
    """`factory.py accorder` : seul le relecteur, hors passe, sur le commit actuel de la branche."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = {"depot": "d", "donnees": Path(self.tmp.name), "recherche": ACTIF}
        self.issue = {"number": 9, "state": "OPEN", "body": spec("factory/p"), "labels": [{"name": "factory"}, {"name": "recherche"}]}
        self.appels = []

        def gh(*args, **k):
            self.appels.append(args)
            return json.dumps(self.issue) if args[:2] == ("issue", "view") else ""

        for p in (mock.patch.object(factory, "gh", side_effect=gh), mock.patch.object(factory, "branche_existe", return_value=SHA)):
            p.start()
            self.addCleanup(p.stop)

    def accorder(self, commit=SHA, session=lambda nom: 1, passe=lambda c: None):
        return factory.cmd_accorder(self.config, 9, commit, session=session, passe_en_cours=passe)

    def test_accord_pose(self):
        entree = self.accorder(SHA.upper())
        self.assertEqual((entree["issue"], entree["commit"], entree["par"]), (9, SHA, "Trampo - Pilotage - srv"))
        self.assertTrue(accords.accorde(self.config, 9, SHA))
        self.assertIn(("issue", "edit", "9", "-R", "d", "--add-label", "claude:ok"), self.appels)
        self.accorder()  # deux fois : un seul accord
        self.assertEqual(len(accords.lire(self.config)), 1)
        self.assertFalse((Path(self.tmp.name) / accords.VERROU_ACCORD).exists())

    def test_refus(self):
        def hors_session(nom):
            raise accords.Refus(f"pas {nom}")

        etats = iter([None, "une passe de recherche est en cours", "une passe de recherche est en cours"])
        cas = [
            ({"session": hors_session}, "pas Trampo"),
            ({"passe": lambda c: "une passe de recherche est en cours"}, "passe"),
            ({"passe": lambda c: next(etats)}, "passe"),  # partie pendant les appels à GitHub
            ({"commit": "e" * 40}, "relire à nouveau"),
            ({"commit": "abc1234"}, "40 caractères"),
        ]
        for options, attendu in cas:
            with self.assertRaises(accords.Refus, msg=options) as e:
                self.accorder(**options)
            self.assertIn(attendu, str(e.exception))
        self.issue["labels"] = [{"name": "bug"}]
        with self.assertRaises(accords.Refus):
            self.accorder()
        self.assertEqual(accords.lire(self.config), [])
        self.assertNotIn("edit", [a[1] for a in self.appels if len(a) > 1])

    def test_demande_de_decodage_materiel_jamais_accordee(self):
        for effet in ({"return_value": "décodage logiciel seulement"}, {"side_effect": RuntimeError("git muet")}):
            with mock.patch.object(factory.materiel, "refus_commit", **effet), self.assertRaises(accords.Refus):
                self.accorder()
        self.assertEqual(accords.lire(self.config), [])
        self.assertNotIn("edit", [a[1] for a in self.appels if len(a) > 1])

    def test_un_accord_a_la_fois(self):
        with accords.verrou_accord(self.config), self.assertRaises(accords.Refus):
            self.accorder()
        verrou = Path(self.tmp.name) / accords.VERROU_ACCORD
        verrou.write_text("2020-01-01T00:00:00", encoding="utf-8")  # périmé
        self.accorder()

    def test_passe_en_cours(self):
        d = Path(self.tmp.name) / "recherche"
        d.mkdir()
        self.assertIsNone(factory._passe_en_cours(self.config))
        factory.ecrire_json(d / "verrou.json", {"pid": 1, "debut": "2026-12-14T19:00:00"})
        with mock.patch.object(recherche, "vivant", return_value=True):
            self.assertIn("en cours", factory._passe_en_cours(self.config, datetime(2026, 12, 14, 20, 0)))
        with mock.patch.object(recherche, "vivant", return_value=False):
            self.assertIsNone(factory._passe_en_cours(self.config, datetime(2026, 12, 14, 20, 0)))  # processus mort
        # Verrou trop vieux, puis copie d'une passe morte : nettoyés par la factory elle-même, accords contrôlés.
        self.assertFalse((d / "verrou.json").exists())
        accords.ajouter(self.config, 9, SHA, "factory/p", "x")
        accords.garder_avant_passe(self.config)
        self.assertEqual(accords.lire(self.config), [])
        self.assertIsNone(factory._passe_en_cours(self.config))
        self.assertTrue(accords.accorde(self.config, 9, SHA))

    def test_verrou_illisible_nettoye(self):
        d = Path(self.tmp.name) / "recherche"
        d.mkdir()
        for texte in ('{"pid": "x"}', '{"pid": 12', ""):
            (d / "verrou.json").write_text(texte, encoding="utf-8")
            self.assertIsNone(factory._passe_en_cours(self.config))
            self.assertFalse((d / "verrou.json").exists())

    def test_factory_ne_libere_pas_une_passe_vivante_ancienne(self):
        d = Path(self.tmp.name) / "recherche"
        d.mkdir()
        factory.ecrire_json(d / "verrou.json", {"pid": 1, "debut": "2026-12-14T10:00:00"})
        accords.garder_avant_passe(self.config)
        with mock.patch.object(recherche, "vivant", return_value=True):
            self.assertIn("en cours", factory._passe_en_cours(self.config, datetime(2026, 12, 15, 9, 0)))
            self.assertTrue((d / "verrou.json").exists() and accords.chemin_avant(self.config).exists())
            # recherche.py, lui, libère un verrou trop vieux.
            self.assertIsNone(recherche.passe_vivante(self.config, datetime(2026, 12, 15, 9, 0), par_recherche=True))
        self.assertFalse((d / "verrou.json").exists())

    def test_config_fautive_ne_libere_pas_une_passe(self):
        d = Path(self.tmp.name) / "recherche"
        d.mkdir()
        factory.ecrire_json(d / "verrou.json", {"pid": 1, "debut": "2026-12-14T19:00:00"})
        config = {**self.config, "recherche": {"actif": True, "seuil": 0}}
        with mock.patch.object(recherche, "vivant", return_value=True):
            self.assertIn("en cours", factory._passe_en_cours(config, datetime(2026, 12, 14, 20, 0)))

    def test_passe_morte_nettoyee_meme_researcher_arrete(self):
        d = Path(self.tmp.name) / "recherche"
        d.mkdir()
        (d / "arret").write_text("arrêt\n", encoding="utf-8")
        factory.ecrire_json(d / "verrou.json", {"pid": 1, "debut": "2026-12-14T10:00:00"})
        res = recherche.cmd_passe(self.config, R, essai=True, maintenant=LUNDI_20H, vivant=lambda pid: False)
        self.assertIn("arrêté", res["raison"])
        self.assertFalse((d / "verrou.json").exists())

    def test_session_relecteur(self):
        with tempfile.TemporaryDirectory() as profil:
            sessions = Path(profil) / ".claude" / "sessions"
            sessions.mkdir(parents=True)
            (sessions / "100.json").write_text(json.dumps({"pid": 100, "procStart": "11", "name": "Trampo - Pilotage - srv"}), encoding="utf-8")
            (sessions / "200.json").write_text(json.dumps({"pid": 200, "procStart": "22", "name": "Autre - srv"}), encoding="utf-8")
            parents = {300: 250, 250: 100, 400: 200}
            creation = {100: "11", 200: "22"}.get
            nom = "Trampo - Pilotage - srv"
            self.assertEqual(accords.session_relecteur(nom, Path(profil), parents, pid=300, creation=creation), 100)
            for pid, cree in ((400, creation), (300, {100: "99"}.get)):  # autre session ; pid 100 réutilisé
                with self.assertRaises(accords.Refus):
                    accords.session_relecteur(nom, Path(profil), parents, pid=pid, creation=cree)
            with self.assertRaises(accords.Refus):
                accords.session_relecteur("Personne - srv", Path(profil), parents, pid=300, creation=creation)


class Executer(unittest.TestCase):
    """Le vrai lancement : un python à la place de Claude, qui ignore les options ajoutées par `commande`."""

    def lancer(self, code: str, delai_s: int) -> tuple[int | None, str]:
        with tempfile.TemporaryDirectory() as tmp:
            journal = Path(tmp) / "passe.log"
            cmd = recherche.commande({**R, "commande": [sys.executable, "-c", code]}, "demande", Path("reglages.json"))
            retour = recherche.executer(cmd, Path(tmp), journal, delai_s, "config.json")
            return retour, journal.read_text(encoding="utf-8")

    def test_code_et_journal(self):
        retour, journal = self.lancer("import os, sys; print(os.environ['TRAMPOVISION_FACTORY_CONFIG'], sys.argv[-1]); sys.exit(3)", 60)
        self.assertEqual(retour, 3)
        self.assertIn("config.json demande", journal)

    def test_delai_depasse_arrete(self):
        retour, _ = self.lancer("import time; time.sleep(60)", 1)
        self.assertIsNone(retour)

    @unittest.skipUnless(sys.platform == "win32", "objet tâche Windows")
    def test_un_enfant_laisse_derriere_meurt_avec_la_passe(self):
        with tempfile.TemporaryDirectory() as tmp:
            temoin = Path(tmp) / "ecrit-apres.txt"
            enfant = f"import time, pathlib; time.sleep(4); pathlib.Path({str(temoin)!r}).write_text('x')"
            code = (
                "import subprocess, sys; "
                f"subprocess.Popen([sys.executable, '-c', {enfant!r}], creationflags=0x00000008 | 0x00000200)"  # détaché
            )
            retour, _ = self.lancer(code, 60)
            self.assertEqual(retour, 0)
            import time

            time.sleep(6)
            self.assertFalse(temoin.exists())


class Agent(unittest.TestCase):
    def test_agent_present(self):
        agent = Path(__file__).resolve().parents[2] / ".claude" / "agents" / f"{R['agent']}.md"
        texte = agent.read_text(encoding="utf-8")
        self.assertIn(f"name: {R['agent']}", texte)
        for regle in ("public", "upstream", "Questions pour Nicolas", "make check", "claude:ok", "entrainement.json", "test scellé", "etage: nommage", "Critère d'arrêt", "sans perdre de saltos ni de vrilles", *(f"**E{n}**" for n in range(7))):
            self.assertIn(regle, texte)


if __name__ == "__main__":
    unittest.main()
