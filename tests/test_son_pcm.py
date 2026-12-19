"""son_pcm : remplaçant d'audioop (retiré en Python 3.13) pour le pont, 2026-12-19."""
import array
import os
import random
import sys
import unittest

sys.path[:0] = [os.path.join(os.path.dirname(__file__), "..", "bridge")]
import son_pcm  # noqa: E402

try:
    import audioop  # noqa: E402
except ImportError:
    audioop = None


def pcm(valeurs):
    a = array.array("h", valeurs)
    if sys.byteorder == "big":
        a.byteswap()
    return a.tobytes()


class SansAudioop(unittest.TestCase):
    def setUp(self):
        self.avant, son_pcm._audioop = son_pcm._audioop, None

    def tearDown(self):
        son_pcm._audioop = self.avant

    def test_valeurs_connues(self):
        self.assertEqual(son_pcm.rms(b""), 0)
        self.assertEqual(son_pcm.rms(pcm([3, -4, 3, -4])), 3)          # racine de 12,5
        self.assertEqual(son_pcm.rms(pcm([1000] * 10) + b"\x01"), 1000)  # octet impair ignoré
        self.assertEqual(son_pcm.tomono(pcm([100, 300, -101, 0])), pcm([200, -51]))  # plancher, comme audioop
        self.assertEqual(son_pcm.tomono(pcm([32767, 32767]), 2, 1, 1), pcm([32767]))  # écrêté
        self.assertEqual(son_pcm.tomono(pcm([1, 2, 3]), 2, 1, 0), pcm([1]))           # trame incomplète ignorée

    @unittest.skipIf(audioop is None, "audioop absent (Python 3.13 et plus) : comparaison faite sur le Pi")
    def test_memes_resultats_qu_audioop(self):
        alea = random.Random(7)
        for _ in range(50):
            donnees = pcm([alea.randint(-32768, 32767) for _ in range(2 * alea.randint(0, 400))])
            g, d = alea.choice([(0.5, 0.5), (1, 0), (0, 1), (1.3, 0.9)])
            self.assertEqual(son_pcm.rms(donnees, 2), audioop.rms(donnees, 2))
            self.assertEqual(son_pcm.tomono(donnees, 2, g, d), audioop.tomono(donnees, 2, g, d))


if __name__ == "__main__":
    unittest.main()
