import tempfile
import unittest
from pathlib import Path
from unittest import mock

import livraison
import nommer
import numpy as np
import paquet
import synthese

REFAIRE = "sauts de synthèse périmés : python tools/nommage/livraison.py, puis commiter synthese.npz"


class TestLivres(unittest.TestCase):
    def test_a_jour(self):
        sauts = livraison.lire()
        self.assertIsNotNone(sauts, REFAIRE)
        self.assertGreater(len(sauts), 0.9 * len(synthese.CATALOGUE) * synthese.EXEMPLES)

    def test_ce_sont_bien_ceux_que_le_code_mesure(self):
        # Les premières séries, refaites pour de vrai (Node compris) ; d'un poste à l'autre, les derniers chiffres peuvent changer.
        refaits, livres = nommer.mesurer_synthese(paquet.empreinte(), 3), livraison.lire()
        self.assertGreater(len(refaits), 5)
        self.assertIsNotNone(livres, REFAIRE)
        self.assertEqual([f for _, f in refaits], [f for _, f in livres[: len(refaits)]])
        np.testing.assert_allclose([x for x, _ in refaits], [x for x, _ in livres[: len(refaits)]], atol=1e-6)

    def test_d_un_autre_code_ou_abimes_ils_ne_servent_pas(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.npz"
            sauts = [([0.1, 1 / 3], synthese.CATALOGUE[4])]
            livraison.ecrire(sauts, f)
            self.assertEqual(livraison.lire(f), sauts)
            with mock.patch.object(livraison, "empreinte", lambda: "autre"):
                self.assertIsNone(livraison.lire(f))
            entier = f.read_bytes()
            milieu = entier.index(b"traits.npy") + 60  # dans les nombres comprimés
            for abime in (b"", entier[:50], entier[:milieu] + b"\xff" * 20 + entier[milieu + 20 :]):
                f.write_bytes(abime)
                self.assertIsNone(livraison.lire(f))
            self.assertIsNone(livraison.lire(Path(d) / "absent.npz"))


class TestEmpreinte(unittest.TestCase):
    def test_suit_les_imports_sans_les_textes(self):
        with tempfile.TemporaryDirectory() as d:
            racine = Path(d)
            for nom, texte in {
                "scripts/a.ts": "import { b } from '../src/b';\nimport fs from 'node:fs';\nimport type { T } from '../src/seul-type';",
                "src/b.ts": "import {\n  c,\n} from './c';\nexport { m } from './i18n/messages';",
                "src/c/index.ts": "import '../d';",
                "src/d.ts": "import { b } from './b';",
                "src/seul-type.ts": "",
                "src/ailleurs.ts": "",
                "src/i18n/messages/index.ts": "",
            }.items():
                (racine / nom).parent.mkdir(parents=True, exist_ok=True)
                (racine / nom).write_text(texte, encoding="utf-8")
            vues = [f.relative_to(racine.resolve()).as_posix() for f in livraison.sources("scripts/a.ts", racine)]
            self.assertEqual(vues, ["scripts/a.ts", "src/b.ts", "src/c/index.ts", "src/d.ts"])
            (racine / "src/d.ts").write_text("import './absent';", encoding="utf-8")
            with self.assertRaises(FileNotFoundError):
                livraison.sources("scripts/a.ts", racine)

    def test_le_code_de_mesure_y_est(self):
        noms = {f.name for f in livraison.sources()}
        self.assertLessEqual({"nommage-traits.ts", "jumpTraits.ts", "dtw.ts", "jumpCycles.ts", "stabilize.ts"}, noms)


if __name__ == "__main__":
    unittest.main()
