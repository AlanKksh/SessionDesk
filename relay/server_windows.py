"""SessionDesk-Servidor.exe: the SessionDesk server for a Windows PC (the notebook).

Double-click opens a small menu:
  1. Instalar / atualizar  -> copies itself to C:\\Program Files\\SessionDesk-Servidor,
                              starts with Windows (even with nobody logged in),
                              restarts if it stops, opens port 21116 ONLY for the
                              Tailscale network, and keeps the PC from sleeping on AC.
  2. Criar / redefinir conta mestre
  3. Mostrar endereço e impressão digital (to type in SessionDesk)
  4. Ver o registro (log)
  5. Desinstalar

Data (accounts, certificate, updates) lives in C:\\ProgramData\\SessionDesk-Servidor,
readable only by Administrators and SYSTEM.
"""
import ctypes
import logging
import logging.handlers
import os
import shutil
import subprocess
import sys
import time

import relay_server

APP = "SessionDesk-Servidor"
TASK = "SessionDesk Servidor"
PORT = 21116
DATA = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), APP)
INSTALL_DIR = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), APP)
INSTALLED_EXE = os.path.join(INSTALL_DIR, f"{APP}.exe")
TAILSCALE_NET = "100.64.0.0/10"
TAILSCALE_NET6 = "fd7a:115c:a1e0::/48"
CREATE_NO_WINDOW = 0x08000000


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


def relaunch_as_admin(arg: str) -> None:
    """Asks Windows for administrator permission (UAC) and reruns with `arg`."""
    exe = sys.executable
    params = arg if getattr(sys, "frozen", False) else f'"{os.path.abspath(__file__)}" {arg}'.strip()
    r = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
    if r <= 32:
        print("Permissão de administrador negada. Nada foi alterado.")


def ps(script: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        text=True,
        creationflags=CREATE_NO_WINDOW,
    )


def secure_data_dir() -> None:
    os.makedirs(DATA, exist_ok=True)
    os.makedirs(os.path.join(DATA, "updates"), exist_ok=True)
    # Only SYSTEM and Administrators: other Windows users of the notebook cannot read accounts/keys.
    subprocess.run(
        ["icacls", DATA, "/inheritance:r", "/grant:r", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F"],
        capture_output=True,
        creationflags=CREATE_NO_WINDOW,
    )


def tailscale_ip() -> str:
    for exe in (
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Tailscale", "tailscale.exe"),
        "tailscale",
    ):
        try:
            r = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=8, creationflags=CREATE_NO_WINDOW)
            ip = r.stdout.strip().splitlines()[0] if r.stdout.strip() else ""
            if ip.startswith("100."):
                return ip
        except (OSError, subprocess.TimeoutExpired, IndexError):
            continue
    return ""


def stop_server() -> None:
    """Stops the scheduled task AND every process of the installed exe (a one-file exe runs as 2 processes)."""
    ps(
        f"""
Stop-ScheduledTask -TaskName '{TASK}' -ErrorAction SilentlyContinue
Get-Process -Name '{APP}' -ErrorAction SilentlyContinue | Where-Object {{ $_.Path -eq '{INSTALLED_EXE}' }} | Stop-Process -Force
"""
    )
    time.sleep(2)


def restart_server() -> None:
    stop_server()
    ps(f"Start-ScheduledTask -TaskName '{TASK}' -ErrorAction SilentlyContinue")


# ---------------------------------------------------------------- actions
def install() -> None:
    if not is_admin():
        relaunch_as_admin("--install")
        return
    print("Instalando o servidor do SessionDesk...")
    secure_data_dir()
    stop_server()
    os.makedirs(INSTALL_DIR, exist_ok=True)
    if getattr(sys, "frozen", False) and os.path.normcase(sys.executable) != os.path.normcase(INSTALLED_EXE):
        for _ in range(10):
            try:
                shutil.copy2(sys.executable, INSTALLED_EXE)
                break
            except PermissionError:
                time.sleep(1)
        else:
            print("Não foi possível substituir o servidor em uso. Tente de novo em alguns segundos.")
            return
    exe = INSTALLED_EXE if getattr(sys, "frozen", False) else sys.executable
    args = "--run" if getattr(sys, "frozen", False) else f'"{os.path.abspath(__file__)}" --run'
    r = ps(
        f"""
$a = New-ScheduledTaskAction -Execute '{exe}' -Argument '{args}' -WorkingDirectory '{DATA}'
$t = @((New-ScheduledTaskTrigger -AtStartup),
       (New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)))
$p = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
     -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName '{TASK}' -Action $a -Trigger $t -Principal $p -Settings $s -Force | Out-Null
Remove-NetFirewallRule -DisplayName '{APP}' -ErrorAction SilentlyContinue
New-NetFirewallRule -DisplayName '{APP}' -Direction Inbound -Protocol TCP -LocalPort {PORT} `
     -RemoteAddress '{TAILSCALE_NET}','{TAILSCALE_NET6}' -Action Allow -Profile Any | Out-Null
Start-ScheduledTask -TaskName '{TASK}'
"""
    )
    if r.returncode != 0:
        print("Erro ao registrar a tarefa:\n" + r.stderr)
        return
    # The notebook must not sleep while plugged in, or nobody can connect.
    subprocess.run(["powercfg", "/change", "standby-timeout-ac", "0"], capture_output=True, creationflags=CREATE_NO_WINDOW)
    subprocess.run(["powercfg", "/change", "hibernate-timeout-ac", "0"], capture_output=True, creationflags=CREATE_NO_WINDOW)
    print("\nPronto! O servidor está rodando e vai ligar sozinho junto com o Windows.")
    print("- Porta 21116 aberta somente para a rede do Tailscale.")
    print("- Suspensão desativada quando o notebook está na tomada.")
    show_address()
    if not relay_server.Accounts(DATA).users:
        print("\nAgora crie a sua conta mestre:")
        add_admin_interactive()


def uninstall() -> None:
    if not is_admin():
        relaunch_as_admin("--uninstall")
        return
    stop_server()
    ps(
        f"""
Unregister-ScheduledTask -TaskName '{TASK}' -Confirm:$false -ErrorAction SilentlyContinue
Remove-NetFirewallRule -DisplayName '{APP}' -ErrorAction SilentlyContinue
"""
    )
    time.sleep(2)
    shutil.rmtree(INSTALL_DIR, ignore_errors=True)
    print("Servidor removido. As contas continuam guardadas em", DATA)
    print("(apague essa pasta manualmente se quiser zerar tudo).")


def add_admin_interactive() -> None:
    if not is_admin():
        relaunch_as_admin("--add-admin-menu")
        return
    secure_data_dir()
    user = input("Usuário da conta mestre (ex.: admin): ").strip()
    if not user:
        return

    class A:
        pass

    a = A()
    a.data_dir, a.add_admin = DATA, user
    relay_server.add_admin(a)
    # The running server keeps accounts in memory: restart it to load the change.
    restart_server()


def show_address() -> None:
    os.makedirs(DATA, exist_ok=True)
    try:
        fp = relay_server.ensure_certificate(DATA)[2]
    except OSError:
        fp = "(rode como administrador para ver)"
    ip = tailscale_ip()
    print("\n================ DADOS PARA O SESSIONDESK ================")
    if ip:
        print(f"  Servidor:              {ip}:{PORT}")
    else:
        print("  Servidor:              (Tailscale não encontrado: instale e entre na sua conta)")
    print(f"  Impressão digital:     {fp}")
    print("==========================================================")
    print("Na tela de login do SessionDesk, use o endereço acima em 'Servidor'.")


def show_log() -> None:
    path = os.path.join(DATA, "servidor.log")
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            print("".join(f.readlines()[-40:]))
    except OSError:
        print("Ainda não há registro (ou rode como administrador para ler).")


def run_server() -> None:
    secure_data_dir()
    handler = logging.handlers.RotatingFileHandler(
        os.path.join(DATA, "servidor.log"), maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", handlers=[handler, logging.StreamHandler()])
    sys.argv = [sys.argv[0], "--data-dir", DATA, "--updates-dir", os.path.join(DATA, "updates"), "--port", str(PORT)]
    relay_server.main()


def menu() -> None:
    while True:
        print(
            f"""
=========== SessionDesk Servidor ===========
 1. Instalar / atualizar (liga junto com o Windows)
 2. Criar / redefinir conta mestre
 3. Mostrar endereço e impressão digital
 4. Ver o registro (log)
 5. Desinstalar
 0. Sair
============================================"""
        )
        choice = input("Escolha: ").strip()
        if choice == "1":
            install()
        elif choice == "2":
            add_admin_interactive()
        elif choice == "3":
            show_address()
        elif choice == "4":
            show_log()
        elif choice == "5":
            uninstall()
        elif choice == "0":
            return


def main() -> None:
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        if arg == "--run":
            run_server()
            return
        if arg == "--install":
            install()
        elif arg == "--uninstall":
            uninstall()
        elif arg == "--add-admin-menu":
            add_admin_interactive()
        elif arg:
            relay_server.main()  # advanced: same options as relay_server.py
            return
        else:
            if not is_admin():
                relaunch_as_admin("")  # the menu installs things: open it as administrator
                return
            menu()
            return
        input("\nAperte Enter para fechar.")
    except Exception as e:  # keep the elevated window open so the error can be read
        print("Erro:", e)
        input("\nAperte Enter para fechar.")


if __name__ == "__main__":
    main()
