"""Catalogue des cibles d'ecoute du scanner et de leurs frequences (2026-12-12).

Une cible = ce que le systeme d'attention programme (lib/attention.py) : une
bande balayee ou a canaux FM (radio_watch.BANDS), une fenetre RTLSDR-Airband
(airband_bridge.AIRBAND_WINDOWS), une fenetre de donnees (attention.DATA_WINDOWS),
plus les passages de satellites. Chaque cible porte ses plages de frequence :
la mesure d'une cle (lib/recepteurs.py) y lit ce que l'antenne entend, et les
niveaux de 0 a 5 de la commande "antennes" se reglent cible par cible.

radio_watch publie le catalogue au demarrage (publier) ; la console et le
superviseur le relisent (lire). Les plages des fenetres de donnees sont celles
des programmes qui les ecoutent (watchers/*_watch.py), elargies de quelques
dizaines de kHz pour lire le bruit autour.
"""
import chemins
import json
import os

CATALOGUE = chemins.base("cibles.json")
MARGE_CANAL_HZ = 50_000

# Fenetres de donnees : plages en Hz (watchers/<nom>_watch.py, lib/rail_radio.py).
DONNEES = {
    "acars": [(129_100_000, 131_900_000)],
    "vdl2": [(136_600_000, 137_000_000)],
    "aprs": [(144_750_000, 144_850_000)],
    "capteurs": [(433_050_000, 434_790_000), (868_000_000, 868_600_000)],
    "pagers": [(465_900_000, 466_300_000)],
    "adsb": [(1_089_000_000, 1_091_000_000)],
    "balises": [(405_950_000, 406_150_000)],
    "sondes": [(400_000_000, 406_000_000)],
    "lora": [(433_700_000, 433_850_000), (867_900_000, 869_700_000)],
    "dab": [(174_000_000, 240_000_000)],
    "dmr": [(446_000_000, 446_200_000), (430_000_000, 440_000_000), (440_000_000, 470_000_000)],
    "tetra": [(380_000_000, 400_000_000)],
    "rds": [(87_500_000, 108_000_000)],
    "marine_donnees": [(161_950_000, 162_050_000), (156_500_000, 156_550_000)],
    "gsm_r": [(876_000_000, 880_000_000)],
}
SATELLITES = {"nom": "satellites", "dit": "passages de satellites", "type": "satellites",
              "plages": [(137_000_000, 138_000_000), (145_800_000, 146_000_000), (435_000_000, 438_000_000)]}


def construire(bands, airband_windows, data_labels=None):
    """Liste des cibles, triee par frequence basse."""
    cibles = []
    for b in bands:
        if "low_hz" in b and "high_hz" in b:
            plages = [(b["low_hz"], b["high_hz"])]
        elif b.get("channels") or b.get("freqs_hz"):
            freqs = [c[0] if isinstance(c, (list, tuple)) else c for c in (b.get("channels") or b.get("freqs_hz"))]
            plages = [(min(freqs) - MARGE_CANAL_HZ, max(freqs) + MARGE_CANAL_HZ)]
        else:
            continue
        cibles.append({"nom": b["name"], "dit": b.get("name_spoken", b["name"]), "type": b.get("type", "bande"),
                       "plages": plages})
    for w in airband_windows:
        freqs = [c[0] for c in w.get("channels", [])] or [w["centerfreq_hz"]]
        cibles.append({"nom": w["name"], "dit": w.get("name_spoken", w["name"]), "type": "airband",
                       "plages": [(min(freqs) - MARGE_CANAL_HZ, max(freqs) + MARGE_CANAL_HZ)]})
    for nom, plages in DONNEES.items():
        dit = (data_labels or {}).get(nom, nom.replace("_", " "))
        cibles.append({"nom": nom, "dit": dit, "type": "donnees", "plages": list(plages)})
    cibles.append(dict(SATELLITES))
    vus, uniques = set(), []
    for c in cibles:
        if c["nom"] not in vus:
            vus.add(c["nom"])
            c["plages"] = [[int(lo), int(hi)] for lo, hi in c["plages"]]
            uniques.append(c)
    return sorted(uniques, key=lambda c: (min(lo for lo, _ in c["plages"]), c["nom"]))


def publier(cibles):
    tmp = f"{CATALOGUE}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cibles, f, ensure_ascii=False)
        os.replace(tmp, CATALOGUE)
    except OSError as exc:
        print(f"[cibles] catalogue non ecrit : {exc!r}", flush=True)


def lire():
    try:
        with open(CATALOGUE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def de_frequence(freq_hz, cibles=None):
    """La cible la plus etroite qui contient cette frequence, ou None."""
    meilleure, largeur = None, None
    for c in cibles if cibles is not None else lire():
        for lo, hi in c["plages"]:
            if lo <= freq_hz <= hi and (largeur is None or hi - lo < largeur):
                meilleure, largeur = c["nom"], hi - lo
    return meilleure
