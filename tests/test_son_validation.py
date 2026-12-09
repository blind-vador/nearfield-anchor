"""Le Pi sonne quand une validation est SIGNEE, pas quand la fenetre de validation s'ouvre (2026-12-09 : le son
jouait des l'ouverture, avant Windows Hello) : lib/extensions.py, _valider."""
import os
import sys
import tempfile
import unittest

TMP = tempfile.mkdtemp(prefix="essai_son_validation_")
os.environ["NFA_HOME"] = os.path.join(TMP, "autopilot")
os.environ["NFA_USER_HOME"] = TMP
RACINE_DEPOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for d in ("bridge", "lib", "watchers", "tools", "config"):
    sys.path.insert(0, os.path.join(RACINE_DEPOT, d))

try:
    import nearfield_pont  # noqa: F401
    DISPONIBLE = True
except ImportError:
    DISPONIBLE = False


@unittest.skipUnless(DISPONIBLE, "module nearfield_pont absent")
class SonDeValidation(unittest.TestCase):
    def setUp(self):
        import extensions
        import pont_v2
        self.ext, self.v2 = extensions, pont_v2
        self.suite = []
        self.anciens = (extensions._annoncer, extensions.ANNONCES, pont_v2.demander_validation,
                        extensions.np_.verifier_validation, extensions.validation_cle, pont_v2.parc)
        extensions.ANNONCES = True
        extensions._annoncer = lambda texte, son="journal_entree": self.suite.append(("son", son))
        pont_v2.demander_validation = lambda sujet, charge: self.suite.append(("fenetre", sujet)) or {"v": 1}
        extensions.validation_cle = lambda v: None
        pont_v2.parc = lambda: "parc"
        self.verdict = "accepte"
        extensions.np_.verifier_validation = lambda *a: self.verdict

    def tearDown(self):
        (self.ext._annoncer, self.ext.ANNONCES, self.v2.demander_validation, self.ext.np_.verifier_validation,
         self.ext.validation_cle, self.v2.parc) = self.anciens

    def test_son_apres_la_signature(self):
        self.ext._valider("travail", {"id": "x"}, "autoriser")
        self.assertEqual(self.suite, [("son", None), ("fenetre", "travail"), ("son", "validation_signee")])

    def test_pas_de_son_si_refusee(self):
        self.verdict = "refuse"
        self.ext._valider("travail", {"id": "x"}, "autoriser")
        self.assertEqual(self.suite, [("son", None), ("fenetre", "travail")])

    def test_pas_de_son_en_double_quand_un_autre_suit(self):
        self.ext._valider("ticket", {"id": "x"}, "ticket", son_signe=None)
        self.assertEqual(self.suite, [("son", None), ("fenetre", "ticket")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
