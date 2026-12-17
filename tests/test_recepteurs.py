#!/usr/bin/env python3
"""Plusieurs cles radio, un niveau par cle et par cible (lib/recepteurs.py,
lib/cibles.py, console/antennes_cmd.py, 2026-12-12). Sans materiel : sysfs,
rtl_test, rtl_power, rtl_433 et rtl_eeprom simules.
Lancer : python3 tests/test_recepteurs_v2.py
"""
import os
import shutil
import subprocess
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
import cibles  # noqa: E402
import recepteurs  # noqa: E402

# Ce qui est branche sur le Pi le 2026-12-12 (rtl_test) : la petite cle a l'index 0.
RTL_TEST = """Found 2 device(s):
  0:  Realtek, RTL2838UHIDIR, SN: 00000001
  1:  Nooelec, NESDR SMArt v5, SN: 22000685
"""
NOOELEC = "22000685"
REALTEK = "usb-1-1.1.4.1"     # numero commun : reconnue a son port, avant d'avoir un identifiant

CIBLES = cibles.construire(
    [{"name": "aviation", "name_spoken": "aviation", "type": "sweep", "low_hz": 118_000_000, "high_hz": 137_000_000},
     {"name": "uhf_haute", "name_spoken": "UHF haute", "type": "sweep", "low_hz": 1_500_000_000,
      "high_hz": 1_700_000_000}],
    [{"name": "pmr446", "name_spoken": "446 civil", "centerfreq_hz": 446_100_000,
      "channels": [(446_006_250, 9100), (446_193_750, 9115)]}],
    {"capteurs": "capteurs sans fil"})


def cle(sys_dir, usb, serie, fabricant, produit, devnum="5", vid="0bda", pid="2838"):
    d = os.path.join(sys_dir, usb)
    os.makedirs(d)
    for nom, val in (("idVendor", vid), ("idProduct", pid), ("serial", serie), ("manufacturer", fabricant),
                     ("product", produit), ("devnum", devnum)):
        with open(os.path.join(d, nom), "w") as f:
            f.write(val + "\n")


def mesure(forces, trames=None):
    """Resultat de mesurer() : force (dB) par cible, None = hors du champ."""
    return {"t": 1, "cibles": {n: ({"mesuree": False} if f is None else
                                   {"mesuree": True, "force": f, "plancher": -40.0, "occupation": 0.0})
                               for n, f in forces.items()},
            "trames": trames or {}, "plages": [[24_000_000, 1_766_000_000]]}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.sys = os.path.join(self.dir, "sys")
        os.makedirs(self.sys)
        cle(self.sys, "1-1.1.3.2", NOOELEC, "Nooelec", "NESDR SMArt v5", "12")
        cle(self.sys, "1-1.1.4.1", "00000001", "Realtek", "RTL2838UHIDIR", "13")
        cle(self.sys, "1-1.2", "", "Genesys", "Hub", vid="05e3", pid="0610")
        cle(self.sys, "1-1.1.4.1:1.0", "", "", "")  # interface : ignoree
        self.patches = [mock.patch.object(recepteurs, "SYS", self.sys),
                        mock.patch.object(recepteurs, "RECEPTEURS", os.path.join(self.dir, "recepteurs.json")),
                        mock.patch.object(recepteurs, "MESURES_DIR", os.path.join(self.dir, "mesures")),
                        mock.patch.object(recepteurs, "VERROU", os.path.join(self.dir, "recepteurs.lock")),
                        mock.patch.object(cibles, "CATALOGUE", os.path.join(self.dir, "cibles.json")),
                        mock.patch.object(recepteurs, "_liste_rtl", lambda: recepteurs.lire_liste_rtl(RTL_TEST)),
                        mock.patch.dict(os.environ, {}, clear=False)]
        for p in self.patches:
            p.start()
        os.environ.pop("NF_CLE", None)
        os.environ.pop("NF_RANG", None)
        cibles.publier(CIBLES)
        recepteurs._cache.update(signature=None, liste={})
        recepteurs._courant.clear()
        recepteurs._courant["t"] = 0.0

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def mesurer_deux(self, nooelec, realtek, trames_n=None, trames_r=None):
        recepteurs.recenser()
        recepteurs.noter_mesure(NOOELEC, mesure(nooelec, trames_n), CIBLES)
        recepteurs.noter_mesure(REALTEK, mesure(realtek, trames_r), CIBLES)


class Detection(Base):
    def test_familles_et_identifiants(self):
        cles = recepteurs.detecter()
        self.assertEqual([c["ident"] for c in cles], [NOOELEC, REALTEK])
        self.assertTrue(cles[1]["commune"])
        self.assertFalse(cles[0]["commune"])

    def test_autre_famille_reconnue_non_prise_en_charge(self):
        cle(self.sys, "1-1.3", "0000000000000000a06063c8234e6c5f", "Great Scott Gadgets", "HackRF One",
            vid="1d50", pid="6089")
        hackrf = recepteurs.detecter()[-1]
        self.assertEqual((hackrf["famille"], hackrf["prise_en_charge"]), ("HackRF", False))
        self.assertIsNone(recepteurs.index_de(hackrf["ident"]))

    def test_index_par_identifiant(self):
        # "00000001" passe a -d serait lu par librtlsdr comme l'index 1 (octal) : la Nooelec.
        self.assertEqual(recepteurs.index_de(REALTEK), 0)
        self.assertEqual(recepteurs.index_de(NOOELEC), 1)

    def test_deux_cles_meme_numero_ordre_usb(self):
        cle(self.sys, "1-1.3", "00000001", "Realtek", "RTL2838UHIDIR", "14")
        liste = "  0:  Realtek, RTL2838UHIDIR, SN: 00000001\n  1:  Nooelec, NESDR SMArt v5, SN: 22000685\n" \
                "  2:  Realtek, RTL2838UHIDIR, SN: 00000001\n"
        idx = {c["ident"]: recepteurs.index_de(c["ident"], lister=lambda: recepteurs.lire_liste_rtl(liste))
               for c in recepteurs.detecter()}
        self.assertEqual(idx, {NOOELEC: 1, "usb-1-1.1.4.1": 0, "usb-1-1.3": 2})

    def test_identifiant_ecrit_dans_la_cle(self):
        appels = []

        def executer(args, **kw):
            appels.append((args, kw.get("input")))
            return subprocess.CompletedProcess(args, 0, "Write new configuration to device [y/n]?\nConfiguration successfully written.\n", "")
        nouveau = recepteurs.ecrire_identifiant(0, "1-1.1.4.1", "NFA1B2C3", executer=executer)
        self.assertEqual(nouveau, "NFA1B2C3")
        self.assertEqual(appels[0], (["rtl_eeprom", "-d", "0", "-s", "NFA1B2C3"], "y\n"))
        self.assertEqual(appels[1][0][-2:], ["reinit", "1-1.1.4.1"])
        cles = recepteurs.detecter()
        recepteurs.recenser(cles)
        recepteurs.nommer(REALTEK, "petite antenne")
        recepteurs.renommer_ident(REALTEK, "NFA1B2C3", cles[1])
        fiches = recepteurs.lire()["cles"]
        self.assertEqual(fiches["NFA1B2C3"]["antenne"], "petite antenne")
        self.assertNotIn(REALTEK, fiches)
        # le reset USB ne fait pas relire la memoire : la cle montre encore 00000001
        cles = recepteurs.detecter()
        self.assertEqual([c["ident"] for c in cles], [NOOELEC, "NFA1B2C3"])
        self.assertFalse(cles[1]["commune"])
        self.assertEqual(recepteurs.recenser(cles), [])
        self.assertEqual(recepteurs.index_de("NFA1B2C3", cles), 0)
        # une autre cle 00000001 branchee plus tard sur ce port : nouvelle
        os.remove(os.path.join(self.sys, "1-1.1.4.1", "devnum"))
        with open(os.path.join(self.sys, "1-1.1.4.1", "devnum"), "w") as f:
            f.write("21\n")
        self.assertEqual(recepteurs.detecter()[1]["ident"], REALTEK)
        # rebranchee, elle montre son identifiant : plus d'attente
        with open(os.path.join(self.sys, "1-1.1.4.1", "serial"), "w") as f:
            f.write("NFA1B2C3\n")
        recepteurs.recenser()
        self.assertNotIn("attente", recepteurs.lire()["cles"]["NFA1B2C3"])
        self.assertEqual(recepteurs.nom_parle("NFA1B2C3"), "Realtek générique, petite antenne")

    def test_identifiant_refuse(self):
        def executer(args, **kw):
            return subprocess.CompletedProcess(args, 255, "", "Error: no EEPROM present\n")
        self.assertIsNone(recepteurs.ecrire_identifiant(0, "1-1.1.4.1", executer=executer))

    def test_tuners(self):
        self.assertEqual(recepteurs.tuner_de("Found Rafael Micro R820T tuner\n"), "R820T")
        self.assertEqual(recepteurs.tuner_de("Found Elonics E4000 tuner"), "E4000")
        self.assertEqual(recepteurs.plages_de("FC0012"), [(22_000_000, 948_600_000)])
        self.assertEqual(recepteurs.plages_de(None), recepteurs.PLAGE_DEFAUT)
        self.assertEqual(recepteurs.plages_de("R828D", "RTL-SDR Blog V4")[0][0], 500_000)


class Mesure(Base):
    def test_champ_complet_et_cibles(self):
        """Toutes les plages du tuner, en segments, plusieurs passes ; puis les capteurs."""
        segments = []

        def executer(args, **kw):
            if args[0] == "rtl_power":
                lo, hi, pas = (int(x) for x in args[args.index("-f") + 1].split(":"))
                segments.append((lo, hi))
                chemin = args[-1]
                with open(chemin, "w") as f:
                    n = int((hi - lo) / pas)
                    niveaux = [-40.0 + (25.0 if 118_000_000 <= lo + i * pas <= 137_000_000 and i % 50 == 0 else 0.0)
                               for i in range(n)]
                    f.write(f"2026-12-12, 10:00:00, {lo}, {hi}, {pas}, 1, " + ", ".join(map(str, niveaux)) + "\n")
                return subprocess.CompletedProcess(args, 0, "", "")
            if args[0] == "rtl_433":
                return subprocess.CompletedProcess(args, 0, '{"model": "LaCrosse-TX141", "id": 12}\n', "")
            raise AssertionError(args)
        res = recepteurs.mesurer(1, CIBLES, [(100_000_000, 500_000_000)], passes=2, executer=executer)
        self.assertIsNone(res["erreur"])
        self.assertEqual(len(segments), 8)                       # 4 segments de 100 MHz, 2 passes
        self.assertEqual(segments[0], (100_000_000, 200_000_000))
        self.assertGreater(res["cibles"]["aviation"]["force"], 5)
        self.assertLess(res["cibles"]["pmr446"]["force"], 1)
        self.assertFalse(res["cibles"]["uhf_haute"]["mesuree"])  # hors du champ capte
        self.assertEqual(res["trames"], {"433.92M": 1})           # 868,3 MHz hors de la plage
        self.assertTrue(res["apercu"])

    def test_cle_occupee(self):
        def executer(args, **kw):
            return subprocess.CompletedProcess(args, 1, "", "usb_claim_interface error -6")
        res = recepteurs.mesurer(0, CIBLES, [(100_000_000, 200_000_000)], executer=executer)
        self.assertEqual(res["erreur"], "cle_occupee")


class Conseil(Base):
    def test_comparaison_cible_par_cible(self):
        c = recepteurs.conseiller({"A": mesure({"aviation": 20, "pmr446": 4, "uhf_haute": None, "capteurs": 5}),
                                   "B": mesure({"aviation": 8, "pmr446": 12, "uhf_haute": 1, "capteurs": 5},
                                               {"433.92M": 4})}, CIBLES)
        self.assertEqual(c["A"]["aviation"], 5)
        self.assertEqual(c["B"]["aviation"], 1)      # 12 dB de retard : 4 niveaux de moins, 1 au moins
        self.assertEqual(c["B"]["pmr446"], 5)
        self.assertEqual(c["A"]["pmr446"], 3)        # 8 dB de retard : 2 niveaux de moins
        self.assertEqual(c["A"]["uhf_haute"], 0)     # hors du champ de A
        self.assertEqual(c["B"]["uhf_haute"], 3)     # personne n'entend rien : neutre
        self.assertEqual(c["B"]["capteurs"], 5)      # trames decodees
        self.assertEqual(c["A"]["capteurs"], 4)

    def test_non_pris_en_charge_zero(self):
        aviation = [c for c in CIBLES if c["nom"] == "aviation"]
        c = recepteurs.conseiller({"A": mesure({"aviation": 20}), "H": mesure({"aviation": 30})},
                                  aviation, prises={"A"})
        self.assertEqual(c["H"]["aviation"], 0)
        self.assertEqual(c["A"]["aviation"], 5)


class Attribution(Base):
    def test_equilibre_et_retrait(self):
        cles = [{"ident": i, "prise_en_charge": True} for i in "ABC"]
        cibles = [{"nom": str(n)} for n in range(12)]
        reg = {"cles": {i: {"niveaux": {c["nom"]: 5 for c in cibles}} for i in "ABC"}}
        for nb in (1, 2, 3):
            att = recepteurs.attribution(cles[:nb], reg, cibles)
            for i in "ABC"[:nb]:
                self.assertEqual(list(att.values()).count(i), 12 // nb)
        for n in range(6, 12):
            reg["cles"]["B"]["niveaux"][str(n)] = 0
        att = recepteurs.attribution(cles[:2], reg, cibles)
        self.assertEqual(list(att.values()).count("B"), 6)

    def test_conflit_entre_processus(self):
        import multiprocessing
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"NF_CLE": "A"}), mock.patch.object(
                recepteurs.chemins, "base", side_effect=lambda n: os.path.join(tmp, n)):
            ctx = multiprocessing.get_context("fork")
            def verifier(f, attendu):
                def enfant():
                    with recepteurs.reserver([recepteurs.canal(f)]) as libre:
                        if libre != attendu:
                            raise AssertionError((f, libre, attendu))
                proc = ctx.Process(target=enfant)
                proc.start()
                proc.join(3)
                self.assertEqual(proc.exitcode, 0)
            with recepteurs.reserver([recepteurs.canal(446000000)]) as libre:
                self.assertTrue(libre)
                verifier(446000100, False)
                verifier(446012500, True)
            verifier(446000100, True)

    def test_avant_toute_mesure_la_premiere_fait_tout(self):
        recepteurs.recenser()
        att = recepteurs.attribution(recepteurs.detecter(), {"cles": {}}, CIBLES)
        self.assertEqual(set(att.values()), {NOOELEC})

    def test_niveaux_puis_repli(self):
        self.mesurer_deux({"aviation": 20, "pmr446": 4, "uhf_haute": 2, "capteurs": 2},
                          {"aviation": 8, "pmr446": 12, "uhf_haute": 1, "capteurs": 2}, trames_r={"433.92M": 3})
        cles = recepteurs.detecter()
        att = recepteurs.attribution(cles, recepteurs.lire(), CIBLES)
        self.assertEqual(att["aviation"], NOOELEC)
        self.assertEqual(att["pmr446"], REALTEK)
        self.assertEqual(att["capteurs"], REALTEK)
        # la petite cle debranchee : tout revient a la Nooelec ou ses niveaux le permettent
        att = recepteurs.attribution(cles[:1], recepteurs.lire(), CIBLES)
        self.assertEqual(att["pmr446"], NOOELEC)
        # une cle en mesure ne tient rien
        recepteurs.marquer(NOOELEC, "mesure_en_cours")
        att = recepteurs.attribution(cles, recepteurs.lire(), CIBLES)
        self.assertEqual(att["aviation"], REALTEK)

    def test_niveau_zero_desactive(self):
        self.mesurer_deux({"aviation": 20}, {"aviation": 8})
        reg = recepteurs.lire()
        reg["cles"][NOOELEC]["niveaux"]["aviation"] = 0
        reg["cles"][REALTEK]["niveaux"]["aviation"] = 0
        self.assertIsNone(recepteurs.attribution(recepteurs.detecter(), reg, CIBLES)["aviation"])

    def test_valides_pas_ecrases_par_une_nouvelle_mesure(self):
        self.mesurer_deux({"aviation": 20}, {"aviation": 8})
        recepteurs.enregistrer_niveaux({REALTEK: {"aviation": 5}})
        recepteurs.noter_mesure(REALTEK, mesure({"aviation": 2}), CIBLES)
        self.assertEqual(recepteurs.lire()["cles"][REALTEK]["niveaux"]["aviation"], 5)
        self.assertEqual(recepteurs.lire()["cles"][REALTEK]["conseil"]["aviation"], 1)

    def test_cycle_par_cle(self):
        self.mesurer_deux({"aviation": 20, "pmr446": 4, "capteurs": 2},
                          {"aviation": 8, "pmr446": 12, "capteurs": 2}, trames_r={"433.92M": 3})
        with mock.patch.dict(os.environ, {"NF_CLE": REALTEK, "NF_RANG": "1"}):
            recepteurs._courant["t"] = 0.0
            self.assertEqual(recepteurs.d(), ["-d", "0"])
            self.assertTrue(recepteurs.a_moi("pmr446"))
            self.assertFalse(recepteurs.a_moi("aviation"))
            self.assertTrue(recepteurs.pour_frequence(446_100_000))
            self.assertFalse(recepteurs.pour_frequence(125_000_000))
            self.assertEqual(recepteurs.decaler(23456), 23656)
            self.assertEqual(recepteurs.duree("pmr446", 20), 30.0)   # niveau 5
        with mock.patch.dict(os.environ, {"NF_CLE": NOOELEC, "NF_RANG": "0"}):
            recepteurs._courant["t"] = 0.0
            self.assertEqual(recepteurs.d(), ["-d", "1"])
            self.assertEqual(recepteurs.index_texte(), "1")
        recepteurs._courant["t"] = 0.0
        self.assertTrue(recepteurs.a_moi("aviation"))   # hors cycle (console, outil) : tout

    def test_preload_pour_dec406(self):
        with mock.patch.dict(os.environ, {"NF_CLE": NOOELEC}), \
                mock.patch.object(recepteurs, "construire_shim", lambda: "/x/nf_rtl_index.so"):
            recepteurs._courant["t"] = 0.0
            env = recepteurs.env_preload({"PATH": "/bin"})
        self.assertEqual((env["LD_PRELOAD"], env["NF_RTL_INDEX"]), ("/x/nf_rtl_index.so", "1"))


class Restrictions(Base):
    def setUp(self):
        super().setUp()
        import restreint
        self.r = restreint
        for nom in ("REGLAGES", "CIBLES_PATH"):
            p = mock.patch.object(restreint, nom, os.path.join(self.dir, nom))
            self.patches.append(p)
            p.start()
        self.mesurer_deux({"aviation": 20, "pmr446": 4}, {"aviation": 8, "pmr446": 12})
        self.r.publish([("aviation", "Aviation", "bande"), ("pmr446", "446", "fenetre")])
        self.r.save(False, [])

    def dialogue(self, touches, ligne="restreint"):
        import restreint_cmd
        dit = []
        with mock.patch.dict(sys.modules, {"voix": mock.Mock()}), mock.patch.object(
                restreint_cmd.conseils, "intro", return_value="Mode restreint"):
            fin = restreint_cmd.run(ligne, iter(touches), dit.append, lambda t: None)
        return dit, fin

    def test_tab_et_annulation(self):
        dit, fin = self.dialogue([" ", "\t", "\x1b[B", " ", "\x1b[Z", "\r"])
        self.assertIn("Antenne 2", dit[2])
        self.assertIn("Antenne 1", dit[-1])
        avant = self.r.load(True)
        self.assertEqual(avant["antennes"], {NOOELEC: ["aviation"], REALTEK: ["pmr446"]})
        self.dialogue(["t", "\x1b"])
        self.assertEqual(self.r.load(True), avant)
        self.dialogue(["t", "\r"])
        self.assertEqual(self.r.load(True)["antennes"], {NOOELEC: [], REALTEK: ["pmr446"]})
        self.dialogue([], "restreint arret")
        self.assertFalse(self.r.actif())
        self.assertEqual(self.r.load()["antennes"][REALTEK], ["pmr446"])

    def test_inverse_et_cible_partagee(self):
        self.r.save(True, [], {NOOELEC: ["pmr446"], REALTEK: ["aviation"]})
        etat = recepteurs.courant(force=True)
        self.assertEqual(etat["veille"]["pmr446"], NOOELEC)
        self.assertEqual(etat["veille"]["aviation"], REALTEK)
        self.assertEqual(etat["att"]["aviation"], NOOELEC)
        self.r.save(True, [], {NOOELEC: [], REALTEK: ["aviation"]})
        self.assertEqual(recepteurs.courant(force=True)["veille"]["aviation"], REALTEK)
        self.r.save(True, [], {NOOELEC: ["aviation"], REALTEK: ["aviation"]})
        recepteurs.courant(force=True)
        visites = []
        for i in [NOOELEC, REALTEK]:
            with mock.patch.dict(os.environ, {"NF_CLE": i}):
                visites.append(recepteurs.en_veille("aviation"))
                self.assertTrue(self.r.exclu("pmr446"))
        self.assertEqual(sum(visites), 1)

    def test_ancien_format_et_alerte(self):
        import alerte_avion
        self.r.save(True, ["stations"])
        self.assertFalse(self.r.exclu("stations_nfm", REALTEK))
        self.assertTrue(self.r.exclu("actives_nfm", REALTEK))
        self.r.save(True, [], {REALTEK: ["relais"], NOOELEC: ["actives"]})
        avant = self.r.load(True)
        with mock.patch.object(alerte_avion, "_etat", {"avant": {"restreint": avant}}), mock.patch.object(
                alerte_avion, "_sauver"):
            self.r.save(True, ["aviation"])
            alerte_avion._relacher()
        self.assertEqual(self.r.load(True), avant)

    def test_revisites_par_cle(self):
        self.r.save(True, [], {NOOELEC: ["actives"], REALTEK: ["stations"]})
        recepteurs.courant(force=True)
        for i in [NOOELEC, REALTEK]:
            with mock.patch.dict(os.environ, {"NF_CLE": i}):
                self.assertEqual(recepteurs.revisite(446100000, "stations_nfm"), i == REALTEK)
                self.assertEqual(recepteurs.revisite(446100000, "actives_nfm"), i == NOOELEC)
                self.assertFalse(recepteurs.revisite(446100000, "relais_2m"))

    def test_tempo_commun_et_donnees_filtrees(self):
        import attention, tempo
        for vitesse in tempo.ORDRE:
            valeurs = []
            for i in (NOOELEC, REALTEK):
                with mock.patch.dict(os.environ, {"NF_CLE": i}), mock.patch(
                        "reglages.get", return_value={"mode": vitesse}), mock.patch.object(
                        attention, "_disabled", return_value=False), mock.patch.object(
                        attention, "_load", return_value={}), mock.patch.object(
                        attention, "air_context", return_value={}), mock.patch.object(
                        attention, "pressure", return_value=(0, 0, 0)):
                    self.assertEqual(tempo.courant(fresh=True), vitesse)
                    plan = attention.plan_cycle([], [], autorise=lambda n: n == "aprs")
                    self.assertEqual([x[2] for x in plan], ["aprs"])
                    valeurs.append((tempo.sonde(10), plan[0][3]))
            self.assertEqual(valeurs[0], valeurs[1])


class Console(Base):
    def run_console(self, touches):
        import antennes_cmd
        dit = []
        fin = antennes_cmd.run("antennes", iter(touches), dit.append, lambda t: None)
        return dit, fin

    def test_cle_en_mesure_pas_montree(self):
        recepteurs.recenser()
        recepteurs.noter_mesure(NOOELEC, mesure({"aviation": 20}), CIBLES)
        dit, fin = self.run_console(["\t", "\x1b"])
        self.assertIn("1 clé radio.", dit[0])
        self.assertIn("1 clé en cours de mesure", dit[0])
        self.assertIn("Une seule clé.", dit[1])
        self.assertEqual(fin, "Annulé, rien n'a changé.")

    def test_reglage_complet(self):
        self.mesurer_deux({"aviation": 20, "pmr446": 4, "uhf_haute": 2, "capteurs": 2},
                          {"aviation": 8, "pmr446": 12, "uhf_haute": 1, "capteurs": 2})
        idx = [c["nom"] for c in CIBLES].index("pmr446")
        touches = ["\x1b[B"] * idx + ["\x1b[D", "\x1b[D", "\t", "\x1b[C", "\x1b[C", "\x1b[C", "c", "\x1b[Z", "\r"]
        dit, fin = self.run_console(touches)
        self.assertIn("2 clés radio.", dit[0])
        self.assertIn("Nooelec NESDR SMArt v5 : écoute", dit[0])
        self.assertIn("446 civil, niveau 3. Écoutée par Realtek générique.", dit[idx])
        self.assertIn("446 civil, niveau 1.", dit[idx + 2])
        self.assertTrue(dit[idx + 3].startswith("Realtek générique : écoute"))   # Tab
        self.assertIn("Niveau au bout.", dit[idx + 4])                               # deja a 5
        self.assertIn("Niveau conseillé : 5. Cette clé entend 12 décibels", dit[idx + 7])
        self.assertTrue(dit[idx + 8].startswith("Nooelec"))                          # Maj+Tab
        self.assertEqual(fin, "Configuration validée. Le scanner la prend en compte dans quelques secondes.")
        fiches = recepteurs.lire()["cles"]
        self.assertEqual(fiches[NOOELEC]["niveaux"]["pmr446"], 1)
        self.assertTrue(fiches[NOOELEC]["valide"])

    def test_reanalyser(self):
        import antennes_cmd
        self.mesurer_deux({"aviation": 20}, {"aviation": 8})
        self.assertEqual(recepteurs.a_mesurer(), [])
        texte = antennes_cmd.reanalyser()
        self.assertTrue(texte.startswith("Nouvelle mesure de 2 clés radio demandée."), texte)
        self.assertIn("environ 20 minutes", texte)
        self.assertEqual(recepteurs.a_mesurer(), [NOOELEC, REALTEK])
        # niveaux valides gardes, la mesure ne met a jour que les conseils
        self.assertEqual(antennes_cmd.run("antennes mesure", iter([]), print, print), texte)

    def test_echap_annule(self):
        self.mesurer_deux({"aviation": 20}, {"aviation": 8})
        avant = recepteurs.lire()["cles"][NOOELEC]["niveaux"]
        self.run_console(["\x1b[D", "\x1b[D", "\x1b"])
        self.assertEqual(recepteurs.lire()["cles"][NOOELEC]["niveaux"], avant)


if __name__ == "__main__":
    unittest.main()
