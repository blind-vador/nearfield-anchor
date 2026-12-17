"""Alarmes (2026-10-24, demande utilisateur) : un evenement grave (urgence
d'avion, balise de detresse, alarme electrique, antenne muette...) ne se dit
pas une fois : sa sonnerie tourne en boucle, et le message vocal est dit
par-dessus, a chaque moitie de la longueur de la sonnerie, jusqu'a ce que
l'utilisateur tape "compris" a la console (acquitter()).

  - le message est synthetise a chaque changement (voix de la source : Microsoft, Piper,
    Mac, Google...), garde dans CACHE_DIR le temps de l'alarme, puis rejoue
    tel quel : aucun nouveau calcul tant qu'elle dure ;
  - apres chaque message, au moins dix secondes de sonnerie seule ; la
    sonnerie baisse (SOUS_LA_VOIX) le temps qu'elle parle ;
  - sans limite de duree, nuit comprise (choix de l'utilisateur, 2026-10-24) ;
  - deux autres formes : une_fois=True, un seul tour (sonnerie et message
    superposes, puis fin : Pi bride par la chaleur, pour ne pas le faire
    chauffer davantage) ; rappel_sec=N, un tour redit toutes les N secondes
    tant que encore() le dit et que personne n'a dit "compris" (veille qui
    plante en boucle, NAS injoignable : de temps en temps, jamais en continu) ;
  - journal des alarmes (lib/journaux.py, prefixe "alarme_") : chaque alarme
    jouee y est rangee, une seule sonnerie suivie du message, avec sa fiche
    (evenement, texte, et comment elle a fini) ;
  - commande "sons" : "son seul" = la sonnerie en boucle sans la voix ;
    "rien" = rien d'audible, mais l'alarme est quand meme rangee au journal.

Les alarmes d'un meme service passent l'une apres l'autre ; entre services,
le verrou audio (source "alertes", la plus prioritaire) les met en file.
"""
import chemins
import datetime
import hashlib
import json
import os
import subprocess
import threading
import time

import numpy as np

import audio_lock
import sons
from phrases import dire

ACTIVES_DIR = "/tmp/alarmes_actives"      # une fiche par alarme qui sonne (pid : purge des morts)
ACK_PATH = chemins.base("alarmes_acquit.json")
CACHE_DIR = "/tmp/alarmes_voix"           # messages synthetises, le temps de l'alarme
ENCORE_SEC = 60                           # rappel : on regarde toutes les minutes si le probleme dure
RAFRAICHIR_SEC = 60                       # alarme sans fin : son entree au verrou audio reste vivante
PREMIERE_VOIX_MAX_SEC = 4.0               # sonnerie longue (7500 : 1 min) : la voix n'attend pas 30 s
SOUS_LA_VOIX = 0.45
SOURCE_AUDIO = "alertes"
RATE = 44100
CANAUX = 2
PAUSE_VOCALE_SEC = 10
_une_a_la_fois = threading.Lock()         # un seul son d'alarme a la fois dans ce service
_en_cours = set()                         # evenements deja en file ou qui sonnent, dans ce service


def _log(texte):
    print(f"[alarmes] {texte}", flush=True)


# --- acquittement (commande "compris") -------------------------------------------

ABSENCE = chemins.base("alarmes_absence.json")
CONTROLE_SEC = 10
_garde = threading.Lock()


def absence():
    """Etat partage, persistant. Une echeance depassee retablit le son."""
    try:
        with open(ABSENCE, encoding="utf-8") as f:
            d = json.load(f)
        fin = float(d.get("fin") or 0)
        return bool(d["actif"] and (not fin or time.time() < fin)), fin
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False, 0


def regler_absence(actif, duree=0):
    tmp = f"{ABSENCE}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"actif": actif, "fin": time.time() + duree if actif and duree else 0}, f)
    os.replace(tmp, ABSENCE)


def _vivant(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def actives():
    """Alarmes qui sonnent en ce moment, tous services confondus : [fiche]."""
    out = []
    try:
        noms = sorted(os.listdir(ACTIVES_DIR))
    except OSError:
        return out
    for nom in noms:
        if not nom.endswith(".json"):
            continue
        chemin = os.path.join(ACTIVES_DIR, nom)
        try:
            with open(chemin, encoding="utf-8") as f:
                fiche = json.load(f)
        except (OSError, ValueError):
            continue
        if _vivant(fiche.get("pid", 0)):
            out.append(fiche)
        else:
            try:
                os.remove(chemin)
            except OSError:
                pass
    return out


def acquitter():
    """ "compris" : arrete toutes les alarmes en cours ; rend leurs fiches."""
    en_cours = actives()
    tmp = f"{ACK_PATH}.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"t": time.time()}, f)
    os.replace(tmp, ACK_PATH)
    return en_cours


def _acquittee(debut):
    try:
        return os.path.getmtime(ACK_PATH) > debut
    except OSError:
        return False


# --- son ---------------------------------------------------------------------------

def _pcm(chemin):
    """PCM entier 16 bits entrelace (RATE, CANAUX), en flottants ; None si illisible."""
    if not chemin or not os.path.exists(chemin):
        return None
    try:
        brut = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-i", chemin,
                               "-f", "s16le", "-ac", str(CANAUX), "-ar", str(RATE), "-"],
                              capture_output=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    brut = brut[: len(brut) - len(brut) % (2 * CANAUX)]
    return np.frombuffer(brut, dtype=np.int16).astype(np.float32) if brut else None


def _voix(texte, source):
    """Message synthetise une fois, garde dans CACHE_DIR ; chemin ou None."""
    import prise_vocale
    os.makedirs(CACHE_DIR, exist_ok=True)
    cle = hashlib.sha1(f"{source}|{texte}".encode()).hexdigest()[:16]
    chemin = os.path.join(CACHE_DIR, f"{cle}_{os.getpid()}_{threading.get_ident()}.mp3")
    if os.path.exists(chemin) and os.path.getsize(chemin) > 0:
        return chemin
    try:
        if prise_vocale.synthesize(texte, chemin, source):
            return chemin
    except Exception as exc:
        _log(f"synthese impossible : {exc!r}")
    return None


def boucle_meteo(son, texte, duree, label, annoncer, conseil=False):
    """Meteo et crues utilisent un jingle avant la phrase, sans mixage."""
    import sound_player
    fin = time.time() + duree
    intervalle = None
    while time.time() < fin:
        annoncer(son, texte, sound_timeout_sec=90, label=label, repetitive=True)
        if conseil or time.time() < fin:
            if intervalle is None:
                pcm = _pcm(son)
                intervalle = (np.resize(pcm, PAUSE_VOCALE_SEC * RATE * CANAUX)
                              .astype(np.int16).tobytes() if pcm is not None else b"")
            debut = time.monotonic()
            if intervalle:
                sound_player.play_sound_effect(son, timeout_sec=PAUSE_VOCALE_SEC + 3,
                                               label=label, pcm=intervalle)
            time.sleep(max(0, PAUSE_VOCALE_SEC - (time.monotonic() - debut)))
        else:
            break


def _sonner(sonnerie, voix, debut, une_fois=False, controle=None):
    """Sonnerie en boucle, voix par-dessus jusqu'au
    "compris" ; rend "compris". une_fois : un seul tour (la sonnerie, et le
    message une fois), rend "fini"."""
    alarme = _pcm(sonnerie)
    if alarme is None:
        _log(f"sonnerie illisible : {sonnerie}")
        return "sans_son"
    parole = _pcm(voix) if voix else None
    n = len(alarme)
    demi = max(CANAUX, (n // 2) // CANAUX * CANAUX)
    morceau = RATE * CANAUX // 10
    prochaine = min(demi, int(PREMIERE_VOIX_MAX_SEC * RATE) * CANAUX)
    voix_debut = None
    pos = 0
    voix_dite = False
    rafraichi = time.time()
    lecteur = subprocess.Popen(["aplay", "-q", "-D", "default", "-r", str(RATE), "-f", "S16_LE", "-c", str(CANAUX)],
                               stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    resultat = "interrompue"
    try:
        while True:
            if _acquittee(debut):
                resultat = "compris"
                break
            raison = controle() if controle else None
            pause_finie = voix_debut is None and (not voix_dite or pos >= prochaine)
            if raison and (raison != "actualiser" or pause_finie):
                resultat = raison
                break
            if une_fois and pos >= n and (parole is None or voix_dite):
                resultat = "fini"
                break
            if time.time() - rafraichi >= RAFRAICHIR_SEC:
                audio_lock.rafraichir()
                rafraichi = time.time()
            idx = np.arange(pos, pos + morceau)
            if une_fois:
                a = np.zeros(morceau, dtype=np.float32)
                dans_sonnerie = idx < n
                a[dans_sonnerie] = alarme[idx[dans_sonnerie]]
            else:
                a = alarme[idx % n]
            if parole is not None and not (une_fois and voix_dite):
                if voix_debut is None and pos + morceau > prochaine and raison != "actualiser":
                    voix_debut = prochaine
                if voix_debut is not None:
                    decal = pos - voix_debut
                    v = np.zeros(morceau, dtype=np.float32)
                    de, dans = max(0, -decal), max(0, decal)
                    k = max(0, min(morceau - de, len(parole) - dans))
                    v[de:de + k] = parole[dans:dans + k]
                    gain = np.ones(morceau, dtype=np.float32)
                    gain[de:de + k] = SOUS_LA_VOIX
                    a = a * gain + v
                    if decal + morceau >= len(parole):
                        fin_voix = voix_debut + len(parole)
                        prochaine = fin_voix + PAUSE_VOCALE_SEC * RATE * CANAUX
                        voix_debut = None
                        voix_dite = True
            data = np.clip(a, -32768, 32767).astype(np.int16).tobytes()
            lecteur.stdin.write(audio_lock.scale(data))
            pos += morceau
    except (BrokenPipeError, OSError) as exc:
        _log(f"lecture interrompue : {exc!r}")
    finally:
        try:
            lecteur.stdin.close()
        except OSError:
            pass
        if resultat not in ("fini", "actualiser"):
            lecteur.terminate()  # "compris" : on coupe net, sans attendre la fin du tampon
        try:
            lecteur.wait(timeout=5)
        except subprocess.TimeoutExpired:
            lecteur.kill()
    return resultat


# --- journal des alarmes -------------------------------------------------------------

def _au_journal(evenement, texte, sonnerie, voix, source):
    """Une sonnerie puis le message (sans nouvelle synthese) ; chemin de la prise."""
    import prise_vocale
    try:
        return prise_vocale.record(texte, sonnerie, f"alarme_{evenement}", {"evenement": evenement,
                                   "alarme": True}, source, voix=voix)
    except Exception as exc:
        _log(f"journal des alarmes : {exc!r}")
        return None


def _noter_fin(prise, resultat, debut):
    if not prise:
        return
    fiche = prise[:-4] + ".json"
    try:
        with open(fiche, encoding="utf-8") as f:
            data = json.load(f)
        data.update(fin=resultat, duree_sec=round(time.time() - debut),
                    fin_a=datetime.datetime.now().strftime("%H:%M"))
        with open(fiche, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, default=str)
    except (OSError, ValueError):
        pass


# --- declenchement -----------------------------------------------------------------

def _attendre(debut, rappel_sec, encore):
    """Entre deux rappels : "compris", "resolue" (encore() dit que c'est
    fini) ou "rappel" (le moment de redire)."""
    fin = time.time() + rappel_sec
    vu = time.time()
    while time.time() < fin:
        if absence()[0]:
            return "absence"
        if _acquittee(debut):
            return "compris"
        if encore and time.time() - vu >= ENCORE_SEC:
            vu = time.time()
            try:
                if not encore():
                    return "resolue"
            except Exception as exc:
                _log(f"encore() : {exc!r}")
        time.sleep(2)
    return "rappel"


def _alarme(evenement, texte, source, quand_fini, une_fois=False, rappel_sec=None, encore=None,
            actualiser=None):
    debut = time.time()
    sonnerie = sons.chemin(evenement)
    mode = sons.mode(evenement)
    absent = absence()[0]
    fin_message = "" if une_fois or absent else dire("alarmes.dis_compris_rappel" if rappel_sec else "alarmes.dis_compris")
    message = f"{texte} {fin_message}".strip() if texte else None
    voix = _voix(message, source) if message and mode == "son_phrase" else None
    prise = [None]
    initiale = voix
    rangement = threading.Thread(target=lambda texte=texte, voix=voix: prise.__setitem__(
        0, _au_journal(evenement, texte or dire(f"sons.evenement_{evenement}"), sonnerie,
                       voix if mode == "son_phrase" else None, source)), daemon=True)
    rangement.start()
    forme = "une fois" if une_fois else (f"rappel toutes les {rappel_sec // 60} min" if rappel_sec else "en boucle")
    _log(f"{evenement} ({mode}, {forme}) : {texte}")
    resultat = "absence" if absent else "muette"
    fiche_active = None
    if mode != "rien" and not absent:
        # Les sondes (disque, systemctl...) ne doivent jamais bloquer aplay.
        fin = threading.Event()
        demande = {"fin": None, "texte": texte}

        def surveiller():
            prochain = 0
            while not fin.is_set():
                if absence()[0]:
                    demande["fin"] = "absence"
                    return
                if time.monotonic() >= prochain:
                    prochain = time.monotonic() + CONTROLE_SEC
                    try:
                        if encore and not rappel_sec:
                            etat = encore()
                            if not etat or isinstance(etat, str):
                                demande["fin"] = etat or "resolue"
                                return
                        if actualiser:
                            demande["texte"] = actualiser()
                    except Exception as exc:
                        _log(f"controle {evenement} : {exc!r}")
                fin.wait(1)

        def controle():
            return demande["fin"] or ("actualiser" if demande["texte"] != texte else None)

        threading.Thread(target=surveiller, daemon=True).start()
        try:
            os.makedirs(ACTIVES_DIR, exist_ok=True)
            fiche_active = os.path.join(ACTIVES_DIR, f"{debut:.3f}_{os.getpid()}_{threading.get_ident()}.json")
            while True:
                tmp = fiche_active + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"evenement": evenement, "texte": texte or "", "pid": os.getpid(),
                               "debut": debut}, f, ensure_ascii=False)
                os.replace(tmp, fiche_active)
                with _une_a_la_fois:
                    if demande["fin"] or absence()[0]:
                        resultat = demande["fin"] or "absence"
                        break
                    lock = audio_lock.acquire(SOURCE_AUDIO)
                    try:
                        resultat = controle() or _sonner(sonnerie, voix, debut,
                            une_fois=une_fois or bool(rappel_sec), controle=controle)
                    finally:
                        audio_lock.release(lock)
                if resultat == "actualiser":
                    nouveau = demande["texte"]
                    if mode == "son_phrase":
                        fichier = _voix(f"{nouveau} {fin_message}".strip(), source)
                        if voix and voix != fichier and voix != initiale:
                            try:
                                os.remove(voix)
                            except OSError:
                                pass
                        voix = fichier
                    texte = nouveau
                    _log(f"{evenement} actualise : {texte}")
                    continue
                if resultat != "fini" or not rappel_sec:
                    break
                resultat = _attendre(debut, rappel_sec, encore)  # le verrou n'est pas garde entre deux rappels
                if resultat != "rappel":
                    break
        finally:
            fin.set()
            if fiche_active:
                try:
                    os.remove(fiche_active)
                except OSError:
                    pass
    rangement.join(timeout=120)
    _noter_fin(prise[0], resultat, debut)
    for chemin in {initiale, voix} - {None}:
        try:
            os.remove(chemin)
        except OSError:
            pass
    _log(f"{evenement} : fin ({resultat})")
    if quand_fini:
        try:
            quand_fini(resultat)
        except Exception as exc:
            _log(f"apres l'alarme : {exc!r}")
    return resultat


def _alarme_sure(cle, evenement, *args, **reglages):
    try:
        _alarme(evenement, *args, **reglages)
    except Exception as exc:  # une alarme ratee n'arrete pas la veille
        _log(f"{evenement} : echec {exc!r}")
    finally:
        with _garde:
            _en_cours.discard(cle)


def declencher(evenement, texte, source=None, quand_fini=None, attendre=False, une_fois=False, rappel_sec=None,
               encore=None, actualiser=None, ident=None):
    """Lance l'alarme (fil a part : la veille continue). quand_fini(resultat) :
    "compris", "fini" (une_fois), "resolue" (rappel : encore() a dit non),
    "absence" (journal seul), "muette" (reglee sur rien), "sans_son" ou "interrompue"."""
    if source is None:
        import voix_sources
        source = voix_sources.source_pour()
    cle = (evenement, ident) if ident is not None else evenement
    with _garde:
        if cle in _en_cours:
            _log(f"{evenement} sonne deja : pas de seconde alarme")
            return None
        _en_cours.add(cle)
    fil = threading.Thread(target=_alarme_sure, args=(cle, evenement, texte, source, quand_fini), daemon=True,
                           kwargs={"une_fois": une_fois, "rappel_sec": rappel_sec, "encore": encore, "actualiser": actualiser},
                           name=f"alarme_{evenement}")
    fil.start()
    if attendre:
        fil.join()
    return fil
