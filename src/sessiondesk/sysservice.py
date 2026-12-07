"""SessionDesk service (SYSTEM), for administrator access like AnyDesk.

Installed once per PC by an administrator ("Permitir acesso de administrador" in
Configurações, or `SessionDesk.exe --install-service` as admin):
* the program is copied to C:\\Program Files\\SessionDesk (only admins can change it:
  a copy in a user's folder running as SYSTEM would let that user become SYSTEM);
* a scheduled task runs `SessionDesk.exe --service` as SYSTEM at boot and at every
  logon, restarting it if it stops;
* the service keeps one SYSTEM agent (sysagent.py) in each session with a logged-on
  user, restarts it if it dies and replaces it after an update;
* the service updates itself from the signed releases (same key check as the app).
"""
import ctypes
import os
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Optional

from sessiondesk import __version__
from sessiondesk import sysagent

TASK_NAME = r"\SessionDesk\Servico"
NO_WINDOW = 0x08000000

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)
userenv = ctypes.WinDLL("userenv", use_last_error=True)


def program_dir() -> Path:
    return Path(os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or r"C:\Program Files") / "SessionDesk"


def service_exe() -> Path:
    return program_dir() / "SessionDesk.exe"


def data_dir() -> Path:
    p = Path(os.environ.get("ProgramData") or r"C:\ProgramData") / "SessionDesk"
    p.mkdir(parents=True, exist_ok=True)
    return p


def log(msg: str) -> None:
    try:
        path = data_dir() / "service.log"
        if path.exists() and path.stat().st_size > 500_000:
            path.replace(path.with_suffix(".log.1"))
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{__version__}] {msg}\n")
    except OSError:
        pass


# ------------------------------------------------------------------ status (any user)
def is_installed() -> bool:
    return service_exe().exists()


def status() -> dict:
    """For the settings screen of the user's SessionDesk."""
    info = sysagent.agent_hello(sysagent.current_session_id())
    return {
        "installed": is_installed(),
        "agentRunning": bool(info),
        "agentVersion": (info or {}).get("version", ""),
    }


# ------------------------------------------------------------------ sessions
class WTS_SESSION_INFOW(ctypes.Structure):
    _fields_ = [("SessionId", wintypes.DWORD), ("pWinStationName", wintypes.LPWSTR), ("State", ctypes.c_int)]


wtsapi32.WTSEnumerateSessionsW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                                           ctypes.POINTER(ctypes.POINTER(WTS_SESSION_INFOW)), ctypes.POINTER(wintypes.DWORD)]
wtsapi32.WTSQuerySessionInformationW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_int,
                                                 ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(wintypes.DWORD)]
wtsapi32.WTSFreeMemory.argtypes = [ctypes.c_void_p]


def user_sessions() -> dict[int, str]:
    """Sessions with a logged-on user: {session id: user name}."""
    out: dict[int, str] = {}
    info = ctypes.POINTER(WTS_SESSION_INFOW)()
    count = wintypes.DWORD()
    if not wtsapi32.WTSEnumerateSessionsW(None, 0, 1, ctypes.byref(info), ctypes.byref(count)):
        return out
    try:
        for i in range(count.value):
            s = info[i]
            if s.SessionId == 0:
                continue
            name = wintypes.LPWSTR()
            size = wintypes.DWORD()
            if wtsapi32.WTSQuerySessionInformationW(None, s.SessionId, 5, ctypes.byref(name), ctypes.byref(size)):  # WTSUserName
                try:
                    if name.value:
                        out[int(s.SessionId)] = name.value
                finally:
                    wtsapi32.WTSFreeMemory(name)
    finally:
        wtsapi32.WTSFreeMemory(info)
    return out


# ------------------------------------------------------------------ start an agent in a session
class STARTUPINFOW(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
                ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", LUID), ("Attributes", wintypes.DWORD)]


class TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Privileges", LUID_AND_ATTRIBUTES * 1)]


kernel32.GetCurrentProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
advapi32.DuplicateTokenEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                      ctypes.POINTER(wintypes.HANDLE)]
advapi32.SetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
advapi32.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.POINTER(LUID)]
advapi32.AdjustTokenPrivileges.argtypes = [wintypes.HANDLE, wintypes.BOOL, ctypes.POINTER(TOKEN_PRIVILEGES),
                                           wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
advapi32.CreateProcessAsUserW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p,
                                          ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p,
                                          wintypes.LPCWSTR, ctypes.POINTER(STARTUPINFOW),
                                          ctypes.POINTER(PROCESS_INFORMATION)]


def _enable_privileges(*names: str) -> None:
    TOKEN_ADJUST_PRIVILEGES, TOKEN_QUERY, SE_PRIVILEGE_ENABLED = 0x20, 0x8, 0x2
    tok = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, ctypes.byref(tok)):
        return
    try:
        for n in names:
            tp = TOKEN_PRIVILEGES(1)
            if advapi32.LookupPrivilegeValueW(None, n, ctypes.byref(tp.Privileges[0].Luid)):
                tp.Privileges[0].Attributes = SE_PRIVILEGE_ENABLED
                advapi32.AdjustTokenPrivileges(tok, False, ctypes.byref(tp), 0, None, None)
    finally:
        kernel32.CloseHandle(tok)


def _env_block() -> ctypes.Array:
    # The agent is a separate program: without this PyInstaller would make it reuse
    # this process' unpacked files (see paths.independent_env).
    from sessiondesk.paths import independent_env

    env = independent_env()
    text = "".join(f"{k}={v}\0" for k, v in sorted(env.items(), key=lambda kv: kv[0].upper()) if "=" not in k) + "\0"
    return ctypes.create_unicode_buffer(text, len(text))


def spawn_agent(session_id: int) -> Optional[int]:
    """Starts `SessionDesk.exe --agent` as SYSTEM inside a user's session.
    The SYSTEM token (not the user's) lets the agent see the lock screen and UAC."""
    TOKEN_ALL_ACCESS = 0xF01FF
    MAXIMUM_ALLOWED = 0x02000000
    TokenSessionId = 12
    CREATE_UNICODE_ENVIRONMENT = 0x400
    tok = wintypes.HANDLE()
    dup = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_ALL_ACCESS, ctypes.byref(tok)):
        log(f"OpenProcessToken falhou: {ctypes.get_last_error()}")
        return None
    try:
        if not advapi32.DuplicateTokenEx(tok, MAXIMUM_ALLOWED, None, 2, 1, ctypes.byref(dup)):  # impersonation, primary
            log(f"DuplicateTokenEx falhou: {ctypes.get_last_error()}")
            return None
        sid = wintypes.DWORD(session_id)
        if not advapi32.SetTokenInformation(dup, TokenSessionId, ctypes.byref(sid), ctypes.sizeof(sid)):
            log(f"SetTokenInformation(sessão {session_id}) falhou: {ctypes.get_last_error()}")
            return None
        exe = str(Path(sys.executable).resolve())
        cmd = ctypes.create_unicode_buffer(f'"{exe}" --agent')
        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(si)
        si.lpDesktop = "winsta0\\default"
        pi = PROCESS_INFORMATION()
        env = _env_block()
        if not advapi32.CreateProcessAsUserW(dup, exe, cmd, None, None, False, NO_WINDOW | CREATE_UNICODE_ENVIRONMENT,
                                             env, str(Path(exe).parent), ctypes.byref(si), ctypes.byref(pi)):
            log(f"CreateProcessAsUser(sessão {session_id}) falhou: {ctypes.get_last_error()}")
            return None
        kernel32.CloseHandle(pi.hThread)
        kernel32.CloseHandle(pi.hProcess)
        log(f"agente iniciado na sessão {session_id} (pid {pi.dwProcessId})")
        return int(pi.dwProcessId)
    finally:
        if dup:
            kernel32.CloseHandle(dup)
        kernel32.CloseHandle(tok)


# ------------------------------------------------------------------ the service loop
def run_service(args: list[str]) -> int:
    from sessiondesk.updater import cleanup_after_update

    if not sys.executable.lower().startswith(str(program_dir()).lower()) and getattr(sys, "frozen", False):
        log("recusado: o serviço só roda a partir de Program Files")
        return 1
    # Only one service at a time (the task can start again at each logon).
    mutex = kernel32.CreateMutexW(None, False, "Global\\SessionDeskService")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return 0
    cleanup_after_update(args)
    _enable_privileges("SeTcbPrivilege", "SeAssignPrimaryTokenPrivilege", "SeIncreaseQuotaPrivilege")
    log("serviço iniciado")
    started: dict[int, float] = {}
    threading.Thread(target=_update_loop, name="ServiceUpdate", daemon=True).start()
    while True:
        try:
            sessions = user_sessions()
            for sid in sessions:
                info = sysagent.agent_hello(sid)
                if info and info.get("version") != __version__:
                    log(f"sessão {sid}: agente {info.get('version')} -> {__version__}")
                    sysagent.agent_quit(sid)
                    time.sleep(1.0)
                    info = None
                if info is None and time.time() - started.get(sid, 0) > 20:
                    # (20 s: a starting agent needs a few seconds to unpack and open its pipe)
                    started[sid] = time.time()
                    spawn_agent(sid)
            for sid in list(started):
                if sid not in sessions:
                    started.pop(sid, None)  # logged off: its agent ended with the session
        except Exception as e:
            log(f"erro no ciclo: {e!r}")
        time.sleep(3.0)
    return 0  # pragma: no cover  (mutex kept until the process ends)


def _update_loop() -> None:
    """Every 6 h: same signed update as the app, installed in Program Files."""
    from sessiondesk.updater import Updater, is_newer

    time.sleep(120)
    while True:
        try:
            upd = Updater(lambda: "", lambda: False, lambda: None)
            info = upd.check()
            if info and is_newer(str(info.get("version", ""))):
                log(f"atualizando para {info['version']}")
                new_exe = upd._download(info)  # signature + sha256 checked
                current = Path(sys.executable)
                old = current.with_name("SessionDesk.old.exe")
                old.unlink(missing_ok=True)
                os.replace(current, old)
                try:
                    os.replace(new_exe, current)
                except OSError:
                    os.replace(old, current)
                    raise
                from sessiondesk.paths import independent_env

                subprocess.Popen([str(current), "--service", "--after-update", str(os.getpid())],
                                 close_fds=True, env=independent_env(), creationflags=NO_WINDOW)
                log("nova versão iniciada; encerrando a antiga")
                os._exit(0)
        except Exception as e:
            log(f"atualização falhou: {e!r}")
        time.sleep(6 * 3600)


# ------------------------------------------------------------------ install / uninstall (as admin)
def _task_xml(exe: Path) -> str:
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>SessionDesk: acesso de administrador (tela de bloqueio, UAC, janelas de admin).</Description></RegistrationInfo>
  <Triggers>
    <BootTrigger><Enabled>true</Enabled></BootTrigger>
    <LogonTrigger><Enabled>true</Enabled></LogonTrigger>
  </Triggers>
  <Principals><Principal id="Author"><UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>4</Priority>
    <RestartOnFailure><Interval>PT1M</Interval><Count>999</Count></RestartOnFailure>
  </Settings>
  <Actions Context="Author"><Exec><Command>"{exe}"</Command><Arguments>--service</Arguments></Exec></Actions>
</Task>
"""


def _kill_program_files_copies() -> None:
    folder = str(program_dir())
    script = (
        "Get-Process -Name SessionDesk* -ErrorAction SilentlyContinue | "
        f"Where-Object {{ $_.Path -and $_.Path.StartsWith('{folder}', 'OrdinalIgnoreCase') }} | "
        "Stop-Process -Force -ErrorAction SilentlyContinue"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", script], creationflags=NO_WINDOW, timeout=60)


def install() -> str:
    """`SessionDesk.exe --install-service` (must run as administrator)."""
    if not getattr(sys, "frozen", False):
        return "Só o SessionDesk.exe pode instalar o serviço."
    src = Path(sys.executable).resolve()
    dst = service_exe()
    subprocess.run(["schtasks", "/End", "/TN", TASK_NAME], capture_output=True, creationflags=NO_WINDOW)
    _kill_program_files_copies()
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src != dst.resolve():
        for _ in range(20):
            try:
                shutil.copy2(src, dst)
                break
            except PermissionError:
                time.sleep(0.5)
        else:
            return f"Não foi possível copiar para {dst}."
    xml = data_dir() / "task.xml"
    xml.write_text(_task_xml(dst), encoding="utf-16")
    r = subprocess.run(["schtasks", "/Create", "/F", "/TN", TASK_NAME, "/XML", str(xml)],
                       capture_output=True, text=True, creationflags=NO_WINDOW)
    xml.unlink(missing_ok=True)
    if r.returncode != 0:
        return f"Não foi possível criar a tarefa: {(r.stderr or r.stdout).strip()}"
    subprocess.run(["schtasks", "/Run", "/TN", TASK_NAME], capture_output=True, creationflags=NO_WINDOW)
    log("instalado")
    return ""


def uninstall() -> str:
    """`SessionDesk.exe --uninstall-service` (must run as administrator)."""
    subprocess.run(["schtasks", "/End", "/TN", TASK_NAME], capture_output=True, creationflags=NO_WINDOW)
    subprocess.run(["schtasks", "/Delete", "/F", "/TN", TASK_NAME], capture_output=True, creationflags=NO_WINDOW)
    _kill_program_files_copies()
    for _ in range(20):
        try:
            shutil.rmtree(program_dir(), ignore_errors=False)
            break
        except FileNotFoundError:
            break
        except OSError:
            time.sleep(0.5)
    log("removido")
    return ""


def run_elevated(arg: str) -> bool:
    """Asks Windows for administrator rights (UAC) to run `SessionDesk.exe <arg>`."""
    if not getattr(sys, "frozen", False):
        return False
    res = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, arg, None, 0)
    return int(res) > 32
