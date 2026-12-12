"""Commande "antennes" (2026-12-12) : chaque cle radio, son antenne, et son
niveau sur chaque cible du scanner (lib/recepteurs.py, lib/cibles.py).

Une cle nouvelle est mesuree par le scanner sur tout son champ ; elle apparait
ici quand la mesure est finie, avec ses niveaux conseilles deja appliques.

  Tab / Maj+Tab   cle suivante / precedente
  Haut / Bas      cible (bande, fenetre) precedente / suivante
  Gauche / Droite niveau de la cible sur cette cle, de 0 (desactive) a 5 (maximal)
  c               niveau conseille, d'apres la comparaison avec les autres cles
  i               ce que la mesure a entendu sur cette cible
  m               refaire la mesure de cette cle
  n               nommer l'antenne de cette cle
  Entree          valide la configuration telle qu'elle est
  Echap           annule : rien n'a change
  F1              les touches

Une cible est ecoutee par la cle qui a le plus haut niveau ; chaque ligne dit
laquelle, d'apres les niveaux en cours de reglage. "antennes mesure" refait la
mesure de toutes les cles sans ouvrir la fenetre.
"""
import copy
import os
import sys

sys.path[:0] = [os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), d)
                for d in ("lib", "config")]

import cibles as catalogue  # noqa: E402
import conseils  # noqa: E402
import keys  # noqa: E402
import matcher  # noqa: E402
import recepteurs  # noqa: E402
from phrases import dire, nombre  # noqa: E402

UP, DOWN, LEFT, RIGHT = "\x1b[A", "\x1b[B", "\x1b[D", "\x1b[C"
TAB, SHIFT_TAB, ESC = "\t", "\x1b[Z", "\x1b"
ENTER = ("\r", "\n")
MOTS_MESURE = {"mesure", "mesurer", "remesure", "remesurer"}


def _fr(x):
    s = f"{x:.1f}".replace(".", ",")
    return s[:-2] if s.endswith(",0") else s


class Reglage:
    """Etat de la fenetre : niveaux en cours de reglage, rien n'est ecrit avant Entree."""

    def __init__(self, cles, registre, liste):
        self.registre = registre
        self.cibles = liste
        fiches = registre.get("cles", {})
        self.cles = [c for c in cles if not c["prise_en_charge"]
                     or fiches.get(c["ident"], {}).get("etat") not in ("a_mesurer", "mesure_en_cours")]
        self.en_mesure = [c for c in cles if c not in self.cles]
        self.niveaux = {c["ident"]: {t["nom"]: (recepteurs.niveau(c["ident"], t["nom"], registre)
                                               if c["prise_en_charge"] else 0) for t in liste}
                        for c in self.cles}
        self.k = 0   # cle
        self.i = 0   # cible

    def cle(self):
        return self.cles[self.k]

    def cible(self):
        return self.cibles[self.i]

    def fiche(self, ident=None):
        return self.registre.get("cles", {}).get(ident or self.cle()["ident"], {})

    def nom(self, ident=None):
        ident = ident or self.cle()["ident"]
        return recepteurs.nom_parle(ident, self.fiche(ident))

    def attribution(self):
        reg = copy.deepcopy(self.registre)
        for ident, niv in self.niveaux.items():
            fiche = reg["cles"].setdefault(ident, {})
            fiche["niveaux"] = niv
            if fiche.get("etat") in (None, "a_mesurer"):
                fiche["etat"] = "mesuree"
        return recepteurs.attribution(self.cles, reg, self.cibles)

    def conseil(self):
        return (self.fiche().get("conseil") or {}).get(self.cible()["nom"])

    def ligne_cible(self):
        c, ident = self.cible(), self.cle()["ident"]
        if not self.cle()["prise_en_charge"]:
            return dire("recepteurs.non_prise_en_charge_ligne", famille=self.cle()["famille"])
        n = self.niveaux[ident][c["nom"]]
        texte = dire("recepteurs.ligne_cible", cible=c["dit"],
                     niveau=dire("recepteurs.niveau_0") if n == 0 else n)
        proprietaire = self.attribution().get(c["nom"])
        if proprietaire == ident:
            texte += " " + dire("recepteurs.ecoutee_ici")
        elif proprietaire:
            texte += " " + dire("recepteurs.ecoutee_par", nom=self.nom(proprietaire))
        else:
            texte += " " + dire("recepteurs.ecoutee_par_personne")
        return texte

    def ligne_cle(self):
        c = self.cle()
        if not c["prise_en_charge"]:
            return dire("recepteurs.cle_titre_autre", nom=self.nom(), famille=c["famille"])
        mes = sum(1 for v in self.attribution().values() if v == c["ident"])
        return dire("recepteurs.cle_titre", nom=self.nom(), n=mes, total=len(self.cibles)) + " " + self.ligne_cible()

    def detail(self):
        mesure = recepteurs.charger_mesure(self.cle()["ident"])
        stats = ((mesure or {}).get("cibles") or {}).get(self.cible()["nom"])
        if not stats:
            return dire("recepteurs.pas_de_mesure")
        if not stats.get("mesuree"):
            return dire("recepteurs.hors_champ")
        return dire("recepteurs.detail_cible", force=_fr(stats["force"]), plancher=_fr(stats["plancher"]),
                    occupation=round(100 * stats.get("occupation", 0)))

    def raison_conseil(self):
        """Ce qu'entendent cette cle et la meilleure autre, en dB au-dessus de leur bruit."""
        nom = self.cible()["nom"]
        scores = {}
        for c in self.cles:
            m = recepteurs.charger_mesure(c["ident"]) or {}
            s = recepteurs.score_cible((m.get("cibles") or {}).get(nom), nom, m.get("trames"))
            if s is not None:
                scores[c["ident"]] = s
        ici = scores.get(self.cle()["ident"])
        autres = {i: s for i, s in scores.items() if i != self.cle()["ident"]}
        if ici is None:
            return dire("recepteurs.hors_champ")
        if not autres:
            return dire("recepteurs.raison_seule", ici=_fr(ici))
        meilleure = max(autres, key=autres.get)
        return dire("recepteurs.raison", ici=_fr(ici), autre=self.nom(meilleure), la=_fr(autres[meilleure]))


def reanalyser():
    """Commande "réanalyser" : nouvelle mesure de toutes les cles branchees que
    le scanner sait ouvrir, une a la fois ; chacune revient dans "antennes" a la
    fin de sa mesure. Rend la phrase a dire."""
    cles = [c for c in recepteurs.detecter() if c["prise_en_charge"]]
    if not cles:
        return dire("recepteurs.aucune_cle")
    recepteurs.recenser(cles)
    recepteurs.remesurer([c["ident"] for c in cles])
    return dire("recepteurs.reanalyse", n=nombre(len(cles), "clé radio"),
                minutes=10 * len(cles))


def titre(r):
    t = dire("recepteurs.titre", n=nombre(len(r.cles), "clé radio"))
    if r.en_mesure:
        t += " " + dire("recepteurs.en_mesure", n=nombre(len(r.en_mesure), "clé"))
    return t


def run(line_typed, key_source, say, out, read_line=None):
    if set(matcher.normalize(line_typed).split()) & MOTS_MESURE:
        return reanalyser()
    liste = catalogue.lire()
    if not liste:
        return dire("recepteurs.pas_de_catalogue")
    r = Reglage(recepteurs.detecter(), recepteurs.lire(), liste)
    if not r.cles:
        return dire("recepteurs.aucune_cle") + ((" " + titre(r)) if r.en_mesure else "")
    texte = titre(r) + " " + r.ligne_cle()
    out(texte + "\n")
    say(texte)
    for key in key_source:
        if key == keys.WAKE:
            continue
        if key == ESC:
            return dire("recepteurs.annule")
        if key in ENTER:
            recepteurs.enregistrer_niveaux(r.niveaux)
            return dire("recepteurs.valide")
        ident = r.cle()["ident"]
        if conseils.is_help(key):
            texte = dire("recepteurs.touches")
        elif key in (TAB, SHIFT_TAB):
            if len(r.cles) == 1:
                texte = dire("recepteurs.une_seule_cle") + " " + r.ligne_cle()
            else:
                r.k = (r.k + (1 if key == TAB else -1)) % len(r.cles)
                texte = r.ligne_cle()
        elif key in (UP, DOWN):
            j = r.i + (-1 if key == UP else 1)
            if 0 <= j < len(r.cibles):
                r.i = j
                texte = r.ligne_cible()
            else:
                texte = (dire("commun.debut_liste") if j < 0 else dire("commun.fin_liste")) + " " + r.ligne_cible()
        elif key in (LEFT, RIGHT, "c", "C") and not r.cle()["prise_en_charge"]:
            texte = dire("recepteurs.non_prise_en_charge_ligne", famille=r.cle()["famille"])
        elif key in (LEFT, RIGHT):
            nom = r.cible()["nom"]
            n = r.niveaux[ident][nom] + (1 if key == RIGHT else -1)
            if 0 <= n <= recepteurs.NIVEAU_MAX:
                r.niveaux[ident][nom] = n
                texte = r.ligne_cible()
            else:
                texte = dire("recepteurs.niveau_borne") + " " + r.ligne_cible()
        elif key in ("c", "C"):
            c = r.conseil()
            if c is None:
                texte = dire("recepteurs.pas_de_conseil")
            else:
                r.niveaux[ident][r.cible()["nom"]] = c
                texte = dire("recepteurs.conseil", niveau=c) + " " + r.raison_conseil() + " " + r.ligne_cible()
        elif key in ("i", "I"):
            texte = r.detail()
        elif key in ("m", "M"):
            if r.cle()["prise_en_charge"]:
                recepteurs.remesurer([ident])
                texte = dire("recepteurs.mesure_demandee")
            else:
                texte = dire("recepteurs.non_prise_en_charge_ligne", famille=r.cle()["famille"])
        elif key in ("n", "N") and read_line is not None:
            say(dire("recepteurs.nom_question"))
            out(dire("recepteurs.nom_question") + " ")
            nom = (read_line(key_source) or "").strip()
            if nom:
                recepteurs.nommer(ident, nom)
                r.registre["cles"].setdefault(ident, {})["antenne"] = nom
                texte = r.ligne_cle()
            else:
                texte = dire("recepteurs.nom_inchange")
        else:
            continue
        out(texte + "\n")
        say(texte)
    return dire("recepteurs.annule")
