"""Voix neurale hors puce Apple (2026-12-13) : moteur PyTorch, voix importées du Mac, phrases préparées en cache.
Le moteur est simulé : aucun modèle, aucun son."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE = os.path.dirname(ICI)
sys.path[:0] = [os.path.join(RACINE, "bridge"), os.path.join(RACINE, "lib"), os.path.join(RACINE, "config")]
import voix_neurale as v  # noqa: E402


class Torch(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.source = tempfile.mkdtemp()
        for n in ("victor.wav", "julia.wav", "inconnu.wav"):
            with open(os.path.join(self.source, n), "wb") as f:
                f.write(b"RIFF" + b"\0" * 40)
        with open(os.path.join(self.source, v.PERSONNAGES), "w", encoding="utf-8") as f:
            json.dump({"julia": {"nom": "Julia", "description": "Voix claire de jeune femme.",
                                 "texte": "Bonjour, je m'appelle julia. " + v.REFERENCE}}, f)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)
        shutil.rmtree(self.source, ignore_errors=True)

    def test_import_des_references(self):
        self.assertEqual(v.importer_references(self.source, self.d), ["julia", "victor"])   # « inconnu » écarté
        self.assertEqual(v.references(self.d), ["julia", "victor"])
        self.assertIn("julia", v.catalogue(self.d))

    def test_etat_torch(self):
        with mock.patch.object(v, "moteur", return_value="torch"):
            self.assertEqual(v.etat(self.d)["raison"], "pas installée")
            os.makedirs(os.path.dirname(v._python(self.d)))
            open(v._python(self.d), "w").close()
            snap = os.path.join(self.d, "hf", "hub", "models--Qwen--Qwen3-TTS-12Hz-0.6B-Base", "snapshots", "r1")
            os.makedirs(snap)
            open(os.path.join(snap, "config.json"), "w").close()
            self.assertIn("voix de référence absentes", v.etat(self.d)["raison"])
            v.importer_references(self.source, self.d)
            self.assertEqual(v.etat(self.d)["raison"], "vitesse pas encore mesurée")
            with open(os.path.join(self.d, "mesure.json"), "w") as f:
                json.dump({"rtf": 4.66}, f)
            e = v.etat(self.d)
            self.assertTrue(e["pret"], e)
            self.assertEqual(v.noms(self.d), ["Neurale Julia", "Neurale Victor"])   # seulement celles qu'on a
            self.assertEqual(v._chemin_modele(self.d, v.MODELE_BASE_TORCH), snap)
            with open(os.path.join(self.d, "mesure.json"), "w") as f:
                json.dump({"rtf": 9.5}, f)
            self.assertEqual(v.etat(self.d)["raison"], "trop lente sur cette machine")

    def test_phrases_preparees(self):
        import numpy as np
        s = v.Service(self.d)
        generees = []

        def generer(texte, voix):
            generees.append(texte)
            return np.zeros(2400, dtype=np.float32)
        s._generer = generer
        with mock.patch.object(v.Service, "_ecrire", side_effect=lambda chemin, a, taux=v.TAUX: open(chemin, "wb").write(
                b"RIFF")):
            r = s.traiter({"preparer": ["Je lance les tests.", "Je  lance   les tests.", "Voilà !"], "voix": "victor"})
            self.assertEqual((r["faites"], r["deja"]), (2, 1))          # espaces près : la même phrase
            self.assertEqual(s.traiter({"preparer": ["x"], "voix": "inconnue"}), {"erreur": "demande refusée"})
            self.assertTrue(os.path.exists(v._chemin_cache(self.d, "victor", "Je lance les tests.")))
        self.assertEqual(generees, ["Je lance les tests.", "Voilà !"])

    def test_sans_forge_hors_du_mac(self):
        with mock.patch.object(v, "moteur", return_value="torch"):
            with self.assertRaises(ValueError):
                v.Service(self.d).forger("victor")


if __name__ == "__main__":
    unittest.main()
