"""Pont des machines compagnes : le partage du NAS remonté sous un autre nom (/Volumes/server-2) est retrouvé, et un
« mount volume » qui ne rend pas la main ne fait plus tomber le pont (2026-12-13 : le pont du Mac plantait toutes
les 2 minutes et ne prenait plus ses travaux)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE = os.path.dirname(ICI)
sys.path[:0] = [os.path.join(RACINE, "bridge"), os.path.join(RACINE, "lib"), os.path.join(RACINE, "config")]
import nearfield_bridge as nb  # noqa: E402

CARTE = {"partage": "/Volumes/server/server/nearfield-anchor-bridge", "montage": "smb://vador@deepspace9.local/server"}


class PartageRemonte(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.point = os.path.join(self.d, "server-2")
        os.makedirs(os.path.join(self.point, "server"))

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_source(self):
        self.assertEqual(nb._source_du_montage("smb://vador@deepspace9.local/server"), "deepspace9.local/server")
        self.assertIsNone(nb._source_du_montage("afp://x/y"))

    def test_retrouve_sous_un_autre_nom(self):
        m = [("deepspace9.local/autre", "/Volumes/autre"), ("deepspace9.local/server", self.point)]
        self.assertEqual(nb._partage_remonte_ailleurs(CARTE, m),
                         os.path.join(self.point, "server", "nearfield-anchor-bridge"))
        self.assertIsNone(nb._partage_remonte_ailleurs(CARTE, [("autrehote/server", self.point)]))
        self.assertIsNone(nb._partage_remonte_ailleurs({"partage": "/mnt/x/y"}, m))

    def test_montage_bloque_ne_fait_pas_tomber_le_pont(self):
        carte = dict(CARTE, partage=os.path.join(self.d, "absent", "server", "nearfield-anchor-bridge"))
        with mock.patch.object(nb, "SHARE_GUESSES", []), mock.patch.object(nb.sys, "platform", "darwin"), \
                mock.patch.object(nb, "_montages_smb", return_value=[]), \
                mock.patch.object(nb.subprocess, "run", side_effect=subprocess.TimeoutExpired("osascript", 60)):
            self.assertIsNone(nb.find_share(carte))

    def test_find_share_prend_le_montage_reel(self):
        with mock.patch.object(nb, "SHARE_GUESSES", []), \
                mock.patch.object(nb, "_montages_smb", return_value=[("deepspace9.local/server", self.point)]):
            chemin = nb.find_share(CARTE)
        self.assertEqual(chemin, os.path.join(self.point, "server", "nearfield-anchor-bridge"))
        self.assertTrue(os.path.isdir(chemin))


if __name__ == "__main__":
    unittest.main()
