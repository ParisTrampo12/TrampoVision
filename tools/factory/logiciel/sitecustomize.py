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

    def natif(lecteur):
        return lecteur._lecteur if isinstance(lecteur, VideoCapture) else lecteur

    class VideoCapture:
        """Contient le lecteur d'OpenCV, n'en hérite pas : détruire une instance d'une sous-classe corrompt la mémoire (#86)."""

        decodage_logiciel = True

        def __init__(self, *args, **kw):
            self._lecteur = base(*completer(args, kw)) if args or kw else base()

        def __getattr__(self, nom):  # ce que cette classe ne définit pas : le lecteur d'OpenCV répond
            if nom == "_lecteur":  # pas encore construit
                raise AttributeError(nom)
            return getattr(self._lecteur, nom)

        def open(self, *args, **kw):
            return self._lecteur.open(*completer(args, kw))

        def set(self, propId, value):
            verifier(propId, value)
            return self._lecteur.set(propId, value)

    def deleguer(nom: str):
        def methode(self, *args, **kw):
            return getattr(self._lecteur, nom)(*args, **kw)

        methode.__name__, methode.__doc__ = nom, getattr(base, nom).__doc__
        return methode

    def attendre(fonction):
        def waitAny(streams, *args, **kw):
            return fonction([natif(x) for x in streams], *args, **kw)

        return waitAny

    # Les autres méthodes, sur la classe aussi : cv2.VideoCapture.read(lecteur) marche comme avant.
    for nom in dir(base):
        if not nom.startswith("_") and nom not in vars(VideoCapture) and callable(getattr(base, nom)):
            setattr(VideoCapture, nom, staticmethod(attendre(base.waitAny)) if nom == "waitAny" else deleguer(nom))
    if hasattr(base, "__enter__"):  # `with` ne cherche ces deux-là que sur la classe ; il rend ce lecteur-ci, pas celui d'OpenCV
        VideoCapture.__enter__ = lambda self: (self._lecteur.__enter__(), self)[1]
        VideoCapture.__exit__ = deleguer("__exit__")
    if hasattr(cv2, "VideoCapture_waitAny"):
        cv2.VideoCapture_waitAny = attendre(cv2.VideoCapture_waitAny)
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
