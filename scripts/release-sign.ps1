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
  $dir=(Resolve-Path -LiteralPath $ReleaseDirectory).Path; $f=Get-Item -LiteralPath (Join-Path $dir 'InkHarbor.exe')
  if ($Packages) {
    # Keep update.json schema 1 unchanged so existing installations still verify it.
    $stem='downloads'
    $bundles = [ordered]@{}
    foreach ($file in @("InkHarbor-Setup-$version-x64.exe","InkHarbor-$version-Windows.zip")) {
      $p=Get-Item -LiteralPath (Join-Path $dir $file)
      $bundles[$file]=[ordered]@{bytes=$p.Length;sha256=(Get-FileHash -LiteralPath $p.FullName).Hash.ToLowerInvariant()}
    }
    $manifest=[ordered]@{schema=1;product='InkHarbor';repository='liuniang3/InkHarbor';platform='windows-x64';version=$version;assets=$bundles}
  } else {
    $stem='update'
    $manifest=[ordered]@{schema=1;product='InkHarbor';repository='liuniang3/InkHarbor';channel='stable';platform='windows-x64';version=$version;asset='InkHarbor.exe';bytes=$f.Length;sha256=(Get-FileHash -LiteralPath $f.FullName).Hash.ToLowerInvariant()}
  }
  $raw=[Text.Encoding]::UTF8.GetBytes(($manifest | ConvertTo-Json -Compress)); $alg=[Security.Cryptography.ECDsaCng]::new($key)
  try { $alg.HashAlgorithm=[Security.Cryptography.CngAlgorithm]::Sha256; $sig=$alg.SignData($raw); if($sig.Length -ne 64 -or !$alg.VerifyData($raw,$sig)){throw 'Signature self-check failed'}
    [IO.File]::WriteAllBytes((Join-Path $dir "$stem.json"),$raw);[IO.File]::WriteAllBytes((Join-Path $dir "$stem.sig"),$sig)
  } finally {$alg.Dispose()}; "Signed InkHarbor $version $stem manifest. Public signature only."
} finally {$key.Dispose()}
