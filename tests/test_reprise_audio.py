import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / d) for d in ("console", "lib", "config", "watchers", "bridge", "tools")]
import keys
import sound_player


class Reprise(unittest.TestCase):
    def test_debranchement_pendant_inventaire(self):
        clavier = Mock(path="kbd")
        clavier.name = "Clavier"
        clavier.capabilities.return_value = {keys.evdev.ecodes.EV_KEY: []}
        with patch.object(keys.evdev, "list_devices", return_value=["perdu", "kbd"]), patch.object(
                keys.evdev, "InputDevice", side_effect=[FileNotFoundError(), clavier]):
            self.assertEqual(keys._keyboard_devices(), [clavier])

    def test_retour_avec_autre_peripherique(self):
        autre = Mock(path="autre")
        clavier = Mock(path="kbd")
        clavier.name = "Clavier"
        clavier.capabilities.return_value = {keys.evdev.ecodes.EV_KEY: []}
        with patch.object(keys.evdev, "list_devices", return_value=["autre", "kbd"]), patch.object(
                keys.evdev, "InputDevice", return_value=clavier) as ouvrir:
            self.assertEqual(keys._keyboard_devices([autre]), [autre, clavier])
            ouvrir.assert_called_once_with("kbd")

    def test_lecteur_fige(self):
        r, w = os.pipe()
        with os.fdopen(w, "wb") as sortie, os.fdopen(r, "rb"):
            os.set_blocking(w, False)
            debut = time.monotonic()
            with self.assertRaises(subprocess.TimeoutExpired):
                sound_player.envoyer_pcm(sortie, bytes(2000000), debut + .1)
            self.assertLess(time.monotonic() - debut, 1)

    def test_lecture_complete(self):
        data = bytes(range(256)) * 1000
        with subprocess.Popen(["wc", "-c"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
            os.set_blocking(p.stdin.fileno(), False)
            sound_player.envoyer_pcm(p.stdin, data, time.monotonic() + 3)
            p.stdin.close()
            self.assertEqual(int(p.stdout.read()), len(data))
