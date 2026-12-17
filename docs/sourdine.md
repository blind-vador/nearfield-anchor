# Sourdine de la console

Ctrl + Échap bascule la sortie générale ALSA de Nearfield. Un bip grave indique
la mise en sourdine, deux bips ascendants le retour du son et trois bips graves
un échec de commutation. En sourdine, les touches ordinaires émettent un bip
sans saisir de commandes. La répétition automatique ne répète pas le bip.

La surveillance et les journaux restent actifs. Les alarmes aussi deviennent
inaudibles. La sourdine ne les acquitte pas. Une capture peut toujours contenir
le son produit avant l'interrupteur. Les programmes qui ouvrent directement
le périphérique matériel en contournant la sortie par défaut restent hors de
son contrôle.

La console utilise le clavier USB local via evdev. Le fichier config/asound.conf
installé par install.sh sur les Pi équipés de la carte ALSA Device définit
nearfield_sortie et nearfield_bip. Pour une mise à jour manuelle, sauvegarder
la configuration ALSA avant d'intégrer ces deux sorties et le routage par
défaut. Les lecteurs déjà ouverts doivent rouvrir leur sortie.

La commande santé distingue les services en marche des relevés météo et
Vigicrues absents ou incomplets. Une indisponibilité de la source ne constitue
jamais une levée de vigilance.
