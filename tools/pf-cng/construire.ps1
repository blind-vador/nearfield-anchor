# Construit pf-cng.exe avec le compilateur C# fourni par Windows (.NET Framework 4.8) : rien a telecharger.
# Usage : powershell -ExecutionPolicy Bypass -File construire.ps1 [-Sortie <chemin de l'exe>]
param([string]$Sortie = (Join-Path $PSScriptRoot 'pf-cng.exe'))
$ErrorActionPreference = 'Stop'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) { throw "compilateur C# introuvable : $csc" }
& $csc /nologo /optimize+ /target:exe /platform:x64 "/out:$Sortie" /reference:System.Core.dll (Join-Path $PSScriptRoot 'pf_cng.cs')
if ($LASTEXITCODE -ne 0) { throw "compilation echouee ($LASTEXITCODE)" }
Write-Output $Sortie
