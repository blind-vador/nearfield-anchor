"""Equivalents Windows de ce que le pont compagnon fait sur Mac (osascript, launchd,
caffeinate, ioreg) et sur Linux (systemd, /proc). Charge seulement sous Windows
(sys.platform == "win32") ; aucune dependance hors de la bibliotheque standard.

- Dialogues : boites de message de Windows (user32), lues par NVDA, Narrateur ou
  JAWS. « Non » (refuser) est le bouton par defaut des validations.
- Service : tache planifiee « Nearfield Bridge », lancee a l'ouverture de session
  (les dialogues de validation doivent s'ouvrir dans la session de la personne).
- Veille : SetThreadExecutionState pendant un calcul (sans toucher aux reglages).
- Session : poste verrouille ou non, inactivite clavier/souris (GetLastInputInfo).
"""
import ctypes
import os
import socket
import subprocess
import threading
import time
from ctypes import wintypes

TACHE = "Nearfield Bridge"
SANS_FENETRE = 0x08000000  # CREATE_NO_WINDOW : pas de console qui clignote

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# --- dialogues ---------------------------------------------------------------------------

MB_YESNO = 0x4
MB_ICONQUESTION = 0x20
MB_ICONWARNING = 0x30
MB_DEFBUTTON2 = 0x100
MB_SYSTEMMODAL = 0x1000
MB_SETFOREGROUND = 0x10000
MB_TOPMOST = 0x40000
IDYES, IDNO = 6, 7
DELAI_EXPIRE = 32000  # code rendu par MessageBoxTimeoutW quand le delai est passe
WM_COMMAND = 0x0111

# MessageBoxTimeoutW : non documentee mais presente dans user32 depuis Windows XP ; si
# elle manquait, MessageBoxW (sans delai) prend le relais.
try:
    _boite_delai = _user32.MessageBoxTimeoutW
    _boite_delai.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT,
                             wintypes.WORD, wintypes.DWORD]
    _boite_delai.restype = ctypes.c_int
except AttributeError:
    _boite_delai = None
_user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
_user32.MessageBoxW.restype = ctypes.c_int
_user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
_user32.FindWindowW.restype = wintypes.HWND
_user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


def _boite(titre, texte, drapeaux, delai_s):
    if _boite_delai is not None:
        return _boite_delai(None, texte, titre, drapeaux, 0, int(delai_s * 1000) if delai_s else 0)
    return _user32.MessageBoxW(None, texte, titre, drapeaux)


def oui_non(titre, texte, defaut_non=False, delai_s=None, continuer=None):
    """Question Oui / Non dans une boite de message lue par le lecteur d'ecran.
    Rend True (Oui), False (Non ou delai passe), ou None si continuer() a rendu False
    pendant l'attente (l'autre machine a deja tranche : la boite est fermee)."""
    drapeaux = MB_YESNO | MB_SETFOREGROUND | MB_TOPMOST | MB_SYSTEMMODAL
    drapeaux |= (MB_ICONWARNING | MB_DEFBUTTON2) if defaut_non else MB_ICONQUESTION
    # Titre unique : c'est par lui qu'on retrouve la boite pour la fermer.
    titre_unique = "%s (%s)" % (titre, time.strftime("%H h %M"))
    resultat = {}
    fil = threading.Thread(target=lambda: resultat.update(r=_boite(titre_unique, texte, drapeaux, delai_s)),
                           daemon=True)
    fil.start()
    interrompu = False
    while fil.is_alive():
        fil.join(0.5)
        if continuer is not None and fil.is_alive() and not continuer():
            interrompu = True
            fenetre = _user32.FindWindowW("#32770", titre_unique)
            if fenetre:
                _user32.PostMessageW(fenetre, WM_COMMAND, IDNO, 0)
            fil.join(5)
            break
    if interrompu:
        return None
    return resultat.get("r") == IDYES


def choisir(titre, libelles, delai_s=None):
    """Choix dans une liste, une question Oui / Non par option (accessible sans
    composant particulier). Rend l'indice choisi, ou None si aucune n'est prise."""
    for i, libelle in enumerate(libelles):
        reponse = oui_non(titre, "Choix %d sur %d :\n\n%s\n\nOui : je choisis ceci. Non : option suivante."
                          % (i + 1, len(libelles), libelle), defaut_non=True, delai_s=delai_s)
        if reponse:
            return i
    return None


# --- veille ------------------------------------------------------------------------------

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
_kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
_kernel32.SetThreadExecutionState.restype = wintypes.DWORD


class Eveil:
    """Empeche la mise en veille du PC tant qu'un calcul tourne (l'ecran peut s'eteindre).
    L'etat est porte par le fil d'execution qui l'a demande : a lancer et arreter dans le meme."""

    def __enter__(self):
        _kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        return self

    def __exit__(self, *exc):
        _kernel32.SetThreadExecutionState(ES_CONTINUOUS)
        return False


# --- session ----------------------------------------------------------------------------

class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


_user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_user32.OpenInputDesktop.restype = wintypes.HANDLE
_user32.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                              ctypes.POINTER(wintypes.DWORD)]
_user32.CloseDesktop.argtypes = [wintypes.HANDLE]
_kernel32.GetTickCount.restype = wintypes.DWORD
UOI_NAME = 2
DESKTOP_READOBJECTS = 0x0001


def _verrouille():
    """Le bureau qui recoit le clavier n'est pas celui de la session (« Default ») quand
    le poste est verrouille, ou pendant une demande d'elevation."""
    bureau = _user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
    if not bureau:
        return True
    try:
        nom = ctypes.create_unicode_buffer(256)
        taille = wintypes.DWORD()
        if not _user32.GetUserObjectInformationW(bureau, UOI_NAME, nom, ctypes.sizeof(nom), ctypes.byref(taille)):
            return None
        return nom.value.lower() != "default"
    finally:
        _user32.CloseDesktop(bureau)


def etat_session():
    """{session_ouverte, verrouille, inactif_s}, comme session_state() sur Mac."""
    etat = {"session_ouverte": True}
    try:
        v = _verrouille()
        if v is not None:
            etat["verrouille"] = v
    except OSError:
        pass
    info = _LASTINPUTINFO(ctypes.sizeof(_LASTINPUTINFO), 0)
    if _user32.GetLastInputInfo(ctypes.byref(info)):
        etat["inactif_s"] = ((_kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) // 1000
    return etat


# --- reseau -----------------------------------------------------------------------------

def identite_reseau():
    """(adresse materielle, [ips]) de l'interface de la route par defaut."""
    ip = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("1.1.1.1", 9))  # UDP : rien n'est envoye, on lit juste l'adresse choisie
            ip = s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        return None, []
    mac = None
    try:
        sortie = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "(Get-NetIPAddress -IPAddress '%s' -ErrorAction Stop | Get-NetAdapter).MacAddress" % ip],
            capture_output=True, text=True, timeout=20, creationflags=SANS_FENETRE).stdout.strip()
        if len(sortie) == 17:
            mac = sortie.replace("-", ":").lower()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return mac, [ip]


def racine_partage(chemin):
    """\\\\serveur\\partage d'un chemin UNC (pour le noter dans la fiche du pont), ou None."""
    if chemin.startswith("\\\\"):
        morceaux = chemin[2:].split("\\")
        if len(morceaux) >= 2:
            return "\\\\%s\\%s" % (morceaux[0], morceaux[1])
    return None


# --- service (tache planifiee) ----------------------------------------------------------

def _schtasks(*args):
    return subprocess.run(["schtasks"] + list(args), capture_output=True, text=True, timeout=30,
                          creationflags=SANS_FENETRE)


# Le service tient ce verrou tant qu'il tourne (service_windows.pyw) : c'est lui qui dit s'il tourne, pas l'etat
# de la tache. pythonw.exe du venv n'est qu'un lanceur : il demarre le pythonw.exe de Python, qui fait le travail.
# Arreter la tache (schtasks /End, Stop-ScheduledTask) ne tue que le lanceur : le vrai service restait orphelin,
# avec l'ancien code et le verrou, et la tache relancee repartait aussitot (2026-12-09 : pont muet, PC « hors
# ligne » pour le Pi, ancienne console chaque minute apres une mise a jour).
VERROU_SERVICE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "service.verrou")


def service_actif():
    """Vrai si un service tient le verrou."""
    import msvcrt
    try:
        f = open(VERROU_SERVICE, "a+")
    except OSError:
        return False
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        return True
    else:
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        return False
    finally:
        f.close()


def service_arreter():
    """Arrete la tache puis tout processus du service qui lui survit (le vrai pythonw.exe) ; attend le verrou."""
    _schtasks("/End", "/TN", TACHE)
    script = ("Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | "
              "Where-Object { $_.CommandLine -like '*service_windows.pyw*' -and $_.ProcessId -ne $PID } | "
              "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, text=True, timeout=60, creationflags=SANS_FENETRE)
    except (OSError, subprocess.TimeoutExpired):
        pass
    fin = time.time() + 15
    while service_actif() and time.time() < fin:
        time.sleep(0.5)


def service_pause():
    service_arreter()
    _schtasks("/Change", "/TN", TACHE, "/DISABLE")


def service_reprise():
    """Remet le service en marche ; s'il tournait deja, il est relance (nouveau code, nouvelle annonce)."""
    _schtasks("/Change", "/TN", TACHE, "/ENABLE")
    service_relancer()


def service_relancer():
    """Relance le service (remet tout de suite une annonce), comme launchctl kickstart -k."""
    service_arreter()
    _schtasks("/Run", "/TN", TACHE)


# --- mesures (puissance.py) ---------------------------------------------------------------

class _FILETIME(ctypes.Structure):
    _fields_ = [("bas", wintypes.DWORD), ("haut", wintypes.DWORD)]


def _ft(f):
    return (f.haut << 32) | f.bas


_derniers_temps = {}


def charge_processeur():
    """Part occupee du processeur (0..1) depuis l'appel precedent (ou sur 0,5 s au premier)."""
    def lire():
        inactif, noyau, utilisateur = _FILETIME(), _FILETIME(), _FILETIME()
        if not _kernel32.GetSystemTimes(ctypes.byref(inactif), ctypes.byref(noyau), ctypes.byref(utilisateur)):
            raise OSError("GetSystemTimes")
        return _ft(inactif), _ft(noyau) + _ft(utilisateur)  # le temps noyau inclut l'inactivite
    if "t" not in _derniers_temps:
        _derniers_temps["t"] = lire()
        time.sleep(0.5)
    i0, t0 = _derniers_temps["t"]
    i1, t1 = lire()
    _derniers_temps["t"] = (i1, t1)
    total = t1 - t0
    return 0.0 if total <= 0 else max(0.0, min(1.0, 1 - (i1 - i0) / total))


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def memoire_libre_mo():
    m = _MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(m)
    if not _kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        return None
    return m.ullAvailPhys // (1024 * 1024)


# --- processus externes (travaux_externes.py) ---------------------------------------------

CREATE_NEW_PROCESS_GROUP = 0x00000200


def tuer_arbre(pid):
    """Arrete un programme et tout ce qu'il a lance (equivalent de killpg)."""
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30,
                   creationflags=SANS_FENETRE)


# --- dossiers prives --------------------------------------------------------------------

def proteger_dossier(chemin):
    """Dossier lisible par ce compte seul (et SYSTEM) : l'equivalent du 0700 Unix. Les cles
    logicielles (repli, transport) y vivent ; la cle d'identite, elle, est dans le TPM."""
    utilisateur = os.environ.get("USERNAME")
    if not utilisateur:
        return False
    r = subprocess.run(["icacls", chemin, "/inheritance:r", "/grant:r", "%s:(OI)(CI)F" % utilisateur,
                        "/grant:r", "*S-1-5-18:(OI)(CI)F"], capture_output=True, timeout=60,
                       creationflags=SANS_FENETRE)
    return r.returncode == 0


# --- moteur Linux (distribution WSL "nearfield", 2026-12-04) --------------------------------
# Les decodeurs radio (GNU Radio, dsd-fme, dsd-neo, meteor, whisper.cpp, Piper) sont ecrits pour Linux et
# macOS. Sous Windows, ils tournent dans une distribution WSL dediee, installee par moteur_wsl.ps1 avec
# `installer.sh --moteur` : memes versions, memes verdicts que le Pi et le Mac. Le pont Windows garde le
# protocole, les cles (TPM) et les signatures ; le moteur ne fait que calculer :
#   travail_moteur : un travail du NAS (lora, meteor, voix, radio_juges, whisper), dossier traduit ;
#   appel_moteur   : decoder() de tetra_neo / numerique_neo (flux rtl_tcp du Pi, en direct).
# Le partage du NAS est monte dans la distribution par drvfs, avec le mot de passe enregistre dans Windows.
import json  # noqa: E402
import re  # noqa: E402

DISTRIBUTION = "nearfield"
WSL = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "wsl.exe")
MOTEUR_HOME = "/home/nearfield/.nearfield-bridge"
MOTEUR_PY = MOTEUR_HOME + "/venv/bin/python"
TRAVAUX_MOTEUR = ("lora", "meteor", "voix", "radio_juges", "whisper")
CAPACITES_MOTEUR = TRAVAUX_MOTEUR + ("tetra", "numerique", "banc")
MOTEUR_TMP = os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), ".nearfield-bridge", "tmp", "moteur")
_capacites = {"t": 0.0, "liste": []}
_montages = set()


def _wsl(args, entree=None, delai=120, root=False):
    # --exec : arguments transmis tels quels (avec « -- », wsl.exe les recompose pour le shell et les abime)
    cmd = [WSL, "-d", DISTRIBUTION] + (["-u", "root"] if root else []) + ["--exec"] + list(args)
    return subprocess.run(cmd, input=entree, capture_output=True, timeout=delai, creationflags=SANS_FENETRE,
                          text=True, encoding="utf-8", errors="replace")


def moteur_present():
    if not os.path.isfile(WSL):
        return False
    try:
        return _wsl(["test", "-x", MOTEUR_PY], delai=90).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _connexion_reseau(lettre):
    """\\\\serveur\\partage d'un lecteur reseau (S:), ou None."""
    tampon = ctypes.create_unicode_buffer(1024)
    taille = wintypes.DWORD(len(tampon))
    mpr = ctypes.WinDLL("mpr")
    if mpr.WNetGetConnectionW(lettre, tampon, ctypes.byref(taille)) == 0:
        return tampon.value
    return None


def _point_montage(serveur, partage):
    sur = lambda t: re.sub(r"[^A-Za-z0-9._-]", "_", t)  # noqa: E731
    return "/mnt/nearfield/%s/%s" % (sur(serveur.lower()), sur(partage.lower()))


def _monter(serveur, partage):
    point = _point_montage(serveur, partage)
    if point in _montages:
        # la distribution a pu s'arreter depuis (inactive) : verifie, sans remonter si c'est la
        if _wsl(["mountpoint", "-q", point], delai=60).returncode == 0:
            return point
    script = 'mountpoint -q "$1" || { mkdir -p "$1" && mount -t drvfs "$2" "$1" -o uid=1000,gid=1000; }'
    r = _wsl(["sh", "-c", script, "_", point, "\\\\%s\\%s" % (serveur, partage)], delai=120, root=True)
    if r.returncode != 0:
        raise OSError("montage du NAS dans le moteur impossible : %s" % (r.stderr or r.stdout).strip()[-200:])
    _montages.add(point)
    return point


def chemin_moteur(chemin):
    """Chemin Windows -> chemin vu par le moteur Linux."""
    chemin = os.path.abspath(chemin)
    if re.match(r"^[A-Za-z]:\\", chemin):
        unc = _connexion_reseau(chemin[:2])
        if unc:
            chemin = unc.rstrip("\\") + chemin[2:]
        else:
            return "/mnt/%s/%s" % (chemin[0].lower(), chemin[3:].replace("\\", "/"))
    m = re.match(r"^\\\\(?:wsl\$|wsl\.localhost)\\%s(\\.*)?$" % DISTRIBUTION, chemin, re.I)
    if m:
        return (m.group(1) or "\\").replace("\\", "/")
    m = re.match(r"^\\\\([^\\]+)\\([^\\]+)(\\.*)?$", chemin)
    if not m:
        raise ValueError("chemin non traduisible pour le moteur : %s" % chemin)
    return _monter(m.group(1), m.group(2)) + (m.group(3) or "").replace("\\", "/")


def chemin_windows(chemin):
    """Chemin rendu par le moteur Linux -> chemin Windows."""
    m = re.match(r"^/mnt/([a-z])(/.*)?$", chemin)
    if m:
        return "%s:%s" % (m.group(1).upper(), (m.group(2) or "/").replace("/", "\\"))
    m = re.match(r"^/mnt/nearfield/([^/]+)/([^/]+)(/.*)?$", chemin)
    if m:
        return "\\\\%s\\%s%s" % (m.group(1), m.group(2), (m.group(3) or "").replace("/", "\\"))
    return "\\\\wsl.localhost\\%s%s" % (DISTRIBUTION, chemin.replace("/", "\\"))


def _moteur(args, entree, delai):
    """Lance le pont du moteur (MOTEUR: <json> en derniere ligne). Ses fichiers temporaires vont dans le
    TEMP de Windows : le pont Windows les lit et les efface ensuite comme les siens."""
    os.makedirs(MOTEUR_TMP, exist_ok=True)
    cmd = ["env", "TMPDIR=" + chemin_moteur(MOTEUR_TMP), "PYTHONIOENCODING=utf-8", MOTEUR_PY,
           MOTEUR_HOME + "/nearfield_bridge.py"] + list(args)
    r = _wsl(cmd, entree=entree, delai=delai)
    for ligne in reversed((r.stdout or "").splitlines()):
        if ligne.startswith("MOTEUR:"):
            return json.loads(ligne[len("MOTEUR:"):])
    raise RuntimeError("moteur Linux : %s" % ((r.stderr or r.stdout or "sans reponse").strip()[-300:]))


def moteur_capacites(age_max=6 * 3600):
    """Capacites du moteur Linux (relues toutes les 6 h : chaque lecture demarre la distribution)."""
    if time.time() - _capacites["t"] > age_max:
        liste = []
        try:
            if moteur_present():
                liste = [c for c in _moteur(["moteur-capacites"], None, 300) if c in CAPACITES_MOTEUR]
        except Exception:
            liste = _capacites["liste"]
        _capacites.update(t=time.time(), liste=liste)
    return list(_capacites["liste"])


def travail_moteur(job, dossier, delai=6 * 3600):
    try:
        etat, sorties, message = _moteur(["moteur-travail", chemin_moteur(dossier)], json.dumps(job), delai)
    except Exception as exc:
        return "echec", [], "moteur Linux : %s" % exc
    return etat, sorties, message


def _windows_partout(v):
    if isinstance(v, str) and v.startswith("/"):
        return chemin_windows(v)
    if isinstance(v, dict):
        return {k: _windows_partout(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_windows_partout(x) for x in v]
    return v


def appel_moteur(module, fonction, args, kwargs, delai=900):
    """decoder(host, port, ...) dans le moteur. L'hote est resolu ici (les noms .local ne se resolvent pas
    toujours dans la distribution) ; les chemins rendus (voix, dossier temporaire) sont traduits."""
    args = list(args)
    if args and isinstance(args[0], str):
        try:
            args[0] = socket.gethostbyname(args[0])
        except OSError:
            pass
    res = _moteur(["moteur-appel"], json.dumps({"module": module, "fonction": fonction, "args": args,
                                                "kwargs": kwargs}), delai)
    return _windows_partout(res)


# --- voix de Windows (2026-12-04) : a la place de « say » sur Mac --------------------------------
# tools/pf-voix (voix OneCore, celles du Narrateur : Hortense, Julie, Paul...), construit par installer.ps1.
# Meme protocole que le Mac (capacite et champ « voix_mac » du battement, message « dire ») : le Pi n'a rien
# a changer. Windows rend du 16 bits mono a 16 ou 24 kHz ; le Pi veut du 16 bits mono a `taux` Hz.

def voix_windows(programme, langues=("fr",)):
    """Noms des voix de Windows dans ces langues (fr-FR, fr-CA...)."""
    if not os.path.isfile(programme):
        return []
    try:
        r = subprocess.run([programme, "liste"], capture_output=True, timeout=30, creationflags=SANS_FENETRE,
                           text=True, encoding="utf-8")
    except (OSError, subprocess.SubprocessError):
        return []
    noms = []
    for ligne in r.stdout.splitlines():
        nom, _, langue = ligne.partition("\t")
        if nom and langue.lower().startswith(langues):
            noms.append(nom.strip())
    return noms


def _reechantillonner(pcm, taux_source, taux):
    if taux_source == taux:
        return pcm
    import numpy as np
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    n = int(round(len(x) * taux / float(taux_source)))
    y = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    return np.clip(np.round(y), -32768, 32767).astype("<i2").tobytes()


def dire(programme, voix, texte, vitesse, wav, taux):
    """Dit `texte` avec la voix de Windows `voix` dans `wav` (16 bits, mono, `taux` Hz). vitesse : 1 = normale."""
    import wave
    brut = wav + ".windows.wav"
    try:
        r = subprocess.run([programme, "dire", voix, "%.2f" % vitesse, brut], input=texte.encode("utf-8"),
                           capture_output=True, timeout=120, creationflags=SANS_FENETRE)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or b"").decode("utf-8", "replace").strip()[-200:] or "synthese impossible")
        with wave.open(brut) as w:
            if w.getsampwidth() != 2:
                raise ValueError("format inattendu")
            pcm, taux_source, voies = w.readframes(w.getnframes()), w.getframerate(), w.getnchannels()
        if voies == 2:  # au cas ou : moyenne des deux voies
            import numpy as np
            s = np.frombuffer(pcm, dtype="<i2").reshape(-1, 2).astype(np.int32)
            pcm = (s.sum(axis=1) // 2).astype("<i2").tobytes()
        with wave.open(wav, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(taux)
            w.writeframes(_reechantillonner(pcm, taux_source, taux))
    finally:
        try:
            os.remove(brut)
        except OSError:
            pass
