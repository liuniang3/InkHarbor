# The installer is a separate, offline asset. update.json always describes InkHarbor.exe.
param([Parameter(Mandatory)][string]$Directory,[string]$MakeNSIS)
$ErrorActionPreference='Stop'; $root=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$dir=(Resolve-Path -LiteralPath $Directory).Path; $payload=(Get-Item -LiteralPath (Join-Path $dir 'InkHarbor.exe')).FullName
if (!$MakeNSIS) {
  $tool=Get-Command makensis.exe -ErrorAction SilentlyContinue
  if ($tool) { $MakeNSIS=$tool.Source } else { $MakeNSIS=Join-Path ${env:ProgramFiles(x86)} 'NSIS\makensis.exe' }
}
$compiler=(Resolve-Path -LiteralPath $MakeNSIS).Path
$version=[regex]::Match([IO.File]::ReadAllText((Join-Path $root 'app_version.py')),'(?m)^VERSION = "(\d+\.\d+\.\d+)"').Groups[1].Value
if (!$version) {throw 'Invalid version'}
if ((& $compiler /VERSION) -notmatch '^v3\.') {throw 'Unicode NSIS 3.x required'}
$out=Join-Path $dir "InkHarbor-Setup-$version-x64.exe"
& $compiler /INPUTCHARSET UTF8 /V2 "/DVERSION=$version" "/DOUTPUT=$out" "/DPAYLOAD=$payload" "/DICON=$root\packaging\inkharbor.ico" "$root\packaging\windows.nsi"
if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $out)) {throw 'Installer build failed'}
Get-Item -LiteralPath $out | Select-Object Name,Length
