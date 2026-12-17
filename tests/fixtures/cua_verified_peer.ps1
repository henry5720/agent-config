param(
  [ValidateSet('compile','server','client','probe','launch-fixture','stop-fixture')][string]$Mode,
  [string]$Pipe,
  [string]$Root,
  [int]$ExpectedPid,
  [int]$ExpectedSession,
  [long]$ExpectedStart,
  [string]$ExpectedExe,
  [string]$Cancel,
  [int]$BudgetMs = 1000,
  [int]$StallMs = 0
)
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System;
using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

public static class CuaFixturePeer {
  [DllImport("kernel32.dll", SetLastError = true)]
  static extern bool GetNamedPipeServerProcessId(IntPtr pipe, out uint pid);

  static bool Identity(Process owner, long ticks, string exe, int session) {
    return !owner.HasExited && owner.SessionId == session && owner.StartTime.ToUniversalTime().Ticks == ticks &&
      String.Equals(owner.MainModule.FileName, exe, StringComparison.OrdinalIgnoreCase);
  }

  static bool Cancelled(string path) { return !String.IsNullOrEmpty(path) && File.Exists(path); }

  public static string Exchange(string pipe, int pid, int session, long ticks, string exe, string cancel, int budget, bool probeOnly) {
    if (Cancelled(cancel)) return "cancelled-no-request";
    bool sent = false;
    string phase = "open-process";
    try {
      using (var owner = Process.GetProcessById(pid)) {
        phase = "pin-process";
        var pinned = owner.Handle;
        phase = "check-identity";
        if (!Identity(owner, ticks, exe, session)) return "identity-mismatch";
        using (var client = new NamedPipeClientStream(".", pipe, PipeDirection.InOut, PipeOptions.Asynchronous)) {
          phase = "connect-pipe";
          client.Connect(budget);
          phase = "check-peer";
          uint peer;
          if (!GetNamedPipeServerProcessId(client.SafePipeHandle.DangerousGetHandle(), out peer))
            return "peer-unavailable";
          if (peer != pid || !Identity(owner, ticks, exe, session)) return "peer-mismatch";
          if (Cancelled(cancel)) return "cancelled-no-request";
          if (probeOnly) return "peer-checked-no-request";
          var request = Encoding.ASCII.GetBytes("{\"method\":\"metadata\"}\n");
          var clock = Stopwatch.StartNew();
          sent = true;
          var write = client.WriteAsync(request, 0, request.Length);
          if (!write.Wait(budget)) return "unknown-timeout";
          write.GetAwaiter().GetResult();
          var buffer = new byte[4096];
          int total = 0;
          while (true) {
            var read = client.ReadAsync(buffer, 0, buffer.Length);
            while (!read.IsCompleted) {
              if (Cancelled(cancel)) return "unknown-cancel";
              if (clock.ElapsedMilliseconds >= budget) return "unknown-timeout";
              Thread.Sleep(5);
            }
            int count = read.GetAwaiter().GetResult();
            if (count == 0) return "unknown-eof";
            total += count;
            if (total > 65536) return "unknown-limit";
            if (Array.IndexOf(buffer, (byte)'\n', 0, count) >= 0) return "wire-only-not-ready";
          }
        }
      }
    } catch { return sent ? "unknown-io" : phase + "-unavailable"; }
  }

  static void Mark(string root, string name, string value) {
    var path = Path.Combine(root, name);
    File.WriteAllText(path + ".tmp", value);
    File.Move(path + ".tmp", path);
  }

  public static string Launch(string shell, string script, string pipe, string root) {
    using (var child = new Process()) {
      child.StartInfo = new ProcessStartInfo(shell,
        "-NoProfile -NonInteractive -File \"" + script + "\" -Mode server -Pipe " + pipe + " -Root \"" + root + "\"") {
        UseShellExecute = false, CreateNoWindow = true,
        RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
      };
      if (!child.Start()) return "fixture-launch-failed";
      child.StandardInput.Close();
      var clock = Stopwatch.StartNew();
      while (!File.Exists(Path.Combine(root, "ready")) && clock.ElapsedMilliseconds < 10000) {
        if (child.HasExited) return "fixture-launch-failed";
        Thread.Sleep(10);
      }
      if (!File.Exists(Path.Combine(root, "ready"))) {
        child.Kill();
        child.WaitForExit(2000);
        return "fixture-launch-failed";
      }
      Mark(root, "launcher-returning", "ready-to-return");
      return "fixture-launcher-finished";
    }
  }

  public static string StopFixture(int pid, int session, long ticks, string exe, string root) {
    try {
      using (var owner = Process.GetProcessById(pid)) {
        var pinned = owner.Handle;
        if (!Identity(owner, ticks, exe, session)) return "identity-mismatch";
        if (File.ReadAllText(Path.Combine(root, "pid")) != pid.ToString() ||
            File.ReadAllText(Path.Combine(root, "start")) != ticks.ToString()) return "fixture-state-mismatch";
        if (!File.Exists(Path.Combine(root, "stop"))) Mark(root, "stop", "stop");
        if (!owner.WaitForExit(1500)) {
          if (!File.Exists(Path.Combine(root, "stop-forced"))) Mark(root, "stop-forced", "owned-force-stop");
          owner.Kill();
          if (!owner.WaitForExit(2000)) return "fixture-cleanup-failed";
        }
        return "fixture-owned-exited";
      }
    } catch { return "fixture-not-owned-or-already-exited"; }
  }

  public static void Serve(string pipe, string root, int stall) {
    var process = Process.GetCurrentProcess();
    AppDomain.CurrentDomain.ProcessExit += delegate {
      try { Mark(root, "server-exit-event", "process-exit-event"); } catch { }
    };
    using (var server = new NamedPipeServerStream(pipe, PipeDirection.InOut, 1,
               PipeTransmissionMode.Byte, PipeOptions.Asynchronous)) {
      Mark(root, "pid", process.Id.ToString());
      Mark(root, "session", process.SessionId.ToString());
      Mark(root, "start", process.StartTime.ToUniversalTime().Ticks.ToString());
      Mark(root, "exe", process.MainModule.FileName);
      Mark(root, "ready", "ready");
      var wait = server.WaitForConnectionAsync();
      int count = 0;
      if (wait.Wait(10000)) {
        wait.GetAwaiter().GetResult();
        Mark(root, "accepted", "accepted");
        var buffer = new byte[4096];
        var read = server.ReadAsync(buffer, 0, buffer.Length);
        if (read.Wait(5000)) {
          int n = read.GetAwaiter().GetResult();
          if (n > 0) count = 1;
        }
        Mark(root, "requests", count.ToString());
        if (count != 0) {
          Thread.Sleep(stall);
          var reply = Encoding.ASCII.GetBytes("{\"ok\":true,\"result\":{}}\n");
          try { server.Write(reply, 0, reply.Length); } catch { }
        }
      } else {
        Mark(root, "accept-timeout", "accept-timeout");
        Mark(root, "requests", "0");
      }
    }
    Mark(root, "closed", "closed");
    var clock = Stopwatch.StartNew();
    while (!File.Exists(Path.Combine(root, "stop")) && clock.ElapsedMilliseconds < 10000) Thread.Sleep(10);
    Mark(root, "server-serve-return", "serve-return");
  }
}
'@ -ErrorAction Stop | Out-Null
if ($Mode -eq 'server') {
  [CuaFixturePeer]::Serve($Pipe, $Root, $StallMs)
} elseif ($Mode -eq 'launch-fixture') {
  $result = [CuaFixturePeer]::Launch([Diagnostics.Process]::GetCurrentProcess().MainModule.FileName, $PSCommandPath, $Pipe, $Root)
  [IO.File]::WriteAllText((Join-Path $Root 'launcher-method-returned'), 'method-returned')
  [Console]::Out.WriteLine($result)
} elseif ($Mode -eq 'stop-fixture') {
  [Console]::Out.WriteLine([CuaFixturePeer]::StopFixture($ExpectedPid, $ExpectedSession, $ExpectedStart, $ExpectedExe, $Root))
} elseif ($Mode -in @('client','probe')) {
  [Console]::Out.WriteLine([CuaFixturePeer]::Exchange($Pipe, $ExpectedPid, $ExpectedSession, $ExpectedStart, $ExpectedExe, $Cancel, $BudgetMs, ($Mode -eq 'probe')))
} else {
  [Console]::Out.WriteLine('fixture-compiled-not-production')
}
