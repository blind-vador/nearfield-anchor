"""Reproduction sans clé, réinitialisation USB, Wi-Fi ou serveur vocal."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch, mock_open

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / d) for d in ("config", "watchers", "lib", "bridge", "tools", "console")]
import dongle_fige as df
import recepteurs
import airband_bridge as air
import lecture_flux
import veille_systeme as vs
import voix


class Stabilite(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cles = [dict(ident=k, serie=k, usb="port"+k, devnum=k, prise_en_charge=True) for k in "AB"]
        self.usb = Mock(return_value=Mock(returncode=0, stdout="", stderr=""))
        for p in (patch.object(df, "ETAT", tmp.name + "/etat"), patch.object(df, "APRES_REINIT_SEC", 0),
                  patch.object(df, "_contexte", return_value={}), patch.object(df.subprocess, "run", self.usb),
                  patch.object(recepteurs, "detecter", return_value=self.cles), patch.dict(os.environ, NF_CLE="A")):
            p.start()
            self.addCleanup(p.stop)

    def test_absence(self):
        self.cles.pop(0)
        self.assertFalse(df.signaler("rtl_power"))
        self.usb.assert_not_called()

    def test_changement(self):
        with patch.object(df, "_contexte", side_effect=lambda dev: self.cles.pop(0)):
            self.assertFalse(df.signaler("rtl_power"))
        self.usb.assert_not_called()

    def test_independance(self):
        self.assertFalse(df.signaler("rtl_power", sur=False))
        with patch.dict(os.environ, NF_CLE="B"):
            df.remis("rtl_power")
            self.assertFalse(df.signaler("rtl_power", sur=False))
            self.assertTrue(df.signaler("rtl_power", sur=False))
        self.assertTrue(df.signaler("rtl_power", sur=False))
        self.assertFalse(df.signaler("rtl_power"))
        self.assertEqual([x.args[0][-1] for x in self.usb.call_args_list], ["portB", "portA"])
        self.assertEqual([x["ident"] for x in df.reinits_depuis(0)], ["B", "A"])

    def test_ports_simultanes(self):
        fen = dict(name="atis", channels=[(132800000, 9000)], mode="am", centerfreq_hz=132800000)
        ports = []
        def verifier(window, dwell, socks, chemin):
            port = next(iter(socks)).getsockname()[1]
            self.assertIn(f"dest_port = {port};", Path(chemin).read_text())
            ports.append(port)
            if len(ports) == 1:
                air.scan_window(fen)
        with patch.object(air, "_ecouter", verifier), patch.object(recepteurs, "index_texte", return_value="0"):
            air.scan_window(fen)
        self.assertEqual(len(set(ports)), 2)
        self.assertEqual(fen["channels"][0][1], 9000)

    def test_arret_isole(self):
        with patch.object(os, "listdir", return_value=["101", "102"]), patch.object(os, "getsid", return_value=99), \
             patch.object(os, "getpgid", side_effect=lambda pid: 99 if pid == 101 else 100), \
             patch.object(os, "getpgrp", return_value=10), patch("builtins.open", mock_open(read_data="rtl_tcp")), \
             patch.object(os, "kill") as tuer, patch.object(lecture_flux, "time", Mock(monotonic=Mock(side_effect=[0,5]))):
            lecture_flux.fermer_groupe(99, "A")
            self.assertEqual([c.args[0] for c in tuer.call_args_list], [101,101])

    def test_wifi_sans_attendre_la_voix(self):
        wifi = vs._Wifi()
        with patch.object(vs, "_plus_tard") as fond, patch.object(vs, "_jouer") as voix_directe, \
             patch.object(wifi, "_attendre", return_value=True):
            wifi._reparer()
            voix_directe.assert_not_called()
            self.assertEqual(fond.call_count, 2)
            self.assertEqual(self.usb.call_args.args[0][-1], "pilote")

    def test_interruption_voix(self):
        ferme = []
        async def flux():
            try:
                yield {"type":"audio", "data":b"test"}
                yield {"type":"audio", "data":b"suite"}
            finally:
                ferme.append(True)
        lecteur = Mock(text="test", voice="test", rate="+0%", _cancel=True, keep=None)
        with patch.object(voix.edge_tts, "Communicate") as tts:
            tts.return_value.stream = flux
            voix.Cloud._feed(lecteur)
        self.assertEqual(ferme, [True])
        lecteur._player.stdin.write.assert_not_called()
