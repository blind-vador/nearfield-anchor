"""Lanceur du service du pont sous Windows (tache planifiee « Nearfield Bridge »).

Lance par pythonw.exe (sans console) : le journal, qu'un LaunchAgent ecrirait dans
un fichier, va dans ~/.nearfield-bridge/journal.log (garde a 5 Mo, l'ancien en .1).
Un seul service a la fois : un second lancement s'arrete tout de suite.
"""
import msvcrt
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
JOURNAL = os.path.join(HERE, "journal.log")
VERROU = os.path.join(HERE, "service.verrou")
MAX_JOURNAL = 5 * 1024 * 1024


def main():
    verrou = open(VERROU, "a+")
    try:
        msvcrt.locking(verrou.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        return 0  # un service tourne deja
    try:
        if os.path.getsize(JOURNAL) > MAX_JOURNAL:
            os.replace(JOURNAL, JOURNAL + ".1")
    except OSError:
        pass
    sortie = open(JOURNAL, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = sortie
    import nearfield_bridge
    nearfield_bridge.service()
    return 0


if __name__ == "__main__":
    sys.exit(main())
