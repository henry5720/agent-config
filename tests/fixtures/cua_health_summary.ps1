param([string]$Root, [string]$Probe, [ValidateSet('official-report','unknown-fields','invalid-utf8')][string]$InputKind)
$ErrorActionPreference = 'Stop'
function Mark([string]$Stage) {
  $path = [IO.Path]::Combine($Root, ('diag-' + $Stage))
  if (-not [IO.File]::Exists($path)) { [IO.File]::WriteAllText($path, [DateTime]::UtcNow.Ticks.ToString()) }
}
Mark 'entry'
[IO.File]::WriteAllText([IO.Path]::Combine($Root, 'ps-version'), $PSVersionTable.PSVersion.ToString())
try {
  . ([IO.Path]::Combine($PSScriptRoot, 'cua_fixture_utility.ps1')) -Root $Root
  Mark 'validator-load-enter'
  . $Probe
  Mark 'validator-load-returned'
  $bytes = [Convert]::FromBase64String($env:ORACLE_HEALTH_BYTES)
  Mark 'input-decoded'
  Mark 'validator-enter'
  $verdict = Test-CuaHealthReport -Output $bytes
  Mark 'validator-returned'
  if ($verdict -cnotin @('ok','invalid','checks')) { Mark 'helper-error'; exit 1 }
  [Console]::Out.Write([string]$verdict)
} catch {
  Mark 'helper-error'
  exit 1
}
