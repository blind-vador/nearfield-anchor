"""Caches temporaires, aucune requete ni lecture audio."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / d) for d in ("lib", "watchers", "config", "tools", "bridge", "console")]
import meteo_watch as meteo
import voix_preparation as prep
import voix_sources as vs
import speak
import phrases_fixes


class Cache(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.replace(speak, "TTS_CACHE_DIR", tmp.name)
        self.replace(vs, "microsoft_ok", lambda: True)
        self.replace(vs, "reglage", lambda s: dict(voix=vs.ALEATOIRE_TOUT, debit="+5%", hauteur="+2Hz"))
        self.replace(vs, "tirage", lambda mode: ["A", "A", "B", "piper:google#fr", "piper:mbrola#fr1"])
        self.replace(vs, "permise", lambda v: v != "B")

    def replace(self, module, name, value):
        p = patch.object(module, name, value)
        p.start()
        self.addCleanup(p.stop)

    def test_meteo(self):
        texte = meteo.texte_alerte(3, "vent")
        messages = list(prep._meteo())
        self.assertIn(texte, messages)
        self.assertIn(meteo.SAFETY_ADVICE["vent"], messages)
        with patch.object(meteo, "speak_with_lead_sound") as dire, patch.object(
                meteo.time, "time", side_effect=[0, 1, 100]):
            meteo._loop_alarm_sound("jingle", texte)
            self.assertTrue(dire.call_args.kwargs["repetitive"])

    def test_tirage(self):
        choix = list(prep._choix_distants("alertes"))
        self.assertEqual([c["voix"] for c in choix], ["A", "piper:google#fr"])
        self.assertEqual(vs.suffixe(choix[0]), "@+5%+2Hz")

    def test_relecture(self):
        def synth(t, holder, *args):
            p = self.root / "sample.mp3"
            p.write_bytes(b"sample")
            holder[0] = (str(p), "A")
        c = next(prep._choix_distants("alertes"))
        with patch.object(speak, "_synthesize_edge_tts", side_effect=synth) as synthese, patch.object(
                speak, "play_sound_effect") as play, patch.object(phrases_fixes, "est_fixe", return_value=True):
            self.assertTrue(speak.preparer_choix("Alerte !", c))
            self.assertTrue(speak.preparer_choix("Alerte !", c))
            speak._annoncer(None, "Alerte !", choix=dict(c, aleatoire=True))
            self.assertEqual(play.call_count, 1)
            self.assertEqual(synthese.call_count, 1)

    def test_echec_isole(self):
        with patch.object(speak, "_do_synthesize", side_effect=ValueError("test")), patch.object(
                vs, "noter_microsoft") as etat:
            speak._synthesize_edge_tts("test", [None], ["A"], fond=True)
            etat.assert_not_called()

    def test_fichier_en_cours(self):
        c = dict(moteur="piper", voix="piper:google#fr", aleatoire=True)
        dossier = Path(speak._repetitive_cache_dir("test"))
        dossier.mkdir()
        (dossier / "piper-google#fr.wav.1.tmp.wav").touch()
        self.assertIsNone(speak._echantillon("test", c))

    def test_reecriture(self):
        self.replace(prep, "_textes_distants", lambda: [(t, ("alertes", "radio")) for t in ("Jour", "Jour", "Nuit")])
        jobs = list(prep._manquants())
        self.assertEqual(len(jobs), 4)
        for t, _, path, _ in jobs:
            if t == "Jour":
                p = Path(path)
                p.parent.mkdir(exist_ok=True)
                p.write_bytes(b"sample")
        self.assertEqual([j[0] for j in prep._manquants()], ["Nuit", "Nuit"])
