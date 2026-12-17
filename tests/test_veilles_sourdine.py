"""Essais sans matériel, sans réseau ni émission sonore."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / d) for d in ("config", "watchers", "lib", "bridge", "tools", "console")]
import keys
import sourdine as s
import meteo_watch as m
import crue_watch as c
import adsb_watch as ads
import sante_sources as sources


class Veilles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for obj, nom, valeur in ((sources.chemins, "BASE", tmp.name), (s, "_muette", False),
                                  (s, "_echap", 0), (c, "STATE_FILE", tmp.name + "/etat")):
            p = patch.object(obj, nom, valeur)
            p.start()
            self.addCleanup(p.stop)

    def test_ctrl_echap(self):
        tracker = keys._Tracker()
        def touche(nom, valeur=1):
            tracker._key(Mock(code=keys.evdev.ecodes.ecodes[nom], value=valeur))
        with patch.object(s, "_regler") as regler, patch.object(s, "_bip") as bip:
            touche("KEY_LEFTCTRL")
            touche("KEY_ESC")
            touche("KEY_ESC", 2)
            touche("KEY_LEFTCTRL", 0)
            self.assertTrue(s.filtrer("\x1b"))
            touche("KEY_A")
            self.assertEqual(bip.call_count, 2)
            self.assertTrue(s.filtrer("a"))
            touche("KEY_RIGHTCTRL")
            touche("KEY_ESC")
            self.assertTrue(s.filtrer("\x1b"))
            self.assertFalse(s.filtrer("\x1b"))
            self.assertFalse(s.filtrer("a"))
            self.assertEqual([x.args[0] for x in regler.call_args_list], [True, False])

    def test_pas_de_fausse_confirmation(self):
        with patch.object(s, "_regler", side_effect=OSError()), patch.object(s, "_bip"):
            s.touche("KEY_ESC", 1, {"ctrl"})
            self.assertFalse(s.filtrer("a"))

    def test_meteo(self):
        def vent(v):
            return dict(time=["10:00"], precipitation=[0], wind_gusts_10m=[v], lightning_potential=[0])
        donnees = [vent(72), None, vent(None), vent(103), vent(0)]
        with patch.object(m, "fetch_nowcast", side_effect=donnees), patch.object(m.time, "sleep"), \
             patch.object(m, "_speak_initial_alert") as alerte, patch.object(m, "_speak_lightly") as fin:
            with self.assertRaises(StopIteration):
                m._nowcast_watcher()
            self.assertEqual([a.args[0] for a in alerte.call_args_list], [3,4])
            self.assertEqual(fin.call_count, 1)

    def test_egalite(self):
        self.assertEqual(m._analyze_nowcast(dict(time=[1,2], precipitation=[0,5],
                                                wind_gusts_10m=[80,0])), (3,"wind_gusts_10m",0))

    def test_crue(self):
        with patch.object(c.requests, "get") as get:
            get.return_value.headers = {"Content-Type":"text/html"}
            self.assertIsNone(c.fetch_vigilance_level())
            get.return_value.headers = {}
            for code, niv in [("CdEntCru","NivInfViCr"), ("CdEntVigiCru","NivSituVigiCruEnt")]:
                get.return_value.json.return_value = {"features":[{"properties":{code:c.TRONCON_CODE, niv:"3"}}]}
                self.assertEqual(c.fetch_vigilance_level(), 3)

    def test_crue_deja_orange(self):
        with patch.object(c, "fetch_vigilance_level", side_effect=[3,None,3]), patch.object(c.time, "sleep"), \
             patch.object(c, "_speak_initial_alert") as alerte:
            with self.assertRaises(StopIteration):
                c.main()
            self.assertEqual(alerte.call_count, 1)

    def test_sante(self):
        sources.noter("crues", False)
        self.assertIn("Vigicrues", list(sources.problemes())[0])
        sources.noter("crues", True)
        self.assertEqual(list(sources.problemes()), [])

    def test_avions(self):
        def avion(t,code):
            a = [None]*18
            a[0], a[4], a[14] = "abc", t, code
            return a
        for distant, local, attendu in [(avion(1,"7000"),avion(2,"7700"),"7700"),
                                         (avion(3,None),avion(2,"7700"),"7700"),
                                         (avion(3,"7000"),avion(2,"7700"),"7000")]:
            result, uniquement = ads._merge([distant],[local],pour_codes=True)
            self.assertEqual(result[0][14], attendu)
            self.assertFalse(uniquement)
