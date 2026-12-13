"""Voix Gemini en flux : quand le quota tombe au milieu d'un long texte, la suite est dite par la voix de secours
(2026-12-13 : la fin d'une réponse du chef de Prismaforge n'était jamais dite). Tout est faux : aucun son."""
import os
import sys
import tempfile
import unittest

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE = os.path.dirname(ICI)
sys.path[:0] = [os.path.join(RACINE, "lib"), os.path.join(RACINE, "config")]
import speak  # noqa: E402


class FluxReste(unittest.TestCase):
    def setUp(self):
        import gemini_tts
        self.d = tempfile.mkdtemp()
        self.joues, self.annonces, self.appels = [], [], [0]
        self.origine = (gemini_tts.fichier, speak.play_sound_effect, speak._annoncer)

        def fichier(texte, voix, debit=None):
            self.appels[0] += 1
            if self.appels[0] > self.premiers_ok:
                return None                      # quota épuisé
            chemin = os.path.join(self.d, "m%d.wav" % self.appels[0])
            with open(chemin, "w") as f:
                f.write(texte)
            return chemin

        def jouer(son, **kw):
            with open(son) as f:
                self.joues.append(f.read())
        gemini_tts.fichier = fichier
        speak.play_sound_effect = jouer
        speak._annoncer = lambda *a, **kw: self.annonces.append((a, kw))

    def tearDown(self):
        import gemini_tts
        gemini_tts.fichier, speak.play_sound_effect, speak._annoncer = self.origine

    def texte(self):
        return " ".join("Phrase numéro %d de la réponse du chef, assez longue pour faire un morceau à elle seule." % i
                        for i in range(12))

    def test_reste_quand_le_quota_tombe(self):
        self.premiers_ok = 1
        f = speak.FluxGemini(self.texte(), {"voix": "gemini:Algenib"})
        self.assertGreater(len(f.morceaux), 2)
        self.assertTrue(f.premier())
        self.assertEqual(f.jouer("logiciels"), 1)
        self.assertEqual(self.joues, [f.morceaux[0]])
        self.assertEqual(f.reste(), " ".join(f.morceaux[1:]))
        self.assertIn("Phrase numéro 11", f.reste())

    def test_rien_ne_reste_quand_tout_est_dit(self):
        self.premiers_ok = 1000
        f = speak.FluxGemini(self.texte(), {"voix": "gemini:Algenib"})
        f.premier()
        self.assertEqual(f.jouer("logiciels"), len(f.morceaux))
        self.assertEqual(f.reste(), "")

    def test_annonce_dit_la_suite_en_secours(self):
        """Le chemin d'_annoncer (voix Gemini réglée pour une source) : la suite part à la voix de secours."""
        import voix_sources
        self.premiers_ok = 1
        origine_annoncer = self.origine[2]
        dites = []
        speak._annoncer = lambda *a, **kw: dites.append(a[1]) if a[1] != texte else origine_annoncer(*a, **kw)
        texte = self.texte()
        choix = {"moteur": "gemini", "voix": "gemini:Algenib"}
        secours_origine = voix_sources.secours
        voix_sources.secours = lambda source: {"moteur": "espeak", "voix": "secours-essai"}
        try:
            origine_annoncer(None, texte, label="essai", source="logiciels", choix=choix)
        finally:
            voix_sources.secours = secours_origine
        self.assertEqual(len(dites), 1)
        self.assertTrue(dites[0].startswith("Phrase numéro") and "Phrase numéro 11" in dites[0])
        self.assertNotIn(self.joues[0], dites[0])


if __name__ == "__main__":
    unittest.main()
