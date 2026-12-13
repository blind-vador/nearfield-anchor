#!/usr/bin/env python3
"""Montage du NAS sur le Mac (mac/monter-nas.sh, 2026-12-13 : partage remonte
sous /Volumes/server-2, « mount volume » bloque six heures, agent fige).
mount, umount, osascript et nc simules : rien n'est monte pour de vrai.
Lancer : python3 tests/test_monter_nas.py
"""
import os
import shutil
import stat
import subprocess
import tempfile
import time
import unittest

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(RACINE, "mac", "monter-nas.sh")

# Faux mount : lit les montages dans $ETAT (une ligne « partage point »).
FAUX_MOUNT = """#!/bin/bash
echo "/dev/disk3s1 on / (apfs, local, journaled)"
while read -r p point; do
  [ -n "$p" ] && echo "//vador@Deepspace9.local/$p on $point (smbfs, nodev, nosuid, mounted by moi)"
done < "$ETAT"
"""
FAUX_UMOUNT = """#!/bin/bash
grep -v " $1\\$" "$ETAT" > "$ETAT.n"; mv "$ETAT.n" "$ETAT"; rmdir "$1" 2>/dev/null; exit 0
"""
# Faux osascript : monte sous /Volumes/<partage>, ou <partage>-1 si le nom est pris ;
# BLOQUE=oui : ne rend jamais la main.
FAUX_OSASCRIPT = """#!/bin/bash
echo "$*" >> "$ETAT.appels"
[ "$BLOQUE" = oui ] && sleep 30
p="${2##*/}"; p="${p%\\"}"
point="$NF_VOLUMES/$p"; [ -e "$point" ] && point="$point-1"
mkdir -p "$point"; echo "$p $point" >> "$ETAT"
"""


class MonterNas(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.vol = os.path.join(self.dir, "Volumes")
        os.makedirs(self.vol)
        self.etat = os.path.join(self.dir, "montages")
        open(self.etat, "w").close()
        self.env = dict(os.environ, ETAT=self.etat, NF_VOLUMES=self.vol, NF_DELAI_MONTAGE="2", NF_NC="/usr/bin/true")
        for nom, corps in (("mount", FAUX_MOUNT), ("umount", FAUX_UMOUNT), ("osascript", FAUX_OSASCRIPT)):
            chemin = os.path.join(self.dir, nom)
            with open(chemin, "w") as f:
                f.write(corps)
            os.chmod(chemin, stat.S_IRWXU)
            self.env["NF_" + nom.upper()] = chemin

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def lancer(self, **env):
        t = time.time()
        r = subprocess.run(["bash", SCRIPT, "deepspace9.local", "vador", "server", "stockage"],
                           capture_output=True, text=True, env=dict(self.env, **env), timeout=30)
        return r.stdout, time.time() - t

    def montages(self):
        with open(self.etat) as f:
            return dict(l.split(" ", 1) for l in f.read().split("\n") if l)

    def monter(self, partage, point):
        os.makedirs(point, exist_ok=True)
        with open(self.etat, "a") as f:
            f.write(f"{partage} {point}\n")

    def test_monte_les_deux_partages(self):
        sortie, _ = self.lancer()
        self.assertEqual(self.montages(), {"server": self.vol + "/server", "stockage": self.vol + "/stockage"})
        self.assertIn("server monte sous", sortie)

    def test_deja_bien_monte_rien_a_faire(self):
        self.monter("server", self.vol + "/server")
        self.monter("stockage", self.vol + "/stockage")
        sortie, _ = self.lancer()
        self.assertEqual(sortie, "")
        self.assertFalse(os.path.exists(self.etat + ".appels"))

    def test_remonte_sous_un_autre_nom_ramene_a_sa_place(self):
        self.monter("server", self.vol + "/server-2")   # le cas du 2026-12-13
        sortie, _ = self.lancer()
        self.assertIn("au lieu de", sortie)
        self.assertEqual(self.montages()["server"], self.vol + "/server")

    def test_dossier_fantome_signale_sans_demonter(self):
        os.makedirs(self.vol + "/server")               # reste d'un montage avorte
        self.monter("server", self.vol + "/server-2")
        sortie, _ = self.lancer()
        self.assertIn('sudo rmdir "%s/server"' % self.vol, sortie)
        self.assertEqual(self.montages()["server"], self.vol + "/server-2")   # garde ce qui marche

    def test_mount_volume_bloque_abandonne(self):
        sortie, duree = self.lancer(BLOQUE="oui")
        self.assertLess(duree, 15)                        # 2 s par partage, pas six heures
        self.assertIn("sans reponse en 2 s", sortie)

    def test_nas_injoignable(self):
        sortie, _ = self.lancer(NF_NC="/usr/bin/false", NF_ATTENTE_NAS="1")
        self.assertIn("injoignable", sortie)
        self.assertEqual(self.montages(), {})


if __name__ == "__main__":
    unittest.main()
