"""Ventilation locale. Seuls les pilotes dédiés, libres et accessibles sont pilotés."""
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

import chemins

CONFIG = Path(chemins.base("refroidissement.json"))
SYS = Path("/sys/class")


def lire(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def temperature():
    zones = list((SYS / "thermal").glob("thermal_zone*"))
    for z in zones:
        if lire(z / "type").lower() in ("cpu-thermal", "cpu_thermal", "soc_thermal", "soc-thermal", "x86_pkg_temp"):
            brut = lire(z / "temp")
            if brut.isdigit() and 0 < int(brut) < 140000:
                return int(brut) / 1000
    return None


def detecter():
    """Renvoie sorties (identité stable, fichier, maximum) et diagnostics.
    Une ligne tachymètre ne permet pas de déduire le câblage d'une sortie PWM.
    """
    sorties, notes = [], []
    lies = {p.resolve() for p in (SYS / "thermal").glob("thermal_zone*/cdev[0-9]*") if p.is_symlink()}
    pilote_linux = False
    for c in sorted((SYS / "thermal").glob("cooling_device*")):
        nom = lire(c / "type")
        if "fan" not in nom.lower():
            continue
        if c.resolve() in lies:
            pilote_linux = True
            notes.append(f"{nom} géré par Linux.")
        else:
            notes.append(f"{nom}, {lire(c / 'max_state')} niveaux déclarés.")
    for h in sorted((SYS / "hwmon").glob("hwmon*")):
        nom = lire(h / "name").replace("-", "_")
        for tach in sorted(h.glob("fan*_input")):
            notes.append(f"{nom}, {lire(tach)} tours par minute.")
        if nom not in ("pwmfan", "pwm_fan", "gpio_fan"):
            if any(h.glob("pwm[0-9]")):
                notes.append(f"{nom}, association des sorties à vérifier.")
            continue
        if pilote_linux:
            notes.append("Pilotage laissé au système thermique.")
            continue
        pwm = h / "pwm1"
        if nom == "gpio_fan" and lire(h / "pwm1_enable") != "1":
            notes.append("Ventilateur GPIO en mode automatique ou sans réglage.")
            continue
        brut = lire(pwm)
        if not brut.isdigit() or int(brut) > 255 or not os.access(pwm, os.W_OK):
            notes.append(f"{nom}, commande inaccessible.")
            continue
        ident = nom + ":" + str((h / "device").resolve())
        if nom == "gpio_fan":
            notes.append("GPIO, vitesse limitée aux niveaux du pilote.")
        sorties.append((ident, pwm.resolve(), 255))
    if not sorties and not notes:
        notes.append("Aucun pilote de ventilateur détecté. Vérifier le branchement et le pilote du boîtier.")
    return sorties, notes


def mesures():
    try:
        journal = subprocess.run(["journalctl", "-u", "radio-watch", "--since", "24 hours ago",
                                  "-n", "30000", "-o", "cat", "--no-pager", "-g", "Pi a [0-9]"],
                                 capture_output=True, timeout=5, text=True, errors="replace").stdout
        return sorted(float(t) for t in re.findall(r"Pi a (\d{1,3}(?:\.\d+)?) C", journal)
                      if 5 < float(t) < 120)
    except (OSError, subprocess.TimeoutExpired):
        return []


def proposer(releves):
    # Le scanner commence ses pauses à 72 °C. Pleine vitesse avant cette limite.
    milieu = max(40, min(55, round(releves[len(releves)//2]))) if len(releves) >= 10 else 50
    haut = min(65, max(milieu + 5, round(releves[int(.95 * len(releves))]))) if len(releves) >= 10 else 60
    return [[milieu - 10, 40], [milieu, 60], [haut, 80], [70, 100]]


def valide(p):
    return (isinstance(p, list) and len(p) == 4
            and all(isinstance(x, list) and len(x) == 2 and all(type(v) is int for v in x)
                    and 20 <= x[0] <= 70 and 30 <= x[1] <= 100 for x in p)
            and all(a < c and b <= d for (a, b), (c, d) in zip(p, p[1:])) and p[-1][1] == 100)


def charger():
    try:
        data = json.loads(lire(CONFIG))
        if isinstance(data, dict) and valide(data.get("paliers")):
            return data
    except ValueError:
        pass
    return {}


def enregistrer(paliers, sorties):
    if not valide(paliers):
        raise ValueError("Paliers non valides")
    data = {"paliers": paliers, "actifs": sorted(i for i, _, _ in sorties)}
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(CONFIG)


def vitesse(paliers, temp, precedent=0):
    if temp is None or temp >= 70:
        return 100
    # Plancher sous le premier seuil et hystérésis de 2 degrés à la descente.
    return max([30] + [v for t, v in paliers if temp >= t - (2 if precedent >= v else 0)])


def rampe(depart, temps):
    return round(depart + (100 - depart) * max(0, min(1, (temps - 5) / 30)))


def sequence(appliquer, bip, annuler, horloge=time.monotonic):
    debut = horloge()
    dernier = -1
    while not annuler.is_set():
        t = horloge() - debut
        if t >= 40:
            return True
        appliquer(t)
        seconde = int(t)
        if seconde != dernier and (seconde < 5 or seconde >= 35):
            bip(seconde >= 35)
        dernier = seconde
        annuler.wait(max(0, min(.25, debut + seconde + 1 - horloge())))
    return False


def ecrire(path, valeur):
    if int(path.read_text()) != valeur:
        path.write_text(str(valeur))


class Regulation:
    def __init__(self):
        self.verrou = threading.RLock()
        self.initial = {}
        self.dernier = 0
        self.test = False
        self.annuler = threading.Event()
        self.fin = threading.Event()
        self.erreur = ""

    def restaurer(self):
        for path, valeur in list(self.initial.items()):
            try:
                ecrire(path, valeur)
                del self.initial[path]
            except (OSError, ValueError):
                self.erreur = "Restauration impossible. Vérifier la ventilation."
        self.dernier = 0

    def ajuster(self):
        with self.verrou:
            if self.test or self.fin.is_set():
                return
            data = charger()
            if not data.get("actifs"):
                self.erreur = ""
                self.restaurer()
                return
            sorties, _ = detecter()
            if sorted(i for i, _, _ in sorties) != data["actifs"]:
                self.restaurer()
                self.erreur = "Matériel changé ou indisponible. Revalider les réglages."
                return
            self.dernier = vitesse(data["paliers"], temperature(), self.dernier)
            for _, path, maximum in sorties:
                if path not in self.initial:
                    self.initial[path] = int(path.read_text())
                ecrire(path, round(maximum * self.dernier / 100))
            self.erreur = ""

    def surveiller(self):
        while not self.fin.is_set():
            try:
                self.ajuster()
            except Exception as exc:
                self.erreur = f"Régulation interrompue, {exc}."
                with self.verrou:
                    self.restaurer()
            self.fin.wait(3)

    def fermer(self):
        self.fin.set()
        self.annuler.set()
        with self.verrou:
            self.restaurer()

    def tester(self, bip, verifier=lambda: None):
        with self.verrou:
            sorties, notes = detecter()
            if not sorties or temperature() is None:
                return "Test indisponible. " + " ".join(notes or ["Température inconnue."])
            origine = {p: int(p.read_text()) for _, p, _ in sorties}
            config = charger()
            self.test = True
            self.annuler.clear()
        try:
            depart = None

            def appliquer(t):
                nonlocal depart
                verifier()
                if self.annuler.is_set():
                    return
                temp = temperature()
                if temp is None:
                    raise ValueError("Température indisponible")
                with self.verrou:
                    for _, path, maximum in sorties:
                        # Ne jamais descendre sous la courbe active pendant l'essai.
                        plancher = vitesse(config["paliers"], temp) if config.get("actifs") else (
                            100 if temp >= 70 else 80 if temp >= 60 else 30)
                        if depart is None and t >= 5:
                            depart = plancher
                        niveau = max(rampe(depart or plancher, t), plancher)
                        if t >= 5 or temp >= 70:
                            ecrire(path, round(niveau * maximum / 100))
            ok = sequence(appliquer, bip, self.annuler)
            return "Test terminé. Réglage normal rétabli." if ok else "Test interrompu."
        finally:
            with self.verrou:
                self.test = False
                erreurs = []
                for p, valeur in origine.items():
                    try:
                        ecrire(p, valeur)
                    except (OSError, ValueError):
                        erreurs.append(p)
                self.ajuster()
                if erreurs:
                    raise OSError("Vérifier le retour à la vitesse normale")


regulation = Regulation()
