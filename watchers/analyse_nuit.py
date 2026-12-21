"""La nuit, la passe d'analyse du Mac reprend les bruts et les rejets du jour
(2026-11-11 : travail "examen_lot" du pont, a la place de l'agent launchd du
Mac que macOS empechait de lire le NAS). Reprend aussi une seule fois les
demandes restees dans l'ancienne file partagee (radio_log/a_examiner.json).
2026-11-13 : et les series par frequence des prises a voix claire (lib/series_nuit.py).
"""
import os
import chemins


def main():
    if not chemins.espace_disponible("server"):
        print("[examen] disque absent, passe de nuit reportee")
        return
    import examen
    examen.reprendre_ancienne_file()
    examen.lancer_nuit()
    import series_nuit
    series_nuit.lancer()


if __name__ == "__main__":
    main()
