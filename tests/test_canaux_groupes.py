#!/usr/bin/env python3
"""Canaux fixes lus par groupes voisins (2026-12-02).

Constat : les stations probables NFM allaient de 36 a 770 MHz ; check_channels_relative
les lisait d'un seul passage rtl_power (~370 sauts d'une seconde) pour un delai de 20 s.
Depassement pris pour une cle figee : reinitialisation USB, alarme "veille plantee".

Ici : un passage par groupe de canaux voisins, chacun court. Fonctions extraites du
source et jouees avec un faux rtl_power (pas de dongle). Lancer :
python3 tests/test_canaux_groupes.py
"""
import ast
import os
import subprocess
import types
import unittest

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(RACINE, "watchers", "radio_watch.py")
NOMS = ("_groupes_canaux", "check_channels_relative", "_percentile")
CONST = ("GROUPE_CANAUX_ECART_HZ", "GROUPE_CANAUX_MARGE_HZ")


def _charger(espace):
    with open(SRC, encoding="utf-8") as f:
        source = f.read()
    for noeud in ast.parse(source).body:
        if isinstance(noeud, ast.Assign) and any(getattr(t, "id", None) in CONST for t in noeud.targets):
            exec(compile(ast.get_source_segment(source, noeud), SRC, "exec"), espace)
    for noeud in ast.parse(source).body:
        if isinstance(noeud, ast.FunctionDef) and noeud.name in NOMS:
            exec(compile(ast.get_source_segment(source, noeud), SRC, "exec"), espace)
    return espace


class Canaux(unittest.TestCase):
    def setUp(self):
        self.passages = []
        self.niveaux = {}   # freq -> dB (le reste : bruit a -40 dB)

        def executer(cmd, timeout, **kw):
            low, high, pas = (int(x) for x in cmd[cmd.index("-f") + 1].split(":"))
            self.passages.append((low, high))
            self.assertLessEqual(high - low, 3_000_000, "un passage doit rester court (un ou deux sauts)")
            with open(cmd[-1], "w") as f:
                f.write(f"{low},{high},{pas}\n")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        def lire(path):
            with open(path) as f:
                low, high, pas = (int(x) for x in f.read().split(","))
            bins = [(fr, self.niveaux.get(fr, -40.0)) for fr in range(low, high + 1, pas)]
            return [b[1] for b in bins], bins

        import tempfile
        self.f = _charger({
            "os": os, "tempfile": tempfile, "NOISE_MARGIN_DB": 6.0, "SQUELCH_CHECK_INTEGRATION_SEC": 1,
            "_rtl_power_failure_count": 0, "_rtl_power_echec": lambda r: None,
            "lecture_flux": types.SimpleNamespace(executer=executer), "_read_csv_bins": lire,
        })

    def test_groupes(self):
        g = self.f["_groupes_canaux"]([467_237_500, 36_000_000, 467_400_000, 769_900_000, 446_006_250])
        self.assertEqual(g, [[36_000_000], [446_006_250], [467_237_500, 467_400_000], [769_900_000]])

    def test_stations_eparpillees(self):
        chans = [36_000_000, 145_287_500, 467_237_500, 467_400_000, 769_900_000]
        self.niveaux[467_237_500] = -10.0
        res = self.f["check_channels_relative"](chans, span_hz=12_500, margin_db=6.0)
        self.assertEqual(len(self.passages), 4, "un passage par groupe, plus un seul de 36 a 770 MHz")
        self.assertEqual([c[0] for c in res], [467_237_500])

    def test_un_seul_groupe_comme_avant(self):
        chans = [446_006_250, 446_018_750, 446_031_250]
        self.niveaux[446_018_750] = -20.0
        res = self.f["check_channels_relative"](chans, span_hz=12_500, margin_db=6.0)
        self.assertEqual(self.passages, [(446_006_250 - 12_500, 446_031_250 + 12_500)])
        self.assertEqual([c[0] for c in res], [446_018_750])


if __name__ == "__main__":
    unittest.main()
