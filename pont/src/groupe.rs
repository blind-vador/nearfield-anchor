//! Chiffrement de groupe par MLS (RFC 9420), au moyen d'OpenMLS.
//!
//! Un [`Membre`] porte une identité (texte libre choisi par le logiciel qui
//! l'utilise), une clé de signature MLS (Ed25519, distincte des clés du parc) et
//! ses groupes. Tout son état (clés, époques, groupes) s'exporte en un seul bloc
//! d'octets que le logiciel range lui-même ([`Membre::exporter`],
//! [`Membre::charger`]) : rien n'est écrit par ce module.
//!
//! Ce module ne sait pas qui a le droit d'être dans un groupe : c'est au
//! logiciel de vérifier un paquet de clés avant de l'ajouter ([`lire_paquet`])
//! et d'accepter ou non un changement de membres reçu (fonction `accepter` de
//! [`Membre::recevoir`]). Il refuse seulement ce qu'aucun usage ne demande : les
//! propositions isolées, les jonctions externes, et un membre qui changerait
//! d'identité ou de clé de signature.
//!
//! Suite : `MLS_128_DHKEMX25519_AES128GCM_SHA256_Ed25519`. Tous les messages
//! du groupe sont chiffrés (commits compris) ; l'arbre voyage dans l'accueil.

use std::collections::{BTreeSet, HashMap};

use openmls::prelude::tls_codec::{Deserialize as _, Serialize as _};
use openmls::prelude::*;
use openmls_basic_credential::SignatureKeyPair;
use openmls_rust_crypto::OpenMlsRustCrypto;
use openmls_traits::OpenMlsProvider;

use crate::{Erreur, Resultat};

const SUITE: Ciphersuite = Ciphersuite::MLS_128_DHKEMX25519_AES128GCM_SHA256_Ed25519;
const MAGIE: &[u8; 8] = b"NFMLS\x00\x00\x01";
/// Époques passées dont on garde les clés pour lire un message en retard.
const EPOQUES_PASSEES: usize = 3;
/// Taille maximale d'un état exporté (garde-fou à la lecture).
const ETAT_MAX: usize = 64 * 1024 * 1024;

fn g(e: impl std::fmt::Display) -> Erreur {
    Erreur::Groupe(e.to_string())
}

/// Un membre de groupe et ce qu'on sait de lui.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Personne {
    pub identite: String,
    /// Clé publique de signature MLS (Ed25519, 32 octets).
    pub cle: Vec<u8>,
}

/// Changement de membres proposé par un commit reçu, avant qu'il soit appliqué.
#[derive(Debug, Clone)]
pub struct Changement {
    pub groupe: String,
    /// Le membre qui a fait le commit.
    pub de: Personne,
    pub ajoutes: Vec<Personne>,
    pub retires: Vec<Personne>,
    /// Époque qui suivra le commit.
    pub epoque: u64,
}

/// Ce qu'a donné un message reçu.
#[derive(Debug, Clone)]
pub enum Recu {
    Application { groupe: String, de: Personne, donnees: Vec<u8> },
    Commit { changement: Changement, accepte: bool, exclu: bool },
}

/// Ce que rend la création d'un commit qui ajoute des membres.
#[derive(Debug, Clone)]
pub struct Ajout {
    pub commit: Vec<u8>,
    pub bienvenue: Vec<u8>,
}

pub struct Membre {
    fournisseur: OpenMlsRustCrypto,
    signataire: SignatureKeyPair,
    identite: String,
    groupes: HashMap<String, MlsGroup>,
}

fn identite_de(c: &Credential) -> Resultat<String> {
    let basique = BasicCredential::try_from(c.clone()).map_err(|_| g("titre de membre non reconnu"))?;
    String::from_utf8(basique.identity().to_vec()).map_err(|_| g("identité de membre illisible"))
}

fn personne(c: &Credential, cle: &[u8]) -> Resultat<Personne> {
    Ok(Personne { identite: identite_de(c)?, cle: cle.to_vec() })
}

fn nom_valide(texte: &str, quoi: &str) -> Resultat<()> {
    if texte.is_empty() || texte.len() > 200 || texte.chars().any(|c| c.is_control()) {
        return Err(g(format!("{quoi} invalide")));
    }
    Ok(())
}

fn config_rejoindre() -> MlsGroupJoinConfig {
    MlsGroupJoinConfig::builder()
        .use_ratchet_tree_extension(true)
        .wire_format_policy(PURE_CIPHERTEXT_WIRE_FORMAT_POLICY)
        .max_past_epochs(EPOQUES_PASSEES)
        .build()
}

fn serialiser(m: &MlsMessageOut) -> Resultat<Vec<u8>> {
    m.tls_serialize_detached().map_err(g)
}

fn message_entrant(octets: &[u8]) -> Resultat<MlsMessageIn> {
    MlsMessageIn::tls_deserialize_exact(octets).map_err(|_| g("message de groupe illisible"))
}

/// Lit et vérifie un paquet de clés (signature, suite) ; rend son porteur.
pub fn lire_paquet(octets: &[u8]) -> Resultat<Personne> {
    let paquet = valider_paquet(octets)?;
    let feuille = paquet.leaf_node();
    personne(feuille.credential(), feuille.signature_key().as_slice())
}

fn valider_paquet(octets: &[u8]) -> Resultat<KeyPackage> {
    let entrant = KeyPackageIn::tls_deserialize_exact(octets).map_err(|_| g("paquet de clés illisible"))?;
    let fournisseur = OpenMlsRustCrypto::default();
    let paquet = entrant
        .validate(fournisseur.crypto(), ProtocolVersion::Mls10)
        .map_err(|e| g(format!("paquet de clés refusé : {e}")))?;
    if paquet.ciphersuite() != SUITE {
        return Err(g("paquet de clés d'une autre suite"));
    }
    Ok(paquet)
}

// ---------------------------------------------------------------- état exporté

fn ecrire_bloc(sortie: &mut Vec<u8>, octets: &[u8]) {
    sortie.extend_from_slice(&(octets.len() as u32).to_be_bytes());
    sortie.extend_from_slice(octets);
}

struct Lecteur<'a> {
    reste: &'a [u8],
}

impl<'a> Lecteur<'a> {
    fn u32(&mut self) -> Resultat<usize> {
        if self.reste.len() < 4 {
            return Err(g("état du groupe tronqué"));
        }
        let (tete, reste) = self.reste.split_at(4);
        self.reste = reste;
        Ok(u32::from_be_bytes([tete[0], tete[1], tete[2], tete[3]]) as usize)
    }

    fn bloc(&mut self) -> Resultat<&'a [u8]> {
        let n = self.u32()?;
        if self.reste.len() < n {
            return Err(g("état du groupe tronqué"));
        }
        let (tete, reste) = self.reste.split_at(n);
        self.reste = reste;
        Ok(tete)
    }
}

impl Membre {
    /// Nouveau membre, sans groupe, avec une clé de signature neuve.
    pub fn nouveau(identite: &str) -> Resultat<Self> {
        nom_valide(identite, "identité")?;
        let fournisseur = OpenMlsRustCrypto::default();
        let signataire = SignatureKeyPair::new(SUITE.signature_algorithm()).map_err(g)?;
        signataire.store(fournisseur.storage()).map_err(g)?;
        Ok(Membre { fournisseur, signataire, identite: identite.to_string(), groupes: HashMap::new() })
    }

    /// Tout l'état, à ranger par le logiciel (il contient des clés privées).
    pub fn exporter(&self) -> Resultat<Vec<u8>> {
        let mut sortie = MAGIE.to_vec();
        ecrire_bloc(&mut sortie, self.identite.as_bytes());
        ecrire_bloc(&mut sortie, self.signataire.public());
        let noms: BTreeSet<&String> = self.groupes.keys().collect();
        sortie.extend_from_slice(&(noms.len() as u32).to_be_bytes());
        for nom in noms {
            ecrire_bloc(&mut sortie, nom.as_bytes());
        }
        let valeurs = self.fournisseur.storage().values.read().map_err(|_| g("stockage verrouillé"))?;
        let mut cles: Vec<&Vec<u8>> = valeurs.keys().collect();
        cles.sort();
        sortie.extend_from_slice(&(cles.len() as u32).to_be_bytes());
        for cle in cles {
            ecrire_bloc(&mut sortie, cle);
            ecrire_bloc(&mut sortie, &valeurs[cle]);
        }
        Ok(sortie)
    }

    pub fn charger(octets: &[u8]) -> Resultat<Self> {
        if octets.len() > ETAT_MAX || !octets.starts_with(MAGIE) {
            return Err(g("état du groupe illisible"));
        }
        let mut l = Lecteur { reste: &octets[MAGIE.len()..] };
        let identite = String::from_utf8(l.bloc()?.to_vec()).map_err(|_| g("identité illisible"))?;
        let publique = l.bloc()?.to_vec();
        let nb_groupes = l.u32()?;
        let mut noms = Vec::new();
        for _ in 0..nb_groupes {
            noms.push(String::from_utf8(l.bloc()?.to_vec()).map_err(|_| g("nom de groupe illisible"))?);
        }
        let fournisseur = OpenMlsRustCrypto::default();
        {
            let nb = l.u32()?;
            let mut valeurs = fournisseur.storage().values.write().map_err(|_| g("stockage verrouillé"))?;
            for _ in 0..nb {
                let cle = l.bloc()?.to_vec();
                let valeur = l.bloc()?.to_vec();
                valeurs.insert(cle, valeur);
            }
        }
        if !l.reste.is_empty() {
            return Err(g("état du groupe : octets en trop"));
        }
        let signataire = SignatureKeyPair::read(fournisseur.storage(), &publique, SUITE.signature_algorithm())
            .ok_or_else(|| g("clé de signature absente de l'état"))?;
        let mut groupes = HashMap::new();
        for nom in noms {
            let groupe = MlsGroup::load(fournisseur.storage(), &GroupId::from_slice(nom.as_bytes()))
                .map_err(g)?
                .ok_or_else(|| g(format!("groupe {nom} absent de l'état")))?;
            groupes.insert(nom, groupe);
        }
        Ok(Membre { fournisseur, signataire, identite, groupes })
    }

    pub fn identite(&self) -> &str {
        &self.identite
    }

    pub fn cle_signature(&self) -> &[u8] {
        self.signataire.public()
    }

    fn titre(&self) -> CredentialWithKey {
        CredentialWithKey {
            credential: BasicCredential::new(self.identite.as_bytes().to_vec()).into(),
            signature_key: self.signataire.public().into(),
        }
    }

    /// Un paquet de clés à donner à qui veut nous ajouter à un groupe.
    pub fn paquet(&mut self) -> Resultat<Vec<u8>> {
        let paquet = KeyPackage::builder()
            .build(SUITE, &self.fournisseur, &self.signataire, self.titre())
            .map_err(g)?;
        paquet.key_package().tls_serialize_detached().map_err(g)
    }

    pub fn groupes(&self) -> Vec<String> {
        let mut noms: Vec<String> = self.groupes.keys().cloned().collect();
        noms.sort();
        noms
    }

    fn groupe_lu(&self, nom: &str) -> Resultat<&MlsGroup> {
        self.groupes.get(nom).ok_or_else(|| g(format!("groupe inconnu : {nom}")))
    }

    /// Crée un groupe dont on est le seul membre.
    pub fn creer(&mut self, nom: &str) -> Resultat<()> {
        nom_valide(nom, "nom de groupe")?;
        if self.groupes.contains_key(nom) {
            return Err(g(format!("groupe déjà connu : {nom}")));
        }
        let groupe = MlsGroup::builder()
            .with_group_id(GroupId::from_slice(nom.as_bytes()))
            .ciphersuite(SUITE)
            .use_ratchet_tree_extension(true)
            .with_wire_format_policy(PURE_CIPHERTEXT_WIRE_FORMAT_POLICY)
            .max_past_epochs(EPOQUES_PASSEES)
            .build(&self.fournisseur, &self.signataire, self.titre())
            .map_err(g)?;
        self.groupes.insert(nom.to_string(), groupe);
        Ok(())
    }

    pub fn membres(&self, nom: &str) -> Resultat<Vec<Personne>> {
        self.groupe_lu(nom)?.members().map(|m| personne(&m.credential, &m.signature_key)).collect()
    }

    pub fn epoque(&self, nom: &str) -> Resultat<u64> {
        Ok(self.groupe_lu(nom)?.epoch().as_u64())
    }

    /// Faux quand on a été retiré du groupe.
    pub fn actif(&self, nom: &str) -> Resultat<bool> {
        Ok(self.groupe_lu(nom)?.is_active())
    }

    /// Un commit qui reste à confirmer ([`Membre::confirmer`]) ou à annuler.
    pub fn en_attente(&self, nom: &str) -> Resultat<bool> {
        Ok(self.groupe_lu(nom)?.pending_commit().is_some())
    }

    /// Commit d'ajout et message d'accueil des nouveaux membres. Le commit reste
    /// en attente : [`Membre::confirmer`] une fois qu'il est publié dans l'ordre
    /// du groupe, [`Membre::annuler`] s'il ne l'est pas.
    ///
    /// Un paquet dont l'identité est déjà dans le groupe la REMPLACE (même
    /// commit : retrait de l'ancienne feuille, ajout de la nouvelle) : c'est le
    /// membre qui a perdu son état et revient. Les paquets d'un appel sont soit
    /// tous des ajouts, soit tous des remplacements.
    pub fn ajouter(&mut self, nom: &str, paquets: &[Vec<u8>]) -> Resultat<Ajout> {
        if paquets.is_empty() {
            return Err(g("aucun paquet de clés"));
        }
        let paquets: Vec<KeyPackage> = paquets.iter().map(|p| valider_paquet(p)).collect::<Resultat<_>>()?;
        let (fournisseur, signataire, moi) = (&self.fournisseur, &self.signataire, &self.identite);
        let groupe = self.groupes.get_mut(nom).ok_or_else(|| g(format!("groupe inconnu : {nom}")))?;
        if groupe.pending_commit().is_some() {
            return Err(g("un commit attend déjà d'être confirmé"));
        }
        let mut vus = BTreeSet::new();
        let mut anciennes = Vec::new();
        for p in &paquets {
            let id = identite_de(p.leaf_node().credential())?;
            if id == *moi {
                return Err(g("on ne s'ajoute pas soi-même"));
            }
            if !vus.insert(id.clone()) {
                return Err(g(format!("{id} est donné deux fois")));
            }
            if let Some(m) = groupe.members().find(|m| identite_de(&m.credential).ok().as_deref() == Some(id.as_str())) {
                anciennes.push(m.index);
            }
        }
        let (commit, bienvenue) = if anciennes.is_empty() {
            let (c, b, _) = groupe.add_members(fournisseur, signataire, &paquets).map_err(g)?;
            (c, b)
        } else if anciennes.len() == paquets.len() {
            let m = groupe.swap_members(fournisseur, signataire, &anciennes, &paquets).map_err(g)?;
            (m.commit, m.welcome)
        } else {
            return Err(g("ajouts et remplacements à faire séparément"));
        };
        Ok(Ajout { commit: serialiser(&commit)?, bienvenue: serialiser(&bienvenue)? })
    }

    /// Commit qui retire ces identités du groupe (nouvelle époque : elles ne
    /// lisent plus rien de ce qui suit). En attente, comme [`Membre::ajouter`].
    pub fn retirer(&mut self, nom: &str, identites: &[String]) -> Resultat<Vec<u8>> {
        if identites.is_empty() {
            return Err(g("personne à retirer"));
        }
        if identites.iter().any(|i| *i == self.identite) {
            return Err(g("on ne se retire pas soi-même d'un groupe"));
        }
        let (fournisseur, signataire) = (&self.fournisseur, &self.signataire);
        let groupe = self.groupes.get_mut(nom).ok_or_else(|| g(format!("groupe inconnu : {nom}")))?;
        if groupe.pending_commit().is_some() {
            return Err(g("un commit attend déjà d'être confirmé"));
        }
        let mut feuilles = Vec::new();
        for id in identites {
            let m = groupe
                .members()
                .find(|m| identite_de(&m.credential).ok().as_deref() == Some(id.as_str()))
                .ok_or_else(|| g(format!("{id} n'est pas dans le groupe")))?;
            feuilles.push(m.index);
        }
        let (commit, _, _) = groupe.remove_members(fournisseur, signataire, &feuilles).map_err(g)?;
        serialiser(&commit)
    }

    /// Un commit en attente vient d'être publié : on passe à l'époque suivante.
    pub fn confirmer(&mut self, nom: &str) -> Resultat<()> {
        let fournisseur = &self.fournisseur;
        let groupe = self.groupes.get_mut(nom).ok_or_else(|| g(format!("groupe inconnu : {nom}")))?;
        if groupe.pending_commit().is_none() {
            return Err(g("aucun commit en attente"));
        }
        groupe.merge_pending_commit(fournisseur).map_err(g)
    }

    /// Un commit en attente n'a pas été publié (un autre est passé avant).
    pub fn annuler(&mut self, nom: &str) -> Resultat<()> {
        let fournisseur = &self.fournisseur;
        let groupe = self.groupes.get_mut(nom).ok_or_else(|| g(format!("groupe inconnu : {nom}")))?;
        groupe.clear_pending_commit(fournisseur.storage()).map_err(g)
    }

    /// Entre dans un groupe par un message d'accueil ; rend le nom du groupe.
    /// Le logiciel vérifie ensuite les membres ([`Membre::membres`]) et peut
    /// [`Membre::oublier`] le groupe s'ils ne lui conviennent pas.
    pub fn rejoindre(&mut self, bienvenue: &[u8]) -> Resultat<String> {
        let accueil = match message_entrant(bienvenue)?.extract() {
            MlsMessageBodyIn::Welcome(w) => w,
            _ => return Err(g("ce n'est pas un message d'accueil")),
        };
        let prepare = StagedWelcome::new_from_welcome(&self.fournisseur, &config_rejoindre(), accueil, None)
            .map_err(|e| g(format!("accueil refusé : {e}")))?;
        let groupe = prepare.into_group(&self.fournisseur).map_err(|e| g(format!("accueil refusé : {e}")))?;
        let nom = String::from_utf8(groupe.group_id().as_slice().to_vec()).map_err(|_| g("nom de groupe illisible"))?;
        nom_valide(&nom, "nom de groupe")?;
        if self.groupes.contains_key(&nom) {
            return Err(g(format!("groupe déjà connu : {nom}")));
        }
        self.groupes.insert(nom.clone(), groupe);
        Ok(nom)
    }

    /// Chiffre des données pour tous les membres du groupe.
    pub fn chiffrer(&mut self, nom: &str, donnees: &[u8]) -> Resultat<Vec<u8>> {
        let (fournisseur, signataire) = (&self.fournisseur, &self.signataire);
        let groupe = self.groupes.get_mut(nom).ok_or_else(|| g(format!("groupe inconnu : {nom}")))?;
        let m = groupe.create_message(fournisseur, signataire, donnees).map_err(g)?;
        serialiser(&m)
    }

    /// Nom du groupe auquel s'adresse un message (sans le déchiffrer).
    pub fn groupe_du_message(octets: &[u8]) -> Resultat<String> {
        let proto = message_entrant(octets)?.try_into_protocol_message().map_err(|_| g("message de groupe illisible"))?;
        String::from_utf8(proto.group_id().as_slice().to_vec()).map_err(|_| g("nom de groupe illisible"))
    }

    /// Traite un message du groupe. Pour un commit, `accepter` voit le
    /// changement de membres avant qu'il s'applique ; s'il le refuse, le groupe
    /// reste à son époque (et ne pourra plus suivre : au logiciel de le dire).
    pub fn recevoir(&mut self, octets: &[u8], accepter: impl FnOnce(&Changement) -> bool) -> Resultat<Recu> {
        let proto = message_entrant(octets)?.try_into_protocol_message().map_err(|_| g("message de groupe illisible"))?;
        let nom = String::from_utf8(proto.group_id().as_slice().to_vec()).map_err(|_| g("nom de groupe illisible"))?;
        let fournisseur = &self.fournisseur;
        let groupe = self.groupes.get_mut(&nom).ok_or_else(|| g(format!("groupe inconnu : {nom}")))?;
        let traite = groupe.process_message(fournisseur, proto).map_err(|e| g(format!("message refusé : {e}")))?;
        let auteur_index = match traite.sender() {
            Sender::Member(i) => *i,
            _ => return Err(g("message d'un expéditeur hors du groupe")),
        };
        let auteur = groupe.member_at(auteur_index).ok_or_else(|| g("expéditeur inconnu"))?;
        let de = personne(&auteur.credential, &auteur.signature_key)?;
        if identite_de(traite.credential())? != de.identite {
            return Err(g("titre de l'expéditeur incohérent"));
        }
        match traite.into_content() {
            ProcessedMessageContent::ApplicationMessage(a) => {
                Ok(Recu::Application { groupe: nom, de, donnees: a.into_bytes() })
            }
            ProcessedMessageContent::StagedCommitMessage(engage) => {
                if engage.update_proposals().next().is_some()
                    || engage.psk_proposals().next().is_some()
                {
                    return Err(g("commit refusé : propositions non prévues"));
                }
                if let Some(feuille) = engage.update_path_leaf_node() {
                    if identite_de(feuille.credential())? != de.identite
                        || feuille.signature_key().as_slice() != de.cle.as_slice()
                    {
                        return Err(g("commit refusé : l'auteur change d'identité ou de clé"));
                    }
                }
                let ajoutes = engage
                    .add_proposals()
                    .map(|p| {
                        let f = p.add_proposal().key_package().leaf_node();
                        personne(f.credential(), f.signature_key().as_slice())
                    })
                    .collect::<Resultat<Vec<_>>>()?;
                let mut retires = Vec::new();
                for p in engage.remove_proposals() {
                    let m = groupe
                        .member_at(p.remove_proposal().removed())
                        .ok_or_else(|| g("commit refusé : membre retiré inconnu"))?;
                    retires.push(personne(&m.credential, &m.signature_key)?);
                }
                let changement = Changement {
                    groupe: nom,
                    de,
                    ajoutes,
                    retires,
                    epoque: engage.epoch().as_u64(),
                };
                if !accepter(&changement) {
                    return Ok(Recu::Commit { changement, accepte: false, exclu: false });
                }
                let exclu = engage.self_removed();
                groupe.merge_staged_commit(fournisseur, *engage).map_err(g)?;
                Ok(Recu::Commit { changement, accepte: true, exclu })
            }
            ProcessedMessageContent::ProposalMessage(_) => Err(g("proposition isolée refusée")),
            _ => Err(g("message de groupe non prévu")),
        }
    }

    /// Oublie un groupe (retiré, refusé, ou équipe quittée).
    pub fn oublier(&mut self, nom: &str) -> Resultat<()> {
        let fournisseur = &self.fournisseur;
        if let Some(mut groupe) = self.groupes.remove(nom) {
            groupe.delete(fournisseur.storage()).map_err(g)?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tout_accepter(_: &Changement) -> bool {
        true
    }

    #[test]
    fn groupe_de_trois_puis_depart() {
        let mut a = Membre::nouveau("alice").unwrap();
        let mut b = Membre::nouveau("bob").unwrap();
        let mut c = Membre::nouveau("chloe").unwrap();
        a.creer("equipe-1").unwrap();

        let pb = b.paquet().unwrap();
        assert_eq!(lire_paquet(&pb).unwrap(), Personne { identite: "bob".into(), cle: b.cle_signature().to_vec() });
        let ajout = a.ajouter("equipe-1", &[pb]).unwrap();
        assert!(a.en_attente("equipe-1").unwrap());
        a.confirmer("equipe-1").unwrap();
        assert_eq!(b.rejoindre(&ajout.bienvenue).unwrap(), "equipe-1");
        assert_eq!(a.epoque("equipe-1").unwrap(), b.epoque("equipe-1").unwrap());

        // Bob ajoute Chloé ; Alice reçoit le commit.
        let ajout = b.ajouter("equipe-1", &[c.paquet().unwrap()]).unwrap();
        b.confirmer("equipe-1").unwrap();
        let mut vu = None;
        match a.recevoir(&ajout.commit, |ch| {
            vu = Some(ch.clone());
            true
        }).unwrap() {
            Recu::Commit { accepte: true, exclu: false, .. } => {}
            autre => panic!("{autre:?}"),
        }
        let vu = vu.unwrap();
        assert_eq!(vu.de.identite, "bob");
        assert_eq!(vu.ajoutes[0].identite, "chloe");
        c.rejoindre(&ajout.bienvenue).unwrap();
        assert_eq!(c.membres("equipe-1").unwrap().len(), 3);

        // Message chiffré lu par tous, état exporté puis rechargé au milieu.
        let m = c.chiffrer("equipe-1", b"plan 12").unwrap();
        let mut a = Membre::charger(&a.exporter().unwrap()).unwrap();
        for lecteur in [&mut a, &mut b] {
            match lecteur.recevoir(&m, tout_accepter).unwrap() {
                Recu::Application { de, donnees, .. } => {
                    assert_eq!(de.identite, "chloe");
                    assert_eq!(donnees, b"plan 12");
                }
                autre => panic!("{autre:?}"),
            }
        }

        // Alice retire Chloé : nouvelle époque, Chloé ne lit plus rien.
        let commit = a.retirer("equipe-1", &["chloe".into()]).unwrap();
        a.confirmer("equipe-1").unwrap();
        match b.recevoir(&commit, tout_accepter).unwrap() {
            Recu::Commit { changement, accepte: true, exclu: false } => {
                assert_eq!(changement.retires[0].identite, "chloe")
            }
            autre => panic!("{autre:?}"),
        }
        match c.recevoir(&commit, tout_accepter).unwrap() {
            Recu::Commit { exclu: true, .. } => {}
            autre => panic!("{autre:?}"),
        }
        assert!(!c.actif("equipe-1").unwrap());
        let secret = a.chiffrer("equipe-1", b"apres le depart").unwrap();
        assert!(c.recevoir(&secret, tout_accepter).is_err());
        match b.recevoir(&secret, tout_accepter).unwrap() {
            Recu::Application { donnees, .. } => assert_eq!(donnees, b"apres le depart"),
            autre => panic!("{autre:?}"),
        }
        assert_eq!(b.membres("equipe-1").unwrap().len(), 2);

        // Bob perd son état : un nouveau Bob revient, Alice le remplace.
        let mut b2 = Membre::nouveau("bob").unwrap();
        let ajout = a.ajouter("equipe-1", &[b2.paquet().unwrap()]).unwrap();
        a.confirmer("equipe-1").unwrap();
        b2.rejoindre(&ajout.bienvenue).unwrap();
        let ids: Vec<String> = a.membres("equipe-1").unwrap().into_iter().map(|p| p.identite).collect();
        assert_eq!(ids.len(), 2);
        assert_eq!(a.membres("equipe-1").unwrap().iter().find(|p| p.identite == "bob").unwrap().cle, b2.cle_signature());
        match b.recevoir(&ajout.commit, tout_accepter).unwrap() {
            Recu::Commit { changement, exclu: true, .. } => {
                assert_eq!(changement.retires[0].identite, "bob");
                assert_eq!(changement.ajoutes[0].identite, "bob");
            }
            autre => panic!("{autre:?}"),
        }
        let m = b2.chiffrer("equipe-1", b"de retour").unwrap();
        match a.recevoir(&m, tout_accepter).unwrap() {
            Recu::Application { donnees, .. } => assert_eq!(donnees, b"de retour"),
            autre => panic!("{autre:?}"),
        }
    }

    #[test]
    fn commit_refuse_et_commit_annule() {
        let mut a = Membre::nouveau("alice").unwrap();
        let mut b = Membre::nouveau("bob").unwrap();
        let mut c = Membre::nouveau("chloe").unwrap();
        a.creer("g").unwrap();
        let ajout = a.ajouter("g", &[b.paquet().unwrap()]).unwrap();
        a.confirmer("g").unwrap();
        b.rejoindre(&ajout.bienvenue).unwrap();

        // Alice et Bob font chacun un commit ; celui de Bob passe, Alice annule le sien.
        let pc = c.paquet().unwrap();
        let a_perdu = a.ajouter("g", &[pc.clone()]).unwrap();
        let gagne = b.ajouter("g", &[pc]).unwrap();
        b.confirmer("g").unwrap();
        a.annuler("g").unwrap();
        assert!(!a.en_attente("g").unwrap());
        drop(a_perdu);
        // Alice refuse le commit de Bob : elle reste à l'ancienne époque.
        match a.recevoir(&gagne.commit, |_| false).unwrap() {
            Recu::Commit { accepte: false, .. } => {}
            autre => panic!("{autre:?}"),
        }
        assert_eq!(a.epoque("g").unwrap() + 1, b.epoque("g").unwrap());
    }

    #[test]
    fn refus_divers() {
        let mut a = Membre::nouveau("alice").unwrap();
        assert!(Membre::nouveau("").is_err());
        assert!(a.creer("bad\nnom").is_err());
        a.creer("g").unwrap();
        assert!(a.creer("g").is_err());
        assert!(a.retirer("g", &["alice".into()]).is_err());
        assert!(a.retirer("g", &["inconnu".into()]).is_err());
        assert!(lire_paquet(b"n'importe quoi").is_err());
        let mut p = a.paquet().unwrap();
        let dernier = p.len() - 1;
        p[dernier] ^= 1;
        assert!(lire_paquet(&p).is_err());
        let soi = a.paquet().unwrap();
        assert!(a.ajouter("g", &[soi]).is_err()); // déjà membre
        assert!(Membre::charger(b"NFMLS\x00\x00\x01").is_err());
        let etat = a.exporter().unwrap();
        assert!(Membre::charger(&etat[..etat.len() - 3]).is_err());
        let a2 = Membre::charger(&etat).unwrap();
        assert_eq!(a2.groupes(), vec!["g".to_string()]);
        assert_eq!(a2.cle_signature(), a.cle_signature());
        assert_eq!(Membre::groupe_du_message(&a.chiffrer("g", b"x").unwrap()).unwrap(), "g");
    }
}
