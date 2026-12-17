# Ventilateurs du Pi

Ouvrir le menu vocal avec `ventilo`, `ventilateur` ou `réglage du refroidissement`.
La commande `état ventilo` lit le diagnostic sans ouvrir le menu.
Pour le ventilateur de pièce de l’imprimante, utiliser `ventilateur imprimante`,
`ventilo 50` ou `coupe le ventilo`.

- Haut, bas ou Tab parcourent les températures, les vitesses et les actions.
- Gauche et droite changent une température de 1 °C ou une consigne de 5 points.
- Entrée sélectionne l’action. « Reprendre la proposition » recharge les valeurs suggérées dans le menu.
  « Enregistrer et activer » valide les quatre paliers pour les sorties compatibles détectées.
- T ou « Tester les ventilateurs » lance le test. Échap interrompt le test ou quitte le menu.
- « Désactiver la régulation Nearfield » restitue la commande d’origine.

La proposition utilise la médiane et le 95e centile des températures consignées par
le scanner pendant ses décodages sur les dernières 24 heures. Ce sont des mesures
en charge, susceptibles de varier selon l’activité radio. Sous dix mesures,
les seuils proposés sont de 40, 50, 60 et 70 °C. Les consignes initiales sont de
40, 60, 80 et 100 %. Sous le premier palier la consigne est de 30 %.
Une hystérésis de 2 °C limite les basculements. La pleine puissance est imposée
à 70 °C ou si la lecture de température disparaît pendant la régulation.
Ces pourcentages représentent des consignes, la vitesse réelle dépend du matériel.

Le test conserve les réglages pendant cinq bips, augmente la consigne pendant
30 secondes, puis émet cinq bips plus aigus à pleine puissance. Le plancher
thermique reste prioritaire. La vitesse peut donc déjà être maximale.
Le test rétablit ensuite les réglages, y compris sur Échap ou erreur de lecture.

## Détection et limites

La console interroge les interfaces Linux thermal et hwmon, y compris les
tachymètres. Elle accepte les sorties accessibles des pilotes dédiés
`pwmfan`, `pwm_fan` et `gpio_fan` en commande manuelle. Un ventilateur GPIO
à deux états reste limité à ces états. Si un ventilateur est associé au
gouverneur thermique Linux, Nearfield laisse la régulation au système.
Les autres sorties PWM exigent une identification préalable. Aucune broche
inconnue ne reçoit de signal. Un ventilateur alimenté directement peut
tourner sans apparaître dans le diagnostic.

Les réglages restent locaux à la machine dans `NFA_HOME/refroidissement.json`.
Sans pilote accessible, les paliers peuvent être enregistrés puis revalidés
après installation du pilote. Le test physique reste indisponible.
La boucle est hébergée par pi-console et rend la main lors d’un arrêt normal.
Elle ne remplace pas les protections thermiques du matériel. Un arrêt brutal
peut laisser la dernière consigne appliquée.
