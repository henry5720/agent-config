"""僅隔離 fixture：同一 pipe handle 的 OS peer gate，不是 production CUA consumer。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

PWSH = os.environ.get("TEST_POWERSHELL") or shutil.which("pwsh")
FIXTURE = Path(__file__).resolve().parent / "fixtures/cua_verified_peer.ps1"


@unittest.skipUnless(PWSH, "沒有 PowerShell")
class PeerFixtureCompileTest(unittest.TestCase):
    def test_fixture_compiles_without_loading_windows_api_or_starting_server(self):
        result = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(FIXTURE), "-Mode", "compile"],
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        self.assertEqual(result.stdout.decode().strip(), "fixture-compiled-not-production")
        self.assertEqual(result.stderr, b"")


@unittest.skipUnless(sys.platform == "win32" and PWSH, "OS peer 證明必須在原生 Windows 實跑")
class VerifiedPeerFixtureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cua-peer-fixture-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.pipe = "cua-fixture-" + os.urandom(12).hex()
        self.processes = []
        self.orphans = []
        self.addCleanup(self.cleanup_owned)

    def command(self, mode, *args):
        return [PWSH, "-NoProfile", "-NonInteractive", "-File", str(FIXTURE), "-Mode", mode, *map(str, args)]

    def wait_file(self, path, budget=15):
        until = time.monotonic() + budget
        while not path.exists():
            if time.monotonic() >= until:
                self.fail("fixture 未在期限內產生預期固定 marker")
            time.sleep(0.02)
        return path

    def server(self, name, stall=0):
        root = self.root / name
        root.mkdir()
        process = subprocess.Popen(self.command("server", "-Pipe", self.pipe, "-Root", root, "-StallMs", stall),
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.processes.append((process, root))
        self.wait_file(root / "ready")
        identity = self.identity(root)
        self.assertEqual(identity["pid"], process.pid)
        return process, root, identity

    def identity(self, root):
        return {"pid": int((root / "pid").read_text()), "start": int((root / "start").read_text()),
                "session": int((root / "session").read_text()),
                "exe": (root / "exe").read_text(encoding="utf-8")}

    def stop_fixture(self, identity, root):
        result = subprocess.run(self.command("stop-fixture", "-Root", root, "-ExpectedPid", identity["pid"],
                                             "-ExpectedSession", identity["session"], "-ExpectedStart", identity["start"],
                                             "-ExpectedExe", identity["exe"]), capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        self.assertEqual(result.stderr, b"")
        return result.stdout.decode().strip()

    def client_command(self, identity, mode="client", cancel=None, budget=1000):
        args = ["-Pipe", self.pipe, "-ExpectedPid", identity["pid"], "-ExpectedSession", identity["session"],
                "-ExpectedStart", identity["start"],
                "-ExpectedExe", identity["exe"], "-BudgetMs", budget]
        if cancel is not None:
            args += ["-Cancel", cancel]
        return self.command(mode, *args)

    def client(self, identity, mode="client", cancel=None, budget=1000):
        result = subprocess.run(self.client_command(identity, mode, cancel, budget), capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        self.assertEqual(result.stderr, b"")
        return result.stdout.decode().strip()

    def requests(self, root):
        self.wait_file(root / "requests")
        return int((root / "requests").read_text())

    def cleanup_owned(self):
        for process, root in self.processes:
            (root / "stop").write_text("stop")
            try:
                out, err = process.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    out, err = process.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    out, err = process.communicate(timeout=3)
            self.assertIsNotNone(process.returncode)
            self.assertEqual(out, b"")
            self.assertEqual(err, b"")
        for identity, root in self.orphans:
            self.assertIn(self.stop_fixture(identity, root),
                          ("fixture-owned-exited", "fixture-not-owned-or-already-exited"))

    def test_reconnect_after_precheck_rejects_foreign_peer_before_any_request(self):
        owned, a, identity = self.server("owned-a")
        self.assertEqual(self.client(identity, mode="probe"), "peer-checked-no-request")
        self.wait_file(a / "closed")
        self.assertEqual(self.requests(a), 0)
        self.assertIsNone(owned.poll(), "A 必須仍存活，不能只測已退出的 PID")
        foreign, b, _ = self.server("foreign-b")
        self.assertEqual(self.client(identity), "peer-mismatch")
        self.assertEqual(self.requests(b), 0)
        self.assertIsNone(owned.poll())
        self.assertIsNone(foreign.poll(), "guard 不得停 foreign server")

    def test_stale_creation_identity_sends_zero_requests(self):
        _, root, identity = self.server("owned")
        stale = {**identity, "start": identity["start"] - 1}
        self.assertEqual(self.client(stale), "identity-mismatch")
        self.assertEqual(self.client(identity, mode="probe"), "peer-checked-no-request")
        self.assertEqual(self.requests(root), 0)

    def test_session_mismatch_sends_zero_requests(self):
        _, root, identity = self.server("owned")
        stale = {**identity, "session": identity["session"] + 1}
        self.assertEqual(self.client(stale), "identity-mismatch")
        self.assertEqual(self.client(identity, mode="probe"), "peer-checked-no-request")
        self.assertEqual(self.requests(root), 0)

    def test_executable_mismatch_sends_zero_requests(self):
        _, root, identity = self.server("owned")
        stale = {**identity, "exe": identity["exe"] + "-wrong"}
        self.assertEqual(self.client(stale), "identity-mismatch")
        self.assertEqual(self.client(identity, mode="probe"), "peer-checked-no-request")
        self.assertEqual(self.requests(root), 0)

    def test_fixture_server_survives_launcher_exit_and_owned_cleanup(self):
        root = self.root / "launched"
        root.mkdir()
        result = subprocess.run(self.command("launch-fixture", "-Pipe", self.pipe, "-Root", root),
                                capture_output=True, timeout=25)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        self.assertEqual(result.stderr, b"")
        self.assertEqual(result.stdout.decode().strip(), "fixture-launcher-finished")
        self.wait_file(root / "ready")
        identity = self.identity(root)
        self.orphans.append((identity, root))
        self.assertEqual(self.client(identity), "wire-only-not-ready")
        self.assertEqual(self.requests(root), 1)
        self.assertEqual(self.stop_fixture(identity, root), "fixture-owned-exited")

    def test_launcher_process_exit_and_stream_eof_diagnostic(self):
        root = self.root / "diagnostic-launch"
        root.mkdir()
        begin, wall_begin = time.monotonic(), time.time_ns()
        elapsed = lambda: round((time.monotonic() - begin) * 1000)
        launcher = subprocess.Popen(self.command("launch-fixture", "-Pipe", self.pipe, "-Root", root),
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        data = {"stdout": bytearray(), "stderr": bytearray()}
        eof = {name: threading.Event() for name in data}
        eof_ms = {name: -1 for name in data}
        overflow = {name: False for name in data}
        read_error = {name: False for name in data}

        def drain(name, stream):
            try:
                while True:
                    chunk = os.read(stream.fileno(), 4096)
                    if not chunk:
                        eof_ms[name] = elapsed()
                        eof[name].set()
                        break
                    if len(data[name]) + len(chunk) <= 4096:
                        data[name].extend(chunk)
                    else:
                        overflow[name] = True
            except OSError:
                read_error[name] = True
            finally:
                stream.close()

        readers = [threading.Thread(target=drain, args=(name, stream), daemon=True)
                   for name, stream in (("stdout", launcher.stdout), ("stderr", launcher.stderr))]
        for reader in readers:
            reader.start()
        diag = {"client_stage": "not-run", "owned_stop": "not-run"}
        identity = None
        try:
            code = launcher.wait(timeout=25)
            diag.update(launcher_exit_ms=elapsed(), stdout_eof_at_exit=eof["stdout"].is_set(),
                        stderr_eof_at_exit=eof["stderr"].is_set(), server_ready_at_exit=(root / "ready").exists(),
                        server_accepted_at_exit=(root / "accepted").exists(),
                        server_exit_event_at_exit=(root / "server-exit-event").exists())
            self.assertEqual(code, 0)
            self.wait_file(root / "ready")
            identity = self.identity(root)
            self.orphans.append((identity, root))
            diag["client_start_ms"] = elapsed()
            status = self.client(identity)
            allowed = {"wire-only-not-ready", "identity-mismatch", "peer-mismatch", "peer-unavailable",
                       "open-process-unavailable", "pin-process-unavailable", "check-identity-unavailable",
                       "connect-pipe-unavailable", "check-peer-unavailable", "unknown-io", "unknown-timeout"}
            diag["client_stage"] = status if status in allowed else "unexpected-fixture-output"
            diag["client_return_ms"] = elapsed()
            self.assertTrue(status == "wire-only-not-ready", "fixture exchange failed; see fixed client_stage")
            self.assertEqual(self.requests(root), 1)
            diag["owned_stop"] = self.stop_fixture(identity, root)
            diag["owned_stop_ms"] = elapsed()
            self.assertEqual(diag["owned_stop"], "fixture-owned-exited")
        finally:
            if identity is not None and diag["owned_stop"] == "not-run":
                diag["owned_stop"] = self.stop_fixture(identity, root)
                diag["owned_stop_ms"] = elapsed()
            if launcher.poll() is None:
                launcher.kill()
                launcher.wait(timeout=3)
            for reader in readers:
                reader.join(timeout=2)
            diag.update(stdout_eof_ms=eof_ms["stdout"], stderr_eof_ms=eof_ms["stderr"],
                        reader_still_alive=any(reader.is_alive() for reader in readers),
                        read_error=any(read_error.values()), output_overflow=any(overflow.values()))
            for name in ("ready", "launcher-returning", "launcher-method-returned", "accepted", "closed",
                         "accept-timeout", "server-serve-return", "server-exit-event", "stop-forced"):
                path = root / name
                diag[name + "_ms"] = round((path.stat().st_mtime_ns - wall_begin) / 1000000) if path.exists() else -1
            print("CUA_LAUNCHER_DIAG " + json.dumps(diag, sort_keys=True))
        self.assertFalse(diag["reader_still_alive"])
        self.assertFalse(diag["read_error"])
        self.assertFalse(diag["output_overflow"])
        self.assertTrue(eof["stdout"].is_set() and eof["stderr"].is_set())
        self.assertEqual(bytes(data["stdout"]).decode().strip(), "fixture-launcher-finished")
        self.assertEqual(bytes(data["stderr"]), b"")

    def test_pre_send_cancel_sends_zero_requests(self):
        _, root, identity = self.server("owned")
        cancel = self.root / "cancel"
        cancel.write_text("cancel")
        self.assertEqual(self.client(identity, cancel=cancel), "cancelled-no-request")
        self.assertEqual(self.client(identity, mode="probe"), "peer-checked-no-request")
        self.assertEqual(self.requests(root), 0)

    def test_timeout_after_send_is_unknown_and_never_retried(self):
        _, root, identity = self.server("owned", stall=2000)
        self.assertEqual(self.client(identity, budget=200), "unknown-timeout")
        self.assertEqual(self.requests(root), 1)

    def test_cancel_after_send_is_unknown_and_never_retried(self):
        _, root, identity = self.server("owned", stall=3000)
        cancel = self.root / "cancel"
        client = subprocess.Popen(self.client_command(identity, cancel=cancel, budget=5000),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            self.wait_file(root / "requests")
            cancel.write_text("cancel")
            out, err = client.communicate(timeout=10)
            self.assertEqual(client.returncode, 0)
            self.assertEqual(err, b"")
            self.assertEqual(out.decode().strip(), "unknown-cancel")
            self.assertEqual(self.requests(root), 1)
        finally:
            if client.poll() is None:
                client.kill()
                client.communicate(timeout=3)

    def test_peer_proof_alone_does_not_claim_protocol_authorization_or_readiness(self):
        _, root, identity = self.server("owned")
        self.assertEqual(self.client(identity), "wire-only-not-ready")
        self.assertEqual(self.requests(root), 1)


if __name__ == "__main__":
    unittest.main()
