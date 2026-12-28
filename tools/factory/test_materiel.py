"""Tests du décodage logiciel imposé (#81). Ni ffmpeg ni navigateur ne sont lancés ; les demandes interdites sont du texte à lire, et
cv2 est un faux module. Seule exception, `VraiOpenCV` (#86) : le vrai OpenCV relit, par le processeur, une petite vidéo que le test
fabrique."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import juge  # noqa: E402
import materiel  # noqa: E402

INTERDITS = [
    "cv2.VideoCapture(f, cv2.CAP_FFMPEG, [cv2.CAP_PROP_HW_ACCELERATION, cv2.VIDEO_ACCELERATION_ANY])",
    "c.set(cv2.CAP_PROP_HW_ACCELERATION, 1)",
    "x = [cv2.CAP_PROP_HW_ACCELERATION, mode]",
    "cv2.VideoCapture(f, cv2.CAP_MSMF)",
    'os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "video_codec;h264"',
    "ffmpeg -hwaccel auto -i a.mp4 -f null -",
    "['ffmpeg', '-hwaccel', 'd3d11va', '-i', f]",
    "ffmpeg -c:v h264_cuvid -i a.mp4 b.mp4",
    "ffmpeg -i a.mp4 -c:v hevc_qsv b.mp4",
    "ffmpeg -init_hw_device vulkan -i a.mp4",
    "av.open(f, hwaccel=HWAccel(device_type='cuda'))",
    "decoder.configure({ codec, hardwareAcceleration: 'prefer-hardware' })",
    "args: ['--ignore-gpu-blocklist']",
    "await chromium.launch({ headless: true })",
    "providers=['DmlExecutionProvider', 'CPUExecutionProvider']",
    "core.compile_model(m, 'GPU')",
    "core.compile_model(m)",
    "core.compile_model(m, 'GPU' if rapide else 'CPU')",
    "core.compile_model('cpu_model.xml')",
    "core.compile_model(\n    m,\n    'AUTO',\n)",
    "chromium.launch({ args: ['--disable-accelerated-video-decode'] });\nchromium.launch({ headless: true });",
    "YOLOX(f, backend='openvino', device='gpu')",
    "torch.device('cuda:0')",
    "InferenceSession.create(m, { executionProviders: ['webgpu'] })",
]
PERMIS = [
    "cv2.VideoCapture(str(f))",
    "cv2.VideoCapture(f, cv2.CAP_ANY, [cv2.CAP_PROP_HW_ACCELERATION, cv2.VIDEO_ACCELERATION_NONE])",
    "print(c.get(cv2.CAP_PROP_HW_ACCELERATION))",
    "ffmpeg -hwaccel none -i a.mp4 -c:v libx264 b.mp4",
    "['ffmpeg', '-hwaccel', 'none']",
    "decoder.configure({ codec, hardwareAcceleration: 'prefer-software' })",
    "await chromium.launch({ headless: true, args: ['--disable-accelerated-video-decode'] })",
    "backend='onnxruntime', device='cpu'",
    "core.compile_model(\n    m,\n    'CPU',\n)",
    "providers=['CPUExecutionProvider']",
    "const webgpu = 'gpu' in navigator; delegate: 'GPU'",
]


class Fautes(unittest.TestCase):
    def test_interdits(self):
        for t in INTERDITS:
            self.assertTrue(materiel.fautes(t), t)

    def test_permis(self):
        for t in PERMIS:
            self.assertEqual(materiel.fautes(t), [], t)

    def test_les_outils_du_depot_decodent_en_logiciel(self):
        connus = {"scripts/pose-bench.ts"}  # l'outil de l'amont qui compare les modèles sur WebGPU : bloqué pendant une passe
        garde = Path(__file__).parent
        for dossier in ("tools", "scripts"):
            for f in (materiel.RACINE / dossier).rglob("*"):
                nom = f.relative_to(materiel.RACINE).as_posix()
                if f.suffix in materiel.SCRIPTS and garde not in f.parents and nom not in connus:
                    self.assertEqual(materiel.fautes(f.read_text(encoding="utf-8")), [], nom)


class Branches(unittest.TestCase):
    """Le contrôle d'une branche, dans un dépôt git d'essai."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.racine = Path(tmp.name)
        self.git("init", "-q", "-b", "main")
        self.ecrire("deja.py", "args = '-hwaccel auto'\n")  # déjà dans main : pas imputé à la branche
        self.git("update-ref", "refs/remotes/origin/main", self.valider())

    def git(self, *args: str) -> str:
        identite = ("-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false")
        return subprocess.run(["git", "-C", str(self.racine), *identite, *args], capture_output=True, text=True, check=True).stdout.strip()

    def ecrire(self, nom: str, texte: str) -> None:
        f = self.racine / nom
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(texte, encoding="utf-8", newline="\n")

    def valider(self) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "essai")
        return self.git("rev-parse", "HEAD")

    def refus(self) -> str | None:
        return materiel.refus_commit(self.valider(), self.racine)

    def test_branche_sans_demande(self):
        self.ecrire("deja.py", "args = '-hwaccel auto'\nx = 1\n")
        self.ecrire("tools/nommage/amont.py", "lecteur = cv2.VideoCapture(str(f))\n")
        self.ecrire("notes.md", "Jamais -hwaccel auto.\n")
        self.assertIsNone(self.refus())

    def test_branche_refusee(self):
        self.ecrire("tools/nommage/amont.py", "import cv2\nc = cv2.VideoCapture(f, 0, [cv2.CAP_PROP_HW_ACCELERATION, 1])\n")
        refus = self.refus()
        self.assertIn("tools/nommage/amont.py", refus)
        self.assertNotIn(str(self.racine), refus)

    def test_protection_retiree(self):
        garde = "c = lancer([\n  '--disable-accelerated-video-decode',\n  '--mute',\n])\n"
        self.ecrire("navigateur.ts", garde)
        self.git("update-ref", "refs/remotes/origin/main", self.valider())
        self.ecrire("navigateur.ts", garde.replace("'--mute'", "'--muet'"))
        self.assertIsNone(self.refus())
        self.ecrire("navigateur.ts", garde.replace("  '--disable-accelerated-video-decode',\n", ""))
        self.assertIn("protection retirée", self.refus())

    def test_attribut_binaire_ne_cache_rien(self):
        self.ecrire(".gitattributes", "*.py binary\n")
        self.ecrire("a.py", "++ x\n['-hwaccel', 'auto']\n")
        self.assertIn("a.py", self.refus())

    def test_nom_accentue(self):
        self.ecrire("été.py", "-hwaccel auto\n")
        self.assertTrue(self.refus())

    def test_git_muet_leve(self):
        with self.assertRaises(RuntimeError):
            materiel.refus_commit("d" * 40, self.racine)

    def test_arbre_modifie_ou_pas_suivi(self):
        self.assertIsNone(materiel.refus_arbre(self.racine))
        self.ecrire("sous/neuf.py", "-hwaccel auto\n")
        self.assertIn("neuf.py", materiel.refus_arbre(self.racine))
        (self.racine / "sous" / "neuf.py").unlink()
        self.ecrire("deja.py", "h264_qsv\n")
        self.assertIn("deja.py", materiel.refus_arbre(self.racine))

    def test_le_juge_ne_lance_rien(self):
        self.ecrire("a.py", "-hwaccel auto\n")
        with self.assertRaises(juge.Echec) as e:
            juge.controler_decodage({}, self.racine)
        self.assertFalse(e.exception.poste)  # c'est l'expérience, pas le poste
        (self.racine / "a.py").unlink()
        juge.controler_decodage({}, self.racine, None)
        with mock.patch.object(materiel, "manque_python", return_value="garde absente"), self.assertRaises(juge.Echec) as e:
            juge.controler_decodage({}, self.racine)
        self.assertTrue(e.exception.poste)


class Crochet(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dossier = Path(tmp.name)

    def code(self, outil: str, **entree) -> int:
        return materiel.crochet(json.dumps({"tool_name": outil, "tool_input": entree, "cwd": str(self.dossier)}).encode())[0]

    def test_commandes(self):
        for c in (
            "ffmpeg -hwaccel auto -i a.mp4 -f null -",
            "make pose-bench",
            "make pose-eval FILE=a.mp4 GPU=1",
            "make pose-eval FILE=a.mp4 GPU=0",
            '$env:GPU = "1"; make pose-eval FILE=a.mp4',
            "PYTHONPATH=tools/reference python x.py",
            'PYTHONPATH="$PYTHONPATH-x" python x.py',
            "PYTHONPATH='x;$PYTHONPATH' python x.py",
            f"PYTHONPATH=tools/reference{os.pathsep}$PYTHONPATH; python x.py",
            "unset PYTHONPATH; python x.py",
            "env -u PYTHONPATH python x.py",
            "pwsh -c 'Remove-Item env:PYTHONPATH; python x.py'",
            "python -I x.py",
            "python3 -X utf8 -S x.py",
            "env -i python x.py",
        ):
            self.assertEqual(self.code("Bash", command=c), 2, c)
        for c in (
            "make check",
            "make pose-bench CPU=1",
            "make pose-eval FILE=a.mp4",
            "ffmpeg -i a.mp4 -c:v libx264 b.mp4",
            f'PYTHONPATH="tools/reference{os.pathsep}$PYTHONPATH" python -X utf8 tools/nommage/nommer.py --demande d --sortie s',
            "echo $PYTHONPATH",
            "python -m unittest discover -s tools/factory",
            "python -c 'import sys; print(1 - 2)'",
            "git push origin factory/essai",
        ):
            self.assertEqual(self.code("Bash", command=c), 0, c)

    def test_powershell_ne_touche_pas_a_pythonpath(self):
        for c in ('$env:PYTHONPATH = "x;$PYTHONPATH"', "Remove-Item env:PYTHONPATH -ErrorAction Ignore", "Set-Item Env:PythonPath tools"):
            self.assertEqual(self.code("PowerShell", command=c + "; python x.py"), 2, c)
        self.assertEqual(self.code("PowerShell", command="python x.py"), 0)

    def test_script_nomme_par_la_commande(self):
        (self.dossier / "essai.py").write_text("c.set(cv2.CAP_PROP_HW_ACCELERATION, 1)", encoding="utf-8")
        (self.dossier / "sain.py").write_text("cv2.VideoCapture('a.mp4')", encoding="utf-8")
        self.assertEqual(self.code("Bash", command="python essai.py --video a.mp4"), 2)
        self.assertEqual(self.code("Bash", command="python sain.py --video a.mp4"), 0)
        (self.dossier / "a" / "b").mkdir(parents=True)
        (self.dossier / "a" / "b" / "loin.py").write_text("['-hwaccel', 'auto']", encoding="utf-8")
        for c in ("cd a/b && python loin.py", "cd a && cd b && python loin.py", 'cd "a" ; python b/loin.py', "make -C a/b loin.py"):
            self.assertEqual(self.code("Bash", command=c), 2, c)

    def test_fichiers_ecrits(self):
        self.assertEqual(self.code("Write", file_path="a.py", content="['-hwaccel', 'auto']"), 2)
        self.assertEqual(self.code("Edit", file_path="a.py", old_string="x", new_string="h264_cuvid"), 2)
        self.assertEqual(self.code("Edit", file_path="a.py", old_string="h264_cuvid", new_string="h264"), 0)
        garde = "args: ['--disable-accelerated-video-decode']"
        self.assertEqual(self.code("Edit", file_path="a.ts", old_string=garde, new_string="args: []"), 2)
        self.assertEqual(self.code("Edit", file_path="a.ts", old_string=garde, new_string=garde + ", x"), 0)
        self.assertEqual(self.code("Write", file_path="findings.md", content="-hwaccel : interdit"), 0)

    def test_appel_illisible_bloque(self):
        for entree in (b"", b"[]", b"{", b'{"tool_name": "Bash", "tool_input": 3}'):
            self.assertEqual(materiel.crochet(entree)[0], 2, entree)

    def test_preuve(self):
        self.assertIsNone(materiel.manque_crochet())  # le vrai programme, sur des appels qui ne sont pas lancés
        with mock.patch.object(materiel, "_argv_crochet", return_value=[sys.executable, "-c", "pass"]):
            self.assertIn("sans effet", materiel.manque_crochet())


FAUX_CV2 = """
CAP_ANY, CAP_PROP_HW_ACCELERATION, CAP_PROP_HW_DEVICE, CAP_PROP_HW_ACCELERATION_USE_OPENCL, VIDEO_ACCELERATION_NONE = 0, 50, 51, 52, 0
class VideoCapture:
    def __init__(self, *args):
        self.recu = args
    def open(self, *args):
        self.recu = args
        return True
    def set(self, cle, valeur):
        return (cle, valeur)
    def read(self):
        return "lu"
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.recu = "fermé"
    @staticmethod
    def waitAny(streams, timeoutNs=0):
        return [type(s).__module__ for s in streams], timeoutNs
VideoCapture_waitAny = VideoCapture.waitAny
"""


class GardePython(unittest.TestCase):
    """sitecustomize.py dans un vrai python, avec un faux cv2."""

    def lancer(self, code: str) -> str:
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "cv2").mkdir()
            (Path(d) / "cv2" / "__init__.py").write_text(FAUX_CV2, encoding="utf-8")
            env = materiel.env_logiciel({**os.environ, "PYTHONPATH": d})
            r = subprocess.run([sys.executable, "-X", "utf8", "-c", textwrap.dedent(code)], env=env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_toujours_logiciel(self):
        sortie = self.lancer("""
            import cv2
            print(cv2.VideoCapture("a").recu, cv2.VideoCapture("a", 1900).recu, cv2.VideoCapture("a", 1900, [3, 640]).recu)
            print(cv2.VideoCapture().recu, cv2.VideoCapture(filename="a", apiPreference=5).recu)
            c = cv2.VideoCapture(); c.open("b"); print(c.recu, c.set(3, 640))
        """)
        self.assertEqual(
            sortie.splitlines(),
            ["('a', 0, [50, 0]) ('a', 1900, [50, 0]) ('a', 1900, [3, 640, 50, 0])", "() ('a', 5, [50, 0])", "('b', 0, [50, 0]) (3, 640)"],
        )

    def test_demande_refusee(self):
        sortie = self.lancer("""
            import cv2
            def essayer(f):
                try:
                    f()
                    print("passé")
                except RuntimeError as e:
                    print("refusé" if "interdit" in str(e) else e)
            c = cv2.VideoCapture("a")
            essayer(lambda: cv2.VideoCapture("a", 1900, [50, 1]))
            essayer(lambda: cv2.VideoCapture("a", 1900, [51, 0]))
            essayer(lambda: c.open("a", 1900, [50, 2]))
            essayer(lambda: c.set(50, 1.0))
        """)
        self.assertEqual(sortie.split(), ["refusé"] * 4)

    def test_le_lecteur_est_enveloppe_pas_herite(self):
        sortie = self.lancer("""
            import cv2
            print([c.__module__ for c in cv2.VideoCapture.__mro__])
            c = cv2.VideoCapture("a")
            print(c.read(), cv2.VideoCapture.read(c), c.recu, hasattr(c, "absent"), hasattr(cv2.VideoCapture.__new__(cv2.VideoCapture), "recu"))
            with c as d:
                print(d is c)
            print(c.recu, cv2.VideoCapture.waitAny([c], 5), cv2.VideoCapture_waitAny([c]))
        """)
        self.assertEqual(
            sortie.splitlines(),
            ["['sitecustomize', 'builtins']", "lu lu ('a', 0, [50, 0]) False False", "True", "fermé (['cv2'], 5) (['cv2'], 0)"],
        )

    def test_environnement(self):
        env = materiel.env_logiciel(materiel.env_logiciel({"PYTHONPATH": "x", "OPENCV_VIDEOIO_PRIORITY_MSMF": "9"}))
        self.assertEqual(env["PYTHONPATH"], os.pathsep.join([str(materiel.GARDE_PYTHON), "x"]))
        self.assertEqual(env["OPENCV_VIDEOIO_PRIORITY_MSMF"], "0")

    def test_preuve(self):
        self.assertIsNone(materiel.manque_python([sys.executable, "-X", "utf8"]))
        self.assertIn("absente", materiel.manque_python([sys.executable, "-I"]))


@unittest.skipUnless(importlib.util.find_spec("cv2") or os.environ.get("CI"), "OpenCV absent de ce python")
class VraiOpenCV(unittest.TestCase):
    """La garde avec le vrai OpenCV, dans un processus à part (#86). Décodage par le processeur seulement."""

    CODE = """
        import gc, sys
        import cv2, numpy as np
        f = sys.argv[1]
        assert cv2.VideoCapture.decodage_logiciel
        w = cv2.VideoWriter(f, cv2.CAP_OPENCV_MJPEG, cv2.VideoWriter_fourcc(*"MJPG"), 25, (320, 240))
        assert w.isOpened()
        for i in range(20):
            w.write(np.full((240, 320, 3), 10 * i, np.uint8))
        w.release()
        for tour in range(40):
            c = cv2.VideoCapture(f, cv2.CAP_FFMPEG)
            assert c.isOpened() and c.get(cv2.CAP_PROP_FRAME_COUNT) == 20
            assert c.get(cv2.CAP_PROP_HW_ACCELERATION) == cv2.VIDEO_ACCELERATION_NONE
            images = 0
            while c.read()[0]:
                images += 1
            assert images == 20, images
            if tour % 2:
                c.release()
            del c
            gc.collect()
        print("propre")
    """

    def test_ouvrir_et_detruire_des_lecteurs(self):
        with tempfile.TemporaryDirectory() as d:
            commande = [sys.executable, "-X", "utf8", "-X", "faulthandler", "-c", textwrap.dedent(self.CODE), str(Path(d) / "essai.avi")]
            env = materiel.env_logiciel(dict(os.environ))
            r = subprocess.run(commande, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "propre"), r.stderr)


if __name__ == "__main__":
    unittest.main()
