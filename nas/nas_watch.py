import json
import os
import subprocess
import sys
import time

import audio_lock
import chemins
from speak import speak_cloud

# Surveille en continu les deux disques du NAS (nd1/nd2) pendant que le
# systeme tourne -- complementaire a nas_manager/nas.py, qui ne monte les
# disques qu'au demarrage (@reboot). Trouve en session (2026-08-30) : un
# disque peut se deconnecter puis se reconnecter EN COURS DE SESSION sans
# que le Pi ne redemarre -- nas.py ne s'execute alors plus jamais, et Linux
# attribue un nouveau nom de peripherique (/dev/sdc, /dev/sdd...) au disque
# reconnecte, laissant le point de montage colle sur l'ancien nom devenu
# fantome (erreur d'entree/sortie en lecture jusqu'au prochain redemarrage).
# Ce script detecte et corrige automatiquement, sans intervention manuelle.
#
# Montage par UUID (stable, ne depend jamais de l'ordre d'enumeration USB)
# plutot que par nom /dev/sdX -- elimine aussi le probleme historique
# d'inversion des disques evoque dans nas.py (plus besoin de la logique
# nd1.txt/nd2.txt, chaque disque va toujours a son point de montage prevu).

CHECK_INTERVAL_SEC = 30
CHECK_TIMEOUT_SEC = 5
WARNING_REMINDER_EVERY = 10  # ~5 min a 30s d'intervalle, pas a chaque cycle

# Disques a surveiller : defauts du Pi (deux disques), surchargeables par disques_nas.json
# (voir config/chemins.py) pour monter d'autres disques sans toucher au code.
DISKS = chemins.disques_nas()

RAPPEL_SEC = 15 * 60


def _son_erreur():
    try:
        import sons
        from sound_player import play_sound_effect
        chemin = sons.chemin("nas_injoignable")
        if chemin:
            play_sound_effect(chemin, label="nas_watch")
    except Exception as exc:
        print(f"[nas_watch] son : {exc!r}")


def _speak(text, repetitive=True):
    """Voix cloud (edge-tts) avec repli espeak automatique -- comme le
    reste du projet, plutot que l'espeak brut d'origine (2026-08-31,
    demande explicite). repetitive=True par defaut : toutes les phrases de
    ce watcher viennent d'un petit ensemble fini (2 disques x quelques
    etats possibles), jamais de texte vraiment libre."""
    lock = audio_lock.acquire()
    try:
        speak_cloud(text, repetitive=repetitive)
    finally:
        audio_lock.release(lock)


def _mount_is_healthy(mount_point):
    """Deux conditions distinctes : (1) quelque chose est reellement monte
    la (os.path.ismount) -- sans ca, "ls" reussit silencieusement sur un
    repertoire local vide et masque un demontage complet (trouve en testant
    ce script : un simple "umount" sans remontage n'etait jamais detecte) ;
    (2) la lecture reussit vraiment ("timeout" en prefixe pour eviter que le
    script ne reste bloque indefiniment si le montage est dans un etat fige
    -- meme esprit que le commentaire de l'utilisateur sur nas.py : "eviter
    que le pi ne se bloque")."""
    if not os.path.ismount(mount_point):
        return False
    try:
        result = subprocess.run(
            ["timeout", str(CHECK_TIMEOUT_SEC), "ls", mount_point],
            capture_output=True, timeout=CHECK_TIMEOUT_SEC + 2,
        )
        return result.returncode == 0
    except Exception:
        return False


def _disk_present(uuid):
    return os.path.exists(f"/dev/disk/by-uuid/{uuid}")


PORTS = os.path.expanduser("~/autopilot/nas_ports.json")
REVEIL_APRES = 4          # ~2 min : le disque n'est pas revenu seul
REVEIL_TOUS_LES = 10      # puis une impulsion toutes les ~5 min


def _charger_ports():
    try:
        with open(PORTS) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _sauver_ports(ports):
    try:
        tmp = PORTS + ".tmp"
        with open(tmp, "w") as f:
            json.dump(ports, f)
        os.replace(tmp, PORTS)
    except OSError as exc:
        print(f"[nas_watch] ports : {exc}")


def _port_usb(uuid):
    # Le lien sysfs 2-2.4 devient le port 2-2-port4. Rien sur le bus USB2.
    try:
        noeud = os.path.realpath(f"/dev/disk/by-uuid/{uuid}")
    except OSError:
        return None
    nom = os.path.basename(noeud)
    while nom and nom[-1].isdigit():
        nom = nom[:-1]
    if not nom:
        return None
    lien = os.path.realpath(f"/sys/class/block/{nom}")
    vu = None
    for morceau in lien.split("/"):
        # 2-2.4:1.0 est l interface, pas le peripherique.
        if ":" in morceau:
            continue
        if morceau[:1].isdigit() and morceau.count("-") == 1 and "." in morceau:
            vu = morceau
    if not vu:
        return None
    parent, _, numero = vu.rpartition(".")
    if not numero.isdigit() or not parent.startswith("2-"):
        return None
    return f"{parent}-port{numero}"


def _reveiller(port):
    if not port or not str(port).startswith("2-"):
        print(f"[nas_watch] reveil refuse : {port}")
        return False
    try:
        result = subprocess.run(
            ["sudo", "-n", "/usr/local/sbin/usb-repare", "port-reveil", port],
            capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"[nas_watch] reveil {port} : {exc!r}")
        return False
    if result.returncode != 0:
        print(f"[nas_watch] reveil {port} : {result.stderr.strip()}")
        return False
    print(f"[nas_watch] reveil {port} : impulsion envoyee")
    return True


FSCK_TIMEOUT_SEC = 1200  # e2fsck -p : borne haute (gros disque possible), non bloquant


def _try_mount(disk):
    """Monte le disque par UUID avec errors=remount-ro : en cas d'erreur
    d'E/S, ext4 bascule en lecture seule (protecteur) au lieu de continuer a
    ecrire sur un support defaillant. Rend (True, None) si monte ET lisible,
    sinon (False, message)."""
    result = subprocess.run(
        ["sudo", "-n", "/usr/bin/mount", "-o", "errors=remount-ro",
         f"UUID={disk['uuid']}", disk["mount_point"]],
        capture_output=True, timeout=15,
    )
    if result.returncode != 0:
        return False, result.stderr.decode(errors="replace").strip()
    if not _mount_is_healthy(disk["mount_point"]):
        return False, "monte mais lecture impossible"
    return True, None


def _fsck(disk):
    """Verification/reparation SANS interaction (e2fsck -p), a n'appeler que le
    disque DEMONTE (e2fsck refuse de lui-meme un FS monte). -p ne corrige que
    ce qui est sur ; tout ce qui exigerait une decision humaine sort en code
    >= 4 sans rien casser -> on ne monte alors pas un FS douteux et on previent
    a la voix. Codes : 0 rien, 1/2 corrige (ok pour un disque de donnees),
    >= 4 erreurs non corrigees."""
    dev = f"/dev/disk/by-uuid/{disk['uuid']}"
    try:
        result = subprocess.run(
            ["sudo", "-n", "/usr/sbin/e2fsck", "-p", dev],
            capture_output=True, timeout=FSCK_TIMEOUT_SEC,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"e2fsck interrompu : {exc!r}"
    if result.returncode >= 4:
        detail = result.stdout.decode(errors="replace").strip().replace("\n", " ")
        return False, f"e2fsck code {result.returncode} : {detail}"
    return True, result.returncode


def _remount(disk):
    subprocess.run(
        ["sudo", "-n", "/usr/bin/umount", "-l", disk["mount_point"]],
        capture_output=True, timeout=15,
    )
    ok, err = _try_mount(disk)
    if ok:
        return True, None
    # Montage echoue alors que le disque est present : souvent un FS laisse
    # sale par un arrachage USB en pleine ecriture. Reparation automatique
    # (preen), puis une seule nouvelle tentative de montage -- sinon on
    # risquerait une boucle de montages sur un FS qui exige un fsck.
    if _disk_present(disk["uuid"]):
        print(f"[nas_watch] {disk['mount_point']} : montage KO ({err}) -- e2fsck -p")
        fsck_ok, fsck_info = _fsck(disk)
        if not fsck_ok:
            return False, f"{err} ; {fsck_info}"
        print(f"[nas_watch] {disk['mount_point']} : e2fsck ok (code {fsck_info}), nouvelle tentative")
        ok, err = _try_mount(disk)
        if ok:
            return True, None
    return False, err


def _startup_announcement():
    """Annonce au demarrage quels disques sont trouves -- l'ancien nas.py
    le faisait toujours ("2 disques trouves, disque de sauvegarde en
    ligne..."), mais nas_watch.py, lui, ne parle que sur les CHANGEMENTS
    d'etat (voir la boucle de main()) : si les deux disques sont deja
    sains au lancement, il ne dit alors jamais rien. Signale comme "pas
    normal" par l'utilisateur en preparant le depot git (2026-08-31) --
    corrige ici en reutilisant _mount_is_healthy()/_disk_present(), sans
    nouvelle logique de montage."""
    healthy_count = 0
    parts = []
    for disk in DISKS:
        if _mount_is_healthy(disk["mount_point"]):
            healthy_count += 1
            parts.append(f"{disk['label']} en ligne")
        elif _disk_present(disk["uuid"]):
            parts.append(f"{disk['label']} present mais pas monte")
        else:
            parts.append(f"{disk['label']} introuvable")
    plural = "s" if healthy_count != 1 else ""
    summary = f"{healthy_count} disque{plural} sur {len(DISKS)} en ligne. " + ", ".join(parts) + "."
    print(f"[nas_watch] etat au demarrage : {summary}")
    _speak(summary)


def main():
    print("[nas_watch] demarrage de la surveillance des disques NAS")
    _startup_announcement()
    fail_streak = {disk["mount_point"]: 0 for disk in DISKS}
    ports = _charger_ports()

    while True:
        for disk in DISKS:
            mount_point = disk["mount_point"]
            if _mount_is_healthy(mount_point):
                port = _port_usb(disk["uuid"])
                if port and ports.get(disk["uuid"]) != port:
                    ports[disk["uuid"]] = port
                    _sauver_ports(ports)
                    print(f"[nas_watch] {mount_point} sur {port}")
                if fail_streak[mount_point] > 0:
                    print(f"[nas_watch] {mount_point} de nouveau sain")
                fail_streak[mount_point] = 0
                continue

            if not _disk_present(disk["uuid"]):
                fail_streak[mount_point] += 1
                print(f"[nas_watch] {mount_point} : disque absent (UUID introuvable)")
                if fail_streak[mount_point] == 1:
                    # alarme redite de temps en temps tant que le disque manque, jusqu'au "compris" (2026-10-24)
                    import alarmes
                    alarmes.declencher("nas_injoignable", f"Attention, {disk['label']} introuvable. Vérifie la connexion.",
                                       rappel_sec=RAPPEL_SEC,
                                       encore=lambda mp=mount_point: not _mount_is_healthy(mp))
                n = fail_streak[mount_point]
                if n == REVEIL_APRES or (n > REVEIL_APRES and n % REVEIL_TOUS_LES == 0):
                    _reveiller(ports.get(disk["uuid"]))
                continue

            print(f"[nas_watch] {mount_point} en erreur -- tentative de remontage automatique")
            ok, error = _remount(disk)
            if ok:
                print(f"[nas_watch] {mount_point} remonte avec succes")
                _speak(f"{disk['label']} reconnecté, remontage automatique réussi.")
                fail_streak[mount_point] = 0
            else:
                fail_streak[mount_point] += 1
                print(f"[nas_watch] echec du remontage de {mount_point} : {error}")
                if fail_streak[mount_point] == 1 or fail_streak[mount_point] % WARNING_REMINDER_EVERY == 0:
                    _speak(f"Attention, échec du remontage automatique du {disk['label']}.")

        time.sleep(CHECK_INTERVAL_SEC)


if __name__ == "__main__":
    main()
