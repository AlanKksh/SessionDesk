"""SessionDesk entry point.

  SessionDesk.exe               open the window (installs itself on first run)
  SessionDesk.exe --background  start hidden in the tray (used by "start with Windows")
  SessionDesk.exe --uninstall   remove icons/autostart/program for this Windows user
  python run.py --browser       dev: use the web browser instead of the app window
"""
import os
import sys
import threading
import time
import webbrowser

root = os.path.dirname(os.path.abspath(__file__))
src = os.path.join(root, "src")
if src not in sys.path:
    sys.path.insert(0, src)


def _set_dpi_aware() -> None:
    # Without this, on 125%/150% scaling the captured image and the mouse
    # coordinates disagree and clicks land in the wrong place.
    try:
        import ctypes

        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
        except (AttributeError, OSError):
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


def _call_running(port: int, token: str, path: str, method: str = "GET") -> bool:
    import json
    import urllib.request

    if not port:
        return False
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}",
            method=method,
            data=b"" if method == "POST" else None,
            headers={"Cookie": f"sd_token_{port}={token}"},
        )
        with urllib.request.urlopen(req, timeout=1.5) as r:
            return json.loads(r.read()).get("status") == "ok"
    except Exception:
        return False


def _self_install_if_needed(args: list[str]) -> bool:
    """Returns True when this process should exit (the installed copy was launched)."""
    from sessiondesk import installer

    if installer.running_from_install_dir():
        return False
    try:
        exe = installer.install()
    except PermissionError:
        installer.message_box(
            "O SessionDesk já está aberto neste usuário.\n"
            "Para atualizar, clique com o botão direito no ícone perto do relógio > Sair, "
            "e abra este instalador de novo."
        )
        return True
    except OSError as e:
        installer.message_box(f"Não foi possível instalar: {e}", error=True)
        return True
    # Installed like AnyDesk: start with Windows by default so this user stays reachable.
    from sessiondesk.config_store import load_config, save_config

    cfg = load_config()
    cfg.autostart = True
    save_config(cfg)
    import subprocess

    from sessiondesk.paths import independent_env

    subprocess.Popen([str(exe), *args], close_fds=True, env=independent_env())
    return True


def main() -> int:
    args = sys.argv[1:]
    _set_dpi_aware()

    # Administrator access (SYSTEM service + one agent per session): see sysservice.py.
    if "--agent" in args:
        from sessiondesk.sysagent import run_agent

        return run_agent()
    if "--service" in args:
        from sessiondesk.sysservice import run_service

        return run_service(args)
    if "--install-service" in args or "--uninstall-service" in args:
        from sessiondesk import installer, sysservice

        installing = "--install-service" in args
        err = sysservice.install() if installing else sysservice.uninstall()
        if err:
            installer.message_box(err, error=True)
        elif installing:
            installer.message_box(
                "Acesso de administrador instalado neste PC.\n"
                "Cada usuário do Windows liga ou desliga em Configurações do SessionDesk."
            )
        else:
            installer.message_box("Acesso de administrador removido deste PC.")
        return 0

    if "--uninstall" in args:
        from sessiondesk import installer

        installer.uninstall()
        installer.message_box(
            "SessionDesk removido deste usuário.\n(ID e PCs salvos foram mantidos, caso reinstale.)"
        )
        return 0

    if _self_install_if_needed(args):
        return 0

    from sessiondesk.updater import cleanup_after_update

    cleanup_after_update(args)  # after an update: wait for the old copy to exit, delete it

    background = "--background" in args
    use_browser = "--browser" in args

    import uvicorn

    from sessiondesk import api_server
    from sessiondesk.config_store import load_config, save_config
    from sessiondesk.netutil import find_free_port, port_is_free

    cfg = load_config()

    def url(p: int) -> str:
        return f"http://127.0.0.1:{p}/?t={cfg.ui_token}"

    # One instance per Windows user: if mine is already running, just show it.
    if _call_running(cfg.ui_port, cfg.ui_token, "/api/ping"):
        if not background:
            if use_browser:
                webbrowser.open(url(cfg.ui_port))
            else:
                _call_running(cfg.ui_port, cfg.ui_token, "/api/show", "POST")
        return 0

    # Local panel port, own per Windows user (127.0.0.1 is shared by all users).
    env_port = os.environ.get("SESSIONDESK_UI_PORT")
    if env_port:
        cfg.ui_port = int(env_port)
    elif not cfg.ui_port or not port_is_free(cfg.ui_port, "127.0.0.1"):
        cfg.ui_port = find_free_port(8765, "127.0.0.1", avoid=(cfg.listen_port,))
    save_config(cfg)
    api_server._cfg = cfg
    port = cfg.ui_port

    # A --windowed .exe has no console (sys.stderr is None): uvicorn's default
    # log setup would crash, so disable it there.
    log_config = None if sys.stderr is None else uvicorn.config.LOGGING_CONFIG
    server = uvicorn.Server(
        uvicorn.Config(
            api_server.create_app(),
            host="127.0.0.1",
            port=port,
            log_level="warning",
            log_config=log_config,
        )
    )
    server_thread = threading.Thread(target=server.run, name="uvicorn", daemon=True)
    server_thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)

    if sys.stdout:
        print(f"SessionDesk painel: {url(port)}")
        print(f"ID {cfg.connection_id()}  porta de conexão {cfg.listen_port}")

    def stop_server() -> None:
        server.should_exit = True

    if not use_browser:
        try:
            from sessiondesk.desktop import DesktopApp

            app = DesktopApp(url(port), start_hidden=background, on_quit=stop_server)
            api_server.on_show_window = app.show
            api_server.on_toggle_fullscreen = app.toggle_fullscreen
            api_server.on_notify = app.notify
            api_server.on_exit_app = app.quit
            app.run()  # blocks until "Sair"
            server_thread.join(timeout=5)
            # Background network reads can block the normal interpreter exit;
            # everything is already shut down, so leave immediately.
            os._exit(0)
        except ImportError:
            use_browser = True  # pywebview missing: fall back to the browser

    api_server.on_exit_app = stop_server
    if os.environ.get("SESSIONDESK_OPEN_BROWSER", "1") == "1" and not background:
        webbrowser.open(url(port))
    try:
        server_thread.join()
    except KeyboardInterrupt:
        stop_server()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
