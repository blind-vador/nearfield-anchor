# --- Racines du systeme de fichiers ---
# Un seul endroit a adapter pour installer le scanner sur une autre machine :
# aucun chemin personnel (utilisateur, machine) n'est cable en dur ailleurs.
#
# Historique : les chemins etaient repetes en dur (/home/<user>/...) dans ~165
# fichiers -- reflexe des sessions d'agents precedentes. Centralises ici le
# 2026-10-29 a la demande explicite de l'utilisateur : le code doit etre
# viable sur n'importe quelle machine Linux, sans reference a un utilisateur
# ni a une machine en particulier.
#
# Comme sound_paths.py (banques sonores sur le NAS), ce fichier est sur le
# PYTHONPATH a plat -- import direct "import chemins" / "from chemins import
# BASE". Chaque racine lit une variable d'environnement si elle est definie,
# sinon un defaut relatif a l'utilisateur courant.
import os

# Repertoire personnel de l'utilisateur courant, qui qu'il soit.
HOME = os.environ.get("NFA_USER_HOME") or os.path.expanduser("~")

# Etat runtime du scanner (jadis /home/<user>/autopilot) : ecrit par le code,
# propre a CETTE machine, hors depot. Surchargeable par NFA_HOME.
BASE = os.environ.get("NFA_HOME") or os.path.join(HOME, "autopilot")

# Depot git du code. Ce fichier vit dans <depot>/config/chemins.py, donc on
# remonte de deux niveaux -- aucune variable requise. Surchargeable par NFA_REPO.
DEPOT = os.environ.get("NFA_REPO") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Voix Piper (jadis /home/<user>/piper). Surchargeable par NFA_PIPER.
PIPER = os.environ.get("NFA_PIPER") or os.path.join(HOME, "piper")


def base(*parts):
    """Chemin sous l'etat runtime : base('reglages_cache', 'priorites.json')."""
    return os.path.join(BASE, *parts)


# --- Espaces de stockage nommes (2026-12-21) ---
# Fini les chemins NAS en dur (/media/nas/nd1/server...) repetes partout. Le Pi a deux
# disques sur son NAS : nd1 (partage "server") et nd2 (partages "storage" et "server").
# Une centrale de calcul louee n'a PAS de NAS : a l'installation, l'utilisateur choisit un
# dossier par espace (disque interne, disque externe, partage reseau...). Chaque espace a
# un nom, un "chemin" (racine ou vivent les donnees) et un "montage" optionnel (point de
# montage du disque, pour savoir s'il est present ; absent = simple dossier local).
#
# espaces.json (sous BASE, ou NFA_ESPACES) : {"<nom>": {"chemin": "...", "montage": "..."}}.
# Sans fichier, on garde EXACTEMENT la disposition historique du Pi : rien ne change pour lui.
import json  # noqa: E402

ESPACES_DEFAUT = {
    "server":   {"chemin": "/media/nas/nd1/server",  "montage": "/media/nas/nd1"},
    "stockage": {"chemin": "/media/nas/nd2/storage", "montage": "/media/nas/nd2"},
    "server2":  {"chemin": "/media/nas/nd2/server",  "montage": "/media/nas/nd2"},
}
_espaces_cache = None


def _espaces_fichier():
    return os.environ.get("NFA_ESPACES") or os.path.join(BASE, "espaces.json")


def espaces():
    """{nom: {"chemin", "montage"}} des espaces de stockage, defauts du Pi fusionnes avec
    espaces.json (celui-ci l'emporte, par espace)."""
    global _espaces_cache
    if _espaces_cache is None:
        fusion = {k: dict(v) for k, v in ESPACES_DEFAUT.items()}
        try:
            with open(_espaces_fichier(), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        if isinstance(data, dict):
            for nom, v in data.items():
                if isinstance(v, dict) and v.get("chemin"):
                    fusion[str(nom)] = {"chemin": v["chemin"], "montage": v.get("montage")}
        _espaces_cache = fusion
    return _espaces_cache


def espace(nom, *parts):
    """Chemin sous un espace : espace('server', 'radio_log', 'donnees')."""
    e = espaces().get(nom) or {"chemin": os.path.join(BASE, nom)}
    return os.path.join(e["chemin"], *parts)


def espace_montage(nom):
    """Point a tester pour savoir si l'espace est la (montage du disque, sinon sa racine)."""
    e = espaces().get(nom) or {}
    return e.get("montage") or e.get("chemin") or espace(nom)


def espace_disponible(nom):
    """L'espace est-il present ? Disque NAS monte (os.path.ismount du montage), ou, pour un
    simple dossier local (montage absent), dossier existant."""
    e = espaces().get(nom) or {}
    montage = e.get("montage")
    try:
        if montage:
            return os.path.ismount(montage)
        return os.path.isdir(e.get("chemin") or espace(nom))
    except OSError:
        return False


# --- Disques physiques du NAS (nas/nas_watch.py) ---
# Le Pi surveille ses disques par UUID (stable, independant de l'ordre d'enumeration USB). La liste
# par defaut = les deux disques historiques ; l'utilisateur peut en monter d'autres via
# disques_nas.json (sous BASE, ou NFA_DISQUES_NAS) : une liste de {"mount_point", "uuid", "label"}.
# Les montages par defaut suivent ceux des espaces "server" (nd1) et "stockage" (nd2).
DISQUES_NAS_DEFAUT = [
    {"mount_point": "/media/nas/nd1", "uuid": "e5f38c63-862e-417b-9951-07dc0a1319b8",
     "label": "disque de sauvegarde"},
    {"mount_point": "/media/nas/nd2", "uuid": "e47991c3-4105-4971-aeb7-8051b3287cbd",
     "label": "disque principal de stockage"},
]
_disques_nas_cache = None


def _disques_nas_fichier():
    return os.environ.get("NFA_DISQUES_NAS") or os.path.join(BASE, "disques_nas.json")


def disques_nas():
    """Liste [{"mount_point", "uuid", "label"}] des disques physiques a surveiller. disques_nas.json,
    s'il existe et est une liste non vide d'entrees valides, remplace les defauts du Pi."""
    global _disques_nas_cache
    if _disques_nas_cache is None:
        liste = [dict(d) for d in DISQUES_NAS_DEFAUT]
        try:
            with open(_disques_nas_fichier(), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = None
        if isinstance(data, list):
            valides = [d for d in data if isinstance(d, dict) and d.get("uuid") and d.get("mount_point")]
            if valides:
                liste = [{"mount_point": d["mount_point"], "uuid": d["uuid"],
                          "label": d.get("label") or d["mount_point"]} for d in valides]
        _disques_nas_cache = liste
    return _disques_nas_cache


def depot(*parts):
    """Chemin sous le depot du code : depot('tools', 'audit_securite.py')."""
    return os.path.join(DEPOT, *parts)


def home(*parts):
    """Chemin sous le repertoire personnel de l'utilisateur courant."""
    return os.path.join(HOME, *parts)
