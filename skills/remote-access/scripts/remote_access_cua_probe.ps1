function Test-CuaHealthReport {
  param([byte[]]$Output)
  try {
    $utf8 = New-Object Text.UTF8Encoding($false, $true)
    $raw = $utf8.GetString($Output)
    if ($raw -cnotmatch '\A\s*\{') { return 'invalid' }
    $report = ConvertFrom-Json -InputObject $raw -ErrorAction Stop
    $fields = @($report.PSObject.Properties.Name)
    if ($fields.Count -notin @(5,6) -or @($fields | Where-Object { $_ -cnotin @('schema_version','platform','driver_version','overall','checks','build') }).Count) { return 'invalid' }
    if ($fields -ccontains 'build') {
      $build = $report.build
      $names = @($build.PSObject.Properties.Name)
      if ($build -isnot [PSCustomObject] -or $names.Count -ne 3 -or
          @($names | Where-Object { $_ -cnotin @('version','git_sha','exe_sha256') }).Count -or
          $build.version -isnot [string] -or $build.version -cne $report.driver_version -or
          $build.git_sha -isnot [string] -or $build.git_sha -cnotmatch '\A(?:[0-9a-f]{7,64})?\z' -or
          $build.exe_sha256 -isnot [string] -or $build.exe_sha256 -cnotmatch '\A(?:[0-9a-f]{64})?\z') { return 'invalid' }
    }
    if ($report.schema_version -isnot [string] -or $report.schema_version -cne '1' -or
        $report.platform -isnot [string] -or $report.platform -cne 'win32' -or
        $report.driver_version -isnot [string] -or $report.driver_version -cnotmatch '\A[0-9]+\.[0-9]+\.[0-9]+\z' -or
        $report.overall -isnot [string] -or $report.overall -cne 'ok' -or $report.checks -isnot [array]) { return 'invalid' }
    $required = @('binary_version','platform_supported','session_active')
    $skipped = @('bundle_identity','tcc_accessibility','tcc_screen_recording','ax_capability','screen_capture_capability')
    $seen = @()
    foreach ($check in $report.checks) {
      $names = @($check.PSObject.Properties.Name)
      if (@($names | Where-Object { $_ -cnotin @('name','status','message','hint','data') }).Count -or
          $check.name -isnot [string] -or $check.status -isnot [string] -or $check.message -isnot [string] -or
          $seen -ccontains $check.name) { return 'invalid' }
      $seen += $check.name
      if ($required -ccontains $check.name) {
        if ($check.status -cne 'pass') { return 'checks' }
      } elseif ($skipped -cnotcontains $check.name -or $check.status -cne 'skip') { return 'invalid' }
    }
    if (@($required | Where-Object { $seen -cnotcontains $_ }).Count) { return 'checks' }
    return 'ok'
  } catch { return 'invalid' }
}

function Invoke-CuaHealth {
  param([string]$Executable, [int]$TimeoutMs = 10000, [int]$Limit = 65536)
  try {
    if (-not ('CuaHealthCapture' -as [type])) {
      Add-Type -TypeDefinition @'
using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
public sealed class CuaHealthCapture {
  public string Status = "invalid";
  public byte[] Output = new byte[0];
  public static CuaHealthCapture Run(string exe, string cwd, int timeout, int limit) {
    var result = new CuaHealthCapture();
    var p = new Process();
    bool started = false;
    try {
      p.StartInfo = new ProcessStartInfo(exe, "call health_report") {
        WorkingDirectory = cwd, UseShellExecute = false, CreateNoWindow = true,
        RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
      };
      started = p.Start();
      if (!started) return result;
      p.StandardInput.Write("{\"include\":[\"binary_version\",\"platform_supported\",\"session_active\"]}");
      p.StandardInput.Close();
      var clock = Stopwatch.StartNew();
      var streams = new Stream[] { p.StandardOutput.BaseStream, p.StandardError.BaseStream };
      var buffers = new byte[][] { new byte[4096], new byte[4096] };
      var reads = new Task<int>[] { null, null };
      var ended = new bool[] { false, false };
      int total = 0, errorBytes = 0;
      using (var output = new MemoryStream()) {
        while (!ended[0] || !ended[1] || !p.HasExited) {
          if (clock.ElapsedMilliseconds >= timeout) { result.Status = "timeout"; return result; }
          for (int i = 0; i < 2; i++) {
            if (ended[i]) continue;
            if (reads[i] == null) reads[i] = streams[i].ReadAsync(buffers[i], 0, buffers[i].Length);
            if (!reads[i].IsCompleted) continue;
            int count = reads[i].GetAwaiter().GetResult();
            reads[i] = null;
            if (count == 0) { ended[i] = true; continue; }
            total += count;
            if (total > limit) { result.Status = "limit"; return result; }
            if (i == 0) output.Write(buffers[i], 0, count);
            else errorBytes += count;
          }
          Thread.Sleep(5);
        }
        if (p.ExitCode != 0) result.Status = "exit";
        else if (errorBytes != 0) result.Status = "stderr";
        else { result.Output = output.ToArray(); result.Status = "captured"; }
      }
    } catch { result.Status = "invalid"; }
    finally {
      if (started) {
        try {
          if (!p.HasExited) p.Kill();
          if (!p.WaitForExit(2000)) result.Status = "cleanup";
        } catch { result.Status = "cleanup"; }
      }
      p.Dispose();
    }
    return result;
  }
}
'@ -ErrorAction Stop | Out-Null
    }
    $capture = [CuaHealthCapture]::Run($Executable, (Get-Location).Path, $TimeoutMs, $Limit)
    if ($capture.Status -ne 'captured') { return $capture.Status }
    return (Test-CuaHealthReport -Output $capture.Output)
  } catch { return 'invalid' }
}
