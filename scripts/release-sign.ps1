# Publisher workstation only. Never exports secret material; no signing key file or GitHub secret.
[CmdletBinding(DefaultParameterSetName='Sign')]
param([Parameter(Mandatory,ParameterSetName='Initialize')][switch]$Initialize,
      [Parameter(Mandatory,ParameterSetName='Sign')][string]$ReleaseDirectory,
      [Parameter(ParameterSetName='Sign')][switch]$Packages)
$ErrorActionPreference='Stop'
$root=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$name='InkHarbor.liuniang3.stable.p256.v1'; $provider=[Security.Cryptography.CngProvider]::MicrosoftSoftwareKeyStorageProvider
$pinFile=Join-Path $root 'update_pin.py'
if(![Security.Cryptography.CngKey]::Exists($name,$provider)) {
  if(!$Initialize -or (Test-Path -LiteralPath $pinFile)){throw 'Original signing key is unavailable. Do not replace the pinned trust root.'}
  $cfg=[Security.Cryptography.CngKeyCreationParameters]::new();$cfg.Provider=$provider
  $cfg.ExportPolicy=[Security.Cryptography.CngExportPolicies]::None; $cfg.KeyUsage=[Security.Cryptography.CngKeyUsages]::Signing
  $key=[Security.Cryptography.CngKey]::Create([Security.Cryptography.CngAlgorithm]::ECDsaP256,$name,$cfg)
} else { $key=[Security.Cryptography.CngKey]::Open($name,$provider) }
try {
  if ($key.ExportPolicy -ne [Security.Cryptography.CngExportPolicies]::None) {throw 'Refusing exportable signing key.'}
  $pub=[Convert]::ToBase64String($key.Export([Security.Cryptography.CngKeyBlobFormat]::EccPublicBlob))
  $expected='PUBLIC_BLOB = "'+$pub+'"'
  if ($Initialize) {
    if(Test-Path -LiteralPath $pinFile) {if(([IO.File]::ReadAllText($pinFile)).Trim() -ne $expected){throw 'Trust pin mismatch.'}}
    else {[IO.File]::WriteAllText($pinFile,$expected+"`n",[Text.UTF8Encoding]::new($false))}; 'Public verification pin ready. No private material exported.'; return
  }
  if(([IO.File]::ReadAllText($pinFile)).Trim() -ne $expected){throw 'Signing identity does not match application trust pin.'}
  $version=[regex]::Match([IO.File]::ReadAllText((Join-Path $root 'app_version.py')),'(?m)^VERSION = "(\d+\.\d+\.\d+)"').Groups[1].Value
  if(!$version){throw 'Invalid version'}
  $dir=(Resolve-Path -LiteralPath $ReleaseDirectory).Path
  $f=Get-Item -LiteralPath (Join-Path $dir 'CCFrontstage.exe')
  $hash=(Get-FileHash -LiteralPath $f.FullName).Hash.ToLowerInvariant()
  function Write-Signed([string]$stem,$manifest) {
    $raw=[Text.Encoding]::UTF8.GetBytes(($manifest | ConvertTo-Json -Compress -Depth 6))
    $alg=[Security.Cryptography.ECDsaCng]::new($key)
    try {
      $alg.HashAlgorithm=[Security.Cryptography.CngAlgorithm]::Sha256
      $sig=$alg.SignData($raw)
      if($sig.Length -ne 64 -or !$alg.VerifyData($raw,$sig)){throw 'Signature self-check failed'}
      [IO.File]::WriteAllBytes((Join-Path $dir "$stem.json"),$raw)
      [IO.File]::WriteAllBytes((Join-Path $dir "$stem.sig"),$sig)
    } finally {$alg.Dispose()}
    "Signed CC Frontstage $version $stem manifest. Public signature only."
  }
  if ($Packages) {
    $bundles = [ordered]@{}
    foreach ($file in @("CCFrontstage-Setup-$version-x64.exe","CCFrontstage-$version-Windows.zip")) {
      $p=Get-Item -LiteralPath (Join-Path $dir $file)
      $bundles[$file]=[ordered]@{bytes=$p.Length;sha256=(Get-FileHash -LiteralPath $p.FullName).Hash.ToLowerInvariant()}
    }
    Write-Signed 'downloads' ([ordered]@{schema=1;product='CCFrontstage';repository='liuniang3/cc-frontstage';platform='windows-x64';version=$version;assets=$bundles})
  } else {
    Write-Signed 'frontstage-update' ([ordered]@{schema=1;product='CCFrontstage';repository='liuniang3/cc-frontstage';channel='stable';platform='windows-x64';version=$version;asset='CCFrontstage.exe';bytes=$f.Length;sha256=$hash})
    # Old clients cannot change their trusted manifest identity or asset URL.
    # Keep both at the same latest stable release; the payload bytes are identical.
    Copy-Item -LiteralPath $f.FullName -Destination (Join-Path $dir 'InkHarbor.exe') -Force
    Write-Signed 'update' ([ordered]@{schema=1;product='InkHarbor';repository='liuniang3/InkHarbor';channel='stable';platform='windows-x64';version=$version;asset='InkHarbor.exe';bytes=$f.Length;sha256=$hash})
  }
} finally {$key.Dispose()}
