"""Voix neurales locales de la machine compagne (2026-12-01) : Qwen3-TTS par mlx-audio, sur puce Apple.

Les voix sont des personnages forges une fois par le modele VoiceDesign 1.7B a partir d'une description (VOIX),
gardes en court extrait de reference, puis repris a chaque phrase par le modele Base 0.6B (clonage, environ deux fois
plus vite que le temps reel sur un M4). Elles s'annoncent au Pi comme les voix du Mac ("Neurale Camille"...) : le Pi
les demande par "dire", comme une voix de say, et recoit le son phrase par phrase (decouper()) : il commence a parler
des que la premiere phrase est prete, la suite se calcule pendant ce temps.

Trois usages du meme fichier :
  - le pont (Python du systeme, bibliotheque standard seulement) : etat(), noms(), Client ;
  - le service (`--servir`, lance par le Client avec le Python de l'environnement dedie) : garde le modele charge,
    ecoute une prise Unix dans le dossier du pont, s'arrete seul apres INACTIF_S sans phrase ;
  - l'installation (`--installer`, bridge/installer.sh) : environnement, modeles, voix forgees, mesure.
Un logiciel de la machine (Prismaforge) peut aussi s'en servir : il importe ce fichier depuis ~/.nearfield-bridge.
Rien ne sort de la machine : hors ligne, une prise locale, des demandes fermees (texte, identifiant du catalogue).
"""
import json
import os
import re
import socket
import subprocess
import sys
import time
import uuid

MODELE_BASE = "mlx-community/Qwen3-TTS-12Hz-0.6B-Base-8bit"
MODELE_FORGE = "mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-8bit"
PAQUET = "mlx-audio[tts]==0.6.9"
TAUX = 24000
TAUX_PERMIS = (16000, 22050, 24000)
INACTIF_S = 1800            # modele garde 30 min sans phrase (le recharger coute une dizaine de secondes)
MAX_TEXTE = 600
MORCEAU_MIN, MORCEAU_MAX = 40, 260
PREFIXE = "Neurale "        # nom annonce au Pi : "Neurale Camille"
REFERENCE = ("Bon, je regarde ce fichier. La fonction de validation est un peu fragile, je vais la reprendre "
             "proprement.")
RTF_MAX = 0.9               # plus lent que 0,9 fois la duree dite : la machine ne propose pas ces voix

# Catalogue ferme : identifiant -> (nom dit, description qui forge la voix). Generique : n'importe quel logiciel du
# parc choisit parmi elles (Prismaforge y prend les voix de ses machines et de son chef).
VOIX = {
    "camille": ("Camille", "Voix de jeune femme vive et concentrée, d'une développeuse qui pense à voix haute en "
                "codant, français de France, débit un peu rapide."),
    "thomas": ("Thomas", "Voix d'homme d'une trentaine d'années, calme et précise, d'un développeur qui réfléchit à "
               "voix haute, français de France, débit normal."),
    "helene": ("Hélène", "Voix de femme d'une quarantaine d'années, chaleureuse et un peu malicieuse, qui commente son "
               "travail à voix haute, français de France."),
    "bernard": ("Bernard", "Voix d'homme grave et un peu bourrue, d'un vieux développeur qui marmonne ce qu'il fait, "
                "français de France, débit posé."),
    "victor": ("Victor", "Voix d'homme mûr, posée et assurée, chaleureuse, d'un chef d'équipe bienveillant qui relit "
               "le travail de son équipe, français de France, débit calme."),
    "louise": ("Louise", "Voix de femme claire et nette de présentatrice de radio, posée et agréable, français de "
               "France, débit normal."),
}


def dossier():
    return os.path.expanduser("~/.nearfield-bridge/voix-neurale")


def _python(d=None):
    return os.path.join(d or dossier(), "env", "bin", "python")


def _modele_present(d, nom):
    snap = os.path.join(d, "hf", "hub", "models--" + nom.replace("/", "--"), "snapshots")
    try:
        return any(os.path.exists(os.path.join(snap, s, "config.json")) for s in os.listdir(snap))
    except OSError:
        return False


def puce_apple():
    return sys.platform == "darwin" and os.uname().machine == "arm64"


def etat(d=None):
    """{moteur, pret, rtf, raison} : environnement, modeles et vitesse mesuree suffisante."""
    d = d or dossier()
    e = {"moteur": "qwen3-tts-mlx", "pret": False, "rtf": None}
    if not puce_apple():
        e["raison"] = "moteur prévu pour une puce Apple"
        return e
    if not os.path.exists(_python(d)):
        e["raison"] = "pas installée"
        return e
    if not (_modele_present(d, MODELE_BASE) and _modele_present(d, MODELE_FORGE)):
        e["raison"] = "modèles absents"
        return e
    try:
        with open(os.path.join(d, "mesure.json"), encoding="utf-8") as f:
            e["rtf"] = json.load(f).get("rtf")
    except (OSError, ValueError):
        e["raison"] = "vitesse pas encore mesurée"
        return e
    if not isinstance(e["rtf"], (int, float)) or e["rtf"] > RTF_MAX:
        e["raison"] = "trop lente sur cette machine"
        return e
    e["pret"] = True
    return e


def noms(d=None):
    """Noms annonces au Pi avec les voix du Mac ("Neurale Camille"...), si le moteur est pret."""
    return [PREFIXE + nom for nom, _ in VOIX.values()] if etat(d)["pret"] else []


def identifiant(nom_annonce):
    """"Neurale Camille" -> "camille", ou None."""
    if not (nom_annonce or "").startswith(PREFIXE):
        return None
    nom = nom_annonce[len(PREFIXE):]
    return next((i for i, (n, _) in VOIX.items() if n == nom), None)


def decouper(texte, mini=MORCEAU_MIN, maxi=MORCEAU_MAX):
    """Morceaux a dire l'un apres l'autre : aux fins de phrase, de mini a maxi caracteres (une phrase trop longue
    se coupe a la ponctuation, puis aux espaces). Le premier est court quand il le peut : c'est lui qu'on attend."""
    t = " ".join((texte or "").split())
    if not t:
        return []
    phrases = re.findall(r".+?(?:[.!?…]+(?=\s|$)|$)", t)
    morceaux = []
    for p in (x.strip() for x in phrases):
        while len(p) > maxi:
            coupe = max(p.rfind(c, 0, maxi) for c in (", ", "; ", " : ", " — "))
            coupe = coupe + 1 if coupe > mini else p.rfind(" ", 0, maxi)
            if coupe <= 0:
                coupe = maxi
            morceaux.append(p[:coupe].strip())
            p = p[coupe:].strip()
        if p:
            if morceaux and len(morceaux) > 1 and len(morceaux[-1]) < mini and len(morceaux[-1]) + len(p) < maxi:
                morceaux[-1] += " " + p
            else:
                morceaux.append(p)
    if len(morceaux) > 1 and len(morceaux[-1]) < mini // 2 and len(morceaux[-2]) + len(morceaux[-1]) < maxi:
        dernier = morceaux.pop()
        morceaux[-1] += " " + dernier
    return morceaux


def installer(dire=print, d=None):
    """Environnement dedie (uv, Python 3.12), mlx-audio, modeles, voix forgees, mesure. Rend etat()."""
    import shutil
    d = d or dossier()
    if not puce_apple():
        return etat(d)
    os.makedirs(d, mode=0o700, exist_ok=True)
    uv = shutil.which("uv") or os.path.expanduser("~/.local/bin/uv")
    env = dict(os.environ, HF_HOME=os.path.join(d, "hf"))
    if not os.path.exists(_python(d)):
        dire("environnement Python 3.12 de la voix neurale")
        subprocess.run([uv, "venv", "-q", "--python", "3.12", os.path.join(d, "env")], check=True)
    if subprocess.run([_python(d), "-c", "import mlx_audio, soundfile"], capture_output=True).returncode:
        dire("bibliotheque mlx-audio")
        subprocess.run([uv, "pip", "install", "-q", "--python", _python(d), PAQUET, "soundfile"], check=True)
    if not (_modele_present(d, MODELE_BASE) and _modele_present(d, MODELE_FORGE)):
        dire("modeles Qwen3-TTS (environ 3 Go)")
        code = "from huggingface_hub import snapshot_download as s\nfor m in %r: s(m)\n" % ([MODELE_BASE, MODELE_FORGE],)
        subprocess.run([_python(d), "-c", code], check=True, env=env)
    dire("voix forgees et mesure de la vitesse")
    subprocess.run([_python(d), os.path.abspath(__file__), "--mesurer"], check=True,
                   env=dict(env, HF_HUB_OFFLINE="1", TRANSFORMERS_VERBOSITY="error"))
    return etat(d)


# --- client (Python du systeme) ---------------------------------------------------------------------------------

class Indisponible(Exception):
    pass


def service_vivant(d=None):
    """Vrai si un service tient son verrou de vie (il peut etre occupe a calculer et ne pas repondre)."""
    import fcntl
    try:
        with open(os.path.join(d or dossier(), "service.vivant"), "a") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.flock(f, fcntl.LOCK_UN)
            return False
    except OSError:
        return False


class Client:
    def __init__(self, d=None):
        self.d = d or dossier()
        self.prise = os.path.join(self.d, "service.sock")

    def _demander(self, demande, delai):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(delai)
        try:
            s.connect(self.prise)
            s.sendall((json.dumps(demande, ensure_ascii=False) + "\n").encode())
            tampon = b""
            while not tampon.endswith(b"\n"):
                bloc = s.recv(65536)
                if not bloc:
                    break
                tampon += bloc
        finally:
            s.close()
        r = json.loads(tampon.decode() or "{}")
        if r.get("erreur") or not r.get("wav"):
            raise Indisponible(r.get("erreur") or "réponse vide")
        return r

    def _lancer_service(self):
        """Un seul service a la fois (verrou) : le pont et un logiciel de la machine peuvent le demander ensemble."""
        import fcntl
        if not etat(self.d)["pret"]:
            raise Indisponible("voix neurale pas prête")
        with open(os.path.join(self.d, "service.verrou"), "w") as verrou:
            fcntl.flock(verrou, fcntl.LOCK_EX)
            if service_vivant(self.d):
                # Un service tourne deja : occupe a calculer une phrase, il ne repond pas au ping. En lancer un
                # autre lui prenait sa prise (dix services charges en meme temps le 01/12) : on attend sa prise.
                fin = time.time() + 120
                while time.time() < fin and service_vivant(self.d):
                    if os.path.exists(self.prise):
                        return
                    time.sleep(0.5)
                if service_vivant(self.d):
                    raise Indisponible("le service de voix ne répond pas")
            env = dict(os.environ, HF_HOME=os.path.join(self.d, "hf"), HF_HUB_OFFLINE="1",
                       TRANSFORMERS_VERBOSITY="error")
            with open(os.path.join(self.d, "service.log"), "ab") as journal:
                subprocess.Popen([_python(self.d), os.path.abspath(__file__), "--servir"], stdin=subprocess.DEVNULL,
                                 stdout=journal, stderr=journal, env=env, start_new_session=True)
            fin = time.time() + 90
            while time.time() < fin:
                if os.path.exists(self.prise):
                    try:
                        self._demander({"ping": True}, 5)
                        return
                    except (OSError, ValueError, Indisponible):
                        pass
                time.sleep(0.5)
        raise Indisponible("le service de voix ne démarre pas")

    def dire(self, texte, voix, taux=TAUX, delai=120):
        """Chemin d'un WAV (16 bits, mono, taux Hz) de ce texte, a effacer apres lecture ; ou Indisponible."""
        if voix not in VOIX:
            raise Indisponible("voix inconnue : %s" % voix)
        demande = {"texte": texte[:MAX_TEXTE], "voix": voix, "taux": taux}
        for essai in (0, 1):
            try:
                return self._demander(demande, delai)["wav"]
            except (OSError, ValueError):
                if essai:
                    raise Indisponible("service de voix injoignable")
                self._lancer_service()

    def morceaux(self, texte, voix, taux=TAUX):
        """WAV successifs du texte decoupe (decouper()) : le premier arrive vite, la suite pendant qu'on l'ecoute."""
        for m in decouper(texte):
            yield self.dire(m, voix, taux)


# --- service (Python de l'environnement dedie) ---------------------------------------------------------------

class Service:
    def __init__(self, d):
        self.d = d
        self.base = None
        self.dernier = time.time()
        os.makedirs(os.path.join(d, "voix"), mode=0o700, exist_ok=True)
        os.makedirs(os.path.join(d, "sorties"), mode=0o700, exist_ok=True)

    @staticmethod
    def _audio(morceaux):
        import numpy as np
        return np.concatenate([np.array(r.audio, dtype=np.float32) for r in morceaux])

    @staticmethod
    def _ecrire(chemin, a, taux=TAUX):
        import numpy as np
        import soundfile as sf
        if taux != TAUX:
            n = int(round(len(a) * taux / TAUX))
            a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(np.float32)
        sf.write(chemin, a, taux, subtype="PCM_16")

    def forger(self, voix):
        ref = os.path.join(self.d, "voix", voix + ".wav")
        if os.path.exists(ref):
            return ref
        import mlx.core as mx
        from mlx_audio.tts.utils import load_model
        m = load_model(MODELE_FORGE)
        self._ecrire(ref + ".tmp.wav", self._audio(m.generate_voice_design(text=REFERENCE, language="French",
                                                                         instruct=VOIX[voix][1])))
        os.replace(ref + ".tmp.wav", ref)
        del m
        mx.clear_cache()
        return ref

    def dire(self, texte, voix, taux=TAUX):
        ref = self.forger(voix)
        if self.base is None:
            from mlx_audio.tts.utils import load_model
            self.base = load_model(MODELE_BASE)
        sortie = os.path.join(self.d, "sorties", uuid.uuid4().hex + ".wav")
        t = time.time()
        a = self._audio(self.base.generate(text=texte, ref_audio=ref, ref_text=REFERENCE, lang_code="fr"))
        self._ecrire(sortie, a, taux)
        return {"wav": sortie, "secondes": round(len(a) / TAUX, 2), "calcul": round(time.time() - t, 2)}

    def traiter(self, d):
        if d.get("ping"):
            return {"wav": "-"}
        texte, voix, taux = d.get("texte"), d.get("voix"), d.get("taux", TAUX)
        if not (isinstance(texte, str) and 0 < len(texte) <= MAX_TEXTE and voix in VOIX and taux in TAUX_PERMIS):
            return {"erreur": "demande refusée"}
        return self.dire(texte, voix, taux)

    def servir(self):
        import fcntl
        verrou = open(os.path.join(self.d, "service.vivant"), "w")
        try:
            fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)     # tenu tant que ce service vit
        except OSError:
            return                                                  # un autre service tourne deja
        prise = os.path.join(self.d, "service.sock")
        try:
            os.remove(prise)
        except OSError:
            pass
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        ancien = os.umask(0o077)
        s.bind(prise)
        os.umask(ancien)
        s.listen(8)
        s.settimeout(30)
        try:
            while time.time() - self.dernier < INACTIF_S:
                self._nettoyer()
                try:
                    c, _ = s.accept()
                except socket.timeout:
                    continue
                with c:
                    c.settimeout(30)
                    tampon = b""
                    while not tampon.endswith(b"\n") and len(tampon) < 16384:
                        bloc = c.recv(4096)
                        if not bloc:
                            break
                        tampon += bloc
                    try:
                        r = self.traiter(json.loads(tampon.decode()))
                    except Exception as exc:  # noqa: BLE001 (une phrase ratee ne tue pas le service)
                        r = {"erreur": "%s" % exc}
                    try:
                        c.sendall((json.dumps(r, ensure_ascii=False) + "\n").encode())
                    except OSError:
                        pass
                self.dernier = time.time()
        finally:
            s.close()
            try:
                os.remove(prise)
            except OSError:
                pass

    def _nettoyer(self):
        """Les WAV rendus que personne n'a effaces (lecteur interrompu) : plus de 10 minutes."""
        rep = os.path.join(self.d, "sorties")
        for n in os.listdir(rep):
            try:
                if time.time() - os.path.getmtime(os.path.join(rep, n)) > 600:
                    os.remove(os.path.join(rep, n))
            except OSError:
                pass

    def mesurer(self):
        for v in VOIX:
            self.forger(v)
        self.dire("Maintenant la fonction qui vérifie le pseudo, pour refuser les espaces en tête.", "victor")
        r = self.dire("Voyons ce que m'envoie le Mac : trois fichiers, et les tests passent. C'est propre.", "victor")
        os.remove(r["wav"])
        rtf = round(r["calcul"] / max(r["secondes"], 0.1), 2)
        with open(os.path.join(self.d, "mesure.json"), "w", encoding="utf-8") as f:
            json.dump({"rtf": rtf, "modele": MODELE_BASE, "date": time.strftime("%Y-%m-%d %H:%M")}, f)
        print("rtf", rtf)


if __name__ == "__main__":
    if "--servir" in sys.argv:
        Service(dossier()).servir()
    elif "--mesurer" in sys.argv:
        Service(dossier()).mesurer()
    elif "--installer" in sys.argv:
        print(json.dumps(installer(), ensure_ascii=False))
    else:
        print(json.dumps(etat(), ensure_ascii=False))
