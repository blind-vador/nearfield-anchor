"""Lanceur du service du pont sous Windows (tache planifiee « Nearfield Bridge »).

Lance par pythonw.exe (sans console) : le journal, qu'un LaunchAgent ecrirait dans
un fichier, va dans ~/.nearfield-bridge/journal.log (garde a 5 Mo, l'ancien en .1).
Un seul service a la fois : un second lancement attend que le premier s'arrete.
"""
import msvcrt
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
JOURNAL = os.path.join(HERE, "journal.log")
VERROU = os.path.join(HERE, "service.verrou")
MAX_JOURNAL = 5 * 1024 * 1024
SANS_FENETRE = 0x08000000      # CREATE_NO_WINDOW
FENETRE_VOULUE = 0x00000010 | 0x00000008  # CREATE_NEW_CONSOLE, DETACHED_PROCESS : laisses tels quels


def sans_console():
    """Aucun programme lance par le service n'ouvre de console. Le service n'en a pas (pythonw) : un programme
    console lance sans CREATE_NO_WINDOW en ouvre une, que Windows Terminal montre et que NVDA lit, chaque minute
    pour les sondes. Un oubli d'un seul appel suffisait (2026-12-09) : la regle vaut ici pour tous."""
    import subprocess
    origine = subprocess.Popen.__init__

    def __init__(self, *args, **kw):
        drapeaux = kw.get("creationflags", 0) or 0
        if not drapeaux & FENETRE_VOULUE:
            kw["creationflags"] = drapeaux | SANS_FENETRE
        origine(self, *args, **kw)

    subprocess.Popen.__init__ = __init__


def main():
    verrou = open(VERROU, "a+")
    # Un service tourne deja : on attend qu'il s'arrete au lieu de finir. La tache, finie sans erreur, ne
    # relancait plus rien, et le service orphelin qui tenait le verrou laissait ensuite la machine sans pont
    # (plateforme_windows.service_arreter, 2026-12-09).
    while True:
        try:
            msvcrt.locking(verrou.fileno(), msvcrt.LK_NBLCK, 1)
            break
        except OSError:
            time.sleep(5)
    try:
        if os.path.getsize(JOURNAL) > MAX_JOURNAL:
            os.replace(JOURNAL, JOURNAL + ".1")
    except OSError:
        pass
    sortie = open(JOURNAL, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = sortie
    sans_console()
    import nearfield_bridge
    nearfield_bridge.service()
    return 0


if __name__ == "__main__":
    sys.exit(main())
