"""Menu vocal de la ventilation du Pi."""
import array
import math
import os
import select
import threading

import matcher
import refroidissement as r


def concerne(tokens):
    mots = set(tokens)
    if mots & {"piece", "imprimante", "impression", "extrudeur", "buse"}:
        return False
    if "refroidissement" in mots:
        return True
    if not mots & {"ventilo", "ventilos", "ventilateur", "ventilateurs", "ventilation"}:
        return False
    # Préserver « ventilo 50 », « allume le ventilo » et « ventilateur arrêt » de l'imprimante.
    if mots & {"pi", "raspberry", "reglage", "reglages", "regler", "palier", "paliers", "tester", "test"}:
        return True
    return not (mots & {"off", "arret", "arrete", "coupe", "eteins", "stop", "non", "zero", "marche",
                        "allume", "active", "on", "demarre"} or any(m.isdigit() for m in mots))


def bip(fin):
    import audio_lock
    import sound_player
    freq = 1040 if fin else 740
    pcm = array.array("h")
    for n in range(4410):
        v = round(5500 * math.sin(math.tau * freq * n / 44100) * min(1, n / 220, (4409 - n) / 220))
        pcm.extend((v, v))
    ticket = audio_lock.superposer("console")
    try:
        sound_player.play_sound_effect("refroidissement.wav", pcm=pcm.tobytes(), timeout_sec=1,
                                       label="console", enregistrer_journal=False)
    finally:
        audio_lock.release(ticket)


def tester():
    import voix
    sorties, notes = r.detecter()
    if not sorties or r.temperature() is None:
        return "Test indisponible. " + " ".join(notes or ["Température inconnue."])
    voix.say_and_wait("Cinq bips, montée pendant trente secondes, puis cinq bips au maximum. Échap pour arrêter.")
    def signal(fin):
        threading.Thread(target=bip, args=(fin,), daemon=True).start()
    def annulation():
        if os.isatty(0) and select.select([0], [], [], 0)[0] and os.read(0, 1) == b"\x1b":
            r.regulation.annuler.set()
    return r.regulation.tester(signal, annulation)


def etat():
    sorties, notes = r.detecter()
    t = r.temperature()
    temp = f"Processeur à {round(t)} degrés." if t is not None else "Température inconnue."
    mode = "Régulation Nearfield active." if r.charger().get("actifs") and not r.regulation.erreur else ""
    return " ".join(filter(None, [temp, f"{len(sorties)} sorties pilotables.", *notes, mode, r.regulation.erreur]))


def menu(line, touches, dire, out):
    mots = set(matcher.normalize(line).split())
    if mots & {"test", "tester", "teste"} and not mots & {"ne", "pas", "annuler"}:
        return tester()
    if "etat" in mots:
        return etat()
    def annoncer(s):
        out(s + "\n")
        dire(s, lock=True)

    annoncer("Lecture des températures récentes.")
    mesures = r.mesures()
    proposition = r.proposer(mesures)
    p = r.charger().get("paliers", proposition)
    i = 0

    def item():
        if i < 8:
            t, v = p[i // 2]
            champ = "Vitesse" if i % 2 else "Température"
            return f"Palier {i // 2 + 1}. {champ}. Dès {t} degrés, {v} pour cent."
        return ["Reprendre la proposition.", "Enregistrer et activer.", "Tester les ventilateurs.",
                "Désactiver la régulation Nearfield."][i - 8]

    contexte = (f"{len(mesures)} relevés radio sur 24 heures. Médiane {round(mesures[len(mesures)//2])} degrés, "
                f"maximum {round(max(mesures))}." if len(mesures) >= 10 else "Historique insuffisant, valeurs par défaut.")
    annoncer(etat() + " " + contexte + " Flèches haut et bas pour parcourir, gauche et droite pour modifier. "
             "Entrée pour valider, T pour tester, Échap pour quitter. " + item())
    for touche in touches:
        if touche == "\x1b":
            return "Menu fermé sans modification."
        if touche in ("\x1b[A", "\x1b[B", "\t"):
            i = (i + (-1 if touche == "\x1b[A" else 1)) % 12
        elif touche in ("\x1b[D", "\x1b[C") and i < 8:
            candidat = [x[:] for x in p]
            candidat[i // 2][i % 2] += (-1 if touche == "\x1b[D" else 1) * (5 if i % 2 else 1)
            if not r.valide(candidat):
                annoncer("Limite atteinte. " + item())
                continue
            p = candidat
        elif touche in ("t", "T") or (touche in ("\r", "\n") and i == 10):
            annoncer(tester() + " " + item())
            continue
        elif touche in ("\r", "\n"):
            if i < 8:
                i += 1
            elif i == 8:
                p = [x[:] for x in proposition]
                i = 0
            elif i == 9:
                sorties, _ = r.detecter()
                if r.temperature() is None:
                    sorties = []
                r.enregistrer(p, sorties)
                r.regulation.ajuster()
                return ("Paliers enregistrés. " + (etat() if sorties else
                        "Régulation inactive. Revalider après détection d'une commande compatible."))
            else:
                r.enregistrer(r.charger().get("paliers", proposition), [])
                r.regulation.ajuster()
                return "Régulation Nearfield désactivée. " + r.regulation.erreur
        else:
            continue
        annoncer(item())
    return "Menu fermé."


def run(line, touches, dire, out):
    try:
        return menu(line, touches, dire, out)
    except (OSError, ValueError) as exc:
        return f"Commande de ventilation interrompue. Vérifier le matériel. {exc}"
