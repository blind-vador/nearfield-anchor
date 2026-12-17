"""Lecture bornee du flux d'un programme radio (rtl_sdr, rtl_fm...).

Une cle RTL-SDR peut cesser d'envoyer des echantillons sans que le
programme ne s'arrete : il attend la cle, et un read() ordinaire attend le
programme pour toujours (2026-10-03 : scanner bloque 8 h 30 sur la fenetre
LoRa 869,525 MHz, plus aucune ecoute, capteurs compris). lire() rend ce qui
est arrive, ou b"" si plus rien n'arrive pendant `silence_s` secondes.
"""
import os
import select
import time


def lire(stream, n, silence_s=5.0):
    """Jusqu'a n octets ; moins (ou b"") si le flux se tait silence_s secondes
    ou se ferme. Ne bloque jamais plus longtemps que silence_s d'affilee."""
    fd = stream.fileno()
    chunks, got = [], 0
    last = time.time()
    while got < n:
        ready, _, _ = select.select([fd], [], [], 0.5)
        if not ready:
            if time.time() - last >= silence_s:
                break
            continue
        data = os.read(fd, n - got)
        if not data:  # programme termine
            break
        chunks.append(data)
        got += len(data)
        last = time.time()
    return b"".join(chunks)


def fermer_groupe(groupe, ident):
    """Apres la fin du cycle, uniquement ses lecteurs radio encore presents."""
    import signal
    programmes = {"rtl_tcp", "rtl_power", "rtl_fm", "rtl_sdr", "rtl_433", "rtl_airband",
                  "dump1090", "dumpvdl2", "acarsdec", "dec406", "welle-cli"}

    def present(pid):
        try:
            if os.getsid(pid) != groupe or os.getpgid(pid) != groupe:
                return False
            with open(f"/proc/{pid}/comm") as f:
                return f.read().strip() in programmes
        except OSError:
            return False

    if groupe <= 1 or groupe == os.getpgrp():
        return
    restants = [int(n) for n in os.listdir("/proc") if n.isdigit() and present(int(n))]
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in restants:
            if present(pid):
                try:
                    os.kill(pid, sig)
                    print(f"[radio_watch] cle {ident}, lecteur residuel {pid} : {sig.name}", flush=True)
                except ProcessLookupError:
                    pass
        if sig == signal.SIGTERM and restants:
            fin = time.monotonic() + 4
            while time.monotonic() < fin and any(present(pid) for pid in restants):
                time.sleep(.1)


def arreter(proc, nom="programme radio", delai_s=5.0):
    """Arrete proprement un programme radio qui ecrit dans un tuyau (2026-10-07).
    Sans lecteur, le tuyau se remplit en quelques millisecondes : le programme
    reste bloque en ecriture, ne traite plus la demande d'arret, et il fallait
    le tuer en plein transfert USB -- le noyau reinitialisait alors la cle a
    l'ouverture suivante (toutes les ~27 min, au rythme des fenetres LoRa).
    On vide donc le tuyau pendant qu'il s'arrete ; tue seulement en dernier
    recours, et c'est dit. Rend True si l'arret a ete propre."""
    import subprocess
    if proc.poll() is None:
        proc.terminate()
    end = time.time() + delai_s
    try:  # stdout deja ferme cote parent (chaines rtl_fm | decodeur ou il est confie au decodeur)
        fd = proc.stdout.fileno() if proc.stdout and not proc.stdout.closed else None
    except (ValueError, OSError):
        fd = None
    while proc.poll() is None and time.time() < end and fd is not None:
        ready, _, _ = select.select([fd], [], [], 0.2)
        if ready:
            try:
                if not os.read(fd, 1 << 16):
                    break
            except BlockingIOError:
                continue
            except OSError:
                break
    try:
        proc.wait(timeout=max(0.1, end - time.time()))
        return True
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        print(f"[lecture_flux] {nom} ne s'arretait pas : tue (la cle sera reinitialisee)")
        _soupcon(nom, "tue en plein transfert")
        return False


def _soupcon(nom, detail, sur=False):
    """Un programme du dongle tue, ou qui n'a plus rien rendu : dongle_fige juge
    (2026-12-01 : ces indices restaient dans le journal, seul rtl_433 declenchait la
    reinitialisation, dix minutes plus tard)."""
    try:
        import dongle_fige
        dongle_fige.signaler(nom.split()[0], f"{nom} : {detail}", sur=sur)
    except Exception as exc:  # noqa: BLE001
        print(f"[lecture_flux] dongle fige : {exc!r}")


def executer(cmd, timeout, nom=None, **kwargs):
    """subprocess.run pour un programme du dongle (rtl_power...) : au-dela du delai,
    arret propre (SIGTERM, le temps de rendre la cle) au lieu du SIGKILL immediat de
    subprocess.run, et le dongle est signale (un balayage -1 qui ne finit pas, c'est
    une cle qui ne rend plus rien). Leve TimeoutExpired comme subprocess.run."""
    import subprocess
    nom = nom or cmd[0]
    kwargs.setdefault("stdout", subprocess.PIPE)
    kwargs.setdefault("stderr", subprocess.PIPE)
    capture = kwargs.pop("capture_output", False)
    if capture:
        kwargs["stdout"] = kwargs["stderr"] = subprocess.PIPE
    with subprocess.Popen(cmd, **kwargs) as proc:
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.communicate(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                print(f"[lecture_flux] {nom} ne s'arretait pas : tue")
            _soupcon(nom, f"bloque au-dela de {timeout} s", sur=True)
            raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
