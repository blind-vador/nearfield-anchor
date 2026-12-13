"""La boucle « voix en calcul » (piper_out.Attente) ne survit jamais au processus qui l'a lancée (2026-12-13 : un
logiciel fini pendant une synthèse laissait son ffmpeg orphelin, qui jouait jusqu'à l'extinction du Pi). Un faux
ffmpeg muet (sleep) prend sa place : aucun son pendant l'essai."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE = os.path.dirname(ICI)
# La boucle démarre après son délai, une fois les sons chargés (le premier import peut prendre plus d'une seconde).
DEMARRER = ("a = piper_out.Attente(delai=0.1)\nfin = time.time() + 10\n"
            "while a._proc is None and time.time() < fin:\n    time.sleep(0.05)\n")


@unittest.skipUnless(sys.platform.startswith("linux"), "PR_SET_PDEATHSIG : Linux")
class AttenteOrpheline(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.d, "bin"))
        faux = os.path.join(self.d, "bin", "ffmpeg")
        with open(faux, "w") as f:
            f.write("#!/bin/sh\nexec sleep 600\n")
        os.chmod(faux, 0o755)
        self.env = dict(os.environ, PATH=os.path.join(self.d, "bin") + os.pathsep + os.environ.get("PATH", ""))

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def lancer(self, code):
        prog = ("import os, sys, time\nsys.path[:0] = [%r, %r]\nimport piper_out\n" % (
            os.path.join(RACINE, "lib"), os.path.join(RACINE, "config"))) + code
        return subprocess.run([sys.executable, "-c", prog], env=self.env, capture_output=True, text=True, timeout=30)

    @staticmethod
    def vivant(pid):
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        try:
            with open("/proc/%d/stat" % pid) as f:      # un zombi n'est plus là
                return f.read().split(")")[-1].split()[0] != "Z"
        except OSError:                                  # parti entre-temps
            return False

    def test_meurt_avec_son_processus(self):
        r = self.lancer(DEMARRER + "print(a._proc.pid, flush=True)\nos._exit(0)\n")
        pid = int(r.stdout.split()[0])
        fin = time.time() + 5
        while time.time() < fin and self.vivant(pid):
            time.sleep(0.1)
        vivant = self.vivant(pid)
        if vivant:
            os.kill(pid, 9)
        self.assertFalse(vivant, "la boucle a survécu à son processus")

    def test_stop_l_arrete(self):
        r = self.lancer(DEMARRER + "p = a._proc.pid\na.stop()\ntime.sleep(0.3)\n"
                        "try:\n    os.kill(p, 0)\n    print('vivant')\nexcept OSError:\n    print('arrete')\n")
        self.assertEqual(r.stdout.strip(), "arrete", r.stderr)

    def test_duree_bornee(self):
        import inspect
        sys.path[:0] = [os.path.join(RACINE, "lib"), os.path.join(RACINE, "config")]
        import piper_out
        self.assertLessEqual(piper_out.ATTENTE_MAX_SEC, 300)
        self.assertIn('"-t", str(ATTENTE_MAX_SEC)', inspect.getsource(piper_out.Attente._run))


if __name__ == "__main__":
    unittest.main()
