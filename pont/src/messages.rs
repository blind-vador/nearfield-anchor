//! Liste fermée des messages du canal (spec §8).
//!
//! Un type inconnu, un champ en trop ou une taille hors limite : le message est
//! refusé et la session fermée par l'appelant. Aucun message ne transporte de
//! commande à exécuter.
//!
//! Les champs « données » (métadonnées d'un décodage, mesure de puissance, état
//! de session) sont des objets descriptifs bornés (§8.2) : taille, profondeur et
//! longueur des textes limitées ; le destinataire les range ou les dit, il ne les
//! interprète jamais comme une instruction.

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::objet::{nom_sur, ObjetSigne};
use crate::{Erreur, Resultat};

pub const MAX_TEXTE: usize = 4000;
pub const MAX_COURT: usize = 128;
/// Données d'un morceau : 60 Kio encodés en base64.
pub const MAX_MORCEAU_B64: usize = 81_920;
/// Données descriptives bornées (§8.2) : taille JSON et profondeur.
pub const MAX_DONNEES: usize = 24_000;
pub const PROFONDEUR_DONNEES: usize = 6;
/// Durée d'écoute demandée à une machine (TETRA, numérique).
pub const MAX_SECONDES: u32 = 3600;
pub const MAX_LISTE: usize = 256;
/// Personnage d'une voix neurale : nom dit, description qui forge le timbre (en caractères).
pub const MAX_NOM_PERSONNAGE: usize = 40;
pub const MAX_DESCRIPTION: usize = 600;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Etat {
    Libre,
    Occupe,
    Endormi,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
pub enum Message {
    Battement {
        id: String,
        etat: Etat,
        capacites: Vec<String>,
        puissance_libre: u8,
        /// Voix de synthèse que la machine sait rendre (relais « dire »).
        #[serde(default, skip_serializing_if = "Option::is_none")]
        voix: Option<Vec<String>>,
        /// Données : état de la session (écran verrouillé, inactivité).
        #[serde(default, skip_serializing_if = "Option::is_none")]
        session: Option<Value>,
        /// Données : mesure de puissance (attribution des travaux).
        #[serde(default, skip_serializing_if = "Option::is_none")]
        puissance: Option<Value>,
        /// Données : de quoi réveiller la machine (adresse matérielle, adresses IP).
        #[serde(default, skip_serializing_if = "Option::is_none")]
        reseau: Option<Value>,
        /// Données des logiciels installés à part sur la machine ({nom: état}) : nearfield
        /// les transporte sans les lire (point de passage), bornées comme toute donnée.
        #[serde(default, skip_serializing_if = "Option::is_none")]
        extensions: Option<Value>,
    },
    /// Nouvelle clé de transport ; `preuve` : objet `renouvellement` signé par la clé
    /// d'identité de la machine (obligatoire pour renouveler sans la v1, §4.1).
    CertificatDemande {
        id: String,
        transport: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        preuve: Option<ObjetSigne>,
    },
    Certificat { id: String, objet: ObjetSigne },
    Revocations { id: String, objet: ObjetSigne },
    TravailAnnonce { id: String, travail: String },
    TravailPris { id: String, travail: String, jusqu_a: i64 },
    /// Le travail est terminé ; son résultat signé est sur le stockage partagé.
    TravailFini { id: String, travail: String },
    /// Du neuf sur ces tickets (identifiants seulement, le contenu est signé à part).
    Tickets { id: String, ids: Vec<String> },
    Progression {
        id: String,
        travail: String,
        etape: String,
        pourcentage: u8,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        phrase: Option<String>,
    },
    Resultat { id: String, objet: ObjetSigne },
    Dire {
        id: String,
        texte: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        voix: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        debit: Option<i32>,
    },
    /// Personnage d'une voix neurale de la machine (2026-12-01) : `essai` fait entendre la description (réponse en
    /// `morceau` puis `dire_fin`, comme un `dire`), `enregistrer` l'ajoute aux voix de la machine (en gardant le son
    /// de l'essai nommé), `retirer` l'enlève. La description forge un timbre : un texte, jamais une commande.
    Personnage {
        id: String,
        action: String,
        nom: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        description: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        essai: Option<String>,
    },
    /// Réponse finale à un `dire` (le son est arrivé en `morceau`, flux = id du `dire`).
    DireFin {
        id: String,
        reponse_a: String,
        ok: bool,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        taux: Option<u32>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        erreur: Option<String>,
        /// Réponse à un `personnage` « essai » : l'identifiant du son à garder si on l'enregistre.
        #[serde(default, skip_serializing_if = "Option::is_none")]
        essai: Option<String>,
    },
    Morceau {
        id: String,
        flux: String,
        n: u32,
        donnees: String,
        fin: bool,
        /// Quelle piste du flux (voix, audio, banc_xxx…) : un nom simple.
        #[serde(default, skip_serializing_if = "Option::is_none")]
        piste: Option<String>,
        /// Échantillons par seconde du PCM 16 bits mono.
        #[serde(default, skip_serializing_if = "Option::is_none")]
        taux: Option<u32>,
    },
    Oubli { id: String, objet: ObjetSigne },
    /// L'ordonnateur demande une validation humaine de `charge` (lot 2 §1) à l'appareil
    /// qui porte la clé humaine. L'appareil montre la charge elle-même et calcule son
    /// empreinte : il ne signe jamais une empreinte qu'il n'a pas vue.
    ValidationDemande {
        id: String,
        /// Ce qui est validé : nom simple (`ticket`, `extension`…).
        sujet: String,
        charge: Value,
    },
    /// Réponse : l'objet `validation` signé (accepte ou refuse), ou une erreur
    /// (annulé, pas de clé humaine, délai dépassé).
    ValidationReponse {
        id: String,
        reponse_a: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        objet: Option<ObjetSigne>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        erreur: Option<String>,
    },
    /// Un appareil annonce sa clé humaine : objet `humain` signé par elle (lot 2 §1).
    HumainAnnonce { id: String, objet: ObjetSigne },
    /// Un appareil d'interface demande une ressource de l'interface servie par
    /// l'ordonnateur (lot 3) : page, script, ou appel de son API. Jamais une commande.
    InterfaceRequete {
        id: String,
        /// `GET` ou `POST`.
        methode: String,
        /// Chemin absolu de l'interface (`/`, `/api/tickets`…), 1 024 octets au plus.
        chemin: String,
        /// Corps d'un `POST` (JSON en texte), 32 Kio au plus.
        #[serde(default, skip_serializing_if = "Option::is_none")]
        corps: Option<String>,
    },
    /// Réponse, en morceaux numérotés (`n` à partir de 0, `fin` sur le dernier) : le corps
    /// en base64, 48 000 caractères au plus par morceau.
    InterfaceReponse {
        id: String,
        reponse_a: String,
        n: u32,
        fin: bool,
        statut: u16,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        type_contenu: Option<String>,
        corps: String,
    },
    /// Décodage TETRA en direct. La machine se connecte au flux radio de
    /// l'ordonnateur (son adresse, jamais une adresse reçue) sur `port`.
    /// Préavis de l'ordonnateur aux logiciels installés à part sur la machine (2026-11-18) :
    /// arrêt prochain de l'ordonnateur, ou orage. Genre fermé, données bornées ; nearfield
    /// ne décide pas de ce que ces logiciels en font.
    Preavis {
        id: String,
        /// `arret` ou `orage`.
        genre: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        donnees: Option<Value>,
    },
    /// Réponse de la machine à un préavis : ses logiciels sont prêts, ou pas encore.
    PreavisRecu {
        id: String,
        reponse_a: String,
        pret: bool,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        attente_s: Option<u32>,
    },
    TetraDemande {
        id: String,
        port: u16,
        freq_hz: u64,
        gain: f64,
        secondes: u32,
        max_secondes: u32,
        ppm: f64,
    },
    TetraResultat {
        id: String,
        reponse_a: String,
        ok: bool,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        erreur: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        reseau: Option<Value>,
        #[serde(default)]
        bsch: u32,
        #[serde(default)]
        sysinfo: u32,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        enc: Option<Value>,
        #[serde(default)]
        clair: bool,
        #[serde(default)]
        mac_resource: u32,
        #[serde(default)]
        clip: bool,
        #[serde(default)]
        voix: bool,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        resume: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        activite: Option<Value>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        duree: Option<f64>,
    },
    /// Décodage numérique en direct (DMR, P25…), même règle d'adresse que TETRA.
    NumeriqueDemande {
        id: String,
        port: u16,
        freq_hz: u64,
        gain: f64,
        secondes: u32,
        max_secondes: u32,
        ppm: f64,
        /// Juge imposé, par exemple « -fa » ou « -fs ».
        mode: String,
        #[serde(default)]
        banc: bool,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        modes: Option<Vec<String>>,
    },
    NumeriqueResultat {
        id: String,
        reponse_a: String,
        ok: bool,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        erreur: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        protocole: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        meta: Option<Value>,
        #[serde(default)]
        chiffre: bool,
        #[serde(default)]
        clair: bool,
        #[serde(default)]
        voix: bool,
        #[serde(default)]
        audio: bool,
        #[serde(default)]
        flux: bool,
        #[serde(default)]
        numerique_confirme: bool,
        #[serde(default)]
        digital_actif: bool,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        sync_hits: Option<i64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        voix_rms: Option<f64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        audio_rms: Option<f64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        resume: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        duree: Option<f64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        banc: Option<Vec<String>>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        banc_preuve: Option<Value>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        preuve: Option<Value>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        rendus: Option<Vec<Rendu>>,
    },
}

/// Un juge numérique qui a rendu quelque chose (voix en clair envoyée à part).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Rendu {
    pub mode: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub protocole: Option<String>,
    #[serde(default)]
    pub confirme: bool,
    #[serde(default)]
    pub hits: i64,
    #[serde(default)]
    pub rms: f64,
    #[serde(default)]
    pub chiffre: bool,
    #[serde(default)]
    pub voix: bool,
}

fn court(nom: &str, v: &str) -> Resultat<()> {
    if v.is_empty() || v.len() > MAX_COURT || v.chars().any(char::is_control) {
        return Err(Erreur::Message(format!("champ « {nom} » invalide")));
    }
    Ok(())
}

fn texte(nom: &str, v: &str) -> Resultat<()> {
    if v.len() > MAX_TEXTE {
        return Err(Erreur::Message(format!("champ « {nom} » trop long")));
    }
    Ok(())
}

fn texte_opt(nom: &str, v: &Option<String>) -> Resultat<()> {
    v.as_deref().map_or(Ok(()), |t| texte(nom, t))
}

/// Nom simple : lettres minuscules, chiffres, « _ » et « - » (pistes, modes, voix d'un juge).
fn simple(nom: &str, v: &str) -> Resultat<()> {
    court(nom, v)?;
    if !v.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_' || c == '-') {
        return Err(Erreur::Message(format!("champ « {nom} » invalide")));
    }
    Ok(())
}

fn liste<F: Fn(&str) -> Resultat<()>>(nom: &str, v: &[String], max: usize, f: F) -> Resultat<()> {
    if v.len() > max {
        return Err(Erreur::Message(format!("liste « {nom} » trop longue")));
    }
    v.iter().try_for_each(|x| f(x))
}

fn fini(nom: &str, v: f64, min: f64, max: f64) -> Resultat<()> {
    if !v.is_finite() || v < min || v > max {
        return Err(Erreur::Message(format!("champ « {nom} » hors limites")));
    }
    Ok(())
}

/// Données descriptives bornées (§8.2).
/// Charge à valider (un brouillon de ticket et son plan) : objet JSON de 32 Kio au plus,
/// profondeur bornée.
pub const MAX_CHARGE: usize = 32_768;
/// Corps d'un morceau de réponse d'interface (base64) : tient dans une trame Noise.
pub const MAX_INTERFACE_B64: usize = 48_000;

fn charge_bornee(v: &Value) -> Resultat<()> {
    fn profondeur(v: &Value, p: usize) -> bool {
        p <= PROFONDEUR_DONNEES
            && match v {
                Value::Array(a) => a.len() <= MAX_LISTE && a.iter().all(|x| profondeur(x, p + 1)),
                Value::Object(o) => o.len() <= MAX_LISTE && o.values().all(|x| profondeur(x, p + 1)),
                _ => true,
            }
    }
    if !v.is_object() || !profondeur(v, 0) || serde_json::to_vec(v)?.len() > MAX_CHARGE {
        return Err(Erreur::Message("charge à valider invalide ou trop grosse".into()));
    }
    Ok(())
}

pub(crate) fn donnees(nom: &str, v: &Option<Value>) -> Resultat<()> {
    fn parcourir(v: &Value, prof: usize) -> bool {
        if prof > PROFONDEUR_DONNEES {
            return false;
        }
        match v {
            Value::String(t) => t.len() <= MAX_TEXTE,
            Value::Array(a) => a.len() <= MAX_LISTE && a.iter().all(|x| parcourir(x, prof + 1)),
            Value::Object(o) => {
                o.len() <= MAX_LISTE
                    && o.iter().all(|(k, x)| k.len() <= MAX_COURT && parcourir(x, prof + 1))
            }
            _ => true,
        }
    }
    let Some(v) = v else { return Ok(()) };
    let taille = serde_json::to_vec(v).map(|o| o.len()).unwrap_or(usize::MAX);
    if taille > MAX_DONNEES || !parcourir(v, 0) {
        return Err(Erreur::Message(format!("données « {nom} » hors limites")));
    }
    Ok(())
}

fn ecoute(port: u16, freq_hz: u64, gain: f64, secondes: u32, max_secondes: u32, ppm: f64) -> Resultat<()> {
    if port == 0 || freq_hz == 0 || freq_hz > 10_000_000_000 {
        return Err(Erreur::Message("port ou fréquence".into()));
    }
    if secondes == 0 || secondes > MAX_SECONDES || max_secondes < secondes || max_secondes > MAX_SECONDES {
        return Err(Erreur::Message("durée d'écoute".into()));
    }
    fini("gain", gain, 0.0, 100.0)?;
    fini("ppm", ppm, -1000.0, 1000.0)
}

impl Message {
    pub fn id(&self) -> &str {
        match self {
            Message::Battement { id, .. }
            | Message::CertificatDemande { id, .. }
            | Message::Certificat { id, .. }
            | Message::Revocations { id, .. }
            | Message::TravailAnnonce { id, .. }
            | Message::TravailPris { id, .. }
            | Message::Progression { id, .. }
            | Message::Resultat { id, .. }
            | Message::Dire { id, .. }
            | Message::Personnage { id, .. }
            | Message::Morceau { id, .. }
            | Message::Oubli { id, .. }
            | Message::ValidationDemande { id, .. }
            | Message::ValidationReponse { id, .. }
            | Message::HumainAnnonce { id, .. }
            | Message::InterfaceRequete { id, .. }
            | Message::InterfaceReponse { id, .. }
            | Message::TravailFini { id, .. }
            | Message::Tickets { id, .. }
            | Message::DireFin { id, .. }
            | Message::TetraDemande { id, .. }
            | Message::TetraResultat { id, .. }
            | Message::NumeriqueDemande { id, .. }
            | Message::NumeriqueResultat { id, .. }
            | Message::Preavis { id, .. }
            | Message::PreavisRecu { id, .. } => id,
        }
    }

    /// Limites de taille et noms sûrs, en plus de la forme imposée par serde.
    pub fn valider(&self) -> Resultat<()> {
        court("id", self.id())?;
        match self {
            Message::Battement { capacites, puissance_libre, voix, session, puissance, reseau, extensions, .. } => {
                if capacites.len() > 64 || *puissance_libre > 100 {
                    return Err(Erreur::Message("battement hors limites".into()));
                }
                capacites.iter().try_for_each(|c| court("capacite", c))?;
                if let Some(v) = voix {
                    liste("voix", v, 64, |x| court("voix", x))?;
                }
                donnees("session", session)?;
                donnees("puissance", puissance)?;
                donnees("extensions", extensions)?;
                donnees("reseau", reseau)
            }
            Message::TravailFini { travail, .. } => nom_sur(travail),
            Message::Tickets { ids, .. } => liste("ids", ids, MAX_LISTE, nom_sur),
            Message::DireFin { reponse_a, taux, erreur, essai, .. } => {
                court("reponse_a", reponse_a)?;
                if taux.map_or(false, |t| t == 0 || t > 192_000) {
                    return Err(Erreur::Message("taux".into()));
                }
                essai.as_deref().map_or(Ok(()), |e| simple("essai", e))?;
                texte_opt("erreur", erreur)
            }
            Message::TetraDemande { port, freq_hz, gain, secondes, max_secondes, ppm, .. } => {
                ecoute(*port, *freq_hz, *gain, *secondes, *max_secondes, *ppm)
            }
            Message::NumeriqueDemande { port, freq_hz, gain, secondes, max_secondes, ppm, mode, modes, .. } => {
                ecoute(*port, *freq_hz, *gain, *secondes, *max_secondes, *ppm)?;
                simple("mode", mode)?;
                if let Some(m) = modes {
                    liste("modes", m, 64, |x| simple("modes", x))?;
                }
                Ok(())
            }
            Message::TetraResultat { reponse_a, erreur, reseau, enc, resume, activite, duree, .. } => {
                court("reponse_a", reponse_a)?;
                texte_opt("erreur", erreur)?;
                texte_opt("resume", resume)?;
                donnees("reseau", reseau)?;
                donnees("enc", enc)?;
                donnees("activite", activite)?;
                duree.map_or(Ok(()), |d| fini("duree", d, 0.0, 86_400.0))
            }
            Message::NumeriqueResultat {
                reponse_a, erreur, protocole, meta, voix_rms, audio_rms, resume, duree, banc, banc_preuve,
                preuve, rendus, ..
            } => {
                court("reponse_a", reponse_a)?;
                texte_opt("erreur", erreur)?;
                texte_opt("resume", resume)?;
                if let Some(p) = protocole {
                    court("protocole", p)?;
                }
                donnees("meta", meta)?;
                donnees("banc_preuve", banc_preuve)?;
                donnees("preuve", preuve)?;
                for r in [voix_rms, audio_rms] {
                    r.map_or(Ok(()), |x| fini("rms", x, 0.0, 1e9))?;
                }
                duree.map_or(Ok(()), |d| fini("duree", d, 0.0, 86_400.0))?;
                if let Some(b) = banc {
                    liste("banc", b, 64, |x| simple("banc", x))?;
                }
                if let Some(rs) = rendus {
                    if rs.len() > 64 {
                        return Err(Erreur::Message("rendus".into()));
                    }
                    for r in rs {
                        simple("mode", &r.mode)?;
                        if let Some(p) = &r.protocole {
                            court("protocole", p)?;
                        }
                        fini("rms", r.rms, 0.0, 1e9)?;
                    }
                }
                Ok(())
            }
            Message::CertificatDemande { transport, .. } => {
                if crate::de_b64(transport)?.len() != 32 {
                    return Err(Erreur::Message("clé de transport".into()));
                }
                Ok(())
            }
            Message::TravailAnnonce { travail, .. } | Message::TravailPris { travail, .. } => nom_sur(travail),
            Message::Progression { travail, etape, pourcentage, phrase, .. } => {
                nom_sur(travail)?;
                court("etape", etape)?;
                if *pourcentage > 100 {
                    return Err(Erreur::Message("pourcentage".into()));
                }
                phrase.as_deref().map_or(Ok(()), |p| texte("phrase", p))
            }
            Message::Dire { texte: t, voix, debit, .. } => {
                texte("texte", t)?;
                if let Some(v) = voix {
                    court("voix", v)?;
                }
                if debit.map_or(false, |d| !(-100..=100).contains(&d)) {
                    return Err(Erreur::Message("débit".into()));
                }
                Ok(())
            }
            Message::Personnage { action, nom, description, essai, .. } => {
                if !matches!(action.as_str(), "essai" | "enregistrer" | "retirer") {
                    return Err(Erreur::Message("action de personnage".into()));
                }
                court("nom", nom)?;
                if nom.chars().count() > MAX_NOM_PERSONNAGE {
                    return Err(Erreur::Message("nom de personnage trop long".into()));
                }
                if description.as_deref().map_or(false, |d| d.chars().count() > MAX_DESCRIPTION
                                                         || d.chars().any(char::is_control)) {
                    return Err(Erreur::Message("description de personnage".into()));
                }
                essai.as_deref().map_or(Ok(()), |e| simple("essai", e))
            }
            Message::Morceau { flux, donnees, piste, taux, .. } => {
                court("flux", flux)?;
                if donnees.len() > MAX_MORCEAU_B64 {
                    return Err(Erreur::Message("morceau trop gros".into()));
                }
                if let Some(p) = piste {
                    simple("piste", p)?;
                }
                if taux.map_or(false, |t| t == 0 || t > 192_000) {
                    return Err(Erreur::Message("taux".into()));
                }
                Ok(())
            }
            Message::ValidationDemande { sujet, charge, .. } => {
                simple("sujet", sujet)?;
                charge_bornee(charge)
            }
            Message::InterfaceRequete { methode, chemin, corps, .. } => {
                if methode != "GET" && methode != "POST" {
                    return Err(Erreur::Message("méthode : GET ou POST".into()));
                }
                if !chemin.starts_with('/') || chemin.len() > 1024 || chemin.chars().any(char::is_control) {
                    return Err(Erreur::Message("chemin d'interface invalide".into()));
                }
                if corps.as_ref().map_or(false, |c| c.len() > MAX_CHARGE) {
                    return Err(Erreur::Message("corps trop long".into()));
                }
                Ok(())
            }
            Message::InterfaceReponse { reponse_a, statut, type_contenu, corps, .. } => {
                court("reponse_a", reponse_a)?;
                if !(100..=599).contains(statut) || corps.len() > MAX_INTERFACE_B64 {
                    return Err(Erreur::Message("réponse d'interface invalide".into()));
                }
                if let Some(t) = type_contenu {
                    court("type_contenu", t)?;
                }
                Ok(())
            }
            Message::ValidationReponse { reponse_a, erreur, objet, .. } => {
                court("reponse_a", reponse_a)?;
                texte_opt("erreur", erreur)?;
                if objet.is_none() == erreur.is_none() {
                    return Err(Erreur::Message("validation_reponse : un objet ou une erreur".into()));
                }
                Ok(())
            }
            Message::Preavis { genre, donnees: d, .. } => {
                if genre != "arret" && genre != "orage" {
                    return Err(Erreur::Message("préavis : arret ou orage".into()));
                }
                donnees("donnees", d)
            }
            Message::PreavisRecu { reponse_a, attente_s, .. } => {
                court("reponse_a", reponse_a)?;
                if attente_s.map_or(false, |a| a > 3600) {
                    return Err(Erreur::Message("attente".into()));
                }
                Ok(())
            }
            Message::Certificat { .. }
            | Message::Revocations { .. }
            | Message::Resultat { .. }
            | Message::Oubli { .. }
            | Message::HumainAnnonce { .. } => {
                Ok(()) // l'objet signé est vérifié par le destinataire, avec la bonne clé
            }
        }
    }

    pub fn encoder(&self) -> Resultat<Vec<u8>> {
        self.valider()?;
        let octets = serde_json::to_vec(self)?;
        if octets.len() > crate::transport::MAX_CLAIR {
            return Err(Erreur::Message("message trop gros pour une trame".into()));
        }
        Ok(octets)
    }

    pub fn decoder(octets: &[u8]) -> Resultat<Self> {
        let m: Message = serde_json::from_slice(octets).map_err(|e| Erreur::Message(e.to_string()))?;
        m.valider()?;
        Ok(m)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preavis() {
        let m = Message::Preavis {
            id: "p-1".into(),
            genre: "orage".into(),
            donnees: Some(serde_json::json!({"niveau": "proche", "source": "utilisateur"})),
        };
        assert_eq!(Message::decoder(&m.encoder().unwrap()).unwrap(), m);
        let faux = Message::Preavis { id: "p-2".into(), genre: "commande".into(), donnees: None };
        assert!(faux.encoder().is_err());
        let r = Message::PreavisRecu { id: "r-1".into(), reponse_a: "p-1".into(), pret: false, attente_s: Some(30) };
        assert_eq!(Message::decoder(&r.encoder().unwrap()).unwrap(), r);
        let long = Message::PreavisRecu { id: "r-2".into(), reponse_a: "p-1".into(), pret: false, attente_s: Some(9999) };
        assert!(long.encoder().is_err());
    }

    #[test]
    fn aller_retour() {
        let m = Message::Progression {
            id: "m1".into(),
            travail: "20261115-whisper-ab12".into(),
            etape: "transcription".into(),
            pourcentage: 40,
            phrase: Some("Le Mac transcrit, 40 pour cent.".into()),
        };
        let o = m.encoder().unwrap();
        assert!(String::from_utf8_lossy(&o).contains("\"type\":\"progression\""));
        assert_eq!(Message::decoder(&o).unwrap(), m);
    }

    #[test]
    fn refuse_type_inconnu_et_champ_en_trop() {
        assert!(Message::decoder(br#"{"type":"executer","id":"x","commande":"rm -rf /"}"#).is_err());
        assert!(Message::decoder(br#"{"type":"travail_annonce","id":"x","travail":"t","shell":"ls"}"#).is_err());
    }

    #[test]
    fn nouveaux_types_aller_retour() {
        let exemples = [
            r#"{"type":"battement","id":"b","etat":"libre","capacites":["whisper"],"puissance_libre":80,"voix":["Thomas"],"session":{"verrouille":false,"inactif_s":12},"puissance":{"puissance":120.5,"disponible":80.0}}"#,
            r#"{"type":"battement","id":"b2","etat":"libre","capacites":[],"puissance_libre":50,"extensions":{"prismaforge":{"charge":0.2,"disque_libre_go":140.5}}}"#,
            r#"{"type":"travail_fini","id":"f","travail":"20261115-whisper-ab12"}"#,
            r#"{"type":"tickets","id":"t","ids":["t-1","t-2"]}"#,
            r#"{"type":"dire_fin","id":"d","reponse_a":"r1","ok":true,"taux":22050}"#,
            r#"{"type":"morceau","id":"m","flux":"r1","n":0,"donnees":"AAAA","fin":false,"piste":"numerique_banc_dmr","taux":8000}"#,
            r#"{"type":"tetra_demande","id":"r2","port":1234,"freq_hz":392512500,"gain":32,"secondes":12,"max_secondes":60,"ppm":0}"#,
            r#"{"type":"tetra_resultat","id":"x","reponse_a":"r2","ok":true,"reseau":{"mcc":208,"mnc":1},"bsch":3,"enc":["TEA1"],"clair":false,"resume":"Réseau vu.","duree":12.3}"#,
            r#"{"type":"numerique_demande","id":"r3","port":1234,"freq_hz":467238000,"gain":32.5,"secondes":8,"max_secondes":8,"ppm":0,"mode":"-fa","banc":true,"modes":["-fs","-fi"]}"#,
            r#"{"type":"numerique_resultat","id":"y","reponse_a":"r3","ok":true,"protocole":"DMR","meta":{"cc":1},"sync_hits":12,"voix_rms":340.5,"banc":["dmr"],"rendus":[{"mode":"-fs","protocole":"DMR","confirme":true,"hits":4,"rms":12.0,"chiffre":false,"voix":true}]}"#,
        ];
        for e in exemples {
            let m = Message::decoder(e.as_bytes()).unwrap_or_else(|x| panic!("{e} : {x}"));
            assert_eq!(Message::decoder(&m.encoder().unwrap()).unwrap(), m);
        }
    }

    #[test]
    fn nouveaux_types_refuses() {
        let refuses = [
            // une adresse à contacter n'existe pas en v2 : champ en trop
            r#"{"type":"tetra_demande","id":"r","host":"10.0.0.9","port":1234,"freq_hz":1,"gain":32,"secondes":12,"max_secondes":12,"ppm":0}"#,
            r#"{"type":"tetra_demande","id":"r","port":1234,"freq_hz":1,"gain":32,"secondes":12,"max_secondes":5,"ppm":0}"#,
            r#"{"type":"tetra_demande","id":"r","port":0,"freq_hz":1,"gain":32,"secondes":12,"max_secondes":12,"ppm":0}"#,
            r#"{"type":"numerique_demande","id":"r","port":1,"freq_hz":1,"gain":32,"secondes":8,"max_secondes":8,"ppm":0,"mode":"-fa; rm -rf /"}"#,
            r#"{"type":"tickets","id":"t","ids":["../secret"]}"#,
            r#"{"type":"morceau","id":"m","flux":"r","n":0,"donnees":"","fin":true,"piste":"../x"}"#,
            r#"{"type":"numerique_resultat","id":"y","reponse_a":"r","ok":true,"rendus":[{"mode":"-fs","inconnu":1}]}"#,
            r#"{"type":"dire_fin","id":"d","reponse_a":"r","ok":true,"commande":"say"}"#,
        ];
        for e in refuses {
            assert!(Message::decoder(e.as_bytes()).is_err(), "aurait dû être refusé : {e}");
        }
        let profond = format!("{}1{}", "[".repeat(PROFONDEUR_DONNEES + 2), "]".repeat(PROFONDEUR_DONNEES + 2));
        let m = format!(r#"{{"type":"tetra_resultat","id":"x","reponse_a":"r","ok":true,"activite":{profond}}}"#);
        assert!(Message::decoder(m.as_bytes()).is_err());
        let gros = format!(r#"{{"type":"tetra_resultat","id":"x","reponse_a":"r","ok":true,"activite":{{"a":"{}"}}}}"#,
                           "x".repeat(MAX_TEXTE + 1));
        assert!(Message::decoder(gros.as_bytes()).is_err());
    }

    #[test]
    fn refuse_chemins_et_limites() {
        assert!(Message::decoder(br#"{"type":"travail_annonce","id":"x","travail":"../../etc"}"#).is_err());
        assert!(Message::decoder(br#"{"type":"progression","id":"x","travail":"t","etape":"e","pourcentage":101}"#).is_err());
        let long = format!(r#"{{"type":"dire","id":"x","texte":"{}"}}"#, "a".repeat(MAX_TEXTE + 1));
        assert!(Message::decoder(long.as_bytes()).is_err());
    }

    #[test]
    fn personnages() {
        let e = r#"{"type":"personnage","id":"p1","action":"essai","nom":"Margot","description":"Voix de femme, douce."}"#;
        let m = Message::decoder(e.as_bytes()).unwrap();
        assert_eq!(Message::decoder(&m.encoder().unwrap()).unwrap(), m);
        Message::decoder(br#"{"type":"personnage","id":"p2","action":"enregistrer","nom":"Margot","essai":"a1b2"}"#)
            .unwrap();
        Message::decoder(br#"{"type":"dire_fin","id":"f","reponse_a":"p1","ok":true,"essai":"0123abcd"}"#).unwrap();
        assert!(Message::decoder(br#"{"type":"dire_fin","id":"f","reponse_a":"p1","ok":true,"essai":"a/b"}"#).is_err());
        let longue = format!(r#"{{"type":"personnage","id":"p","action":"essai","nom":"M","description":"{}"}}"#,
                             "a".repeat(MAX_DESCRIPTION + 1));
        for faux in [
            r#"{"type":"personnage","id":"p","action":"executer","nom":"M"}"#,
            r#"{"type":"personnage","id":"p","action":"essai","nom":""}"#,
            r#"{"type":"personnage","id":"p","action":"enregistrer","nom":"M","essai":"../x"}"#,
            r#"{"type":"personnage","id":"p","action":"essai","nom":"M","commande":"rm"}"#,
            longue.as_str(),
        ] {
            assert!(Message::decoder(faux.as_bytes()).is_err(), "{faux}");
        }
    }

    #[test]
    fn messages_de_validation() {
        let d = r#"{"type":"validation_demande","id":"v1","sujet":"ticket","charge":{"type":"ticket","titre":"Essai","plan":"x"}}"#;
        let m = Message::decoder(d.as_bytes()).unwrap();
        assert_eq!(Message::decoder(&m.encoder().unwrap()).unwrap(), m);
        let e = r#"{"type":"validation_reponse","id":"v2","reponse_a":"v1","erreur":"annulé"}"#;
        Message::decoder(e.as_bytes()).unwrap();
        // Ni objet ni erreur : refusé ; sujet qui n'est pas un nom simple : refusé.
        assert!(Message::decoder(br#"{"type":"validation_reponse","id":"v2","reponse_a":"v1"}"#).is_err());
        assert!(Message::decoder(br#"{"type":"validation_demande","id":"v1","sujet":"Ticket !","charge":{}}"#).is_err());
        // Charge trop grosse ou pas un objet : refusée.
        let gros = format!(r#"{{"type":"validation_demande","id":"v1","sujet":"ticket","charge":{{"plan":"{}"}}}}"#, "a".repeat(40_000));
        assert!(Message::decoder(gros.as_bytes()).is_err());
        assert!(Message::decoder(br#"{"type":"validation_demande","id":"v1","sujet":"ticket","charge":[1]}"#).is_err());
    }

    #[test]
    fn messages_d_interface() {
        let r = r#"{"type":"interface_requete","id":"i1","methode":"GET","chemin":"/api/tickets"}"#;
        let m = Message::decoder(r.as_bytes()).unwrap();
        assert_eq!(Message::decoder(&m.encoder().unwrap()).unwrap(), m);
        let p = r#"{"type":"interface_reponse","id":"i2","reponse_a":"i1","n":0,"fin":true,"statut":200,"type_contenu":"application/json","corps":"e30="}"#;
        Message::decoder(p.as_bytes()).unwrap();
        for faux in [
            r#"{"type":"interface_requete","id":"i1","methode":"DELETE","chemin":"/"}"#,
            r#"{"type":"interface_requete","id":"i1","methode":"GET","chemin":"api"}"#,
            r#"{"type":"interface_requete","id":"i1","methode":"GET","chemin":"/a
b"}"#,
            r#"{"type":"interface_reponse","id":"i2","reponse_a":"i1","n":0,"fin":true,"statut":42,"corps":""}"#,
        ] {
            assert!(Message::decoder(faux.as_bytes()).is_err(), "{faux}");
        }
        let gros = format!(r#"{{"type":"interface_reponse","id":"i2","reponse_a":"i1","n":0,"fin":true,"statut":200,"corps":"{}"}}"#, "A".repeat(48_004));
        assert!(Message::decoder(gros.as_bytes()).is_err());
    }
}
