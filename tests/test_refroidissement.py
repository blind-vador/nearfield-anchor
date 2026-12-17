"""Aucune écriture matérielle, ni haut-parleur, ni attente réelle."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / d) for d in ("console", "lib", "config", "watchers", "bridge", "tools")]
import refroidissement as r
import refroidissement_cmd as cmd


class TestVentilation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for k, v in (("SYS", self.root), ("CONFIG", self.root / "reglages"), ("regulation", r.Regulation())):
            p = patch.object(r, k, v)
            p.start()
            self.addCleanup(p.stop)
        self.zone = self.root / "thermal/thermal_zone0"
        self.zone.mkdir(parents=True)
        (self.zone / "type").write_text("cpu-thermal")
        (self.zone / "temp").write_text("54000")

    def pilote(self, n=0, nom="pwmfan"):
        h = self.root / f"hwmon/hwmon{n}"
        h.mkdir(parents=True)
        (h / "name").write_text(nom)
        (h / "pwm1").write_text("111")
        return h / "pwm1"

    def test_commandes(self):
        for phrase in ("ventilo", "ventilateur", "reglage des ventilos", "reglage du refroidissement",
                       "tester les ventilateurs", "ventilation du pi"):
            self.assertTrue(cmd.concerne(phrase.split()))
        for phrase in ("ventilo 50", "ventilateur imprimante", "coupe le ventilo", "temperature"):
            self.assertFalse(cmd.concerne(phrase.split()))

    def test_absence(self):
        self.assertIn("indisponible", r.regulation.tester(Mock()))
        self.assertEqual(r.temperature(), 54)
        p = self.pilote(nom="inconnu")
        self.assertFalse(r.detecter()[0])
        self.assertEqual(p.read_text(), "111")

    def test_noyau(self):
        self.pilote()
        c = self.zone.parent / "cooling_device1"
        c.mkdir()
        (c / "type").write_text("pwm-fan")
        (self.zone / "cdev0").symlink_to(c)
        self.assertFalse(r.detecter()[0])

    def test_gpio(self):
        p = self.pilote(nom="gpio_fan")
        self.assertFalse(r.detecter()[0])
        p.with_name("pwm1_enable").write_text("1")
        self.assertEqual(len(r.detecter()[0]), 1)

    def test_courbe(self):
        p = r.proposer([54]*19 + [62])
        self.assertTrue(r.valide(p))
        self.assertEqual(r.vitesse(p, 54), 60)
        self.assertEqual(r.vitesse(p, 53, 60), 60)
        self.assertEqual(r.vitesse(p, 51, 60), 40)
        self.assertEqual(r.vitesse(p, None), 100)
        self.assertEqual(r.vitesse(p, 70), 100)
        p[1][0] = p[0][0]
        self.assertFalse(r.valide(p))

    def test_multi(self):
        a, b = self.pilote(), self.pilote(1, "pwm_fan")
        r.enregistrer(r.proposer([]), r.detecter()[0])
        r.regulation.ajuster()
        self.assertEqual([x.read_text() for x in (a, b)], ["153", "153"])
        (self.zone / "temp").unlink()
        r.regulation.ajuster()
        self.assertEqual(a.read_text(), "255")
        r.regulation.fermer()
        self.assertEqual([x.read_text() for x in (a, b)], ["111", "111"])

    def test_40_secondes(self):
        t = [0]
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = lambda dt: t.__setitem__(0, t[0]+dt)
        sons, courbe = [], {}
        self.assertTrue(r.sequence(lambda s: courbe.update({s: r.rampe(30, s)}),
                                   lambda fin: sons.append((t[0], fin)), stop, lambda: t[0]))
        self.assertEqual(t[0], 40)
        self.assertEqual(sons, [(i, False) for i in range(5)] + [(i, True) for i in range(35, 40)])
        self.assertEqual([courbe[i] for i in (5, 20, 35, 39)], [30, 65, 100, 100])
        self.assertEqual(list(courbe.values()), sorted(courbe.values()))

    def test_interruption(self):
        p = self.pilote()
        def couper(appliquer, *args):
            appliquer(35)
            self.assertEqual(p.read_text(), "255")
            raise OSError("arrêt")
        with patch.object(r, "sequence", couper), self.assertRaises(OSError):
            r.regulation.tester(Mock())
        self.assertEqual(p.read_text(), "111")
        self.assertFalse(r.regulation.test)

    def test_menu(self):
        with patch.object(r, "mesures", return_value=[]):
            cmd.menu("ventilo", ["\x1b[C", "\x1b"], Mock(), Mock())
            self.assertEqual(r.charger(), {})
            cmd.menu("ventilo", ["\x1b[C"] + ["\t"]*9 + ["\r"], Mock(), Mock())
            self.assertEqual(r.charger()["paliers"][0], [41, 40])
            self.assertEqual(r.charger()["actifs"], [])
