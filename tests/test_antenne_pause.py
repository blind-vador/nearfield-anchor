import sys
import time
import unittest
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / d) for d in ("config", "lib", "bridge", "console", "watchers")]
import alarmes as a
import capteurs_watch as c
import recepteurs


class Radio(unittest.TestCase):
    def test_rotation(self):
        ref = c.FREQUENCIES[-1]
        vues = {ref: time.time()}
        tour = [c._frequence(i, vues) for i in range(10)]
        self.assertEqual(tour[::2], [ref]*5)
        self.assertEqual(set(tour), set(c.FREQUENCIES))
        self.assertEqual([c._frequence(i, {}) for i in range(6)], c.FREQUENCIES)

    def test_changement(self):
        with tempfile.TemporaryDirectory() as d, patch.multiple(c,
                FENETRES_VIDES=d+"/v", FENETRES_RATEES=d+"/r", TRAMES_PAR_FREQ=d+"/f"), \
                patch.object(recepteurs, "moi", side_effect=["A","A","A","B"]):
            c._compter_fenetre("433.92M", 1, True)
            c._compter_fenetre("433.92M", 0, True)
            c._compter_fenetre("915M", 0, True)
            self.assertEqual(Path(d,"v").read_text(), "1")
            c._compter_fenetre("433.92M", 0, True)
            self.assertEqual(Path(d,"v").read_text(), "1")
            self.assertEqual(Path(d,"v.cle").read_text(), "B")

    def test_intervalle(self):
        for mise_a_jour in (False, True):
            donnees = bytearray()
            lecteur = Mock()
            lecteur.stdin.write.side_effect = donnees.extend
            def controle():
                if len(donnees) > 1600:
                    return "compris"
                if mise_a_jour and len(donnees) >= 60:
                    return "actualiser"
            with patch.object(a, "RATE", 20), patch.object(a, "_acquittee", return_value=False), \
                    patch.object(a.subprocess, "Popen", return_value=lecteur), \
                    patch.object(a.audio_lock, "scale", side_effect=lambda x:x), \
                    patch.object(a, "_pcm", side_effect=[np.ones(40), np.ones(86)*1000]):
                fin = a._sonner("son", "voix", 0, controle=controle)
            pcm = np.frombuffer(donnees, dtype=np.int16)
            self.assertTrue((pcm[20:106] > 900).all())
            self.assertTrue((pcm[106:506] == 1).all())
            if mise_a_jour:
                self.assertEqual(fin, "actualiser")
                self.assertGreaterEqual(len(pcm), 506)
                lecteur.terminate.assert_not_called()
            else:
                self.assertGreater(pcm[506], 900)

    def test_crue_meteo(self):
        annoncer = Mock()
        with patch.object(a.time,"time",side_effect=[0,1,3,14,65]), patch.object(a.time,"sleep"), \
                patch.object(a,"_pcm",return_value=np.ones(42)), patch("sound_player.play_sound_effect") as son:
            a.boucle_meteo("son","texte",60,"meteo",annoncer)
            self.assertEqual(annoncer.call_count, 2)
            self.assertEqual(len(son.call_args.kwargs["pcm"]), 44100*2*2*10)
