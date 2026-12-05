"""Decouverte du Pi par mDNS (bridge/decouverte.py, assistant d'installation des compagnes, 2026-12-04).

On verifie, sans reseau :
  - une reponse d'Avahi pour _nearfield._tcp (PTR, SRV, TXT, A, noms compresses) donne le Pi, son
    port v2, le partage et le dossier du pont annonces ;
  - un Pi qui n'annonce que Samba est retenu seulement si son port v2 repond ;
  - une question (pas une reponse) et un paquet tronque ne donnent rien ;
  - l'annonce posee sur le Pi (nas/nearfield.avahi.service) est du XML valide, au bon port.
"""
import os
import struct
import sys
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RACINE, "bridge"))
import decouverte as d  # noqa: E402


def _nom(nom):
    return b"".join(bytes([len(p)]) + p.encode() for p in nom.split(".")) + b"\0"


def _rr(nom_octets, rtype, rdata):
    return nom_octets + struct.pack("!HHIH", rtype, 0x8001, 120, len(rdata)) + rdata


def reponse(service, instance, hote, ip, port, txt=None, sans_a=False):
    """Reponse comme celle d'Avahi : instance et hote ecrits en entier, puis compression du service."""
    entete_len = 12
    q = _nom(service) + struct.pack("!HH", d.T_PTR, 1)
    ptr_service = struct.pack("!H", 0xC000 | entete_len)  # pointe sur le nom de la question
    inst_label = bytes([len(instance)]) + instance.encode() + ptr_service
    rrs = [_rr(ptr_service, d.T_PTR, inst_label)]
    rrs.append(_rr(inst_label, d.T_SRV, struct.pack("!HHH", 0, 0, port) + _nom(hote)))
    if txt is not None:
        rrs.append(_rr(inst_label, d.T_TXT, b"".join(bytes([len(t)]) + t.encode() for t in txt)))
    if not sans_a:
        rrs.append(_rr(_nom(hote), d.T_A, bytes(int(x) for x in ip.split("."))))
    entete = struct.pack("!HHHHHH", 0, 0x8400, 1, len(rrs), 0, 0)
    return entete + q + b"".join(rrs)


class Analyse(unittest.TestCase):
    def test_reponse_nearfield(self):
        msg = reponse(d.NEARFIELD, "nearfield anchor (pi)", "pi.local", "192.168.1.17", 47812,
                      ["v=2", "partage=server", "dossier=server/nearfield-anchor-bridge"])
        recs = d.analyser(msg)
        types = {t for _n, t, _v in recs}
        self.assertEqual(types, {d.T_PTR, d.T_SRV, d.T_TXT, d.T_A})
        self.assertIn(("nearfield anchor (pi)._nearfield._tcp.local", d.T_SRV, (47812, "pi.local")), recs)
        self.assertIn(("pi.local", d.T_A, "192.168.1.17"), recs)

    def test_question_ou_tronque(self):
        self.assertEqual(d.analyser(d._requete(d.NEARFIELD)), [])
        msg = reponse(d.NEARFIELD, "x", "pi.local", "10.0.0.2", 47812, ["v=2"])
        with self.assertRaises((ValueError, struct.error, IndexError)):
            d.analyser(msg[:-7])


class Chercher(unittest.TestCase):
    def _avec(self, paquets, port_ouvert):
        recus = [("192.168.1.17", d.analyser(p)) for p in paquets]
        with mock.patch.object(d, "interroger", return_value=recus), \
                mock.patch.object(d, "_port_ouvert", return_value=port_ouvert), \
                mock.patch.object(d, "_adresse", return_value=None):
            return d.chercher(duree=0)

    def test_annonce_nearfield(self):
        vus = self._avec([reponse(d.NEARFIELD, "nearfield anchor (pi)", "pi.local", "192.168.1.17", 47900,
                                  ["partage=nas", "dossier=a/b"])], port_ouvert=False)
        self.assertEqual(vus, [{"nom": "pi", "hote": "pi.local", "ip": "192.168.1.17", "port": 47900,
                                "partage": "nas", "dossier": "a/b", "annonce": "nearfield"}])

    def test_samba_seul(self):
        p = reponse(d.SMB, "pi", "pi.local", "192.168.1.17", 445, sans_a=True)
        self.assertEqual([v["annonce"] for v in self._avec([p], port_ouvert=True)], ["smb"])
        self.assertEqual(self._avec([p], port_ouvert=False), [])  # un NAS quelconque n'est pas un Pi nearfield

    def test_nearfield_prime_sur_samba(self):
        vus = self._avec([reponse(d.SMB, "pi", "pi.local", "192.168.1.17", 445),
                          reponse(d.NEARFIELD, "nf", "pi.local", "192.168.1.17", 47812, ["v=2"])], True)
        self.assertEqual([v["annonce"] for v in vus], ["nearfield"])


class AnnonceDuPi(unittest.TestCase):
    def test_xml(self):
        racine = ET.parse(os.path.join(RACINE, "nas", "nearfield.avahi.service")).getroot()
        service = racine.find("service")
        self.assertEqual(service.findtext("type"), "_nearfield._tcp")
        self.assertEqual(int(service.findtext("port")), d.PORT_V2)
        txt = dict(t.text.split("=", 1) for t in service.findall("txt-record"))
        self.assertEqual((txt["partage"], txt["dossier"]), (d.PARTAGE, d.DOSSIER))


if __name__ == "__main__":
    unittest.main()
