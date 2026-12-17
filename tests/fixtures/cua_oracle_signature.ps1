param([string]$Executable, [string]$DiagRoot)
function Mark([string]$Stage) {
  [IO.File]::WriteAllText([IO.Path]::Combine($DiagRoot, ('diag-' + $Stage)), [DateTime]::UtcNow.Ticks.ToString())
}
function Flag([string]$Name, [bool]$Value) {
  [IO.File]::WriteAllText([IO.Path]::Combine($DiagRoot, ('flag-' + $Name)), $Value.ToString().ToLowerInvariant())
}
function SamePath([string]$Left, [string]$Right) {
  return [String]::Equals([IO.Path]::GetFullPath($Left).TrimEnd([IO.Path]::DirectorySeparatorChar), [IO.Path]::GetFullPath($Right).TrimEnd([IO.Path]::DirectorySeparatorChar), [StringComparison]::OrdinalIgnoreCase)
}
Mark 'entry'
[IO.File]::WriteAllText([IO.Path]::Combine($DiagRoot, 'ps-version'), $PSVersionTable.PSVersion.ToString())
$ErrorActionPreference = 'Stop'
try {
  Mark 'home-check-enter'
  $homePath = [IO.Path]::GetFullPath($PSHOME)
  $shellPath = [Diagnostics.Process]::GetCurrentProcess().MainModule.FileName
  $homeValid = SamePath ([IO.Path]::GetDirectoryName($shellPath)) $homePath
  Flag 'pshome-matches-shell' $homeValid
  if (-not $homeValid) { Mark 'source-rejected'; exit 1 }
  Mark 'home-check-valid'
  $builtinRoot = [IO.Path]::Combine($homePath, 'Modules')
  $moduleRoot = [IO.Path]::Combine($builtinRoot, 'Microsoft.PowerShell.Security')
  $manifest = [IO.Path]::Combine($moduleRoot, 'Microsoft.PowerShell.Security.psd1')
  Mark 'manifest-check-enter'
  $exists = [IO.File]::Exists($manifest)
  Flag 'manifest-exists' $exists
  if (-not $exists) { Mark 'source-rejected'; exit 1 }
  $plain = $true
  foreach ($path in @($homePath, $builtinRoot, $moduleRoot, $manifest)) {
    if (([IO.File]::GetAttributes($path) -band [IO.FileAttributes]::ReparsePoint) -ne 0) { $plain = $false }
  }
  Flag 'fixed-path-no-reparse' $plain
  if (-not $plain) { Mark 'source-rejected'; exit 1 }
  $stream = [IO.File]::OpenRead($manifest)
  try { $readable = $stream.ReadByte() -ge 0 } finally { $stream.Dispose() }
  Flag 'manifest-readable' $readable
  if (-not $readable) { Mark 'source-rejected'; exit 1 }
  Mark 'manifest-check-valid'
  Mark 'search-check-enter'
  $listed = $false
  foreach ($item in ($env:PSModulePath -split [IO.Path]::PathSeparator)) {
    if ([String]::IsNullOrWhiteSpace($item)) { continue }
    try { if (SamePath $item $builtinRoot) { $listed = $true } } catch {}
  }
  Flag 'builtin-search-listed' $listed
  Mark 'search-check-returned'
  Mark 'import-enter'
  $module = Import-Module -Name $manifest -PassThru -ErrorAction Stop
  Mark 'import-returned'
  Mark 'source-check-enter'
  $command = $module.ExportedCmdlets['Get-AuthenticodeSignature']
  $sourceValid = ($module -is [Management.Automation.PSModuleInfo] -and
    $module.Name -ceq 'Microsoft.PowerShell.Security' -and (SamePath $module.Path $manifest) -and
    $command -is [Management.Automation.CmdletInfo] -and
    $command.Name -ceq 'Get-AuthenticodeSignature' -and $command.Source -ceq 'Microsoft.PowerShell.Security' -and
    $command.ModuleName -ceq 'Microsoft.PowerShell.Security' -and (SamePath $command.Module.Path $manifest) -and
    $command.ImplementingType.FullName -ceq 'Microsoft.PowerShell.Commands.GetAuthenticodeSignatureCommand')
  Flag 'command-source-valid' $sourceValid
  if (-not $sourceValid) { Mark 'source-rejected'; exit 1 }
  Mark 'source-check-valid'
  Mark 'verify-enter'
  $signature = Microsoft.PowerShell.Security\Get-AuthenticodeSignature -LiteralPath $Executable -ErrorAction Stop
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
