param([string]$Root)
function Mark([string]$Stage) {
  $path = [IO.Path]::Combine($Root, ('diag-' + $Stage))
  if (-not [IO.File]::Exists($path)) { [IO.File]::WriteAllText($path, [DateTime]::UtcNow.Ticks.ToString()) }
}
function Flag([string]$Name, [bool]$Value) {
  [IO.File]::WriteAllText([IO.Path]::Combine($Root, ('flag-' + $Name)), $Value.ToString().ToLowerInvariant())
}
function SamePath([string]$Left, [string]$Right) {
  return [String]::Equals([IO.Path]::GetFullPath($Left).TrimEnd([IO.Path]::DirectorySeparatorChar), [IO.Path]::GetFullPath($Right).TrimEnd([IO.Path]::DirectorySeparatorChar), [StringComparison]::OrdinalIgnoreCase)
}
try {
  Mark 'utility-check-enter'
  $homePath = [IO.Path]::GetFullPath($PSHOME)
  $homeValid = SamePath ([IO.Path]::GetDirectoryName([Diagnostics.Process]::GetCurrentProcess().MainModule.FileName)) $homePath
  Flag 'utility-pshome-matches-shell' $homeValid
  if (-not $homeValid) { Mark 'utility-rejected'; exit 1 }
  $builtinRoot = [IO.Path]::Combine($homePath, 'Modules')
  $moduleRoot = [IO.Path]::Combine($builtinRoot, 'Microsoft.PowerShell.Utility')
  $manifest = [IO.Path]::Combine($moduleRoot, 'Microsoft.PowerShell.Utility.psd1')
  $exists = [IO.File]::Exists($manifest)
  Flag 'utility-manifest-exists' $exists
  if (-not $exists) { Mark 'utility-rejected'; exit 1 }
  $plain = $true
  foreach ($path in @($homePath, $builtinRoot, $moduleRoot, $manifest)) {
    if (([IO.File]::GetAttributes($path) -band [IO.FileAttributes]::ReparsePoint) -ne 0) { $plain = $false }
  }
  Flag 'utility-fixed-path-no-reparse' $plain
  if (-not $plain) { Mark 'utility-rejected'; exit 1 }
  $stream = [IO.File]::OpenRead($manifest)
  try { $readable = $stream.ReadByte() -ge 0 } finally { $stream.Dispose() }
  Flag 'utility-manifest-readable' $readable
  if (-not $readable) { Mark 'utility-rejected'; exit 1 }
  Mark 'utility-path-valid'
  Mark 'utility-import-enter'
  $module = Import-Module -Name $manifest -PassThru -ErrorAction Stop
  Mark 'utility-import-returned'
  Mark 'utility-source-check-enter'
  $sourceValid = ($module -is [Management.Automation.PSModuleInfo] -and
    $module.Name -ceq 'Microsoft.PowerShell.Utility' -and (SamePath $module.Path $manifest))
  $expected = [ordered]@{'New-Object'='Microsoft.PowerShell.Commands.NewObjectCommand';'ConvertFrom-Json'='Microsoft.PowerShell.Commands.ConvertFromJsonCommand';'ConvertTo-Json'='Microsoft.PowerShell.Commands.ConvertToJsonCommand';'Start-Sleep'='Microsoft.PowerShell.Commands.StartSleepCommand'}
  foreach ($item in $expected.GetEnumerator()) {
    $command = $module.ExportedCmdlets[$item.Key]
    $valid = ($command -is [Management.Automation.CmdletInfo] -and
      $command.Name -ceq $item.Key -and $command.Source -ceq 'Microsoft.PowerShell.Utility' -and
      $command.ModuleName -ceq 'Microsoft.PowerShell.Utility' -and (SamePath $command.Module.Path $manifest) -and
      $command.ImplementingType.FullName -ceq $item.Value)
    Flag ('utility-' + $item.Key + '-source-valid') $valid
    $sourceValid = $sourceValid -and $valid
  }
  Flag 'utility-all-sources-valid' $sourceValid
  if (-not $sourceValid) { Mark 'utility-rejected'; exit 1 }
  Mark 'utility-source-check-valid'
} catch {
  Mark 'utility-helper-error'
  exit 1
}
