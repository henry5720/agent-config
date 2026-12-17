"""CUA 官方 CLI 的唯讀 Windows 身分檢查與有限子程序 Job；不實作 Driver IPC。"""
import ctypes as C
from ctypes import wintypes as W
from contextlib import contextmanager
from pathlib import Path
import os
import subprocess
import uuid


class Refused(RuntimeError):
    pass


class _JobBasic(C.Structure):
    _fields_ = [("per_process", C.c_longlong), ("per_job", C.c_longlong), ("flags", W.DWORD),
                ("min_ws", C.c_size_t), ("max_ws", C.c_size_t), ("active", W.DWORD),
                ("affinity", C.c_size_t), ("priority", W.DWORD), ("scheduling", W.DWORD)]


class _JobLimits(C.Structure):
    _fields_ = [("basic", _JobBasic), ("io", C.c_ulonglong * 6), ("process_mem", C.c_size_t),
                ("job_mem", C.c_size_t), ("peak_process", C.c_size_t), ("peak_job", C.c_size_t)]


class OwnedLaunch:
    """啟動交易只持有自己CreateProcess的handle/Job，成功後才解除rollback。"""
    def __init__(self, process, job, close):
        self.process = process; self.job = job; self.close = close

    def __del__(self):
        # 接收者在launch回傳邊界被取消時，也不能漏掉尚未commit的Job。
        if getattr(self, "job", None) is not None:
            self.close(self.job)
            self.job = None

    @property
    def pid(self): return self.process.pid

    def poll(self): return self.process.poll()

    def commit(self):
        api = NativeWindows()
        fn = api.k.SetInformationJobObject
        fn.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD]; fn.restype = W.BOOL
        limits = _JobLimits()  # 解除KILL_ON_JOB_CLOSE，保留成功的官方daemon。
        if not fn(self.job, 9, C.byref(limits), C.sizeof(limits)):
            raise Refused("startup Job 無法提交；仍保持rollback ownership")
        if not self.close(self.job):
            raise Refused("startup Job handle 無法關閉")
        self.job = None

    def rollback(self):
        if self.job is None:
            raise Refused("startup 已提交；不以PID-only回收")
        if not self.close(self.job):
            raise Refused("startup Job 回收無法確認")
        self.job = None
        try:
            self.process.wait(timeout=3)  # 同一Popen handle，不按PID重開。
        except subprocess.TimeoutExpired:
            raise Refused("startup 程序退出無法確認") from None


class NativeWindows:
    def __init__(self):
        if os.name != "nt":
            raise Refused("CUA --local 只接受原生 Windows")
        self.k = C.WinDLL("kernel32", use_last_error=True)
        self.a = C.WinDLL("advapi32", use_last_error=True)
        self.w = C.WinDLL("wtsapi32", use_last_error=True)
        self.secur = C.WinDLL("secur32", use_last_error=True)
        self.shell = C.WinDLL("shell32", use_last_error=True)
        self.ole = C.WinDLL("ole32", use_last_error=True)
        def bind(lib, name, args, ret=W.BOOL):
            fn = getattr(lib, name); fn.argtypes = args; fn.restype = ret
            return fn
        P = C.c_void_p
        self.close = bind(self.k, "CloseHandle", [W.HANDLE])
        self.open_process = bind(self.k, "OpenProcess", [W.DWORD, W.BOOL, W.DWORD], W.HANDLE)
        self.times = bind(self.k, "GetProcessTimes", [W.HANDLE] + [C.POINTER(W.FILETIME)] * 4)
        self.image = bind(self.k, "QueryFullProcessImageNameW", [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)])
        self.session = bind(self.k, "ProcessIdToSessionId", [W.DWORD, C.POINTER(W.DWORD)])
        self.wait = bind(self.k, "WaitForSingleObject", [W.HANDLE, W.DWORD], W.DWORD)
        self.open_token = bind(self.a, "OpenProcessToken", [W.HANDLE, W.DWORD, C.POINTER(W.HANDLE)])
        self.token_info = bind(self.a, "GetTokenInformation", [W.HANDLE, C.c_int, P, W.DWORD, C.POINTER(W.DWORD)])
        self.sid_text = bind(self.a, "ConvertSidToStringSidW", [P, C.POINTER(W.LPWSTR)])
        self.local_free = bind(self.k, "LocalFree", [P], P)
        self.wts = bind(self.w, "WTSQuerySessionInformationW", [W.HANDLE, W.DWORD, C.c_int, C.POINTER(P), C.POINTER(W.DWORD)])
        self.wts_free = bind(self.w, "WTSFreeMemory", [P], None)
        self.security = bind(self.a, "GetNamedSecurityInfoW", [W.LPWSTR, C.c_int, W.DWORD, C.POINTER(P), P, C.POINTER(P), P, C.POINTER(P)], W.DWORD)
        self.get_ace = bind(self.a, "GetAce", [P, W.DWORD, C.POINTER(P)])
        self.open_file = bind(self.k, "CreateFileW", [W.LPCWSTR, W.DWORD, W.DWORD, P, W.DWORD, W.DWORD, W.HANDLE], W.HANDLE)
        self.peer = bind(self.k, "GetNamedPipeServerProcessId", [W.HANDLE, C.POINTER(W.DWORD)])
        self.pipe_wait = bind(self.k, "WaitNamedPipeW", [W.LPCWSTR, W.DWORD])
        self.final_path = bind(self.k, "GetFinalPathNameByHandleW", [W.HANDLE, W.LPWSTR, W.DWORD, W.DWORD], W.DWORD)

    def sid(self, pointer):
        text = W.LPWSTR()
        if not self.sid_text(pointer, C.byref(text)):
            raise Refused("Windows SID 無法確認")
        try:
            return text.value
        finally:
            self.local_free(C.cast(text, C.c_void_p))

    def token(self, process):
        handle = W.HANDLE()
        if not self.open_token(process, 8, C.byref(handle)):
            raise Refused("Windows token 無法確認")
        try:
            size = W.DWORD()
            self.token_info(handle, 1, None, 0, C.byref(size))
            data = C.create_string_buffer(size.value)
            if not self.token_info(handle, 1, data, size, C.byref(size)):
                raise Refused("Windows user 無法確認")
            sid = self.sid(C.c_void_p.from_buffer(data).value)
            elevated = W.DWORD()
            if not self.token_info(handle, 20, C.byref(elevated), C.sizeof(elevated), C.byref(size)):
                raise Refused("Windows elevation 無法確認")
            return sid, bool(elevated.value)
        finally:
            self.close(handle)

    @contextmanager
    def pinned(self, pid):
        handle = self.open_process(0x101000, False, pid)
        if not handle:
            if C.get_last_error() in (87, 1168):
                yield None
                return
            raise Refused("程序無法唯讀核對；不當作已退出")
        try:
            status = self.wait(handle, 0)
            if status == 0:
                yield None
            elif status == 258:
                yield handle
            else:
                raise Refused("程序存活狀態無法確認")
        finally:
            self.close(handle)

    def identity(self, handle, pid):
        ts = [W.FILETIME() for _ in range(4)]
        image = C.create_unicode_buffer(32768); size = W.DWORD(len(image)); session = W.DWORD()
        if not (self.times(handle, *(C.byref(t) for t in ts)) and self.image(handle, 0, image, C.byref(size))
                and self.session(pid, C.byref(session))):
            raise Refused("程序身分無法確認")
        sid, _ = self.token(handle)
        return {"pid": pid, "created": (ts[0].dwHighDateTime << 32) | ts[0].dwLowDateTime,
                "exe": os.path.normcase(image.value), "session": session.value, "sid": sid}

    def inspect(self, pid):
        with self.pinned(pid) as handle:
            if handle is None:
                return None
            try:
                return self.identity(handle, pid)
            except Refused:
                # 退出可與image/token查詢交錯；只有同一held handle真的signal才算退出。
                # 有界等OS退出，不重送CLI或把任意查詢錯誤當dead。
                if self.wait(handle, 50) == 0:
                    return None
                raise

    def context(self):
        info = self.inspect(os.getpid())
        with self.pinned(os.getpid()) as handle:
            _, elevated = self.token(handle)
        if not info or elevated or info["session"] == 0:
            raise Refused("CUA --local 需要非提權、非 session 0 的登入桌面")
        pointer = C.c_void_p(); count = W.DWORD()
        if not self.wts(None, info["session"], 8, C.byref(pointer), C.byref(count)):
            raise Refused("Windows session 狀態無法確認")
        try:
            active = count.value >= 4 and C.cast(pointer, C.POINTER(W.DWORD)).contents.value == 0
        finally:
            self.wts_free(pointer)
        if not active:
            raise Refused("Windows session 不是 active")
        if not self.wts(None, info["session"], 5, C.byref(pointer), C.byref(count)):
            raise Refused("Windows 登入使用者無法確認")
        try:
            username = C.wstring_at(pointer) if pointer.value else ""
            if not username:
                raise Refused("Windows session 沒有登入使用者")
        finally:
            self.wts_free(pointer)
        if not self.wts(None, info["session"], 7, C.byref(pointer), C.byref(count)):
            raise Refused("Windows 登入 domain 無法確認")
        try:
            domain = C.wstring_at(pointer) if pointer.value else ""
        finally:
            self.wts_free(pointer)
        sam = C.create_unicode_buffer(32768); length = W.DWORD(len(sam))
        current_name = self.secur.GetUserNameExW
        current_name.argtypes = [C.c_int, W.LPWSTR, C.POINTER(W.DWORD)]; current_name.restype = C.c_ubyte
        if not current_name(2, sam, C.byref(length)) or sam.value.casefold() != (domain + chr(92) + username).casefold():
            raise Refused("process user 與 active 登入 session 不符")
        return {"sid": info["sid"], "session": info["session"]}

    def locations(self):
        # FOLDERID_LocalAppData：不搜尋 PATH，也不讀其他 client 私配。
        guid = (C.c_byte * 16).from_buffer_copy(uuid.UUID("F1B32785-6FBA-4FCF-9D55-7B8E7F157091").bytes_le)
        out = W.LPWSTR()
        fn = self.shell.SHGetKnownFolderPath
        fn.argtypes = [C.c_void_p, W.DWORD, W.HANDLE, C.POINTER(W.LPWSTR)]; fn.restype = C.c_long
        if fn(C.byref(guid), 0, None, C.byref(out)) != 0:
            raise Refused("LocalAppData 無法確認")
        try:
            root = Path(out.value)
        finally:
            self.ole.CoTaskMemFree.argtypes = [C.c_void_p]
            self.ole.CoTaskMemFree(C.cast(out, C.c_void_p))
        exe = root / "Programs/Cua/cua-driver/bin/cua-driver.exe"
        if not exe.is_file():
            raise Refused("官方固定位置找不到 cua-driver.exe；不自裝或搜尋 PATH")
        return exe, root / "agent-config/cua-local"

    def canonical_exe(self, exe):
        # 官方 bin 可能是 junction；只解析官方固定 locator，不修改它。
        handle = self.open_file(str(exe), 0x80, 7, None, 3, 0, None)
        if handle == C.c_void_p(-1).value:
            raise Refused("官方 exe 無法解析")
        try:
            buffer = C.create_unicode_buffer(32768)
            n = self.final_path(handle, buffer, len(buffer), 0)
            if not 0 < n < len(buffer):
                raise Refused("官方 exe 最終位置無法確認")
            return os.path.normcase(buffer.value.removeprefix("\\\\?\\"))
        finally:
            self.close(handle)

    def secure(self, path, sid):
        if path.is_symlink() or (getattr(path.stat(), "st_file_attributes", 0) & 0x400):
            raise Refused("state 路徑是 reparse point")
        owner = C.c_void_p(); dacl = C.c_void_p(); descriptor = C.c_void_p()
        if self.security(str(path), 1, 5, C.byref(owner), None, C.byref(dacl), None, C.byref(descriptor)):
            raise Refused("state owner/DACL 無法唯讀確認")
        try:
            if self.sid(owner) != sid or not dacl:
                raise Refused("state owner 或 DACL 不符")
            count = C.c_ushort.from_address(dacl.value + 4).value
            for index in range(count):
                ace = C.c_void_p()
                if not self.get_ace(dacl, index, C.byref(ace)):
                    raise Refused("state ACE 無法確認")
                kind = C.c_ubyte.from_address(ace.value).value
                flags = C.c_ubyte.from_address(ace.value + 1).value
                if kind == 1 or flags & 8:
                    continue
                if kind != 0:
                    raise Refused("state 含未支援的 ACE，停止")
                mask = C.c_uint32.from_address(ace.value + 4).value
                # FILE_DELETE_CHILD 可從目錄刪除state/PID，即使沒有檔案DELETE權限。
                if mask & (0x500D0000 | 0x116 | (0x40 if path.is_dir() else 0)):
                    trustee = self.sid(ace.value + 8)
                    if trustee not in (sid, "S-1-5-18", "S-1-5-32-544"):
                        raise Refused("state 可由其他身分寫入，停止")
        finally:
            self.local_free(descriptor)

    def peer_check(self, socket, pid):
        # 只是操作前檢查；官方 CLI 後續會自行重新連線，不承諾同 handle。
        handle = self.open_file(socket, 0xC0000000, 0, None, 3, 0x40000000, None)
        if handle == C.c_void_p(-1).value:
            raise Refused("自有 socket 無法唯讀核對")
        try:
            actual = W.DWORD()
            if not self.peer(handle, C.byref(actual)) or actual.value != pid:
                raise Refused("socket 已知 foreign 或無法核對")
        finally:
            self.close(handle)

    def pipe_present(self, socket):
        if self.pipe_wait(socket, 1):
            return True
        error = C.get_last_error()
        if error in (121, 231):
            return True
        if error in (2, 3):
            return False
        raise Refused("socket presence 無法確認")

    def command(self, exe, *args):
        return [str(exe), *args]

    def recover(self, state):
        # 僅供缺PID檔且無socket的自有starting紀錄；在可terminate的同一handle重核完整身分。
        handle = self.open_process(0x101001, False, state["pid"])
        if not handle:
            if C.get_last_error() in (87, 1168): return
            raise Refused("starting 程序無法持有；不按PID-only回收")
        try:
            status = self.wait(handle, 0)
            if status == 0: return
            if status != 258 or self.identity(handle, state["pid"]) != {k: state[k] for k in ("pid", "created", "exe", "session", "sid")}:
                raise Refused("starting 程序完整身分錯配；拒絕foreign")
            if self.pipe_present(state["socket"]):
                raise Refused("starting socket 已出現；不改成強制回收foreign endpoint")
            terminate = self.k.TerminateProcess
            terminate.argtypes = [W.HANDLE, W.UINT]; terminate.restype = W.BOOL
            if not terminate(handle, 1) or self.wait(handle, 3000) != 0:
                raise Refused("starting 回收未確認；保留紀錄，不假報停止")
        finally:
            self.close(handle)

    def launch(self, argv):
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, shell=False, close_fds=True,
                                   creationflags=0x4 | subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
        job = None
        try:
            # suspended root先綁owned Job再resume；inspect/save都可失敗而不漏daemon。
            job, close = finite_job(process)
            return OwnedLaunch(process, job, close)
        except BaseException:
            if job is not None: close(job)
            if process.poll() is None: process.kill()
            process.wait(timeout=3)
            raise


def finite_job(process):
    """在 suspended owned child 執行前綁 Job，確保官方 wrapper 後代有界收回。"""
    api = NativeWindows()
    K = api.k
    class ThreadEntry(C.Structure):
        _fields_ = [(n, W.DWORD) for n in ("size", "usage", "tid", "pid")] + [("base", W.LONG), ("delta", W.LONG), ("flags", W.DWORD)]
    K.CreateJobObjectW.argtypes = [C.c_void_p, W.LPCWSTR]; K.CreateJobObjectW.restype = W.HANDLE
    K.SetInformationJobObject.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD]
    K.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
    K.CreateToolhelp32Snapshot.argtypes = [W.DWORD, W.DWORD]; K.CreateToolhelp32Snapshot.restype = W.HANDLE
    K.Thread32First.argtypes = [W.HANDLE, C.POINTER(ThreadEntry)]; K.Thread32Next.argtypes = K.Thread32First.argtypes
    K.OpenThread.argtypes = [W.DWORD, W.BOOL, W.DWORD]; K.OpenThread.restype = W.HANDLE
    K.GetProcessIdOfThread.argtypes = [W.HANDLE]; K.GetProcessIdOfThread.restype = W.DWORD
    K.ResumeThread.argtypes = [W.HANDLE]; K.ResumeThread.restype = W.DWORD
    job = K.CreateJobObjectW(None, None)
    if not job:
        raise Refused("CLI Job 建立失敗")
    try:
        limits = _JobLimits(); limits.basic.flags = 0x2000
        if not K.SetInformationJobObject(job, 9, C.byref(limits), C.sizeof(limits)) or not K.AssignProcessToJobObject(job, int(process._handle)):
            raise Refused("CLI Job 綁定失敗；不執行")
        snapshot = K.CreateToolhelp32Snapshot(4, 0)
        if snapshot == C.c_void_p(-1).value:
            raise Refused("CLI primary thread 無法確認")
        try:
            entry = ThreadEntry(); entry.size = C.sizeof(entry); ids = []
            more = K.Thread32First(snapshot, C.byref(entry))
            while more:
                if entry.pid == process.pid:
                    ids.append(entry.tid)
                more = K.Thread32Next(snapshot, C.byref(entry))
        finally:
            api.close(snapshot)
        if len(ids) != 1:
            raise Refused("CLI suspended thread 不唯一")
        thread = K.OpenThread(2 | 0x800, False, ids[0])
        if not thread:
            raise Refused("CLI thread 無法開啟")
        try:
            if K.GetProcessIdOfThread(thread) != process.pid or K.ResumeThread(thread) == 0xFFFFFFFF:
                raise Refused("CLI thread 身分或 resume 失敗")
        finally:
            api.close(thread)
        return job, api.close
    except BaseException:
        api.close(job)
        raise
