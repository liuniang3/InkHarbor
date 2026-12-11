# Build on 64-bit Windows with Python 3.12+ and PyInstaller 6.x installed.
param([string]$Python='python', [string]$SdkPackage, [string]$MakeNSIS, [string]$OutputDirectory=(Join-Path $PSScriptRoot '..\dist'), [string]$BuildDirectory=(Join-Path $PSScriptRoot '..\.build'))
$ErrorActionPreference='Stop'
$root=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$dist=[IO.Path]::GetFullPath($OutputDirectory);$work=[IO.Path]::GetFullPath($BuildDirectory)
Push-Location $root
try {
  $expectedWeb = @(Get-Content -LiteralPath 'PUBLISH_FILES.txt' | Where-Object { $_.StartsWith('web/') })
  $actualWeb = @(Get-ChildItem -LiteralPath 'web' -Force -File -Recurse | ForEach-Object { $_.FullName.Substring($root.Length + 1).Replace('\', '/') })
  if (!$actualWeb -or (Compare-Object $expectedWeb $actualWeb -CaseSensitive)) {
    throw 'Packaged web assets differ from PUBLISH_FILES.txt. Build in a clean tree.'
  }
  $native=Join-Path $work "native"
  & (Join-Path $PSScriptRoot "build-desktop.ps1") -OutputDirectory $native -SdkPackage $SdkPackage
  & (Join-Path $PSScriptRoot "build-installer.ps1") -LegacyBridge -Directory $native -MakeNSIS $MakeNSIS
  $pty = & $Python -c "from importlib.metadata import version; import pathlib,winpty; assert version('pywinpty') == '3.1.2'; print(pathlib.Path(winpty.__file__).parent)"
  if ($LASTEXITCODE -ne 0 -or !$pty) { throw 'Install the pinned Windows terminal dependency: pywinpty==3.1.2' }
  & $Python -m PyInstaller --add-binary "$(Join-Path $pty 'conpty.dll');winpty" --add-binary "$(Join-Path $pty 'OpenConsole.exe');winpty" --add-binary "$(Join-Path $pty 'winpty.dll');winpty" --noupx --resource "$(Join-Path $native 'CCFrontstageNative.dll'),6,7,0" --add-binary "$(Join-Path $native 'CCFrontstageNative.dll');." --noconfirm --onefile --windowed --name CCFrontstage --icon (Join-Path $root 'packaging/ccfrontstage.ico') --add-data "$(Join-Path $root 'packaging/ccfrontstage.ico');packaging" --add-data "$(Join-Path $native 'LegacyShell.exe');." --add-data "$(Join-Path $root 'web');web" --distpath $dist --workpath $work --specpath $work inkharbor.py
  if($LASTEXITCODE -ne 0){throw 'Windows package failed'}
} finally {Pop-Location}
