# Assistant d'installation d'une machine compagne nearfield (Windows 10 ou 11) : trouve le Pi sur le
# reseau, monte le partage du NAS (reconnexion automatique), verifie les outils, installe le pont
# compagnon et l'application Prismaforge, puis guide l'appairage. Il demande avant chaque action ;
# on peut le relancer autant de fois qu'on veut.
#   double-clic sur installer-compagne.cmd, ou :
#   powershell -ExecutionPolicy Bypass -File installer-compagne.ps1
#   powershell -ExecutionPolicy Bypass -File installer-compagne.ps1 --verifier   (etat des lieux seulement)
# Ici, seulement trouver Python (et proposer de l'installer) ; tout le reste est dans bridge\assistant.py.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$Assistant = Join-Path $PSScriptRoot 'bridge\assistant.py'

function Trouver-Python {
    # Le lanceur py d'abord ; « python » seul peut etre le faux raccourci du Microsoft Store.
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) { return @($py.Source, '-3') }
    $python = Get-Command python -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike '*\WindowsApps\*' } | Select-Object -First 1
    if ($python) { return @($python.Source) }
    return $null
}

$py = Trouver-Python
if (-not $py) {
    Write-Host "Python 3 n'est pas installé : l'assistant en a besoin."
    $r = Read-Host 'Je l''installe avec winget, pour ce compte seulement ? (o pour oui, n pour non)'
    if ($r -notmatch '^[oOyY]') { Write-Host 'Installe Python 3 puis relance l''assistant.'; exit 1 }
    & winget install -e --id Python.Python.3.13 --scope user
    # Les chemins ajoutes par l'installation ne sont pas encore dans cette console : on les relit.
    $env:PATH = [Environment]::GetEnvironmentVariable('PATH', 'User') + ';' + [Environment]::GetEnvironmentVariable('PATH', 'Machine')
    $py = Trouver-Python
    if (-not $py) { Write-Host 'Python est installé, mais cette console ne le voit pas encore : relance l''assistant.'; exit 1 }
}
$exe = $py[0]
$arguments = @($py | Select-Object -Skip 1) + @($Assistant) + $args
& $exe @arguments
exit $LASTEXITCODE
