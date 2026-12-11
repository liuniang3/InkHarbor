param([Parameter(Mandatory)][string]$Directory,[string]$Python="python",[string]$NotesFile)
$ErrorActionPreference='Stop';$project=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path;$dir=(Resolve-Path -LiteralPath $Directory).Path
$ver=([IO.File]::ReadAllText((Join-Path $dir 'frontstage-update.json')) | ConvertFrom-Json).version
if($ver -notmatch '^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$'){throw 'Invalid tag'}
$tag="v$ver";$repo='liuniang3/cc-frontstage';$zip="CCFrontstage-$ver-Windows.zip"
Push-Location -LiteralPath $project
try {
  $head=git rev-parse HEAD;$tagHead=git rev-list -n 1 $tag
  if($LASTEXITCODE -ne 0 -or $head -ne $tagHead -or (git status --porcelain)){throw 'Tag a clean, committed revision first.'}
  $identity=gh repo view $repo --json visibility,nameWithOwner --jq '[.visibility,.nameWithOwner]|join(" " )';if($LASTEXITCODE -ne 0 -or $identity -cne "PUBLIC $repo"){throw 'Rename the existing public repository before staging a release.'}
  & $Python (Join-Path $PSScriptRoot 'audit-release.py') --source $project --assets $dir
  if($LASTEXITCODE -ne 0){throw 'Publish audit failed.'}
  $assets=@('CCFrontstage.exe','frontstage-update.json','frontstage-update.sig','InkHarbor.exe','update.json','update.sig','downloads.json','downloads.sig',$zip,"CCFrontstage-Setup-$ver-x64.exe") | ForEach-Object { $p=Join-Path $dir $_;if(!(Test-Path -LiteralPath $p -PathType Leaf)){throw "Missing $_"};$p }
  $notes=if($NotesFile){ @('--notes-file',(Resolve-Path -LiteralPath $NotesFile).Path) } else { @('--notes','Windows x64 中文工作台。双击 Setup 安装并创建桌面快捷方式，也可完整解压便携包；已安装用户可在连接与设置中检查签名更新。') }
  gh release create $tag --repo $repo --verify-tag --draft --title "CC Frontstage $ver" @notes @assets
  if($LASTEXITCODE -ne 0){throw 'Release was not published.'}
} finally {Pop-Location}
