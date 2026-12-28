"""Décodage logiciel imposé à OpenCV (#81). Python charge ce fichier au démarrage quand son dossier est dans PYTHONPATH, ce que
font le juge et la passe de recherche (materiel.env_logiciel) : aucun code d'expérience n'a à y penser.

`cv2.VideoCapture` demande alors toujours VIDEO_ACCELERATION_NONE. Ce n'est pas le défaut partout : sous Windows, le lecteur de
secours d'OpenCV (MSMF) prend le matériel quand rien n'est précisé. Une demande de décodage matériel lève une erreur.
"""

import sys

MARQUE = "trampovision-decodage-logiciel"
REFUS = "décodage vidéo matériel interdit sur ce poste (tools/factory/README.md, « Décodage logiciel seulement »)"


def _imposer(cv2) -> None:
    base = getattr(cv2, "VideoCapture", None)
    if base is None or getattr(base, "decodage_logiciel", False) or not hasattr(cv2, "CAP_PROP_HW_ACCELERATION"):
        return
    acceleration, aucune = int(cv2.CAP_PROP_HW_ACCELERATION), int(cv2.VIDEO_ACCELERATION_NONE)
    carte, opencl = int(cv2.CAP_PROP_HW_DEVICE), int(cv2.CAP_PROP_HW_ACCELERATION_USE_OPENCL)

    def verifier(cle, valeur) -> None:
        cle, valeur = int(cle), int(valeur)
        if (cle == acceleration and valeur != aucune) or (cle == carte and valeur >= 0) or (cle == opencl and valeur):
            raise RuntimeError(REFUS)

    def completer(args: tuple, kw: dict) -> tuple:
        """(source, lecteur, paramètres), l'absence d'accélération toujours écrite."""
        args, kw = list(args), dict(kw)
        for noms in (("filename", "index", "source"), ("apiPreference",), ("params",)):
            for nom in noms:
                if nom in kw:
                    args.append(kw.pop(nom))
        if kw or not 1 <= len(args) <= 3:
            raise TypeError("cv2.VideoCapture : source, apiPreference, params attendus")
        source, lecteur, params = [*args, cv2.CAP_ANY, []][:3] if len(args) == 1 else [*args, []][:3]
        params = [int(p) for p in params]
        for cle, valeur in zip(params[::2], params[1::2]):
            verifier(cle, valeur)
        if acceleration not in params[::2]:
            params += [acceleration, aucune]
        return source, lecteur, params

    class VideoCapture(base):
        decodage_logiciel = True

        def __init__(self, *args, **kw):
            if args or kw:
                super().__init__(*completer(args, kw))
            else:
                super().__init__()

        def open(self, *args, **kw):
            return super().open(*completer(args, kw))

        def set(self, propId, value):
            verifier(propId, value)
            return super().set(propId, value)

    cv2.VideoCapture = VideoCapture


class _Crochet:
    """Trouve cv2 comme Python l'aurait fait, et le modifie juste après son chargement."""

    def find_spec(self, nom, path=None, target=None):
        if nom != "cv2":
            return None
        for autre in sys.meta_path:
            spec = None if autre is self else autre.find_spec(nom, path, target)
            if spec is None:
                continue
            if spec.loader is not None:
                charger = spec.loader.exec_module

                def exec_module(module):
                    charger(module)
                    _imposer(module)

                spec.loader.exec_module = exec_module
            return spec
        return None


sys.meta_path.insert(0, _Crochet())
