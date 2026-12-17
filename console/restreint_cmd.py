"""Commande "restreint" (2026-10-17) : cocher les bandes, fenetres et veilles
que le scanner a le droit d'ecouter (lib/restreint.py).

  fleches haut / bas       parcourir
  Espace                   cocher / decocher
  Tab / Maj+Tab            changer de cle
  T                        tout decocher sur cette cle
  Entree                   enregistre ; le mode restreint s'allume s'il y a
                           au moins une case cochee, sinon il s'arrete
  Echap                    ferme sans rien changer
"restreint arret" (ou "mode normal") : le scanner reprend tout, les cases
restent gardees pour la prochaine fois.
"""
import recepteurs


import conseils  # noqa: E402
import matcher  # noqa: E402
import restreint  # noqa: E402
from phrases import dire, nombre  # noqa: E402

UP, DOWN = "\x1b[A", "\x1b[B"
OFF_WORDS = {"arret", "arrete", "stop", "off", "fin", "normal", "desactive", "desactiver", "enleve"}


def _say_item(item, checked):
    state = dire("restreint.cochee") if item["nom"] in checked else dire("restreint.non_cochee")
    return f"{item['libelle']}, {state}"


def _summary(checked, items):
    names = [i["libelle"] for i in items if i["nom"] in checked]
    return dire("restreint.actif", nombre=nombre(len(names), "cible"), liste=", ".join(names))


def run(line, key_source, say, out):
    words = set(matcher.normalize(line).split())
    conf = restreint.load(fresh=True)
    items = restreint.cibles()
    if words & OFF_WORDS:
        restreint.save(False, conf.get("cibles", []), conf.get("antennes"))
        return dire("restreint.arrete")
    if not items:
        return dire("restreint.pas_de_cibles")
    registre = recepteurs.lire()
    cles = recepteurs.utilisables(recepteurs.detecter(), registre)
    # Sans cle branchee, conserver les profils individuels existants.
    ids = cles or list(conf.get("antennes", {})) or [None]
    profils = {i: set(v) for i, v in conf.get("antennes", {}).items()}
    noms = {i: recepteurs.nom_parle(i, registre["cles"].get(i)) if i else "Toutes les antennes"
            for i in ids}
    for i in ids:
        profils.setdefault(i, set(restreint.selection(conf, i)))
    index = pos = 0
    consigne = ("Tab pour changer d’antenne, Maj Tab pour revenir. Haut et bas pour parcourir, "
                "espace pour cocher ou décocher. T vide cette antenne. Sans case cochée, "
                "elle balaie normalement. Entrée valide toutes les antennes. Échap annule. F1 pour l’aide.")
    intro = conseils.intro("restreint_antennes", dire("restreint.titre"), consigne)

    def titre():
        return f"Antenne {index + 1} sur {len(ids)}, {noms[ids[index]]}."

    def interdit():
        ident = ids[index]
        cible = items[pos]["nom"]
        return (ident and cible not in ("relais", "stations", "actives")
                and recepteurs.niveau(ident, cible, registre) == 0)

    def ligne():
        texte = _say_item(items[pos], profils[ids[index]])
        return texte + (". Niveau zéro dans antennes." if interdit() else "")

    def bilan(ident):
        choix = profils[ident]
        return _summary(choix, items) if choix else "Balayage normal."

    import voix
    voix.prechauffer([intro, consigne, dire("restreint.rien_change"), dire("restreint.arrete")]
                     + [_say_item(item, cases) for item in items for cases in (set(), {item["nom"]})])
    etat = bilan(ids[index]) if conf.get("actif") else dire("restreint.inactif")
    annonce = f"{intro} {titre()} {etat} {ligne()}"
    out(annonce + "\n")
    say(annonce)
    for key in key_source:
        ident = ids[index]
        checked = profils[ident]
        if key == "\x1b":
            return dire("restreint.rien_change")
        if key in ("\t", "\x1b[Z"):
            index = (index + (1 if key == "\t" else -1)) % len(ids)
            text = f"{titre()} {ligne()}"
        elif key in (UP, DOWN):
            pos = (pos + (-1 if key == UP else 1)) % len(items)
            text = ligne()
        elif key == " ":
            cible = items[pos]["nom"]
            if interdit() and cible not in checked:
                text = "Niveau zéro. Active cette cible dans la commande antennes avant de la cocher."
            else:
                checked ^= {cible}
                text = ligne()
        elif key in ("t", "T"):
            checked.clear()
            text = f"{titre()} Aucune case cochée. Balayage normal après validation."
        elif key in ("\r", "\n"):
            if ids != [None]:
                restreint.save(any(profils.values()), [], profils)
            else:
                restreint.save(bool(checked), checked, conf.get("antennes"))
            return " ".join(f"{noms[i]}. {bilan(i)}" for i in ids)
        elif conseils.is_help(key):
            text = consigne
        else:
            text = "Tab change d’antenne. " + dire("restreint.aide_courte")
        out(f"[{text}]\n")
        say(text)
    return dire("restreint.rien_change")
