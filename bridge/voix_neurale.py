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


# --- personnages crees par l'utilisateur (2026-12-01) --------------------------------------------------------------
# Decrits et nommes depuis la commande voix du Pi : un essai fait entendre la description (le modele de forge dit
# PRESENTATION), on ajuste, puis on enregistre : le son de l'essai devient la reference de la voix (ce qu'on a entendu
# est ce qu'on garde). Ils rejoignent les voix annoncees au Pi ("Neurale <nom>"), comme celles de VOIX.
PERSONNAGES = "personnages.json"
MAX_NOM, MAX_DESCRIPTION, MAX_PERSONNAGES = 40, 600, 40
PRESENTATION = "Bonjour, je m'appelle {nom}. " + REFERENCE
FORGE_INACTIF_S = 600       # le modele de forge reste charge 10 min entre deux essais


def nom_valide(nom):
    """Un nom de personnage : lettres, espaces, tirets, apostrophes ; 1 a MAX_NOM caracteres."""
    nom = " ".join((nom or "").split())
    if not nom or len(nom) > MAX_NOM or not all(c.isalpha() or c in " -'’" for c in nom):
        return None
    return nom


def ident_de_nom(nom):
    """"Hélène" -> "helene" (identifiant du catalogue)."""
    import unicodedata
    a = unicodedata.normalize("NFKD", nom).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", a).strip("-") or None


def personnages(d=None):
    """{identifiant: {nom, description, texte}} des personnages enregistres."""
    try:
        with open(os.path.join(d or dossier(), PERSONNAGES), encoding="utf-8") as f:
            p = json.load(f)
        return {k: v for k, v in p.items() if isinstance(v, dict) and v.get("nom") and v.get("description")}
    except (OSError, ValueError, AttributeError):
        return {}


def catalogue(d=None):
    """identifiant -> (nom dit, description) : les voix livrees puis les personnages de l'utilisateur."""
    c = dict(VOIX)
    for i, p in personnages(d).items():
        if i not in VOIX:
            c[i] = (p["nom"], p["description"])
    return c


def _ecrire_personnages(d, p):
    tmp = os.path.join(d, PERSONNAGES + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(p, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(d, PERSONNAGES))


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
    return [PREFIXE + nom for nom, _ in catalogue(d).values()] if etat(d)["pret"] else []


def identifiant(nom_annonce, d=None):
    """"Neurale Camille" -> "camille", ou None."""
    if not (nom_annonce or "").startswith(PREFIXE):
        return None
    nom = nom_annonce[len(PREFIXE):]
    return next((i for i, (n, _) in catalogue(d).items() if n == nom), None)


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


def installer(etape=print, d=None):
    """Environnement dedie (uv, Python 3.12), mlx-audio, modeles, voix forgees, mesure. Rend etat()."""
    import shutil
    d = d or dossier()
    if not puce_apple():
        return etat(d)
    os.makedirs(d, mode=0o700, exist_ok=True)
    uv = shutil.which("uv") or os.path.expanduser("~/.local/bin/uv")
    env = dict(os.environ, HF_HOME=os.path.join(d, "hf"))
    if not os.path.exists(_python(d)):
        etape("environnement Python 3.12 de la voix neurale")
        subprocess.run([uv, "venv", "-q", "--python", "3.12", os.path.join(d, "env")], check=True)
    if subprocess.run([_python(d), "-c", "import mlx_audio, soundfile"], capture_output=True).returncode:
        etape("bibliotheque mlx-audio")
        subprocess.run([uv, "pip", "install", "-q", "--python", _python(d), PAQUET, "soundfile"], check=True)
    if not (_modele_present(d, MODELE_BASE) and _modele_present(d, MODELE_FORGE)):
        etape("modeles Qwen3-TTS (environ 3 Go)")
        code = "from huggingface_hub import snapshot_download as s\nfor m in %r: s(m)\n" % ([MODELE_BASE, MODELE_FORGE],)
        subprocess.run([_python(d), "-c", code], check=True, env=env)
    etape("voix forgees et mesure de la vitesse")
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

    def synthetiser(self, texte, voix, taux=TAUX, delai=120):
        """Chemin d'un WAV (16 bits, mono, taux Hz) de ce texte, a effacer apres lecture ; ou Indisponible."""
        if voix not in catalogue(self.d):
            raise Indisponible("voix inconnue : %s" % voix)
        demande = {"texte": texte[:MAX_TEXTE], "voix": voix, "taux": taux}
        for essai in (0, 1):
            try:
                return self._demander(demande, delai)["wav"]
            except (OSError, ValueError):
                if essai:
                    raise Indisponible("service de voix injoignable")
                self._lancer_service()

    def personnage(self, action, nom, description=None, essai=None, taux=TAUX, delai=300):
        """essai -> {wav, essai} ; enregistrer -> {voix} ; retirer -> {voix}. Indisponible avec la raison sinon."""
        demande = {"personnage": {"action": action, "nom": nom, "description": description, "essai": essai},
                   "taux": taux}
        for tentative in (0, 1):
            try:
                return self._demander(demande, delai)
            except (OSError, ValueError):
                if tentative:
                    raise Indisponible("service de voix injoignable")
                self._lancer_service()

    def morceaux(self, texte, voix, taux=TAUX):
        """WAV successifs du texte decoupe (decouper()) : le premier arrive vite, la suite pendant qu'on l'ecoute."""
        for m in decouper(texte):
            yield self.synthetiser(m, voix, taux)


# --- service (Python de l'environnement dedie) ---------------------------------------------------------------

class Service:
    def __init__(self, d):
        self.d = d
        self.base = None
        self.forge, self.forge_t = None, 0.0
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

    def _modele_forge(self):
        if self.forge is None:
            from mlx_audio.tts.utils import load_model
            self.forge = load_model(MODELE_FORGE)
        self.forge_t = time.time()
        return self.forge

    def _liberer_forge(self, force=False):
        if self.forge is not None and (force or time.time() - self.forge_t > FORGE_INACTIF_S):
            import mlx.core as mx
            self.forge = None
            mx.clear_cache()

    def _texte_reference(self, voix):
        p = personnages(self.d).get(voix)
        return (p.get("texte") or REFERENCE) if p and voix not in VOIX else REFERENCE

    def forger(self, voix):
        ref = os.path.join(self.d, "voix", voix + ".wav")
        if os.path.exists(ref):
            return ref
        description = catalogue(self.d)[voix][1]
        self._ecrire(ref + ".tmp.wav", self._audio(self._modele_forge().generate_voice_design(
            text=self._texte_reference(voix), language="French", instruct=description)))
        os.replace(ref + ".tmp.wav", ref)
        self._liberer_forge(force=self.base is None)
        return ref

    def synthetiser(self, texte, voix, taux=TAUX):
        ref = self.forger(voix)
        if self.base is None:
            from mlx_audio.tts.utils import load_model
            self.base = load_model(MODELE_BASE)
        sortie = os.path.join(self.d, "sorties", uuid.uuid4().hex + ".wav")
        t = time.time()
        a = self._audio(self.base.generate(text=texte, ref_audio=ref, ref_text=self._texte_reference(voix),
                                           lang_code="fr"))
        self._ecrire(sortie, a, taux)
        return {"wav": sortie, "secondes": round(len(a) / TAUX, 2), "calcul": round(time.time() - t, 2)}

    def essai(self, nom, description, taux=TAUX):
        """La description dite par le modele de forge : un son a ecouter, garde (essais/) pour l'enregistrement."""
        rep = os.path.join(self.d, "essais")
        os.makedirs(rep, mode=0o700, exist_ok=True)
        cle = uuid.uuid4().hex[:16]
        texte = PRESENTATION.format(nom=nom)
        a = self._audio(self._modele_forge().generate_voice_design(text=texte, language="French",
                                                                  instruct=description))
        self._ecrire(os.path.join(rep, cle + ".wav"), a)
        with open(os.path.join(rep, cle + ".json"), "w", encoding="utf-8") as f:
            json.dump({"nom": nom, "description": description, "texte": texte}, f, ensure_ascii=False)
        sortie = os.path.join(self.d, "sorties", uuid.uuid4().hex + ".wav")
        self._ecrire(sortie, a, taux)
        return {"wav": sortie, "essai": cle, "secondes": round(len(a) / TAUX, 2)}

    def enregistrer(self, nom, description, essai=None):
        ident = ident_de_nom(nom)
        if not ident or ident in VOIX:
            return {"erreur": "ce nom est déjà celui d'une voix livrée"}
        tous = personnages(self.d)
        if ident not in tous and len(tous) >= MAX_PERSONNAGES:
            return {"erreur": "trop de personnages (%d au plus)" % MAX_PERSONNAGES}
        texte = PRESENTATION.format(nom=nom)
        ref = os.path.join(self.d, "voix", ident + ".wav")
        source = os.path.join(self.d, "essais", "%s.wav" % essai) if essai and re.fullmatch(r"[0-9a-f]{16}", essai) \
            else None
        fiche = None
        if source and os.path.exists(source):
            try:
                with open(source[:-4] + ".json", encoding="utf-8") as f:
                    fiche = json.load(f)
            except (OSError, ValueError):
                fiche = None
        if fiche and fiche.get("description") == description:
            os.replace(source, ref)                       # la voix entendue est celle qu'on garde
            texte = fiche.get("texte") or texte
        else:
            self._ecrire(ref + ".tmp.wav", self._audio(self._modele_forge().generate_voice_design(
                text=texte, language="French", instruct=description)))
            os.replace(ref + ".tmp.wav", ref)
        tous[ident] = {"nom": nom, "description": description, "texte": texte, "date": time.strftime("%Y-%m-%d")}
        _ecrire_personnages(self.d, tous)
        return {"wav": "-", "voix": PREFIXE + nom}

    def retirer(self, nom):
        ident = ident_de_nom(nom)
        tous = personnages(self.d)
        if ident not in tous:
            return {"erreur": "personnage inconnu"}
        del tous[ident]
        _ecrire_personnages(self.d, tous)
        try:
            os.remove(os.path.join(self.d, "voix", ident + ".wav"))
        except OSError:
            pass
        return {"wav": "-", "voix": PREFIXE + nom}

    def traiter(self, d):
        if d.get("ping"):
            return {"wav": "-"}
        taux = d.get("taux", TAUX)
        if taux not in TAUX_PERMIS:
            return {"erreur": "demande refusée"}
        p = d.get("personnage")
        if isinstance(p, dict):
            nom, description = nom_valide(p.get("nom")), p.get("description")
            if not nom:
                return {"erreur": "nom invalide : des lettres, %d au plus" % MAX_NOM}
            if p.get("action") == "retirer":
                return self.retirer(nom)
            description = " ".join(description.split()) if isinstance(description, str) else ""
            if not 10 <= len(description) <= MAX_DESCRIPTION:
                return {"erreur": "description de 10 à %d caractères" % MAX_DESCRIPTION}
            if p.get("action") == "essai":
                return self.essai(nom, description, taux)
            if p.get("action") == "enregistrer":
                return self.enregistrer(nom, description, p.get("essai"))
            return {"erreur": "demande refusée"}
        texte, voix = d.get("texte"), d.get("voix")
        if not (isinstance(texte, str) and 0 < len(texte) <= MAX_TEXTE and voix in catalogue(self.d)):
            return {"erreur": "demande refusée"}
        return self.synthetiser(texte, voix, taux)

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
                self._liberer_forge()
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
        """Les WAV rendus que personne n'a effaces (lecteur interrompu) : plus de 10 minutes ; les essais de
        personnages pas enregistres : plus d'un jour."""
        for nom_rep, age in (("sorties", 600), ("essais", 86400)):
            rep = os.path.join(self.d, nom_rep)
            if not os.path.isdir(rep):
                continue
            for n in os.listdir(rep):
                try:
                    if time.time() - os.path.getmtime(os.path.join(rep, n)) > age:
                        os.remove(os.path.join(rep, n))
                except OSError:
                    pass

    def mesurer(self):
        for v in VOIX:
            self.forger(v)
        self.synthetiser("Maintenant la fonction qui vérifie le pseudo, pour refuser les espaces en tête.", "victor")
        r = self.synthetiser("Voyons ce que m'envoie le Mac : trois fichiers, et les tests passent. C'est propre.", "victor")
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
