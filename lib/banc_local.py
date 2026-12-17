"""Le banc de demodulation quand aucune compagne n'est reliee (2026-11-05).

Meme code qu'au Mac (bridge/banc_demod), meme resultat : un son par modulation,
la preuve mesuree sur l'IQ, et le discriminateur 48 kHz qui part aux tickets, ou
le Pi passe alors lui-meme les decodeurs numeriques. Sans ca, la premiere
modulation qui ouvrait arretait les autres et le reste etait perdu."""
import recepteurs  # cle radio de chaque role (2026-12-12)
import os
import subprocess
import tempfile
import time

TAUX = 256_000
BLOC = 65_536
SILENCE_FIN_SEC = 3.0
DONGLE_MUET_SEC = 5.0   # plus aucun echantillon du dongle pendant ce temps : on arrete


def ecouter(freq_hz, gain, sonde_sec, max_sec):
    """Rend le meme dict que la compagne, ou {"ok": False, "erreur": ...}. Le
    dossier a effacer est dans "_tmp"."""
    import banc_demod
    tmp = tempfile.mkdtemp(prefix="numerique_pi_")
    try:
        proc = subprocess.Popen(["rtl_sdr", *recepteurs.d(), "-f", str(int(freq_hz + TAUX // 4)), "-s", str(TAUX), "-g", str(gain), "-"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError as exc:
        return {"ok": False, "erreur": f"rtl_sdr : {exc!r}", "_tmp": tmp}
    from lecture_flux import arreter, lire
    banc = banc_demod.Banc(TAUX, -(TAUX // 4))
    debut = dernier = time.time()
    recu, muet = 0, False
    try:
        while True:
            # Lecture bornee (2026-12-01) : un read() ordinaire attendait le dongle
            # pour toujours. Le 29/11 a 9 h 20, la cle s'est figee pendant une
            # ecoute aviation : rtl_sdr ouvert, rien ne venait, et toute la veille
            # radio est restee muette deux jours sans le dire.
            octets = lire(proc.stdout, BLOC, silence_s=DONGLE_MUET_SEC)
            if not octets:
                muet = proc.poll() is None
                break
            recu += len(octets)
            banc.ajouter(octets)
            maintenant = time.time()
            if banc.actif:
                dernier = maintenant
            if maintenant - debut >= max_sec:
                break
            if maintenant - debut >= sonde_sec and maintenant - dernier >= SILENCE_FIN_SEC:
                break
    finally:
        arreter(proc, "rtl_sdr (banc du Pi)")
    if muet:
        # Le dongle ne rend plus rien alors que rtl_sdr tourne : figé. Plus rien ne
        # le tient ouvert, on peut le reinitialiser (lib/dongle_fige.py).
        try:
            import dongle_fige
            dongle_fige.signaler("rtl_sdr", f"banc du Pi : plus d'echantillons apres {recu} octets",
                                 sur=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[banc_local] dongle fige : {exc!r}")
    sons = banc.ecrire(tmp)
    if not sons:
        return {"ok": False, "erreur": "aucun IQ recu du dongle" + (" (dongle muet)" if muet else ""), "_tmp": tmp}
    mods, raison, mesures, tranches = banc.preuve()
    flux = os.path.join(tmp, "flux.wav")
    return {"ok": True, "machine": "le Pi", "banc": sons, "flux_wav": flux if banc.ecrire_flux(flux) else None,
            "banc_preuve": {"modulations": mods, "raison": raison, "mesures": mesures, "tranches": tranches,
                            "emission": banc.emission},
            "duree": round(time.time() - debut, 1), "_tmp": tmp}


def verifier_numerique(res):
    """Tester le discriminateur de la meme capture avant toute ouverture FM locale."""
    import juges_radio
    import numerique_vus
    flux = res.get("flux_wav")
    if not flux:
        return
    verdict, voix = juges_radio.juger("-fa", flux, voix=os.path.join(res["_tmp"], "auto.wav"),
                                      timeout=12)
    propres, total = verdict["propres"], verdict["total"]
    confirme = numerique_vus.prouve(propres, total) or verdict["propose"]
    res.update(preuve=verdict, numerique_confirme=confirme, protocole=verdict["protocole"],
               chiffre=bool(confirme and verdict["chiffre"]),
               digital_actif=confirme or (total >= 15 and total >= 1.3 * max(1, juges_radio.duree_wav(flux))),
               sync_hits=total)
    if verdict["propose"] and voix:
        res["rendus"] = [dict(mode="-fa", protocole=verdict["protocole"], confirme=True,
                               hits=total, chiffre=False, voix=True, wav=voix)]
