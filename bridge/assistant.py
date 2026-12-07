"""Assistant d'installation d'une machine compagne nearfield (Mac, Windows, Linux).

Lance par installer-compagne.ps1 (Windows) ou installer-compagne.sh (Mac, Linux), a la racine du
depot. Il rassemble les pieces une a une, en disant ce qu'il trouve et en demandant avant d'agir :

  1. le Pi nearfield, cherche sur le reseau local (bridge/decouverte.py, mDNS) ;
  2. le partage du NAS, monte pour se reconnecter tout seul a chaque ouverture de session ;
  3. les outils (Rust, compilateur) qu'il faut pour construire le pont ;
  4. le pont compagnon (bridge/installer.ps1 ou bridge/installer.sh) ;
  5. sous Windows, le moteur Linux des decodeurs (bridge/moteur_wsl.ps1, distribution WSL) ;
  6. la puce (TPM, Secure Enclave) et Windows Hello ou Touch ID pour la cle humaine ;
  7. l'application Prismaforge, si son depot est a cote de celui-ci ;
  8. l'appairage, avec la console du Pi.

On peut le relancer autant de fois qu'on veut : ce qui est deja en place est dit et saute.
Texte simple, une question a la fois : lu tel quel par NVDA, VoiceOver ou Orca.

    python assistant.py            # installation guidee
    python assistant.py --verifier # etat des lieux seulement, ne change rien
"""
import getpass
import os
import re
import shutil
import subprocess
import sys

ICI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ICI)
import decouverte  # noqa: E402

DEPOT = os.path.dirname(ICI)
WINDOWS = sys.platform == "win32"
MAC = sys.platform == "darwin"
SYSTEME = "Windows" if WINDOWS else ("macOS" if MAC else "Linux")
MAISON = os.environ.get("USERPROFILE") if WINDOWS else os.path.expanduser("~")
PONT = os.path.join(MAISON, ".nearfield-bridge")
PARTAGE_TXT = os.path.join(PONT, "partage.txt")
PRISMAFORGE = os.environ.get("PRISMAFORGE") or os.path.join(os.path.dirname(DEPOT), "prismaforge")
PY_PONT = os.path.join(PONT, "venv", "Scripts", "python.exe") if WINDOWS else (shutil.which("python3") or "python3")
CARGO = os.path.join(MAISON, ".cargo", "bin", "cargo.exe" if WINDOWS else "cargo")
ETAPES = 8
VERIFIER = "--verifier" in sys.argv


# --- dialogue ---------------------------------------------------------------------------

def dire(texte=""):
    print(texte, flush=True)


def etape(n, titre):
    dire()
    dire("Étape %d sur %d : %s." % (n, ETAPES, titre))


def oui(question, defaut=True):
    """Question oui / non. En mode --verifier : jamais d'action, donc non."""
    if VERIFIER:
        return False
    suffixe = " (o pour oui, n pour non ; Entrée : %s) " % ("oui" if defaut else "non")
    while True:
        try:
            r = input(question + suffixe).strip().lower()
        except EOFError:
            return False
        if not r:
            return defaut
        if r[0] in "oy":
            return True
        if r[0] == "n":
            return False
        dire("Réponds o ou n.")


def demander(question, defaut=""):
    if VERIFIER:
        return defaut
    try:
        r = input(question + (" (Entrée : %s) " % defaut if defaut else " ")).strip()
    except EOFError:
        return defaut
    return r or defaut


def choisir(question, libelles):
    """Numero choisi (0, 1, ...) ou None."""
    dire(question)
    for i, l in enumerate(libelles, 1):
        dire("  %d : %s" % (i, l))
    if VERIFIER:
        return None
    while True:
        try:
            r = input("Ton choix (numéro, Entrée pour aucun) : ").strip()
        except EOFError:
            return None
        if not r:
            return None
        if r.isdigit() and 1 <= int(r) <= len(libelles):
            return int(r) - 1
        dire("Tape un numéro de 1 à %d." % len(libelles))


def attendre_entree(texte):
    if not VERIFIER:
        try:
            input(texte + " Appuie sur Entrée quand c'est fait. ")
        except EOFError:
            pass


def lancer(cmd, montrer=True, **kw):
    """Lance une commande en direct (sa sortie s'affiche) ; rend son code de sortie."""
    if montrer:
        dire("Je lance : " + " ".join('"%s"' % c if " " in c else c for c in cmd))
    try:
        return subprocess.call(cmd, **kw)
    except OSError as e:
        dire("Impossible de lancer %s : %s" % (cmd[0], e))
        return 127


def sortie(cmd, delai=60):
    """Sortie texte d'une commande, ou "" si elle echoue."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=delai, errors="replace",
                           creationflags=0x08000000 if WINDOWS else 0)  # CREATE_NO_WINDOW
        return r.stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def powershell(script):
    return sortie(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])


def ecrire_partage(chemin):
    os.makedirs(PONT, exist_ok=True)
    if not WINDOWS:
        os.chmod(PONT, 0o700)
    with open(PARTAGE_TXT, "w", encoding="utf-8") as f:
        f.write(chemin + "\n")


# --- 1. le Pi -------------------------------------------------------------------------------

def trouver_pi():
    etape(1, "trouver le Pi nearfield sur le réseau")
    dire("Je cherche pendant trois secondes.")
    vus = decouverte.chercher(duree=3)
    while True:
        if len(vus) == 1:
            p = vus[0]
            dire("J'ai trouvé un Pi nearfield : %s, adresse %s." % (p["nom"], p["ip"] or p["hote"]))
            if VERIFIER or oui("C'est bien le tien ?"):
                return p
        elif len(vus) > 1:
            i = choisir("J'ai trouvé plusieurs Pi nearfield :",
                        ["%s, adresse %s" % (p["nom"], p["ip"] or p["hote"]) for p in vus])
            if i is not None:
                return vus[i]
        else:
            dire("Je ne vois aucun Pi nearfield sur ce réseau. Vérifie que cet ordinateur est sur le même "
                 "réseau que le Pi (pas le réseau invité de la box), et que le Pi est allumé.")
        if VERIFIER:
            return None
        nom = demander("Tape le nom du Pi (par exemple deepspace9), ou Entrée pour chercher encore :")
        if nom:
            p = decouverte.essayer_nom(nom)
            if not p:
                dire("Le nom %s ne répond pas sur ce réseau." % nom)
                vus = []
                continue
            if p["annonce"] == "nom-sans-pont":
                dire("%s répond, mais son pont nearfield (port %d) ne répond pas : le Pi est peut-être en "
                     "train de démarrer. Je continue quand même." % (p["nom"], decouverte.PORT_V2))
            return p
        vus = decouverte.chercher(duree=4)
        if not vus and not oui("Toujours rien. Chercher encore ?"):
            return None


# --- 2. le partage du NAS ----------------------------------------------------------------

def _hotes(pi):
    """Noms sous lesquels le NAS peut apparaitre dans un montage existant."""
    h = {pi["hote"].lower(), pi["hote"].lower().replace(".local", "")}
    if pi.get("ip"):
        h.add(pi["ip"])
    return h


def monter_partage(pi):
    etape(2, "le partage du NAS, reconnecté tout seul à chaque ouverture de session")
    if WINDOWS:
        return _partage_windows(pi)
    if MAC:
        return _partage_mac(pi)
    return _partage_linux(pi)


def _verifier_dossier(chemin):
    if os.path.isdir(chemin):
        dire("Le dossier du pont est bien là : %s." % chemin)
    else:
        dire("Le partage est monté, mais le dossier du pont n'existe pas encore (%s). Le Pi le crée tout seul "
             "dès que son service compagnon tourne ; on peut continuer." % chemin)
    if not VERIFIER:
        ecrire_partage(chemin)
    return chemin


def _partage_windows(pi):
    racine = "\\\\%s\\%s" % (pi["hote"], pi["partage"])
    dossier = racine + "\\" + pi["dossier"].replace("/", "\\")
    if not os.path.isdir(racine):
        dire("Le partage %s ne s'ouvre pas encore : Windows n'a pas le mot de passe du NAS." % racine)
        if not oui("On l'enregistre maintenant ? (le mot de passe se tape dans cette fenêtre, il n'est pas affiché)"):
            dire("Sans le partage, l'appairage ne peut pas se faire. Relance l'assistant quand tu veux.")
            return None
        utilisateur = demander("Nom d'utilisateur Samba du NAS (le compte du Pi) :")
        if not utilisateur:
            return None
        # cmdkey demande le mot de passe lui-meme (masque) et le garde dans le Gestionnaire
        # d'identification : Windows le ressert a chaque connexion, service compris.
        lancer(["cmdkey", "/add:" + pi["hote"], "/user:" + utilisateur, "/pass"])
        if not os.path.isdir(racine):
            dire("Toujours refusé. Vérifie le nom et le mot de passe (sur le Pi : sudo smbpasswd -a <compte>), "
                 "puis relance l'assistant.")
            return None
    dire("Le partage %s s'ouvre, avec le mot de passe enregistré dans Windows." % racine)
    lecteur, pris = None, set()
    for ligne in sortie(["net", "use"]).splitlines():
        m = re.search(r"\b([A-Z]:)\s+(\\\\\S+)", ligne)
        if not m:
            continue
        pris.add(m.group(1))  # meme deconnecte, un lecteur memorise garde sa lettre
        if m.group(2).lower().rstrip("\\") in {"\\\\%s\\%s" % (h, pi["partage"].lower()) for h in _hotes(pi)}:
            lecteur = m.group(1)
    if lecteur:
        dire("Il est déjà monté sur le lecteur %s, reconnecté à chaque ouverture de session." % lecteur)
    else:
        libres = [c + ":" for c in "SNPQRTUVWXYZ" if c + ":" not in pris and not os.path.exists(c + ":\\")]
        if libres and oui("Je le monte sur le lecteur %s, pour l'avoir dans l'Explorateur et le retrouver à chaque "
                          "ouverture de session ?" % libres[0]):
            if lancer(["net", "use", libres[0], racine, "/persistent:yes"]) == 0:
                dire("Lecteur %s monté." % libres[0])
    return _verifier_dossier(dossier)


def _point_mac(pi):
    for ligne in sortie(["mount"]).splitlines():
        m = re.match(r"//(?:[^@]+@)?([^/]+)/(\S+) on (.+?) \(smbfs", ligne)
        if m and m.group(1).lower() in _hotes(pi) and m.group(2).lower() == pi["partage"].lower():
            return m.group(3)
    return None


def _partage_mac(pi):
    point = _point_mac(pi)
    if not point:
        url = "smb://%s/%s" % (pi["hote"], pi["partage"])
        dire("Le partage %s n'est pas monté." % url)
        if not oui("Je le monte ? macOS demande le nom et le mot de passe du NAS : coche « Mémoriser ce mot de "
                   "passe dans mon trousseau »."):
            return None
        lancer(["osascript", "-e", 'mount volume "%s"' % url])
        point = _point_mac(pi)
        if not point:
            dire("Le partage ne s'est pas monté. Vérifie le nom et le mot de passe, puis relance l'assistant.")
            return None
    dire("Le partage est monté sur %s." % point)
    elements = sortie(["osascript", "-e", 'tell application "System Events" to get the path of every login item'])
    if point in elements:
        dire("Il est déjà dans les éléments d'ouverture : remonté à chaque ouverture de session.")
    elif oui("Je l'ajoute aux éléments d'ouverture de session, pour qu'il se remonte tout seul ?"):
        lancer(["osascript", "-e", 'tell application "System Events" to make login item at end with properties '
                '{path:"%s", hidden:true}' % point])
    return _verifier_dossier(os.path.join(point, *pi["dossier"].split("/")))


def _partage_linux(pi):
    point = None
    try:
        with open("/proc/mounts") as f:
            for ligne in f:
                src, mp, typ = ligne.split()[:3]
                m = re.match(r"//([^/]+)/(\S+)", src)
                if typ in ("cifs", "smb3") and m and m.group(1).lower() in _hotes(pi) \
                        and m.group(2).lower() == pi["partage"].lower():
                    point = mp.replace("\\040", " ")
    except OSError:
        pass
    if point:
        dire("Le partage est monté sur %s." % point)
        return _verifier_dossier(os.path.join(point, *pi["dossier"].split("/")))
    point = "/mnt/" + pi["partage"]
    if not (os.path.exists("/sbin/mount.cifs") or os.path.exists("/usr/sbin/mount.cifs")):
        dire("Il manque le paquet cifs-utils (montage des partages Windows et Samba).")
        if shutil.which("apt-get") and oui("Je l'installe ? (sudo demande ton mot de passe)"):
            lancer(["sudo", "apt-get", "install", "-y", "cifs-utils"])
        else:
            return None
    dire("Le partage n'est pas monté. Je propose de l'ajouter à /etc/fstab, monté à la demande sur %s : il "
         "revient tout seul à chaque démarrage, même si le NAS s'allume après." % point)
    if not oui("On y va ? (sudo demande ton mot de passe)"):
        return None
    utilisateur = demander("Nom d'utilisateur Samba du NAS (le compte du Pi) :")
    if not utilisateur:
        return None
    mdp = getpass.getpass("Mot de passe Samba (non affiché) : ")
    cred_dir = os.path.join(MAISON, ".config", "nearfield")
    os.makedirs(cred_dir, mode=0o700, exist_ok=True)
    cred = os.path.join(cred_dir, "nas-%s.cred" % pi["nom"])
    fd = os.open(cred, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("username=%s\npassword=%s\n" % (utilisateur, mdp))
    # SMB3 chiffre exige par le NAS (nas/smb.conf) : vers=3.1.1 et seal.
    ligne = ("//%s/%s %s cifs credentials=%s,uid=%d,gid=%d,vers=3.1.1,seal,_netdev,nofail,"
             "x-systemd.automount,x-systemd.mount-timeout=20 0 0\n"
             % (pi["hote"], pi["partage"], point, cred, os.getuid(), os.getgid()))
    try:
        deja = any(l.split()[1:2] == [point] for l in open("/etc/fstab") if l.strip() and not l.startswith("#"))
    except OSError:
        deja = False
    if deja:
        dire("/etc/fstab a déjà une ligne pour %s : je la laisse telle quelle." % point)
    else:
        dire("Ligne ajoutée à /etc/fstab : " + ligne.strip())
        subprocess.run(["sudo", "tee", "-a", "/etc/fstab"], input=ligne, text=True, stdout=subprocess.DEVNULL)
    lancer(["sudo", "mkdir", "-p", point])
    lancer(["sudo", "systemctl", "daemon-reload"])
    lancer(["sudo", "mount", point])
    return _verifier_dossier(os.path.join(point, *pi["dossier"].split("/")))


# --- 3. les outils ---------------------------------------------------------------------------

def outils():
    etape(3, "les outils qu'il faut pour construire le pont")
    ok = True
    if WINDOWS:
        vswhere = os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                               "Microsoft Visual Studio", "Installer", "vswhere.exe")
        msvc = os.path.exists(vswhere) and sortie([vswhere, "-products", "*", "-requires",
                                                   "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                                                   "-property", "installationPath"]).strip()
        if msvc:
            dire("Outils C++ de Visual Studio : présents.")
        else:
            ok = False
            dire("Il manque les outils C++ de Visual Studio (le compilateur dont Rust a besoin sous Windows ; "
                 "environ 5 Go).")
            if shutil.which("winget") and oui("Je les installe avec winget ? Windows demandera l'autorisation."):
                ok = lancer(["winget", "install", "-e", "--id", "Microsoft.VisualStudio.2022.BuildTools",
                             "--override", "--passive --wait --add Microsoft.VisualStudio.Workload.VCTools "
                             "--includeRecommended"]) == 0
    elif MAC:
        if sortie(["xcode-select", "-p"]).strip():
            dire("Outils de développement d'Apple : présents.")
        else:
            ok = False
            dire("Il manque les outils de développement d'Apple (compilateur, git).")
            if oui("Je lance leur installation ? Une fenêtre de macOS s'ouvre : choisis Installer."):
                lancer(["xcode-select", "--install"])
                attendre_entree("Attends la fin de l'installation.")
                ok = bool(sortie(["xcode-select", "-p"]).strip())
    else:
        manque = [p for p, b in (("build-essential", "cc"), ("git", "git"), ("curl", "curl"), ("cmake", "cmake"))
                  if not shutil.which(b)]
        if subprocess.call([sys.executable, "-c", "import ensurepip"], stderr=subprocess.DEVNULL) != 0:
            manque.append("python3-venv")
        if not manque:
            dire("Compilateur, git, curl et cmake : présents.")
        else:
            ok = False
            dire("Il manque : %s." % ", ".join(manque))
            if shutil.which("apt-get") and oui("Je les installe ? (sudo demande ton mot de passe)"):
                ok = lancer(["sudo", "apt-get", "install", "-y"] + manque) == 0
    if os.path.exists(CARGO):
        dire("Rust : présent.")
    else:
        dire("Il manque Rust : il compile le module du protocole v2 (nearfield_pont).")
        if WINDOWS:
            if shutil.which("winget") and oui("Je l'installe avec winget ?"):
                lancer(["winget", "install", "-e", "--id", "Rustlang.Rustup"])
        elif oui("Je l'installe avec rustup (site officiel sh.rustup.rs) ?"):
            lancer(["sh", "-c", "curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y"])
        if not os.path.exists(CARGO):
            ok = False
            dire("Rust n'est toujours pas là.")
    if not ok:
        dire("Tant que ces outils manquent, l'installation du pont échouera.")
    return ok


# --- 4. le pont compagnon --------------------------------------------------------------------

def pont_installe():
    return os.path.isfile(os.path.join(PONT, "nearfield_bridge.py")) and (not WINDOWS or os.path.isfile(PY_PONT))


def installer_pont(outils_ok):
    etape(4, "le pont compagnon")
    if pont_installe():
        dire("Le pont compagnon est déjà installé dans %s." % PONT)
        etat = sortie([PY_PONT, os.path.join(PONT, "nearfield_bridge.py"), "service-etat"]).strip()
        if etat:
            dire("Son service est %s." % etat)
        if not oui("Le réinstaller avec la version de ce dépôt ?", defaut=False):
            return True
    else:
        dire("Le pont compagnon n'est pas encore installé.")
        if not oui("Je l'installe maintenant ?%s" % ("" if outils_ok else " (il manque des outils : ça risque d'échouer)")):
            return False
    if WINDOWS:
        code = lancer(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                       os.path.join(ICI, "installer.ps1")])
    else:
        dire("Sur %s, le pont construit aussi les décodeurs radio : compte une demi-heure ou plus la première "
             "fois." % SYSTEME)
        code = lancer(["bash", os.path.join(ICI, "installer.sh")])
    if code != 0:
        dire("L'installation du pont a échoué (code %d) : le message juste au-dessus dit pourquoi." % code)
        return False
    return True


# --- 5. les decodeurs ------------------------------------------------------------------------

def decodeurs(pont_ok):
    etape(5, "les décodeurs radio et les voix")
    if not WINDOWS:
        dire("Sur %s, ils sont construits avec le pont, à l'étape précédente." % SYSTEME)
        return
    if not pont_ok:
        dire("Ils attendront que le pont soit installé.")
        return
    wsl = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "wsl.exe")
    present = os.path.isfile(wsl) and subprocess.call(
        [wsl, "-d", "nearfield", "--", "test", "-x", "/home/nearfield/.nearfield-bridge/venv/bin/python"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
    if present:
        dire("Le moteur Linux des décodeurs est installé (distribution WSL « nearfield »).")
        if not oui("Le mettre à jour avec ce dépôt ?", defaut=False):
            return
    else:
        dire("Les décodeurs radio (LoRa, Meteor, dsd-fme, dsd-neo, whisper) et les voix Piper sont écrits pour "
             "Linux : sous Windows, ils tournent dans un Linux à part, la distribution WSL « nearfield ». "
             "Environ 2 Go à télécharger et 30 à 60 minutes de compilation la première fois.")
        if not os.path.isfile(wsl):
            dire("WSL n'est pas sur ce PC : dans une console administrateur, wsl --install --no-distribution, puis "
                 "redémarrer et relancer l'assistant.")
            return
        if not oui("Je l'installe maintenant ?"):
            return
    lancer(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(ICI, "moteur_wsl.ps1")])


# --- 6. la puce et la cle humaine ------------------------------------------------------------

PIN_HELLO = (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Authentication\Credential Providers"
             r"\{D6886603-9D2F-4EB2-B667-1971041FA96B}")  # fournisseur d'identification « PIN » de Windows Hello


def hello_pret():
    """Windows Hello configure pour ce compte. NgcSet de dsregcmd ne vaut YES que sur un PC joint a un domaine ou a
    Entra ID : sur un PC personnel (compte Microsoft ou local), c'est le PIN enregistre pour ce compte qui le dit."""
    if not WINDOWS:
        return False
    try:
        import winreg
        sid = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True,
                             timeout=10).stdout.strip().split(",")[-1].strip('"')
        if sid.startswith("S-1-"):
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, PIN_HELLO + "\\" + sid))
            return True
    except (OSError, subprocess.SubprocessError, IndexError):
        pass
    return re.search(r"NgcSet\s*:\s*YES", sortie(["dsregcmd", "/status"])) is not None


def puce():
    etape(6, "la puce de sécurité et la clé humaine")
    if WINDOWS:
        pfcng = os.path.join(PONT, "bin", "pf-cng.exe")
        if os.path.isfile(pfcng):
            tpm = subprocess.call([pfcng, "disponible"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
            dire("TPM : %s." % ("prêt, la clé d'identité de ce PC y sera créée à l'appairage" if tpm else
                                "absent, la clé d'identité restera logicielle"))
        lecteurs = [l.strip() for l in powershell(
            "Get-PnpDevice -Class Biometric -PresentOnly -ErrorAction SilentlyContinue | "
            "ForEach-Object FriendlyName").splitlines() if l.strip()]
        dire("Lecteur d'empreinte : %s." % (", ".join(lecteurs) if lecteurs else "aucun branché"))
        if hello_pret():
            dire("Windows Hello : prêt. La clé humaine pourra être créée après l'appairage.")
            return True
        dire("Windows Hello n'est pas encore configuré : sans lui, pas de clé humaine (elle signe tes validations). "
             "Dans Paramètres, Comptes, Options de connexion : d'abord un mot de passe pour le compte s'il n'en a "
             "pas, puis un code PIN, puis l'empreinte digitale si le lecteur est branché. Ensuite, à chaque "
             "validation, il suffit de poser le doigt.")
        if oui("J'ouvre les Options de connexion ?", defaut=False):
            os.startfile("ms-settings:signinoptions")  # noqa (Windows seulement)
            attendre_entree("Configure le PIN puis l'empreinte.")
        return hello_pret()
    if MAC:
        enclave = os.path.join(PONT, "bin", "pf-enclave")
        if os.path.isfile(enclave):
            ok = subprocess.call([enclave, "disponible"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
            dire("Secure Enclave : %s." % ("prête" if ok else "absente, la clé d'identité restera logicielle"))
        dire("La clé humaine demandera Touch ID, ou le mot de passe de la session, à chaque validation.")
        return True
    dire("TPM : %s." % ("présent" if os.path.exists("/dev/tpmrm0") else "absent"))
    dire("Sous Linux, la clé humaine n'est pas encore prise en charge : les validations se font depuis le Mac ou le PC.")
    return False


# --- 7. l'application Prismaforge ------------------------------------------------------------

def coquille():
    etape(7, "l'application Prismaforge")
    dossier = os.path.join(PRISMAFORGE, "coquille")
    if not os.path.isdir(dossier):
        dire("Le dépôt Prismaforge n'est pas à côté de celui-ci (%s) : étape sautée." % PRISMAFORGE)
        return False
    if not WINDOWS:
        dire("Sur %s, l'application se lance depuis son dépôt : voir %s." % (SYSTEME, os.path.join(dossier, "LISEZMOI.md")))
        return False
    exe = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Prismaforge", "Prismaforge.exe")
    tache = subprocess.call(["schtasks", "/query", "/tn", "Prismaforge"], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL) == 0
    if os.path.isfile(exe) and tache:
        dire("Prismaforge est déjà installée.")
        if not oui("La recompiler et la réinstaller avec ce dépôt ?", defaut=False):
            return True
    elif not oui("Je l'installe ? La première compilation prend plusieurs minutes."):
        return False
    return lancer(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                   os.path.join(dossier, "installer-windows.ps1")]) == 0


# --- 8. l'appairage -------------------------------------------------------------------------

def appairage(pi, cle_humaine, avec_coquille):
    etape(8, "l'appairage avec le Pi")
    if not pont_installe():
        dire("Le pont n'est pas installé : pas d'appairage possible pour l'instant.")
        return
    script = os.path.join(PONT, "nearfield_bridge.py")
    ponts = sortie([PY_PONT, script, "ponts"])
    if pi and pi["nom"].lower() in ponts.lower():
        dire("Ce pont est déjà appairé avec %s." % pi["nom"])
        refaire = oui("Refaire l'appairage quand même ?", defaut=False)
    else:
        dire("Ce pont n'est pas encore appairé avec %s." % (pi["nom"] if pi else "le Pi"))
        refaire = oui("On appaire maintenant ? Il faut être devant la console du Pi.")
    if refaire:
        dire("Sur la console du Pi, dis « appairage ». Ce pont attend le Pi trois minutes, puis affiche un code de "
             "six chiffres : tape-le sur le clavier du Pi, puis Entrée (trois notes montantes : c'est juste).")
        attendre_entree("Mets d'abord le Pi en mode appairage.")
        lancer([PY_PONT, script, "appairage"], montrer=False)
    if os.path.lexists(os.path.join(PONT, "v2", "humain.puce")):
        dire("La clé humaine existe déjà.")
    elif cle_humaine:
        if oui("Je crée la clé humaine ? %s la confirme." % ("Windows Hello" if WINDOWS else "Touch ID")):
            lancer([PY_PONT, script, "humain"], montrer=False)
    else:
        dire("La clé humaine attendra Windows Hello : relance l'assistant ensuite, ou le raccourci "
             "« Nearfield Bridge », choix 3.")
    if avec_coquille:
        dire("Dernière pièce : ouvre « Application Prismaforge », puis « Commencer l'appairage », avec le Pi de "
             "nouveau en mode appairage. Elle a sa propre identité et sa propre clé humaine.")


def main():
    dire("Assistant d'installation d'une machine compagne nearfield, sur %s." % SYSTEME)
    if VERIFIER:
        dire("Mode vérification : je regarde tout, je ne change rien.")
    elif WINDOWS and os.environ.get("CLAUDECODE"):
        dire("Lance l'assistant dans ta propre console (double-clic sur installer-compagne.cmd) : depuis "
             "l'application Claude, AppData est isolé et les clés créées seraient invisibles pour Windows.")
        return 2
    else:
        dire("Je rassemble les pièces une à une ; je dis ce que je trouve et je demande avant d'agir. "
             "Ctrl+C arrête tout ; on peut relancer l'assistant autant de fois qu'on veut.")
    pi = trouver_pi()
    partage = monter_partage(pi) if pi else None
    if pi and not partage and not VERIFIER:
        dire("Sans le partage du NAS, je continue pour installer, mais l'appairage attendra.")
    outils_ok = outils()
    installe = installer_pont(outils_ok)
    decodeurs(installe)
    cle_humaine = puce()
    avec_coquille = coquille()
    if installe and pi and partage:
        appairage(pi, cle_humaine, avec_coquille)
    dire()
    dire("Fin de l'assistant." + ("" if VERIFIER else " Relance-le quand tu veux pour vérifier ou compléter."))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        dire()
        dire("Arrêté. Rien de ce qui était déjà fait n'est défait.")
        sys.exit(130)
