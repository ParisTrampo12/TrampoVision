"""Tests du juge des figures nommées (#53) : compte, règle, jeux sans fuite, test scellé. Tout est fabriqué (stdlib seule)."""

import csv
import io
import json
import random
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import accords  # noqa: E402
import factory  # noqa: E402
import figures  # noqa: E402
import jeux  # noqa: E402
import juge  # noqa: E402


def fig(saltos=0, sens="", demi=0, position="straight", simple="") -> dict:
    return {"somersaults": saltos, "direction": sens, "halfTwists": demi, "position": position, "figure_simple": simple}


CHANDELLE, BACK, BARANI = fig(), fig(1, "back", 0, "tuck"), fig(1, "front", 1, "pike")
ASSIS = fig(0, "", 0, "", "assis")


def note(apex: float, f: dict | None) -> dict:
    """Une étiquette : figure, raté (None) ou neutre ({})."""
    if f is None:
        return {"apexS": apex, "etat": "rate"}
    return {"apexS": apex, "etat": "figure", "figure": figures.figure(f)} if f else {"apexS": apex, "etat": "neutre"}


def rendu(apex: float, *noms: dict) -> dict:
    return {"apexS": apex, "propositions": list(noms)}


class Figure(unittest.TestCase):
    def test_memes_figures_ecrites_autrement(self):
        self.assertEqual(figures.cle(figures.figure(fig("1.00", "back", "0", "tuck"))), figures.cle(figures.figure(BACK)))
        # Sans salto, le sens ne compte pas ; une figure simple dite par ses champs se compare par eux.
        self.assertEqual(figures.cle(figures.figure(fig(0, "front"))), figures.cle(figures.figure(CHANDELLE)))
        self.assertEqual(figures.cle(figures.figure(fig(simple="chandelle"))), figures.cle(figures.figure(CHANDELLE)))

    def test_figure_simple_sans_position(self):
        self.assertEqual(figures.cle(figures.figure(ASSIS)), "simple:assis")
        self.assertNotEqual(figures.cle(figures.figure(ASSIS)), figures.cle(figures.figure(fig(0, "", 0, "", "ecart"))))

    def test_incomplete(self):
        for f in (fig(1, ""), fig(position=""), fig(saltos=""), fig(demi=None)):
            self.assertIsNone(figures.figure(f))

    def test_valeurs_refusees(self):
        for f in (fig(0.3), fig("x"), fig(position="layout"), fig(1, "avant"), fig(demi=1.5), fig(-1), fig(float("nan")), fig(True)):
            with self.subTest(f=f), self.assertRaises(ValueError):
                figures.figure(f)

    def test_etiquette_de_plusieurs_personnes(self):
        e = lambda *n: figures.etiquette(list(n))["etat"]  # noqa: E731
        rate = {**CHANDELLE, "rate": True}
        self.assertEqual(e(BACK, BACK, BARANI), "figure")
        self.assertEqual(e(BACK, BARANI), "neutre")  # avis partagés : personne ne tranche à leur place
        self.assertEqual(e(BACK, rate), "neutre")
        self.assertEqual(e(rate), "rate")
        self.assertEqual(e(fig(saltos="", demi="", position="")), "neutre")  # pas sûr, rien de rempli
        self.assertEqual(e(BACK, fig(saltos="", demi="", position="")), "figure")


class Apparier(unittest.TestCase):
    def test_un_pour_un_et_tolerance(self):
        self.assertEqual(figures.apparier([1.0], [1.3]), [(0, 0)])  # 0,3 s juste
        self.assertEqual(figures.apparier([1.0], [1.31]), [])
        self.assertEqual(len(figures.apparier([1.0], [0.9, 1.1])), 1)

    def test_le_plus_de_paires_puis_le_plus_proche(self):
        # Le plus proche d'abord (1,2 avec 1,25) laisserait 1,0 seul : deux paires existent.
        self.assertEqual(figures.apparier([1.0, 1.2], [1.25, 1.45]), [(0, 0), (1, 1)])
        self.assertEqual(figures.apparier([1.0], [1.2, 0.95]), [(0, 1)])

    def test_contre_la_recherche_complete(self):
        import itertools

        alea = random.Random(3)
        for _ in range(150):
            a = [round(alea.uniform(0, 1.5), 2) for _ in range(alea.randint(0, 4))]
            b = [round(alea.uniform(0, 1.5), 2) for _ in range(alea.randint(0, 4))]
            meilleur = (0, 0.0)
            petit, grand = (a, b) if len(a) <= len(b) else (b, a)
            for perm in itertools.permutations(range(len(grand)), len(petit)):
                d = [abs(petit[i] - grand[j]) for i, j in enumerate(perm)]
                ok = [x for x in d if x <= figures.TOLERANCE_S + 1e-9]
                meilleur = min(meilleur, (-len(ok), sum(ok)))
            paires = figures.apparier(a, b)
            self.assertEqual(len(paires), -meilleur[0])
            self.assertAlmostEqual(sum(abs(a[i] - b[j]) for i, j in paires), meilleur[1])
            self.assertEqual(len({i for i, _ in paires}), len(paires))
            self.assertEqual(len({j for _, j in paires}), len(paires))


class Compter(unittest.TestCase):
    def test_f1(self):
        notes = [note(1, BACK), note(2, BARANI), note(3, CHANDELLE), note(4, None), note(5, {}), note(6, ASSIS)]
        rendus = [
            rendu(1.1, BACK),  # juste
            rendu(2.0, BACK, BARANI),  # faux, mais dans les trois premières
            rendu(4.0, BACK),  # extrait raté : saut en trop
            rendu(5.0, BACK),  # extrait neutre : nulle part
            rendu(6.0, ASSIS),  # juste, figure simple
            rendu(9.0, BACK),  # sans note : saut en trop
        ]
        c = figures.compter(notes, rendus)
        attendu = {"notees": 4, "retrouves": 3, "justes": 2, "top3": 3, "rendus": 5, "rates": 1, "rates_rendus": 1, "neutres": 1, "sans_note": 1}
        self.assertEqual({k: c[k] for k in attendu}, attendu)
        self.assertAlmostEqual(figures.f1(c), 2 * 2 / (5 + 4))
        self.assertEqual((c["salto_ok"], c["salto_n"], c["vrille_ok"], c["vrille_n"]), (1, 2, 0, 1))
        # Étages, sur les trois sauts retrouvés : l'assis n'a pas de position.
        self.assertEqual((c["saltos_ok"], c["saltos_n"], c["sens_ok"], c["sens_n"]), (3, 3, 1, 2))
        self.assertEqual((c["vrilles_ok"], c["vrilles_n"], c["position_ok"], c["position_n"]), (2, 3, 1, 2))

    def test_saut_sans_nom_est_rendu_jamais_juste(self):
        c = figures.compter([note(1, BACK)], [rendu(1)])
        self.assertEqual((c["rendus"], c["retrouves"], c["justes"], c["saltos_ok"]), (1, 1, 0, 0))

    def test_quatrieme_proposition_ignoree(self):
        self.assertEqual(figures.compter([note(1, BACK)], [rendu(1, CHANDELLE, ASSIS, BARANI, BACK)])["top3"], 0)

    def test_vide(self):
        m = figures.mesurer({"v": figures.compter([], [])})
        self.assertEqual((m["score"], m["composantes"]), (0.0, {}))


def videos(n: int, justes: int, notees: int = 10, **plus) -> dict:
    """`n` vidéos identiques : `notees` sauts notés, tous rendus, `justes` bien nommés."""
    c = {**dict.fromkeys(figures.COMPTES, 0), "notees": notees, "rendus": notees, "retrouves": notees, "justes": justes, "top3": justes, **plus}
    return {f"v{i}": dict(c) for i in range(n)}


def mesure(par_video: dict, **plus) -> dict:
    return {"jeu": "j", "regle": figures.REGLE, "etage": "nommage", "videos": len(par_video), "par_video": par_video, **figures.mesurer(par_video), **plus}


def temps(x: float, n: int = 12) -> dict:
    return {"rapports_temps": [{f"v{i}": x for i in range(n)}], "rapport_temps": {"mediane": x, "pire": x, "videos": 3}}


CLUB = {"suivi": 0.86, "vols": 0.88}


class Decider(unittest.TestCase):
    def test_gain_net(self):
        d = figures.decider(mesure(videos(12, 6)), mesure(videos(12, 5)))
        self.assertTrue(d["retenue"])
        self.assertEqual((d["ecart"], d["part_positive"]), (10.0, 1.0))

    def test_gain_porte_par_une_seule_video(self):
        nouveau = videos(12, 5)
        nouveau["v0"].update(justes=9, top3=9)
        d = figures.decider(mesure(nouveau), mesure(videos(12, 5)))
        self.assertGreaterEqual(d["ecart"], 2)
        self.assertFalse(d["retenue"])
        self.assertIn("des tirages", d["raison"])

    def test_gain_sous_deux_points(self):
        nouveau = mesure(videos(12, 51, 100))
        d = figures.decider(nouveau, mesure(videos(12, 50, 100)))
        self.assertFalse(d["retenue"])
        self.assertIn("il en faut 2", d["raison"])
        self.assertTrue(figures.decider(mesure(videos(12, 52, 100)), mesure(videos(12, 50, 100)))["retenue"])  # 2 juste

    def test_top3_et_sauts_retrouves(self):
        contre = mesure(videos(12, 50, 100, top3=80))
        self.assertTrue(figures.decider(mesure(videos(12, 60, 100, top3=79)), contre)["retenue"])  # 1 point juste
        self.assertIn("top 3", figures.decider(mesure(videos(12, 60, 100, top3=78)), contre)["raison"])
        self.assertIn("sauts retrouvés", figures.decider(mesure(videos(12, 60, 100, top3=80, retrouves=98)), contre)["raison"])

    def test_saltos_et_vrilles_jamais_perdus(self):
        # Une figure par vidéo : 12 avec salto, 12 avec vrille en tout.
        m = lambda justes, saltos, vrilles, **p: mesure({v: {**c, "salto_ok": int(i < saltos), "vrille_ok": int(i < vrilles)} for i, (v, c) in enumerate(videos(12, justes, salto_n=1, vrille_n=1).items())}, **p)  # noqa: E731
        contre, hauts = m(5, 1, 1), {"salto_ok": 4, "vrille_ok": 4}
        self.assertTrue(figures.decider(m(6, 4, 4), contre, plus_hauts=hauts)["retenue"])  # l'égalité suffit
        d = figures.decider(m(6, 3, 4), contre, plus_hauts=hauts)
        self.assertEqual((d["retenue"], d["raison"]), (False, "saltos : 3 sur 12, 4 au moins"))
        self.assertEqual(figures.decider(m(6, 5, 2), contre, plus_hauts=hauts)["raison"], "vrilles : 2 sur 12, 4 au moins")
        # Le dernier retenu compte toujours, même sans plus haut connu.
        self.assertTrue(figures.decider(m(6, 1, 1), contre)["retenue"])
        self.assertIn("saltos : 0 sur 12, 1 au moins", figures.decider(m(6, 0, 1), contre)["raison"])
        # La vitesse aussi.
        rapide = {"etage": "amont", "garde_fou": CLUB, "garde_fou_reference": CLUB, "rapports_temps": [{f"v{i}": 0.5 for i in range(12)}] * 2}
        self.assertTrue(figures.decider(m(5, 4, 4, **rapide), contre, but="vitesse", plus_hauts=hauts)["retenue"])
        self.assertIn("vrilles : 3 sur 12", figures.decider(m(5, 4, 3, **rapide), contre, but="vitesse", plus_hauts=hauts)["raison"])

    def test_temps_contrainte(self):
        contre = mesure(videos(12, 5), **temps(0.8))
        self.assertTrue(figures.decider(mesure(videos(12, 6), **temps(1.0)), contre)["retenue"])
        self.assertIn("1 au plus", figures.decider(mesure(videos(12, 6), **temps(1.1)), contre)["raison"])
        self.assertFalse(figures.decider(mesure(videos(12, 6), rapport_nommage=1.2), contre)["retenue"])

    def test_amont_garde_fou_et_temps_obligatoires(self):
        contre = mesure(videos(12, 5))
        amont = lambda **p: mesure(videos(12, 6), **{"etage": "amont", **p})  # noqa: E731
        self.assertIn("non mesuré", figures.decider(amont(**temps(0.9)), contre)["raison"])
        self.assertIn("temps natif non mesuré", figures.decider(amont(garde_fou=CLUB, garde_fou_reference=CLUB), contre)["raison"])
        self.assertTrue(figures.decider(amont(garde_fou=CLUB, garde_fou_reference=CLUB, **temps(0.9)), contre)["retenue"])
        recul = {**CLUB, "vols": 0.82}
        self.assertIn("recul de vols", figures.decider(amont(garde_fou=recul, garde_fou_reference=CLUB, **temps(0.9)), contre)["raison"])
        # Le garde-fou du dernier retenu, quand il existe, passe avant celui de l'ancien banc.
        self.assertTrue(figures.decider(amont(garde_fou=recul, garde_fou_reference=CLUB, **temps(0.9)), {**contre, "garde_fou": recul})["retenue"])

    def test_vitesse(self):
        contre = mesure(videos(12, 500, 1000), **temps(5.0))
        rapide = lambda justes, *m: mesure(videos(12, justes, 1000), etage="amont", garde_fou=CLUB, garde_fou_reference=CLUB, rapports_temps=[{f"v{i}": x for i in range(12)} for x in m])  # noqa: E731
        d = lambda n, c=contre, **k: figures.decider(n, c, but="vitesse", **k)["retenue"]  # noqa: E731
        self.assertTrue(d(rapide(495, 4.0, 3.9)))  # 20 % et 0,5 point juste, encore au-dessus de la cible
        self.assertFalse(d(rapide(494, 2.0, 2.0)))
        self.assertFalse(d(rapide(500, 3.0, 4.1)))  # une des deux mesures ne suffit pas
        self.assertFalse(d(rapide(500, 3.0)))
        self.assertFalse(d(rapide(500, 3.0, 3.0), meilleur=0.51))  # les pertes ne se cumulent pas
        # Dernier retenu sans temps natif (poses du navigateur) : tenir la cible aux deux mesures.
        self.assertTrue(d(rapide(500, 0.9, 1.0), mesure(videos(12, 500, 1000))))
        self.assertFalse(d(rapide(500, 0.9, 1.1), mesure(videos(12, 500, 1000))))

    def test_echouer_sur_les_videos_lentes_n_accelere_rien(self):
        avant = {"v0": 1.0, "v1": 1.0, "v2": 2.0, "v3": 3.0, "v4": 3.0}
        n = {"rapports_temps": [{**avant, "v3": None, "v4": None}] * 2}
        self.assertIn("accélère de 0 %", figures._accelere(n, {"rapports_temps": [avant]})[0])
        # Sans référence native non plus : une vidéo manquée ne tient pas la cible.
        self.assertTrue(figures._accelere({"rapports_temps": [{"v0": 0.5, "v1": None, "v2": None}] * 2}, {}))

    def test_vitesse_borne_basse(self):
        # Même F1 en tout, mais une vidéo gagne ce que les autres perdent : rien ne dit que la justesse tient.
        n = videos(6, 4)
        n["v0"].update(justes=10, top3=10)
        n = mesure(n, etage="amont", garde_fou=CLUB, garde_fou_reference=CLUB, rapports_temps=[{f"v{i}": 0.5 for i in range(6)}] * 2)
        self.assertIn("borne basse", figures.decider(n, mesure(videos(6, 5)), but="vitesse")["raison"])

    def test_pas_comparable(self):
        for autre in ({"jeu": "k"}, {"regle": "figures-0"}):
            self.assertIn("pas comparable", figures.decider(mesure(videos(3, 9)), {**mesure(videos(3, 1)), **autre})["raison"])

    def test_meme_entree_meme_resultat(self):
        a, b = videos(9, 5), videos(9, 4)
        a["v3"]["justes"] = 1
        self.assertEqual(figures.reechantillonner(a, b), figures.reechantillonner(dict(reversed(a.items())), b))
        with self.assertRaises(ValueError):
            figures.reechantillonner(a, videos(8, 4))


COLONNES = [*jeux.COLONNES, "origine", "note"]


def export(lignes: list[dict]) -> str:
    f = io.StringIO()
    w = csv.DictWriter(f, fieldnames=COLONNES, extrasaction="ignore")
    w.writeheader()
    for l in lignes:
        w.writerow({"personne": "P1", "cannotTell": 0, "badSegmentation": 0, "origine": "saisie", **l})
    return f.getvalue()


class Base(unittest.TestCase):
    """Une base fabriquée : 8 séances de 3 vidéos, 4 sauts par vidéo, une analyse vide par vidéo, un export de notes."""

    SEANCES = 8

    def setUp(self):
        # 3 figures simples par séance : un minimum de 9 tient dans la part du réglage (3 séances sur 8).
        minimum = mock.patch.object(jeux, "SIMPLES_MIN", 9)
        minimum.start()
        self.addCleanup(minimum.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = self.dossier = Path(self.tmp.name)
        (d / "base" / "base").mkdir(parents=True)
        (d / "poses").mkdir()
        self.lignes, manifeste = [], ["id,chemin,date,source,duree_s"]
        for s in range(self.SEANCES):
            for k in range(3):
                v = f"v-{s}{k}"
                manifeste.append(f"m{s}{k},films/{s}{k}.mp4,2026-0{s + 1}-01T1{k}:00:00Z,,10.0")
                self.poses(d / "poses", v, f"m{s}{k}")
                (d / "base" / "films").mkdir(exist_ok=True)
                (d / "base" / "films" / f"{s}{k}.mp4").write_text("", encoding="utf-8")
                for n in range(4):
                    f = (CHANDELLE, BACK, BARANI, ASSIS)[n]
                    self.lignes.append({"videoId": v, "apexS": 1.5 * n + 1, **f})
        (d / "base" / "base" / "manifeste.csv").write_text("\n".join(manifeste) + "\n", encoding="utf-8")
        self.export = d / "export" / "notation-sauts-2026-12-23.csv"
        self.export.parent.mkdir()
        self.export.write_text(export(self.lignes), encoding="utf-8")
        self.scelle = d / "scelle"
        self.config = {
            "depot": "o/r", "donnees": d / "donnees", "python": sys.executable,
            "figures": {"base": str(d / "base"), "poses": [str(d / "poses")], "delai_min": 1},
        }  # fmt: skip
        (d / "donnees").mkdir()

    def poses(self, dossier: Path, video: str, i: str) -> None:
        (dossier / f"{i}.pose.json").write_text(json.dumps({"source": {"videoId": video, "fileName": f"{i}.mp4"}}), encoding="utf-8")

    def importer(self, **k) -> dict:
        return jeux.importer(self.config, self.export, self.scelle, **k)


class Jeux(Base):
    def test_sans_notes_aucun_score(self):
        jeu, raison = jeux.charger(self.config)
        self.assertIsNone(jeu)
        self.assertIn("notes des coachs absentes", raison)

    def test_decoupe_par_seance_reproductible_et_sans_fuite(self):
        jeu = self.importer()
        test = json.loads((self.scelle / "test.json").read_text(encoding="utf-8"))
        ou = {**{v: x["jeu"] for v, x in jeu["videos"].items()}, **dict.fromkeys(test["videos"], "test")}
        self.assertEqual(len(ou), 24)
        for s in range(8):
            self.assertEqual(len({ou[f"v-{s}{k}"] for k in range(3)}), 1, "une séance à cheval sur deux jeux")
        self.assertEqual({j: list(ou.values()).count(j) for j in jeux.JEUX}, {"entrainement": 6, "reglage": 9, "test": 9})
        self.assertEqual(jeu["effectifs"]["test"]["figures_notees"], 36)
        self.assertEqual(jeu["empreinte"], self.importer(nouveau_tirage=True)["empreinte"])

    def test_rien_du_test_dans_les_donnees_de_la_factory(self):
        self.importer()
        test = json.loads((self.scelle / "test.json").read_text(encoding="utf-8"))
        donnees = "".join(f.read_text(encoding="utf-8") for f in (self.dossier / "donnees").rglob("*") if f.is_file())
        for v in test["videos"]:
            self.assertNotIn(v, donnees)
        self.assertNotIn(self.scelle.name, donnees)

    def test_une_video_garde_son_jeu(self):
        avant = self.importer()["videos"]
        test = set(json.loads((self.scelle / "test.json").read_text(encoding="utf-8"))["videos"])
        # Nouvelle séance, et une vidéo de plus dans une séance de chaque jeu.
        ajouts = [("v-90", "m90", "2027-01-01")]
        for j, v in {**{x["jeu"]: v for v, x in avant.items()}, "test": sorted(test)[0]}.items():
            ajouts.append((f"v-n{j}", f"mn{j}", f"2026-0{int(v[2]) + 1}-01"))
        with open(self.dossier / "base" / "base" / "manifeste.csv", "a", encoding="utf-8") as f:
            for v, i, date in ajouts:
                f.write(f"{i},films/x.mp4,{date},,10.0\n")
                self.poses(self.dossier / "poses", v, i)
        self.export.write_text(export(self.lignes + [{"videoId": v, "apexS": 1, **BACK} for v, _, _ in ajouts]), encoding="utf-8")
        apres = self.importer()["videos"]
        self.assertEqual({v: x["jeu"] for v, x in apres.items() if v in avant}, {v: x["jeu"] for v, x in avant.items()})
        self.assertFalse(test & set(apres))
        self.assertEqual(apres["v-nreglage"]["jeu"], "reglage")
        self.assertNotIn("v-ntest", apres)
        self.assertTrue(list((self.dossier / "donnees" / "figures" / "OLD").iterdir()))
        # Sans le dossier scellé d'avant, la découpe ne peut pas être tenue : refus plutôt que fuite.
        self.scelle = self.dossier / "autre"
        with self.assertRaises(jeux.Erreur):
            self.importer()

    def test_video_sortie_puis_revenue_garde_son_jeu(self):
        avant = {v: x["jeu"] for v, x in self.importer()["videos"].items()}
        v = next(v for v, j in avant.items() if j == "entrainement")
        for f in (self.scelle / "vues.json", self.dossier / "donnees" / "figures" / "vues.json"):
            f.unlink()  # registres perdus : le jeu en place suffit encore à fixer ses vidéos
        self.assertEqual({v: x["jeu"] for v, x in self.importer()["videos"].items()}, avant)
        self.export.write_text(export([l for l in self.lignes if l["videoId"][:3] != v[:3]]), encoding="utf-8")
        self.assertNotIn(v, self.importer()["videos"])
        self.export.write_text(export(self.lignes), encoding="utf-8")
        self.assertEqual(self.importer()["videos"][v]["jeu"], "entrainement")

    def test_groupe_vu_a_l_entrainement_ne_juge_pas(self):
        groupes = {"a": "g", "b": "g", "c": "h", "d": "i"}
        ou = jeux.decouper(groupes, dict.fromkeys(groupes, (1, 0, 0, 0)), {"a": "entrainement", "b": "reglage"})
        self.assertEqual((ou["a"], ou["b"]), ("entrainement", "entrainement"))

    def test_seance_dominante_ne_sert_qu_a_entrainer(self):
        groupes = {f"v{i}": "gros" if i < 6 else f"g{i}" for i in range(12)}
        ou = jeux.decouper(groupes, dict.fromkeys(groupes, (10, 5, 0, 0)))
        self.assertEqual({ou[f"v{i}"] for i in range(6)}, {"entrainement"})
        self.assertEqual({list(ou.values()).count(j) for j in ("reglage", "test")}, {3})

    def test_figures_simples_au_reglage(self):
        # 12 séances de même poids, 4 avec des simples : au moins 3 d'entre elles, et 12 figures, vont au réglage.
        groupes = {f"v{i}": f"g{i}" for i in range(12)}
        poids = {v: (10, 3, 1, 5 if i < 4 else 0) for i, v in enumerate(groupes)}
        with mock.patch.object(jeux, "SIMPLES_MIN", 12):
            ou = jeux.decouper(groupes, poids)
            self.assertGreaterEqual(sum(ou[f"v{i}"] == "reglage" for i in range(4)), 3)
            # Hors d'atteinte (2 séances en ont) : la découpe se fait quand même, sans vider le test.
            rares = {v: (*p[:3], 1 if i < 2 else 0) for i, (v, p) in enumerate(poids.items())}
            ou = jeux.decouper(groupes, rares)
            self.assertGreaterEqual(list(ou.values()).count("test"), 3)
        e = [{"apexS": i, "etat": "figure", "figure": figures.figure(f)} for i, f in enumerate((ASSIS, BACK, fig(position="", simple="ecart"), fig(position="", simple="dos-debout")))]
        self.assertEqual(jeux.poids_video([*e, {"apexS": 9, "etat": "rate"}]), (4, 1, 0, 2))

    def test_simples_sans_vider_le_test(self):
        # 3 grosses séances ont toutes les simples : les prendre toutes laisserait au test 30 figures sur 132.
        groupes = {f"v{i}": f"g{i}" for i in range(10)}
        poids = {v: (30, 0, 0, 5) if i < 3 else (6, 0, 0, 0) for i, v in enumerate(groupes)}
        with mock.patch.object(jeux, "SIMPLES_MIN", 12):
            ou = jeux.decouper(groupes, poids)
            self.assertGreaterEqual(sum(poids[v][0] for v, j in ou.items() if j == "test"), 0.75 * 0.4 * 132)
            # Minimum hors d'atteinte (2 séances en ont) : le test garde aussi sa part.
            poids = {v: (30, 0, 0, 5) if i < 2 else (6, 0, 0, 0) for i, v in enumerate(groupes)}
            ou = jeux.decouper(groupes, poids)
            self.assertGreaterEqual(sum(poids[v][0] for v, j in ou.items() if j == "test"), 0.75 * 0.4 * 108)

    def test_simples_comptees_par_seance(self):
        # Une séance codée par athlète fait un groupe par athlète, mais ne compte que pour une séance.
        groupes = {f"v{i}": f"g{i}" for i in range(16)}
        seances = {v: "s0" if i < 4 else f"s{i}" for i, v in enumerate(groupes)}
        poids = {v: (10, 0, 0, 4 if i < 6 else 0) for i, v in enumerate(groupes)}
        with mock.patch.object(jeux, "SIMPLES_MIN", 12):
            ou = jeux.decouper(groupes, poids, seances=seances)
        self.assertEqual(len({seances[v] for v, j in ou.items() if j == "reglage" and poids[v][3]}), 3)

    def test_repartition_prevue(self):
        prevue = {f"v-{s}0": j for s, j in enumerate(("entrainement", "entrainement", "reglage", "test", "test", "test", "test"))}
        jeu = self.importer(prevue=prevue)
        ou = {v: x["jeu"] for v, x in jeu["videos"].items()}
        for k in range(3):  # toute la séance suit la vidéo prévue
            self.assertEqual([ou[f"v-{s}{k}"] for s in range(3)], ["entrainement", "entrainement", "reglage"])
            for s in range(3, 7):
                self.assertIn(ou.get(f"v-{s}{k}", "test"), ("reglage", "test"))
        # Une séance déjà placée ne change pas de jeu, quoi que dise la répartition.
        autre = {v: "entrainement" for v in (f"v-{s}{k}" for s in range(8) for k in range(3))}
        apres = self.importer(prevue=autre)
        self.assertEqual({v: x["jeu"] for v, x in apres["videos"].items()}, ou)
        ailleurs = 24 - list(ou.values()).count("entrainement")
        self.assertIn(f"pas suivie pour {ailleurs} vidéo(s) sur 24", " ".join(apres["avertissements"]))

    def test_repartition_prevue_groupes_melanges(self):
        poids = lambda g: dict.fromkeys(g, (1, 0, 0, 0))  # noqa: E731
        groupes = {"a": "g", "b": "g", "c": "h", "d": "h", "e": "i", "f": "j", "x": "k", "y": "l", "z": "m"}
        prevue = {"a": "entrainement", "b": "test", "c": "reglage", "d": "test", "e": "test", "f": "test"}
        ou = jeux.decouper(groupes, poids(groupes), inconnues={"f"}, prevue=prevue)
        self.assertEqual([ou[v] for v in "abcdf"], ["entrainement", "entrainement", "reglage", "reglage", "entrainement"])
        self.assertIn(ou["e"], ("reglage", "test"))

    def test_lire_repartition(self):
        f = self.dossier / "prevue.json"
        f.write_text(json.dumps([{"videoId": "v-00", "apexS": 1, "jeu": "test", "type": "salto"}, {"videoId": "v-00", "jeu": "test"}]), encoding="utf-8")
        self.assertEqual(jeux.lire_repartition(f), {"v-00": "test"})
        for faux in ("{", "[]", "{}", "[1]", '[{"videoId": "v-00"}]', '[{"videoId": "v-00", "jeu": "tests"}]', '[{"videoId": "v-00", "jeu": "test"}, {"videoId": "v-00", "jeu": "reglage"}]'):
            f.write_text(faux, encoding="utf-8")
            with self.subTest(faux=faux), self.assertRaises(jeux.Erreur) as e:
                jeux.lire_repartition(f)
            self.assertNotIn("v-00", str(e.exception))

    def test_a_blanc_n_ecrit_rien(self):
        fichiers = lambda: {f: f.read_bytes() for f in self.dossier.rglob("*") if f.is_file()}  # noqa: E731
        avant = fichiers()
        blanc = self.importer(a_blanc=True)
        self.assertEqual(fichiers(), avant)
        self.assertFalse(self.scelle.exists())
        vrai = self.importer()
        self.assertEqual((blanc["empreinte"], blanc["test_empreinte"]), (vrai["empreinte"], vrai["test_empreinte"]))
        avant = fichiers()
        self.importer(a_blanc=True)
        self.assertEqual(fichiers(), avant)

    def test_avertissements_en_nombres_seulement(self):
        self.assertEqual(self.importer(a_blanc=True)["avertissements"], [])
        (self.dossier / "poses" / "m00.pose.json").unlink()
        self.export.write_text(export([l for l in self.lignes if not l["figure_simple"]]), encoding="utf-8")
        dits = self.importer(prevue={"v-00": "test", "v-inconnue": "test"})["avertissements"]
        self.assertEqual(len(dits), 4)
        for attendu, dit in zip(("minimum pas atteint", "1 vidéo(s) notée(s) sur 24 sans analyse", "1 vidéo(s) sur 2 sans note", "pas suivie pour 1 vidéo(s) sur 2"), dits, strict=True):
            self.assertIn(attendu, dit)
        self.assertNotIn("v-", "".join(dits))

    def test_groupes_par_athlete(self):
        seances = {"a": "s1", "b": "s1", "c": "s2", "d": "s2", "e": None}
        g = jeux.grouper(list(seances), seances)
        self.assertEqual(len({g[v] for v in "abcde"}), 3)
        g = jeux.grouper(list(seances), seances, {"a": "x", "b": "y", "c": "x", "d": "z"})
        self.assertEqual(g["a"], g["c"])
        self.assertEqual(len({g[v] for v in "abd"}), 3)
        # Une séance codée en partie seulement reste entière.
        g = jeux.grouper(list(seances), seances, {"a": "x", "c": "x", "d": "z"})
        self.assertEqual(g["a"], g["b"])
        self.assertEqual(g["a"], g["c"])

    def test_plis_par_groupe(self):
        groupes = {f"v{i}": f"g{i // 3}" for i in range(18)}
        p = jeux.plis(groupes, dict.fromkeys(groupes, 1))
        self.assertEqual(sorted(v for x in p for v in x), sorted(groupes))
        self.assertEqual(len(p), 5)
        for g in set(groupes.values()):
            self.assertEqual(sum(any(groupes[v] == g for v in x) for x in p), 1)

    def test_dossier_scelle_hors_de_portee(self):
        for mauvais in (self.config["donnees"] / "scelle", self.dossier, jeux.RACINE / "eval"):
            self.scelle = mauvais
            with self.subTest(mauvais=mauvais.name), self.assertRaises(jeux.Erreur):
                self.importer()
        self.scelle = self.dossier / "scelle"
        for ecrit in (str(self.scelle.resolve()), self.scelle.resolve().as_posix()):
            self.config["scelle"] = ecrit
            with self.assertRaises(jeux.Erreur):
                self.importer()

    def test_export_illisible_sans_identifiant_dans_le_message(self):
        for texte in ("a,b\n1,2\n", export([]), export([{"videoId": "v-00", "apexS": "x", **BACK}]), export([{"videoId": "v-00", "apexS": 1, **fig(0.3)}])):
            with self.assertRaises(jeux.Erreur) as e:
                jeux.lire_export(texte)
            self.assertNotIn("v-00", str(e.exception))

    def test_jeu_modifie_a_la_main_refuse(self):
        self.importer()
        f = self.dossier / "donnees" / "figures" / "reglage.json"
        f.write_text(f.read_text(encoding="utf-8").replace("back", "front"), encoding="utf-8")
        self.assertIn("empreinte", jeux.charger(self.config)[1])

    def test_export_oublie_dans_les_donnees(self):
        self.importer()
        (self.dossier / "donnees" / "notation-sauts-2026-12-23.csv").write_text("", encoding="utf-8")
        self.assertIn("test scellé", jeux.charger(self.config)[1])

    def test_reserve_au_relecteur(self):
        with self.assertRaises(accords.Refus) as e:
            accords.session_relecteur("X", profil=self.dossier, quoi="importer")
        self.assertIn("importer", str(e.exception))


# Un nommeur d'essai : lit la « vérité » que le test a glissée dans les poses, et la rend telle quelle ou abîmée. Il refuse de
# travailler si une vidéo à nommer figure dans ses notes d'apprentissage.
NOMMEUR = """
import argparse, json, pathlib
p = argparse.ArgumentParser(); p.add_argument("--demande"); p.add_argument("--sortie"); a = p.parse_args()
d = json.load(open(a.demande, encoding="utf-8"))
vues = {v["videoId"] for v in d["apprentissage"]}
assert vues and not vues & {v["videoId"] for v in d["videos"]}
with open(pathlib.Path(__file__).parent / "appels.txt", "a") as f: f.write(json.dumps([sorted(vues), [v["videoId"] for v in d["videos"]]]) + "\\n")
sortie = {}
for v in d["videos"]:
    s = json.load(open(v["poses"], encoding="utf-8")).get("sauts", [])
    sortie[v["videoId"]] = {"sauts": s}
json.dump({"videos": sortie}, open(a.sortie, "w", encoding="utf-8"))
"""
AMONT = """
import argparse, json, pathlib
p = argparse.ArgumentParser()
for x in ("--video", "--id", "--sortie", "--max"): p.add_argument(x)
a = p.parse_args()
if a.id == "v-manquee": raise SystemExit(3)
pathlib.Path(a.sortie, a.id + ".pose.json").write_text(json.dumps({"source": {"videoId": a.id, "fileName": a.id}, "sauts": []}))
"""


class Arbre(Base):
    """Un jeu importé et l'arbre d'une expérience."""

    def setUp(self):
        super().setUp()
        self.jeu = self.importer()
        self.racine = self.dossier / "arbre"
        self.nommage = self.racine / "tools" / "nommage"
        self.nommage.mkdir(parents=True)
        (self.nommage / "nommer.py").write_text(NOMMEUR, encoding="utf-8")
        for s in range(8):
            for k in range(3):
                noms = [CHANDELLE, BACK, CHANDELLE, ASSIS]  # le barani est manqué : 3 justes sur 4
                f = self.dossier / "poses" / f"m{s}{k}.pose.json"
                j = json.loads(f.read_text(encoding="utf-8"))
                j["sauts"] = [rendu(1.5 * n + 1.1, x) for n, x in enumerate(noms)]
                f.write_text(json.dumps(j), encoding="utf-8")

    def juger(self, etage="nommage", but="justesse", nom="s") -> dict:
        return juge.juger(self.config, self.racine, self.dossier / nom, etage, but)


class Juger(Arbre):
    def test_nommage(self):
        r = self.juger()
        self.assertEqual((r["score"], r["videos"], r["analysees"]), (75.0, 9, 9))
        self.assertEqual(r["composantes"]["avec_vrille"], 0)
        self.assertNotIn("rapport_temps", r)  # poses sans temps natif : non annoncé
        self.assertIn("rapport_nommage", r)
        appels = [json.loads(l) for l in (self.nommage / "appels.txt").read_text().splitlines()]
        jugees = sorted(v for _, x in appels for v in x)
        self.assertEqual(jugees, sorted(v for v, x in self.jeu["videos"].items() if x["jeu"] == "reglage"))
        groupes = {v: x["groupe"] for v, x in self.jeu["videos"].items()}
        for vues, nommees in appels:
            self.assertFalse({groupes[v] for v in vues} & {groupes[v] for v in nommees})  # validation croisée par séance
        self.assertEqual(self.juger(nom="s2")["f1"], r["f1"])
        md = (self.dossier / "s" / "score.md").read_text(encoding="utf-8")
        self.assertNotIn("v-", md)

    def test_video_absente_compte_comme_manquee(self):
        v = next(v for v, x in self.jeu["videos"].items() if x["jeu"] == "reglage")
        (self.dossier / "poses" / f"m{v[2:]}.pose.json").unlink()
        r = self.juger()
        self.assertEqual(r["analysees"], 8)
        self.assertEqual(r["par_video"][v]["notees"], 4)
        self.assertLess(r["score"], 75)

    def test_echecs_publiables(self):
        cas = {
            "raise SystemExit(4)": "échoué (code 4)",
            "import sys; open(sys.argv[4], 'w').write('{')": "mal formées",
            "import sys; open(sys.argv[4], 'w').write('{\"videos\": {\"autre\": {\"sauts\": []}}}')": "mal formées",
        }
        for code, attendu in cas.items():
            (self.nommage / "nommer.py").write_text(code, encoding="utf-8")
            with self.subTest(attendu=attendu), self.assertRaises(juge.Echec) as e:
                self.juger()
            self.assertIn(attendu, str(e.exception))
            self.assertFalse(e.exception.poste)
            self.assertFalse((self.dossier / "s" / "score.json").exists())
        with self.assertRaises(juge.Echec) as e:
            self.juger("amont")
        self.assertIn("amont.py", str(e.exception))

    def test_delai(self):
        (self.nommage / "nommer.py").write_text("import time; time.sleep(30)", encoding="utf-8")
        self.config["figures"]["delai_min"] = 0.02
        with self.assertRaises(juge.Echec) as e:
            self.juger()
        self.assertIn("délai", str(e.exception))

    def test_amont(self):
        (self.nommage / "amont.py").write_text(AMONT, encoding="utf-8")
        with mock.patch.object(juge, "garde_fou", return_value=CLUB):
            r = self.juger("amont", "vitesse")
        self.assertEqual((r["score"], r["analysees"], len(r["rapports_temps"])), (0.0, 9, 2))
        self.assertEqual(r["rapport_temps"]["videos"], 9)
        self.assertEqual(r["garde_fou"], CLUB)
        temps_ = json.loads((Path(r["poses"]) / "temps.json").read_text(encoding="utf-8"))
        self.assertEqual(set(temps_), set(self.jeu["videos"]))  # l'entraînement aussi : on apprend sur les mêmes poses
        # Ces poses servent ensuite de cache au nommage, avec leur temps natif.
        factory.ecrire_json(self.config["donnees"] / "champion-figures.json", {"poses": r["poses"], "jeu": self.jeu["nom"]})
        self.assertEqual(self.juger(nom="s3")["rapport_temps"]["videos"], 9)

    def test_video_source_introuvable_tient_au_poste(self):
        (self.nommage / "amont.py").write_text(AMONT, encoding="utf-8")
        for f in (self.dossier / "base" / "films").iterdir():
            f.unlink()
        with self.assertRaises(juge.Echec) as e:
            self.juger("amont")
        self.assertTrue(e.exception.poste)

    def test_analyse_en_echec_n_arrete_pas(self):
        (self.nommage / "amont.py").write_text(AMONT, encoding="utf-8")
        film = self.dossier / "base" / "films" / "00.mp4"
        film.write_text("")
        with mock.patch("builtins.print"):
            t = juge.calculer_poses(self.config, self.racine, {"v-manquee": film, "v-ok": film}, self.dossier / "p")
        self.assertEqual((t["v-manquee"], t["v-ok"] is None), (None, False))

    def test_poses_natives_manquees_pas_remplacees_par_le_navigateur(self):
        d = self.dossier / "natives"
        d.mkdir()
        v = sorted(self.jeu["videos"])
        self.poses(d, v[0], "x")
        factory.ecrire_json(d / "temps.json", {v[0]: 1.0, v[1]: None})
        index, _ = juge.poses_en_cache(self.config, {"poses": str(d)})
        self.assertIn("natives", index[v[0]]["fichier"])
        self.assertNotIn(v[1], index)
        self.assertIn(v[2], index)  # jamais tentée : les poses du navigateur restent

    def test_analyse_sans_identifiant_refusee(self):
        (self.nommage / "amont.py").write_text(AMONT.replace('"videoId": a.id, ', ""), encoding="utf-8")
        with self.assertRaises(juge.Echec) as e:
            self.juger("amont")
        self.assertIn("source.videoId", str(e.exception))

    def test_base_inaccessible_tient_au_poste(self):
        (self.dossier / "base" / "base" / "manifeste.csv").unlink()
        with self.assertRaises(juge.Echec) as e:
            juge.sources_videos(self.config, self.jeu["videos"])
        self.assertTrue(e.exception.poste)

    def test_video_d_entrainement_sans_source_ecartee(self):
        fiches = {"a": {"jeu": "entrainement", "id": None}, "b": {"jeu": "reglage", "id": "m00"}}
        self.assertEqual(list(juge.sources_videos(self.config, fiches)), ["b"])
        with self.assertRaises(juge.Echec):
            juge.sources_videos(self.config, {"a": {"jeu": "reglage", "id": None}})

    def test_depart_rate_refuse(self):
        vides = "import sys; open(sys.argv[4], 'w').write('{\"videos\": {}}')"
        (self.nommage / "nommer.py").write_text(vides, encoding="utf-8")
        with self.assertRaises(juge.Echec):
            self.juger()
        (self.nommage / "nommer.py").write_text(NOMMEUR, encoding="utf-8")
        for v in [v for v, x in self.jeu["videos"].items() if x["jeu"] == "reglage"][:3]:
            (self.dossier / "poses" / f"m{v[2:]}.pose.json").unlink()
        with self.assertRaises(juge.Echec) as e:
            self.juger()
        self.assertIn("mesure de départ : 6/9", str(e.exception))
        self.assertTrue(e.exception.poste)  # des poses manquent sur le poste : le code n'y est pour rien


class Scelle(Arbre):
    def setUp(self):
        super().setUp()
        git = lambda *a: subprocess.run(["git", "-C", str(self.racine), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True, text=True).stdout  # noqa: E731
        git("init", "--quiet")
        git("add", "-A")
        git("commit", "--quiet", "-m", "x")
        self.commit = git("rev-parse", "HEAD").strip()
        factory.ecrire_json(self.config["donnees"] / "champion-figures.json", {"commit": self.commit, "issue": 7, "jeu": self.jeu["nom"], "poses": None})
        self.le = datetime(2027, 1, 4, 10)

    def consulter(self, jours=0, session=lambda nom, quoi: 1) -> dict:
        return juge.tester(self.config, self.racine, self.scelle, self.le + timedelta(days=jours), session)

    def consultations(self) -> list[dict]:
        return [json.loads(l) for l in (self.scelle / "consultations.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_consultation_journalisee_une_fois_par_semaine(self):
        r = self.consulter()
        self.assertEqual((r["score"], r["videos"]), (75.0, 9))
        self.assertNotIn("par_video", r)
        self.assertEqual([c["etat"] for c in self.consultations()], ["ouverte", "finie"])
        with self.assertRaises(juge.Echec):
            self.consulter(6)
        self.assertEqual(self.consulter(7)["contre_precedente"], {"commit": self.commit, "ecart": 0.0, "gain_ic95": [0.0, 0.0], "recul": False})
        # Le journal de la factory, que le researcher peut lire, dit la consultation et jamais le résultat.
        journal = (self.config["donnees"] / factory.JOURNAL).read_text(encoding="utf-8")
        self.assertIn("test-scelle", journal)
        self.assertNotIn("75", journal)
        for f in self.config["donnees"].rglob("*"):
            self.assertNotIn("predictions-test", f.name)

    def test_chaine_amont_d_un_autre_commit(self):
        f = self.config["donnees"] / "champion-figures.json"
        champ = {**json.loads(f.read_text(encoding="utf-8")), "poses": str(self.dossier / "poses"), "commit_amont": "a" * 40}
        factory.ecrire_json(f, champ)
        with self.assertRaises(juge.Echec) as e:
            self.consulter()
        self.assertIn("--racine-amont", str(e.exception))
        self.assertFalse((self.scelle / "consultations.jsonl").exists())
        autre = self.dossier / "chaine"
        subprocess.run(["git", "clone", "--quiet", str(self.racine), str(autre)], check=True, capture_output=True)
        (autre / "tools" / "nommage" / "amont.py").write_text(AMONT, encoding="utf-8")
        g = ["git", "-C", str(autre), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*g, "add", "-A"], check=True, capture_output=True)
        subprocess.run([*g, "commit", "--quiet", "-m", "y"], check=True, capture_output=True)
        commit = subprocess.run([*g, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        factory.ecrire_json(f, {**champ, "commit_amont": commit})
        r = juge.tester(self.config, self.racine, self.scelle, self.le, lambda nom, quoi: 1, autre)
        self.assertEqual(r["score"], 0.0)  # les poses vides de cette chaîne, pas celles du cache

    def test_un_essai_rate_est_journalise_sans_couter_la_semaine(self):
        with mock.patch.object(juge, "nommer", side_effect=juge.Echec("x")), self.assertRaises(juge.Echec):
            self.consulter()
        self.assertEqual([c["etat"] for c in self.consultations()], ["ouverte"])
        self.consulter(1)

    def test_refus(self):
        def refuse(nom, quoi):
            raise accords.Refus(quoi)

        with self.assertRaises(accords.Refus):
            self.consulter(session=refuse)
        (self.nommage / "nommer.py").write_text("autre", encoding="utf-8")
        with self.assertRaises(juge.Echec) as e:
            self.consulter()
        self.assertIn("modifiés", str(e.exception))
        f = self.config["donnees"] / "champion-figures.json"
        factory.ecrire_json(f, {**json.loads(f.read_text(encoding="utf-8")), "commit": "f" * 40})
        with self.assertRaises(juge.Echec):
            self.consulter()
        self.assertFalse((self.scelle / "consultations.jsonl").exists())  # rien n'a été lu


if __name__ == "__main__":
    unittest.main()
