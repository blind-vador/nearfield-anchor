"""Dongle radio fige (2026-11-14) : reconnu par le systeme, mais il ne rend plus
aucun echantillon.

Constat du 14/11 : de 5 h 19 a 15 h 43, toute la veille radio etait sourde sans le
dire. rtl_433 s'arretait au bout de 4 s ("Async read stalled, exiting!"), rtl_sdr
et rtl_fm ne lisaient plus rien, les balayages rtl_power ne rendaient rien, et
seule l'alarme "antenne muette" le laissait deviner, chaque matin, en accusant
l'antenne. Un debranchement physique n'avait tenu qu'une heure. Une
reinitialisation USB (usbreset) l'a rendu aussitot. usb_watch ne le voyait pas :
il ne repare que les ports ou l'appareil n'est jamais reconnu.

Ici : les lecteurs du dongle signalent ce qu'ils voient.
  signaler(source, detail, sur=True)   preuve nette (message de rtl_433) :
                                       reinitialisation tout de suite ;
  signaler(source, detail, sur=False)  indice (passe rtl_power vide) : il en faut
                                       SOUPCONS_MIN en SOUPCONS_FENETRE_SEC.
Au plus une reinitialisation par REINIT_ECART_SEC. Toujours appele par le
proprietaire du dongle (radio_watch et ses fenetres) entre deux lectures, quand
plus rien ne le tient ouvert. Etat dans ETAT : veille_systeme l'annonce, et passe
a l'alarme si les reinitialisations se repetent (le dongle ou son alimentation
lache).
"""
import json
import os
import subprocess
import time

import chemins

ETAT = chemins.base("dongle_fige.json")
HELPER = ["sudo", "-n", "/usr/local/sbin/usb-repare", "reinit"]
RTL_IDS = {("0bda", "2838"), ("0bda", "2832")}
SYS = "/sys/bus/usb/devices"
REINIT_ECART_SEC = 300
SOUPCONS_MIN = 2
SOUPCONS_FENETRE_SEC = 600
APRES_REINIT_SEC = 3
HISTORIQUE_MAX = 20


def _lire():
    try:
        with open(ETAT, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _ecrire(etat):
    tmp = f"{ETAT}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(etat, f)
        os.replace(tmp, ETAT)
    except OSError:
        pass


def trouver(sys_dir=None):
    """Nom sysfs du dongle radio (ex. "1-1.1.1"), ou None."""
    sys_dir = sys_dir or SYS
    try:
        noms = os.listdir(sys_dir)
    except OSError:
        return None
    for nom in sorted(noms):
        if ":" in nom:
            continue
        try:
            with open(os.path.join(sys_dir, nom, "idVendor")) as f:
                vid = f.read().strip()
            with open(os.path.join(sys_dir, nom, "idProduct")) as f:
                pid = f.read().strip()
        except OSError:
            continue
        if (vid, pid) in RTL_IDS:
            return nom
    return None


def _contexte(dev):
    """Ce qui peut expliquer un gel (2026-11-14 : cause encore inconnue -- clef
    reconnue, plus aucun echantillon, aucune erreur du noyau) : chaleur du Pi,
    bridage et sous-tension depuis le demarrage, ce qui tournait sur la clef,
    temps et humidite dehors (la piece suit le dehors). Garde avec chaque
    reinitialisation.

    Montage (2026-11-14, precise par l'utilisateur) : Pi 4 rev 1.1 aux ports
    USB en partie defaillants -> rallonge -> hub alimente sur secteur
    (Genesys 05e3:0610, un seul TT) -> courte rallonge passive -> clef, a
    l'interieur, au pied du mat -> filtre FM -> cable SMA -> antenne. Seule la
    clef parle en haut debit (480 Mbit/s, transferts en masse) ; la carte son
    du meme hub est en pleine vitesse (12 Mbit/s) et ne se fige jamais."""
    ctx = {}
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            ctx["temp_c"] = round(int(f.read()) / 1000, 1)
    except (OSError, ValueError):
        pass
    try:
        r = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=5)
        ctx["bride"] = r.stdout.strip().split("=")[-1]
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        r = subprocess.run(["pgrep", "-a", "-f", "rtl_|rtl_airband|dump1090|welle-cli|dec406|acarsdec|dumpvdl2"],
                           capture_output=True, text=True, timeout=5)
        ctx["outils"] = [l.split(None, 1)[-1][:80] for l in r.stdout.splitlines()][:5]
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:  # froid et humidite du moment (la piece suit le dehors)
        import reglages
        import requests
        lieu = reglages.get("lieu") or {}
        if lieu.get("lat") is not None:
            cur = requests.get("https://api.open-meteo.com/v1/forecast", timeout=5, params={
                "latitude": lieu["lat"], "longitude": lieu["lon"],
                "current": "temperature_2m,relative_humidity_2m,dew_point_2m,precipitation",
                "timezone": "Europe/Paris"}).json().get("current", {})
            ctx["dehors"] = {"temp_c": cur.get("temperature_2m"), "humidite": cur.get("relative_humidity_2m"),
                             "rosee_c": cur.get("dew_point_2m"), "pluie_mm": cur.get("precipitation")}
    except Exception:
        pass
    try:
        with open(os.path.join(SYS, dev, "devnum")) as f:
            ctx["devnum"] = int(f.read())
    except (OSError, ValueError):
        pass
    return ctx


def _cible():
    """Pas de repli sur la voisine si le cycle vient de perdre sa cle."""
    import recepteurs
    cles = [c for c in recepteurs.detecter(SYS) if c["prise_en_charge"]]
    ident = recepteurs.moi()
    if not ident and len(cles) == 1:
        return cles[0]
    return next((c for c in cles if c["ident"] == ident), None)


def _verrou():
    import fcntl
    verrou = open(ETAT + ".lock", "a")
    fcntl.flock(verrou, fcntl.LOCK_EX)
    return verrou


def signaler(source, detail="", sur=True):
    """Reservations et compteurs par recepteur. Historique commun."""
    cible = _cible()
    if not cible:
        print(f"[dongle_fige] {source} : cle absente ou ambigue, aucune reinitialisation", flush=True)
        return False
    dev, ident = cible["usb"], cible["ident"]
    now = time.time()
    with _verrou():
        etat = _lire()
        cle = etat.setdefault("cles", {}).setdefault(ident, {})
        if not sur:
            cle["soupcons"] = [t for t in cle.get("soupcons", []) if now - t < SOUPCONS_FENETRE_SEC] + [now]
            _ecrire(etat)
            if len(cle["soupcons"]) < SOUPCONS_MIN:
                return False
        precedente = cle.get("derniere")
        if precedente is not None and now - precedente < REINIT_ECART_SEC:
            return False
        cle.update(derniere=now, soupcons=[])
        _ecrire(etat)
    ctx = _contexte(dev)
    actuelle = _cible()
    if not actuelle or any(actuelle[k] != cible[k] for k in ("ident", "usb", "devnum", "serie")):
        print(f"[dongle_fige] {ident} : branchement change, annulation", flush=True)
        return False
    try:
        r = subprocess.run(HELPER + [dev], capture_output=True, text=True, timeout=30)
        ok = r.returncode == 0
        message = (r.stdout + r.stderr).strip()[-200:]
    except (OSError, subprocess.TimeoutExpired) as exc:
        ok, message = False, repr(exc)
    print(f"[dongle_fige] {source} : {detail[:160]} -> reinitialisation USB de {dev} : "
          f"{'faite' if ok else 'echec'} ({message}) ; contexte {ctx}", flush=True)
    with _verrou():
        etat = _lire()
        etat["derniere"] = max(now, etat.get("derniere", 0))
        etat["reinits"] = (etat.get("reinits") or [])[-(HISTORIQUE_MAX - 1):] + [
            {"t": time.time(), "source": source, "detail": detail[:200], "ok": ok, "contexte": ctx,
             "ident": ident, "usb": dev, "depuis_reinit_s": round(now - precedente) if precedente else None}]
        _ecrire(etat)
    if ok:
        time.sleep(APRES_REINIT_SEC)
    return ok


def remis(source):
    ident = os.environ.get("NF_CLE")
    if not ident:
        ident = (_cible() or {}).get("ident")
    if ident and _lire().get("cles", {}).get(ident, {}).get("soupcons"):
        with _verrou():
            etat = _lire()
            cle = etat.get("cles", {}).get(ident, {})
            cle["soupcons"] = []
            _ecrire(etat)


def reinits_depuis(t):
    return [r for r in (_lire().get("reinits") or []) if r.get("t", 0) > t]
