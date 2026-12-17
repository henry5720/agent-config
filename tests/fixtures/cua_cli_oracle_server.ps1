param([string]$Pipe, [string]$Root, [string]$CaseFile)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if ($Pipe -cnotmatch '\Acua-cli-oracle-[0-9a-f]{24}\z') { exit 2 }
function Mark([string]$Stage) {
  $path = [IO.Path]::Combine($Root, ('diag-' + $Stage))
  if (-not [IO.File]::Exists($path)) { [IO.File]::WriteAllText($path, [DateTime]::UtcNow.Ticks.ToString()) }
}
function StopRequested {
  Mark 'stop-check-enter'
  $found = [IO.File]::Exists([IO.Path]::Combine($Root, 'stop'))
  Mark 'stop-check-returned'
  if ($found) { Mark 'stop-observed' }
  return $found
}
function Flag([string]$Name, [bool]$Value) {
  [IO.File]::WriteAllText([IO.Path]::Combine($Root, ('flag-' + $Name)), $Value.ToString().ToLowerInvariant())
}
function SamePath([string]$Left, [string]$Right) {
  return [String]::Equals([IO.Path]::GetFullPath($Left).TrimEnd([IO.Path]::DirectorySeparatorChar), [IO.Path]::GetFullPath($Right).TrimEnd([IO.Path]::DirectorySeparatorChar), [StringComparison]::OrdinalIgnoreCase)
}
Mark 'entry'
[IO.File]::WriteAllText([IO.Path]::Combine($Root, 'ps-version'), $PSVersionTable.PSVersion.ToString())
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
Mark 'encoding-enter'
$utf8 = New-Object Text.UTF8Encoding($false, $true)
Mark 'encoding-returned'
Mark 'case-read-enter'
$case = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($CaseFile, $utf8))
Mark 'case-read'
$self = [Diagnostics.Process]::GetCurrentProcess()
Mark 'process-opened'
$records = New-Object 'Collections.Generic.List[object]'
Mark 'records-ready'
$clock = [Diagnostics.Stopwatch]::StartNew()
$done = $false
[IO.File]::WriteAllText([IO.Path]::Combine($Root, 'pid'), [string]$self.Id, $utf8)
Mark 'process-known'
try {
  while (-not $done -and $clock.ElapsedMilliseconds -lt 20000 -and -not (StopRequested)) {
    Mark 'pipe-enter'
    $server = New-Object IO.Pipes.NamedPipeServerStream($Pipe, [IO.Pipes.PipeDirection]::InOut, 1, [IO.Pipes.PipeTransmissionMode]::Byte, [IO.Pipes.PipeOptions]::Asynchronous)
    Mark 'pipe-created'
    try {
      if (-not [IO.File]::Exists([IO.Path]::Combine($Root, 'ready'))) { [IO.File]::WriteAllText([IO.Path]::Combine($Root, 'ready'), 'ready', $utf8) }
      Mark 'ready'
      $connect = $server.WaitForConnectionAsync()
      while (-not $connect.IsCompleted -and $clock.ElapsedMilliseconds -lt 20000 -and -not (StopRequested)) { Start-Sleep -Milliseconds 10 }
      if (-not $connect.IsCompleted) { break }
      $null = $connect.GetAwaiter().GetResult()
      Mark 'accepted'
      $reader = New-Object IO.StreamReader($server, $utf8, $false, 4096, $true)
      try {
        while (-not $done -and $clock.ElapsedMilliseconds -lt 20000) {
          $read = $reader.ReadLineAsync()
          while (-not $read.IsCompleted -and $clock.ElapsedMilliseconds -lt 20000 -and -not (StopRequested)) { Start-Sleep -Milliseconds 10 }
          if (-not $read.IsCompleted) { break }
          $line = $read.GetAwaiter().GetResult()
          if ($null -eq $line) { break }
          if ($line.Length -gt 65536) { throw 'fixture request limit' }
          $request = ConvertFrom-Json -InputObject $line
          if ($request.method -cnotin @('metadata','call','session_end','shutdown_if_pid')) { throw 'unexpected fixture method' }
          Mark 'request'
          $records.Add($request)
          switch -CaseSensitive ($request.method) {
            'metadata' {
              $metadata = [ordered]@{driver_version='0.73.7';contract_version='0.9.0';tools_list_schema_version='1';capability_version='1';mcp_protocol_version='2025-06-18';pid=$self.Id;embedded=$false;permissions_pending=$false}
              if ($case.permissions_pending) { $metadata.permissions_pending = $true }
              if ($case.bad_field -cin @('contract_version','tools_list_schema_version','capability_version','mcp_protocol_version')) { $metadata[[string]$case.bad_field] = 'fixture-incompatible' }
              $reply = @{ok=$true;result=$metadata}
            }
            'call' {
              $reply = $case.wire_result
              if ($case.named_session) { $done = $true }
            }
            'session_end' {
              $reply = @{ok=$true;result=@{}}
              if ([string]$request.session_id -clike 'cli-*') { $done = $true }
              elseif ([string]$request.session_id -cnotlike 'sdk-*') { throw 'unexpected fixture lease' }
            }
            'shutdown_if_pid' {
              if ($request.args.expected_pid -eq $self.Id) {
                $reply = @{ok=$true;result=@{shutdown=$true}}
                $done = $true
              } else {
                $reply = @{ok=$false;error="daemon pid mismatch (expected $($request.args.expected_pid), found $($self.Id))";exit_code=1}
              }
            }
          }
          $bytes = $utf8.GetBytes((ConvertTo-Json -InputObject $reply -Depth 40 -Compress) + "`n")
          if ($bytes.Length -gt 65536) { throw 'fixture response limit' }
          $write = $server.WriteAsync($bytes, 0, $bytes.Length)
          if (-not $write.Wait(5000)) { throw 'fixture write timeout' }
          $null = $write.GetAwaiter().GetResult()
        }
      } finally {
        $reader.Dispose()
      }
    } finally { $server.Dispose() }
  }
} finally {
  if ($clock.ElapsedMilliseconds -ge 20000) { Mark 'loop-budget-expired' }
  Mark 'exiting'
  [IO.File]::WriteAllText([IO.Path]::Combine($Root, 'records.json'), (ConvertTo-Json -InputObject @($records.ToArray()) -Depth 40 -Compress), $utf8)
}
