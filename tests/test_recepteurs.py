#!/usr/bin/env python3
"""Plusieurs cles radio, chacune son role (lib/recepteurs.py, 2026-12-12).
Sans materiel : sysfs et rtl_test simules. Lancer : python3 tests/test_recepteurs.py
"""
import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE = os.path.dirname(ICI)
sys.path[:0] = [os.path.join(RACINE, d) for d in ("lib", "console", "watchers", "bridge", "config", "tools")]
sys.modules.setdefault("evdev", types.ModuleType("evdev"))  # clavier du Pi : absent hors du Pi
try:
    import fuzzywuzzy  # noqa: F401
except ImportError:  # repli flou de la console : inutile ici
    _fw = sys.modules["fuzzywuzzy"] = types.ModuleType("fuzzywuzzy")
    _fw.fuzz = types.SimpleNamespace()
import phrases  # noqa: E402
phrases.BASE_DIR = os.path.join(RACINE, "phrases")
phrases.PERSONA_DIR = tempfile.mkdtemp()
import recepteurs  # noqa: E402

# Ce qui est branche sur le Pi le 2026-12-12 (rtl_test) : la petite cle a l'index 0.
RTL_TEST = """Found 2 device(s):
  0:  Realtek, RTL2838UHIDIR, SN: 00000001
  1:  Nooelec, NESDR SMArt v5, SN: 22000685

No matching devices found.
"""
NOOELEC, REALTEK = "22000685", "00000001"


def cle(sys_dir, usb, serie, fabricant, produit, devnum="5", vid="0bda", pid="2838"):
    d = os.path.join(sys_dir, usb)
    os.makedirs(d)
    for nom, val in (("idVendor", vid), ("idProduct", pid), ("serial", serie), ("manufacturer", fabricant),
                     ("product", produit), ("devnum", devnum)):
        with open(os.path.join(d, nom), "w") as f:
            f.write(val + "\n")


def profil(ecarts, stations=10, trames=0):
    return {"stations_fm": stations, "trames": trames, "capteurs": trames and 2,
            "bandes": {n: {"dit": n.replace("_", " "), "ecart": e} for n, e in ecarts.items()}}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.sys = os.path.join(self.dir, "sys")
        os.makedirs(self.sys)
        cle(self.sys, "1-1.1.3.2", NOOELEC, "Nooelec", "NESDR SMArt v5", "12")
        cle(self.sys, "1-1.1.4.1", REALTEK, "Realtek", "RTL2838UHIDIR", "13")
        cle(self.sys, "1-1.2", "", "Genesys", "Hub", vid="05e3", pid="0610")
        cle(self.sys, "1-1.1.4.1:1.0", "", "", "")  # interface : ignoree
        self.patches = [mock.patch.object(recepteurs, "SYS", self.sys),
                        mock.patch.object(recepteurs, "RECEPTEURS", os.path.join(self.dir, "recepteurs.json")),
                        mock.patch.object(recepteurs, "VERROU", os.path.join(self.dir, "recepteurs.lock")),
                        mock.patch.object(recepteurs, "_liste_rtl", lambda: recepteurs.lire_liste_rtl(RTL_TEST))]
        for p in self.patches:
            p.start()
        recepteurs._cache.update(signature=None, index={})
        recepteurs._courant.update(t=0.0, aff=None, index={})

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.dir, ignore_errors=True)


class Detection(Base):
    def test_cles_rtl_seulement(self):
        cles = recepteurs.detecter()
        self.assertEqual([c["serie"] for c in cles], [NOOELEC, REALTEK])
        self.assertEqual(cles[0]["produit"], "NESDR SMArt v5")

    def test_index_par_numero_de_serie(self):
        # "00000001" passe a -d serait lu par librtlsdr comme l'index 1 (octal) : la Nooelec.
        self.assertEqual(recepteurs.index_de(REALTEK), 0)
        self.assertEqual(recepteurs.index_de(NOOELEC), 1)
        self.assertIsNone(recepteurs.index_de("inconnue"))

    def test_liste_relue_seulement_quand_les_cles_changent(self):
        appels = []

        def lister():
            appels.append(1)
            return recepteurs.lire_liste_rtl(RTL_TEST)
        recepteurs.index_de(REALTEK, lister=lister)
        recepteurs.index_de(NOOELEC, lister=lister)
        self.assertEqual(len(appels), 1)
        shutil.rmtree(os.path.join(self.sys, "1-1.1.4.1"))
        recepteurs.index_de(NOOELEC, lister=lambda: appels.append(2) or {0: NOOELEC})
        self.assertEqual(appels, [1, 2])
        self.assertEqual(recepteurs.index_de(NOOELEC), 0)


class Affectation(Base):
    def test_aucune_cle(self):
        self.assertEqual(recepteurs.affectation([], {"cles": {}}), {"balayage": None, "capteurs": None})

    def test_rien_de_connu_premiere_cle_usb_balaye_capteurs_dans_le_cycle(self):
        aff = recepteurs.affectation([NOOELEC, REALTEK], {"cles": {}})
        self.assertEqual(aff, {"balayage": NOOELEC, "capteurs": NOOELEC})
        self.assertFalse(recepteurs.dediee("capteurs", aff))

    def test_sans_role_la_mieux_mesuree_balaye(self):
        reg = {"cles": {NOOELEC: {"profil": profil({"a": 2})}, REALTEK: {"profil": profil({"a": 9})}}}
        self.assertEqual(recepteurs.affectation([NOOELEC, REALTEK], reg)["balayage"], REALTEK)

    def test_roles_tenus(self):
        reg = {"cles": {NOOELEC: {"roles": ["balayage"]}, REALTEK: {"roles": ["capteurs"]}}}
        aff = recepteurs.affectation([REALTEK, NOOELEC], reg)
        self.assertEqual(aff, {"balayage": NOOELEC, "capteurs": REALTEK})
        self.assertTrue(recepteurs.dediee("capteurs", aff))

    def test_repli_cle_des_capteurs_debranchee(self):
        reg = {"cles": {NOOELEC: {"roles": ["balayage"]}, REALTEK: {"roles": ["capteurs"]}}}
        self.assertEqual(recepteurs.affectation([NOOELEC], reg), {"balayage": NOOELEC, "capteurs": NOOELEC})

    def test_repli_cle_du_balayage_debranchee(self):
        reg = {"cles": {NOOELEC: {"roles": ["balayage"]}, REALTEK: {"roles": ["capteurs"]}}}
        self.assertEqual(recepteurs.affectation([REALTEK], reg), {"balayage": REALTEK, "capteurs": REALTEK})

    def test_d_donne_l_index_du_role(self):
        recepteurs.changer_roles(NOOELEC, ["balayage"])
        recepteurs.changer_roles(REALTEK, ["capteurs"])
        self.assertEqual(recepteurs.d(), ["-d", "1"])
        self.assertEqual(recepteurs.d("capteurs"), ["-d", "0"])
        self.assertEqual(recepteurs.index_texte(), "1")

    def test_d_sans_cle(self):
        shutil.rmtree(self.sys)
        os.makedirs(self.sys)
        self.assertEqual(recepteurs.d(), [])
        self.assertEqual(recepteurs.index_texte(), "0")


class MesureEtProposition(Base):
    DISCONE = {"fm_diffusion": 12, "aviation": 8, "radioamateur_2m": 6, "lpd433": 4, "pmr446": 3}
    PETITE = {"fm_diffusion": 6, "aviation": -2, "radioamateur_2m": 1, "lpd433": 9, "pmr446": 7}

    def test_proposer_discone_balaye_petite_capteurs(self):
        props = recepteurs.proposer({NOOELEC: profil(self.DISCONE, 15, 20),
                                     REALTEK: profil(self.PETITE, 6, 12)})
        self.assertEqual(props[NOOELEC]["roles"], ["balayage"])
        self.assertEqual(props[REALTEK]["roles"], ["capteurs"])
        self.assertEqual(props[REALTEK]["meilleures"], ["lpd433", "pmr446"])

    def test_proposer_sans_capteur_entendu(self):
        props = recepteurs.proposer({NOOELEC: profil(self.DISCONE), REALTEK: profil(self.PETITE, trames=0)})
        self.assertEqual(props[REALTEK]["roles"], [])

    def test_une_seule_cle_fait_tout(self):
        props = recepteurs.proposer({NOOELEC: profil(self.DISCONE)})
        self.assertEqual(props[NOOELEC]["roles"], ["balayage", "capteurs"])

    def res(self, ecarts, stations, trames):
        return {"t": 1, "bandes": [{"nom": n, "dit": n, "ecart": e, "plancher": -40} for n, e in ecarts.items()],
                "verdict": {"stations_fm": stations, "trames": trames, "capteurs": 2, "etat": "bon"}}

    def test_cle_inconnue_mesuree_puis_proposee(self):
        self.assertEqual(recepteurs.recenser(), [NOOELEC, REALTEK])
        self.assertEqual(recepteurs.recenser(), [])
        self.assertEqual(recepteurs.a_mesurer(), [NOOELEC, REALTEK])
        # la premiere mesure seule ne propose rien : l'autre cle attend la sienne
        self.assertEqual(recepteurs.noter_mesure(REALTEK, self.res(self.PETITE, 6, 12)), {})
        changes = recepteurs.noter_mesure(NOOELEC, self.res(self.DISCONE, 15, 20))
        self.assertEqual(set(changes), {NOOELEC, REALTEK})
        aff, _index = recepteurs.courant(force=True)
        self.assertEqual(aff, {"balayage": NOOELEC, "capteurs": REALTEK})
        fiches = recepteurs.lire()["cles"]
        self.assertEqual(fiches[REALTEK]["etat"], "propose")
        self.assertEqual(recepteurs.confirmer_proposition(), 2)
        self.assertEqual(recepteurs.lire()["cles"][REALTEK]["etat"], "confirme")

    def test_erreur_de_mesure_reste_a_mesurer(self):
        recepteurs.recenser()
        self.assertEqual(recepteurs.noter_mesure(REALTEK, {"erreur": "cle_occupee"}), {})
        self.assertIn(REALTEK, recepteurs.a_mesurer())

    def test_roles_confirmes_pas_retouches(self):
        recepteurs.recenser()
        recepteurs.changer_roles(REALTEK, ["balayage"])   # choix de l'utilisateur
        recepteurs.remesurer()
        recepteurs.noter_mesure(REALTEK, self.res(self.PETITE, 6, 12))
        recepteurs.noter_mesure(NOOELEC, self.res(self.DISCONE, 15, 20))
        aff, _index = recepteurs.courant(force=True)
        self.assertEqual(aff["balayage"], REALTEK)
        fiches = recepteurs.lire()["cles"]
        self.assertNotIn("balayage", fiches[NOOELEC]["roles"])  # un seul balayage

    def test_changer_roles_exclusif(self):
        recepteurs.recenser()
        recepteurs.changer_roles(NOOELEC, ["balayage", "capteurs"])
        recepteurs.changer_roles(REALTEK, ["capteurs"])
        fiches = recepteurs.lire()["cles"]
        self.assertEqual(fiches[NOOELEC]["roles"], ["balayage"])
        self.assertEqual(fiches[REALTEK]["roles"], ["capteurs"])

    def test_phrases(self):
        recepteurs.recenser()
        recepteurs.nommer(NOOELEC, antenne="discone")
        t = recepteurs.phrase_proposition(NOOELEC, {"roles": ["balayage"], "meilleures": ["aviation"]})
        self.assertEqual(t, "Clé Nooelec NESDR SMArt v5, discone : je propose balayage. Elle entend le mieux : aviation.")


class Console(Base):
    def test_liste_dite(self):
        import antennes_cmd
        recepteurs.recenser()
        recepteurs.changer_roles(NOOELEC, ["balayage"])
        recepteurs.changer_roles(REALTEK, ["capteurs"])
        dit = []
        touches = ["\x1b[B", "c", "\x1b[A", "v", "\x1b"]
        fin = antennes_cmd.run("antennes", iter(touches), dit.append, lambda t: None)
        self.assertIn("2 clés radio.", dit[0])
        self.assertIn("Nooelec NESDR SMArt v5 : balayage, validé.", dit[0])
        self.assertIn("Realtek RTL2838UHIDIR : capteurs en continu, validé.", dit[1])
        self.assertIn("reviennent dans le cycle", dit[2])
        self.assertEqual(fin, "Antennes fermées.")
        aff, _index = recepteurs.courant(force=True)
        self.assertFalse(recepteurs.dediee("capteurs", aff))

    def test_valide_en_une_ligne(self):
        import antennes_cmd
        self.assertEqual(antennes_cmd.run("antennes valide", iter([]), print, print), "Aucune proposition à valider.")


if __name__ == "__main__":
    unittest.main()
