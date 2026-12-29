import collections
import ctypes
import json
import socket
import struct
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from sessiondesk.capture import TILE, ScreenCapturer, changed_tiles
from sessiondesk.audio import LoopbackAudio
from sessiondesk.clipboard import ClipboardSync
from sessiondesk.input_inject import apply_input_payload
from sessiondesk.netutil import bind_exclusive, enable_keepalive
from sessiondesk.protocol import MsgType, pack_message
from sessiondesk.secure_channel import HostAuth, SecureChannel, VersionTooOld


@dataclass
class ConnectedClient:
    client_name: str
    client_id: str
    address: str
    connected_at: float
    visitor_key: str = ""
    verified: bool = False
    control: bool = True


@dataclass
class _Peer:
    chan: SecureChannel
    client_name: str
    client_id: str
    remote_addr: str
    connected_at: float
    stop: threading.Event = field(default_factory=threading.Event)
    wake: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)
    dirty: set = field(default_factory=set)
    need_screen_info: bool = True
    visitor_key: str = ""
    verified: bool = False
    control: bool = True
    audio: bool = False  # this viewer wants to hear this PC

    def mark(self, tiles: list[int], screen_changed: bool = False) -> None:
        # Latest content per tile wins: a slow link never builds a backlog,
        # so the delay does not grow over hours of use.
        with self.lock:
            self.dirty.update(tiles)
            if screen_changed:
                self.need_screen_info = True
        self.wake.set()


class LoginGuard:
    """Makes password guessing impractical.

    * 5 wrong passwords from the same origin -> blocked 60 s, then 2, 4, 8 ... up to 60 min.
    * Many failures from everywhere (distributed attack) -> every attempt gets slower.
    """

    def __init__(self, max_fails: int = 5):
        self._max = max_fails
        self._lock = threading.Lock()
        self._state: dict[str, list[float]] = {}  # origin -> [fails, locked_until, last_lock_s]
        self._recent: collections.deque = collections.deque(maxlen=500)

    def retry_after(self, origin: str) -> int:
        with self._lock:
            st = self._state.get(origin)
            if st and st[1] > time.time():
                return int(st[1] - time.time()) + 1
        return 0

    def global_delay(self) -> float:
        now = time.time()
        with self._lock:
            n = sum(1 for t in self._recent if now - t < 600)
        return 0.0 if n < 20 else min(10.0, n / 10)

    def failed(self, origin: str) -> None:
        now = time.time()
        with self._lock:
            self._recent.append(now)
            st = self._state.setdefault(origin, [0, 0.0, 0.0])
            st[0] += 1
            if st[0] >= self._max:
                st[2] = min(3600.0, st[2] * 2 if st[2] else 60.0)
                st[1] = now + st[2]
                st[0] = 0
            if len(self._state) > 5000:  # bound memory
                self._state = {k: v for k, v in self._state.items() if v[1] > now}

    def succeeded(self, origin: str) -> None:
        with self._lock:
            self._state.pop(origin, None)


_ES_CONTINUOUS, _ES_SYSTEM_REQUIRED, _ES_DISPLAY_REQUIRED = 0x80000000, 0x00000001, 0x00000002


def windows_session_connected() -> bool:
    """False when this Windows session is disconnected (nobody's screen shows it), when
    Windows usually gives a black picture and ignores mouse/keyboard."""
    try:
        import ctypes
        from ctypes import wintypes

        wts = ctypes.windll.wtsapi32
        buf = ctypes.c_void_p()
        size = wintypes.DWORD()
        WTS_CURRENT_SESSION = 0xFFFFFFFF
        WTSConnectState = 8
        if not wts.WTSQuerySessionInformationW(None, WTS_CURRENT_SESSION, WTSConnectState, ctypes.byref(buf), ctypes.byref(size)):
            return True
        try:
            state = ctypes.cast(buf, ctypes.POINTER(ctypes.c_int)).contents.value
        finally:
            wts.WTSFreeMemory(buf)
        return state not in (4,)  # 4 = WTSDisconnected
    except (OSError, AttributeError, ValueError):
        return True


SESSION_NOTICES = {
    "disconnected": "A sessão do Windows deste usuário está desconectada: a imagem pode ficar preta e o "
    "mouse/teclado podem não responder até alguém entrar nela de novo.",
    "unavailable": "A tela deste PC está indisponível agora (tela de bloqueio, aviso do Windows ou troca de "
    "resolução). Tentando de novo...",
}


def _keep_awake(on: bool) -> None:
    """While someone is connected the notebook must not sleep or turn the screen off."""
    try:
        flags = _ES_CONTINUOUS | ((_ES_SYSTEM_REQUIRED | _ES_DISPLAY_REQUIRED) if on else 0)
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


class HostServer:
    """Accepts viewers (own port + relay) and streams this Windows user's whole desktop."""

    def __init__(
        self,
        port: int,
        password: str,
        auth_salt: bytes,
        on_client_count: Optional[Callable[[int], None]] = None,
        on_clients_changed: Optional[Callable[[list[ConnectedClient]], None]] = None,
        on_visitor_left: Optional[Callable[[ConnectedClient], None]] = None,
        on_visitor_joined: Optional[Callable[[ConnectedClient], None]] = None,
        policy: Optional[Callable[[str, str, str, dict], dict]] = None,
        target_fps: float = 40.0,
        listen: bool = True,
    ):
        # listen=False: no direct IP:port access at all, only through the server
        # (where only accounts created by the admin get in).
        self._listen = listen
        self._port = port
        self._auth = HostAuth(password, auth_salt)
        self._on_client_count = on_client_count
        self._on_clients_changed = on_clients_changed
        self._on_visitor_left = on_visitor_left
        self._on_visitor_joined = on_visitor_joined
        # policy(visitor_id, name, token) -> {"allowed","control","verified","key"}
        self._policy = policy
        self._target_fps = target_fps
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._listener: Optional[socket.socket] = None
        self._peers: list[_Peer] = []
        self._peers_lock = threading.Lock()
        self._capturer = ScreenCapturer()
        # Administrator access: when the owner allows it and the SessionDesk service is
        # installed, the SYSTEM agent of this session captures and injects (admin
        # windows, UAC, lock screen). Otherwise this process does it, as before.
        self.use_agent = False
        self._agent = None
        self._agent_retry = 0.0
        self.agent_active = False
        w0, h0 = self._capturer.primary_size()
        self._native = (w0, h0, self._capturer.left, self._capturer.top)
        # Which monitor of this PC is streamed: 0 = all, 1..N = a single one (AnyDesk-style).
        self._mon_index = 0
        # Set by every mouse/keyboard event: capture right away instead of waiting
        # for the next scheduled frame, so the result of an action shows sooner.
        self._kick = threading.Event()
        self._guard = LoginGuard()
        # Shared Ctrl+C / Ctrl+V with visitors that may control this PC.
        self._clip: Optional[ClipboardSync] = None
        self._clip_lock = threading.Lock()
        # Sound of this PC, captured only while some viewer has it switched on.
        self._audio = LoopbackAudio(self._audio_send, self._audio_status)
        # owner's profile, shown to visitors (name, session name, role)
        self.profile_info: dict = {}
        self.session_issue = ""  # "" | "disconnected" | "unavailable"
        self.on_peer_version: Optional[Callable[[str], None]] = None
        # current picture, as JPEG tiles
        self._tiles_lock = threading.Lock()
        self._tiles: list[bytes] = []
        self._frame_w = 0
        self._frame_h = 0
        self.error: str = ""

    @property
    def port(self) -> int:
        return self._port

    def update_password(self, password: str, auth_salt: bytes) -> None:
        self._auth = HostAuth(password, auth_salt)

    @staticmethod
    def _as_client(p: _Peer) -> ConnectedClient:
        return ConnectedClient(
            p.client_name, p.client_id, p.remote_addr, p.connected_at, p.visitor_key, p.verified, p.control
        )

    def list_clients(self) -> list[ConnectedClient]:
        with self._peers_lock:
            return [self._as_client(p) for p in self._peers]

    def set_permissions(self, visitor_key: str, control: bool, blocked: bool) -> None:
        """Owner changed a visitor's permissions: apply at once to live sessions."""
        with self._peers_lock:
            peers = [p for p in self._peers if p.visitor_key == visitor_key]
        for p in peers:
            p.control = control
            try:
                if blocked:
                    p.chan.send(MsgType.DENIED, json.dumps({"message": "Acesso bloqueado pelo dono deste PC."}).encode())
                    self._drop(p)
                else:
                    p.chan.send(MsgType.PERMS, json.dumps(self._perms(control)).encode())
            except OSError:
                pass
        if control and not blocked:
            self._clip_start()
        else:
            self._clip_stop_if_idle()
        self._publish_clients()

    def _perms(self, control: bool) -> dict:
        return {"control": control, "notice": SESSION_NOTICES.get(self.session_issue, "")}

    def _set_session_issue(self, issue: str) -> None:
        if issue == self.session_issue:
            return
        self.session_issue = issue
        with self._peers_lock:
            peers = list(self._peers)
        for p in peers:
            try:
                p.chan.send(MsgType.PERMS, json.dumps(self._perms(p.control)).encode())
            except OSError:
                pass

    def disconnect(self, visitor_key: str) -> None:
        with self._peers_lock:
            peers = [p for p in self._peers if p.visitor_key == visitor_key]
        for p in peers:
            try:
                p.chan.send(MsgType.DENIED, json.dumps({"message": "Desconectado pelo dono deste PC."}).encode())
            except OSError:
                pass
            self._drop(p)

    @staticmethod
    def _drop(p: _Peer) -> None:
        p.stop.set()
        p.wake.set()
        try:
            p.chan.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def start(self) -> None:
        """Binds the port synchronously so a port conflict is reported immediately."""
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        # Capture runs even without the local port: relay connections still work.
        threading.Thread(target=self._capture_loop, name="Capture", daemon=True).start()
        self.error = ""
        if not self._listen:
            return
        try:
            self._listener = bind_exclusive(self._port)
        except OSError as e:
            self.error = f"Porta {self._port} já está em uso por outro programa/usuário ({e.strerror or e})."
            self._listener = None
            return
        self.error = ""
        self._thread = threading.Thread(target=self._run, name="HostServer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._listener:
            try:
                self._listener.close()
            except OSError:
                pass
        with self._peers_lock:
            for peer in self._peers:
                peer.stop.set()
                peer.wake.set()
                try:
                    peer.chan.sock.close()
                except OSError:
                    pass
            self._peers.clear()
        if self._thread:
            self._thread.join(timeout=3.0)
        self._publish_clients()

    def _publish_clients(self) -> None:
        clients = self.list_clients()
        if self._on_client_count:
            self._on_client_count(len(clients))
        if self._on_clients_changed:
            self._on_clients_changed(clients)

    def _tune_socket(self, sock: socket.socket) -> None:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1024 * 1024)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 64 * 1024)
        except OSError:
            pass
        enable_keepalive(sock)

    def _run(self) -> None:
        listener = self._listener
        assert listener is not None
        listener.settimeout(1.0)
        while not self._stop.is_set():
            try:
                conn, addr = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self._tune_socket(conn)
            label = f"{addr[0]}:{addr[1]}" if addr else "desconhecido"
            origin = addr[0] if addr else "?"
            threading.Thread(target=self._accept_client, args=(conn, label, origin), daemon=True).start()

    def handle_incoming(self, conn: socket.socket, label: str, origin: str = "relay", account: Optional[dict] = None) -> None:
        """A viewer arriving through the server, which tells us its ACCOUNT."""
        if self._stop.is_set():
            conn.close()
            return
        try:
            self._tune_socket(conn)
        except OSError:
            pass
        threading.Thread(target=self._accept_client, args=(conn, label, origin, account), daemon=True).start()

    # ------------------------------------------------------------ clipboard
    def _clip_start(self) -> None:
        with self._clip_lock:
            if self._clip is None:
                try:
                    self._clip = ClipboardSync(self._clip_send).start()
                except Exception:
                    self._clip = None

    def _clip_stop_if_idle(self) -> None:
        with self._peers_lock:
            busy = any(p.control for p in self._peers)
        with self._clip_lock:
            if not busy and self._clip is not None:
                self._clip.stop()
                self._clip = None

    def _clip_send(self, text: str) -> None:
        """Something was copied on this PC: give it to the visitors in control."""
        payload = json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")
        with self._peers_lock:
            peers = [p for p in self._peers if p.control]
        for p in peers:
            try:
                p.chan.send(MsgType.CLIPBOARD, payload)
            except OSError:
                pass

    # ------------------------------------------------------------ sound
    def _audio_send(self, chunk: bytes) -> None:
        with self._peers_lock:
            peers = [p for p in self._peers if p.audio]
        for p in peers:
            try:
                p.chan.send(MsgType.AUDIO, chunk)
            except OSError:
                pass

    def _audio_status(self, peer: Optional[_Peer] = None) -> None:
        """Which speaker is captured, or why there is no sound (shown on the sound button)."""
        payload = json.dumps({"status": self._audio.status()}, ensure_ascii=False).encode("utf-8")
        if peer is not None:
            peers = [peer]
        else:
            with self._peers_lock:
                peers = [p for p in self._peers if p.audio]
        for p in peers:
            try:
                p.chan.send(MsgType.AUDIO_CTRL, payload)
            except OSError:
                pass

    def _audio_update(self) -> None:
        with self._peers_lock:
            wanted = any(p.audio for p in self._peers)
        if wanted:
            self._audio.start()
        else:
            self._audio.stop()

    # ------------------------------------------------------------ login
    def _login(self, conn: socket.socket, origin: str) -> Optional[tuple[SecureChannel, dict]]:
        retry = self._guard.retry_after(origin)
        if retry:
            # Locked: do not even look at the password.
            try:
                conn.sendall(pack_message(MsgType.AUTH_FAIL, json.dumps({"reason": "locked", "retry": retry}).encode()))
            except OSError:
                pass
            return None
        delay = self._guard.global_delay()
        if delay:
            time.sleep(delay)
        try:
            chan, info = self._auth.handshake(conn)
        except VersionTooOld:
            from sessiondesk import __version__

            try:
                conn.sendall(pack_message(MsgType.AUTH_FAIL, json.dumps({"reason": "version", "app": __version__}).encode()))
            except OSError:
                pass
            return None
        except (ConnectionError, OSError, ValueError, KeyError, UnicodeError):
            return None
        if self.on_peer_version and info.get("app"):
            try:
                self.on_peer_version(info["app"])  # a newer visitor -> look for our update now
            except Exception:
                pass
        if chan is None:
            self._guard.failed(origin)
            time.sleep(1.0)
            try:
                conn.sendall(pack_message(MsgType.AUTH_FAIL, b"{}"))
            except OSError:
                pass
            return None
        self._guard.succeeded(origin)
        return chan, info

    def _accept_client(self, conn: socket.socket, label: str, origin: str, account: Optional[dict] = None) -> None:
        conn.settimeout(20.0)
        result = self._login(conn, origin)
        if result is None:
            try:
                conn.close()
            except OSError:
                pass
            return
        chan, info = result
        # Who is this visitor? (sent encrypted, with a secret token bound to its ID)
        try:
            t, payload = chan.recv()
            ident = json.loads(payload.decode("utf-8")) if t == MsgType.IDENTIFY else {}
        except (ConnectionError, OSError, ValueError):
            conn.close()
            return
        vid = str(ident.get("id") or info["id"])[:32]
        vname = str(ident.get("name") or info["name"])[:64]
        decision = {"allowed": True, "control": True, "verified": False, "key": vid}
        if self._policy:
            try:
                extra = {k: str(ident.get(k) or "")[:80] for k in ("role", "contact")}
                if account and account.get("user"):
                    extra["account"] = account["user"]
                    extra["account_name"] = account.get("name", "")
                decision = self._policy(vid, vname, str(ident.get("token") or ""), extra)
            except Exception:
                pass
        if not decision.get("allowed", True):
            try:
                chan.send(MsgType.DENIED, json.dumps({"message": "Acesso bloqueado pelo dono deste PC."}).encode())
            except OSError:
                pass
            conn.close()
            return
        try:
            perms = {**self._perms(bool(decision.get("control", True))), "host": self.profile_info}
            chan.send(MsgType.PERMS, json.dumps(perms).encode())
        except OSError:
            conn.close()
            return
        # Blocking reads: an idle viewer must never be dropped.
        # Dead links are detected by TCP keepalive; stop() closes the socket.
        conn.settimeout(None)
        peer = _Peer(
            chan=chan,
            client_name=vname,
            client_id=vid,
            remote_addr=label,
            connected_at=time.time(),
            visitor_key=str(decision.get("key") or vid),
            verified=bool(decision.get("verified")),
            control=bool(decision.get("control", True)),
        )
        with self._tiles_lock:
            peer.dirty = set(range(len(self._tiles)))  # full picture first
        with self._peers_lock:
            self._peers.append(peer)
        self._publish_clients()
        self._send_monitors(peer)  # let this viewer list the PC's monitors
        visitor = self._as_client(peer)
        if self._on_visitor_joined:
            try:
                self._on_visitor_joined(visitor)
            except Exception:
                pass
        threading.Thread(target=self._peer_sender, args=(peer,), daemon=True).start()
        if peer.control:
            self._clip_start()
        try:
            while not self._stop.is_set() and not peer.stop.is_set():
                try:
                    msg_type, payload = chan.recv()
                except (ConnectionError, OSError, ValueError):
                    break
                if msg_type == MsgType.PING:
                    try:
                        chan.send(MsgType.PONG)
                    except OSError:
                        break
                elif msg_type == MsgType.AUDIO_CTRL:
                    try:
                        peer.audio = bool(json.loads(payload.decode("utf-8")).get("on"))
                    except (ValueError, AttributeError):
                        continue
                    self._audio_update()
                    if peer.audio:
                        # current state now; later changes come through _audio_status
                        threading.Timer(1.5, self._audio_status, args=(peer,)).start()
                elif msg_type == MsgType.SELECT_MONITOR:
                    try:
                        self.select_monitor(int(json.loads(payload.decode("utf-8")).get("index", 0)))
                    except (ValueError, AttributeError, TypeError):
                        continue
                elif msg_type == MsgType.CLIPBOARD:
                    if not peer.control:
                        continue  # view only: no access to this PC's clipboard
                    try:
                        text = json.loads(payload.decode("utf-8")).get("text")
                    except (ValueError, AttributeError):
                        continue
                    self._clip_start()
                    with self._clip_lock:
                        clip = self._clip
                    if clip is not None and isinstance(text, str):
                        clip.received(text)
                elif msg_type == MsgType.INPUT:
                    if not peer.control:
                        continue  # view only: the owner blocked mouse/keyboard
                    try:
                        self._inject(payload)
                        self._kick.set()
                    except Exception:
                        # e.g. SendInput blocked by a UAC prompt or lock screen:
                        # ignore this event, keep the session alive.
                        pass
        finally:
            peer.stop.set()
            peer.wake.set()
            with self._peers_lock:
                if peer in self._peers:
                    self._peers.remove(peer)
            try:
                conn.close()
            except OSError:
                pass
            self._clip_stop_if_idle()
            self._audio_update()
            if self._on_visitor_left:
                try:
                    self._on_visitor_left(visitor)
                except Exception:
                    pass
            self._publish_clients()

    # ------------------------------------------------------------ monitors
    def _monitors_payload(self) -> bytes:
        try:
            sizes = self._capturer.monitor_sizes()
        except Exception:
            sizes = []
        return json.dumps({"count": len(sizes), "current": self._mon_index, "sizes": sizes}).encode()

    def _send_monitors(self, peer: Optional[_Peer] = None) -> None:
        payload = self._monitors_payload()
        if peer is not None:
            peers = [peer]
        else:
            with self._peers_lock:
                peers = list(self._peers)
        for p in peers:
            try:
                p.chan.send(MsgType.MONITORS, payload)
            except OSError:
                pass

    def select_monitor(self, index: int) -> None:
        """A viewer picked a monitor (0 = all). Capture it and tell every viewer."""
        self._mon_index = max(0, int(index))
        self._kick.set()  # recapture now; the new frame size triggers a full repaint
        self._send_monitors()

    # ------------------------------------------------------------ streaming
    def _screen_info(self) -> bytes:
        w, h = self._native[0], self._native[1]
        return struct.pack(">IIII", w, h, self._frame_w, self._frame_h)

    # ------------------------------------------------------------ SYSTEM agent
    def _agent_ready(self):
        if not self.use_agent:
            if self._agent is not None:
                self._agent_drop()
            return None
        if self._agent is not None and self._agent.connected:
            return self._agent
        if time.time() < self._agent_retry:
            return None
        self._agent_retry = time.time() + 5.0
        try:
            from sessiondesk.sysagent import AgentClient

            agent = AgentClient()
            if agent.connect():
                self._agent = agent
                self.agent_active = True
                return agent
        except Exception:
            pass
        return None

    def _agent_drop(self) -> None:
        agent, self._agent = self._agent, None
        self.agent_active = False
        self._agent_retry = time.time() + 5.0
        if agent is not None:
            agent.close()

    def _inject(self, payload: bytes) -> None:
        agent = self._agent
        if agent is not None and agent.connected:
            try:
                agent.send_input(payload, *self._native)
                return
            except (ConnectionError, OSError):
                self._agent_drop()
        w, h, left, top = self._native
        apply_input_payload(payload, w, h, left, top)

    def _peer_sender(self, peer: _Peer) -> None:
        try:
            while not self._stop.is_set() and not peer.stop.is_set():
                peer.wake.wait(1.0)
                peer.wake.clear()
                with peer.lock:
                    dirty = peer.dirty
                    peer.dirty = set()
                    send_info = peer.need_screen_info
                    peer.need_screen_info = False
                with self._tiles_lock:
                    if send_info or dirty:
                        info = self._screen_info()
                    tiles = [(i, self._tiles[i]) for i in sorted(dirty) if i < len(self._tiles)]
                    fw, fh = self._frame_w, self._frame_h
                if send_info:
                    peer.chan.send(MsgType.SCREEN_INFO, info)
                if not tiles:
                    continue
                cols = (fw + TILE - 1) // TILE
                # Pack in batches so one message never gets huge.
                batch: list[bytes] = []
                size = 0
                for i, jpeg in tiles:
                    r, c = divmod(i, cols)
                    x, y = c * TILE, r * TILE
                    w, h = min(TILE, fw - x), min(TILE, fh - y)
                    batch.append(struct.pack(">HHHHI", x, y, w, h, len(jpeg)) + jpeg)
                    size += len(jpeg)
                    if size > 512 * 1024:
                        peer.chan.send(MsgType.TILES, struct.pack(">H", len(batch)) + b"".join(batch))
                        batch, size = [], 0
                if batch:
                    peer.chan.send(MsgType.TILES, struct.pack(">H", len(batch)) + b"".join(batch))
        except (OSError, ConnectionError):
            pass
        peer.stop.set()
        try:
            peer.chan.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def _capture_loop(self) -> None:
        interval = 1.0 / self._target_fps if self._target_fps > 0 else 0.033
        prev: Optional[bytes] = None
        awake = False
        next_session_check = 0.0
        failing_since = 0.0
        try:
            while not self._stop.is_set():
                with self._peers_lock:
                    peers = list(self._peers)
                if not peers:
                    if awake:
                        _keep_awake(False)
                        awake = False
                    prev = None
                    time.sleep(0.15)
                    continue
                if not awake:
                    _keep_awake(True)
                    awake = True
                started = time.perf_counter()
                if started >= next_session_check:
                    next_session_check = started + 2.0
                    if not windows_session_connected():
                        self._set_session_issue("disconnected")
                    elif self.session_issue == "disconnected":
                        self._set_session_issue("")
                try:
                    agent = self._agent_ready()
                    encoded = None
                    self._capturer.select(self._mon_index)  # chosen monitor (0 = all)
                    if agent is not None:
                        # The SYSTEM agent captures (also lock screen / UAC) and sends
                        # only the changed squares, already compressed.
                        try:
                            nw, nh, left, top, w, h, encoded = agent.grab(full=prev is None, mon=self._mon_index)
                        except (ConnectionError, OSError):
                            self._agent_drop()
                            prev = None
                            continue
                        self._native = (nw, nh, left, top)
                        resized = (w, h) != (self._frame_w, self._frame_h)
                        changed = sorted(encoded)
                        prev = b"agent"
                    elif self._capturer.needs_scaling():  # very wide desktops: picture first
                        img = self._capturer.grab()
                        w, h = img.size
                        cur = img.tobytes()
                        resized = (w, h) != (self._frame_w, self._frame_h)
                        changed = changed_tiles(None if resized or prev == b"agent" else prev, cur, w, h)
                        prev = cur
                    else:  # compare raw pixels; build the picture only if something changed
                        w, h, cur, _shot = self._capturer.grab_raw()
                        resized = (w, h) != (self._frame_w, self._frame_h)
                        changed = changed_tiles(None if resized or prev == b"agent" else prev, cur, w, h, bpp=4)
                        img = self._capturer.raw_to_image(w, h, cur) if changed else None
                        prev = cur
                    if agent is None:
                        nw, nh = self._capturer.primary_size()
                        self._native = (nw, nh, self._capturer.left, self._capturer.top)
                    if changed:
                        cols = (w + TILE - 1) // TILE
                        if encoded is None:
                            encoded = {}
                            for i in changed:
                                r, c = divmod(i, cols)
                                box = (c * TILE, r * TILE, min(w, (c + 1) * TILE), min(h, (r + 1) * TILE))
                                encoded[i] = self._capturer.encode_tile(img, box)
                        with self._tiles_lock:
                            if resized:
                                self._frame_w, self._frame_h = w, h
                                self._tiles = [b""] * (cols * ((h + TILE - 1) // TILE))
                            for i, jpeg in encoded.items():
                                self._tiles[i] = jpeg
                        with self._peers_lock:
                            peers = list(self._peers)
                        for peer in peers:
                            peer.mark(changed, screen_changed=resized)
                    failing_since = 0.0
                    if self.session_issue == "unavailable":
                        self._set_session_issue("")
                except Exception:
                    # Screen temporarily unavailable (lock screen, UAC, resolution change):
                    # keep the session, retry on the next tick; tell viewers if it lasts.
                    now = time.perf_counter()
                    failing_since = failing_since or now
                    if now - failing_since > 3.0 and self.session_issue != "disconnected":
                        self._set_session_issue("unavailable")
                    self._capturer.reset()
                    prev = None
                    time.sleep(0.5)
                    continue
                elapsed = time.perf_counter() - started
                # Wait for the next frame, or less if someone clicked/typed meanwhile
                # (a few ms later, so the remote app has time to react).
                if self._kick.wait(max(0.0, interval - elapsed)):
                    self._kick.clear()
                    time.sleep(0.008)
        finally:
            if awake:
                _keep_awake(False)
            try:
                self._capturer.close()
            except Exception:
                pass
