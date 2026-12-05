# Construit pf-voix.exe avec le compilateur C# fourni par Windows (.NET Framework 4.8) et les
# metadonnees WinRT du systeme (Windows.Media) : rien a telecharger.
# Usage : powershell -ExecutionPolicy Bypass -File construire.ps1 [-Sortie <chemin de l'exe>]
param([string]$Sortie = (Join-Path $PSScriptRoot 'pf-voix.exe'))
$ErrorActionPreference = 'Stop'
$net = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$winmd = Join-Path $env:WINDIR 'System32\WinMetadata'
$csc = Join-Path $net 'csc.exe'
if (-not (Test-Path $csc)) { throw "compilateur C# introuvable : $csc" }
$refs = @('System.Core.dll', (Join-Path $net 'System.Runtime.dll'),
          (Join-Path $winmd 'Windows.Foundation.winmd'), (Join-Path $winmd 'Windows.Media.winmd'),
          (Join-Path $winmd 'Windows.Storage.winmd')) | ForEach-Object { "/reference:$_" }
& $csc /nologo /optimize+ /target:exe /platform:x64 "/out:$Sortie" @refs (Join-Path $PSScriptRoot 'pf_voix.cs')
if ($LASTEXITCODE -ne 0) { throw "compilation echouee ($LASTEXITCODE)" }
Write-Output $Sortie
