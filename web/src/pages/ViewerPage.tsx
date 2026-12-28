import { useCallback, useEffect, useRef, useState } from "react";
import { RemoteAudio } from "../components/RemoteAudio";
import { api } from "../api/client";
import { TabStrip, useSessions } from "../components/SessionTabs";
import UpdateButton from "../components/UpdateButton";

export type ViewerTarget = {
  host: string;
  port: number;
  password: string;
  connectionId?: string;
  peerId?: string;
  name?: string;
};

type Pos = { x: number; y: number };

export default function ViewerPage({
  sessionKey,
  target,
  active,
}: {
  sessionKey: string;
  target: ViewerTarget | null; // password stays in memory, never in the URL/history
  active: boolean;
}) {
  const sessions = useSessions();
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const shellRef = useRef<HTMLDivElement>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const remoteRef = useRef({ w: 1, h: 1 });
  const pendingMove = useRef<Pos | null>(null);
  const moveScheduled = useRef(false);
  const heldButtons = useRef<Set<number>>(new Set());
  const lastPos = useRef<Pos | null>(null);
  const queue = useRef<ArrayBuffer[]>([]);
  const drawing = useRef(false);
  const controlRef = useRef(true);
  const [control, setControl] = useState(true);
  const [errorCode, setErrorCode] = useState("");
  const [hostLabel, setHostLabel] = useState("");
  const [notice, setNotice] = useState("");
  // Badge while the local assistant (agent channel) acts on this session.
  const [agentActing, setAgentActing] = useState(false);
  // Sound of this session: own volume and mute per tab (remembered per PC).
  const audioKey = `sd_audio_${target?.peerId || target?.connectionId || `${target?.host}:${target?.port}`}`;
  const [volume, setVolume] = useState(() => {
    const v = Number(localStorage.getItem(`${audioKey}_vol`));
    return Number.isFinite(v) && localStorage.getItem(`${audioKey}_vol`) !== null ? v : 80;
  });
  const [muted, setMuted] = useState(() => localStorage.getItem(`${audioKey}_mute`) === "1");
  const mutedRef = useRef(muted);
  mutedRef.current = muted;
  const player = useRef<RemoteAudio | null>(null);
  // What the other PC says about its sound, and whether sound is arriving now.
  const [audioInfo, setAudioInfo] = useState<{ device: string; error: string } | null>(null);
  const [hearing, setHearing] = useState(false);
  const lastSound = useRef(0);
  if (!player.current) player.current = new RemoteAudio();
  const agentTimer = useRef<number | undefined>(undefined);
  const activeRef = useRef(active);
  activeRef.current = active;
  const pressedKeys = useRef<Set<number>>(new Set());
  const [status, setStatus] = useState("Conectando...");
  const frameCount = useRef(0);
  // Full screen: no toolbar (it slides in when the mouse touches the top edge).
  const isFullNow = () => window.innerWidth >= screen.width && window.innerHeight >= screen.height;
  const [full, setFull] = useState(isFullNow());
  const [showBar, setShowBar] = useState(false);
  // Fill: stretch the picture to the whole area even if the screens' shapes differ.
  const [stretch, setStretch] = useState(() => localStorage.getItem("sd_viewer_stretch") === "1");
  // Monitors of the remote PC: pick one to see it full size, like AnyDesk.
  const [monitors, setMonitors] = useState({ count: 0, current: 0 });

  useEffect(() => {
    const onResize = () => setFull(isFullNow());
    window.addEventListener("resize", onResize);
    document.addEventListener("fullscreenchange", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      document.removeEventListener("fullscreenchange", onResize);
    };
  }, []);

  const toggleFull = useCallback(async () => {
    const r = await api.toggleFullscreen().catch(() => ({ ok: false }));
    if (!r.ok) {
      // Opened in a browser: use the browser's own full screen.
      if (document.fullscreenElement) await document.exitFullscreen().catch(() => undefined);
      else await document.documentElement.requestFullscreen().catch(() => undefined);
    }
    setShowBar(false);
    shellRef.current?.focus();
  }, []);

  const toggleStretch = () => {
    setStretch((s) => {
      localStorage.setItem("sd_viewer_stretch", s ? "0" : "1");
      return !s;
    });
    shellRef.current?.focus();
  };

  const selectMonitor = useCallback((index: number) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "monitor", index }));
    setMonitors((m) => ({ ...m, current: index }));
    shellRef.current?.focus();
  }, []);

  const send = useCallback((payload: Record<string, unknown>) => {
    if (!controlRef.current) return; // view only: the owner of that PC blocked mouse/keyboard
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "input", ...payload }));
    }
  }, []);

  // Changed screen squares: [u16 count] then per square [u16 x,y,w,h][u32 len][jpeg].
  // Every message must be drawn (each carries different squares), in order.
  const drawTiles = useCallback(async () => {
    if (drawing.current) return;
    drawing.current = true;
    try {
      while (queue.current.length) {
        const buf = queue.current.shift()!;
        const view = new DataView(buf);
        const count = view.getUint16(0);
        let off = 2;
        const jobs: Promise<void>[] = [];
        const ctx = canvasRef.current?.getContext("2d");
        for (let i = 0; i < count; i++) {
          const x = view.getUint16(off);
          const y = view.getUint16(off + 2);
          const len = view.getUint32(off + 8);
          off += 12;
          const blob = new Blob([new Uint8Array(buf, off, len)], { type: "image/jpeg" });
          off += len;
          jobs.push(
            createImageBitmap(blob)
              .then((bmp) => {
                ctx?.drawImage(bmp, x, y);
                bmp.close();
              })
              .catch(() => undefined)
          );
        }
        await Promise.all(jobs);
        frameCount.current += 1;
        if (canvasRef.current) canvasRef.current.dataset.drawn = "1";
      }
    } finally {
      drawing.current = false;
    }
  }, []);


  useEffect(() => {
    const hasRoute = (target?.host && target.port) || target?.peerId || target?.connectionId;
    if (!target || !hasRoute || (!target.password && !target.connectionId)) {
      setStatus("Parâmetros inválidos — volte e conecte novamente");
      return;
    }
    let closedByUser = false;
    let retry = 0;
    let retryTimer: number | undefined;

    const open = () => {
      const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
      const ws = new WebSocket(`${proto}//${window.location.host}/ws/remote`);
      ws.binaryType = "arraybuffer";
      wsRef.current = ws;
      let fatal = false;
      ws.onopen = () => {
        ws.send(
          JSON.stringify({
            host: target.host,
            port: target.port,
            password: target.password,
            connectionId: target.connectionId || undefined,
            peerId: target.peerId || undefined,
            tabKey: sessionKey,
          })
        );
        ws.send(JSON.stringify({ type: "active", active: activeRef.current }));
        ws.send(JSON.stringify({ type: "audio", on: !mutedRef.current }));
      };
      ws.onmessage = (ev) => {
        if (typeof ev.data !== "string") {
          const data = ev.data as ArrayBuffer;
          const kind = new Uint8Array(data, 0, 1)[0];
          if (kind === 2) {
            if (!mutedRef.current) player.current?.play(data, 1);
            lastSound.current = Date.now();
            return;
          }
          queue.current.push(data.slice(1)); // kind 1: screen squares
          drawTiles();
          return;
        }
        const msg = JSON.parse(ev.data);
        if (msg.type === "ready" || msg.type === "screen") {
          setStatus("");
          remoteRef.current = { w: msg.width, h: msg.height };
          const canvas = canvasRef.current;
          if (canvas && (canvas.width !== msg.frameWidth || canvas.height !== msg.frameHeight)) {
            canvas.width = msg.frameWidth; // resizing clears it; full picture follows
            canvas.height = msg.frameHeight;
          }
          if (msg.type === "ready") {
            retry = 0;
            setStatus("Conectado");
            shellRef.current?.focus();
          }
        } else if (msg.type === "perms") {
          controlRef.current = !!msg.control;
          setControl(!!msg.control);
          setNotice(msg.notice || "");
          if (msg.host?.name) {
            const label = `${msg.host.name}${msg.host.session ? ` — ${msg.host.session}` : ""}`;
            setHostLabel(label);
            sessions.setLabel(sessionKey, msg.host.session || msg.host.name);
          }
        } else if (msg.type === "monitors") {
          setMonitors({ count: Number(msg.count) || 0, current: Number(msg.current) || 0 });
        } else if (msg.type === "audioStatus") {
          setAudioInfo({ device: msg.device || "", error: msg.error || "" });
        } else if (msg.type === "agent") {
          setAgentActing(true);
          window.clearTimeout(agentTimer.current);
          agentTimer.current = window.setTimeout(() => setAgentActing(false), 3000);
        } else if (msg.type === "error") {
          if (msg.fatal || msg.message === "invalid_params") {
            fatal = true; // wrong password / blocked / version: do not keep retrying
          }
          setErrorCode(msg.code || "");
          setStatus(msg.message === "invalid_params" ? "Parâmetros inválidos" : msg.message || "Erro");
        }
      };
      ws.onclose = () => {
        wsRef.current = null;
        if (closedByUser || fatal) return;
        // Network hiccup: reconnect automatically (1s, 2s, 4s ... max 10s).
        const delay = Math.min(10000, 1000 * 2 ** retry);
        retry += 1;
        setStatus(`Conexão perdida — reconectando em ${Math.round(delay / 1000)}s...`);
        retryTimer = window.setTimeout(open, delay);
      };
    };
    open();
    return () => {
      closedByUser = true;
      window.clearTimeout(retryTimer);
      wsRef.current?.close();
    };
  }, [target, drawTiles]);

  // Last screen seen -> thumbnail on the PC card (like AnyDesk).
  useEffect(() => {
    const id = target?.connectionId;
    if (!id) return;
    const save = () => {
      const canvas = canvasRef.current;
      if (!canvas || canvas.width < 50 || frameCount.current === 0 && canvas.dataset.drawn !== "1") return;
      const w = 360;
      const h = Math.round((canvas.height / canvas.width) * w);
      const small = document.createElement("canvas");
      small.width = w;
      small.height = h;
      small.getContext("2d")?.drawImage(canvas, 0, 0, w, h);
      api.saveThumb(id, small.toDataURL("image/jpeg", 0.75)).catch(() => undefined);
    };
    const t = setInterval(save, 30000);
    return () => {
      clearInterval(t);
      save();
    };
  }, [target]);

  // Switching tabs: the shown session gets the keyboard; a hidden one releases
  // any key still held so nothing stays "pressed" on that remote PC.
  useEffect(() => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "active", active }));
    if (active) shellRef.current?.focus();
    else {
      for (const vk of pressedKeys.current) send({ kind: "key", vk, down: false });
      pressedKeys.current.clear();
    }
  }, [active, send]);

  const releaseAllKeys = useCallback(() => {
    for (const vk of pressedKeys.current) send({ kind: "key", vk, down: false });
    pressedKeys.current.clear();
  }, [send]);

  useEffect(() => {
    window.addEventListener("blur", releaseAllKeys);
    return () => window.removeEventListener("blur", releaseAllKeys);
  }, [releaseAllKeys]);

  // Wheel must be non-passive to prevent page scroll.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      if (e.deltaY === 0) return;
      // Browser: positive = down. Windows: positive = up, 120 per notch.
      const notches = Math.max(1, Math.round(Math.abs(e.deltaY) / 100));
      send({ kind: "wheel", delta: (e.deltaY > 0 ? -120 : 120) * notches });
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", onWheel);
  }, [send]);

  // clamp: while a button is held (dragging) a pointer outside the picture is pinned
  // to its edge, so the drag goes on instead of being lost.
  const mapPos = (clientX: number, clientY: number, clamp = false): Pos | null => {
    const canvas = canvasRef.current;
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    // The canvas fills the area; the picture inside keeps its proportion unless
    // "Preencher" is on, so find where the picture really is (letterbox offsets).
    let left = rect.left;
    let top = rect.top;
    let width = rect.width;
    let height = rect.height;
    if (!canvas.classList.contains("stretch") && canvas.width > 0 && canvas.height > 0) {
      const scale = Math.min(rect.width / canvas.width, rect.height / canvas.height);
      width = canvas.width * scale;
      height = canvas.height * scale;
      left += (rect.width - width) / 2;
      top += (rect.height - height) / 2;
    }
    let x = clientX - left;
    let y = clientY - top;
    if (x < 0 || y < 0 || x > width || y > height) {
      if (!clamp) return null;
      x = Math.min(Math.max(x, 0), width - 1);
      y = Math.min(Math.max(y, 0), height - 1);
    }
    return {
      x: Math.round((x / width) * remoteRef.current.w),
      y: Math.round((y / height) * remoteRef.current.h),
    };
  };

  // Mouse moves: at most one per animation frame (~60/s) instead of hundreds.
  const onMouseMove = (e: React.PointerEvent) => {
    const p = mapPos(e.clientX, e.clientY, heldButtons.current.size > 0);
    if (!p) return;
    pendingMove.current = p;
    if (moveScheduled.current) return;
    moveScheduled.current = true;
    requestAnimationFrame(() => {
      moveScheduled.current = false;
      flushMove();
    });
  };

  function flushMove() {
    if (pendingMove.current) {
      send({ kind: "move", ...pendingMove.current });
      lastPos.current = pendingMove.current;
    }
    pendingMove.current = null;
  }

  const button = (e: React.PointerEvent) => (e.button === 2 ? 1 : e.button === 1 ? 2 : 0);

  const onMouseDown = (e: React.PointerEvent) => {
    shellRef.current?.focus();
    const p = mapPos(e.clientX, e.clientY);
    if (!p) return;
    e.preventDefault();
    // Keep receiving the moves and the release even outside the picture (drag
    // a taskbar icon, a window, a selection...).
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      /* ignore */
    }
    flushMove(); // the press must land where the pointer really is
    heldButtons.current.add(button(e));
    lastPos.current = p;
    send({ kind: "click", button: button(e), down: true, ...p });
  };

  const onMouseUp = (e: React.PointerEvent) => {
    const b = button(e);
    if (!heldButtons.current.has(b)) return;
    heldButtons.current.delete(b);
    const p = mapPos(e.clientX, e.clientY, true);
    if (!p) return;
    flushMove();
    send({ kind: "click", button: b, down: false, ...p });
  };

  // Lost pointer (window lost focus, tab switched): never leave a button held remotely.
  const releaseButtons = () => {
    for (const b of heldButtons.current) {
      const p = lastPos.current;
      if (p) send({ kind: "click", button: b, down: false, ...p });
    }
    heldButtons.current.clear();
  };

  useEffect(() => {
    player.current?.setVolume(volume / 100);
    localStorage.setItem(`${audioKey}_vol`, String(volume));
  }, [volume, audioKey]);

  useEffect(() => {
    localStorage.setItem(`${audioKey}_mute`, muted ? "1" : "0");
    // Muted: the other PC stops sending the sound at all (saves internet).
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "audio", on: !muted }));
  }, [muted, audioKey]);

  useEffect(() => {
    const p = player.current;
    // Browsers start sound only after a user action.
    const unlock = () => p?.unlock();
    window.addEventListener("pointerdown", unlock);
    window.addEventListener("keydown", unlock);
    return () => {
      window.removeEventListener("pointerdown", unlock);
      window.removeEventListener("keydown", unlock);
      p?.close();
    };
  }, []);

  useEffect(() => {
    const t = window.setInterval(() => setHearing(Date.now() - lastSound.current < 700), 300);
    return () => window.clearInterval(t);
  }, []);

  const audioTitle = muted
    ? "Som desta sessão: mudo (clique para ouvir)"
    : audioInfo?.error
      ? `Sem som: ${audioInfo.error}`
      : audioInfo === null
        ? "Som desta sessão: aguardando o outro PC (ele precisa da versão 0.4.21 ou mais nova)"
        : `Som de "${audioInfo.device}" no outro PC — ${hearing ? "tocando" : "nada tocando agora"} — volume ${volume}%`;

  const toggleMute = () => {
    player.current?.unlock();
    setMuted((m) => !m);
  };

  const changeVolume = (v: number) => {
    player.current?.unlock();
    setVolume(v);
    if (v > 0 && muted) setMuted(false);
    if (v === 0 && !muted) setMuted(true);
  };

  const onKey = (e: React.KeyboardEvent, down: boolean) => {
    e.preventDefault();
    if (e.key === "F11") {
      // F11 toggles full screen here and is not sent to the remote PC.
      if (down && !e.repeat) toggleFull();
      return;
    }
    const vk = e.keyCode;
    if (!vk) return;
    if (down) pressedKeys.current.add(vk);
    else pressedKeys.current.delete(vk);
    send({ kind: "key", vk, down });
  };

  return (
    <div
      ref={shellRef}
      className={`viewer-shell${full ? " full" : ""}${full && showBar ? " show-bar" : ""}`}
      tabIndex={0}
      onMouseMove={(e) => {
        if (!full) return;
        if (e.clientY <= 4) setShowBar(true);
        else if (showBar && e.clientY > 110) setShowBar(false);
      }}
      onKeyDown={(e) => onKey(e, true)}
      onKeyUp={(e) => onKey(e, false)}
    >
      <div className="viewer-top">
      <TabStrip />
      <div className="viewer-toolbar">
        <button
          type="button"
          className="ad-btn secondary"
          onClick={() => sessions.activate("home")}
          title="Ir para Início (esta sessão continua conectada na aba dela)"
        >
          Voltar
        </button>
        <strong>{hostLabel || target?.name || target?.peerId || (target ? `${target.host}:${target.port}` : "SessionDesk")}</strong>
        {/* only something worth saying: connecting, reconnecting or an error */}
        {status && status !== "Conectado" && <span style={{ color: "#aaa", fontSize: 13 }}>{status}</span>}
        {agentActing && <span className="viewer-agent-badge">Assistente agindo nesta sessão</span>}
        {!control && <span className="viewer-badge">Somente visualização (definido pelo dono do PC)</span>}
        {errorCode === "update_self" && <UpdateButton label="Atualizar meu SessionDesk agora" />}
        <span className="viewer-toolbar-right">
          {monitors.count > 1 && (
            <span className="viewer-monitors" title="Escolha qual tela do PC remoto ver">
              <button
                type="button"
                className={`ad-btn secondary mon${monitors.current === 0 ? " active" : ""}`}
                onClick={() => selectMonitor(0)}
                title="Ver todas as telas juntas"
              >
                Todas
              </button>
              {Array.from({ length: monitors.count }, (_, i) => (
                <button
                  key={i}
                  type="button"
                  className={`ad-btn secondary mon${monitors.current === i + 1 ? " active" : ""}`}
                  onClick={() => selectMonitor(i + 1)}
                  title={`Ver só a tela ${i + 1}`}
                >
                  {i + 1}
                </button>
              ))}
            </span>
          )}
          <span
            className={`viewer-audio${hearing && !muted ? " hearing" : ""}${audioInfo?.error && !muted ? " problem" : ""}`}
            title={audioTitle}
          >
            <button
              type="button"
              className={`viewer-audio-btn${muted ? " muted" : ""}`}
              onClick={toggleMute}
              aria-label={muted ? "Ativar o som desta sessão" : "Silenciar esta sessão"}
            >
              <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
                <path d="M4 9v6h4l5 4V5L8 9H4z" fill="currentColor" />
                {muted ? (
                  <path d="M16 9l5 6M21 9l-5 6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
                ) : (
                  <>
                    {volume > 0 && <path d="M15.5 9.5a3.5 3.5 0 010 5" stroke="currentColor" strokeWidth="2" fill="none" strokeLinecap="round" />}
                    {volume > 50 && <path d="M18 7a7 7 0 010 10" stroke="currentColor" strokeWidth="2" fill="none" strokeLinecap="round" />}
                  </>
                )}
              </svg>
            </button>
            <input
              type="range"
              min={0}
              max={100}
              value={muted ? 0 : volume}
              onChange={(e) => changeVolume(Number(e.target.value))}
              aria-label="Volume desta sessão"
            />
          </span>
          <button
            type="button"
            className={`ad-btn secondary${stretch ? " active" : ""}`}
            onClick={toggleStretch}
            title="Esticar a imagem para ocupar a área toda (mesmo se o formato das telas for diferente)"
          >
            {stretch ? "Manter proporção" : "Preencher"}
          </button>
          <button type="button" className="ad-btn secondary" onClick={toggleFull} title="Tela cheia (F11)">
            {full ? "Sair da tela cheia" : "Tela cheia"}
          </button>
        </span>
      </div>
      </div>
      {notice && <div className="viewer-notice">⚠ {notice}</div>}
      <div className="viewer-stage interactive" onContextMenu={(e) => e.preventDefault()}>
        <canvas
          ref={canvasRef}
          className={stretch ? "stretch" : ""}
          onPointerMove={onMouseMove}
          onPointerDown={onMouseDown}
          onPointerUp={onMouseUp}
          onLostPointerCapture={releaseButtons}
        />
      </div>
    </div>
  );
}
