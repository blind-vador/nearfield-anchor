"""Plusieurs cles radio, chacune ses cibles (2026-12-12).

Jusqu'ici tout nearfield supposait UNE cle RTL-SDR et ouvrait l'index 0. Le
2026-12-07 une seconde cle (petite antenne) est arrivee a cote de la Nooelec de
la discone et a pris l'index 0 : le balayage est passe en silence sur la petite
antenne. L'index depend de l'ordre d'enumeration USB.

Le scanner est distribue : rien ici ne suppose un modele de cle ni d'antenne.

Cles : reconnues par leur IDENTIFIANT (numero de serie USB). Un numero commun a
des milliers de cles generiques ("00000001", vide...) ou en double sur ce Pi ne
distingue rien : la cle recoit un identifiant unique "NFxxxxxx" ecrit dans sa
memoire (rtl_eeprom -s), puis elle est re-enumeree (usb-repare). Sans memoire
inscriptible : identifiant tire du port USB ("usb-1-1.4"), qui tient tant que
la cle reste sur ce port.
Familles : toutes les cles de la famille RTL2832 (liste de librtlsdr) sont
prises en charge, quel que soit leur tuner (plage lue a la mesure). Les autres
recepteurs connus (HackRF, Airspy, SDRplay, Pluto...) sont reconnus et dits,
mais les decodeurs du scanner (rtl_fm, rtl_433, RTLSDR-Airband...) ne savent
pas encore les ouvrir : niveau 0 partout.

Mesure (idee de l'utilisateur) : toute cle nouvelle est mesuree sur TOUT le
champ que son tuner capte (passes rtl_power de bout en bout, a 25 kHz, refaites
MESURE_PASSES fois pour attraper ce qui emet par intermittence), plus une ecoute
des capteurs 433 et 868 MHz (la vraie preuve : la FM entre meme par le cable
USB, cf. lib/mesure_antenne.py). Pour chaque cible du scanner (lib/cibles.py) :
plancher, force (moyenne des 5 % de points les plus hauts au-dessus du plancher)
et occupation. Le CONSEIL de 0 a 5 compare les cles entre elles, cible par cible.

Niveaux : par cle et par cible, de 0 (desactive) a 5 (maximal), regles dans la
commande "antennes" (conseil d'une touche, Entree valide, Echap annule). Une
cible est confiee a une seule cle compatible selon la charge. Le niveau regle aussi
son temps d'ecoute (DUREE_NIVEAU). Mesure terminee : la cle nouvelle prend les
niveaux conseilles, en attendant que l'utilisateur les valide ou les change.
Repli : une cle absente ou en mesure ne tient plus rien, ses cibles passent a
la suivante ; aucune cle mesuree : la premiere cle prise en charge fait tout,
comme avant.

Execution : radio_watch lance un CYCLE PAR CLE (processus, variable NF_CLE = son
identifiant, NF_RANG = son rang pour decaler les ports locaux). Chaque cycle ne
programme que ses cibles. Les demandes de la console sans cible (mesure
d'antenne, bulletin meteo...) vont a la cle PRINCIPALE (celle qui tient le plus
de cibles).

Index : on ne passe JAMAIS l'identifiant a "-d". librtlsdr lit "-d" d'abord
comme un nombre (strtol, base 0) : "00000001" devient l'index 1 en octal.
L'index courant est lu dans la liste que donne rtl_test. Les programmes qui
ouvrent la cle eux-memes sans choix d'index (dec406, welle-cli) recoivent
LD_PRELOAD=nf_rtl_index.so et NF_RTL_INDEX (tools/nf_rtl_index.c).
"""
import chemins
import contextlib
import fcntl
import json
import os
import re
import secrets
import statistics
import subprocess
import tempfile
import threading
import time

SYS = "/sys/bus/usb/devices"
RECEPTEURS = chemins.base("recepteurs.json")
MESURES_DIR = chemins.base("mesures_cles")
VERROU = "/tmp/recepteurs.lock"
RTL_TEST_SEC = 5
LIGNE_RTL_TEST = re.compile(r"^\s*(\d+):\s*(.*?),\s*(.*?),\s*SN:\s*(\S*)\s*$")
NIVEAU_MAX = 5
NIVEAU_DEFAUT = 3            # avant toute mesure, la cle qui fait tout
DUREE_NIVEAU = {1: 0.5, 2: 0.75, 3: 1.0, 4: 1.25, 5: 1.5}
RELIRE_SEC = 5.0
SHIM_SOURCE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "nf_rtl_index.c")
SHIM = chemins.base("bin/nf_rtl_index.so")
USB_REPARE = ["sudo", "-n", "/usr/local/sbin/usb-repare", "reinit"]

# Famille RTL2832 : liste des appareils connus de librtlsdr (librtlsdr.c, known_devices).
RTL_IDS = {
    ("0bda", "2832"), ("0bda", "2838"), ("0413", "6680"), ("0413", "6f0f"), ("0458", "707f"),
    ("0ccd", "00a9"), ("0ccd", "00b3"), ("0ccd", "00b4"), ("0ccd", "00b5"), ("0ccd", "00b7"),
    ("0ccd", "00b8"), ("0ccd", "00b9"), ("0ccd", "00c0"), ("0ccd", "00c6"), ("0ccd", "00d3"),
    ("0ccd", "00d7"), ("0ccd", "00e0"), ("1554", "5020"), ("15f4", "0131"), ("15f4", "0133"),
    ("185b", "0620"), ("185b", "0650"), ("185b", "0680"), ("1b80", "d393"), ("1b80", "d394"),
    ("1b80", "d395"), ("1b80", "d397"), ("1b80", "d398"), ("1b80", "d39d"), ("1b80", "d3a4"),
    ("1b80", "d3a8"), ("1b80", "d3af"), ("1b80", "d3b0"), ("1d19", "1101"), ("1d19", "1102"),
    ("1d19", "1103"), ("1d19", "1104"), ("1f4d", "a803"), ("1f4d", "b803"), ("1f4d", "c803"),
    ("1f4d", "d286"), ("1f4d", "d803"),
}
# Autres recepteurs : reconnus, dits, pas encore ouverts par les decodeurs.
AUTRES = {
    ("1d50", "6089"): "HackRF", ("1d50", "cc15"): "HackRF (rad1o)", ("1d50", "60a1"): "Airspy",
    ("03eb", "800c"): "Airspy HF+", ("1df7", "2500"): "SDRplay", ("1df7", "3000"): "SDRplay",
    ("1df7", "3010"): "SDRplay", ("1df7", "3020"): "SDRplay", ("1df7", "3030"): "SDRplay",
    ("1df7", "3050"): "SDRplay", ("0456", "b673"): "ADALM-Pluto", ("0456", "b672"): "ADALM-Pluto",
    ("1d50", "6108"): "LimeSDR", ("04d8", "fb56"): "FUNcube Dongle", ("04d8", "fb31"): "FUNcube Dongle Pro+",
}
SERIES_COMMUNES = {"", "0", "1", "00000000", "00000001", "000000000001", "0000000000000001"}

# Plages des tuners (Hz). Inconnu : la plage du R820T, la plus repandue.
TUNERS = {
    "R820T": [(24_000_000, 1_766_000_000)], "R828D": [(24_000_000, 1_766_000_000)],
    "E4000": [(52_000_000, 1_100_000_000), (1_250_000_000, 2_200_000_000)],
    "FC0012": [(22_000_000, 948_600_000)], "FC0013": [(22_000_000, 1_100_000_000)],
    "FC2580": [(146_000_000, 308_000_000), (438_000_000, 924_000_000)],
}
PLAGE_DEFAUT = [(24_000_000, 1_766_000_000)]

# Mesure
MESURE_PAS_HZ = 25_000
MESURE_SEGMENT_HZ = 100_000_000
MESURE_PASSES = 3
MESURE_SEGMENT_SEC = 90
MESURE_CAPTEURS_SEC = 60        # par frequence (433,92 et 868,3)
VOISINAGE_HZ = 2_000_000        # bruit de fond lu aussi autour d'une cible etroite
FORCE_PART = 0.05
OCCUPE_DB = 6.0
APERCU_PAS_HZ = 1_000_000       # spectre garde : un point par MHz
ECART_NIVEAU_DB = 3.0           # 3 dB de moins que la meilleure cle : un niveau de moins
RIEN_ENTENDU_DB = 3.0           # personne au-dessus : niveau neutre pour tous


# --- cles branchees ------------------------------------------------------------------------

def _lire_sys(dossier, nom):
    try:
        with open(os.path.join(dossier, nom), errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def detecter(sys_dir=None):
    """Recepteurs branches, par chemin USB : [{"ident", "serie", "famille", "prise_en_charge",
    "fabricant", "produit", "usb", "devnum", "commune"}]."""
    sys_dir = sys_dir or SYS
    try:
        noms = sorted(os.listdir(sys_dir))
    except OSError:
        return []
    cles = []
    for nom in noms:
        if ":" in nom:
            continue
        d = os.path.join(sys_dir, nom)
        ids = (_lire_sys(d, "idVendor"), _lire_sys(d, "idProduct"))
        if ids in RTL_IDS:
            famille, prise = "RTL2832", True
        elif ids in AUTRES:
            famille, prise = AUTRES[ids], False
        else:
            continue
        cles.append({"serie": _lire_sys(d, "serial"), "famille": famille, "prise_en_charge": prise,
                     "fabricant": _lire_sys(d, "manufacturer"), "produit": _lire_sys(d, "product"),
                     "usb": nom, "devnum": _lire_sys(d, "devnum")})
    series = [c["serie"] for c in cles]
    attente = _en_attente() if cles else {}
    for c in cles:
        c["commune"] = c["serie"].strip() in SERIES_COMMUNES or series.count(c["serie"]) > 1
        c["ident"] = f"usb-{c['usb']}" if c["commune"] else c["serie"]
        # Identifiant ecrit dans la cle, pas encore relu : la puce ne relit sa
        # memoire qu'a la mise sous tension (un reset USB ne suffit pas). Meme
        # port, meme numero d'appareil, ancien numero : c'est elle.
        nouveau = attente.get((c["usb"], c["devnum"], c["serie"]))
        if c["commune"] and nouveau:
            c.update(ident=nouveau, commune=False)
    return cles


def _en_attente():
    """{(usb, devnum, ancien numero): identifiant ecrit} d'apres le registre."""
    vus = {}
    for ident, fiche in _lire()["cles"].items():
        a = fiche.get("attente")
        if isinstance(a, dict):
            vus[(a.get("usb"), a.get("devnum"), a.get("serie"))] = ident
    return vus


def lire_liste_rtl(texte):
    """Sortie de rtl_test -> {index: serie}."""
    vus = {}
    for ligne in texte.splitlines():
        m = LIGNE_RTL_TEST.match(ligne)
        if m:
            vus[int(m.group(1))] = m.group(4)
    return vus


_cache = {"signature": None, "liste": {}}
_cache_verrou = threading.Lock()


def _liste_rtl():
    """{index: serie} d'apres librtlsdr (rtl_test liste les cles sans les ouvrir,
    puis s'arrete : aucune ne porte ce nom)."""
    try:
        r = subprocess.run(["rtl_test", "-d", "aucune-cle-de-ce-nom"], capture_output=True, text=True,
                           errors="replace", timeout=RTL_TEST_SEC)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    return lire_liste_rtl(r.stdout + "\n" + r.stderr)


def _ordre_usb(c):
    bus = c["usb"].split("-")[0]
    return (int(bus) if bus.isdigit() else 0, int(c["devnum"]) if str(c["devnum"]).isdigit() else 0)


def index_de(ident, cles=None, lister=None):
    """Index librtlsdr courant de la cle, ou None. La liste de rtl_test est relue
    quand les cles branchees changent. Numero en double (cle sans memoire
    inscriptible) : les index de ce numero suivent l'ordre (bus, appareil) USB,
    celui dans lequel libusb les enumere sous Linux."""
    cles = detecter() if cles is None else cles
    signature = tuple(sorted((c["usb"], c["devnum"], c["serie"]) for c in cles))
    with _cache_verrou:
        if signature != _cache["signature"]:
            _cache.update(signature=signature, liste=(lister or _liste_rtl)())
        liste = _cache["liste"]
    cle = next((c for c in cles if c["ident"] == ident), None)
    if cle is None or not cle["prise_en_charge"]:
        return None
    meme = sorted((c for c in cles if c["prise_en_charge"] and c["serie"] == cle["serie"]), key=_ordre_usb)
    index = sorted(i for i, s in liste.items() if s == cle["serie"])
    rang_ = meme.index(cle)
    return index[rang_] if rang_ < len(index) else None


# --- registre ---------------------------------------------------------------------------------

def _lire():
    try:
        with open(RECEPTEURS, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data.setdefault("cles", {})
            return data
    except (OSError, ValueError):
        pass
    return {"cles": {}}


def _ecrire(data):
    os.makedirs(os.path.dirname(RECEPTEURS), exist_ok=True)
    tmp = f"{RECEPTEURS}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, RECEPTEURS)


@contextlib.contextmanager
def modifier():
    """Le registre, a modifier sur place, ecrit a la sortie (verrou partage)."""
    with open(VERROU, "a") as verrou:
        fcntl.flock(verrou, fcntl.LOCK_EX)
        data = _lire()
        yield data
        _ecrire(data)


def lire():
    return _lire()


def nom_parle(ident, fiche=None):
    fiche = fiche if fiche is not None else _lire()["cles"].get(ident, {})
    produit = fiche.get("produit") or ""
    if re.fullmatch(r"[A-Z0-9_-]{8,}", produit):
        produit = "générique"   # "RTL2838UHIDIR" : epele lettre a lettre par la voix
    nom = fiche.get("nom") or " ".join(x for x in (fiche.get("fabricant"), produit) if x) \
        or fiche.get("famille") or "clé radio"
    antenne = fiche.get("antenne")
    return f"{nom}, {antenne}" if antenne else nom


def designation(ident):
    return f"{nom_parle(ident)}, numéro {' '.join(ident)}. " if ident else ""


def recenser(cles=None, maintenant=None):
    """Note les recepteurs branches au registre ; un jamais vu passe "a_mesurer"
    (ou "non_pris_en_charge"). Rend la liste des identifiants nouveaux."""
    cles = detecter() if cles is None else cles
    maintenant = maintenant or time.time()
    nouvelles = []
    with modifier() as data:
        for c in cles:
            fiche = data["cles"].get(c["ident"])
            if fiche is None:
                fiche = data["cles"][c["ident"]] = {
                    "etat": "a_mesurer" if c["prise_en_charge"] else "non_pris_en_charge", "niveaux": {}}
                nouvelles.append(c["ident"])
            fiche.update(serie=c["serie"], famille=c["famille"], fabricant=c["fabricant"], produit=c["produit"],
                         usb=c["usb"], vu=round(maintenant), commune=c["commune"])
            if c["serie"] == c["ident"]:
                fiche.pop("attente", None)   # rebranchee : elle montre son identifiant
    return nouvelles


# --- identifiant unique dans la memoire de la cle ---------------------------------------------

def nouvel_identifiant():
    return "NF" + secrets.token_hex(3).upper()


def ecrire_identifiant(index, usb, identifiant=None, executer=subprocess.run):
    """Ecrit un numero de serie unique dans la memoire de la cle (la cle doit etre
    libre), puis la fait re-enumerer pour que le noyau et librtlsdr le relisent.
    Rend le nouvel identifiant, ou None si la cle ne l'a pas pris."""
    identifiant = identifiant or nouvel_identifiant()
    try:
        r = executer(["rtl_eeprom", "-d", str(index), "-s", identifiant], input="y\n",
                     capture_output=True, text=True, errors="replace", timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"[recepteurs] rtl_eeprom : {exc!r}", flush=True)
        return None
    sortie = (r.stdout or "") + (r.stderr or "")
    if r.returncode != 0 or "rror" in sortie:
        print(f"[recepteurs] rtl_eeprom n'a pas ecrit ({r.returncode}) : {sortie.strip()[-200:]}", flush=True)
        return None
    try:
        executer(USB_REPARE + [usb], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return identifiant


def renommer_ident(ancien, nouveau, cle=None):
    """La cle a change d'identifiant (numero ecrit) : sa fiche suit. Tant que la
    cle n'a pas ete rebranchee, elle montre encore son ancien numero : la fiche
    garde son port et son numero d'appareil pour la reconnaitre (detecter)."""
    with modifier() as data:
        if ancien in data["cles"]:
            fiche = data["cles"].pop(ancien)
            fiche["ancien_ident"] = ancien
            if cle:
                fiche["attente"] = {"usb": cle["usb"], "devnum": cle["devnum"], "serie": cle["serie"]}
            data["cles"][nouveau] = dict(data["cles"].get(nouveau, {}), **fiche)


# --- tuner et plage ----------------------------------------------------------------------------

def tuner_de(texte):
    """Sortie de rtl_eeprom / rtl_test -> nom de tuner connu, ou None."""
    plat = texte.replace(" ", "")
    for nom in TUNERS:
        if nom in plat:
            return nom
    m = re.search(r"Found ([^\n]*?) tuner", texte)
    return m.group(1).strip() if m else None


def sonder_tuner(index):
    try:
        r = subprocess.run(["rtl_eeprom", "-d", str(index)], capture_output=True, text=True,
                           errors="replace", timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return tuner_de(r.stdout + r.stderr)


def plages_de(tuner, produit=""):
    plages = list(TUNERS.get(tuner, PLAGE_DEFAUT))
    if "Blog V4" in (produit or ""):   # convertisseur HF integre
        plages[0] = (500_000, plages[0][1])
    return plages


# --- mesure du champ ---------------------------------------------------------------------------

def _segments(plages, pas=MESURE_SEGMENT_HZ):
    for lo, hi in plages:
        f = lo
        while f < hi:
            yield f, min(f + pas, hi)
            f += pas


def lire_csv(chemin, garde_dc=3):
    rows = []
    with open(chemin, errors="replace") as f:
        for line in f:
            champs = line.strip().split(",")
            if len(champs) >= 7:
                rows.append(champs)
    garde = len({(r[2], r[3]) for r in rows}) > 1
    bins = []
    for champs in rows:
        lo, hi, st = float(champs[2]), float(champs[3]), float(champs[4])
        centre = (lo + hi) / 2
        for i, brut in enumerate(champs[6:]):
            try:
                db = float(brut)
            except ValueError:
                continue
            freq = lo + i * st
            if db != db or (garde and abs(freq - centre) <= st * garde_dc):
                continue   # NaN ou pic DC du dongle
            bins.append((freq, db))
    return bins


def _passe_rtl_power(index, lo, hi, pas=MESURE_PAS_HZ, executer=subprocess.run):
    """([(freq, dB)], None) d'une passe rtl_power, ou (None, erreur)."""
    fd, chemin = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    try:
        r = executer(["rtl_power", "-d", str(index), "-f", f"{int(lo)}:{int(hi)}:{int(pas)}", "-i", "1", "-1", chemin],
                     capture_output=True, text=True, errors="replace", timeout=MESURE_SEGMENT_SEC)
        if r.returncode != 0:
            err = r.stderr or ""
            if "usb_claim_interface" in err or "Failed to open" in err:
                return None, "cle_occupee"
            return None, "rtl_power"
        return lire_csv(chemin), None
    except subprocess.TimeoutExpired:
        return None, "delai"
    finally:
        try:
            os.remove(chemin)
        except OSError:
            pass


def _ecoute_capteurs(index, freq, sec=MESURE_CAPTEURS_SEC, executer=subprocess.run):
    """Trames de capteurs decodees sur freq ("433.92M") : [(modele, id)], ou None."""
    try:
        r = executer(["rtl_433", "-d", str(index), "-f", freq, "-F", "json", "-T", str(int(sec))],
                     capture_output=True, text=True, errors="replace", timeout=sec + 30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    trames = []
    for ligne in (r.stdout or "").splitlines():
        try:
            d = json.loads(ligne)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("model"):
            trames.append((d["model"], d.get("id")))
    return trames


def _percentile(valeurs, pct):
    s = sorted(valeurs)
    return s[min(int(len(s) * pct / 100), len(s) - 1)] if s else None


def statistiques_cible(cible, mediane, maximum):
    """mediane, maximum : {freq: dB} sur toutes les passes. -> {plancher, force,
    occupation, mesuree} pour la cible, ou {"mesuree": False} hors du champ capte."""
    dedans, autour = [], []
    for lo, hi in cible["plages"]:
        for f, db in mediane.items():
            if lo - VOISINAGE_HZ <= f <= hi + VOISINAGE_HZ:
                autour.append(db)
                if lo <= f <= hi:
                    dedans.append(f)
    if not dedans:
        return {"mesuree": False}
    plancher = _percentile(autour, 20)
    hauts = sorted((maximum[f] - plancher for f in dedans), reverse=True)
    n = max(1, int(len(hauts) * FORCE_PART))
    return {"mesuree": True, "plancher": round(plancher, 1), "force": round(sum(hauts[:n]) / n, 1),
            "occupation": round(sum(1 for h in hauts if h >= OCCUPE_DB) / len(hauts), 3)}


def mesurer(index, cibles, plages, passes=MESURE_PASSES, executer=subprocess.run, avancee=None):
    """Mesure complete d'une cle libre : tout le champ de son tuner, plusieurs
    passes, puis les capteurs. Rend {"t", "duree", "erreur", "cibles": {nom: stats},
    "apercu": [[MHz, plancher, max]], "trames": {freq: n}}."""
    debut = time.time()
    par_bin, maximum = {}, {}
    erreur = None
    for p in range(passes):
        for lo, hi in _segments(plages):
            bins, err = _passe_rtl_power(index, lo, hi, executer=executer)
            if bins is None:
                if err == "cle_occupee":
                    erreur = err
                    break
                continue
            for f, db in bins:
                k = round(f / MESURE_PAS_HZ) * MESURE_PAS_HZ
                par_bin.setdefault(k, []).append(db)
                maximum[k] = max(db, maximum.get(k, db))
        if erreur:
            break
        if avancee:
            avancee(p + 1, passes)
    res = {"t": round(debut), "erreur": erreur, "plages": [list(p) for p in plages]}
    if erreur or not maximum:
        res["erreur"] = erreur or "rien"
        res["duree"] = round(time.time() - debut)
        return res
    mediane = {f: statistics.median(v) for f, v in par_bin.items()}
    res["cibles"] = {c["nom"]: statistiques_cible(c, mediane, maximum) for c in cibles}
    trames = {}
    for freq in ("433.92M", "868.3M"):
        hz = float(freq[:-1]) * 1e6
        if any(lo <= hz <= hi for lo, hi in plages):
            t = _ecoute_capteurs(index, freq, executer=executer)
            trames[freq] = None if t is None else len(t)
    res["trames"] = trames
    apercu = {}
    for f, db in mediane.items():
        a = apercu.setdefault(int(f // APERCU_PAS_HZ), [[], -999.0])
        a[0].append(db)
        a[1] = max(a[1], maximum[f])
    res["apercu"] = [[k, round(_percentile(v[0], 20), 1), round(v[1], 1)] for k, v in sorted(apercu.items())]
    res["duree"] = round(time.time() - debut)
    return res


# --- conseil et niveaux ------------------------------------------------------------------------

def score_cible(stats, nom=None, trames=None):
    """Ce que la cle entend sur une cible (dB au-dessus de son propre bruit de
    fond : comparable d'une cle a l'autre, quel que soit leur gain)."""
    if not stats or not stats.get("mesuree"):
        return None
    score = stats["force"] + 10.0 * stats.get("occupation", 0.0)
    if nom in ("capteurs", "lora") and trames:
        score += 3.0 * sum(1 for n in trames.values() if n)
    return score


def conseiller(mesures, cibles, prises=None):
    """mesures {ident: resultat de mesurer} -> {ident: {cible: niveau 0-5}}.
    Hors du champ du tuner, ou recepteur non pris en charge : 0. Sinon, la
    meilleure cle sur la cible a 5, les autres un niveau de moins par
    ECART_NIVEAU_DB de retard (1 au moins) ; personne n'entend rien : niveau
    neutre pour toutes."""
    prises = set(mesures) if prises is None else prises
    conseil = {ident: {} for ident in mesures}
    for c in cibles:
        scores = {}
        for ident, m in mesures.items():
            s = score_cible((m.get("cibles") or {}).get(c["nom"]), c["nom"], m.get("trames"))
            if s is not None and ident in prises:
                scores[ident] = s
        meilleur = max(scores.values()) if scores else None
        for ident in mesures:
            if ident not in scores:
                conseil[ident][c["nom"]] = 0
            elif meilleur < RIEN_ENTENDU_DB:
                conseil[ident][c["nom"]] = NIVEAU_DEFAUT
            else:
                retard = (meilleur - scores[ident]) / ECART_NIVEAU_DB
                conseil[ident][c["nom"]] = max(1, NIVEAU_MAX - int(retard))
    return conseil


def _fichier(ident):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", ident)


def charger_mesure(ident):
    try:
        with open(os.path.join(MESURES_DIR, f"{_fichier(ident)}.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def noter_mesure(ident, res, cibles):
    """Range la mesure d'une cle et recalcule les conseils de toutes les cles
    mesurees. Toute cle dont l'utilisateur n'a jamais valide les niveaux suit ses
    conseils (ils changent quand une autre cle est mesuree). Rend True si la
    mesure est bonne."""
    with modifier() as data:
        fiche = data["cles"].setdefault(ident, {"niveaux": {}})
        if res.get("erreur"):
            fiche["etat"], fiche["derniere_erreur"] = "a_mesurer", res["erreur"]
            return False
        os.makedirs(MESURES_DIR, exist_ok=True)
        with open(os.path.join(MESURES_DIR, f"{_fichier(ident)}.json"), "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False)
        fiche.update(etat="mesuree", mesure_t=res["t"], plages=res.get("plages"), a_montrer=True)
        mesures = {i: charger_mesure(i) for i, f in data["cles"].items() if f.get("mesure_t")}
        mesures = {i: m for i, m in mesures.items() if m}
        prises = {i for i, f in data["cles"].items() if f.get("etat") != "non_pris_en_charge"}
        for i, niveaux in conseiller(mesures, cibles, prises).items():
            data["cles"][i]["conseil"] = niveaux
            if not data["cles"][i].get("valide"):
                data["cles"][i]["niveaux"] = dict(niveaux)
    return True


def a_mesurer(cles=None):
    data = _lire()
    cles = detecter() if cles is None else cles
    return [c["ident"] for c in cles if c["prise_en_charge"]
            and data["cles"].get(c["ident"], {}).get("etat") in ("a_mesurer", "mesure_en_cours")]


def marquer(ident, etat):
    with modifier() as data:
        data["cles"].setdefault(ident, {"niveaux": {}})["etat"] = etat


def remesurer(idents=None):
    with modifier() as data:
        for i in idents or list(data["cles"]):
            if i in data["cles"] and data["cles"][i].get("etat") != "non_pris_en_charge":
                data["cles"][i]["etat"] = "a_mesurer"


def enregistrer_niveaux(niveaux_par_cle):
    """Console (Entree) : {ident: {cible: niveau}} valides tels quels."""
    with modifier() as data:
        for ident, niveaux in niveaux_par_cle.items():
            f = data["cles"].setdefault(ident, {})
            f["niveaux"] = {c: max(0, min(NIVEAU_MAX, int(n))) for c, n in niveaux.items()}
            f["valide"] = True
            f["a_montrer"] = False


def nommer(ident, antenne):
    with modifier() as data:
        data["cles"].setdefault(ident, {"niveaux": {}})["antenne"] = antenne


# --- attribution des cibles --------------------------------------------------------------------

def utilisables(cles, registre):
    fiches = registre.get("cles", {})
    return [c["ident"] for c in cles if c["prise_en_charge"]
            and fiches.get(c["ident"], {}).get("etat") not in ("mesure_en_cours", "non_pris_en_charge")]


def attribution(cles, registre, cibles, restrictions=None):
    """Affecter les cibles exclusives avant de repartir les cibles partagees."""
    fiches = registre.get("cles", {})
    utiles = utilisables(cles, registre)
    if not utiles:
        return {c["nom"]: None for c in cibles}
    if not any(fiches.get(i, {}).get("niveaux") for i in utiles):
        if not restrictions or not restrictions.get("actif"):
            return {c["nom"]: utiles[0] for c in cibles}
        import restreint
        return {c["nom"]: next(iter(restreint.eligibles(restrictions, c["nom"], utiles)), None)
                for c in cibles}
    charge = dict.fromkeys(utiles, 0)
    att = dict.fromkeys(c["nom"] for c in cibles)
    options = {n: [i for i in utiles if (fiches.get(i, {}).get("niveaux") or {}).get(n, 0) > 0]
               for n in att}
    if restrictions and restrictions.get("actif"):
        import restreint
        options = {n: restreint.eligibles(restrictions, n, ids) for n, ids in options.items()}
    # Une preference d'un niveau vaut deux cibles de charge. Le niveau zero
    # reste une exclusion absolue. Un calcul deterministe dans chaque cycle.
    for nom in sorted(att, key=lambda n: len(options[n])):
        if not options[nom]:
            continue

        def cout(i):
            niveau = fiches[i]["niveaux"][nom]
            conseil = (fiches[i].get("conseil") or {}).get(nom, 0)
            return charge[i] - 2 * niveau, -niveau, -conseil, utiles.index(i)

        ident = min(options[nom], key=cout)
        charge[ident] += 1
        att[nom] = ident
    return att


@contextlib.contextmanager
def reserver(plages):
    """Verrous POSIX par intervalle en Hz, sans attente ni etat apres un crash.
    Une seule reservation par processus a la fois. Fermer libere tous ses intervalles.
    """
    if not moi() or not plages:
        yield True
        return
    with open(chemins.base("spectre.lock"), "a+b") as fichier:
        try:
            for bas, haut in plages:
                debut = max(0, int(bas))
                fcntl.lockf(fichier, fcntl.LOCK_EX | fcntl.LOCK_NB, int(haut) - debut + 1, debut)
        except (BlockingIOError, PermissionError):
            libre = False
        else:
            libre = True
        yield libre


def canal(freq, largeur=12500):
    demi = int(largeur) // 2
    return (int(freq) - demi, int(freq) + demi - 1)


def plages_cible(nom):
    return next((c["plages"] for c in courant()["cibles"] if c["nom"] == nom), [])


def niveau(ident, cible, registre):
    niveaux = registre.get("cles", {}).get(ident, {}).get("niveaux") or {}
    return niveaux.get(cible, NIVEAU_DEFAUT if not niveaux else 0)


def principale(att, cles):
    """La cle qui tient le plus de cibles (ordre USB a egalite), ou None."""
    comptes = {}
    for ident in att.values():
        if ident:
            comptes[ident] = comptes.get(ident, 0) + 1
    if not comptes:
        return None
    ordre = [c["ident"] for c in cles]
    return max(comptes, key=lambda i: (comptes[i], -ordre.index(i) if i in ordre else -999))


# --- etat courant, pour les cycles ---------------------------------------------------------------

_courant = {"t": 0.0}
_courant_verrou = threading.Lock()


def courant(force=False):
    """{"cles", "registre", "cibles", "att", "principale", "index"} relus toutes les RELIRE_SEC."""
    import cibles as catalogue
    with _courant_verrou:
        if force or time.time() - _courant["t"] > RELIRE_SEC or "att" not in _courant:
            cles = detecter()
            registre = _lire()
            liste = catalogue.lire()
            import restreint
            conf = restreint.load(fresh=True)
            att = attribution(cles, registre, liste)
            veille = attribution(cles, registre, liste, conf) if conf.get("actif") else att
            idents = {c["ident"] for c in cles if c["prise_en_charge"]}
            premiere = next((c["ident"] for c in cles if c["prise_en_charge"]), None)
            _courant.update(t=time.time(), cles=cles, registre=registre, cibles=liste, att=att, veille=veille, restrictions=conf,
                            principale=principale(att, cles) or premiere,
                            index={i: index_de(i, cles) for i in idents})
        return dict(_courant)


def moi():
    """Identifiant de la cle de ce cycle (NF_CLE), ou None hors d'un cycle."""
    return os.environ.get("NF_CLE") or None


def rang():
    try:
        return int(os.environ.get("NF_RANG", "0"))
    except ValueError:
        return 0


def ma_cle():
    """La cle de ce processus : celle du cycle, sinon la principale."""
    return moi() or courant()["principale"]


def index_texte():
    """L'index de ma cle en texte ("0" par defaut, comportement d'avant)."""
    i = courant()["index"].get(ma_cle())
    if i is None and moi():
        raise RuntimeError(f"Cle {moi()} absente, selection implicite interdite")
    return "0" if i is None else str(i)


def d(option="-d"):
    """Arguments de selection de ma cle pour rtl_fm, rtl_power, rtl_sdr, rtl_tcp,
    rtl_433 : ["-d", "1"]. Aucune cle connue : [] (index 0, comportement d'avant)."""
    i = courant()["index"].get(ma_cle())
    if i is None and moi():
        raise RuntimeError(f"Cle {moi()} absente, selection implicite interdite")
    return [] if i is None else [option, str(i)]


def a_moi(cible):
    """Ce cycle ecoute-t-il cette cible ? Hors cycle (outil, console) : oui."""
    if moi() is None:
        return True
    return courant()["att"].get(cible) == moi()


def en_veille(cible):
    """Attribution automatique, distincte des commandes manuelles."""
    if moi() is None:
        return True
    etat = courant()
    return etat["veille"].get(cible) == moi()


def revisite(freq_hz, categorie):
    import cibles
    import restreint
    if moi() is None:
        return True
    etat = courant()
    conf = etat["restrictions"]
    if not conf.get("actif"):
        return pour_frequence(freq_hz)
    # La plage DMR sert a la recherche manuelle. Elle recouvre notamment
    # PMR446 et ne doit pas neutraliser une cible de veille autorisee.
    plages = [c for c in etat["cibles"] if c["nom"] != "dmr"]
    nom = cibles.de_frequence(freq_hz, plages) or cibles.de_frequence(freq_hz, etat["cibles"])
    ids = utilisables(etat["cles"], etat["registre"])
    if nom:
        ids = [i for i in ids if niveau(i, nom, etat["registre"]) > 0]
    ids = restreint.eligibles(conf, categorie, ids)
    prefere = etat["att"].get(nom) or etat["principale"]
    return bool(ids and moi() == (prefere if prefere in ids else ids[0]))


def suis_principale():
    return moi() is None or courant()["principale"] == moi()


def pour_frequence(freq_hz):
    """Une demande de la console sur une frequence (ecoute manuelle, verrou) est-elle pour ce cycle ?"""
    import cibles as catalogue
    if moi() is None:
        return True
    etat = courant()
    cible = catalogue.de_frequence(freq_hz, etat["cibles"])
    proprietaire = etat["att"].get(cible) if cible else None
    return (proprietaire or etat["principale"]) == moi()


def duree(cible, base):
    """Temps d'ecoute d'une cible selon son niveau sur ma cle."""
    if base is None or moi() is None:
        return base
    n = niveau(moi(), cible, courant()["registre"])
    return base * DUREE_NIVEAU.get(n, 1.0)


def decaler(port, pas=200):
    """Port local de ce cycle : chaque cle le sien (deux captures en meme temps)."""
    return port + pas * rang()


def env_preload(env=None):
    """Environnement d'un programme qui ouvre la cle sans choix d'index (dec406,
    welle-cli) : nf_rtl_index.so lui impose l'index de ma cle."""
    env = dict(os.environ if env is None else env)
    i = courant()["index"].get(ma_cle())
    if i is None and moi():
        raise RuntimeError(f"Cle {moi()} absente, selection implicite interdite")
    if i is None:
        return env
    shim = construire_shim()
    if shim:
        env["LD_PRELOAD"] = (shim + " " + env.get("LD_PRELOAD", "")).strip()
        env["NF_RTL_INDEX"] = str(i)
    return env


def construire_shim():
    """Compile tools/nf_rtl_index.c au besoin ; rend le chemin du .so, ou None."""
    try:
        if os.path.exists(SHIM) and os.path.getmtime(SHIM) >= os.path.getmtime(SHIM_SOURCE):
            return SHIM
        os.makedirs(os.path.dirname(SHIM), exist_ok=True)
        r = subprocess.run(["cc", "-shared", "-fPIC", "-O2", "-o", SHIM, SHIM_SOURCE, "-ldl"],
                           capture_output=True, text=True, timeout=60)
        if r.returncode == 0:
            return SHIM
        print(f"[recepteurs] nf_rtl_index.so non compile : {r.stderr.strip()[-200:]}", flush=True)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"[recepteurs] nf_rtl_index.so : {exc!r}", flush=True)
    return None
