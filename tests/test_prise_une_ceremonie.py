#!/usr/bin/env python3
"""Une prise, une ceremonie ; un dongle fige n'arrete plus la veille (2026-12-01).

Signale par l'utilisateur :
- sur un canal mixte, la meme prise jouait plusieurs ceremonies (shim, annonce, shim)
  qui alternaient entre FM etroite (souffle des rafales DMR) et DMR en clair ;
- les prises radio ne passaient plus : depuis le 29/11 a 9 h 20, la veille attendait
  un dongle fige dans le banc du Pi (lecture sans limite).
Sans son ni dongle. Lancer : python3 tests/test_prise_une_ceremonie.py
"""
import os
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

ICI = os.path.dirname(os.path.abspath(__file__))
for d in ("lib", "watchers", "tools", "config"):
    sys.path.insert(0, os.path.join(ICI, "..", d))

import ceremonie_radio as ceremonie  # noqa: E402


class Session:
    def __init__(self):
        self.fichiers = []

    def add_audio_file(self, chemin, contenu=False):
        self.fichiers.append(os.path.basename(chemin))


class UneCeremonie(unittest.TestCase):
    def setUp(self):
        self.session = Session()
        self.joues = []
        self.annonces = []

        def annonce(phrase, source=None):
            self.annonces.append(phrase)
            return "/tmp/annonce-%d.wav" % len(self.annonces)
        import sound_player
        self.p = [mock.patch.object(sound_player, "get_recording_session", lambda: self.session),
                  mock.patch.object(sound_player, "play_sound_effect",
                                    side_effect=lambda p, **k: self.joues.append(os.path.basename(p))),
                  mock.patch.object(sound_player, "play_lead_then",
                                    side_effect=lambda lead, suite, **k: (self.joues.append(os.path.basename(lead)),
                                                                          suite())),
                  mock.patch("audio_lock.dropped", return_value=False),
                  mock.patch.object(ceremonie, "_fichier_annonce", side_effect=annonce),
                  mock.patch.object(ceremonie, "_fichiers", return_value=("/s/incoming.mp3", "/s/freq_open.mp3")),
                  mock.patch.object(ceremonie, "son_fin", return_value="/s/freq_over.mp3"),
                  mock.patch.object(ceremonie, "modulation_dite", side_effect=lambda m: m),
                  mock.patch("phrases.dire", side_effect=lambda cle, **k: "%(bande)s, %(modulation)s." % k)]
        for x in self.p:
            x.start()
        ceremonie._courant.update(session=None, dites=set())

    def tearDown(self):
        for x in self.p:
            x.stop()

    def test_canal_mixte_une_seule_ceremonie(self):
        ceremonie.ouvrir("veille DMR", "FM étroite")
        ceremonie.ouvrir("veille DMR", "DMR")
        ceremonie.ouvrir("veille DMR", "FM étroite")
        ceremonie.ouvrir("veille DMR", "DMR")
        ceremonie.fermer(463.2248e6)
        self.assertEqual(self.joues.count("incoming.mp3"), 1)
        self.assertEqual(self.joues.count("freq_open.mp3"), 1)
        self.assertEqual(self.session.fichiers.count("incoming.mp3"), 1)
        self.assertEqual(self.session.fichiers.count("freq_over.mp3"), 1)
        # la modulation qui change est dite une fois, sans shim
        self.assertEqual(self.annonces, ["veille DMR, FM étroite.", "DMR."])

    def test_prise_suivante_a_sa_ceremonie(self):
        ceremonie.ouvrir("veille DMR", "DMR")
        ceremonie.fermer(463.2248e6)
        ceremonie.ouvrir("veille DMR", "DMR")
        self.assertEqual(self.joues.count("incoming.mp3"), 2)

    def test_nouvelle_session_nouvelle_ceremonie(self):
        ceremonie.ouvrir("veille DMR", "DMR")
        self.session = Session()
        ceremonie.ouvrir("veille DMR", "DMR")
        self.assertEqual(self.joues.count("incoming.mp3"), 2)


class DongleFige(unittest.TestCase):
    def test_banc_ne_bloque_plus(self):
        """rtl_sdr qui tourne sans plus rien envoyer : le banc rend la main et signale le dongle."""
        import banc_local
        faux_banc = types.SimpleNamespace(Banc=lambda *a: types.SimpleNamespace(
            ajouter=lambda o: None, actif=False, ecrire=lambda d: {}, ecrire_flux=lambda p: False))
        # quelques octets, puis plus rien, sans se terminer
        script = "import sys,time; sys.stdout.buffer.write(b'x'*1000); sys.stdout.flush(); time.sleep(60)"
        vrai_popen = subprocess.Popen

        def popen(cmd, **k):
            return vrai_popen([sys.executable, "-c", script], **k)
        signale = []
        with mock.patch.dict(sys.modules, {"banc_demod": faux_banc}), \
                mock.patch.object(banc_local.subprocess, "Popen", side_effect=popen), \
                mock.patch.object(banc_local, "DONGLE_MUET_SEC", 1.0), \
                mock.patch("dongle_fige.signaler", side_effect=lambda *a, **k: signale.append(k.get("sur"))):
            debut = time.time()
            res = banc_local.ecouter(130.1664e6, 32, 14, 90)
        self.assertLess(time.time() - debut, 15)
        self.assertFalse(res["ok"])
        self.assertIn("dongle muet", res["erreur"])
        self.assertEqual(signale, [True])
        import shutil
        shutil.rmtree(res["_tmp"], ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
