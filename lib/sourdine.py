"""Interrupteur ALSA, indépendant des volumes, du scanner et du mode absence."""
import array
import math
import queue
import subprocess
import threading
import time

CONTROLE = "name=Nearfield Playback Switch"
CARTE = "Device"
_muette = False
_echap = 0.0
_bips = queue.Queue(maxsize=8)
_verrou = threading.Lock()


def _amixer(*args):
    return subprocess.run(["amixer", "-c", CARTE, *args], capture_output=True,
                          text=True, timeout=1, check=True).stdout


def _etat():
    sortie = _amixer("cget", CONTROLE)
    if ": values=off" in sortie:
        return True
    if ": values=on" in sortie:
        return False
    raise ValueError("Interrupteur Nearfield absent")


def _ouvrir():
    # Premier démarrage ou adaptateur USB rebranché. Crée le contrôle softvol.
    subprocess.run(["aplay", "-q", "-D", "nearfield_sortie", "-t", "raw", "-r", "48000",
                    "-f", "S16_LE", "-c", "2"], input=bytes(1920), stderr=subprocess.DEVNULL,
                   check=True, timeout=2)


def _regler(muet):
    try:
        _amixer("cset", CONTROLE, "off" if muet else "on")
    except subprocess.CalledProcessError:
        _ouvrir()
        _amixer("cset", CONTROLE, "off" if muet else "on")
    if _etat() != muet:
        raise ValueError("Commutation refusée")


def _son(frequence):
    audio = array.array("h")
    for n in range(2400):
        v = round(2500 * math.sin(math.tau * frequence * n / 48000) * min(1, n / 200, (2399 - n) / 200))
        audio.extend((v, v))
    return audio.tobytes()


def _lecteur():
    while True:
        frequences = _bips.get()
        try:
            signal = bytes(9600).join(_son(f) for f in frequences)
            subprocess.run(["aplay", "-q", "-D", "nearfield_bip", "-t", "raw", "-f", "S16_LE",
                            "-r", "48000", "-c", "2"], input=signal, timeout=1, check=True)
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"[sourdine] bip indisponible : {exc}", flush=True)


def _bip(*notes):
    try:
        _bips.put_nowait(notes)
    except queue.Full:
        pass


def touche(code, valeur, mods):
    global _muette, _echap
    if code == "KEY_ESC" and mods == {"ctrl"} and valeur:
        _echap = time.monotonic()
        if valeur == 1:  # jamais sur la répétition automatique
            try:
                with _verrou:
                    _regler(not _muette)
                    _muette = not _muette
                _bip(520) if _muette else _bip(650, 980)
                print(f"[sourdine] {'active' if _muette else 'inactive'}", flush=True)
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                print(f"[sourdine] échec : {exc}", flush=True)
                _bip(330, 330, 330)
        return True
    if _muette and valeur == 1:
        _bip(780)
    return False


def filtrer(touche):
    global _echap
    if touche == "\x1b" and time.monotonic() - _echap < .6:
        _echap = 0.0
        return True
    return _muette


def _surveiller():
    # Seul le retour de la carte peut faire disparaître son contrôle.
    while True:
        time.sleep(2)
        if not _muette:
            continue
        with _verrou:
            if not _muette:
                continue
            try:
                if _etat():
                    continue
            except (OSError, subprocess.SubprocessError, ValueError):
                pass
            try:
                _regler(True)
            except (OSError, subprocess.SubprocessError, ValueError):
                pass


def demarrer():
    global _muette
    try:
        _muette = _etat()
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    threading.Thread(target=_lecteur, daemon=True, name="bips").start()
    threading.Thread(target=_surveiller, daemon=True, name="sourdine").start()
