# Moteur Linux du pont compagnon sur un PC Windows : une distribution WSL dédiée, « nearfield »,
# où tournent les décodeurs écrits pour Linux et macOS (GNU Radio et gr-lora_sdr, dsd-fme, dsd-neo,
# meteor, multimon-ng, direwolf, whisper.cpp, Piper...). Ils y sont construits par
# `installer.sh --moteur`, aux mêmes versions que sur le Pi et le Mac : mêmes verdicts.
# Le pont Windows (nearfield_bridge.py) garde le protocole, les clés du TPM et les signatures ; il
# confie seulement les calculs au moteur (plateforme_windows.py, section moteur).
#
# Sans droits administrateur : WSL 2 doit déjà être là (Windows 11 l'a ; sinon, une fois, dans une
# console administrateur : wsl --install --no-distribution, puis redémarrer).
# Première fois : environ 2 Go téléchargés et 30 à 60 minutes de compilation.
#   powershell -ExecutionPolicy Bypass -File bridge\moteur_wsl.ps1            (relançable, met à jour)
#   powershell -ExecutionPolicy Bypass -File bridge\moteur_wsl.ps1 -Retirer
param([switch]$Retirer, [string]$Journal)
$ErrorActionPreference = 'Stop'
$Ici = $PSScriptRoot
$Depot = Split-Path $Ici -Parent
$Distro = 'nearfield'
$Emplacement = Join-Path $env:USERPROFILE '.nearfield-bridge\wsl'
$Wsl = Join-Path $env:SystemRoot 'System32\wsl.exe'
$Image = 'Ubuntu-24.04'

function Etape($texte) { Write-Host "-- $texte --" }
function Distributions {
    # wsl.exe écrit en UTF-16 : on retire les octets nuls pour lire les noms.
    $l = & $Wsl --list --quiet 2>$null
    @($l | ForEach-Object { ($_ -replace "`0", '').Trim() } | Where-Object { $_ })
}
function Chemin-Linux([string]$chemin) {
    # C:\x\y -> /mnt/c/x/y (disques de Windows montés d'office dans la distribution)
    '/mnt/' + $chemin.Substring(0, 1).ToLower() + ($chemin.Substring(2).Replace('\', '/'))
}
function Dans-Moteur([string]$script, [string[]]$arguments = @(), [switch]$Root) {
    # Le script passe par un fichier : wsl.exe recompose la ligne de commande et abîme un « bash -c »
    # sur plusieurs lignes. --exec : arguments transmis tels quels, sans le shell de la distribution.
    $tmp = Join-Path $env:USERPROFILE '.nearfield-bridge\tmp'   # hors AppData : lisible depuis la distribution
    New-Item -ItemType Directory -Force $tmp | Out-Null
    $f = Join-Path $tmp ('moteur-{0}.sh' -f [guid]::NewGuid().ToString('N'))
    [IO.File]::WriteAllText($f, ($script -replace "`r", ''), (New-Object Text.UTF8Encoding($false)))
    try {
        $a = @('-d', $Distro)
        if ($Root) { $a += @('-u', 'root') }
        & $Wsl @a --exec bash (Chemin-Linux $f) @arguments
        if ($LASTEXITCODE -ne 0) { throw "échec dans le moteur (code $LASTEXITCODE)" }
    } finally { Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue }
}

if (-not (Test-Path $Wsl)) { throw 'WSL est absent : dans une console administrateur, wsl --install --no-distribution, puis redémarrer.' }

if ($Retirer) {
    if ((Distributions) -contains $Distro) {
        Etape 'retrait de la distribution nearfield'
        & $Wsl --unregister $Distro
    }
    Write-Host 'Moteur Linux retiré.'
    exit 0
}

if (-not ((Distributions) -contains $Distro)) {
    Etape "distribution $Distro ($Image), dans $Emplacement"
    New-Item -ItemType Directory -Force $Emplacement | Out-Null
    & $Wsl --install $Image --name $Distro --location $Emplacement --no-launch
    if ($LASTEXITCODE -ne 0 -or -not ((Distributions) -contains $Distro)) { throw "installation de $Image échouée" }
}

Etape 'compte nearfield et réglages de la distribution'
# Pas de systemd (démarrage plus rapide ; rien n'y tourne en service), pas du PATH de Windows (un
# python.exe de Windows ne doit jamais être pris pour celui de Linux).
$reglages = @'
set -e
id nearfield >/dev/null 2>&1 || useradd -m -u 1000 -s /bin/bash nearfield
printf '[user]\ndefault=nearfield\n[boot]\nsystemd=false\n[interop]\nappendWindowsPath=false\n' > /etc/wsl.conf
'@
Dans-Moteur $reglages -Root
& $Wsl --terminate $Distro | Out-Null

Etape 'paquets de compilation (apt)'
Dans-Moteur 'export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq build-essential git curl cmake pkg-config python3-venv python3-pip ca-certificates perl >/dev/null' -Root

Etape 'fichiers du dépôt (bridge, lib, config)'
$copie = @'
set -e
rm -rf ~/depot && mkdir -p ~/depot
cp -r "$1/bridge" "$1/lib" "$1/config" ~/depot/
# Fins de ligne Windows (git autocrlf) : bash, patch et Python les veulent Unix.
find ~/depot -type f \( -name '*.sh' -o -name '*.py' -o -name '*.patch' -o -name '*.c' -o -name '*.h' -o -name '*.conf' \) -exec sed -i 's/\r$//' {} +
'@
Dans-Moteur $copie @(Chemin-Linux $Depot)

Etape 'décodeurs (installer.sh --moteur : long la première fois)'
if (-not $Journal) { $Journal = Join-Path $env:USERPROFILE '.nearfield-bridge\moteur-installation.log' }
Write-Host "Journal détaillé : $Journal"
& $Wsl -d $Distro --cd '~' --exec bash -lc 'bash ~/depot/bridge/installer.sh --moteur 2>&1' | Tee-Object -FilePath $Journal
if ($LASTEXITCODE -ne 0) { throw "installation du moteur incomplète : voir $Journal" }
Write-Host ''
Write-Host 'Moteur Linux prêt. Le pont Windows le prend en compte à son prochain démarrage (ou dans les 6 heures).'
