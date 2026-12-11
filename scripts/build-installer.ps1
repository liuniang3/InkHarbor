# Build the native installer or the embedded, shell-only registration bridge.
param([Parameter(Mandatory)][string]$Directory,[string]$MakeNSIS,[switch]$LegacyBridge)
$ErrorActionPreference='Stop'; $root=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$dir=(Resolve-Path -LiteralPath $Directory).Path
if (!$MakeNSIS) {
  $tool=Get-Command makensis.exe -ErrorAction SilentlyContinue
  if ($tool) { $MakeNSIS=$tool.Source } else { $MakeNSIS=Join-Path ${env:ProgramFiles(x86)} 'NSIS\makensis.exe' }
}
$compiler=(Resolve-Path -LiteralPath $MakeNSIS).Path
$version=[regex]::Match([IO.File]::ReadAllText((Join-Path $root 'app_version.py')),'(?m)^VERSION = "(\d+\.\d+\.\d+)"').Groups[1].Value
if (!$version) {throw 'Invalid version'}
if ((& $compiler /VERSION) -notmatch '^v3\.') {throw 'Unicode NSIS 3.x required'}
if ($LegacyBridge) {
  $out=Join-Path $dir 'LegacyShell.exe'
  $mode=@('/DLEGACY_BRIDGE')
} else {
  $out=Join-Path $dir "CCFrontstage-Setup-$version-x64.exe"
  $payload=(Get-Item -LiteralPath (Join-Path $dir 'CCFrontstage.exe')).FullName
  $mode=@("/DPAYLOAD=$payload")
}
$iconHash=(Get-FileHash -LiteralPath (Join-Path $root 'packaging/ccfrontstage.ico')).Hash.Substring(0,16).ToLowerInvariant()
& $compiler /INPUTCHARSET UTF8 /V2 "/DICON_NAME=ccfrontstage-$iconHash.ico" "/DVERSION=$version" "/DOUTPUT=$out" "/DICON=$root\packaging\ccfrontstage.ico" @mode "$root\packaging\windows.nsi"
if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $out)) {throw 'Installer build failed'}
Get-Item -LiteralPath $out | Select-Object Name,Length
