"""Moteur Linux du pont Windows (bridge/plateforme_windows.py, distribution WSL « nearfield », 2026-12-04).

Sans WSL : on verifie la traduction des chemins dans les deux sens (disque local, partage UNC du NAS,
lecteur reseau, fichiers de la distribution), la lecture de la reponse MOTEUR:, et que l'hote du Pi
est resolu cote Windows avant l'appel. Windows seulement (le module charge user32).
"""
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RACINE, "bridge"))


@unittest.skipUnless(sys.platform == "win32", "Windows seulement")
class Chemins(unittest.TestCase):
    def setUp(self):
        import plateforme_windows as pw
        self.pw = pw
        pw._montages.clear()
        self.appels = []

        def faux_wsl(args, entree=None, delai=120, root=False):
            self.appels.append((list(args), root))
            return subprocess.CompletedProcess(args, 0, "", "")
        self.patch = mock.patch.object(pw, "_wsl", side_effect=faux_wsl)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_disque_local(self):
        self.assertEqual(self.pw.chemin_moteur(r"C:\Users\x\AppData\Local\Temp\a b"),
                         "/mnt/c/Users/x/AppData/Local/Temp/a b")
        self.assertEqual(self.pw.chemin_windows("/mnt/c/Users/x/f.wav"), r"C:\Users\x\f.wav")

    def test_partage_unc_monte_une_fois(self):
        d = r"\\DeepSpace9.local\server\server\nearfield-anchor-bridge\travaux\t1"
        self.assertEqual(self.pw.chemin_moteur(d),
                         "/mnt/nearfield/deepspace9.local/server/server/nearfield-anchor-bridge/travaux/t1")
        montage = [a for a, root in self.appels if root]
        self.assertEqual(len(montage), 1)
        self.assertIn("\\\\DeepSpace9.local\\server", montage[0])
        self.pw.chemin_moteur(d)  # deja monte : seulement verifie, sans root
        self.assertEqual(len([1 for _a, root in self.appels if root]), 1)
        self.assertEqual(self.pw.chemin_windows("/mnt/nearfield/deepspace9.local/server/x/y.json"),
                         r"\\deepspace9.local\server\x\y.json")

    def test_lecteur_reseau(self):
        with mock.patch.object(self.pw, "_connexion_reseau", return_value=r"\\nas\server"):
            self.assertEqual(self.pw.chemin_moteur(r"S:\server\pont"), "/mnt/nearfield/nas/server/server/pont")

    def test_fichiers_de_la_distribution(self):
        self.assertEqual(self.pw.chemin_moteur(r"\\wsl.localhost\nearfield\tmp\x"), "/tmp/x")
        self.assertEqual(self.pw.chemin_windows("/tmp/tetra_1/voix.wav"), r"\\wsl.localhost\nearfield\tmp\tetra_1\voix.wav")

    def test_reponse_et_hote_resolu(self):
        sortie = "journal du decodeur\nMOTEUR:" + json.dumps({"ok": True, "voix_wav": "/mnt/c/T/v.wav", "_tmp": "/mnt/c/T"})
        self.patch.stop()
        vu = {}

        def faux(args, entree=None, delai=120, root=False):
            vu["entree"] = json.loads(entree) if entree else None
            return subprocess.CompletedProcess(args, 0, sortie, "")
        with mock.patch.object(self.pw, "_wsl", side_effect=faux), \
                mock.patch.object(self.pw.socket, "gethostbyname", return_value="192.168.1.17"):
            res = self.pw.appel_moteur("tetra_neo", "decoder", ("deepspace9.local", 1234, 420e6), {"ppm": 0})
        self.patch.start()
        self.assertEqual(vu["entree"]["args"][0], "192.168.1.17")
        self.assertEqual(res, {"ok": True, "voix_wav": r"C:\T\v.wav", "_tmp": r"C:\T"})

    def test_sans_reponse(self):
        self.patch.stop()
        with mock.patch.object(self.pw, "_wsl",
                               return_value=subprocess.CompletedProcess([], 1, "", "Traceback: boom")):
            etat, sorties, message = self.pw.travail_moteur({"type": "whisper"}, r"C:\T\job")
        self.patch.start()
        self.assertEqual((etat, sorties), ("echec", []))
        self.assertIn("boom", message)


if __name__ == "__main__":
    unittest.main()
