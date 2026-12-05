"""Trouver le Pi nearfield et son NAS sur le reseau local (mDNS), sans module externe.

Le Pi annonce `_nearfield._tcp` (nas/nearfield.avahi.service : port v2, partage, dossier du pont) ;
un Pi plus ancien n'annonce que son partage Samba (`_smb._tcp`, « multicast dns register » de
nas/smb.conf) : on le reconnait alors a son port v2 ouvert (47812).

Ce n'est qu'une PROPOSITION : n'importe quelle machine du reseau peut s'annoncer. La confiance vient
de l'appairage (code a six chiffres tape sur le clavier du Pi), jamais de la decouverte.

    python decouverte.py        # liste ce qui repond (Mac, Windows, Linux)
"""
import socket
import struct
import time

GROUPE = ("224.0.0.251", 5353)
NEARFIELD = "_nearfield._tcp.local"
SMB = "_smb._tcp.local"
PORT_V2 = 47812
PARTAGE = "server"                       # nas/smb.conf : [server] = /media/nas/nd1
DOSSIER = "server/nearfield-anchor-bridge"  # sous le partage

T_A, T_PTR, T_TXT, T_AAAA, T_SRV = 1, 12, 16, 28, 33


def _question(nom, qtype):
    corps = b"".join(bytes([len(p)]) + p.encode() for p in nom.split(".") if p) + b"\0"
    return corps + struct.pack("!HH", qtype, 1)


def _requete(*noms):
    entete = struct.pack("!HHHHHH", 0, 0, len(noms), 0, 0, 0)
    return entete + b"".join(_question(n, T_PTR) for n in noms)


def _nom(msg, pos, profondeur=0):
    """Nom DNS (avec compression) ; rend (nom, position apres le nom)."""
    parties, fin = [], None
    while True:
        if pos >= len(msg) or profondeur > 20:
            raise ValueError("nom tronque")
        n = msg[pos]
        if n == 0:
            pos += 1
            break
        if n & 0xC0 == 0xC0:
            cible = struct.unpack("!H", msg[pos:pos + 2])[0] & 0x3FFF
            if fin is None:
                fin = pos + 2
            pos, profondeur = cible, profondeur + 1
            continue
        parties.append(msg[pos + 1:pos + 1 + n].decode("utf-8", "replace"))
        pos += 1 + n
    return ".".join(parties), (fin if fin is not None else pos)


def analyser(msg):
    """Enregistrements d'une reponse mDNS : liste de (nom, type, donnee)."""
    if len(msg) < 12:
        return []
    _id, drapeaux, nq, nr, na, nx = struct.unpack("!HHHHHH", msg[:12])
    if not drapeaux & 0x8000:  # une question, pas une reponse
        return []
    pos = 12
    for _ in range(nq):
        _n, pos = _nom(msg, pos)
        pos += 4
    sortie = []
    for _ in range(nr + na + nx):
        nom, pos = _nom(msg, pos)
        rtype, _classe, _ttl, longueur = struct.unpack("!HHIH", msg[pos:pos + 10])
        pos += 10
        donnees = msg[pos:pos + longueur]
        if rtype == T_PTR:
            valeur = _nom(msg, pos)[0]
        elif rtype == T_SRV:
            _prio, _poids, port = struct.unpack("!HHH", donnees[:6])
            valeur = (port, _nom(msg, pos + 6)[0])
        elif rtype == T_TXT:
            valeur, i = {}, 0
            while i < len(donnees):
                n = donnees[i]
                cle, _, val = donnees[i + 1:i + 1 + n].decode("utf-8", "replace").partition("=")
                if cle:
                    valeur[cle.lower()] = val
                i += 1 + n
        elif rtype == T_A and longueur == 4:
            valeur = socket.inet_ntoa(donnees)
        else:
            valeur = None
        if valeur is not None:
            sortie.append((nom.lower().rstrip("."), rtype, valeur))
        pos += longueur
    return sortie


def interroger(noms=(NEARFIELD, SMB), duree=2.5):
    """Envoie la question sur le reseau local et rassemble les enregistrements recus.

    Port source quelconque (« legacy unicast ») : les repondeurs repondent directement a ce port,
    ce qui marche a cote du repondeur mDNS du systeme (Bonjour, Windows, Avahi) qui tient le 5353."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        s.bind(("", 0))
        s.settimeout(0.3)
        requete = _requete(*noms)
        recus, fin, envois = [], time.time() + duree, 0
        while time.time() < fin:
            if envois < 2 and time.time() > fin - duree + envois * 1.0:
                try:
                    s.sendto(requete, GROUPE)
                except OSError:
                    pass
                envois += 1
            try:
                msg, (ip, _port) = s.recvfrom(9000)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                recus.append((ip, analyser(msg)))
            except (ValueError, struct.error, IndexError):
                continue
        return recus
    finally:
        s.close()


def _port_ouvert(hote, port, delai=1.0):
    try:
        with socket.create_connection((hote, port), timeout=delai):
            return True
    except OSError:
        return False


def _adresse(hote):
    try:
        return socket.getaddrinfo(hote, None, socket.AF_INET)[0][4][0]
    except (OSError, IndexError):
        return None


def chercher(duree=2.5):
    """Pi nearfield vus sur le reseau : liste de dicts
    {nom, hote, ip, port, partage, dossier, annonce} ; annonce = "nearfield" (annonce propre) ou
    "smb" (seulement le partage Samba, port v2 verifie ouvert)."""
    enregistrements, source = [], {}
    for ip, recs in interroger(duree=duree):
        for r in recs:
            enregistrements.append(r)
            source.setdefault(r[0], ip)
    instances = {}  # nom d'instance -> type de service
    for nom, t, v in enregistrements:
        if t == T_PTR and nom in (NEARFIELD, SMB):
            instances[v.lower().rstrip(".")] = nom
    srv = {n: v for n, t, v in enregistrements if t == T_SRV}
    txt = {n: v for n, t, v in enregistrements if t == T_TXT}
    a = {n: v for n, t, v in enregistrements if t == T_A}

    trouves = {}
    for inst, service in sorted(instances.items(), key=lambda x: x[1] != NEARFIELD):
        port, cible = srv.get(inst, (None, None))
        hote = (cible or "").rstrip(".")
        if not hote:
            continue
        ip = a.get(hote.lower()) or _adresse(hote) or source.get(inst)
        cle = hote.lower()
        if cle in trouves:
            continue
        if service == NEARFIELD:
            t = txt.get(inst, {})
            trouves[cle] = {"nom": hote.split(".")[0], "hote": hote, "ip": ip, "port": port or PORT_V2,
                            "partage": t.get("partage") or PARTAGE, "dossier": t.get("dossier") or DOSSIER,
                            "annonce": "nearfield"}
        elif _port_ouvert(ip or hote, PORT_V2):
            trouves[cle] = {"nom": hote.split(".")[0], "hote": hote, "ip": ip, "port": PORT_V2,
                            "partage": PARTAGE, "dossier": DOSSIER, "annonce": "smb"}
    return list(trouves.values())


def essayer_nom(hote):
    """Un nom tape par la personne (« deepspace9 » ou « deepspace9.local ») : le meme dict, ou None."""
    hote = hote.strip()
    if hote and "." not in hote:
        hote += ".local"
    ip = _adresse(hote)
    if not ip:
        return None
    return {"nom": hote.split(".")[0], "hote": hote, "ip": ip, "port": PORT_V2, "partage": PARTAGE,
            "dossier": DOSSIER, "annonce": "nom" if _port_ouvert(ip, PORT_V2) else "nom-sans-pont"}


if __name__ == "__main__":
    vus = chercher()
    if not vus:
        print("Aucun Pi nearfield annoncé sur ce réseau.")
    for p in vus:
        print("%s\t%s\t%s\tport %s\t\\\\%s\\%s (%s)" % (p["nom"], p["hote"], p["ip"], p["port"], p["hote"],
                                                    p["partage"], p["annonce"]))
