"""Calculs sur du PCM 16 bits signé, petit-boutiste (2026-12-19).

Python 3.13 a retiré le module `audioop` : sur le PC (Python 3.13), le pont ne lisait plus les
voix stéréo (« tetra voix illisible », « numerique_rendu_fx illisible ») ni le niveau des rendus.
Ce module prend `audioop` quand il existe (Pi en 3.11, Mac) et le remplace sinon, sans rien à
télécharger : `array` du langage, mêmes résultats qu'audioop pour ce dont le pont se sert."""
import array
import math
import sys

try:
    import audioop as _audioop  # noqa: F401  (retiré en 3.13)
except ImportError:
    _audioop = None


def _echantillons(data):
    a = array.array("h")
    a.frombytes(bytes(data[: len(data) - len(data) % 2]))
    if sys.byteorder == "big":
        a.byteswap()
    return a


def _octets(a):
    if sys.byteorder == "big":
        a = array.array("h", a)
        a.byteswap()
    return a.tobytes()


def rms(data, largeur=2):
    """Racine de la moyenne des carrés, entière (comme audioop.rms)."""
    if _audioop is not None:
        return _audioop.rms(data, largeur)
    if largeur != 2:
        raise ValueError("seul le PCM 16 bits est pris en charge")
    a = _echantillons(data)
    if not a:
        return 0
    return int(math.sqrt(sum(x * x for x in a) / len(a)))


def tomono(data, largeur=2, gauche=0.5, droite=0.5):
    """Stéréo entrelacé vers mono : gauche*G + droite*D, écrêté (comme audioop.tomono)."""
    if _audioop is not None:
        return _audioop.tomono(data, largeur, gauche, droite)
    if largeur != 2:
        raise ValueError("seul le PCM 16 bits est pris en charge")
    a = _echantillons(data[: len(data) - len(data) % 4])
    sortie = array.array("h", (int(math.floor(max(-32768.0, min(32767.0, g * gauche + d * droite))))
                               for g, d in zip(a[0::2], a[1::2])))
    return _octets(sortie)
