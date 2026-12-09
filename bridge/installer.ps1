# Installe le module compagnon de nearfield anchor sur un PC Windows 10 ou 11, sans droits
# administrateur (equivalent de installer.sh pour Mac et Linux) :
#   - les fichiers du pont dans %USERPROFILE%\.nearfield-bridge, lisible par ce compte seul ;
#   - un Python dedie (venv) avec cryptography, numpy et le module v2 nearfield_pont
#     (compile depuis pont/python si Rust est installe, sinon roue deja construite) ;
#   - pf-cng.exe (tools/pf-cng) : cle d'identite dans le TPM, cle humaine Windows Hello ;
#   - la tache planifiee « Nearfield Bridge » : le service, lance a l'ouverture de session,
#     relance s'il s'arrete, a basse priorite ;
#   - un raccourci « Nearfield Bridge » sur le Bureau : menu lu par NVDA (etat, appairage,
#     cle humaine, oubli d'un pont, pause du service).
# Les decodeurs radio (GNU Radio, dsd-fme, dsd-neo, meteor, whisper.cpp) et les voix Piper tournent
# dans le moteur Linux, une distribution WSL a part : moteur_wsl.ps1 (long, propose par l'assistant
# installer-compagne). Pas encore sous Windows : la description d'images, les voix du systeme, les
# tickets partages ; le pont annonce au Pi seulement ce qu'il sait faire.
#
# L'installation elle-meme n'ecrit pas dans AppData : elle peut etre lancee de n'importe ou.
# L'appairage et la cle humaine, eux, creent des cles dans le magasin CNG (AppData) : ils
# passent par le raccourci du Bureau ou par le service, jamais par une application qui
# isole AppData (application Claude du Store, par exemple) : menu_windows.py refuse alors.
#   powershell -ExecutionPolicy Bypass -File bridge\installer.ps1
#   powershell -ExecutionPolicy Bypass -File bridge\installer.ps1 -Retirer
param([switch]$Retirer)
$ErrorActionPreference = 'Stop'
$Ici = $PSScriptRoot
$Depot = Split-Path $Ici -Parent
$Dest = Join-Path $env:USERPROFILE '.nearfield-bridge'
$Tache = 'Nearfield Bridge'
$Bureau = [Environment]::GetFolderPath('Desktop')
$Raccourci = Join-Path $Bureau 'Nearfield Bridge.lnk'
$Venv = Join-Path $Dest 'venv'
$Py = Join-Path $Venv 'Scripts\python.exe'
$PyW = Join-Path $Venv 'Scripts\pythonw.exe'

function Etape($texte) { Write-Host "-- $texte --" }

# Arrêter la tâche ne tue que le pythonw.exe du venv, un lanceur : le vrai service (pythonw.exe de Python) lui
# survivait avec l'ancien code et le verrou du service (2026-12-09). On l'arrête aussi.
function Arreter-Service {
    Stop-ScheduledTask -TaskName $Tache -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
        Where-Object { $_.CommandLine -like '*service_windows.pyw*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

if ($Retirer) {
    Etape 'retrait du module compagnon'
    Arreter-Service
    Unregister-ScheduledTask -TaskName $Tache -Confirm:$false -ErrorAction SilentlyContinue
    if (Test-Path $Py) {
        foreach ($ligne in (& $Py (Join-Path $Dest 'nearfield_bridge.py') ponts 2>$null)) {
            $pi = ($ligne -split "`t")[0]
            if ($pi) { & $Py (Join-Path $Dest 'nearfield_bridge.py') oublier $pi }
        }
    }
    Remove-Item -LiteralPath $Raccourci -Force -ErrorAction SilentlyContinue
    # Moteur Linux (moteur_wsl.ps1) : son disque virtuel est dans $Dest\wsl, on le désenregistre d'abord.
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Ici 'moteur_wsl.ps1') -Retirer
    if (Test-Path $Dest) { Remove-Item -LiteralPath $Dest -Recurse -Force }
    Write-Host 'Module compagnon retire. Les cles du TPM restent dans Windows, inutilisables sans leur poignee.'
    exit 0
}

Etape 'dossier du pont'
New-Item -ItemType Directory -Force (Join-Path $Dest 'bin') | Out-Null
# Lisible par ce compte seul (et SYSTEM) : l'equivalent du 0700 des autres systemes.
& icacls $Dest /inheritance:r /grant:r "$($env:USERNAME):(OI)(CI)F" /grant:r '*S-1-5-18:(OI)(CI)F' | Out-Null
if ($LASTEXITCODE -ne 0) { throw "protection du dossier $Dest impossible" }

Etape 'fichiers du pont'
Get-ChildItem -Path $Ici -File | Where-Object { $_.Extension -in '.py', '.pyw' } |
    ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $Dest -Force }

Etape 'Python dedie'
if (-not (Test-Path $Py)) {
    $lanceur = Get-Command py -ErrorAction SilentlyContinue
    if ($lanceur) { & py -3 -m venv $Venv } else { & python -m venv $Venv }
    if (-not (Test-Path $Py)) { throw 'Python 3.9 ou plus est necessaire (winget install Python.Python.3.13).' }
}
& $Py -m pip install --quiet --disable-pip-version-check --upgrade pip cryptography numpy
if ($LASTEXITCODE -ne 0) { throw 'installation de cryptography et numpy echouee' }

Etape 'module v2 nearfield_pont'
$cargo = Get-Command cargo -ErrorAction SilentlyContinue
if (-not $cargo -and (Test-Path "$env:USERPROFILE\.cargo\bin\cargo.exe")) {
    $env:PATH = "$env:USERPROFILE\.cargo\bin;$env:PATH"
    $cargo = Get-Command cargo -ErrorAction SilentlyContinue
}
$Roues = Join-Path $Dest 'roues'
if ($cargo) {
    & $Py -m pip install --quiet --disable-pip-version-check 'maturin>=1.5,<2'
    $env:CARGO_TARGET_DIR = Join-Path $env:USERPROFILE '.cache\cible-pont-py'
    Push-Location (Join-Path $Depot 'pont\python')
    try { & (Join-Path $Venv 'Scripts\maturin.exe') build --release --quiet --out $Roues }
    finally { Pop-Location }
    if ($LASTEXITCODE -ne 0) { throw 'compilation du module nearfield_pont echouee' }
}
$roue = Get-ChildItem -Path $Roues -Filter 'nearfield_pont-*-win_amd64.whl' -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $roue) { throw 'module nearfield_pont introuvable : installe Rust (winget install Rustlang.Rustup) et relance.' }
& $Py -m pip install --quiet --disable-pip-version-check --force-reinstall --no-deps $roue.FullName
& $Py -c 'import nearfield_pont'
if ($LASTEXITCODE -ne 0) { throw 'module nearfield_pont installe mais illisible' }
Write-Host 'nearfield_pont : pret'

Etape 'pf-cng (TPM et Windows Hello)'
$PfCng = Join-Path $Dest 'bin\pf-cng.exe'
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Depot 'tools\pf-cng\construire.ps1') -Sortie "$PfCng.neuf" | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'construction de pf-cng echouee' }
Move-Item -LiteralPath "$PfCng.neuf" -Destination $PfCng -Force
& $PfCng disponible
if ($LASTEXITCODE -eq 0) { Write-Host 'TPM : pret (la cle d identite du PC y sera creee a l appairage)' }
else { Write-Host 'TPM : absent (la cle reste logicielle)' }

Etape 'pf-voix (voix de Windows pour le Pi)'
$PfVoix = Join-Path $Dest 'bin\pf-voix.exe'
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Depot 'tools\pf-voix\construire.ps1') -Sortie "$PfVoix.neuf" | Out-Null
if ($LASTEXITCODE -eq 0) {
    Move-Item -LiteralPath "$PfVoix.neuf" -Destination $PfVoix -Force
    Write-Host ("Voix : " + ((& $PfVoix liste | Where-Object { $_ -match "`tfr" } | ForEach-Object { ($_ -split "`t")[0] }) -join ', '))
} else { Write-Host 'pf-voix non construit : pas de voix Windows pour le Pi' }

Etape 'service (tache planifiee a l ouverture de session)'
$moi = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute $PyW -Argument "`"$(Join-Path $Dest 'service_windows.pyw')`"" -WorkingDirectory $Dest
$declencheur = New-ScheduledTaskTrigger -AtLogOn -User $moi
$reglages = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew -Priority 7
$titulaire = New-ScheduledTaskPrincipal -UserId $moi -LogonType Interactive -RunLevel Limited
Arreter-Service
Register-ScheduledTask -TaskName $Tache -Action $action -Trigger $declencheur -Settings $reglages -Principal $titulaire `
    -Description 'Module compagnon de nearfield anchor : calculs confies par le Raspberry Pi.' -Force | Out-Null

Etape 'raccourci Nearfield Bridge sur le Bureau'
$coquille = New-Object -ComObject WScript.Shell
$lnk = $coquille.CreateShortcut($Raccourci)
$lnk.TargetPath = $Py
$lnk.Arguments = "`"$(Join-Path $Dest 'menu_windows.py')`""
$lnk.WorkingDirectory = $Dest
$lnk.Description = 'Nearfield Bridge : ponts avec les Pi, appairage, cle humaine'
$lnk.Save()

Start-ScheduledTask -TaskName $Tache
Start-Sleep -Seconds 3
Write-Host ''
Write-Host "Module compagnon installe dans $Dest."
Write-Host 'Pour appairer : ouvre le raccourci « Nearfield Bridge » du Bureau, choix 2, pendant que la console du Pi est en mode appairage.'
& $Py (Join-Path $Dest 'nearfield_bridge.py') etat
