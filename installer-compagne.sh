#!/bin/bash
# Assistant d'installation d'une machine compagne nearfield (Mac, Linux) : trouve le Pi sur le
# reseau, monte le partage du NAS (reconnexion automatique), verifie les outils, installe le pont
# compagnon, puis guide l'appairage. Il demande avant chaque action ; on peut le relancer.
#   bash installer-compagne.sh             installation guidee
#   bash installer-compagne.sh --verifier  etat des lieux, sans rien changer
# Sous Windows : installer-compagne.cmd (double-clic) ou installer-compagne.ps1.
cd "$(dirname "$0")" || exit 1
if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'import sys' 2>/dev/null; then
    if [ "$(uname)" = "Darwin" ]; then
        echo "Python 3 vient avec les outils de développement d'Apple. Une fenêtre de macOS va proposer de les installer : choisis Installer, puis relance cet assistant."
        xcode-select --install 2>/dev/null
    else
        echo "Il faut Python 3 : sudo apt-get install python3 python3-venv (ou l'équivalent de ta distribution), puis relance cet assistant."
    fi
    exit 1
fi
exec python3 bridge/assistant.py "$@"
