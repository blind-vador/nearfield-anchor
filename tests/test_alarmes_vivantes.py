"""Essais sans son, sans requete OpenSky et sans changement des reglages reels."""
import os
import sys
import time
import tempfile
import threading
import unittest
from unittest.mock import patch, Mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / d) for d in ("config", "lib", "bridge", "console", "watchers")]
import phrases
phrases.BASE_DIR = str(ROOT / "phrases")
import alarmes as a
import commands
import matcher
import veille_systeme as v
import adsb_watch as ads
import alerte_avion


class Alarmes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for nom in ("ABSENCE", "ACK_PATH", "ACTIVES_DIR"):
            self.remplace(a, nom, str(self.tmp / nom))

    def remplace(self, obj, nom, valeur):
        p = patch.object(obj, nom, valeur)
        self.addCleanup(p.stop)
        return p.start()

    def test_commandes(self):
        for phrase in ("absence", "mode absence", "je pars trois jours", "je pars en vacances",
                       "active le mode absence pendant 3 jours", "je serai absent deux semaines"):
            self.assertEqual(matcher.match(phrase, commands.COMMANDS)[0].name, "absence")
            commands.commande_absence(phrase)
            self.assertTrue(a.absence()[0], phrase)
            commands.commande_absence("je suis de retour")
            self.assertFalse(a.absence()[0])
        for phrase in ("état absence", "je ne pars pas", "je pars 0 jour", "absence demain ?",
                       "je pars 3 mois", "ne mets pas le mode absence"):
            commands.commande_absence(phrase)
            self.assertFalse(a.absence()[0])

    def test_duree(self):
        with patch.object(time, "time", return_value=1000):
            commands.commande_absence("absence trois jours")
            self.assertEqual(a.absence(), (True, 1000 + 3*86400))
        self.assertFalse(a.absence()[0])

    def faux_son(self):
        self.remplace(a.sons, "chemin", lambda e: "son")
        self.remplace(a.sons, "mode", lambda e: "son_phrase")
        self.voix = self.remplace(a, "_voix", Mock(return_value=None))
        self.journal = self.remplace(a, "_au_journal", Mock(return_value=None))
        self.remplace(a.audio_lock, "acquire", Mock())
        self.remplace(a.audio_lock, "release", Mock())

    def test_mixeur_interrompu(self):
        lecteur = Mock()
        self.remplace(a.subprocess, "Popen", Mock(return_value=lecteur))
        self.remplace(a, "_pcm", Mock(return_value=a.np.ones(44100, dtype=a.np.float32)))
        self.remplace(a.audio_lock, "scale", lambda buf: buf)
        controle = Mock(side_effect=[None, None, "resolue"])
        self.assertEqual(a._sonner("factice", None, time.time(), controle=controle), "resolue")
        self.assertEqual(lecteur.stdin.write.call_count, 2)
        lecteur.terminate.assert_called_once()

    def test_absence_journal(self):
        self.faux_son()
        a.regler_absence(True)
        jouer = self.remplace(a, "_sonner", Mock())
        self.assertEqual(a._alarme("antenne_muette", "essai", "systeme", None), "absence")
        jouer.assert_not_called()
        self.journal.assert_called_once()

    def test_controle_et_actualisation(self):
        self.faux_son()
        self.remplace(a, "CONTROLE_SEC", 0.01)
        self.remplace(a, "_sonner", self.attendre)
        self.valeur = "4 heures"
        def suite():
            return self.valeur
        def jouer(*args, **kw):
            if self.valeur == "4 heures":
                self.valeur = "5 heures"
            else:
                self.valeur = None
            return self.attendre(*args, **kw)
        self.remplace(a, "_sonner", jouer)
        fin = a._alarme("antenne_muette", "4 heures", "systeme", None,
                        encore=lambda: bool(self.valeur), actualiser=suite)
        self.assertEqual(fin, "resolue")
        self.assertEqual(self.voix.call_count, 2)
        self.assertIn("5 heures", self.voix.call_args.args[0])
        self.assertFalse(a.actives())

    def attendre(self, *args, controle, **kw):
        fin = time.monotonic() + 4
        while time.monotonic() < fin:
            resultat = controle()
            if resultat:
                return resultat
            time.sleep(.02)
        self.fail("pas de controle")

    def test_absence_pendant_boucle(self):
        self.faux_son()
        def jouer(*args, **kw):
            a.regler_absence(True)
            return self.attendre(*args, **kw)
        self.remplace(a, "_sonner", jouer)
        self.assertEqual(a._alarme("antenne_muette", "test", "systeme", None), "absence")
        self.assertEqual(a._attendre(time.time(), 100, None), "absence")

    def test_antenne(self):
        trame = self.tmp / "trame"
        trame.touch()
        os.utime(trame, (1000, 1000))
        vides = self.tmp / "vides"
        vides.write_text("8")
        (self.tmp / "vides.cle").write_text("TEST1234")
        self.remplace(v, "DERNIERE_TRAME", str(trame))
        self.remplace(v, "FENETRES_VIDES", str(vides))
        self.remplace(v, "_sortie", lambda args: "active")
        self.remplace(v, "_derniers", {})
        lancer = self.remplace(a, "declencher", Mock())
        with patch.object(time, "time", return_value=1000 + 4*3600):
            v._antenne()
        self.assertIn("4 heures", lancer.call_args.args[1])
        self.assertIn("T E S T 1 2 3 4", lancer.call_args.args[1])
        controles = lancer.call_args.kwargs
        with patch.object(time, "time", return_value=1000 + 9*3600 + 60):
            self.assertIn("9 heures et 1 minute", controles["actualiser"]())
        self.assertTrue(controles["encore"]())
        trame.touch()
        self.assertFalse(controles["encore"]())

    def test_sous_tension(self):
        lancer = self.remplace(a, "declencher", Mock())
        v._sous_tension()
        for bits, attendu in (("0x1", True), ("0x10000", False), ("", True)):
            with patch.object(v, "_sortie", return_value=bits):
                self.assertEqual(lancer.call_args.kwargs["encore"](), attendu)


class Avions(unittest.TestCase):
    def setUp(self):
        self.suivis = {}
        ads._vol_recent.clear()
        for obj, nom, valeur in ((a, "declencher", None), (a, "actives", []), (a, "absence", (False,0)),
                                  (alerte_avion, "ouvrir", []), (alerte_avion, "suivre", None)):
            p = patch.object(obj, nom, return_value=valeur)
            p.start()
            self.addCleanup(p.stop)

    def passage(self, t, code="7700", sol=True, vitesse=3, vu=None, icao="aaaaaa"):
        s = [None]*18
        s[0], s[1], s[4], s[7], s[8], s[9], s[14] = icao, "TEST", vu or t, 0 if sol else 2000, sol, vitesse, code
        ads._check_emergencies([s], self.suivis, t)

    def test_sol_puis_persistant(self):
        self.passage(1000)
        self.assertTrue(a.declencher.call_args.kwargs["une_fois"])
        self.assertNotIn("en vol", a.declencher.call_args.args[1])
        alerte_avion.ouvrir.assert_not_called()
        self.passage(1090, vu=1000)
        a.declencher.assert_called_once()
        self.passage(1180)
        alerte_avion.ouvrir.assert_called_once()
        self.assertEqual(a.declencher.call_count, 2)
        self.assertNotIn("une_fois", a.declencher.call_args.kwargs)
        self.passage(1270)
        self.assertEqual(a.declencher.call_count, 2)

    def test_sol_puis_vol(self):
        self.passage(1000)
        self.passage(1010, sol=False)
        alerte_avion.ouvrir.assert_called_once()

    def test_atterrissage(self):
        self.passage(1000, code="7000", sol=False)
        self.passage(1090)
        alerte_avion.ouvrir.assert_called_once()

    def test_immediates(self):
        for i, (code, sol, vit) in enumerate([("7500",True,0), ("7600",True,4), ("7700",False,0),
                                               ("7700",True,35), ("7700",True,None), ("7700",None,0)]):
            self.passage(1000, code, sol, vit, icao=str(i))
        self.assertEqual(alerte_avion.ouvrir.call_count, 6)

    def test_retour_si_urgence_toujours_presente(self):
        a.absence.return_value = (True, 0)
        self.passage(1000, sol=False)
        self.passage(1090, sol=False)
        a.declencher.assert_called_once()
        a.absence.return_value = (False, 0)
        self.passage(1180, sol=False)
        self.assertEqual(a.declencher.call_count, 2)

    def test_perte_et_fin(self):
        self.passage(1000, sol=False)
        encore = a.declencher.call_args.kwargs["encore"]
        with patch.object(time, "time", return_value=1100):
            self.assertTrue(encore())
        with patch.object(time, "time", return_value=1601):
            self.assertEqual(encore(), "suivi_perdu")
        self.passage(1120, code="7000")
        self.assertFalse(encore())


if __name__ == "__main__":
    unittest.main()
