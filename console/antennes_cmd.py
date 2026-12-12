"""Commande "antennes" (2026-12-12) : les cles radio branchees, leur antenne et
leur role (lib/recepteurs.py).

Une cle par ligne, dite a l'ouverture puis a chaque fleche :
  "Nooelec NESDR SMArt v5, discone : balayage, confirmé. Entend le mieux : ..."
  Haut / Bas   cle precedente / suivante
  b            cette cle fait le balayage (l'autre le quitte)
  c            cette cle ecoute les capteurs en continu (de nouveau : les rend au cycle)
  v            valide les roles proposes apres la mesure
  m            refait la mesure de cette cle (le scanner la fait entre deux fenetres)
  n            nomme l'antenne de cette cle (ex. "discone", "petite antenne")
  i            le detail de la derniere mesure
  F1           les touches ; Echap : fin
"antennes valide" et "antennes mesure" font la meme chose sans ouvrir la liste.
Les changements valent au cycle suivant du scanner.
"""
import os
import sys

sys.path[:0] = [os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), d)
                for d in ("lib", "config")]

import conseils  # noqa: E402
import keys  # noqa: E402
import matcher  # noqa: E402
import recepteurs  # noqa: E402
from phrases import dire, nombre  # noqa: E402

UP, DOWN = "\x1b[A", "\x1b[B"
ESC = "\x1b"
MOTS_VALIDER = {"valide", "valider", "confirme", "confirmer", "accepte", "accepter"}
MOTS_MESURE = {"mesure", "mesurer", "remesure", "remesurer"}
ETATS = {"a_mesurer": "recepteurs.etat_a_mesurer", "mesuree": "recepteurs.etat_a_mesurer",
         "propose": "recepteurs.etat_propose", "confirme": "recepteurs.etat_confirme"}


def lignes_cles(cles=None, data=None):
    """[(serie, presente)] : les cles branchees d'abord (ordre USB), puis les connues absentes."""
    cles = recepteurs.detecter() if cles is None else cles
    data = recepteurs.lire() if data is None else data
    presentes = [c["serie"] for c in cles]
    absentes = [s for s in data.get("cles", {}) if s not in presentes]
    return [(s, True) for s in presentes] + [(s, False) for s in absentes]


def ligne(serie, presente, data, aff):
    """La phrase d'une cle."""
    fiche = data.get("cles", {}).get(serie, {})
    nom = recepteurs.nom_parle(serie, fiche)
    if not presente:
        return dire("recepteurs.ligne_absente", nom=nom)
    roles = [recepteurs.ROLES_DITS[r] for r in recepteurs.ROLES if aff.get(r) == serie
             and (r == "balayage" or recepteurs.dediee(r, aff))]
    texte = dire("recepteurs.ligne", nom=nom, roles=", ".join(roles) or dire("recepteurs.aucun_role"),
                 etat=dire("recepteurs.etat_confirme" if fiche.get("choix")
                           else ETATS.get(fiche.get("etat"), "recepteurs.etat_a_mesurer")))
    meilleures = (fiche.get("proposition") or {}).get("meilleures")
    if meilleures:
        texte += " " + dire("recepteurs.meilleures", bandes=", ".join(meilleures))
    return texte


def detail(serie, data):
    p = data.get("cles", {}).get(serie, {}).get("profil")
    if not p:
        return dire("recepteurs.pas_de_mesure")
    au_dessus = [b["dit"] for b in p.get("bandes", {}).values() if b.get("ecart", 0) > 0]
    return dire("recepteurs.detail",
                stations=nombre(p.get("stations_fm") or 0, "station"),
                trames=nombre(p.get("trames") or 0, "trame"),
                capteurs=nombre(p.get("capteurs") or 0, "capteur"),
                bandes=nombre(len(au_dessus), "bande"))


def _etat():
    data = recepteurs.lire()
    cles = recepteurs.detecter()
    aff = recepteurs.affectation([c["serie"] for c in cles], data)
    return data, lignes_cles(cles, data), aff


def run(line_typed, key_source, say, out, read_line=None):
    mots = set(matcher.normalize(line_typed).split())
    if mots & MOTS_VALIDER:
        n = recepteurs.confirmer_proposition()
        return dire("recepteurs.valides", n=nombre(n, "clé")) if n else dire("recepteurs.rien_a_valider")
    if mots & MOTS_MESURE:
        recepteurs.remesurer()
        return dire("recepteurs.mesure_demandee")
    data, liste, aff = _etat()
    if not liste:
        return dire("recepteurs.aucune_cle")
    i = 0
    titre = dire("recepteurs.titre", n=nombre(sum(1 for _, p in liste if p), "clé radio"))
    texte = titre + " " + ligne(*liste[0], data, aff)
    out(texte + "\n")
    say(texte)
    for key in key_source:
        if key == keys.WAKE:
            continue
        if key == ESC:
            return dire("recepteurs.fin")
        serie, presente = liste[i]
        if conseils.is_help(key):
            texte = dire("recepteurs.touches")
        elif key in (UP, DOWN):
            j = i + (-1 if key == UP else 1)
            if 0 <= j < len(liste):
                i = j
                texte = ligne(*liste[i], data, aff)
            else:
                texte = (dire("commun.debut_liste") if j < 0 else dire("commun.fin_liste")) + " " + ligne(*liste[i], data, aff)
        elif key in ("i", "I"):
            texte = detail(serie, data)
        elif key in ("b", "B", "c", "C") and not presente:
            texte = dire("recepteurs.absente_pas_de_role")
        elif key in ("b", "B"):
            roles = [r for r in (data["cles"].get(serie, {}).get("roles") or []) if r != "capteurs"] + ["balayage"]
            recepteurs.changer_roles(serie, roles)
            data, liste, aff = _etat()
            texte = dire("recepteurs.role_donne", role=recepteurs.ROLES_DITS["balayage"]) + " " + ligne(serie, True, data, aff)
        elif key in ("c", "C"):
            actuels = data["cles"].get(serie, {}).get("roles") or []
            if "capteurs" in actuels:
                recepteurs.changer_roles(serie, [r for r in actuels if r != "capteurs"])
                texte = dire("recepteurs.capteurs_rendus")
            else:
                recepteurs.changer_roles(serie, [r for r in actuels if r != "balayage"] + ["capteurs"])
                texte = dire("recepteurs.role_donne", role=recepteurs.ROLES_DITS["capteurs"])
            data, liste, aff = _etat()
            texte += " " + ligne(serie, True, data, aff)
        elif key in ("v", "V"):
            n = recepteurs.confirmer_proposition()
            data, liste, aff = _etat()
            texte = dire("recepteurs.valides", n=nombre(n, "clé")) if n else dire("recepteurs.rien_a_valider")
        elif key in ("m", "M"):
            if presente:
                recepteurs.remesurer([serie])
                texte = dire("recepteurs.mesure_demandee")
            else:
                texte = dire("recepteurs.absente_pas_de_mesure")
        elif key in ("n", "N") and read_line is not None:
            say(dire("recepteurs.nom_question"))
            out(dire("recepteurs.nom_question") + " ")
            nom = (read_line(key_source) or "").strip()
            if nom:
                recepteurs.nommer(serie, antenne=nom)
                data, liste, aff = _etat()
                texte = ligne(serie, presente, data, aff)
            else:
                texte = dire("recepteurs.nom_inchange")
        else:
            continue
        out(texte + "\n")
        say(texte)
    return dire("recepteurs.fin")
