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

    def test_borne(self):
        """Des phrases preparees d'avance pour le cache ne s'additionnent pas sans fin (une heure d'avance le 01/12)."""
        chemin = os.path.join(tempfile.mkdtemp(), "diffusion.json")
        for _ in range(200):
            pont.noter_diffusion(5.0, chemin)
        with open(chemin) as f:
            fin = json.load(f)["jusqu_a"]
        self.assertLessEqual(fin, time.time() + pont.DIFFUSION_LATENCE_S + 5.0 + pont.DIFFUSION_RETARD_MAX_S + 1)

    def test_service_de_voix_unique(self):
        """Un service occupe (verrou de vie tenu) n'est pas double par un second."""
        import fcntl
        import voix_neurale
        d = tempfile.mkdtemp()
        self.assertFalse(voix_neurale.service_vivant(d))
        with open(os.path.join(d, "service.vivant"), "w") as v:
            fcntl.flock(v, fcntl.LOCK_EX | fcntl.LOCK_NB)
            import subprocess
            code = ("import sys; sys.path.insert(0, %r); import voix_neurale; "
                    "print(voix_neurale.service_vivant(%r))" % (os.path.join(ICI, "..", "bridge"), d))
            sortie = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout.strip()
            self.assertEqual(sortie, "True")

    def test_chemin_impossible(self):
        pont.noter_diffusion(1.0, "/nexiste/pas/diffusion.json")   # jamais d'erreur pour la voix


if __name__ == "__main__":
    unittest.main()
