#!/usr/bin/env python3
"""Module compagnon de nearfield anchor : une machine plus puissante (Mac,
PC Linux, PC Windows) fait les calculs lourds a la place du Raspberry Pi.
Sous Windows, ce qui differe (dialogues, service, veille) est dans plateforme_windows.py.

Un "pont" relie cette machine a un Pi. Elle garde une paire de cles Ed25519
(~/.nearfield-bridge/cle.pem) ; a l'appairage elle echange sa cle publique
avec celle du Pi par le disque du NAS, et les deux disent un code a 4
chiffres tire des deux cles. Ensuite le service se connecte au Pi, se fait
reconnaitre par signature, attend qu'il annonce un travail, le calcule sur
le disque du NAS et previent le Pi quand c'est fini. Voir
bridge/pont_protocole.py et, cote Pi, lib/compagnon.py.

Commandes (utilisees par l'application Nearfield Bridge, ou a la main) :
  service                 le service de fond (lance par l'installateur)
  etat                    ponts, connexions, statistiques
  appairage               appairage complet dans le terminal
  appairage-attendre      etape 1 : attend la demande du Pi, rend le code
  appairage-code          etape 2 : dialogue du code ; valider d'un seul cote
                          suffit (Oui ici, ou Entree sur le Pi), l'autre suit
  ponts                   liste des ponts (id, tabulation, description)
  oublier <pi>            supprime le pont avec ce Pi (le Pi est prevenu)
  humain                  cree la cle humaine dans la Secure Enclave (Touch ID ou mot
                          de passe a chaque validation ; sous Windows : Windows Hello)
                          et l'annonce aux Pi en v2
  service-pause / service-reprise / service-etat

Compatible Python 3.9 (celui d'Apple).
"""
import json
import os
import platform
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pont_protocole as proto  # noqa: E402
import travaux_externes  # noqa: E402
import son_pcm  # noqa: E402  (audioop retiré en Python 3.13)

WINDOWS = sys.platform == "win32"
if WINDOWS:
    import plateforme_windows as pw  # noqa: E402

try:  # protocole v2 (module Rust pont/python) : inactif s'il manque
    import nearfield_pont as pont2  # noqa: E402
    import pont_v2_traduction as trad  # noqa: E402
except ImportError:
    pont2 = trad = None

HOME = os.path.normpath(os.path.expanduser("~/.nearfield-bridge"))
CONFIG = os.path.join(HOME, "config.json")
KEY_PATH = os.path.join(HOME, "cle.pem")
BRIDGES = os.path.join(HOME, "ponts")
STATS = os.path.join(HOME, "stats")
PENDING = os.path.join(HOME, "appairage.json")
BIN_DIR = os.path.join(HOME, "bin")
GR_PYTHON = os.path.join(HOME, "gnuradio", "bin", "python")
LABEL = "local.nearfield.bridge"
PLIST = os.path.expanduser("~/Library/LaunchAgents/%s.plist" % LABEL)
SHARE_GUESSES = ["/Volumes/server/server/nearfield-anchor-bridge",  # Mac
                 "/mnt/server/server/nearfield-anchor-bridge",      # Linux
                 "/media/nas/nd1/server/nearfield-anchor-bridge"]   # le Pi lui-meme (essais)
if WINDOWS:  # partage « server » du NAS (= /media/nas/nd1) : chemin reseau, puis lecteur S: s'il est monte
    SHARE_GUESSES = ([os.environ["NEARFIELD_PARTAGE"]] if os.environ.get("NEARFIELD_PARTAGE") else []) + [
        r"\\deepspace9.local\server\server\nearfield-anchor-bridge",
        r"S:\server\nearfield-anchor-bridge"]
try:  # dossier du pont choisi par l'assistant d'installation (bridge/assistant.py) : essaye en premier
    with open(os.path.join(HOME, "partage.txt"), encoding="utf-8") as _f:
        SHARE_GUESSES = [l.strip() for l in _f if l.strip()][:1] + SHARE_GUESSES
except OSError:
    pass
BEAT_SEC = 30
RELANCE_V2_SEC = (60, 900)  # session v2 tombee ou refusee : nouvelle migration (certificat neuf), puis on retente
SCAN_SEC = 30  # etait 300 : decrire_images restait bloque
# Sans liaison directe : fonctionnement en DIFFERE par le NAS (decision
# utilisateur 2026-10-02 : pas d'ecritures ni de lectures frequentes, les
# disques s'useraient) -> travaux releves et signe de vie depose toutes les 12 h.
NAS_FALLBACK_SEC = 12 * 3600
LOOP_SEC = 5
PAIRING_WAIT_SEC = 180
RECONNECT_SEC = (10, 120)
EXTERNES = os.path.join(HOME, "externes")    # <nom>.json : programmes installes a part (travaux_externes.py)
V2_DIR = os.path.join(HOME, "v2")            # identite.puce|pem (cle v2), ponts/<pi>.json (cle v2 du Pi epinglee)
PUCE = os.path.join(HOME, "bin", "pf-enclave")  # Secure Enclave (bridge/pf_enclave.swift, construit par installer.sh)
if WINDOWS:  # TPM et Windows Hello (tools/pf-cng, construit par bridge/installer.ps1)
    PUCE = os.path.join(HOME, "bin", "pf-cng.exe")
HUMAIN = os.path.join(V2_DIR, "humain.puce")    # cle humaine : Touch ID / mot de passe (Mac), Windows Hello, a CHAQUE signature
APPAREIL = "ce PC" if WINDOWS else "ce Mac"
PUCE_NOM = "le TPM et Windows Hello" if WINDOWS else "la Secure Enclave"
ANNONCES_HUMAIN = os.path.join(V2_DIR, "humain-annonces")  # <pi>.json : objet "humain" signe, a remettre au Pi
CERT_MI_VIE_SEC = 6 * 3600  # certificat v2 de 12 h : renouvele a mi-vie, dans la session


# --- outils -------------------------------------------------------------------------

def log(text):
    print("[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), text), flush=True)


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def config():
    conf = _read(CONFIG) or {}
    if "id" not in conf:
        conf = {"id": uuid.uuid4().hex[:12], "nom": socket.gethostname().split(".")[0]}
        _write(CONFIG, conf)
    return conf


def key():
    return proto.load_or_create_key(KEY_PATH)


def bridges():
    """{pi: fiche} des ponts de confiance."""
    found = {}
    try:
        names = os.listdir(BRIDGES)
    except OSError:
        return {}
    for name in names:
        card = _read(os.path.join(BRIDGES, name)) if name.endswith(".json") else None
        if card and (card.get("cle") or card.get("v2")):  # cle v1 du Pi, ou pont appaire en v2
            found[name[:-5]] = card
    return found


def stats(pi):
    return _read(os.path.join(STATS, pi + ".json")) or {}


_stats_lock = threading.Lock()


def update_stats(pi, **fields):
    with _stats_lock:
        data = stats(pi)
        data.update(fields)
        _write(os.path.join(STATS, pi + ".json"), data)
        return data


_lora_ok = {}


def _lora_ready():
    """GNU Radio + gr-lora_sdr installes (verifie une fois par session)."""
    if "ok" not in _lora_ok:
        try:
            _lora_ok["ok"] = subprocess.run([GR_PYTHON, "-c", "import gnuradio.lora_sdr"], capture_output=True,
                                            timeout=60).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            _lora_ok["ok"] = False
    return _lora_ok["ok"]


def capabilities():
    caps = ["lora"] if _lora_ready() else []
    try:
        import numpy  # noqa: F401
        if all(os.access(os.path.join(BIN_DIR, b), os.X_OK) for b in ("meteor_demod", "meteor_decode")):
            caps.append("meteor")
    except ImportError:
        pass
    try:
        import decrire_images
        if decrire_images.available():
            caps.append("decrire_images")
    except Exception:
        pass
    try:  # sons Piper prepares d'avance pour le Pi (2026-10-19)
        import voix_piper
        if voix_piper.available():
            caps.append("voix")
    except Exception:
        pass
    if mac_voices():  # voix macOS dites en direct pour le Pi (2026-10-22)
        caps.append("voix_mac")
    if os.access(RADIO_DSD, os.X_OK):  # juges du scanner radio (2026-10-25, construire_dsd.sh)
        caps.append("radio_juges")
    if os.access(RADIO_DSD, os.X_OK):  # tickets partages : "ticket_sans_x" = ce que cette machine ne sait pas
        try:
            import tickets_partages as tp
            caps.append("tickets")
            toutes = list(tp.DONNEES_SON) + tp.epreuves_blu(["usb", "lsb"])
            caps += ["ticket_sans_" + e for e in tp.impossibles(toutes, _outils_tickets())]
        except Exception:
            traceback.print_exc()
    try:  # transcription du soir des prises validees (whisper.cpp)
        import whisper_radio
        if whisper_radio.disponible():
            caps.append("whisper")
    except Exception:
        pass
    try:  # examen des prises radio, touche E et passe de la nuit (2026-11-11, mac/analyse.py)
        import examen_mac
        if examen_mac.disponible():
            caps += ["examen", "examen_lot", "examen_serie"]
    except Exception:
        pass
    try:  # TETRA : decode en direct le flux rtl_tcp du Pi (2026-10-26, dsd-neo)
        import tetra_neo
        if tetra_neo.disponible():
            caps.append("tetra")
    except Exception:
        pass
    try:  # DMR/P25... en direct quand le Pi chauffe et delegue (2026-10-31, offload)
        import numerique_neo
        if numerique_neo.disponible():
            caps.append("numerique")
            # Banc de demodulation (2026-11-01) : AM/FM/BLU sur le meme IQ + preuve
            # de modulation ; le Pi lui confie alors ses candidats.
            import banc_demod  # noqa: F401
            caps.append("banc")
    except Exception:
        pass
    if WINDOWS:  # decodeurs du moteur Linux (distribution WSL "nearfield", 2026-12-04)
        caps += [c for c in pw.moteur_capacites() if c not in caps]
    try:  # travaux externes (2026-11-17) : logiciels installes a part, ex. agents de Prismaforge
        caps += [c for c in travaux_externes.capacites(EXTERNES) if c not in caps]
    except Exception:
        traceback.print_exc()
    if len(caps) > MAX_CAPACITES_BATTEMENT:
        # Au-dela, le module du pont refuse TOUT le battement : la machine paraitrait hors ligne. Celles du pont
        # d'abord, celles des logiciels externes ensuite ; ce qui depasse est dit au journal.
        if _capacites_coupees[0] != len(caps):
            _capacites_coupees[0] = len(caps)
            log("%d capacites, %d au plus dans un battement : sans %s" % (
                len(caps), MAX_CAPACITES_BATTEMENT, ", ".join(caps[MAX_CAPACITES_BATTEMENT:])))
        caps = caps[:MAX_CAPACITES_BATTEMENT]
    return caps


MAX_CAPACITES_BATTEMENT = 64   # pont/src/messages.rs, Message::Battement
_capacites_coupees = [0]


# --- juges du scanner radio (2026-10-25) ---------------------------------------------
# Le Pi confie un son brut du dongle et la liste des juges (modes de dsd-fme) a
# passer ; ils tournent ici en parallele, autant a la fois que la part libre de
# la machine le permet (puissance.py), et les verdicts repartent signes.
RADIO_DSD = os.path.join(HOME, "radio", "bin", "dsd-fme")


def _radio_juges(job, folder):
    from concurrent.futures import ThreadPoolExecutor
    import juges_radio
    p = job["params"]
    wav = os.path.join(folder, p["fichier"])
    juges = list(p.get("juges") or [])
    m = power(session_state()) or {}
    part = (m.get("disponible") or 0) / m["puissance"] if m.get("puissance") else 0.5
    workers = max(1, min(len(juges) or 1, int(round((m.get("coeurs") or 2) * part))))

    def un(juge):
        voix = os.path.join(folder, "voix_%s.wav" % juge.lstrip("-"))
        return juge, juges_radio.juger(juge, wav, dsd=RADIO_DSD, voix=voix, priorite=("nice", "-n", "10"),
                                       garder=bool(p.get("garder_voix")))

    verdicts, sorties = {}, ["verdicts.json"]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for juge, (verdict, voix) in pool.map(un, juges):
            verdicts[juge] = verdict
            if voix:
                sorties.append(os.path.basename(voix))
    _write(os.path.join(folder, "verdicts.json"), verdicts)
    props = sum(1 for v in verdicts.values() if v.get("propose"))
    return "fait", sorties, "%d juges (%d a la fois), %d proposition%s" % (
        len(verdicts), workers, props, "s" if props > 1 else "")


# --- tickets partages (2026-11-04, tickets_partages.py) ----------------------------------
# Le Pi pose les sons sur le NAS ; ici on prend ce qu'on sait faire et on rend
# nos verdicts sur le ticket. Reveille par le Pi (message "tickets") ; le NAS
# n'est relu qu'au rythme du filet de securite (SCAN_SEC). Le Pi donne le nom du
# ticket : le cache SMB de macOS cache un dossier neuf une trentaine de secondes.
_tickets_reveil = threading.Event()
_tickets_attendus = {}             # {ticket annonce: on cesse de le guetter a}
TICKET_ATTENTE_SEC = 20


def _outil_radio(nom):
    chemin = os.path.join(HOME, "radio", "bin", nom)
    return chemin if os.access(chemin, os.X_OK) else None


def _outils_tickets():
    deco = os.path.join(HOME, "decodeurs")
    return {"dsd": _outil_radio("dsd-fme"), "multimon": _outil_radio("multimon-ng"),
            "direwolf": _outil_radio("direwolf"), "direwolf_conf": os.path.join(deco, "direwolf_donnees.conf"),
            "python_sstv": os.path.join(HOME, "py311", "bin", "python"),
            "sstv_script": os.path.join(deco, "sstv_veille.py"),
            "freedv": _outil_radio("freedv_rx"), "jt9": _outil_radio("jt9")}


def _part_de_tickets():
    m = power(session_state()) or {}
    part = (m.get("disponible") or 0) / m["puissance"] if m.get("puissance") else 0.5
    return max(1, int(round((m.get("coeurs") or 2) * part)))


def _tickets_boucle():
    import tickets_partages as tp
    sys.path.insert(0, os.path.join(HOME, "decodeurs"))
    outils = _outils_tickets()
    while True:
        _tickets_reveil.wait(1 if _tickets_attendus else SCAN_SEC)
        _tickets_reveil.clear()
        for tid, jusque in list(_tickets_attendus.items()):
            if time.time() > jusque:
                _tickets_attendus.pop(tid, None)
        conf = config()
        for pi, card in bridges().items():
            link = _links.get(pi)
            if not link or not link.direct:
                continue
            epingle = _epingle(pi) if pont2 is not None else None
            if epingle and _identite_existe():  # parc migre : tickets signes en v2 (notre puce)
                moi = _mon_coffre()
                cle = tp.CleV2(moi, epingle["parc"])
                cles = {pi: tp.cle_v2(epingle["ordonnateur"], epingle["parc"]),
                        conf["id"]: tp.cle_v2(moi.cle_publique(), epingle["parc"])}
            elif card.get("cle"):
                cle = key()
                cles = {pi: card["cle"], conf["id"]: proto.public_b64(key())}
            else:
                continue
            try:
                share = find_share(card)
                if not share:
                    continue
                encore = True
                while encore:
                    encore = False
                    for tid in sorted(set(tp.ouverts(share)) | set(_tickets_attendus)):
                        if tp.existe(share, tid):
                            _tickets_attendus.pop(tid, None)
                        fait = tp.travailler(share, tid, conf["id"], conf["nom"], cle, cles, outils,
                                             _part_de_tickets(), priorite=("nice", "-n", "10"))
                        if fait:
                            encore = True
                            log("%s : ticket %s, %d epreuves" % (pi, tid, fait))
            except Exception:
                traceback.print_exc()


# --- voix macOS en direct (2026-10-22) ---------------------------------------------
# Le Pi demande "dire" {id, texte, voix, debit} par la liaison ; la machine fait
# parler "say" dans un fichier et renvoie le son en morceaux signes ("son", PCM
# 16 bits mono a SAY_RATE Hz, en base64), puis "son_fin". Aucun port a ouvrir :
# tout passe par la connexion que le Mac a deja etablie vers le Pi.
SAY = "/usr/bin/say"
# Sous Windows : les voix de Windows par pf-voix (tools/pf-voix, 2026-12-04), meme protocole (« voix_mac »).
VOIX_WINDOWS = os.path.join(HOME, "bin", "pf-voix.exe")
SAY_RATE = 22050
SAY_CHUNK = 36000          # octets PCM par message (ligne < MAX_LINE une fois en base64)
# Jusqu'a quand une voix de cette machine se fait entendre sur le Pi (2026-12-01) : les logiciels de la machine qui
# parlent eux-memes (voix locale) attendent la fin au lieu de parler par-dessus. Donnee locale, estimee : chaque
# phrase envoyee prolonge de sa duree, plus la latence du Pi.
DIFFUSION = os.path.join(os.path.dirname(os.path.abspath(__file__)), "diffusion.json")
DIFFUSION_LATENCE_S = 0.6
DIFFUSION_RETARD_MAX_S = 15     # file de phrases deja annoncees, au plus
SAY_WPM = 185              # debit "+0%" en mots par minute
SAY_LOCALES = ("fr_",)
_mac_voices = {"t": 0, "liste": []}


def mac_voices():
    """Noms des voix macOS en francais installees (liste relue toutes les heures). Sous Windows : celles de
    Windows (Hortense, Julie, Paul...)."""
    if WINDOWS:
        if time.time() - _mac_voices["t"] > 3600:
            _mac_voices.update(t=time.time(), liste=pw.voix_windows(VOIX_WINDOWS))
        return _mac_voices["liste"]
    if not os.access(SAY, os.X_OK):
        return []
    if time.time() - _mac_voices["t"] > 3600:
        voices = []
        try:
            out = subprocess.run([SAY, "-v", "?"], capture_output=True, text=True, timeout=20).stdout
            for line in out.splitlines():
                m = re.match(r"^(.+?)\s+([a-z]{2}_[A-Z]{2})\s+#", line)
                if m and m.group(2).startswith(SAY_LOCALES):
                    voices.append(m.group(1).strip())
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:  # voix neurales de la machine (2026-12-01, voix_neurale.py) : annoncees avec celles de say
            import voix_neurale
            voices += voix_neurale.noms()
        except Exception:
            pass
        _mac_voices.update(t=time.time(), liste=voices)
    return _mac_voices["liste"]


def _say_rate(debit):
    try:
        pct = float(str(debit or "0").strip().rstrip("%") or 0)
    except ValueError:
        pct = 0.0
    return str(int(SAY_WPM * max(0.3, 1 + pct / 100)))


def noter_diffusion(secondes, chemin=None):
    """Une phrase de `secondes` part se faire entendre sur le Pi : diffusion.json {"jusqu_a"} prolonge."""
    chemin = chemin or DIFFUSION
    try:
        try:
            with open(chemin, encoding="utf-8") as f:
                avant = float(json.load(f).get("jusqu_a") or 0)
        except (OSError, ValueError, TypeError, AttributeError):
            avant = 0.0
        # Borne : une phrase calculee d'avance pour le cache du Pi (voix_preparer) n'est pas jouee tout de suite ;
        # sans borne, ces phrases s'additionnaient (une heure d'avance le 01/12 : les logiciels du Mac se taisaient).
        maintenant = time.time() + DIFFUSION_LATENCE_S
        jusqu_a = min(max(avant, maintenant) + max(0.0, secondes),
                      maintenant + max(0.0, secondes) + DIFFUSION_RETARD_MAX_S)
        tmp = chemin + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"jusqu_a": jusqu_a}, f)
        os.replace(tmp, chemin)
    except OSError:
        pass


def _duree_wav(w):
    try:
        return w.getnframes() / float(w.getframerate() or 1)
    except Exception:
        return 0.0


def say_to_pi(link, msg):
    import base64
    import tempfile
    import wave
    req = msg.get("id")
    voice = msg.get("voix")
    text = (msg.get("texte") or "").strip()
    if not req or voice not in mac_voices() or not text:
        link.send({"type": "son_fin", "reponse_a": req, "ok": False, "erreur": "voix ou texte invalide"})
        return
    try:
        import voix_neurale
        neurale = voix_neurale.identifiant(voice)
    except Exception:
        neurale = None
    if neurale:
        return neurale_to_pi(link, req, neurale, text)
    tmp = tempfile.mkdtemp(prefix="voix_mac_")
    try:
        src, wav = os.path.join(tmp, "texte.txt"), os.path.join(tmp, "son.wav")
        if WINDOWS:
            pw.dire(VOIX_WINDOWS, voice, text, int(_say_rate(msg.get("debit"))) / float(SAY_WPM), wav, SAY_RATE)
        else:
            with open(src, "w", encoding="utf-8") as f:
                f.write(text)
            subprocess.run([SAY, "-v", voice, "-r", _say_rate(msg.get("debit")), "-f", src, "-o", wav,
                            "--data-format=LEI16@%d" % SAY_RATE], capture_output=True, timeout=60)
        with wave.open(wav) as w:
            if w.getnchannels() != 1 or w.getsampwidth() != 2:
                raise ValueError("format inattendu")
            noter_diffusion(_duree_wav(w))
            n = 0
            while True:
                data = w.readframes(SAY_CHUNK // 2)
                if not data:
                    break
                if not link.send({"type": "son", "reponse_a": req, "n": n,
                                  "pcm": base64.b64encode(data).decode()}):
                    return
                n += 1
        link.send({"type": "son_fin", "reponse_a": req, "ok": True, "taux": SAY_RATE})
    except Exception as exc:
        log("voix mac : %r" % exc)
        link.send({"type": "son_fin", "reponse_a": req, "ok": False, "erreur": repr(exc)[:200]})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def neurale_to_pi(link, req, voix, text):
    """Voix neurale (voix_neurale.py) : le texte decoupe en phrases, chaque phrase envoyee des qu'elle est prete
    (le Pi la joue pendant que la suivante se calcule). Meme format que say : PCM 16 bits mono a SAY_RATE Hz."""
    import base64
    import wave
    import voix_neurale
    n = 0
    try:
        for wav in voix_neurale.Client().morceaux(text, voix, SAY_RATE):
            try:
                with wave.open(wav) as w:
                    if w.getnchannels() != 1 or w.getsampwidth() != 2 or w.getframerate() != SAY_RATE:
                        raise ValueError("format inattendu")
                    noter_diffusion(_duree_wav(w))
                    while True:
                        data = w.readframes(SAY_CHUNK // 2)
                        if not data:
                            break
                        if not link.send({"type": "son", "reponse_a": req, "n": n,
                                          "pcm": base64.b64encode(data).decode()}):
                            return
                        n += 1
            finally:
                try:
                    os.remove(wav)
                except OSError:
                    pass
        link.send({"type": "son_fin", "reponse_a": req, "ok": True, "taux": SAY_RATE})
    except Exception as exc:
        log("voix neurale : %r" % exc)
        link.send({"type": "son_fin", "reponse_a": req, "ok": n > 0, "erreur": repr(exc)[:200]})


def personnage_to_pi(link, msg):
    """Personnage d'une voix neurale (2026-12-01, commande voix du Pi) : "essai" renvoie la presentation dite dans
    la voix decrite (son puis son_fin, comme "dire", avec l'identifiant de l'essai dans "essai") ; "enregistrer" et
    "retirer" changent les voix annoncees au Pi (relues au battement)."""
    import base64
    import wave
    req = msg.get("id")
    try:
        import voix_neurale
        r = voix_neurale.Client().personnage(msg.get("action"), msg.get("nom"), msg.get("description"),
                                             msg.get("essai"), SAY_RATE)
    except Exception as exc:
        link.send({"type": "son_fin", "reponse_a": req, "ok": False, "erreur": str(exc)[:300]})
        return
    _mac_voices["t"] = 0                    # la liste des voix change : relue au prochain battement
    if msg.get("action") != "essai":
        link.send({"type": "son_fin", "reponse_a": req, "ok": True})
        return
    n = 0
    try:
        with wave.open(r["wav"]) as w:
            while True:
                data = w.readframes(SAY_CHUNK // 2)
                if not data:
                    break
                if not link.send({"type": "son", "reponse_a": req, "n": n, "pcm": base64.b64encode(data).decode()}):
                    return
                n += 1
        # L'identifiant de l'essai revient au Pi : il le redonne pour "enregistrer" ce son-la.
        link.send({"type": "son_fin", "reponse_a": req, "ok": True, "taux": SAY_RATE, "essai": r["essai"]})
    except Exception as exc:
        log("personnage : %r" % exc)
        link.send({"type": "son_fin", "reponse_a": req, "ok": False, "erreur": repr(exc)[:200]})
    finally:
        try:
            os.remove(r["wav"])
        except OSError:
            pass


# --- TETRA en direct (2026-10-26) ---------------------------------------------------
# Le Pi sert son dongle par rtl_tcp pendant une fenetre du scanner et demande
# "tetra" {id, host, port, freq_hz, gain, secondes} par la liaison ; cette
# machine decode (dsd-neo -fT, bridge/tetra_neo.py), renvoie l'identite reseau
# (metadonnees en clair) par "tetra_resultat", et, si une voix EN CLAIR a ete
# synthetisee, la renvoie d'abord en morceaux "tetra_voix" (PCM 16 bits mono
# 48 kHz, base64) -- jamais rien de dechiffre. Le Pi ne decode jamais lui-meme.
TETRA_CHUNK = 36000        # octets PCM par message (ligne < MAX_LINE une fois en base64)


def _decoder(module, *args, **kwargs):
    """decoder() de tetra_neo / numerique_neo : ici, ou par le moteur Linux sous Windows (dsd-neo y tourne)."""
    if WINDOWS:
        return pw.appel_moteur(module.__name__, "decoder", args, kwargs)
    return module.decoder(*args, **kwargs)


def tetra_to_pi(link, msg):
    import base64
    import wave
    import tetra_neo
    rid = msg.get("id")
    if not rid:
        return
    try:
        res = _decoder(tetra_neo, msg["host"], msg["port"], msg["freq_hz"], msg.get("gain", 32),
                       msg.get("secondes", 12), ppm=msg.get("ppm", 0), max_seconds=msg.get("max_secondes"))
    except Exception as exc:
        link.send({"type": "tetra_resultat", "reponse_a": rid, "ok": False, "erreur": repr(exc)[:200]})
        return
    tmp = res.pop("_tmp", None)
    voix_envoyee = False
    try:
        voix = res.get("voix_wav")
        if voix and os.path.exists(voix):
            try:
                with wave.open(voix) as w:
                    taux = w.getframerate()
                    ch = w.getnchannels()
                    # dsd-neo ecrit -w en STEREO (2 voies, 8 kHz) : on ramene en
                    # mono, sinon la voix TETRA en clair n'arrivait JAMAIS au Pi
                    # (doctrine : capter la voix TETRA a tout prix ; bug 2026-10-31).
                    if w.getsampwidth() == 2 and ch in (1, 2):
                        n = 0
                        while True:
                            data = w.readframes(TETRA_CHUNK // 2)
                            if not data:
                                break
                            if ch == 2:
                                data = son_pcm.tomono(data, 2, 0.5, 0.5)
                            if not link.send({"type": "tetra_voix", "reponse_a": rid, "n": n,
                                              "taux": taux, "pcm": base64.b64encode(data).decode()}):
                                break
                            n += 1
                        voix_envoyee = n > 0
            except Exception as exc:
                log("tetra voix illisible : %r" % exc)
        link.send({"type": "tetra_resultat", "reponse_a": rid, "ok": bool(res.get("ok")),
                   "erreur": res.get("erreur"), "reseau": res.get("reseau") or {},
                   "bsch": res.get("bsch", 0), "sysinfo": res.get("sysinfo", 0),
                   "enc": res.get("enc") or [], "clair": bool(res.get("clair")),
                   "mac_resource": res.get("mac_resource", 0), "clip": bool(res.get("clip")),
                   "voix": voix_envoyee, "resume": tetra_neo.resume_fr(res),
                   "activite": res.get("activite") or {}, "duree": res.get("duree")})
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def numerique_to_pi(link, msg):
    """Decodage numerique en direct (DMR/P25... -fa, numerique_neo) demande
    par le Pi quand il delegue pour se refroidir. Renvoie les metadonnees en
    clair par "numerique_resultat" et, si une voix EN CLAIR a ete synthetisee,
    la renvoie d'abord en morceaux "numerique_voix" (PCM 16 bits mono, base64).
    Jamais rien de dechiffre. Calque de tetra_to_pi."""
    import base64
    import wave
    import numerique_neo
    rid = msg.get("id")
    if not rid:
        return
    try:
        res = _decoder(numerique_neo, msg["host"], msg["port"], msg["freq_hz"], msg.get("gain", 32),
                       msg.get("secondes", 8), ppm=msg.get("ppm", 0),
                       max_seconds=msg.get("max_secondes"), mode=msg.get("mode", "-fa"),
                       banc=bool(msg.get("banc")), modes_seul=msg.get("modes"))
    except Exception as exc:
        link.send({"type": "numerique_resultat", "reponse_a": rid, "ok": False, "erreur": repr(exc)[:200]})
        return
    tmp = res.pop("_tmp", None)

    def _streamer(chemin, kind):
        """Envoie un wav 16 bits en morceaux base64 (type `kind`), ramene en
        MONO. dsd-neo ecrit la voix de synthese (-w) en STEREO (2 voies, 8 kHz) :
        sans ce repli mono, la voix numerique en clair n'arrivait jamais au Pi
        (bug 2026-10-31). L'audio FM brut (-6) est deja mono. Rend le taux, ou
        None si rien envoye."""
        if not (chemin and os.path.exists(chemin)):
            return None
        try:
            with wave.open(chemin) as w:
                taux = w.getframerate()
                ch = w.getnchannels()
                if w.getsampwidth() != 2 or ch not in (1, 2):
                    return None
                n = 0
                while True:
                    data = w.readframes(TETRA_CHUNK // 2)
                    if not data:
                        break
                    if ch == 2:
                        data = son_pcm.tomono(data, 2, 0.5, 0.5)
                    if not link.send({"type": kind, "reponse_a": rid, "n": n,
                                      "taux": taux, "pcm": base64.b64encode(data).decode()}):
                        break
                    n += 1
                return taux if n > 0 else None
        except Exception as exc:
            log("%s illisible : %r" % (kind, exc))
            return None

    voix_envoyee = False
    audio_envoye = False
    try:
        # Voix NUMERIQUE en clair (-w) et/ou audio ANALOGIQUE (-6) : les deux
        # flux possibles d'une demod complete. Jamais rien de dechiffre.
        voix_envoyee = _streamer(res.get("voix_wav"), "numerique_voix") is not None
        audio_envoye = _streamer(res.get("audio_wav"), "numerique_audio") is not None
        flux_envoye = _streamer(res.get("flux_wav"), "numerique_flux") is not None
        # Banc (2026-11-01) : un son par modulation, chacun sous son propre type.
        banc_envoye = [m for m, chemin in sorted((res.get("banc") or {}).items())
                       if _streamer(chemin, "numerique_banc_" + m) is not None]
        # Chaque juge numerique qui a une voix en clair, pas seulement le gagnant.
        rendus_meta = []
        for r in res.get("rendus") or []:
            mode = str(r.get("mode") or "")
            envoye = False
            if r.get("voix") and not r.get("chiffre"):
                envoye = _streamer(r.get("wav"), "numerique_rendu_" + mode.lstrip("-")) is not None
            rendus_meta.append({"mode": mode, "protocole": r.get("protocole"),
                                "confirme": bool(r.get("confirme")), "hits": r.get("hits") or 0,
                                "rms": r.get("rms") or 0, "chiffre": bool(r.get("chiffre")),
                                "voix": envoye})
        link.send({"type": "numerique_resultat", "reponse_a": rid, "ok": bool(res.get("ok")),
                   "erreur": res.get("erreur"), "protocole": res.get("protocole"),
                   "meta": res.get("meta") or {}, "chiffre": bool(res.get("chiffre")),
                   "clair": bool(res.get("clair")), "voix": voix_envoyee, "audio": audio_envoye, "flux": flux_envoye,
                   "numerique_confirme": bool(res.get("numerique_confirme")),
                   "digital_actif": bool(res.get("digital_actif")), "sync_hits": res.get("sync_hits"),
                   "voix_rms": res.get("voix_rms"), "audio_rms": res.get("audio_rms"),
                   "resume": numerique_neo.resume_fr(res), "duree": res.get("duree"),
                   "banc": banc_envoye, "banc_preuve": res.get("banc_preuve"), "preuve": res.get("preuve"),
                   "rendus": rendus_meta})
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


_last_locked = {}


def session_state():
    """Etat de la session macOS, envoye au Pi a chaque battement (2026-10-14) :
    ecran verrouille ou non, et depuis combien de secondes personne n'a touche
    clavier ni souris. Lu par ioreg : le Python des outils de developpement n'a
    pas PyObjC. Un changement de verrouillage est note au journal du pont."""
    if WINDOWS:
        state = pw.etat_session()
        if "verrouille" in state and _last_locked.get("v") != state["verrouille"]:
            if "v" in _last_locked:
                log("poste %s" % ("verrouille" if state["verrouille"] else "deverrouille"))
            _last_locked["v"] = state["verrouille"]
        return state
    import plistlib
    state = {}
    try:
        out = subprocess.run(["ioreg", "-n", "Root", "-d1", "-a"], capture_output=True, timeout=5).stdout
        users = plistlib.loads(out).get("IOConsoleUsers", [])
        me = next((u for u in users if u.get("kCGSSessionOnConsoleKey")), None)
        state["session_ouverte"] = me is not None
        state["verrouille"] = bool(me and me.get("CGSSessionScreenIsLocked"))
    except Exception:
        pass
    try:
        out = subprocess.run(["ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True, text=True, timeout=5).stdout
        m = re.search(r'"HIDIdleTime" = (\d+)', out)
        if m:
            state["inactif_s"] = int(m.group(1)) // 1_000_000_000
    except Exception:
        pass
    if "verrouille" in state and _last_locked.get("v") != state["verrouille"]:
        if "v" in _last_locked:
            log("ecran %s" % ("verrouille" if state["verrouille"] else "deverrouille"))
        _last_locked["v"] = state["verrouille"]
    return state


def power(etat=None):
    """Puissance reelle et disponibilite du moment (puissance.py), envoyees au Pi
    a chaque battement (2026-10-25) : il confie chaque travail a la machine qui
    finira le plus tot. Jamais bloquant : une mesure ratee n'envoie rien."""
    try:
        import puissance
        return puissance.mesure(os.path.join(HOME, "puissance_etalon.json"), etat)
    except Exception:
        traceback.print_exc()
        return None


def _attributed_elsewhere(folder):
    """Le Pi a confie ce travail a une AUTRE machine (attribution.json, 2026-10-25),
    et elle a encore le temps de le prendre : on le lui laisse."""
    a = _read(os.path.join(folder, "attribution.json"))
    return bool(a and a.get("pour") not in (None, config()["id"]) and a.get("jusqu", 0) > time.time())


def preavis_recu(link, msg):
    """Preavis du Pi (arret, orage) : passe aux logiciels installes a part, qui se mettent en
    securite ; nearfield ne decide rien d'autre. Reponse : prets ou non."""
    donnees = msg.get("donnees") if isinstance(msg.get("donnees"), dict) else {}
    delai = donnees.get("delai_max_s") if isinstance(donnees.get("delai_max_s"), int) else 90
    log("%s : preavis %s %s" % (link.pi, msg.get("genre"), donnees.get("niveau") or donnees.get("action") or ""))
    try:
        pret, attente = travaux_externes.preavis(EXTERNES, {"id": msg.get("id"), "genre": msg.get("genre"),
                                                            "donnees": donnees},
                                                 max(5, min(int(delai) - 5, 85)))
    except Exception as exc:
        log("preavis : %r" % (exc,))
        pret, attente = False, None
    link.send({"type": "preavis_recu", "reponse_a": msg.get("id"), "pret": pret, "attente_s": attente})


def etats_externes():
    """Etat que chaque logiciel installe a part veut faire connaitre (travaux_externes :
    programme --etat) ; nearfield le transporte sans le lire. Jamais bloquant."""
    try:
        return travaux_externes.etats(EXTERNES) or None
    except Exception:
        return None


def network_identity():
    """(adresse materielle, [ips]) de l'interface de la route par defaut."""
    iface, mac, ips = None, None, []
    if WINDOWS:
        return pw.identite_reseau()
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["route", "-n", "get", "default"], capture_output=True, text=True).stdout
            m = re.search(r"interface:\s*(\S+)", out)
            iface = m.group(1) if m else None
            out = subprocess.run(["ifconfig", iface], capture_output=True, text=True).stdout if iface else ""
            m = re.search(r"ether\s+([0-9a-f:]{17})", out)
            mac = m.group(1) if m else None
            ips = re.findall(r"inet\s+(\d+\.\d+\.\d+\.\d+)", out)
        else:
            out = subprocess.run(["ip", "-o", "route", "get", "1.1.1.1"], capture_output=True, text=True).stdout
            m = re.search(r"dev\s+(\S+).*src\s+(\S+)", out)
            if m:
                iface, ips = m.group(1), [m.group(2)]
                with open("/sys/class/net/%s/address" % iface) as f:
                    mac = f.read().strip()
    except (OSError, IndexError):
        pass
    return mac, ips


def _montages_smb():
    """[(hote/partage en minuscules, point de montage)] des partages SMB montes (mount)."""
    try:
        out = subprocess.run(["mount"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    sortie = []
    for line in out.splitlines():
        m = re.match(r"//(\S+?) on (\S+) \((smbfs|cifs)", line)
        if m:
            source = m.group(1).split(";")[-1].split("@")[-1].lower()
            sortie.append((source, m.group(2)))
    return sortie


def _source_du_montage(url):
    """smb://vador@deepspace9.local/server -> deepspace9.local/server."""
    m = re.match(r"smb://(?:[^@/]*@)?([^/]+)/([^/?#]+)", url or "")
    return ("%s/%s" % (m.group(1), m.group(2))).lower() if m else None


_MOUNT_PREFIXE = "/Volumes/"


def _partage_remonte_ailleurs(card, montages=None):
    """Le dossier du pont quand macOS a remonte le meme partage sous un autre nom (/Volumes/server-2 apres une
    coupure reseau : 2026-12-13, le pont du Mac cherchait /Volumes/server, lancait un « mount volume » qui ne rendait
    jamais la main, et plantait toutes les 2 minutes sans prendre ses travaux)."""
    partage = (card or {}).get("partage") or ""
    source = _source_du_montage((card or {}).get("montage"))
    if not source or not partage.startswith(_MOUNT_PREFIXE):
        return None
    ancien = _MOUNT_PREFIXE + partage[len(_MOUNT_PREFIXE):].split("/", 1)[0]
    for src, point in (montages if montages is not None else _montages_smb()):
        if src == source and point != ancien:
            chemin = point + partage[len(ancien):]
            if os.path.isdir(os.path.dirname(chemin)):
                return chemin
    return None


def find_share(card=None):
    """Dossier du pont sur le NAS ; le cherche aussi la ou le partage est vraiment monte, puis essaie de le
    remonter s'il manque. Un montage qui ne rend pas la main ne fait jamais tomber le pont."""
    candidates = ([card["partage"]] if card and card.get("partage") else []) + SHARE_GUESSES
    for path in candidates:
        if os.path.isdir(os.path.dirname(path)):
            os.makedirs(path, exist_ok=True)
            return path
    ailleurs = _partage_remonte_ailleurs(card) if card else None
    if ailleurs:
        os.makedirs(ailleurs, exist_ok=True)
        return ailleurs
    if card and card.get("montage") and sys.platform == "darwin":
        try:
            subprocess.run(["osascript", "-e", 'mount volume "%s"' % card["montage"]],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        except (OSError, subprocess.SubprocessError) as exc:
            print("[pont] partage %s non remonte : %s" % (card["montage"], exc), flush=True)
            return None
        if os.path.isdir(os.path.dirname(card["partage"])):
            return card["partage"]
        ailleurs = _partage_remonte_ailleurs(card)
        if ailleurs:
            return ailleurs
    return None


def _mount_url(path):
    """URL smb:// du partage qui contient path (pour le remonter apres la veille)."""
    if WINDOWS:  # \\serveur\partage : Windows le rouvre tout seul avec le mot de passe enregistre
        return pw.racine_partage(path)
    try:
        out = subprocess.run(["mount"], capture_output=True, text=True).stdout
    except OSError:
        return None
    best = None
    for line in out.splitlines():
        m = re.match(r"//(\S+?) on (\S+) \((smbfs|cifs)", line)
        if m and path.startswith(m.group(2) + "/") and (not best or len(m.group(2)) > len(best[1])):
            best = ("smb://" + m.group(1).split(";")[-1], m.group(2))
    return best[0] if best else None


# --- appairage ------------------------------------------------------------------------

def pairing_wait():
    """Etape 1 : rend ("OK", pi, code) ou ("ERREUR", message)."""
    conf = config()
    share = find_share()
    if not share:
        return "ERREUR", "Je ne trouve pas le disque partagé du NAS. Monte le partage server, puis recommence."
    if pont2 is not None:
        return _pairing_wait_v2(conf, share)
    return _pairing_wait_v1(conf, share)


def _pairing_wait_v1(conf, share):
    request_path = os.path.join(share, "appairage", "demande.json")
    deadline = time.time() + PAIRING_WAIT_SEC
    while time.time() < deadline:
        request = _read(request_path)
        if request and request.get("cle") and time.time() - request.get("t", 0) < PAIRING_WAIT_SEC:
            break
        time.sleep(2)
    else:
        return "ERREUR", "Le Pi ne s'est pas manifesté en trois minutes. Appairage abandonné."
    my_pub = proto.public_b64(key())
    mac, ips = network_identity()
    _write(os.path.join(share, "appairage", "reponse-%s.json" % conf["id"]),
           {"id": conf["id"], "nom": conf["nom"], "cle": my_pub, "capacites": capabilities(),
            "adresse_materielle": mac, "ips": ips, "systeme": platform.platform(terse=True), "t": time.time()})
    code = proto.pairing_code(request["cle"], my_pub)
    _write(PENDING, {"demande": request, "partage": share, "code": code, "t": time.time()})
    return "OK", request.get("pi", "inconnu"), " ".join(code)


def _accord(pending):
    """Accord du Pi : "ok" (valide et enregistre), "faux", ou None (pas encore)."""
    conf = config()
    request, share = pending["demande"], pending["partage"]
    accord_path = os.path.join(share, "appairage", "accord-%s.json" % conf["id"])
    accord = _read(accord_path)
    if not accord:
        return None
    if not (accord.get("compagnon") == conf["id"] and accord.get("cle_compagnon") == proto.public_b64(key())
            and proto.verify(request["cle"], accord, max_age=None)):
        return "faux"
    pi = request["pi"]
    _write(os.path.join(BRIDGES, pi + ".json"),
           {"pi": pi, "cle": request["cle"], "hote": request.get("hote"), "ip": request.get("ip"),
            "port": request.get("port", proto.PORT), "partage": share, "montage": _mount_url(share),
            "appaire": time.time()})
    _remove(accord_path)
    return "ok"


def _francais(script):
    """Le dialogue est affiché par « System Events », qui est en français : affiché par
    osascript (sans traduction), VoiceOver le lisait avec une voix anglaise (2026-11-16)."""
    return 'tell application "System Events"\n%s\nend tell' % script


def _ask(question, wait_while):
    """Question Oui / Non dans un dialogue systeme (langue du systeme, lu par
    VoiceOver). Le dialogue est ferme tout seul si wait_while() rend False
    (l'autre machine a deja tranche) : rend "Oui", "Non" ou None."""
    if WINDOWS:
        r = pw.oui_non("Appairage nearfield", question, continuer=wait_while)
        return None if r is None else ("Oui" if r else "Non")
    script = ('activate\ndisplay dialog %s with title "Appairage" buttons {"Non", "Oui"} default button "Oui"'
              % json.dumps(question, ensure_ascii=False))
    proc = subprocess.Popen(["osascript", "-e", _francais(script)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True)
    while proc.poll() is None:
        if not wait_while():
            proc.terminate()
            return None
        time.sleep(0.5)
    out = proc.stdout.read()
    return "Oui" if "Oui" in out else "Non"


def pairing_decide():
    """Etape 2 : dialogue du code. Valider d'un seul cote suffit : Oui ici
    (le Pi suit tout seul), ou Entree sur le Pi (ce dialogue se ferme)."""
    conf = config()
    pending = _read(PENDING)
    if not pending:
        return "ERREUR", "Aucun appairage en cours."
    if pending.get("v2"):
        return _pairing_decide_v2(conf, pending)
    request, share = pending["demande"], pending["partage"]
    pi = request.get("pi", "inconnu")
    done = "Pont créé avec %s : nos clés sont échangées. Le service s'y connecte dans quelques secondes." % pi
    state = {}

    def still_waiting():
        state["accord"] = _accord(pending)
        return state["accord"] is None

    try:
        answer = _ask("Pi trouvé : %s.\nCode : %s.\n\nSi le Pi affiche le même code, valide ici ou sur la console "
                      "du Pi : l'autre suivra tout seul." % (pi, " ".join(pending["code"])), still_waiting)
        if answer is None:  # le Pi a tranche pendant que le dialogue etait ouvert
            if state.get("accord") == "ok":
                return "OK", "Le Pi a validé le code. " + done
            return "ERREUR", "L'accord reçu n'est pas signé par ce Pi. Rien n'est enregistré."
        if answer == "Non":
            _write(os.path.join(share, "appairage", "refus-%s.json" % conf["id"]), {"t": time.time()})
            return "OK", "Appairage refusé, rien n'est enregistré. Le Pi ferme son dialogue tout seul."
        _write(os.path.join(share, "appairage", "confirme-%s.json" % conf["id"]),
               proto.sign(key(), {"type": "confirme", "pi": pi, "compagnon": conf["id"], "cle_pi": request["cle"]}))
        deadline = time.time() + 60
        while time.time() < deadline:
            result = _accord(pending)
            if result == "ok":
                return "OK", done
            if result == "faux":
                return "ERREUR", "L'accord reçu n'est pas signé par ce Pi. Rien n'est enregistré."
            time.sleep(0.5)
        return "ERREUR", "Le Pi n'a pas répondu. Est-il toujours en mode appairage ?"
    finally:
        _remove(PENDING)


# --- appairage v2 (Prismaforge/specs/protocole-v2.md §3 ; lib/pont_v2.py cote Pi) ---------
# Code de 6 chiffres, dit en 3 paires ; la personne valide sur LES DEUX machines. On
# s'engage sur notre cle avant de connaitre l'alea du Pi.

def _programme_puce():
    """Programme de la Secure Enclave, ou None (repli : cle logicielle).
    NEARFIELD_PUCE=non : jamais de puce ; NEARFIELD_PUCE=<chemin> : ce programme."""
    choix = os.environ.get("NEARFIELD_PUCE", "")
    if choix.lower() in ("non", "0", "logiciel"):
        return None
    if choix:
        return choix
    return PUCE if os.path.isfile(PUCE) else None


def _identite_existe():
    return any(os.path.lexists(os.path.join(V2_DIR, n)) for n in ("identite.puce", "identite.pem"))


def _mon_coffre():
    """Notre identite v2 : la Secure Enclave (identite.puce) quand elle existe, sinon la
    cle logicielle (identite.pem) ; une identite neuve va dans la puce si elle repond."""
    os.makedirs(V2_DIR, mode=0o700, exist_ok=True)
    return pont2.Coffre.identite(V2_DIR, _programme_puce())


def _rotation_voulue():
    """Identite encore logicielle alors que la Secure Enclave repond : a faire passer."""
    prog = _programme_puce()
    return bool(prog and not os.path.lexists(os.path.join(V2_DIR, "identite.puce"))
                and _identite_existe() and pont2.Coffre.puce_disponible(prog))


def _pairing_wait_v2(conf, share):
    dossier = os.path.join(share, "appairage", "v2")
    deadline = time.time() + PAIRING_WAIT_SEC
    ouvert = None
    while time.time() < deadline:
        ouvert = _read(os.path.join(dossier, "ouvert.json"))
        if ouvert and ouvert.get("parc") and time.time() - ouvert.get("t", 0) < PAIRING_WAIT_SEC:
            break
        if _read(os.path.join(share, "appairage", "demande.json")):
            break  # Pi encore en v1 : ancien appairage
        time.sleep(2)
    else:
        return "ERREUR", "Le Pi ne s'est pas manifesté en trois minutes. Appairage abandonné."
    if not ouvert or not ouvert.get("parc"):
        return _pairing_wait_v1(conf, share)
    os.makedirs(V2_DIR, mode=0o700, exist_ok=True)
    moi = _mon_coffre()
    transport = pont2.CleTransport()
    rejoignant = pont2.Rejoignant(moi.cle_publique(), transport.public)
    n = uuid.uuid4().hex[:12]
    _write(os.path.join(dossier, "engagement-%s.json" % n),
           {"engagement": rejoignant.engagement, "compagnon": conf["id"], "nom": conf["nom"],
            "capacites": capabilities(), "niveau": moi.niveau, "t": time.time()})
    presentation = None
    while time.time() < deadline:
        presentation = _read(os.path.join(dossier, "presentation-%s.json" % n))
        if presentation:
            break
        time.sleep(1)
    else:
        return "ERREUR", "Le Pi n'a pas répondu à notre engagement. Appairage abandonné."
    try:
        ma_presentation, code = rejoignant.recevoir(presentation.get("presentation"))
    except pont2.ErreurPont as exc:
        return "ERREUR", "Réponse du Pi invalide : %s" % exc
    _write(os.path.join(dossier, "revelation-%s.json" % n), {"presentation": ma_presentation})
    # La cle de transport du premier certificat doit survivre jusqu'a l'etape 2.
    attente = os.path.join(V2_DIR, "appairage")
    os.makedirs(attente, mode=0o700, exist_ok=True)
    transport.enregistrer(os.path.join(attente, "transport.cle"))
    _write(PENDING, {"v2": True, "n": n, "partage": share, "code": code, "ouvert": ouvert,
                     "ordonnateur": presentation["presentation"]["identite"], "t": time.time()})
    return "OK", ouvert.get("pi", "inconnu"), pont2.code_parle(code)


def _pairing_decide_v2(conf, pending):
    share, n, ouvert = pending["partage"], pending["n"], pending["ouvert"]
    dossier = os.path.join(share, "appairage", "v2")
    try:
        if os.environ.get("NEARFIELD_APPAIRAGE_AUTO"):
            # Poste HEADLESS (centrale de calcul sur serveur loué) : pas de dialogue système.
            # L'humain a déjà comparé le code via l'assistant du PC ; on poursuit sans redemander.
            print("Code : %s (comparé via l'assistant).\tAppairage headless, on attend le certificat..."
                  % pont2.code_parle(pending["code"]), flush=True)
            answer = "Oui"
        else:
            answer = _ask("Pi trouvé : %s.\nCode : %s.\n\nTape ce code sur le clavier du Pi, puis Entrée (le Pi "
                          "sonne trois notes montantes s'il est juste). Ensuite, choisis Oui ici."
                          % (ouvert.get("pi", "inconnu"), pont2.code_parle(pending["code"])),
                          lambda: True)
        if answer != "Oui":
            _write(os.path.join(dossier, "refus-%s.json" % n), {"t": time.time()})
            return "OK", "Appairage refusé, rien n'est enregistré. Le Pi ferme son dialogue tout seul."
        deadline = time.time() + 120
        while time.time() < deadline:
            reponse = _read(os.path.join(dossier, "certificat-%s.json" % n))
            if reponse:
                break
            time.sleep(1)
        else:
            return "ERREUR", "Le Pi n'a pas validé dans les deux minutes. Rien n'est enregistré."
        import base64
        parc = pending["ordonnateur"]
        if pont2.identifiant(parc) != reponse.get("parc"):
            return "ERREUR", "Le certificat ne vient pas du Pi dont on a comparé le code. Rien n'est enregistré."
        transport = pont2.CleTransport.charger(os.path.join(V2_DIR, "appairage", "transport.cle"))
        cert = reponse.get("objet")
        try:
            c = pont2.verifier_certificat(cert, parc, reponse["parc"], pont2.Revocations(), True)
            moi = _mon_coffre()
            if c["identite"] != moi.cle_publique() or base64.b64decode(c["transport"]) != transport.public:
                raise pont2.CertificatRefuse("ce certificat n'est pas le mien")
        except pont2.ErreurPont as exc:
            return "ERREUR", "Certificat refusé : %s. Rien n'est enregistré." % exc
        pi = reponse["parc"]
        _write(os.path.join(V2_DIR, "ponts", "%s.json" % pi), {"ordonnateur": parc, "parc": pi, "epingle": time.time()})
        _garder_v2(pi, transport, cert, int(reponse.get("port") or 47812))
        _write(os.path.join(BRIDGES, pi + ".json"),
               {"pi": pi, "nom": ouvert.get("pi"), "v2": True, "hote": ouvert.get("hote"), "ip": ouvert.get("ip"),
                "partage": share, "montage": _mount_url(share), "appaire": time.time()})
        return "OK", ("Pont créé avec %s (protocole v2) : nos clés sont échangées. Le service s'y connecte dans "
                      "quelques secondes." % ouvert.get("pi", pi))
    finally:
        _remove(PENDING)
        _remove(os.path.join(V2_DIR, "appairage", "transport.cle"))


def pairing_terminal():
    result = pairing_wait()
    if result[0] != "OK":
        print(result[1])
        return 1
    result = pairing_decide()
    print(result[1])
    return 0 if result[0] == "OK" else 1


def forget(pi):
    """Supprime le pont ; le Pi est prevenu par un message signe sur le NAS."""
    conf = config()
    card = bridges().get(pi)
    if not card:
        return "ERREUR", "Pas de pont avec %s." % pi
    share = find_share(card)
    epingle = _read(os.path.join(V2_DIR, "ponts", "%s.json" % pi))
    if share and pont2 is not None and epingle and _identite_existe():
        moi = _mon_coffre()  # retrait signe en v2
        _write(os.path.join(share, "revocations", conf["id"] + ".json"),
               moi.signer_objet({"type": "oubli", "parc": epingle["parc"], "id": "oubli-" + conf["id"],
                                 "compagnon": conf["id"], "pi": card.get("nom") or pi}))
    elif share:
        _write(os.path.join(share, "revocations", conf["id"] + ".json"),
               proto.sign(key(), {"type": "oubli", "compagnon": conf["id"], "pi": pi}))
    _remove(os.path.join(BRIDGES, pi + ".json"))
    _remove(os.path.join(STATS, pi + ".json"))
    _remove(os.path.join(_dossier_session(pi), "certificat.json"))
    _remove(os.path.join(_dossier_session(pi), "transport.cle"))
    return "OK", ("Pont avec %s supprimé%s." % (pi, "" if share else
                  ", mais le disque du NAS est absent : le Pi ne le saura qu'au prochain essai"))


# --- service ----------------------------------------------------------------------------

# Deux files : les rafales LoRa (petites, a annoncer tout de suite) ne doivent
# pas attendre derriere un passage Meteor de plusieurs minutes.
FAST = ("lora", "decrire_images", "radio_juges", "examen")
_queues = {"rapide": queue.Queue(), "lourd": queue.Queue()}
_links = {}  # pi -> Link


def _wake_workers(pi):
    # Au plus 2 avis en file : un decrire_images ne doit pas attendre le
    # balayage NAS (5 min) si le premier claim a rate (retard SMB).
    for q in _queues.values():
        if q.qsize() < 2:
            q.put(pi)


def _publier_reception(pi, card):
    """Notre cle de reception de la semaine, signee par notre identite v2, sur le NAS de
    ce Pi (protocole v2 §6.2) : de quoi nous chiffrer un contenu sensible."""
    epingle = _epingle(pi)
    share = find_share(card)
    if not epingle or not share or not _identite_existe():
        return
    try:
        import cles_reception
        if cles_reception.publier(V2_DIR, _mon_coffre(), epingle["parc"], share):
            log("%s : cle de reception publiee" % pi)
    except Exception as exc:
        log("%s : cle de reception non publiee (%r)" % (pi, exc))


def ouvrir_enveloppe(pi, enveloppe):
    """Ouvre une enveloppe que le Pi (son identite epinglee) nous a scellee."""
    import cles_reception
    return cles_reception.ouvrir(V2_DIR, _mon_coffre().id, _epingle(pi)["parc"], enveloppe)


def _nas_beat(pi, card):
    """Signe de vie signe sur le NAS : le Pi sait que la machine est la meme
    sans liaison directe (macOS peut refuser le reseau local a l'application,
    jamais le disque partage)."""
    share = find_share(card)
    if not share:
        return
    conf = config()
    mac, ips = network_identity()
    contenu = {"compagnon": conf["id"], "pi": pi, "nom": conf["nom"], "capacites": capabilities(),
               "adresse_materielle": mac, "ips": ips, "puissance": power(session_state())}
    epingle = _epingle(pi) if pont2 is not None else None
    if epingle and _identite_existe():  # Pi migre : signe par notre cle v2 (la puce)
        # Sans la puissance : ses nombres a virgule ne se signent pas (JCS, entiers seuls),
        # et le Pi ne lit du battement NAS que l'heure et les capacites.
        v2 = {k: v for k, v in contenu.items() if k != "puissance"}
        objet = _mon_coffre().signer_objet(dict(v2, type="battement_nas", parc=epingle["parc"],
                                                id="battement-%s" % conf["id"]))
    else:
        objet = proto.sign(key(), dict(contenu, type="battement"))
    _write(os.path.join(share, "compagnons", "%s.battement.json" % conf["id"]), objet)


class Link(threading.Thread):
    """Connexion au Pi : presentation signee, battements, avis de travail."""

    def __init__(self, pi):
        threading.Thread.__init__(self, daemon=True)
        self.pi = pi
        self.channel = None
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.transport_v2 = None
        self.pilote_v2 = None
        self.relance_v2 = RELANCE_V2_SEC[0]

    def send(self, msg, v1=False):
        """Vers le Pi : par la session v2 si elle est ouverte (liste fermee, chiffre),
        sinon -- ou si la v2 refuse ce message -- par la liaison v1. v1=True : la v1
        seulement (battements de presence de la liaison v1)."""
        pilote = self.pilote_v2
        if not v1 and pilote is not None and pilote.envoyer(msg):
            return True
        with self.lock:
            if self.channel:
                try:
                    self.channel.send(msg)
                    return True
                except OSError:
                    self.channel.close()
        return False

    @property
    def direct(self):
        """Liaison directe ouverte (v1, ou session v2)."""
        pilote = self.pilote_v2
        return self.channel is not None or (pilote is not None and pilote.etablie and not pilote.fin.is_set())

    def shutdown(self):
        """Pont supprime : coupe la liaison tout de suite."""
        self.stop.set()
        with self.lock:
            if self.channel:
                self.channel.close()
        if self.pilote_v2:
            self.pilote_v2.arreter()

    def _connect(self, card):
        self.last_error = None
        for host in (card.get("hote"), card.get("ip")):
            if not host:
                continue
            try:
                sock = socket.create_connection((host, card.get("port", proto.PORT)), timeout=10)
            except OSError as exc:
                self.last_error = "%s : %s" % (host, exc)
                continue
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            return sock
        return None

    def _session(self, card):
        conf = config()
        sock = self._connect(card)
        if not sock:
            error = "Pi injoignable (%s)" % self.last_error
            if stats(self.pi).get("erreur") != error:
                log("%s : %s" % (self.pi, error))
            update_stats(self.pi, connecte=False, erreur=error)
            return False
        channel = proto.Channel(sock, key())
        mac, ips = network_identity()
        etat = session_state()
        hello = {"type": "bonjour", "compagnon": conf["id"], "pi": self.pi, "nom": conf["nom"],
                 "capacites": capabilities(), "adresse_materielle": mac, "ips": ips, "nonce": uuid.uuid4().hex,
                 "etat": etat, "voix_mac": mac_voices(), "puissance": power(etat)}
        if pont2 is not None:
            hello["v2"] = True  # le Pi lancera la migration s'il sait la faire
        channel.send(hello)
        welcome = channel.receive(card["cle"])
        if not welcome or welcome.get("type") != "bienvenue" or welcome.get("reponse_a") != hello["nonce"]:
            channel.close()
            update_stats(self.pi, connecte=False, erreur="le Pi n'a pas reconnu cette machine")
            return False
        sock.settimeout(None)
        with self.lock:
            self.channel = channel
        update_stats(self.pi, connecte=True, depuis=time.time(), erreur=None)
        log("connecte a %s" % self.pi)
        _wake_workers(self.pi)  # ce qui attendait
        beat = threading.Thread(target=self._beat, daemon=True)
        beat.start()
        try:
            while not self.stop.is_set():
                msg = channel.receive(card["cle"])
                if msg is None:
                    break
                if msg.get("type") in ("migration_v2", "certificat_v2", "migration_v2_refusee") and pont2:
                    self._v2(card, msg)
                else:
                    self.recu(msg)
        except (OSError, ValueError) as exc:
            log("%s : liaison coupee (%r)" % (self.pi, exc))
        finally:
            with self.lock:
                self.channel = None
            channel.close()
            if self.pilote_v2:
                self.pilote_v2.arreter()
                self.pilote_v2 = None
            update_stats(self.pi, connecte=False, vu=time.time())
        return True

    def recu(self, msg):
        """Un message du Pi, arrive par la v1 ou par la v2 (deja traduit)."""
        t = msg.get("type")
        if t == "travail":
            log("%s : travail %s annonce" % (self.pi, msg.get("travail")))
            _wake_workers(self.pi)
        elif t == "tickets":
            for tid in msg.get("ids") or []:
                _tickets_attendus[tid] = time.time() + TICKET_ATTENTE_SEC
            _tickets_reveil.set()
        elif t == "dire":
            threading.Thread(target=say_to_pi, args=(self, msg), daemon=True).start()
        elif t == "personnage":
            threading.Thread(target=personnage_to_pi, args=(self, msg), daemon=True).start()
        elif t == "tetra":
            threading.Thread(target=tetra_to_pi, args=(self, msg), daemon=True).start()
        elif t == "numerique":
            threading.Thread(target=numerique_to_pi, args=(self, msg), daemon=True).start()
        elif t == "preavis":
            threading.Thread(target=preavis_recu, args=(self, msg), daemon=True).start()

    # --- protocole v2 (Prismaforge/specs/protocole-v2.md §8-9) ------------------------

    def _v2(self, card, msg):
        """Migration par le canal v1 : le Pi annonce sa cle v2 (contresignee par sa
        cle v1, celle de la fiche), on l'epingle et on annonce la notre ; il rend
        un certificat v2, on ouvre la session Noise a cote de la v1."""
        try:
            if msg["type"] == "migration_v2":
                objet = msg.get("objet") or {}
                parc = (objet.get("charge") or {}).get("parc")
                m = pont2.verifier_migration(objet, parc, {"alg": "ed25519", "pub": card["cle"]})
                if pont2.identifiant(m["identite"]) != parc:
                    raise pont2.MigrationRefusee("le parc n'est pas l'identifiant de l'ordonnateur")
                chemin = os.path.join(V2_DIR, "ponts", "%s.json" % self.pi)
                epingle = _read(chemin)
                if epingle and epingle.get("ordonnateur") != m["identite"]:
                    raise pont2.MigrationRefusee("la cle v2 du Pi a change : refuse (a verifier a la main)")
                if not epingle:
                    _write(chemin, {"ordonnateur": m["identite"], "parc": parc, "epingle": time.time()})
                    log("%s : cle v2 du Pi epinglee (parc %s)" % (self.pi, parc))
                self._annoncer_migration(parc)
            elif msg["type"] == "certificat_v2":
                epingle = _read(os.path.join(V2_DIR, "ponts", "%s.json" % self.pi))
                if not epingle or self.transport_v2 is None:
                    return
                cert = msg.get("objet")
                c = pont2.verifier_certificat(cert, epingle["ordonnateur"], epingle["parc"], pont2.Revocations(), True)
                moi = _mon_coffre()
                import base64
                if c["identite"] != moi.cle_publique() or base64.b64decode(c["transport"]) != self.transport_v2.public:
                    raise pont2.CertificatRefuse("ce certificat n'est pas le mien")
                _garder_v2(self.pi, self.transport_v2, cert, int(msg.get("port") or 47812))
                # v2 seule desormais (2026-11-16) : la liaison v1 s'arrete, LiaisonV2 prend
                # le relais avec ce certificat ; il se renouvelle ensuite dans la session.
                log("%s : migration v2 terminee, la v1 n'est plus utilisee" % self.pi)
                self.stop.set()
                _basculer_v2(self.pi)
                with self.lock:
                    if self.channel:
                        self.channel.close()
            else:
                log("%s : migration v2 refusee par le Pi : %s" % (self.pi, msg.get("raison")))
        except pont2.ErreurPont as exc:
            log("%s : v2 refusee : %s" % (self.pi, exc))
            update_stats(self.pi, v2=False, erreur_v2=str(exc))

    def _annoncer_migration(self, parc):
        """Notre objet "migration" (cle v2 contresignee par la cle v1), par la v1 :
        le Pi rend un certificat v2 de 12 h pour une cle de transport neuve."""
        os.makedirs(V2_DIR, mode=0o700, exist_ok=True)
        moi = _mon_coffre()
        self.transport_v2 = pont2.CleTransport()
        objet = pont2.preparer_migration(pont2.Coffre.ouvrir(KEY_PATH), moi, parc, config()["nom"],
                                         self.transport_v2.public)
        self.send({"type": "migration_v2", "objet": objet}, v1=True)

    def v2_terminee(self, etablie):
        """La session v2 est tombee (ou n'a pas pu s'ouvrir : pare-feu, Pi redemarre,
        certificat expire). Tant que la v1 vit, on redemande un certificat neuf et
        on retente, de plus en plus espace (RELANCE_V2_SEC)."""
        if etablie:
            self.relance_v2 = RELANCE_V2_SEC[0]
        delai = self.relance_v2
        self.relance_v2 = min(self.relance_v2 * 2, RELANCE_V2_SEC[1])
        minuteur = threading.Timer(delai, self._relancer_v2)
        minuteur.daemon = True
        minuteur.start()

    def _relancer_v2(self):
        if self.stop.is_set() or self.channel is None or pont2 is None:
            return
        if self.pilote_v2 is not None and self.pilote_v2.session is not None and not self.pilote_v2.fin.is_set():
            return  # une session est revenue entre-temps
        epingle = _read(os.path.join(V2_DIR, "ponts", "%s.json" % self.pi))
        if not epingle:
            return
        try:
            self._annoncer_migration(epingle["parc"])
        except pont2.ErreurPont as exc:
            log("%s : relance v2 impossible : %s" % (self.pi, exc))

    def _beat(self):
        while not self.stop.is_set():
            with self.lock:
                channel = self.channel
            if channel is None:
                return
            etat = session_state()
            if not self.send({"type": "battement", "capacites": capabilities(), "etat": etat,
                              "voix_mac": mac_voices(), "puissance": power(etat)}, v1=True):
                return
            time.sleep(BEAT_SEC)

    def run(self):
        delay = RECONNECT_SEC[0]
        while not self.stop.is_set():
            card = bridges().get(self.pi)
            if not card:
                return  # pont supprime
            try:
                if self._session(card):
                    delay = RECONNECT_SEC[0]
            except (OSError, ValueError) as exc:
                update_stats(self.pi, connecte=False, erreur="Pi injoignable (%s)" % exc.__class__.__name__)
            self.stop.wait(delay)
            delay = min(delay * 2, RECONNECT_SEC[1])


def _dossier_session(pi):
    return os.path.join(V2_DIR, "session", pi)


def _garder_v2(pi, transport, cert, port):
    """Cle de transport (0600) et certificat v2 : la machine se reconnecte apres un
    redemarrage sans repasser par la v1."""
    dossier = _dossier_session(pi)
    os.makedirs(dossier, mode=0o700, exist_ok=True)
    transport.enregistrer(os.path.join(dossier, "transport.cle"))
    _write(os.path.join(dossier, "certificat.json"), {"objet": cert, "port": port, "t": time.time()})


def _etat_v2(pi):
    """(epingle, transport, certificat, port) si ce pont tourne en v2 seule, sinon None."""
    if pont2 is None:
        return None
    epingle = _read(os.path.join(V2_DIR, "ponts", "%s.json" % pi))
    c = _read(os.path.join(_dossier_session(pi), "certificat.json"))
    chemin = os.path.join(_dossier_session(pi), "transport.cle")
    if not epingle or not c or not os.path.exists(chemin) or not _identite_existe():
        return None
    try:
        return epingle, pont2.CleTransport.charger(chemin), c["objet"], int(c.get("port") or 47812)
    except (pont2.ErreurPont, KeyError, TypeError, ValueError):
        return None


def _basculer_v2(pi):
    nouvelle = LiaisonV2(pi)
    _links[pi] = nouvelle
    nouvelle.start()


class LiaisonV2(Link):
    """Pont en v2 seule (2026-11-16) : plus de liaison v1. Session Noise avec le
    certificat garde ; renouvele a mi-vie dans la session ; apres une longue veille
    (certificat expire), le Pi ouvre une session de renouvellement seulement."""

    def v2_terminee(self, etablie):
        pass  # la boucle de run() se reconnecte elle-meme

    def run(self):
        delay = RECONNECT_SEC[0]
        while not self.stop.is_set():
            card = bridges().get(self.pi)
            if not card:
                return  # pont supprime
            etat = _etat_v2(self.pi)
            if not etat:
                log("%s : etat v2 introuvable, retour a la liaison v1" % self.pi)
                return  # la boucle du service relancera une liaison v1
            epingle, transport, cert, port = etat
            pilote = PiloteV2(self, card, epingle, transport, cert, port)
            self.pilote_v2 = pilote
            pilote.run()  # dans ce fil : rend la main quand la session tombe
            self.pilote_v2 = None
            update_stats(self.pi, connecte=False, vu=time.time())
            if pilote.renouvele:
                delay = RECONNECT_SEC[0]
                continue  # certificat neuf : reconnexion tout de suite
            if pilote.etablie:
                delay = RECONNECT_SEC[0]
            elif card.get("hote") or card.get("ip"):
                update_stats(self.pi, erreur="Pi injoignable en v2")
            self.stop.wait(delay)
            delay = min(delay * 2, RECONNECT_SEC[1])


# --- cle humaine et validations (lot 2 §1) ----------------------------------------------

_verrou_validation = threading.Lock()
VALIDATION_DIALOGUE_SEC = 200


def _texte_validation(sujet, charge):
    """Ce que l'humain lit (VoiceOver) avant de valider : la charge elle-meme."""
    if sujet == "ticket":
        b = charge.get("budget") or {}
        plan = str(charge.get("plan") or "")
        if len(plan) > 6000:
            plan = plan[:6000] + "\n(plan coupé ici : %d caractères de plus)" % (len(plan) - 6000)
        return ("Valider le ticket « %s » ?\n\nPlan :\n%s\n\nBudget : %d minutes, %d centimes.\n"
                "Capacités : %s.\nZones : %s." % (
                    charge.get("titre", ""), plan, int(b.get("secondes", 0)) // 60, int(b.get("cout_centimes", 0)),
                    ", ".join(charge.get("capacites") or []) or "aucune",
                    ", ".join(charge.get("zones") or []) or "aucune"))
    if sujet == "arbitrage":
        lignes = ["Désaccord sur le ticket « %s »." % charge.get("titre", "")]
        if charge.get("desaccord"):
            lignes.append(str(charge["desaccord"]))
        for i, p in enumerate(charge.get("points") or [], 1):
            if not isinstance(p, dict):
                continue
            lignes.append("\nPoint %d : %s" % (i, p.get("sujet", "")))
            lignes.append("Rédacteur : %s" % p.get("redacteur", ""))
            lignes.append("Vérificateur : %s" % p.get("verificateur", ""))
        if charge.get("impact"):
            lignes.append("\nImpact : %s" % charge["impact"])
        return "\n".join(lignes)[:7000]
    if sujet == "arret":
        return ("Arrêter le ticket « %s » ?\n\nRaison : %s\n\nSes blocs en cours seront arrêtés aussi. "
                "Un ticket arrêté ne reprend pas." % (charge.get("titre", ""), charge.get("raison", "")))
    if sujet == "travail":
        joints = charge.get("artefacts") or {}
        return ("Autoriser ce travail sur le ticket « %s » ?\n\nAction : %s\nCapacité : %s.\n"
                "Paramètres : %s\nFichiers joints : %s." % (
                    charge.get("titre", ""), charge.get("action", ""), charge.get("capacite", ""),
                    json.dumps(charge.get("params") or {}, ensure_ascii=False)[:2000],
                    ", ".join("%s (empreinte %s…)" % (n, str(e)[:12]) for n, e in joints.items()) or "aucun"))
    if sujet == "extension":
        return ("Enrôler l'extension « %s » sur nearfield ?\n\nCapacités : %s.\nEmpreinte de sa clé : %s."
                % (charge.get("nom", ""), ", ".join(charge.get("capacites") or []) or "aucune",
                   charge.get("empreinte", "")))
    return "Valider ceci (%s) ?\n\n%s" % (sujet, json.dumps(charge, ensure_ascii=False, indent=1)[:6000])


def _dialogue_validation(texte, bouton="Valider"):
    """Dialogue systeme lu par VoiceOver ; « Refuser » par defaut. Rend True si `bouton`."""
    if WINDOWS:  # boite Oui / Non lue par NVDA ; « Non » (refuser) par defaut, abandon au bout du delai
        return bool(pw.oui_non("nearfield : validation",
                               "%s\n\nOui : %s. Non : refuser." % (texte, bouton.lower()),
                               defaut_non=True, delai_s=VALIDATION_DIALOGUE_SEC))
    script = ('activate\ndisplay dialog %s with title "nearfield : validation" buttons {"Refuser", %s} '
              'default button "Refuser" cancel button "Refuser" with icon caution giving up after %d'
              % (json.dumps(texte, ensure_ascii=False), json.dumps(bouton, ensure_ascii=False),
                 VALIDATION_DIALOGUE_SEC))
    try:
        sortie = subprocess.run(["osascript", "-e", _francais(script)], capture_output=True, text=True,
                                timeout=VALIDATION_DIALOGUE_SEC + 20).stdout
    except subprocess.TimeoutExpired:
        return False
    return ("button returned:%s" % bouton) in sortie and "gave up:true" not in sortie


CHOIX_ARBITRAGE = {"redacteur": "Garder la version du rédacteur",
                   "verificateur": "Suivre l'avis du vérificateur",
                   "troisieme_avis": "Demander un troisième avis",
                   "arreter": "Arrêter le ticket"}


def _choisir_arbitrage(texte, options):
    """Le dossier du desaccord (lu par VoiceOver), puis la liste des choix. Rend le code
    choisi, ou None (annule, ou pas de reponse)."""
    if not _dialogue_validation(texte, "Trancher"):
        return None
    libelles = [CHOIX_ARBITRAGE.get(o, o) for o in options]
    if WINDOWS:
        i = pw.choisir("nearfield : arbitrage", libelles, delai_s=VALIDATION_DIALOGUE_SEC)
        return None if i is None else options[i]
    script = ('activate\nset r to choose from list %s with title "nearfield : arbitrage" with prompt '
              '"Que décides-tu ?" OK button name "Choisir" cancel button name "Annuler"\n'
              'if r is false then return ""\nreturn item 1 of r'
              % ("{" + ", ".join(json.dumps(x, ensure_ascii=False) for x in libelles) + "}"))
    try:
        sortie = subprocess.run(["osascript", "-e", _francais(script)], capture_output=True, text=True,
                                timeout=VALIDATION_DIALOGUE_SEC + 20).stdout.strip()
    except subprocess.TimeoutExpired:
        return None
    for o, lib in zip(options, libelles):
        if sortie == lib:
            return o
    return None


def valider_humain(parc, sujet, charge):
    """L'humain lit la charge, choisit, puis signe avec sa cle humaine (Secure Enclave :
    Touch ID ou mot de passe, demande par macOS). Rend l'objet "validation"."""
    prog = _programme_puce()
    if not prog or not os.path.exists(HUMAIN):
        raise RuntimeError("pas de cle humaine sur %s (commande « humain » du pont)" % APPAREIL)
    if not isinstance(sujet, str) or not re.fullmatch(r"[a-z0-9_-]{1,64}", sujet):
        raise RuntimeError("sujet de validation invalide")
    with _verrou_validation:  # une question a la fois
        if sujet == "arbitrage":
            options = [o for o in (charge.get("options") or []) if isinstance(o, str)]
            choix = _choisir_arbitrage(_texte_validation(sujet, charge), options)
            if not choix:
                raise RuntimeError("arbitrage non donne (annule ou pas de reponse)")
            charge = dict(charge, choix=choix)
        elif not _dialogue_validation(_texte_validation(sujet, charge)):
            raise RuntimeError("refuse par l'humain (ou pas de reponse)")
        humain = pont2.Coffre.ouvrir_dans_la_puce(prog, HUMAIN, True)
        titre = str(charge.get("titre") or charge.get("nom") or sujet)[:120]
        verbe = "arrêter" if sujet == "arret" else "valider"
        raison = re.sub(r"[\x00-\x1f]", " ", "%s « %s » pour nearfield" % (verbe, titre))
        return pont2.preparer_validation(humain, parc, charge, "accepte", None, raison)


def humain_creer():
    """Cree (ou reprend) la cle humaine dans la Secure Enclave et prepare son annonce
    pour chaque Pi en v2. macOS demande Touch ID ou le mot de passe une fois."""
    if pont2 is None:
        return "ERREUR", "Module nearfield_pont absent."
    prog = _programme_puce()
    if not prog or not pont2.Coffre.puce_disponible(prog):
        return "ERREUR", ("Pas de TPM ni de Windows Hello utilisables (programme pf-cng absent ?)." if WINDOWS
                          else "Pas de Secure Enclave utilisable (programme pf-enclave absent ?).")
    os.makedirs(V2_DIR, mode=0o700, exist_ok=True)
    try:
        humain = (pont2.Coffre.ouvrir_dans_la_puce(prog, HUMAIN, True) if os.path.exists(HUMAIN)
                  else pont2.Coffre.creer_dans_la_puce(prog, HUMAIN, True))
        pis = []
        for nom in sorted(os.listdir(os.path.join(V2_DIR, "ponts"))):
            epingle = _read(os.path.join(V2_DIR, "ponts", nom))
            if not nom.endswith(".json") or not epingle:
                continue
            objet = humain.signer_objet({"type": "humain", "parc": epingle["parc"], "id": "humain-" + humain.id,
                                         "identite": humain.cle_publique(),
                                         "nom": config().get("nom", "PC" if WINDOWS else "Mac")},
                                        "enregistrer la clé humaine de %s pour nearfield" % APPAREIL)
            os.makedirs(ANNONCES_HUMAIN, mode=0o700, exist_ok=True)
            _write(os.path.join(ANNONCES_HUMAIN, nom), {"objet": objet, "t": time.time()})
            pis.append(nom[:-5])
    except (pont2.ErreurPont, OSError) as exc:
        return "ERREUR", "Clé humaine non créée : %s" % exc
    if not pis:
        return "ERREUR", "Clé humaine créée (%s), mais aucun Pi en v2 à qui l'annoncer." % humain.id
    _wake_service()
    return "OK", ("Clé humaine %s prête, %s. Elle sera annoncée à %s à la prochaine "
                  "connexion du service." % (humain.id, "protégée par Windows Hello" if WINDOWS
                                             else "dans la Secure Enclave", ", ".join(pis)))


# --- cle humaine sous Windows : geste a chaque signature (2026-12-09) ---------------------------------------
# pf-cng ne posait pas le drapeau « NgcCacheType » avant le 2026-12-09 : Windows Hello gardait le geste en cache
# et signait ensuite sans rien demander (signature rendue en 0,1 s). Une cle creee depuis porte « geste » dans sa
# poignee ; une plus ancienne est a recreer (le Pi ne garde qu'une cle humaine par machine : la nouvelle remplace).

def _puce_commande(prog, *args):
    flags = {"creationflags": pw.SANS_FENETRE} if WINDOWS else {}
    return subprocess.run([prog] + list(args), capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=60, stdin=subprocess.DEVNULL, **flags)


def puce_sait(prog, quoi):
    """Vrai si ce programme de puce sait faire « quoi » (pf-cng : geste, supprimer)."""
    try:
        r = _puce_commande(prog, "sait")
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0 and quoi in r.stdout.split()


def puce_poignee_geste(poignee):
    """Vrai si la cle de cette poignee exige le geste a chaque signature (Windows), None sans poignee."""
    try:
        with open(os.path.join(poignee, "cle.txt"), encoding="utf-8") as f:
            return "geste" in [ligne.strip() for ligne in f.read().split("\n")[2:]]
    except OSError:
        return None


def puce_supprimer(prog, poignee):
    """Efface une cle de la puce (Windows) et sa poignee ; rend (ok, message)."""
    try:
        r = _puce_commande(prog, "supprimer", poignee)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    return r.returncode == 0, (r.stderr or r.stdout).strip()


def humain_etat():
    """« absente », « prete », ou « sans_geste » (Windows : cle ancienne, signe sans demander le geste)."""
    if not os.path.exists(HUMAIN):
        return "absente"
    if WINDOWS and not puce_poignee_geste(HUMAIN):
        return "sans_geste"
    return "prete"


def humain_recreer():
    """Remplace la cle humaine par une neuve (Windows : avec le geste a chaque signature), annoncee aux Pi ;
    l'ancienne est effacee de Windows ensuite. Sans cle, la cree."""
    if not os.path.exists(HUMAIN):
        return humain_creer()
    prog = _programme_puce()
    if not WINDOWS or not prog:
        return "ERREUR", "Rien à recréer sur cette machine."
    if not puce_sait(prog, "geste"):
        return "ERREUR", ("Le programme de la puce (pf-cng) est trop ancien pour exiger le geste : mets d'abord le "
                          "pont à jour.")
    ancienne = HUMAIN + ".ancienne"
    if os.path.exists(ancienne):   # reste d'un essai interrompu
        puce_supprimer(prog, ancienne)
        if os.path.exists(ancienne):
            return "ERREUR", "Une ancienne clé humaine (%s) n'a pas pu être effacée." % ancienne
    os.replace(HUMAIN, ancienne)
    etat, message = humain_creer()
    if not os.path.exists(HUMAIN):   # rien de neuf : l'ancienne reprend sa place
        os.replace(ancienne, HUMAIN)
        return "ERREUR", message
    ok, raison = puce_supprimer(prog, ancienne)
    return etat, message + ("" if ok else " L'ancienne clé n'a pas pu être effacée de Windows (%s)." % raison)


def _wake_service():
    """Relance le service pour qu'il remette tout de suite l'annonce (sinon : prochaine session)."""
    if WINDOWS:
        try:
            pw.service_relancer()
        except (OSError, subprocess.TimeoutExpired):
            pass
        return
    try:
        subprocess.run(["launchctl", "kickstart", "-k", "gui/%d/%s" % (os.getuid(), LABEL)],
                       capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        pass


class PiloteV2(threading.Thread):
    """Session v2 (Noise, port 47812) a cote de la liaison v1. Tout le trafic y
    passe (Link.send essaie la v2 d'abord) ; la v1 garde l'amorce, ses battements
    de presence, et sert de secours pour un message que la v2 refuserait."""

    def __init__(self, link, card, epingle, transport, certificat, port):
        threading.Thread.__init__(self, daemon=True)
        self.link, self.pi, self.card, self.epingle = link, link.pi, card, epingle
        self.transport, self.certificat, self.port = transport, certificat, port
        self.session = None
        self.hote = None
        self.fin = threading.Event()
        self.voulu = False  # arrete par la liaison (v1 coupee, certificat remplace) : pas de relance
        self.refus_vus = set()
        self.etablie = False
        self.renouvele = False   # certificat neuf recu : se reconnecter tout de suite avec lui
        self.demande = None      # cle de transport neuve en attente de son certificat
        self.demande_t = 0
        self.rotation = None     # coffre de la puce propose au Pi (rotation d'identite)
        self.rotation_tentee = False
        try:
            self.expire = int(certificat["charge"]["expire"])
        except (KeyError, TypeError, ValueError):
            self.expire = 0

    def arreter(self, voulu=True):
        self.voulu = self.voulu or voulu
        self.fin.set()
        if self.session:
            self.session.fermer()

    def envoyer(self, msg):
        """Message v1 traduit vers la liste fermee v2 et envoye. False : pas de
        session, ou message refuse (l'appelant passe par la v1)."""
        session = self.session
        if session is None or self.fin.is_set():
            return False
        try:
            session.envoyer(trad.vers_v2(msg))
            return True
        except (trad.NonTraduisible, pont2.MessageRefuse) as exc:
            if msg.get("type") not in self.refus_vus:
                self.refus_vus.add(msg.get("type"))
                log("%s : %s passe par la v1 (%s)" % (self.pi, msg.get("type"), exc))
            return False
        except pont2.ErreurPont as exc:
            log("%s : envoi v2 impossible (%s), la v1 prend le relais" % (self.pi, exc))
            self.arreter(voulu=False)
            return False

    def _battement(self):
        etat = session_state()
        mac, ips = network_identity()
        return {"type": "battement", "capacites": capabilities(), "etat": etat, "voix_mac": mac_voices(),
                "puissance": power(etat), "occupe": bool(stats(self.pi).get("en_cours")),
                "reseau": {"adresse_materielle": mac, "ips": ips}, "extensions": etats_externes()}

    def _demander_certificat(self):
        """Certificat neuf pour une cle de transport neuve, avec la preuve signee par
        notre cle d'identite (spec §4.1). A mi-vie, ou tout de suite s'il a expire."""
        import base64
        neuve = pont2.CleTransport()
        moi = _mon_coffre()
        preuve = None
        self.rotation = None
        if not self.rotation_tentee and _rotation_voulue():
            # Notre cle est encore logicielle et la Secure Enclave repond : on y passe,
            # l'ancienne cle contresigne (aucun nouvel appairage).
            self.rotation_tentee = True
            try:
                prog = _programme_puce()
                chemin = os.path.join(V2_DIR, "identite.puce.neuve")
                puce = (pont2.Coffre.ouvrir_dans_la_puce(prog, chemin) if os.path.lexists(chemin)
                        else pont2.Coffre.creer_dans_la_puce(prog, chemin))
                preuve = pont2.preparer_rotation(moi, puce, self.epingle["parc"], neuve.public)
                self.rotation = puce
                log("%s : identite v2 proposee dans la Secure Enclave (%s)" % (self.pi, puce.id))
            except pont2.ErreurPont as exc:
                log("%s : Secure Enclave indisponible (%s), cle logicielle gardee" % (self.pi, exc))
        if preuve is None:
            preuve = pont2.preparer_renouvellement(moi, self.epingle["parc"], neuve.public)
        self.demande = neuve
        self.demande_t = time.time()
        self.session.envoyer({"type": "certificat_demande", "id": uuid.uuid4().hex[:16],
                              "transport": base64.b64encode(neuve.public).decode(), "preuve": preuve})
        log("%s : certificat v2 demande (expire %s)" % (self.pi, time.strftime("%d/%m %H:%M", time.localtime(self.expire))))

    def _certificat_recu(self, msg):
        import base64
        neuve = self.demande
        if neuve is None:
            return
        cert = msg.get("objet")
        c = pont2.verifier_certificat(cert, self.epingle["ordonnateur"], self.epingle["parc"], pont2.Revocations(), True)
        moi = self.rotation or _mon_coffre()
        if c["identite"] != moi.cle_publique() or base64.b64decode(c["transport"]) != neuve.public:
            raise pont2.CertificatRefuse("ce certificat n'est pas le mien")
        _garder_v2(self.pi, neuve, cert, self.port)
        if self.rotation is not None:
            # Le Pi a accepte : la puce devient notre identite, la cle logicielle disparait.
            os.replace(os.path.join(V2_DIR, "identite.puce.neuve"), os.path.join(V2_DIR, "identite.puce"))
            _remove(os.path.join(V2_DIR, "identite.pem"))
            log("%s : identite v2 dans la Secure Enclave (%s), cle logicielle effacee" % (self.pi, moi.id))
            self.rotation = None
        log("%s : certificat v2 renouvele, reconnexion avec lui" % self.pi)
        self.renouvele = True
        self.arreter(voulu=False)

    def run(self):
        for host in (self.card.get("hote"), self.card.get("ip")):
            if not host or self.fin.is_set():
                continue
            try:
                session = pont2.connecter("%s:%d" % (host, self.port), self.epingle["parc"], self.transport,
                                          self.certificat, self.epingle["ordonnateur"], pont2.Revocations(), True)
                self.hote = host
                self.session = session
                break
            except (pont2.ErreurPont, OSError) as exc:
                log("%s : session v2 impossible par %s (%s)" % (self.pi, host, exc))
        if not self.session:
            self.fin.set()
            update_stats(self.pi, v2=False)
            if not self.voulu:
                self.link.v2_terminee(False)
            return
        self.etablie = True
        lecteur = threading.Thread(target=self._lire, daemon=True)
        lecteur.start()
        if self.expire and self.expire <= time.time():
            # Certificat expire pendant une veille : le Pi n'ouvre qu'une session de
            # renouvellement ; rien d'autre a y faire.
            log("%s : certificat v2 expire, renouvellement" % self.pi)
            try:
                self._demander_certificat()
            except pont2.ErreurPont as exc:
                log("%s : renouvellement impossible (%s)" % (self.pi, exc))
            self.fin.wait(30)
            self.arreter(voulu=False)
            return
        log("%s : session v2 etablie (Noise, port %d), le trafic y passe" % (self.pi, self.port))
        update_stats(self.pi, v2=True, v2_depuis=time.time(), erreur_v2=None, connecte=True, depuis=time.time(),
                     erreur=None)
        _wake_workers(self.pi)  # ce qui attendait
        self._remettre_annonce_humain()
        try:
            while not self.fin.is_set():
                if self.demande is not None and time.time() - self.demande_t > 120:
                    self.demande = None  # demande restee sans reponse (refusee) : on pourra redemander
                if self.demande is None and ((self.expire and self.expire - time.time() < CERT_MI_VIE_SEC)
                                             or (not self.rotation_tentee and _rotation_voulue())):
                    try:
                        self._demander_certificat()
                    except pont2.ErreurPont as exc:
                        log("%s : renouvellement impossible (%s)" % (self.pi, exc))
                if not self.envoyer(self._battement()):
                    break
                self.fin.wait(BEAT_SEC)
        finally:
            self.arreter(voulu=False)
            update_stats(self.pi, v2=False)
            log("%s : session v2 fermee" % self.pi)
            if not self.voulu:
                self.link.v2_terminee(True)

    def _remettre_annonce_humain(self):
        """Remet au Pi l'annonce de notre cle humaine (signee une fois, avec presence)."""
        chemin = os.path.join(ANNONCES_HUMAIN, "%s.json" % self.pi)
        a = _read(chemin)
        if not a or a.get("remise"):
            return
        try:
            self.session.envoyer({"type": "humain_annonce", "id": uuid.uuid4().hex[:16], "objet": a["objet"]})
            a["remise"] = time.time()
            _write(chemin, a)
            log("%s : cle humaine annoncee" % self.pi)
        except pont2.ErreurPont as exc:
            log("%s : annonce de la cle humaine impossible (%s)" % (self.pi, exc))

    def _valider(self, msg):
        reponse = {"type": "validation_reponse", "id": uuid.uuid4().hex[:16], "reponse_a": msg.get("id", "")}
        try:
            reponse["objet"] = valider_humain(self.epingle["parc"], msg.get("sujet"), msg.get("charge") or {})
            log("%s : validation humaine donnee (%s)" % (self.pi, msg.get("sujet")))
        except Exception as exc:  # refus, annulation, pas de cle : le Pi est prevenu
            reponse["erreur"] = str(exc)[:300] or "refus"
            log("%s : validation non donnee (%s)" % (self.pi, reponse["erreur"]))
        try:
            if self.session is not None:
                self.session.envoyer(reponse)
        except pont2.ErreurPont as exc:
            log("%s : reponse de validation non envoyee (%s)" % (self.pi, exc))

    def _lire(self):
        try:
            while not self.fin.is_set():
                msg = self.session.recevoir()
                if msg is None:
                    break
                if msg.get("type") == "certificat":
                    try:
                        self._certificat_recu(msg)
                    except pont2.ErreurPont as exc:
                        log("%s : certificat v2 refuse : %s" % (self.pi, exc))
                    continue
                if msg.get("type") == "validation_demande":
                    threading.Thread(target=self._valider, args=(msg,), daemon=True).start()
                    continue
                try:
                    self.link.recu(trad.depuis_v2(msg, hote=self.hote))
                except trad.NonTraduisible as exc:
                    log("%s : message v2 ignore (%s)" % (self.pi, exc))
        except pont2.ErreurPont as exc:
            log("%s : session v2 interrompue (%s)" % (self.pi, exc))
        self.fin.set()


def _pending_for(share, fast):
    """True s'il reste un travail.json compatible avec cette file."""
    folder = os.path.join(share, "travaux")
    try:
        names = os.listdir(folder)
    except OSError:
        return False
    caps = capabilities()
    for job_id in names:
        if job_id in _refus_travail:
            continue  # objet signe refuse : rien a attendre de ce travail
        job = _read(os.path.join(folder, job_id, "travail.json"))
        if (job and job.get("type") in caps and (job.get("type") in FAST) == fast
                and config()["id"] not in (job.get("exclure") or [])
                and not _attributed_elsewhere(os.path.join(folder, job_id))):
            return True
    return False


# --- travaux signes v2 (spec §6, lib/pont_v2.py cote Pi) -----------------------------
# Une fois la cle v2 du Pi epinglee, on ne prend plus un travail sur la seule foi du
# travail.json du NAS : il faut travail.v2.json, signe par le Pi, et on execute le
# travail QU'IL CONTIENT, apres avoir verifie l'empreinte de chaque fichier d'entree.
# Le resultat part aussi en v2 (resultat.v2.json, signe par notre cle v2).
TRAVAIL_V2 = "travail.v2.json"
RESULTAT_V2 = "resultat.v2.json"
TERMINES = os.path.join(V2_DIR, "termines.json")  # travaux v2 deja rendus : un travail rejoue n'est pas refait
_refus_travail = set()


class TravailRefuse(Exception):
    pass


def _epingle(pi):
    return _read(os.path.join(V2_DIR, "ponts", "%s.json" % pi))


def _termines():
    data = _read(TERMINES) or {}
    limite = time.time() - 8 * 86400  # au-dela, l'objet signe est trop vieux de toute facon
    return {k: v for k, v in data.items() if isinstance(v, (int, float)) and v > limite}


def _travail_signe(pi, folder, job_id):
    """(travail, empreinte de la charge) tires de travail.v2.json, ou None si ce Pi n'a pas
    migre (la v1 vaut encore). Leve TravailRefuse si l'objet manque ou ne tient pas."""
    epingle = _epingle(pi)
    if not epingle:
        return None
    if pont2 is None:
        raise TravailRefuse("module nearfield_pont absent : impossible de verifier")
    objet = _read(os.path.join(folder, TRAVAIL_V2))
    if not objet:
        raise TravailRefuse("travail non signe")
    try:
        charge = pont2.verifier_objet(objet, epingle["ordonnateur"], "travail", epingle["parc"])
        if charge.get("id") != job_id:
            raise TravailRefuse("objet signe d'un autre travail")
        if job_id in _termines():
            raise TravailRefuse("travail deja rendu (rejeu)")
        pont2.verifier_fichiers(objet, folder)
        job = json.loads(charge["contenu"])
    except pont2.ErreurPont as exc:
        raise TravailRefuse(str(exc))
    except (KeyError, TypeError, ValueError) as exc:
        raise TravailRefuse("contenu illisible : %s" % exc)
    if not isinstance(job, dict) or job.get("id") != job_id:
        raise TravailRefuse("contenu d'un autre travail")
    import hashlib
    return job, hashlib.sha256(pont2.canonique(charge)).hexdigest()


def _rendre_v2(pi, folder, job_id, empreinte, state, message, duration, outputs):
    """resultat.v2.json, signe par notre cle v2, lie au travail par l'empreinte de sa charge."""
    epingle = _epingle(pi)
    moi = _mon_coffre()
    objet = moi.signer_objet({
        "type": "resultat", "parc": epingle["parc"], "id": "resultat-" + job_id, "travail": job_id,
        "objet_travail": empreinte, "etat": state, "message": str(message)[:4000], "duree": int(duration),
        "fichiers": {name: pont2.empreinte_fichier(os.path.join(folder, name)) for name in outputs}})
    _write(os.path.join(folder, RESULTAT_V2), objet)
    termines = _termines()
    termines[job_id] = time.time()
    _write(TERMINES, termines)


def _claim(share, fast, pi=None):
    """Prend le plus ancien travail libre de sa file (renommage atomique) :
    (id, dossier, travail, empreinte v2 ou None)."""
    folder = os.path.join(share, "travaux")
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return None
    caps = capabilities()
    for job_id in names:
        src = os.path.join(folder, job_id, "travail.json")
        job = _read(src)
        if not job or job.get("type") not in caps or (job.get("type") in FAST) != fast:
            continue
        if _attributed_elsewhere(os.path.join(folder, job_id)):
            continue  # confie a une machine plus libre
        empreinte = None
        if pi:
            try:
                signe = _travail_signe(pi, os.path.join(folder, job_id), job_id)
            except TravailRefuse as exc:
                if job_id not in _refus_travail:
                    _refus_travail.add(job_id)
                    log("%s : travail %s refuse : %s" % (pi, job_id, exc))
                continue
            if signe:
                job, empreinte = signe
                if job.get("type") not in caps or (job.get("type") in FAST) != fast:
                    continue
                if config()["id"] in (job.get("exclure") or []):
                    continue  # contre-epreuve de notre propre travail : a une autre machine
        dst = os.path.join(folder, job_id, "travail.pris.json")
        try:
            os.rename(src, dst)
        except OSError:
            continue  # une autre machine l'a pris
        _write(dst, dict(job, pris_par=config()["id"], pris_le=time.time()))  # pour reprendre apres une coupure
        return job_id, os.path.join(folder, job_id), job, empreinte
    return None


def _lora(job, folder):
    """Rafale LoRa : tous les facteurs d'etalement, du plus probable au moins."""
    p = job["params"]
    out = subprocess.run([GR_PYTHON, os.path.join(HOME, "lora_decode.py"), os.path.join(folder, p["fichier"]),
                          str(p["taux"]), str(p["largeur"]), str(p["sync"]), ",".join(str(s) for s in p["sfs"])],
                         capture_output=True, text=True, timeout=300).stdout
    lines = out.strip().splitlines()
    frames = json.loads(lines[-1]) if lines else []
    _write(os.path.join(folder, "trames.json"), frames)
    good = sum(1 for f in frames if f.get("crc_ok"))
    return "fait", ["trames.json"], "%d trame%s valide%s" % (good, "s" if good > 1 else "", "s" if good > 1 else "")


def _requeue_interrupted():
    """Au demarrage : un travail pris par CETTE machine et jamais termine (le
    service a ete coupe en plein calcul) est remis en file d'attente."""
    me = config()["id"]
    for pi, card in bridges().items():
        share = find_share(card)
        if not share:
            continue
        folder = os.path.join(share, "travaux")
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for job_id in names:
            taken = os.path.join(folder, job_id, "travail.pris.json")
            job = _read(taken)
            fini = any(os.path.exists(os.path.join(folder, job_id, n)) for n in (RESULTAT_V2, "resultat.json"))
            if job and job.get("pris_par") == me and not fini:
                job.pop("pris_par", None)
                job.pop("pris_le", None)
                _write(os.path.join(folder, job_id, "travail.json"), job)
                _remove(taken)
                log("%s : travail %s interrompu, remis en file" % (pi, job_id))


def _process(job, folder, pi=None):
    if WINDOWS and job.get("type") in pw.TRAVAUX_MOTEUR:  # calcule par le moteur Linux (WSL)
        return pw.travail_moteur(job, folder)
    if job.get("type") == "lora":
        return _lora(job, folder)
    if job.get("type") == "meteor":
        import meteor
        return meteor.process(folder, job["params"], BIN_DIR, os.path.join(HOME, "calcul"))
    if job.get("type") == "decrire_images":
        import decrire_images
        return decrire_images.process_via_venv(folder, job.get("params") or {})
    if job.get("type") == "voix":
        import voix_piper
        return voix_piper.process(folder, job.get("params") or {})
    if job.get("type") == "radio_juges":
        return _radio_juges(job, folder)
    if job.get("type") == "whisper":
        import whisper_radio
        return whisper_radio.process(folder, job.get("params") or {})
    if job.get("type") in ("examen", "examen_lot", "examen_serie"):
        import examen_mac
        return examen_mac.process(folder, job.get("params") or {})
    externe = travaux_externes.pour(EXTERNES, job.get("type"))
    if externe:
        def relayer(etape, phrase, pourcentage):
            link = _links.get(pi) if pi else None
            if link:
                link.send({"type": "progression", "travail": job["id"], "etape": etape,
                           "pourcentage": pourcentage, "phrase": phrase})
        return travaux_externes.executer(externe, job, folder, relayer, log)
    return "echec", [], "cette machine ne sait pas faire « %s »" % job.get("type")


def _work(pi, fast):
    card = bridges().get(pi)
    share = find_share(card) if card else None
    if not share:
        update_stats(pi, erreur="disque du NAS absent") if card else None
        return
    claimed = None
    for attempt in range(40):  # jusqu'a ~20 s si un travail de CETTE file est attendu
        claimed = _claim(share, fast, pi)
        if claimed:
            break
        if not _pending_for(share, fast):
            break  # l'autre file (ex. lourd pendant un decrire_images) sort tout de suite
        if attempt in (0, 9, 19, 39):
            log("%s : claim %s en attente SMB (essai %d)" % (pi, "rapide" if fast else "lourd", attempt + 1))
        time.sleep(0.5)
    while claimed:
        job_id, folder, job, empreinte = claimed
        link = _links.get(pi)
        if link:
            link.send({"type": "pris", "travail": job_id})
        log("%s : travail %s (%s)" % (pi, job_id, job.get("type")))
        update_stats(pi, en_cours=job_id)
        started = time.time()
        # Empeche la veille pendant le calcul (sans toucher aux reglages du Mac).
        awake = eveil = None
        if sys.platform == "darwin" and not fast:
            awake = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
        elif WINDOWS and not fast:
            eveil = pw.Eveil().__enter__()
        try:
            state, outputs, message = _process(job, folder, pi)
        except Exception:
            traceback.print_exc()
            state, outputs, message = "echec", [], "erreur de calcul sur la machine compagne"
        finally:
            if awake:
                awake.terminate()
            if eveil:
                eveil.__exit__(None, None, None)
        duration = round(time.time() - started)
        conf = config()
        if empreinte:
            # Pi migre : resultat.v2.json seul, signe par notre cle v2 (la puce). S'il ne peut
            # pas etre signe, rien n'est rendu : le travail repart en file au redemarrage.
            try:
                _rendre_v2(pi, folder, job_id, empreinte, state, message, duration, outputs)
            except Exception as exc:
                log("%s : resultat v2 de %s non signe : %s" % (pi, job_id, exc))
                state, message = "echec", "resultat v2 non signe : %s" % exc
        else:  # Pi encore en v1
            result = proto.sign(key(), {
                "type": "resultat", "travail": job_id, "compagnon": conf["id"], "etat": state, "message": message,
                "duree": duration,
                "sorties": {name: proto.file_digest(os.path.join(folder, name)) for name in outputs}})
            _write(os.path.join(folder, "resultat.json"), result)
        ok = state == "fait"
        with _stats_lock:  # deux files peuvent finir en meme temps
            data = stats(pi)
            data.update(faits=data.get("faits", 0) + ok, echecs=data.get("echecs", 0) + (not ok),
                        secondes=data.get("secondes", 0) + duration, en_cours=None,
                        dernier={"t": time.time(), "type": job.get("type"), "etat": state, "message": message,
                                 "duree": duration})
            _write(os.path.join(STATS, pi + ".json"), data)
        log("%s : %s %s (%s), %d s" % (pi, job_id, state, message, duration))
        if link:
            link.send({"type": "fini", "travail": job_id})
        claimed = _claim(share, fast, pi)


def service():
    conf = config()
    key()
    log("service demarre : %s (%s), sait faire : %s" % (conf["nom"], conf["id"], ", ".join(capabilities()) or "rien"))

    def worker(name):
        while True:
            pi = _queues[name].get()
            try:
                _work(pi, name == "rapide")
            except Exception:
                traceback.print_exc()

    try:
        _requeue_interrupted()
    except Exception:
        traceback.print_exc()
    for name in _queues:
        threading.Thread(target=worker, args=(name,), daemon=True).start()
    if "tickets" in capabilities():
        threading.Thread(target=_tickets_boucle, daemon=True).start()
    last_scan = last_beat = last_reception = 0
    while True:
        current = bridges()
        for pi in current:
            if pi not in _links or not _links[pi].is_alive():
                _links[pi] = LiaisonV2(pi) if _etat_v2(pi) else Link(pi)
                _links[pi].start()
        for pi in list(_links):
            if pi not in current:
                _links.pop(pi).shutdown()
        direct = {pi for pi in current if _links.get(pi) and _links[pi].direct}
        # Liaison directe : NAS releve toutes les 5 min, en filet de securite
        # si un avis s'est perdu ; sans elle, en differe toutes les 12 h.
        every = SCAN_SEC if len(direct) == len(current) else NAS_FALLBACK_SEC
        if time.time() - last_scan > every:
            last_scan = time.time()
            for pi in current:
                _wake_workers(pi)
        if pont2 is not None and time.time() - last_reception > 3600:
            last_reception = time.time()
            for pi, card in current.items():
                _publier_reception(pi, card)
        if len(direct) < len(current) and time.time() - last_beat > NAS_FALLBACK_SEC:
            last_beat = time.time()
            for pi, card in current.items():
                try:
                    _nas_beat(pi, card)
                except Exception as exc:
                    log("%s : signe de vie sur le NAS impossible (%r)" % (pi, exc))
        time.sleep(LOOP_SEC)


# --- etat --------------------------------------------------------------------------------

def _when(t):
    if not t:
        return "jamais"
    day = time.strftime("%Y-%m-%d", time.localtime(t))
    today = time.strftime("%Y-%m-%d")
    yesterday = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
    prefix = "aujourd'hui" if day == today else "hier" if day == yesterday else "le " + time.strftime(
        "%d/%m", time.localtime(t))
    return "%s à %s" % (prefix, time.strftime("%H h %M", time.localtime(t)))


def _plural(n, word):
    return "%d %s%s" % (n, word, "s" if n > 1 else "")


def _duration(sec):
    sec = int(sec or 0)
    if sec < 90:
        return _plural(sec, "seconde")
    if sec < 5400:
        return "%d minutes" % round(sec / 60)
    return "%d heures %02d" % (sec // 3600, (sec % 3600) // 60)


def service_running():
    if WINDOWS:
        return pw.service_actif()
    if sys.platform == "darwin":
        out = subprocess.run(["launchctl", "list"], capture_output=True, text=True).stdout
        return LABEL in out
    return subprocess.run(["systemctl", "--user", "is-active", "--quiet", "nearfield-bridge"]).returncode == 0


def status_text():
    conf = config()
    caps = capabilities()
    lines = ["Service de fond : %s." % ("actif" if service_running() else "en pause"),
             "Cette machine : %s, sait faire : %s." % (conf["nom"], ", ".join(caps) or "rien pour l'instant")]
    current = bridges()
    if not current:
        lines.append("Aucun pont. Choisis « Appairer avec un Pi » pour en créer un.")
    for pi, card in sorted(current.items()):
        data = stats(pi)
        if data.get("connecte"):
            link = "connecté depuis %s" % _when(data.get("depuis"))
        else:
            link = "pas connecté" + (" (%s)" % data["erreur"] if data.get("erreur") else "")
        lines.append("Pont avec %s : %s." % (pi, link))
        done = data.get("faits", 0)
        lines.append("  %s %s, %d sans résultat, %s de calcul au total." % (
            _plural(done, "travail").replace("travails", "travaux"), "réussi" + ("s" if done > 1 else ""),
            data.get("echecs", 0), _duration(data.get("secondes"))))
        if data.get("en_cours"):
            lines.append("  Travail en cours : %s." % data["en_cours"])
        last = data.get("dernier")
        if last:
            lines.append("  Dernier travail : %s, %s, %s (%s, %s)." % (
                _when(last.get("t")), last.get("type"), "réussi" if last.get("etat") == "fait" else "sans résultat",
                last.get("message"), _duration(last.get("duree"))))
        lines.append("  Disque du NAS : %s. Créé %s." % (
            "accessible" if find_share(card) else "absent", _when(card.get("appaire"))))
    return "\n".join(lines)


def bridges_list():
    out = []
    for pi in sorted(bridges()):
        data = stats(pi)
        out.append("%s\tPont avec %s, %s" % (pi, pi, "connecté" if data.get("connecte") else "pas connecté"))
    return "\n".join(out)


def service_control(action):
    if WINDOWS:
        pw.service_pause() if action == "pause" else pw.service_reprise()
        time.sleep(2)
    elif sys.platform == "darwin":
        subprocess.run(["launchctl", "unload" if action == "pause" else "load", PLIST],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.run(["systemctl", "--user", "stop" if action == "pause" else "start", "nearfield-bridge"])
    time.sleep(1)
    running = service_running()
    if action == "pause":
        return "OK", ("Service en pause : le Pi ne peut plus confier de travail à cette machine."
                      if not running else "Le service tourne encore.")
    return "OK", "Service relancé." if running else "Le service n'a pas démarré."


def _print(result):
    print("\t".join(result))
    return 0 if result[0] == "OK" else 1


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "etat"
    if WINDOWS and os.environ.get("CLAUDECODE") and command in ("appairage", "appairage-attendre", "humain"):
        # L'application Claude du Store isole AppData : une cle CNG creee d'ici serait invisible du service.
        print("Lancé depuis l'application Claude (AppData isolé) : passe par le raccourci « Nearfield Bridge ».")
        sys.exit(2)
    if command == "service":
        service()
    elif command == "etat":
        print(status_text())
    elif command == "ponts":
        print(bridges_list())
    elif command == "appairage":
        sys.exit(pairing_terminal())
    elif command == "appairage-attendre":
        sys.exit(_print(pairing_wait()))
    elif command == "appairage-code":
        sys.exit(_print(pairing_decide()))
    elif command == "humain":
        sys.exit(_print(humain_creer()))
    elif command == "oublier" and len(sys.argv) > 2:
        sys.exit(_print(forget(sys.argv[2])))
    elif command in ("service-pause", "service-reprise"):
        sys.exit(_print(service_control(command.split("-")[1])))
    elif command == "service-etat":
        print("actif" if service_running() else "en pause")
    # Moteur (distribution WSL d'un PC Windows) : le pont Windows y fait calculer ce que Windows ne sait pas.
    # Entree JSON sur stdin ; la reponse est la derniere ligne, prefixee MOTEUR: (les modules impriment aussi).
    elif command == "moteur-capacites":
        print("MOTEUR:" + json.dumps(capabilities()))
    elif command == "moteur-travail" and len(sys.argv) > 2:
        print("MOTEUR:" + json.dumps(list(_process(json.load(sys.stdin), sys.argv[2]))))
    elif command == "moteur-appel":
        appel = json.load(sys.stdin)
        if (appel.get("module"), appel.get("fonction")) not in (("tetra_neo", "decoder"), ("numerique_neo", "decoder")):
            sys.exit("appel refuse")
        import importlib
        fonction = getattr(importlib.import_module(appel["module"]), appel["fonction"])
        print("MOTEUR:" + json.dumps(fonction(*appel.get("args", []), **appel.get("kwargs", {})), default=str))
    else:
        print(__doc__)
        sys.exit(2)
