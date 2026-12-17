//! 僅 hosted Windows 的 codec／單次 metadata peer 可行性測試；不是 CLI 或 production consumer。
#![cfg(windows)]
use std::ffi::c_void;
use std::fs::{File, OpenOptions};
use std::io::{self, Read, Write};
use std::os::windows::io::AsRawHandle;
use std::process::ExitCode;

#[repr(C)]
#[derive(Default)]
struct FileTime { low: u32, high: u32 }
impl FileTime { fn value(&self) -> u64 { (u64::from(self.high) << 32) | u64::from(self.low) } }
#[link(name = "kernel32")]
extern "system" {
    fn OpenProcess(access: u32, inherit: i32, pid: u32) -> *mut c_void;
    fn CloseHandle(handle: *mut c_void) -> i32;
    fn WaitForSingleObject(handle: *mut c_void, timeout: u32) -> u32;
    fn GetProcessTimes(handle: *mut c_void, created: *mut FileTime, exit: *mut FileTime, kernel: *mut FileTime, user: *mut FileTime) -> i32;
    fn ProcessIdToSessionId(pid: u32, session: *mut u32) -> i32;
    fn QueryFullProcessImageNameW(handle: *mut c_void, flags: u32, image: *mut u16, size: *mut u32) -> i32;
    fn GetNamedPipeServerProcessId(pipe: *mut c_void, pid: *mut u32) -> i32;
}
struct Owner(*mut c_void);
impl Drop for Owner { fn drop(&mut self) { unsafe { CloseHandle(self.0); } } }
impl Owner {
    fn pin(pid: u32) -> Result<Self, &'static str> {
        let handle = unsafe { OpenProcess(0x0010_1000, 0, pid) };
        if handle.is_null() { Err("owner-unavailable") } else { Ok(Self(handle)) }
    }
    fn matches(&self, pid: u32, session: u32, created: u64, image: &str) -> bool {
        let mut created_time = FileTime::default();
        let mut exit_time = FileTime::default();
        let mut kernel_time = FileTime::default();
        let mut user_time = FileTime::default();
        let mut actual_session = 0;
        let mut buffer = [0u16; 32768];
        let mut size = buffer.len() as u32;
        let ok = unsafe {
            WaitForSingleObject(self.0, 0) == 258 &&
            GetProcessTimes(self.0, &mut created_time, &mut exit_time, &mut kernel_time, &mut user_time) != 0 &&
            ProcessIdToSessionId(pid, &mut actual_session) != 0 &&
            QueryFullProcessImageNameW(self.0, 0, buffer.as_mut_ptr(), &mut size) != 0
        };
        ok && created_time.value() == created && actual_session == session &&
            String::from_utf16(&buffer[..size as usize]).map(|actual| actual.eq_ignore_ascii_case(image)).unwrap_or(false)
    }
}
fn peer(args: &[String]) -> Result<Vec<u8>, &'static str> {
    if args.len() != 7 { return Err("invalid-proof-args"); }
    let prefix = r"\\.\pipe\cua-cli-oracle-";
    let pipe = &args[2];
    let suffix = pipe.strip_prefix(prefix).ok_or("non-fixture-endpoint")?;
    if suffix.len() != 24 || !suffix.bytes().all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase()) {
        return Err("non-fixture-endpoint");
    }
    let pid: u32 = args[3].parse().map_err(|_| "invalid-owner")?;
    let session: u32 = args[4].parse().map_err(|_| "invalid-owner")?;
    let created: u64 = args[5].parse().map_err(|_| "invalid-owner")?;
    let owner = Owner::pin(pid)?;
    if !owner.matches(pid, session, created, &args[6]) { return Err("identity-mismatch"); }
    let mut connection: File = OpenOptions::new().read(true).write(true).open(pipe).map_err(|_| "connect-unavailable")?;
    let mut actual = 0;
    if unsafe { GetNamedPipeServerProcessId(connection.as_raw_handle(), &mut actual) } == 0 {
        return Err("peer-unavailable");
    }
    if actual != pid || !owner.matches(pid, session, created, &args[6]) { return Err("peer-mismatch"); }
    // 這個 proof 只送一次固定 metadata，父程序原有20秒期限可終止 owned child；不宣稱 production cancellation。
    connection.write_all(b"{\"method\":\"metadata\"}\n").map_err(|_| "unknown-write")?;
    let mut response = Vec::new();
    let mut byte = [0u8; 1];
    loop {
        let count = connection.read(&mut byte).map_err(|_| "unknown-read")?;
        if count == 0 { return Err("unknown-eof"); }
        response.push(byte[0]);
        if response.len() > 65536 { return Err("unknown-limit"); }
        if byte[0] == b'\n' { break; }
    }
    Ok(b"verified-request-completed\n".to_vec())
}
fn run() -> Result<Vec<u8>, &'static str> {
    let args: Vec<String> = std::env::args().collect();
    match args.get(1).map(String::as_str) {
        Some("codec") if args.len() == 2 => {
            let mut input = Vec::new();
            io::stdin().take(65537).read_to_end(&mut input).map_err(|_| "codec-input")?;
            if input.len() > 65536 { return Err("codec-limit"); }
            let value: serde_json::Value = serde_json::from_slice(&input).map_err(|_| "codec-invalid")?;
            let mut output = serde_json::to_vec_pretty(&value).map_err(|_| "codec-invalid")?;
            output.push(b'\n');
            Ok(output)
        }
        Some("peer") => peer(&args),
        _ => Err("invalid-proof-command"),
    }
}
fn main() -> ExitCode {
    match run() {
        Ok(bytes) => if io::stdout().write_all(&bytes).is_ok() { ExitCode::SUCCESS } else { ExitCode::from(74) },
        Err(code) => { let _ = writeln!(io::stderr(), "{code}"); ExitCode::from(65) }
    }
}
