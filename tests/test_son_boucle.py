"""Boucle sonore demandee par un logiciel installe (son_boucle) : morceaux verifies, jouer, arreter."""
import base64
import io
import os
import struct
import sys
import unittest
import wave
from unittest import mock

ICI = os.path.dirname(os.path.abspath(__file__))
for d in ("lib", "watchers", "tools", "config", "bridge"):
    sys.path.insert(0, os.path.join(ICI, "..", d))

import extensions  # noqa: E402


def wav(secondes=0.2, taux=16000, canaux=1, largeur=2):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(canaux)
        w.setsampwidth(largeur)
        w.setframerate(taux)
        w.writeframes(b"\0" * int(secondes * taux) * canaux * largeur)
    return base64.b64encode(b.getvalue()).decode()


class Cx:
    id = "ext-essai"


class SonBoucle(unittest.TestCase):
    def setUp(self):
        extensions._boucles.clear()
        self.p = mock.patch.object(extensions._Boucle, "demarrer")
        self.demarrer = self.p.start()

    def tearDown(self):
        self.p.stop()

    def req(self, **kw):
        return extensions.son_boucle(Cx(), dict({"cle": "frappe"}, **kw))

    def test_morceaux_puis_jouer(self):
        self.assertEqual(self.req(action="morceau", n=0, wav=wav())["morceaux"], 1)
        self.assertEqual(self.req(action="morceau", n=1, wav=wav())["morceaux"], 2)
        r = self.req(action="jouer", volume=0.3, pause_min_ms=50, pause_max_ms=600)
        self.assertTrue(r["joue"])
        self.demarrer.assert_called_once()
        b = extensions._boucles[("ext-essai", "frappe")]
        self.assertEqual((b.volume, b.pauses), (0.3, (0.05, 0.6)))
        self.assertTrue(self.req(action="arreter")["arrete"])
        self.assertTrue(b.fini.is_set())

    def test_refus(self):
        with self.assertRaises(extensions.Refus):
            self.req(action="jouer")                                   # aucun morceau
        for mauvais in (wav(canaux=2), wav(largeur=1), wav(taux=4000), wav(secondes=11), "pas du base64!"):
            with self.assertRaises(extensions.Refus):
                self.req(action="morceau", n=0, wav=mauvais)
        self.req(action="morceau", n=0, wav=wav())
        with self.assertRaises(extensions.Refus):
            self.req(action="morceau", n=1, wav=wav(taux=22050))        # meme taux pour tous
        with self.assertRaises(extensions.Refus):
            self.req(action="morceau", n=16, wav=wav())
        with self.assertRaises(extensions.Refus):
            self.req(action="jouer", volume=2)
        with self.assertRaises(extensions.Refus):
            self.req(action="jouer", pause_min_ms=900, pause_max_ms=100)
        with self.assertRaises(extensions.Refus):
            extensions.son_boucle(Cx(), {"cle": "../x", "action": "arreter"})
        with self.assertRaises(extensions.Refus):
            self.req(action="autre")

    def test_cloisonne_par_extension(self):
        self.req(action="morceau", n=0, wav=wav())
        class Autre:
            id = "ext-autre"
        with self.assertRaises(extensions.Refus):
            extensions.son_boucle(Autre(), {"cle": "frappe", "action": "jouer"})


if __name__ == "__main__":
    unittest.main()
