"""Personnages de voix neurale (2026-12-01) : decrits et nommes dans la commande voix du Pi, essayes sur la machine
(le son de l'essai devient la voix gardee), puis ajoutes a ses voix annoncees."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(ICI, "..", d) for d in ("lib", "console", "watchers", "bridge", "config", "tools")]
import phrases  # noqa: E402
phrases.BASE_DIR = os.path.join(ICI, "..", "phrases")
import pont_v2_traduction as trad  # noqa: E402
import voix_neurale as vn  # noqa: E402

DOWN, UP, ENTER, ESC = "\x1b[B", "\x1b[A", "\r", "\x1b"


class Catalogue(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_noms(self):
        self.assertEqual(vn.nom_valide("  Margot   la  Rieuse "), "Margot la Rieuse")
        self.assertIsNone(vn.nom_valide("rm -rf /"))
        self.assertIsNone(vn.nom_valide("x" * 41))
        self.assertEqual(vn.ident_de_nom("Hélène d'Arc"), "helene-d-arc")

    def test_personnages_rejoignent_le_catalogue(self):
        with open(os.path.join(self.d, vn.PERSONNAGES), "w") as f:
            json.dump({"margot": {"nom": "Margot", "description": "Voix de femme douce.", "texte": "Bonjour."},
                       "camille": {"nom": "Faux", "description": "ne remplace pas une voix livrée"},
                       "vide": {"nom": ""}}, f)
        c = vn.catalogue(self.d)
        self.assertEqual(c["margot"][0], "Margot")
        self.assertEqual(c["camille"][0], "Camille")
        self.assertNotIn("vide", c)
        with mock.patch.object(vn, "etat", return_value={"pret": True}):
            self.assertIn("Neurale Margot", vn.noms(self.d))
        self.assertEqual(vn.identifiant("Neurale Margot", self.d), "margot")

    def test_demandes_refusees(self):
        s = vn.Service(self.d)
        self.assertIn("erreur", s.traiter({"personnage": {"action": "essai", "nom": "M@rgot", "description": "x" * 20}}))
        self.assertIn("erreur", s.traiter({"personnage": {"action": "essai", "nom": "Margot", "description": "court"}}))
        self.assertIn("erreur", s.traiter({"personnage": {"action": "executer", "nom": "Margot",
                                                          "description": "x" * 20}}))
        self.assertIn("erreur", s.traiter({"personnage": {"action": "enregistrer", "nom": "Camille",
                                                          "description": "x" * 20}}))
        self.assertIn("erreur", s.traiter({"personnage": {"action": "retirer", "nom": "Inconnu"}}))

    def test_enregistrer_garde_le_son_de_l_essai(self):
        s = vn.Service(self.d)
        os.makedirs(os.path.join(self.d, "essais"))
        cle = "0123456789abcdef"
        with open(os.path.join(self.d, "essais", cle + ".wav"), "wb") as f:
            f.write(b"RIFF-essai")
        with open(os.path.join(self.d, "essais", cle + ".json"), "w") as f:
            json.dump({"nom": "Margot", "description": "Voix de femme douce et rieuse.", "texte": "Bonjour, Margot."}, f)
        r = s.traiter({"personnage": {"action": "enregistrer", "nom": "Margot",
                                      "description": "Voix de femme douce et rieuse.", "essai": cle}})
        self.assertEqual(r["voix"], "Neurale Margot")
        with open(os.path.join(self.d, "voix", "margot.wav"), "rb") as f:
            self.assertEqual(f.read(), b"RIFF-essai")          # aucun nouveau calcul : la voix entendue
        self.assertEqual(vn.personnages(self.d)["margot"]["texte"], "Bonjour, Margot.")
        self.assertEqual(s._texte_reference("margot"), "Bonjour, Margot.")
        r = s.traiter({"personnage": {"action": "retirer", "nom": "Margot"}})
        self.assertEqual(r["voix"], "Neurale Margot")
        self.assertNotIn("margot", vn.personnages(self.d))
        self.assertFalse(os.path.exists(os.path.join(self.d, "voix", "margot.wav")))


class Protocole(unittest.TestCase):
    def test_traduction_aller_retour(self):
        m = {"type": "personnage", "id": "p1", "action": "essai", "nom": "Margot", "description": "Voix douce."}
        v2 = trad.vers_v2(m)
        self.assertEqual(v2["type"], "personnage")
        self.assertNotIn("essai", v2)
        retour = trad.depuis_v2(v2)
        self.assertEqual((retour["action"], retour["nom"], retour["description"]), ("essai", "Margot", "Voix douce."))
        fin = trad.vers_v2({"type": "son_fin", "reponse_a": "p1", "ok": True, "taux": 22050, "essai": "0123abcd"})
        self.assertEqual(fin["essai"], "0123abcd")
        self.assertEqual(trad.depuis_v2(fin)["essai"], "0123abcd")


class Console(unittest.TestCase):
    def _lancer(self, touches, lignes, reponses):
        import voix_cmd
        demandes = []

        def demander(action, nom, description=None, essai=None):
            demandes.append((action, nom, description, essai))
            return reponses.pop(0)

        class Clip:
            def wait(self):
                pass

        dits = []
        lignes = list(lignes)
        with mock.patch.object(voix_cmd.voix, "ecouter_fichier", return_value=Clip()), \
                mock.patch.object(voix_cmd.voix, "prechauffer"), \
                mock.patch.object(voix_cmd.conseils, "intro", side_effect=lambda f, t, c: t):
            fin = voix_cmd.creer_personnage(iter(touches), dits.append, lambda t: None, lambda ks: lignes.pop(0),
                                            demander=demander)
        return fin, demandes, dits

    def test_essai_ajuste_puis_enregistre(self):
        tmp = tempfile.mkdtemp()
        wavs = [os.path.join(tmp, "a.wav"), os.path.join(tmp, "b.wav")]
        for w in wavs:
            open(w, "w").close()
        # Essai, puis « Compléter la description » (bas, Entrée), nouvel essai, puis « Enregistrer ».
        touches = [DOWN, ENTER] + [DOWN] * 5 + [ENTER]
        fin, demandes, _ = self._lancer(
            touches, ["Margot", "Voix de femme douce.", "Un peu rieuse."],
            [{"ok": True, "essai": "e1", "wav": wavs[0]}, {"ok": True, "essai": "e2", "wav": wavs[1]}, {"ok": True}])
        self.assertEqual([d[0] for d in demandes], ["essai", "essai", "enregistrer"])
        self.assertEqual(demandes[1][2], "Voix de femme douce. Un peu rieuse.")
        self.assertEqual(demandes[2], ("enregistrer", "Margot", "Voix de femme douce. Un peu rieuse.", "e2"))
        self.assertIn("Margot", fin)
        self.assertFalse(any(os.path.exists(w) for w in wavs))   # les sons d'essai sont effaces
        shutil.rmtree(tmp, ignore_errors=True)

    def test_annule_et_echec(self):
        fin, demandes, _ = self._lancer([], [""], [])
        self.assertEqual(demandes, [])
        self.assertIn("annulée", fin)
        fin, demandes, dits = self._lancer([ESC], ["Margot", "Voix grave."], [{"ok": False, "erreur": "hors ligne"}])
        self.assertIn("hors ligne", " ".join(dits))
        self.assertIn("annulée", fin)


if __name__ == "__main__":
    unittest.main()
