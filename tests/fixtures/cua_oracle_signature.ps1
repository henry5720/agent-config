param([string]$Executable)
$ErrorActionPreference = 'Stop'
try {
  $signature = Get-AuthenticodeSignature -LiteralPath $Executable -ErrorAction Stop
  if ($signature.Status -ne 'Valid' -or -not $signature.SignerCertificate) { exit 1 }
  $signer = $signature.SignerCertificate.GetNameInfo([Security.Cryptography.X509Certificates.X509NameType]::SimpleName, $false)
  if ($signer -cne 'Cua AI, Inc.') { exit 1 }
  [Console]::Out.Write('signature-valid-cua-ai')
} catch { exit 1 }
