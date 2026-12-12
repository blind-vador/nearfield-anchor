"""Plusieurs cles radio, chacune son role (2026-12-12).

Jusqu'ici tout nearfield supposait UNE cle RTL-SDR et ouvrait l'index 0. Le
2026-12-07 une seconde cle (petite antenne bon marche) est arrivee a cote de la
Nooelec de la discone, et c'est elle qui a pris l'index 0 : le balayage est
passe en silence sur la petite antenne. L'index depend de l'ordre
d'enumeration USB, il peut s'inverser a chaque demarrage.

Ici chaque cle est reconnue par son NUMERO DE SERIE et recoit des roles :
  balayage   le cycle du scanner : bandes balayees, fenetres, prise unique ;
  capteurs   rtl_433 en continu (433,92 et 868,3 MHz) : releves en temps reel,
             et l'appairage des capteurs.
L'ecoute manuelle et l'antenne en direct restent sur la cle du balayage (elles
interrompent le cycle, comme avant).

Repli : un role sans cle presente passe a une autre. Le balayage prend la cle
presente la mieux mesuree ; les capteurs, sans cle a eux, reviennent a la
cle du balayage, dans son cycle, comme avant (une seule cle = comportement
d'avant, exactement).

Cle inconnue (2026-12-12, idee de l'utilisateur) : le Pi la MESURE avec le
systeme existant (lib/mesure_antenne.py : passes rtl_power par bande, stations
FM, ecoute des capteurs 433 MHz), compare aux autres cles et PROPOSE ses roles
et les bandes ou elle entend le mieux. La proposition est appliquee tout de
suite (sinon la cle reste inutile) et annoncee ; la console "antennes" la
confirme ou la change.

Index : on ne passe JAMAIS le numero de serie a "-d". librtlsdr lit d'abord
"-d" comme un nombre (strtol, base 0) : "00000001", le numero de serie de
presque toutes les cles generiques, devient l'index 1 (octal) et ouvre l'AUTRE
cle. L'index courant est lu dans la liste que donne rtl_test, a chaque
changement des cles branchees.

Registre (RECEPTEURS, JSON, ecrit sous verrou par radio_watch et la console) :
  {"cles": {serie: {"nom", "antenne", "roles": [...], "etat", "vu",
                    "fabricant", "produit", "profil", "proposition"}}}
  etat : "a_mesurer" -> "propose" (proposition appliquee) -> "confirme" ;
  choix : True quand l'utilisateur a valide ou choisi les roles : une nouvelle
          mesure ne les retouche plus (elle met seulement a jour la proposition).
"""
import chemins
import contextlib
import fcntl
import json
import os
import re
import subprocess
import threading
import time

SYS = "/sys/bus/usb/devices"
RECEPTEURS = chemins.base("recepteurs.json")
VERROU = "/tmp/recepteurs.lock"
RTL_IDS = {("0bda", "2838"), ("0bda", "2832")}
ROLES = ("balayage", "capteurs")
ROLES_DITS = {"balayage": "balayage", "capteurs": "capteurs en continu"}
RTL_TEST_SEC = 5
LIGNE_RTL_TEST = re.compile(r"^\s*(\d+):\s*(.*?),\s*(.*?),\s*SN:\s*(\S*)\s*$")
MIEUX_DB = 3.0           # une bande "mieux entendue" : au moins 3 dB d'ecart de plus que les autres cles
MEILLEURES_MAX = 3


# --- cles branchees ------------------------------------------------------------------------

def _lire_sys(dossier, nom):
    try:
        with open(os.path.join(dossier, nom), errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def detecter(sys_dir=None):
    """Cles RTL-SDR branchees : [{"serie", "fabricant", "produit", "usb"}], par chemin USB."""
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
        if (_lire_sys(d, "idVendor"), _lire_sys(d, "idProduct")) not in RTL_IDS:
            continue
        cles.append({"serie": _lire_sys(d, "serial"), "fabricant": _lire_sys(d, "manufacturer"),
                     "produit": _lire_sys(d, "product"), "usb": nom,
                     "devnum": _lire_sys(d, "devnum")})
    return cles


def lire_liste_rtl(texte):
    """Sortie de rtl_test -> {index: serie}."""
    vus = {}
    for ligne in texte.splitlines():
        m = LIGNE_RTL_TEST.match(ligne)
        if m:
            vus[int(m.group(1))] = m.group(4)
    return vus


_cache = {"signature": None, "index": {}}
_cache_verrou = threading.Lock()


def _liste_rtl():
    """{index: serie} d'apres librtlsdr elle-meme (rtl_test liste les cles sans
    les ouvrir, puis s'arrete : aucun appareil ne porte ce nom)."""
    try:
        r = subprocess.run(["rtl_test", "-d", "aucune-cle-de-ce-nom"], capture_output=True, text=True,
                           errors="replace", timeout=RTL_TEST_SEC)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    return lire_liste_rtl(r.stdout + "\n" + r.stderr)


def index_de(serie, cles=None, lister=None):
    """Index librtlsdr courant de la cle, ou None. Relu quand les cles branchees changent."""
    cles = detecter() if cles is None else cles
    signature = tuple(sorted((c["usb"], c["devnum"], c["serie"]) for c in cles))
    with _cache_verrou:
        if signature != _cache["signature"]:
            liste = (lister or _liste_rtl)()
            _cache.update(signature=signature, index={s: i for i, s in sorted(liste.items(), reverse=True)})
            doublons = [s for s in set(liste.values()) if list(liste.values()).count(s) > 1]
            if doublons:
                print(f"[recepteurs] numero de serie en double : {', '.join(doublons)} "
                      f"(rtl_eeprom -s pour en donner un unique)", flush=True)
        return _cache["index"].get(serie)


# --- registre ---------------------------------------------------------------------------------

def _lire():
    try:
        with open(RECEPTEURS, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {"cles": {}}
    except (OSError, ValueError):
        return {"cles": {}}


def _ecrire(data):
    tmp = f"{RECEPTEURS}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, RECEPTEURS)


@contextlib.contextmanager
def modifier():
    """Le registre, a modifier sur place, ecrit a la sortie (verrou partage avec la console)."""
    with open(VERROU, "a") as verrou:
        fcntl.flock(verrou, fcntl.LOCK_EX)
        data = _lire()
        data.setdefault("cles", {})
        yield data
        _ecrire(data)


def lire():
    return _lire()


def nom_parle(serie, fiche=None):
    fiche = fiche if fiche is not None else _lire()["cles"].get(serie, {})
    nom = fiche.get("nom") or " ".join(x for x in (fiche.get("fabricant"), fiche.get("produit")) if x) or "clé radio"
    antenne = fiche.get("antenne")
    return f"{nom}, {antenne}" if antenne else nom


def recenser(cles=None, maintenant=None):
    """Note les cles branchees au registre ; une cle jamais vue passe "a_mesurer".
    Rend la liste des numeros de serie nouveaux."""
    cles = detecter() if cles is None else cles
    maintenant = maintenant or time.time()
    nouvelles = []
    with modifier() as data:
        for c in cles:
            fiche = data["cles"].get(c["serie"])
            if fiche is None:
                fiche = data["cles"][c["serie"]] = {"roles": [], "etat": "a_mesurer"}
                nouvelles.append(c["serie"])
            fiche.update(fabricant=c["fabricant"], produit=c["produit"], usb=c["usb"], vu=round(maintenant))
    return nouvelles


# --- affectation des roles ------------------------------------------------------------------

def score_large(profil):
    """Ce que la cle entend sur tout le spectre : somme des ecarts positifs au
    seuil de detection, bande par bande, plus les stations FM fortes."""
    if not profil:
        return -1.0
    bandes = profil.get("bandes") or {}
    return round(sum(max(0.0, b.get("ecart", 0.0)) for b in bandes.values())
                 + (profil.get("stations_fm") or 0), 1)


def affectation(presentes, registre=None):
    """{role: serie ou None} pour les cles presentes (numeros de serie, dans
    l'ordre USB). Un role tenu par une cle absente passe a une autre ; les
    capteurs sans cle a eux reviennent a celle du balayage."""
    registre = registre if registre is not None else _lire()
    fiches = registre.get("cles", {})
    presentes = [s for s in presentes if s is not None]
    if not presentes:
        return {r: None for r in ROLES}
    aff = {}
    for role in ROLES:
        tenantes = [s for s in presentes if role in (fiches.get(s, {}).get("roles") or [])]
        aff[role] = tenantes[0] if tenantes else None
    if aff["balayage"] is None:
        libres = [s for s in presentes if s != aff["capteurs"]] or presentes
        aff["balayage"] = max(libres, key=lambda s: (score_large(fiches.get(s, {}).get("profil")),
                                                     -presentes.index(s)))
    if aff["capteurs"] is None:
        aff["capteurs"] = aff["balayage"]
    return aff


def dediee(role, aff):
    """Le role a-t-il une cle a lui, distincte de celle du balayage ?"""
    return aff.get(role) is not None and aff.get(role) != aff.get("balayage")


_courant = {"t": 0.0, "aff": None, "index": {}}
_courant_verrou = threading.Lock()
RELIRE_SEC = 5.0


def courant(force=False):
    """(affectation, {serie: index}) courants ; relus toutes les RELIRE_SEC."""
    with _courant_verrou:
        if force or _courant["aff"] is None or time.time() - _courant["t"] > RELIRE_SEC:
            cles = detecter()
            series = [c["serie"] for c in cles]
            aff = affectation(series)
            index = {s: index_de(s, cles) for s in set(aff.values()) if s is not None}
            _courant.update(t=time.time(), aff=aff, index=index)
        return dict(_courant["aff"]), dict(_courant["index"])


def index_role(role="balayage"):
    aff, index = courant()
    serie = aff.get(role)
    return None if serie is None else index.get(serie)


def d(role="balayage", option="-d"):
    """Arguments de selection de la cle pour rtl_fm, rtl_power, rtl_sdr, rtl_tcp,
    rtl_433 : ["-d", "1"]. Aucune cle connue : [] (comportement d'avant, index 0)."""
    i = index_role(role)
    return [] if i is None else [option, str(i)]


def index_texte(role="balayage"):
    """L'index en texte pour les programmes qui le prennent autrement
    (acarsdec -r, dumpvdl2 --rtlsdr, dump1090 --device-index, rtl_airband) ; "0" par defaut."""
    i = index_role(role)
    return "0" if i is None else str(i)


# --- verrous par cle (dans radio_watch : fil des capteurs, mesures, cycle) ----------------

_verrous = {}
_verrous_garde = threading.Lock()


def verrou(serie):
    with _verrous_garde:
        return _verrous.setdefault(serie, threading.Lock())


# --- mesure et proposition --------------------------------------------------------------------

def profil(res):
    """Resultat de mesure_antenne.measure -> profil compact garde au registre."""
    v = res.get("verdict") or {}
    bandes = {}
    for b in res.get("bandes", []):
        if "ecart" in b:
            bandes[b["nom"]] = {"dit": b.get("dit", b["nom"]), "ecart": b["ecart"], "plancher": b.get("plancher"),
                                "pic_mhz": b.get("pic_mhz")}
    return {"t": round(res.get("t") or time.time()), "stations_fm": v.get("stations_fm"),
            "trames": v.get("trames"), "capteurs": v.get("capteurs"), "etat": v.get("etat"), "bandes": bandes}


def meilleures_bandes(serie, profils):
    """Les bandes ou cette cle entend le mieux : d'abord celles ou elle depasse
    les autres cles d'au moins MIEUX_DB, sinon ses plus grands ecarts au seuil."""
    p = (profils.get(serie) or {}).get("bandes") or {}
    autres = [q.get("bandes") or {} for s, q in profils.items() if s != serie and q]
    avance = []
    for nom, b in p.items():
        if autres:
            rival = max((a[nom]["ecart"] for a in autres if nom in a), default=None)
            if rival is not None and b["ecart"] - rival >= MIEUX_DB:
                avance.append((b["ecart"] - rival, b["dit"]))
    if avance:
        return [dit for _, dit in sorted(avance, reverse=True)[:MEILLEURES_MAX]]
    return [b["dit"] for b in sorted(p.values(), key=lambda b: -b["ecart"])[:MEILLEURES_MAX] if b["ecart"] > 0]


def proposer(profils):
    """profils {serie: profil} des cles presentes -> {serie: {"roles", "meilleures"}}.
    Balayage : la cle qui entend le plus large. Capteurs : une autre cle, si
    elle a entendu au moins un capteur (sinon aucun role : on le dit)."""
    series = [s for s in profils if profils[s]]
    if not series:
        return {}
    large = max(series, key=lambda s: score_large(profils[s]))
    props = {s: {"roles": [], "meilleures": meilleures_bandes(s, profils)} for s in series}
    props[large]["roles"].append("balayage")
    autres = sorted((s for s in series if s != large), key=lambda s: -((profils[s].get("trames") or 0)))
    if not autres:
        props[large]["roles"].append("capteurs")
        return props
    premiere = autres[0]
    if (profils[premiere].get("trames") or 0) > 0:
        props[premiere]["roles"].append("capteurs")
    return props


def a_mesurer(presentes=None):
    data = _lire()
    presentes = presentes if presentes is not None else [c["serie"] for c in detecter()]
    return [s for s in presentes if data["cles"].get(s, {}).get("etat") == "a_mesurer"]


def noter_mesure(serie, res):
    """Range la mesure d'une cle ; quand plus aucune cle presente n'attend sa
    mesure, propose les roles de toutes celles a l'etat "a_mesurer"/"propose" et
    les applique. Rend {serie: proposition} des cles dont les roles changent."""
    presentes = [c["serie"] for c in detecter()]
    with modifier() as data:
        fiche = data["cles"].setdefault(serie, {"roles": [], "etat": "a_mesurer"})
        if res.get("erreur"):
            fiche["derniere_erreur"] = res["erreur"]
            return {}
        fiche["profil"] = profil(res)
        fiche["etat"] = "mesuree"
        if any(data["cles"].get(s, {}).get("etat") == "a_mesurer" for s in presentes):
            return {}
        profils = {s: data["cles"].get(s, {}).get("profil") for s in presentes}
        props = proposer(profils)
        changes = {}
        for s, p in props.items():
            f = data["cles"][s]
            f["proposition"] = dict(p, t=round(time.time()))
            if f.get("choix"):
                f["etat"] = "confirme"
                continue  # l'utilisateur a choisi : on ne retouche pas ses roles
            if f.get("roles") != p["roles"]:
                changes[s] = p
            f["roles"], f["etat"] = list(p["roles"]), "propose"
        for s in presentes:
            if data["cles"][s].get("etat") == "mesuree":
                data["cles"][s]["etat"] = "confirme" if data["cles"][s].get("choix") else "propose"
        # deux cles confirmees au balayage ne se partagent pas : la proposee le cede
        _un_role_par_cle(data, presentes)
    return changes


def _un_role_par_cle(data, presentes):
    """Un role, une cle : celle que l'utilisateur a validee l'emporte sur une proposition."""
    for role in ("balayage", "capteurs"):
        tenantes = [s for s in presentes if role in (data["cles"][s].get("roles") or [])]
        if len(tenantes) < 2:
            continue
        validees = [s for s in tenantes if data["cles"][s].get("choix")]
        garde = (validees or tenantes)[0]
        for s in tenantes:
            if s != garde:
                data["cles"][s]["roles"] = [r for r in data["cles"][s]["roles"] if r != role]


def remesurer(series=None):
    """Console : refaire la mesure (toutes les cles presentes, ou celles-ci)."""
    series = series or [c["serie"] for c in detecter()]
    with modifier() as data:
        for s in series:
            if s in data["cles"]:
                data["cles"][s]["etat"] = "a_mesurer"


def changer_roles(serie, roles, confirme=True):
    """Console : roles choisis par l'utilisateur. Un role exclusif (balayage,
    capteurs) quitte les autres cles."""
    roles = [r for r in ROLES if r in roles]
    with modifier() as data:
        for s, f in data["cles"].items():
            if s != serie:
                f["roles"] = [r for r in (f.get("roles") or []) if r not in roles]
        f = data["cles"].setdefault(serie, {})
        f["roles"] = roles
        if confirme:
            f["choix"] = True
            if f.get("etat") != "a_mesurer":
                f["etat"] = "confirme"


def confirmer_proposition():
    """Console : les roles proposes deviennent definitifs. Rend le nombre de cles confirmees."""
    n = 0
    with modifier() as data:
        for f in data["cles"].values():
            if f.get("etat") == "propose":
                f["etat"], f["choix"] = "confirme", True
                n += 1
    return n


def nommer(serie, nom=None, antenne=None):
    with modifier() as data:
        f = data["cles"].setdefault(serie, {"roles": [], "etat": "a_mesurer"})
        if nom is not None:
            f["nom"] = nom
        if antenne is not None:
            f["antenne"] = antenne


def phrase_proposition(serie, p, fiche=None):
    """Phrase dite a l'annonce d'une proposition."""
    from phrases import dire
    roles = ", ".join(ROLES_DITS[r] for r in p.get("roles") or []) or dire("recepteurs.aucun_role")
    texte = dire("recepteurs.proposition", nom=nom_parle(serie, fiche), roles=roles)
    if p.get("meilleures"):
        texte += " " + dire("recepteurs.meilleures", bandes=", ".join(p["meilleures"]))
    return texte
