import sys
import unittest
from pathlib import Path
from unittest.mock import patch, call

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / d)
                for d in ("config", "tools", "watchers", "lib", "bridge")]
import compagnon_serveur as s


class Signaux(unittest.TestCase):
    def setUp(self):
        for nom, valeur in (("_annonces", set()), ("_departs", {}), ("_channels", {})):
            self.enterContext(patch.object(s, nom, valeur))
        self.son = self.enterContext(patch.object(s, "_son"))
        self.timer = self.enterContext(patch.object(s.threading, "Timer"))

    def test_interface(self):
        carte = {"role": "interface"}
        s._arrivee_audio("interface", carte)
        s._depart_audio("interface", carte)
        self.son.assert_not_called()
        self.timer.assert_not_called()

    def test_rebond(self):
        for _ in range(2):
            s._arrivee_audio("mac", {})
            s._depart_audio("mac", {})
        vieux, actuel = self.timer.call_args_list
        s._parti(*vieux.kwargs["args"])
        self.son.assert_called_once_with("mac_connecte")
        s._parti(*actuel.kwargs["args"])
        s._parti(*actuel.kwargs["args"])
        s._arrivee_audio("mac", {})
        self.assertEqual(self.son.call_args_list, [call("mac_connecte"), call("mac_deconnecte"),
                                                   call("mac_connecte")])

    def test_deux_machines(self):
        for cid in ("pc", "mac"):
            s._arrivee_audio(cid, {})
            s._arrivee_audio(cid, {})
        self.assertEqual(self.son.call_count, 2)
