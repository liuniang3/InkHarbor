# Build on 64-bit Windows with Python 3.12+ and PyInstaller 6.x installed.
param([string]$Python='python', [string]$OutputDirectory=(Join-Path $PSScriptRoot '..\dist'), [string]$BuildDirectory=(Join-Path $PSScriptRoot '..\.build'))
$ErrorActionPreference='Stop'
$root=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$dist=[IO.Path]::GetFullPath($OutputDirectory);$work=[IO.Path]::GetFullPath($BuildDirectory)
Push-Location $root
try {
  foreach($file in @('web/app.js','web/app.css','web/notices.txt')){if(!(Test-Path $file)){throw 'Run npm ci and npm run build first.'}}
  & $Python -m PyInstaller --noconfirm --onefile --windowed --name InkHarbor --icon (Join-Path $root 'packaging/inkharbor.ico') --add-data "$(Join-Path $root 'web');web" --distpath $dist --workpath $work --specpath $work inkharbor.py
  if($LASTEXITCODE -ne 0){throw 'Windows package failed'}
} finally {Pop-Location}
