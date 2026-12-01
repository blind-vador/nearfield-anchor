#!/usr/bin/env python3
"""Arret propre des programmes du dongle (2026-12-01, decrochage du matin : rtl_power
bloque puis tue net par subprocess.run, rtl_airband tue au bout de 3 s, indices
de cle muette jamais transmis a dongle_fige). Sans dongle.
Lancer : python3 tests/test_arret_dongle.py
"""
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

ICI = os.path.dirname(os.path.abspath(__file__))
for d in ("lib", "watchers", "tools", "config"):
    sys.path.insert(0, os.path.join(ICI, "..", d))

import lecture_flux  # noqa: E402

# Un faux programme radio : ecrit dans son tuyau, et finit proprement a SIGTERM
# (comme rtl_* : do_exit puis rtlsdr_cancel_async) en notant qu'il l'a fait.
PROPRE = r"""
import signal, sys, time
def fin(*a):
    open(sys.argv[1], "w").write("propre"); sys.exit(0)
signal.signal(signal.SIGTERM, fin)
while True:
    sys.stdout.buffer.write(b"x" * 65536); sys.stdout.flush()
"""
SOURD = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"


class Executer(unittest.TestCase):
    def test_rend_le_resultat(self):
        r = lecture_flux.executer([sys.executable, "-c", "print('ok')"], timeout=10, capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ok"))

    def test_delai_depasse_arret_doux_et_signal(self):
        trace = os.path.join(ICI, ".arret_doux")
        signaux = []
        with mock.patch("dongle_fige.signaler", side_effect=lambda *a, **k: signaux.append(k.get("sur"))):
            with self.assertRaises(subprocess.TimeoutExpired):
                lecture_flux.executer([sys.executable, "-c", PROPRE.replace("sys.argv[1]", repr(trace))],
                                      timeout=1, nom="rtl_power")
        self.assertTrue(os.path.exists(trace), "SIGTERM d'abord, pas un SIGKILL immediat")
        os.remove(trace)
        self.assertEqual(signaux, [True])


class Arreter(unittest.TestCase):
    def test_tuyau_plein_vide_puis_arret_propre(self):
        trace = os.path.join(ICI, ".arret_tuyau")
        proc = subprocess.Popen([sys.executable, "-c", PROPRE.replace("sys.argv[1]", repr(trace))],
                                stdout=subprocess.PIPE)
        time.sleep(1)    # personne ne lit : le tuyau est plein, le programme bloque en ecriture
        with mock.patch("dongle_fige.signaler") as sig:
            self.assertTrue(lecture_flux.arreter(proc, "rtl_fm (essai)"))
        self.assertTrue(os.path.exists(trace))
        os.remove(trace)
        sig.assert_not_called()

    def test_tue_signale_un_soupcon(self):
        proc = subprocess.Popen([sys.executable, "-c", SOURD], stdout=subprocess.PIPE)
        time.sleep(0.5)
        with mock.patch("dongle_fige.signaler") as sig:
            self.assertFalse(lecture_flux.arreter(proc, "rtl_airband", delai_s=1))
        sig.assert_called_once()
        self.assertFalse(sig.call_args.kwargs.get("sur"))


if __name__ == "__main__":
    unittest.main()
