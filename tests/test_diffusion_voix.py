"""Le pont note jusqu'a quand une voix du Mac se fait entendre sur le Pi (2026-12-01) : les logiciels du Mac qui
parlent eux-memes attendent la fin au lieu de parler par-dessus."""
import json
import os
import sys
import tempfile
import time
import unittest

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ICI, "..", "bridge"))

import nearfield_bridge as pont  # noqa: E402


class Diffusion(unittest.TestCase):
    def test_prolonge(self):
        chemin = os.path.join(tempfile.mkdtemp(), "diffusion.json")
        avant = time.time()
        pont.noter_diffusion(2.0, chemin)
        with open(chemin) as f:
            un = json.load(f)["jusqu_a"]
        self.assertGreaterEqual(un, avant + 2.0)
        pont.noter_diffusion(3.0, chemin)      # phrase suivante : a la suite de la premiere
        with open(chemin) as f:
            deux = json.load(f)["jusqu_a"]
        self.assertAlmostEqual(deux, un + 3.0, places=3)

    def test_chemin_impossible(self):
        pont.noter_diffusion(1.0, "/nexiste/pas/diffusion.json")   # jamais d'erreur pour la voix


if __name__ == "__main__":
    unittest.main()
