"""Nearfield Bridge pour Windows : l'equivalent de l'application Mac, dans une console
lue par NVDA (raccourci « Nearfield Bridge » sur le Bureau, pose par installer.ps1).

Menu numerote : etat des ponts, appairage avec un Pi (en meme temps que la commande
« appairage » de la console du Pi), cle humaine Windows Hello, oubli d'un pont, pause et
reprise du service. Les questions de l'appairage s'ouvrent dans des boites de dialogue.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import nearfield_bridge as nb  # noqa: E402

MENU = """
Nearfield Bridge, menu. Tape un chiffre puis Entrée.
  1. État des ponts et du service
  2. Appairer avec un Pi
  3. Créer la clé humaine (Windows Hello)
  4. Oublier un pont
  5. Mettre le service en pause
  6. Relancer le service
  0. Quitter"""


def dire(texte):
    print(texte, flush=True)


def appairer():
    dire("Sur la console du Pi, lance la commande « appairage ». J'attends le Pi pendant trois minutes.")
    resultat = nb.pairing_wait()
    if resultat[0] != "OK":
        dire(resultat[1])
        return
    dire("Pi trouvé : %s. Code : %s. Une boîte de dialogue s'ouvre pour la suite." % (resultat[1], resultat[2]))
    dire(nb.pairing_decide()[1])


def oublier():
    ponts = sorted(nb.bridges())
    if not ponts:
        dire("Aucun pont.")
        return
    for i, pi in enumerate(ponts, 1):
        dire("  %d. %s" % (i, pi))
    choix = input("Numéro du pont à oublier, ou Entrée pour annuler : ").strip()
    if choix.isdigit() and 1 <= int(choix) <= len(ponts):
        dire(nb.forget(ponts[int(choix) - 1])[1])
    else:
        dire("Rien n'est supprimé.")


def isole():
    """Lance depuis une application qui isole AppData (Claude du Store) : une cle creee ici
    serait rangee dans un magasin prive, invisible du service. On refuse."""
    if os.environ.get("CLAUDECODE"):
        dire("Ce menu est lancé depuis l'application Claude, qui isole AppData : une clé créée ici serait "
             "invisible du service. Ouvre plutôt le raccourci « Nearfield Bridge » du Bureau.")
        return True
    return False


def main():
    if isole():
        return 2
    actions = {"1": lambda: dire(nb.status_text()), "2": appairer, "3": lambda: dire(nb.humain_creer()[1]),
               "4": oublier, "5": lambda: dire(nb.service_control("pause")[1]),
               "6": lambda: dire(nb.service_control("reprise")[1])}
    while True:
        dire(MENU)
        try:
            choix = input("Choix : ").strip()
        except (EOFError, KeyboardInterrupt):
            return 0
        if choix == "0":
            return 0
        action = actions.get(choix)
        if not action:
            dire("Choix inconnu.")
            continue
        try:
            action()
        except Exception as exc:  # jamais de trace illisible : une phrase
            dire("Erreur : %s" % exc)


if __name__ == "__main__":
    sys.exit(main())
