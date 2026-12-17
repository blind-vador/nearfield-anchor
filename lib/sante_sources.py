"""Fraîcheur des sources indépendamment du statut systemd."""
import json
import os
import time
from pathlib import Path
import chemins


def _path(source):
    return Path(chemins.base("source_" + source + ".json"))


def _lire(source):
    try:
        etat = json.loads(_path(source).read_text())
        return etat if isinstance(etat, dict) else {}
    except (OSError, ValueError):
        return {}


def noter(source, ok):
    etat = _lire(source)
    now = time.time()
    if ok:
        etat = {"succes": now}
    else:
        etat.setdefault("panne", now)
    etat["essai"] = now
    path = _path(source)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(etat))
        tmp.replace(path)
    except OSError as exc:
        print(f"[sante_sources] {source} : {exc}")


def problemes():
    now = time.time()
    for source, nom, limite in (("crues", "Vigicrues", 5400), ("meteo", "Prévision locale", 1800)):
        etat = _lire(source)
        essai = etat.get("essai")
        if not isinstance(essai, (int, float)):
            continue
        if now - essai > limite:
            yield f"{nom}, aucun contrôle depuis {int((now-essai)/60)} minutes"
        elif "panne" in etat:
            yield f"{nom}, données indisponibles ou incomplètes"
