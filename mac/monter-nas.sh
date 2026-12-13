#!/bin/bash
# Montage des partages Samba du NAS sur le Mac, sous /Volumes/<partage>
# (agent launchd local.nearfield.disques, toutes les 5 minutes ; mac/install-mac.sh).
#
# Usage : monter-nas.sh <hote> <compte> [partage...]     (defaut : server stockage)
# Identifiants : ceux du trousseau (Finder > Se connecter au serveur, une fois).
#
# 2026-12-13 (le Mac n'atteignait plus le NAS) : apres une coupure reseau, macOS
# avait remonte le partage sous /Volumes/server-2 ; l'ancienne ligne de l'agent
# ne cherchait que /Volumes/server, relancait un « mount volume » qui n'a jamais
# rendu la main (NetAuth fige), et launchd ne relance pas un agent encore en
# cours : plus rien remonte pendant six heures, ni server a sa place (depots git,
# Prismalab), ni stockage (Prismaforge parcourait tout le NAS pour trouver ses
# comptes et son etat depassait les 20 s du pont). Desormais :
#   - chaque montage a un delai ; un « mount volume » bloque est abandonne et dit ;
#   - un partage monte sous un autre nom est ramene a /Volumes/<partage> des que
#     ce nom est libre ;
#   - un dossier fantome /Volumes/<partage> (reste d'un montage avorte, que seul
#     root peut retirer) est signale avec la commande qui l'enleve.
HOTE="$1"
COMPTE="$2"
shift 2 2>/dev/null
PARTAGES="${*:-server stockage}"
DELAI="${NF_DELAI_MONTAGE:-60}"
VOLUMES="${NF_VOLUMES:-/Volumes}"
MOUNT="${NF_MOUNT:-/sbin/mount}"
UMOUNT="${NF_UMOUNT:-/sbin/umount}"
OSASCRIPT="${NF_OSASCRIPT:-/usr/bin/osascript}"
NC="${NF_NC:-/usr/bin/nc}"
ATTENTE="${NF_ATTENTE_NAS:-60}"     # essais de 5 s avant de renoncer (5 min)

dire() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }

if [ -z "$HOTE" ] || [ -z "$COMPTE" ]; then
    dire "usage : monter-nas.sh <hote> <compte> [partage...]"
    exit 2
fi

joignable=0
i=0
while [ "$i" -lt "$ATTENTE" ]; do
    if "$NC" -z -G 2 "$HOTE" 445 >/dev/null 2>&1; then joignable=1; break; fi
    i=$((i + 1))
    sleep 5
done
if [ "$joignable" = 0 ]; then
    dire "NAS $HOTE injoignable (port 445) : rien a monter"
    exit 0
fi

# Point de montage actuel du partage, ou rien (casse ignoree, compte facultatif).
point_de() {
    "$MOUNT" | awk -v cible="$(echo "$HOTE/$1" | tr '[:upper:]' '[:lower:]')" '
        / \((smbfs|cifs)/ {
            src = tolower($1); sub(/^\/\/[^@\/]*@/, "//", src); sub(/^\/\//, "", src)
            if (src != cible) next
            ligne = $0; sub(/^[^ ]+ on /, "", ligne); sub(/ \((smbfs|cifs).*$/, "", ligne)
            print ligne; exit
        }'
}

# Lance sans jamais attendre plus de DELAI secondes ; rend 142 si abandonne.
avec_delai() {
    perl -e '$d = shift; alarm $d; exec @ARGV or exit 127' "$DELAI" "$@"
}

for s in $PARTAGES; do
    voulu="$VOLUMES/$s"
    point="$(point_de "$s")"
    if [ "$point" = "$voulu" ]; then
        continue
    fi
    if [ -n "$point" ]; then
        if [ -e "$voulu" ]; then
            dire "$s monte sous $point ; $voulu existe deja sans etre un montage (dossier fantome)." \
                 "Pour le retirer : sudo rmdir \"$voulu\""
            continue
        fi
        dire "$s monte sous $point au lieu de $voulu : demonte pour le remonter a sa place"
        if ! avec_delai "$UMOUNT" "$point" >/dev/null 2>&1; then
            dire "$point occupe, demontage refuse : on le laisse"
            continue
        fi
    elif [ -e "$voulu" ]; then
        dire "$voulu existe sans etre un montage (dossier fantome) : macOS montera $s sous un autre nom." \
             "Pour le retirer : sudo rmdir \"$voulu\""
    fi
    avec_delai "$OSASCRIPT" -e "mount volume \"smb://$COMPTE@$HOTE/$s\"" >/dev/null 2>&1
    code=$?
    point="$(point_de "$s")"
    if [ -n "$point" ]; then
        dire "$s monte sous $point"
    elif [ "$code" = 142 ]; then
        dire "$s : « mount volume » sans reponse en $DELAI s (assistant de connexion de macOS, NetAuth, bloque ?)," \
             "nouvel essai dans 5 minutes"
    else
        dire "$s : montage refuse (code $code) ; identifiants dans le trousseau ? (Finder > Se connecter au serveur)"
    fi
done
exit 0
