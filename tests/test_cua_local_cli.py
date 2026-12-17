"""兩個公開入口只接 fake 官方CLI；不啟真Driver、不碰登入桌面。"""
import contextlib
import ctypes as C
import struct
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/remote-access/scripts"
sys.path.insert(0, str(SCRIPTS))
import remote_access_cua_local as local
import remote_access_cua_process as execution
from remote_access_cua_windows import NativeWindows, Refused

FAKE = r'''
import json,os,sys,time,subprocess
from pathlib import Path
root=Path(__file__).parent
args=sys.argv[1:]
with (root/'argv.jsonl').open('a',encoding='utf-8') as log: log.write(json.dumps(args)+'\n')
mode=args[0]
socket=args[args.index('--socket')+1]
nonce=socket.rsplit('-',1)[1]
alive=root/'state'/ (nonce+'.alive')
if mode=='serve':
 if os.environ.get('FAKE_START_MODE')=='missing':
  time.sleep(30);sys.exit(0)
 p=Path(args[args.index('--pid-file')+1]);p.write_text(str(os.getpid()))
 alive.write_text(str(os.getpid()))
 end=time.monotonic()+30
 while alive.exists() and time.monotonic()<end:time.sleep(.01)
 sys.exit(0)
if mode=='stop':
 expected=int(args[args.index('--expected-pid')+1])
 if not alive.exists() or int(alive.read_text())!=expected:sys.exit(9)
 alive.unlink();sys.stdout.buffer.write(b'stop-ok\n');sys.exit(0)
params=sys.stdin.buffer.read()
(root/'input.json').write_bytes(params)
if args[1]=='health_report':
 if os.environ.get('FAKE_HEALTH')=='bad':print('{"PRIVATE_TITLE":"do-not-echo"}');sys.exit(0)
 print(json.dumps({'schema_version':'1','platform':'win32','driver_version':'0.73.7','overall':'ok','checks':[{'name':n,'status':'pass','message':'fixture'} for n in ['binary_version','platform_supported','session_active']]}));sys.exit(0)
if args[1]=='slow':
 child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'])
 (root/'child.pid').write_text(str(child.pid));time.sleep(30)
if '--screenshot-out-file' in args:Path(args[args.index('--screenshot-out-file')+1]).write_bytes(b'PNG\x00\xff')
sys.stdout.buffer.write(b'\x00\xffofficial\n');sys.stderr.buffer.write(b'\x80err\n');sys.exit(47)
'''


class BinaryOutput(io.StringIO):
    def __init__(self):
        super().__init__(); self.buffer = io.BytesIO()
    def reconfigure(self, **kwargs):
        pass


class FakeLaunch:
    def __init__(self, process, marker, owned=None):
        self.process = process; self.marker = marker; self.owned = owned
    @property
    def pid(self): return self.process.pid
    def poll(self): return self.process.poll()
    def wait(self, **kwargs): return self.process.wait(**kwargs)
    def commit(self):
        if self.owned: self.owned.commit()
    def rollback(self):
        if self.owned: self.owned.rollback()
        else:
            if self.process.poll() is None: self.process.kill()  # held Popen，不按PID重開。
            self.process.wait(timeout=3)
        self.marker.unlink(missing_ok=True)


class FakeOS:
    def __init__(self, root):
        self.root = root; self.processes = {}; self.overrides = {}; self.commands = []
        self.native = NativeWindows() if os.name == "nt" else None
        current = self.native.inspect(os.getpid()) if self.native else {"sid": "fixture-user", "session": 17}
        self.ctx = {k: current[k] for k in ("sid", "session")}
        # uv venv的Scripts/python.exe可只是redirector；以目前實際PE啟fake server，
        # 不讓測試launcher委派PID被誤認為官方serve，也不放寬production身分檢查。
        self.binary = current["exe"] if self.native else sys.executable
    def context(self): return dict(self.ctx)
    def locations(self): return Path(self.binary), self.root / "state"
    def canonical_exe(self, exe):
        return self.native.inspect(os.getpid())["exe"] if self.native else os.path.normcase(str(exe))
    def command(self, exe, *args):
        self.commands.append(args)
        return [str(exe), str(self.root / "fake_cli.py"), *args]
    def secure(self, path, sid):
        if path.is_symlink() or sid != self.ctx["sid"]:
            raise Refused("fake state owner/reparse mismatch")
    def inspect(self, pid):
        if pid in self.overrides: return self.overrides[pid]
        item = self.processes.get(pid)
        if not item or item.poll() is not None: return None
        if self.native: return self.native.inspect(pid)
        return {"pid": pid, "created": pid * 100, "exe": os.path.normcase(sys.executable), **self.ctx}
    def launch(self, argv):
        owned = self.native.launch(argv) if self.native else None
        process = owned.process if owned else subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.processes[process.pid] = process
        socket = argv[argv.index("--socket") + 1]
        return FakeLaunch(process, self.marker(socket), owned)
    def recover(self, state):
        if self.native:
            self.native.recover(state)
        else:
            expected = {k: state[k] for k in ("pid", "created", "exe", "sid", "session")}
            if self.inspect(state["pid"]) != expected: raise Refused("fake foreign recovery")
            self.processes[state["pid"]].kill(); self.processes[state["pid"]].wait(timeout=3)
    def marker(self, socket): return self.root / "state" / (socket.rsplit("-", 1)[1] + ".alive")
    def pipe_present(self, socket): return self.marker(socket).exists()
    def peer_check(self, socket, pid):
        if not self.marker(socket).exists() or int(self.marker(socket).read_text()) != pid:
            raise Refused("fake foreign socket")
    def close(self):
        for process in self.processes.values():
            if process.poll() is None: process.kill()
            process.wait(timeout=3)


class OfficialLocalCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "fake_cli.py").write_text(FAKE, encoding="ascii")
        self.api = FakeOS(self.root); self.addCleanup(self.api.close)
        self.env = {"REMOTE_ACCESS_SERVICES": str(self.root / "services.yaml")}
        (self.root / "services.yaml").write_text('services:\n  cua:\n    mode: herdr\n    local_windows: true\n', encoding="ascii")
        self.entries = [ROOT / "skills/device-access/scripts/device-access", SCRIPTS / "remote-access"]

    def invoke(self, entry, argv):
        loader = importlib.machinery.SourceFileLoader("local_entry", str(entry))
        spec = importlib.util.spec_from_loader(loader.name, loader); module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        out = BinaryOutput(); err = BinaryOutput(); code = 0
        with patch.dict(os.environ, self.env), patch.object(sys, "platform", "win32"), \
                patch.object(local, "NativeWindows", return_value=self.api), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try: module.main(argv)
            except SystemExit as exit:
                code = exit.code if isinstance(exit.code, int) else 1
        return code, out, err

    def state(self): return json.loads((self.root / "state/state.json").read_text())

    def test_two_entries_up_ps_call_down_preserve_real_bytes_exit_and_argv(self):
        for entry in self.entries:
            with self.subTest(entry=entry.name):
                code, out, err = self.invoke(entry, ["up", "cua", "--local"])
                self.assertEqual(code, 0, err.getvalue()); self.assertIn('"health": "ok"', out.getvalue())
                state = self.state(); self.assertNotIn("cua-driver", state["socket"])
                self.assertEqual(self.invoke(entry, ["ps", "cua", "--local"])[0], 0)
                shot = self.root / "shot 空 白.png"
                params = '{"message":"中文; & no-shell"}'
                code, out, err = self.invoke(entry, ["call", "cua", "--local", "fixture", params, "--screenshot", str(shot)])
                self.assertEqual((code, out.buffer.getvalue(), err.buffer.getvalue()), (47, b"\x00\xffofficial\n", b"\x80err\n"))
                self.assertEqual((self.root / "input.json").read_bytes(), params.encode())
                self.assertEqual(shot.read_bytes(), b"PNG\x00\xff")
                code, out, err = self.invoke(entry, ["down", "cua", "--local"])
                self.assertEqual(code, 0, err.getvalue())
                self.assertFalse((self.root / "state/state.json").exists())
        calls = [args for args in self.api.commands if args[0] == "stop"]
        self.assertEqual(len(calls), 2)
        self.assertTrue(all("--expected-pid" in args for args in calls))

    def test_known_identity_session_pidfile_and_peer_mismatches_never_call_or_stop(self):
        self.assertEqual(self.invoke(self.entries[0], ["up", "cua", "--local"])[0], 0)
        state = self.state(); before = len(self.api.commands)
        for field, wrong in (("created", state["created"] + 1), ("exe", "foreign"), ("sid", "foreign"), ("session", -1)):
            self.api.overrides[state["pid"]] = {k: state[k] for k in ("pid", "created", "exe", "sid", "session")}
            self.api.overrides[state["pid"]][field] = wrong
            for action in ("call", "down"):
                argv = [action, "cua", "--local"] + (["fixture"] if action == "call" else [])
                self.assertNotEqual(self.invoke(self.entries[0], argv)[0], 0)
        self.api.overrides.clear()
        self.api.marker(state["socket"]).write_text("123")
        self.assertNotEqual(self.invoke(self.entries[0], ["down", "cua", "--local"])[0], 0)
        self.api.marker(state["socket"]).write_text(str(state["pid"]))
        (self.root / "state" / state["pidfile"]).write_text("123")
        self.assertNotEqual(self.invoke(self.entries[0], ["call", "cua", "--local", "fixture"])[0], 0)
        self.assertEqual(len(self.api.commands), before)

    def test_health_never_echoes_title_or_creates_raw_output_files(self):
        self.assertEqual(self.invoke(self.entries[0], ["up", "cua", "--local"])[0], 0)
        with patch.dict(os.environ, {"FAKE_HEALTH": "bad"}):
            code, out, err = self.invoke(self.entries[1], ["ps", "cua", "--local"])
        self.assertEqual(code, 1); self.assertIn('"health": "invalid"', out.getvalue())
        self.assertNotIn("PRIVATE_TITLE", out.getvalue() + err.getvalue())
        self.assertFalse(any(p.suffix in (".out", ".err") for p in (self.root / "state").iterdir()))

    def test_both_entries_dry_run_none_running_stale_never_mutates_or_launches(self):
        def snapshot():
            return {str(p.relative_to(self.root)): (None if p.is_dir() else p.read_bytes(), p.stat().st_mtime_ns)
                    for p in self.root.rglob("*")}
        for mode in ("none", "running", "stale"):
            if mode == "running":
                self.assertEqual(self.invoke(self.entries[0], ["up", "cua", "--local"])[0], 0)
            if mode == "stale":
                state = self.state(); process = self.api.processes[state["pid"]]
                process.kill(); process.wait(timeout=3)
                self.api.marker(state["socket"]).unlink()
            before = snapshot(); commands = list(self.api.commands)
            for entry in self.entries:
                for action in ("up", "down"):
                    with self.subTest(mode=mode, entry=entry.name, action=action):
                        code, out, err = self.invoke(entry, [action, "cua", "--local", "--dry-run"])
                        self.assertEqual(code, 0, err.getvalue())
                        self.assertEqual(snapshot(), before)
                        self.assertEqual(self.api.commands, commands)

    def test_timeout_is_not_retried_and_preserves_daemon_state(self):
        self.assertEqual(self.invoke(self.entries[0], ["up", "cua", "--local"])[0], 0)
        state = self.state()
        with patch.object(local, "run_cli", return_value=execution.Result(124, status="timeout")) as runner:
            code, out, err = self.invoke(self.entries[1], ["call", "cua", "--local", "fixture"])
        self.assertEqual(code, 124); self.assertEqual(runner.call_count, 1)
        self.assertIn("不重試", err.getvalue())
        self.assertEqual(self.state(), state); self.assertIsNotNone(self.api.inspect(state["pid"]))

    def test_stale_process_with_existing_socket_is_foreign_not_adopted(self):
        self.assertEqual(self.invoke(self.entries[0], ["up", "cua", "--local"])[0], 0)
        state = self.state(); self.api.overrides[state["pid"]] = None
        before = len(self.api.commands)
        self.assertNotEqual(self.invoke(self.entries[0], ["up", "cua", "--local"])[0], 0)
        self.assertEqual(len(self.api.commands), before)
        self.assertTrue((self.root / "state/state.json").exists())

    def test_directory_delete_child_ace_rejected_without_changing_real_acl(self):
        api = NativeWindows.__new__(NativeWindows)
        owner = C.create_string_buffer(16); acl = C.create_string_buffer(8)
        C.c_ushort.from_buffer(acl, 4).value = 1
        ace = C.create_string_buffer(struct.pack("<BBHI", 0, 0, 20, 0x40) + bytes(12))
        def security(path, kind, flags, out_owner, group, out_acl, sacl, out_sd):
            C.cast(out_owner, C.POINTER(C.c_void_p))[0] = C.addressof(owner)
            C.cast(out_acl, C.POINTER(C.c_void_p))[0] = C.addressof(acl)
            return 0
        def get_ace(acl_pointer, index, out):
            C.cast(out, C.POINTER(C.c_void_p))[0] = C.addressof(ace)
            return True
        api.security = security; api.get_ace = get_ace; api.local_free = Mock()
        api.sid = lambda pointer: "owner" if getattr(pointer, "value", pointer) == C.addressof(owner) else "foreign"
        with self.assertRaises(Refused): api.secure(self.root, "owner")
        api.sid = lambda pointer: "owner"
        api.secure(self.root, "owner")

    def test_lock_rejects_concurrent_operation(self):
        manager = local.LocalCua(self.api)
        with manager.lock():
            with self.assertRaises(Refused):
                with local.LocalCua(self.api).lock(): pass

    def test_startup_inspect_or_save_failure_reaps_only_this_launch(self):
        sentinel = subprocess.Popen([self.api.binary, "-c", "import time;time.sleep(30)"])
        def close_sentinel():
            if sentinel.poll() is None: sentinel.kill()
            sentinel.wait(timeout=3)
        self.addCleanup(close_sentinel)
        for entry in self.entries:
            for fault in ("inspect", "save", "save_after_replace"):
                with self.subTest(entry=entry.name, fault=fault):
                    before = set(self.api.processes)
                    inspect = self.api.inspect
                    def fail_inspect(pid):
                        if pid not in before: raise Refused("fixture inspect failure")
                        return inspect(pid)
                    save = local.LocalCua.save
                    def fail_save(manager, state):
                        if fault == "save_after_replace": save(manager, state)
                        raise OSError("fixture save failure")
                    seam = patch.object(self.api, "inspect", side_effect=fail_inspect) if fault == "inspect" else \
                        patch.object(local.LocalCua, "save", fail_save)
                    with seam:
                        code, out, err = self.invoke(entry, ["up", "cua", "--local"])
                    self.assertNotEqual(code, 0)
                    self.assertTrue(all(p.poll() is not None for pid, p in self.api.processes.items() if pid not in before))
                    self.assertFalse((self.root / "state/state.json").exists())
                    self.assertIsNone(sentinel.poll())
                    self.assertEqual(self.invoke(entry, ["down", "cua", "--local"])[0], 0)

    def test_startup_missing_pid_timeout_and_cancel_roll_back(self):
        for entry in self.entries:
            for fault in ("timeout", "cancel"):
                with self.subTest(entry=entry.name, fault=fault):
                    before = set(self.api.processes)
                    sleep = time.sleep; cancelled = False
                    def cancel_once(seconds):
                        nonlocal cancelled
                        if not cancelled:
                            cancelled = True; raise KeyboardInterrupt
                        sleep(seconds)
                    delay = patch.object(local.time, "sleep", side_effect=cancel_once) if fault == "cancel" else contextlib.nullcontext()
                    with patch.dict(os.environ, {"FAKE_START_MODE": "missing"}), \
                            patch.object(local, "STARTUP_TIMEOUT", 0.1, create=True), delay:
                        code, out, err = self.invoke(entry, ["up", "cua", "--local"])
                    self.assertEqual(code, 130 if fault == "cancel" else 1)
                    self.assertTrue(all(p.poll() is not None for pid, p in self.api.processes.items() if pid not in before))
                    self.assertFalse((self.root / "state/state.json").exists())
                    self.assertEqual(self.invoke(entry, ["down", "cua", "--local"])[0], 0)

    def test_both_entries_recover_legacy_starting_record_without_pid_file(self):
        for entry in self.entries:
            with self.subTest(entry=entry.name):
                manager = local.LocalCua(self.api); nonce = "b" * 32
                socket = "\\\\.\\pipe\\agent-config-cua-" + nonce
                pidfile = manager.root / (nonce + ".pid")
                with manager.lock(), patch.dict(os.environ, {"FAKE_START_MODE": "missing"}):
                    owned = self.api.launch(manager.argv("serve", "--socket", socket, "--pid-file", str(pidfile)))
                    state = {"schema": 1, **self.api.inspect(owned.pid), "nonce": nonce, "socket": socket, "pidfile": pidfile.name}
                    manager.save(state); owned.commit()  # 模擬舊版已留下的完整starting紀錄。
                self.assertFalse(pidfile.exists())
                before = len(self.api.commands)
                pidfile.mkdir()  # 已知錯類型，不是可恢復的missing PID。
                self.assertNotEqual(self.invoke(entry, ["down", "cua", "--local"])[0], 0)
                self.assertIsNone(owned.poll()); pidfile.rmdir()
                self.api.overrides[owned.pid] = {k: state[k] for k in ("pid", "created", "exe", "session", "sid")}
                self.api.overrides[owned.pid]["created"] += 1
                self.assertNotEqual(self.invoke(entry, ["down", "cua", "--local"])[0], 0)
                self.assertTrue(manager.path.exists()); self.assertIsNone(owned.poll())
                self.api.overrides.clear()
                with patch.object(self.api, "recover", side_effect=Refused("fixture recovery unknown")):
                    self.assertNotEqual(self.invoke(entry, ["down", "cua", "--local"])[0], 0)
                self.assertTrue(manager.path.exists()); self.assertIsNone(owned.poll())
                code, out, err = self.invoke(entry, ["down", "cua", "--local"])
                self.assertEqual(code, 0, err.getvalue())
                self.assertIsNotNone(owned.poll()); self.assertEqual(len(self.api.commands), before)
                self.assertFalse(manager.path.exists())

    def test_recovery_rechecks_full_identity_on_terminate_handle(self):
        api = NativeWindows.__new__(NativeWindows)
        state = {"pid": 456, "created": 1, "exe": "fixture", "session": 17, "sid": "owner"}
        api.open_process = Mock(return_value=123); api.wait = Mock(return_value=258)
        api.identity = Mock(return_value={**state, "created": 2}); api.close = Mock()
        api.k = SimpleNamespace(TerminateProcess=Mock())
        with self.assertRaises(Refused): api.recover(state)
        api.identity.assert_called_once_with(123, 456)
        api.open_process.assert_called_once_with(0x101001, False, 456)
        api.k.TerminateProcess.assert_not_called()
        api.close.assert_called_once_with(123)

    def test_inspector_racing_exit_requires_same_held_handle_signal(self):
        api = NativeWindows.__new__(NativeWindows)
        api.pinned = lambda pid: contextlib.nullcontext(123)
        api.identity = Mock(side_effect=Refused("query raced exit or unknown"))
        api.wait = Mock(return_value=0)
        self.assertIsNone(api.inspect(456))
        api.wait.assert_called_once_with(123, 50)
        api.wait.return_value = 258
        with self.assertRaises(Refused): api.inspect(456)

    @unittest.skipUnless(os.name == "nt", "Windows原生Job才驗後代回收；不測實際登入桌面")
    def test_windows_finite_job_timeout_kills_owned_wrapper_descendant(self):
        result = execution.run_cli([sys.executable, str(self.root / "fake_cli.py"), "call", "slow", "--socket", "fixture-abc"], timeout=3, capture=True)
        self.assertEqual(result.status, "timeout")
        child = int((self.root / "child.pid").read_text())
        end = time.monotonic() + 3
        while self.api.native.inspect(child) is not None and time.monotonic() < end: time.sleep(.02)
        self.assertIsNone(self.api.native.inspect(child))

    @unittest.skipUnless(os.name == "nt", "Windows原生API只在Windows驗")
    def test_windows_inspector_reads_actual_held_process_and_state_acl(self):
        native = self.api.native
        own = native.inspect(os.getpid())
        self.assertEqual(own["pid"], os.getpid()); self.assertGreater(own["created"], 0)
        # CI可能elevated，不能以它冒充一般權限active desktop驗收。
        with patch.object(native, "inspect", return_value={**own, "session": 0}):
            with self.assertRaises(Refused): native.context()


if __name__ == "__main__": unittest.main()
