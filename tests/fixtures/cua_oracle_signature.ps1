param([string]$Executable, [string]$DiagRoot)
function Mark([string]$Stage) {
  [IO.File]::WriteAllText([IO.Path]::Combine($DiagRoot, ('diag-' + $Stage)), [DateTime]::UtcNow.Ticks.ToString())
}
Mark 'entry'
[IO.File]::WriteAllText([IO.Path]::Combine($DiagRoot, 'ps-version'), $PSVersionTable.PSVersion.ToString())
$ErrorActionPreference = 'Stop'
try {
  Mark 'lookup-enter'
  $null = Get-Command -Name Get-AuthenticodeSignature -CommandType Cmdlet -ErrorAction Stop
  Mark 'lookup-returned'
  Mark 'verify-enter'
  $signature = Get-AuthenticodeSignature -LiteralPath $Executable -ErrorAction Stop
  Mark 'verify-returned'
  if ($signature.Status -ne 'Valid' -or -not $signature.SignerCertificate) {
    Mark 'signature-rejected'
    exit 1
  }
  Mark 'signature-valid'
  Mark 'signer-enter'
  $signer = $signature.SignerCertificate.GetNameInfo([Security.Cryptography.X509Certificates.X509NameType]::SimpleName, $false)
  if ($signer -cne 'Cua AI, Inc.') {
    Mark 'signer-rejected'
    exit 1
  }
  Mark 'signer-valid'
  [Console]::Out.Write('signature-valid-cua-ai')
} catch {
  Mark 'helper-error'
  exit 1
}
