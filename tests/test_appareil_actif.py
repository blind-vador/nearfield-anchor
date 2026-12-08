"""La validation part a l'appareil d'interface ou l'humain a agi en dernier (2026-12-08).

Deux coquilles connectees portent chacune une cle humaine (un Mac, un PC) : la demande va a celle
d'ou vient la derniere action (une requete qui n'est pas une lecture automatique de la page), pas a
la premiere de la liste. Sans action notee : l'ordre d'avant (une coquille avant un pont nearfield).
Saute si nearfield_pont manque.
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

TMP = tempfile.mkdtemp(prefix="essai_actif_")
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


class FausseSession:
    def __init__(self, v2, cid):
        self.v2, self.cid, self.recus = v2, cid, []

    def envoyer(self, msg):
        self.recus.append(msg)
        # L'humain repond tout de suite (refus : la verification de signature n'est pas l'objet ici).
        self.v2._validation_recue(self.cid, {}, {"reponse_a": msg["id"], "erreur": "refuse par l'humain"})


@unittest.skipUnless(DISPONIBLE, "module nearfield_pont absent")
class AppareilActif(unittest.TestCase):
    def setUp(self):
        import compagnon
        import pont_v2
        import extensions
        self.v2, self.ext = pont_v2, extensions
        self.mac, self.pc = FausseSession(pont_v2, "coquille-mac"), FausseSession(pont_v2, "coquille-pc")
        humains = {"h-mac": {"identite": {}, "machine": "coquille-mac", "nom": "Mac (Prismaforge)"},
                   "h-pc": {"identite": {}, "machine": "coquille-pc", "nom": "PC (Prismaforge)"},
                   "h-pont": {"identite": {}, "machine": "pont-mac", "nom": "Mac"}}
        fiches = {"coquille-mac": {"role": "interface"}, "coquille-pc": {"role": "interface"}, "pont-mac": {}}
        for p in (mock.patch.object(pont_v2, "humains", return_value=humains),
                  mock.patch.object(compagnon, "trusted", return_value=fiches),
                  mock.patch.dict(pont_v2._sessions, {"coquille-mac": self.mac, "coquille-pc": self.pc,
                                                      "pont-mac": FausseSession(pont_v2, "pont-mac")}),
                  mock.patch.object(pont_v2, "_appareil_actif", [None])):
            p.start()
            self.addCleanup(p.stop)

    def demander(self):
        with self.assertRaises(Exception):
            self.v2._demander("ticket", {"titre": "essai"}, 2)

    def test_derniere_action_choisit_l_appareil(self):
        self.v2.noter_appareil_actif("coquille-pc")
        self.demander()
        self.assertEqual((len(self.pc.recus), len(self.mac.recus)), (1, 0))
        self.v2.noter_appareil_actif("coquille-mac")
        self.demander()
        self.assertEqual((len(self.pc.recus), len(self.mac.recus)), (1, 1))

    def test_appareil_actif_deconnecte_ou_sans_cle(self):
        self.v2.noter_appareil_actif("tablette-inconnue")
        self.demander()
        self.assertEqual(len(self.mac.recus) + len(self.pc.recus), 1, "une coquille quand meme, pas le pont")

    def test_lectures_automatiques_ne_comptent_pas(self):
        envoyes = []
        front = mock.Mock(envoyer=envoyes.append)
        with mock.patch.object(self.ext, "_front", [front]):
            self.ext.recevoir_requete_interface("coquille-pc", {"nom": "PC"},
                                                {"id": "r1", "methode": "POST", "chemin": "/api/chef", "corps": "{}"})
            self.ext.recevoir_requete_interface("coquille-mac", {"nom": "Mac"},
                                                {"id": "r2", "methode": "GET", "chemin": "/api/avis"})
            self.assertEqual(self.v2.appareil_actif(), "coquille-pc", "la page du Mac qui se relit ne vole rien")
            self.ext.recevoir_requete_interface("coquille-mac", {"nom": "Mac"},
                                                {"id": "r3", "methode": "GET", "chemin": "/"})
            self.assertEqual(self.v2.appareil_actif(), "coquille-mac", "ouvrir l'IDE, c'est etre devant")
        self.assertEqual(len(envoyes), 3)


if __name__ == "__main__":
    unittest.main()
