"""Revisites, arbitrage et rangs USB sans materiel."""
import ast
import os
import sys
import time
import unittest
from unittest.mock import Mock, patch
from pathlib import Path

RACINE = str(Path(__file__).resolve().parents[1])
sys.path[:0] = [os.path.join(RACINE, d) for d in ("config", "lib", "bridge", "watchers")]
import prise_unique
import attention

src = Path(RACINE, "watchers/radio_watch.py").read_text(encoding="utf8")
fonctions = {n.name: n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef)}


def charger(nom, **env):
    env.update(os=os, prise_unique=prise_unique)
    exec(compile(ast.Module(body=[fonctions[nom]], type_ignores=[]), "radio_watch.py", "exec"), env)
    return env[nom]


class Veille(unittest.TestCase):
    def test_plan_unique(self):
        self.assertNotIn("dmr", attention.DATA_WINDOWS)
        self.assertNotIn("_suivi_mixte", fonctions)
        self.assertNotIn("_dmr_window", fonctions)

    def test_retard_avant_bonus(self):
        etat = {"a": {"last_visit": 3}, "b": {"last_visit": 1}, "c": {"last_visit": 2}}
        with patch.object(attention, "_load", return_value=etat), patch.object(
                attention, "air_context", return_value={}), patch.object(
                attention, "_disabled", return_value=False), patch.object(
                attention, "pressure", side_effect=lambda n, *a: (9 if n == "a" else 0, 0, 0)):
            plan = attention.plan_cycle([], [{"name": n} for n in etat])
        self.assertEqual([o[2] for o in plan if o[0] == "sweep"], ["b", "c"])
        self.assertEqual(plan[0][0], "sweep")

    def test_ancien_verrou(self):
        candidat = Mock(return_value=True)
        verrou = charger("_scan_locked", _handle_candidate=candidat)
        self.assertTrue(verrou({"source": "dmr", "freq_hz": 467237408}))
        candidat.assert_called_once_with(467237408, "nfm", "fréquence active", "actives_nfm")

    def test_rangs(self):
        libre = charger("_rang_libre")
        self.assertEqual(libre({"B": 1}), 0)
        self.assertEqual(libre({"A": 0, "C": 2}), 1)

    def test_prise_deuxieme_cle(self):
        with patch("recepteurs.d", return_value=["-d", "1"]):
            self.assertEqual(prise_unique.commande(446000000)[:3], ["rtl_fm", "-d", "1"])

    def test_banc_local(self):
        import banc_local
        res = {"flux_wav": "flux.wav", "_tmp": "/tmp"}
        verdict = dict(propres=42, total=46, protocole="DMR", chiffre=False, propose=False)
        with patch("juges_radio.juger", return_value=(verdict, None)):
            banc_local.verifier_numerique(res)
        self.assertTrue(res["digital_actif"])
        self.assertFalse(prise_unique.analogique_admis("nfm", ["nfm"], res))
        self.assertNotIn("rendus", res)

    def test_pref_bloquee(self):
        a = prise_unique.Arbitre()
        a.pref, a.pref_jusqua = "-fs", time.time() + 8
        a.bloques.add("-fs")
        self.assertFalse(a.prioritaire("-fa"))
        self.assertFalse(a.prendre("-fs"))
        self.assertTrue(a.prendre("-fa", "DMR"))
        self.assertFalse(a.prendre("analogique"))

    def test_blu(self):
        admis = prise_unique.analogique_admis
        for cote in ("usb", "lsb"):
            self.assertTrue(admis(cote, [cote], {}))
            self.assertFalse(admis(cote, [], {}))
            self.assertFalse(admis(cote, ["nfm"], {}))
            self.assertFalse(admis(cote, [cote], {"_prouve": "DMR"}))

    def test_banc_et_relais_au_repos(self):
        banc = Mock(return_value=True)
        voix = Mock(return_value=None)
        presenter = charger("_presenter_distant", _presenter_banc=banc,
            _completer_juges_sync=Mock(), _protocole_prouve=lambda r: r.get("preuve"),
            _numerique_sans_voix=Mock(), _garder_flux=Mock(), _noter_active=Mock(),
            _presenter_voix_numeriques=voix)
        for k in ("digital_actif", "numerique_confirme", "chiffre", "preuve"):
            session = Mock()
            res = {"banc": {"nfm": "x"}, k: True, "rendus": [{"mode": "-fs"}]}
            self.assertEqual(presenter(446000000,"nfm","test",None,0,session,res),"appris")
            session.discard.assert_called_once()
            banc.assert_not_called()
        self.assertTrue(presenter(446000000,"nfm","test",None,0,Mock(),{"banc":{"nfm":"x"}}))
        banc.assert_called_once()
        voix.return_value = True
        self.assertTrue(presenter(446000000,"nfm","test",None,0,Mock(),res))
        banc.assert_called_once()


class ImportsConsole(unittest.TestCase):
    """"journal proposition" plantait : apres la commande voix, ~/autopilot/console
    (ancienne copie) passait en tete du chemin d'import et proposition_cmd venait de
    la. Plus aucun module n'ajoute un dossier ~/autopilot au chemin."""

    def test_pas_de_dossier_autopilot_dans_le_chemin(self):
        for rel in ("watchers/voix_preparation.py", "console/simulation.py"):
            with open(os.path.join(RACINE, rel), encoding="utf-8") as f:
                src = f.read()
            for interdit in ('chemins.base("console")', 'chemins.base("pi_console")', 'chemins.base("nas_manager")'):
                self.assertNotIn(interdit, src, rel)


if __name__ == "__main__":
    unittest.main()
