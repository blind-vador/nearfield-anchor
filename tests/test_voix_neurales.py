"""Voix neurales du Mac (bridge/voix_neurale.py) et voix Gemini lues en flux (2026-12-01). Sans modele ni son."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ICI = os.path.dirname(os.path.abspath(__file__))
for d in ("lib", "watchers", "tools", "config", "bridge"):
    sys.path.insert(0, os.path.join(ICI, "..", d))

import piper_out  # noqa: E402
import speak  # noqa: E402
import voix_neurale  # noqa: E402
import voix_sources  # noqa: E402

GEMINI = {"moteur": "gemini", "voix": "gemini:Charon", "debit": "+0%", "hauteur": "+0Hz", "aleatoire": False}


class Verrou:
    dropped = False


class Catalogue(unittest.TestCase):
    def test_noms_et_identifiants(self):
        self.assertEqual(voix_neurale.identifiant("Neurale Hélène"), "helene")
        self.assertIsNone(voix_neurale.identifiant("Thomas (Enhanced)"))
        self.assertIsNone(voix_neurale.identifiant("Neurale Inconnue"))
        self.assertEqual(voix_neurale.noms(tempfile.mkdtemp()), [])        # rien d'installe : rien d'annonce

    def test_famille_et_libelle(self):
        self.assertEqual(voix_sources.famille_mac("Neurale Camille"), "mac_neurale")
        self.assertEqual(voix_sources.fournisseur("piper:mac#Neurale Camille"), "mac_neurale")
        self.assertIn("mac_neurale", voix_sources.FOURNISSEURS)
        self.assertEqual(piper_out.label("piper:mac#Neurale Victor"), "Victor, voix neurale du Mac")

    def test_service_refuse_hors_catalogue(self):
        s = voix_neurale.Service(tempfile.mkdtemp())
        s.synthetiser = lambda *a: {"wav": "ok"}
        self.assertEqual(s.traiter({"texte": "Bonjour.", "voix": "camille"}), {"wav": "ok"})
        for d in ({"texte": "", "voix": "camille"}, {"texte": "x" * 601, "voix": "camille"},
                  {"texte": "x", "voix": "../camille"}, {"texte": "x", "voix": "camille", "taux": 8000},
                  {"texte": 3, "voix": "camille"}):
            self.assertIn("erreur", s.traiter(d))


class Decoupe(unittest.TestCase):
    def test_phrases(self):
        t = ("Voyons ce que m'envoie le Mac : trois fichiers touchés. Les tests passent dans le bac, et la règle du "
             "pseudo refuse maintenant les espaces en tête. Bien. Merci !")
        m = voix_neurale.decouper(t)
        self.assertEqual(m[0], "Voyons ce que m'envoie le Mac : trois fichiers touchés.")
        self.assertEqual(" ".join(m), t)
        self.assertTrue(m[-1].endswith("Bien. Merci !"))

    def test_longue_phrase_et_vide(self):
        m = voix_neurale.decouper("mot " * 200)
        self.assertTrue(all(len(x) <= voix_neurale.MORCEAU_MAX for x in m))
        self.assertEqual(" ".join(m).split(), ["mot"] * 200)
        self.assertEqual(voix_neurale.decouper("  "), [])


class GeminiEnFlux(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.syntheses, self.joues, self.panne = [], [], set()

        def fichier(texte, voix, debit=None):
            self.syntheses.append(texte)
            if len(self.syntheses) in self.panne:
                return None
            fd, p = tempfile.mkstemp(suffix=".wav", dir=self.d)
            os.write(fd, b"RIFF")
            os.close(fd)
            return p
        self.p = [mock.patch.object(speak, "TTS_CACHE_DIR", os.path.join(self.d, "cache")),
                  mock.patch.object(voix_sources, "choix_impose", return_value=dict(GEMINI)),
                  mock.patch("gemini_tts.fichier", side_effect=fichier),
                  mock.patch("audio_lock.acquire", return_value=Verrou()),
                  mock.patch("audio_lock.release"),
                  mock.patch("audio_lock.dropped", return_value=False),
                  mock.patch.object(speak, "play_sound_effect", side_effect=lambda p, **k: self.joues.append(p))]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        shutil.rmtree(self.d)

    def test_texte_long_en_morceaux(self):
        texte = " ".join("Phrase numéro %d du compte rendu, assez longue pour compter." % i for i in range(12))
        speak.parler(texte, voix="gemini:Charon")
        self.assertGreater(len(self.syntheses), 1)
        self.assertEqual(" ".join(self.syntheses), texte)
        self.assertEqual(len(self.joues), len(self.syntheses))
        self.assertFalse(os.listdir(self.d) and [n for n in os.listdir(self.d) if n.endswith(".wav")])

    def test_texte_court_une_requete(self):
        speak.parler("Une phrase courte.", voix="gemini:Charon")
        self.assertEqual(self.syntheses, ["Une phrase courte."])

    def test_morceau_manquant_suite_en_secours(self):
        """Un morceau qui manque (quota) arrête Gemini ; la suite est dite par la voix de secours (2026-12-13 : avant,
        elle était perdue sans le dire). La voix de secours est simulée : aucun son pendant l'essai."""
        self.panne = {2}
        texte = " ".join("Phrase numéro %d du compte rendu, assez longue pour compter." % i for i in range(12))
        dites = []
        with mock.patch.object(speak, "_annoncer", side_effect=lambda son, t, **k: dites.append((t, k.get("choix")))), \
                mock.patch.object(voix_sources, "secours", return_value={"moteur": "espeak", "voix": "espeak"}):
            speak.parler(texte, voix="gemini:Charon")
        self.assertEqual(len(self.joues), 1)
        self.assertEqual(len(dites), 1)
        self.assertEqual(dites[0][1]["voix"], "espeak")
        self.assertTrue(texte.endswith(dites[0][0]))
        self.assertFalse(dites[0][0].startswith("Phrase numéro 0 "))


class GeminiPourUneSource(unittest.TestCase):
    def test_choisir(self):
        r = dict(voix_sources._defaut("trains"), voix="gemini:Charon")
        with mock.patch.object(voix_sources, "reglage", return_value=r), \
                mock.patch("gemini_tts.disponible", return_value=True):
            self.assertEqual(voix_sources.choisir("trains")["moteur"], "gemini")
        with mock.patch.object(voix_sources, "reglage", return_value=r), \
                mock.patch("gemini_tts.disponible", return_value=False), \
                mock.patch.object(voix_sources, "secours", return_value={"moteur": "piper", "voix": "x"}):
            self.assertEqual(voix_sources.choisir("trains")["moteur"], "piper")
        self.assertEqual(voix_sources.nom_voix("gemini:Charon"), "Charon (Gemini)")


if __name__ == "__main__":
    unittest.main()
