// Direct phone->relay->host session for the mobile app. Unlike the desktop viewer (which
// goes through the local api_server bridge), the phone talks straight to the relay over a
// WebSocket (fronted by `tailscale serve` with a trusted ts.net cert) and runs the same
// end-to-end SecureChannel itself. All the wire details live in ../net; this hook only
// orchestrates connect -> recv loop -> canvas, and exposes input senders to the UI.
import { useCallback, useEffect, useRef, useState } from "react";
import { StreamTransport } from "../net/transport.ts";
import { relayLogin, connectViewer, connectDirect, RelayError } from "../net/relay.ts";
import { AuthError, SecureChannel } from "../net/securechannel.ts";
import {
  Msg,
  moveInput,
  clickInput,
  wheelInput,
  keyInput,
  textInput,
  selectMonitorPayload,
  parseScreenInfo,
  parseTiles,
  parseMonitors,
  parseJson,
} from "../net/viewer.ts";

const APP_VERSION = "0.4.27"; // shortcut: hardcoded; bump with the release if the host ever gates viewer version

export type ConnectParams = {
  mode: "direct" | "relay";
  pcUrl: string; // direct: wss://meu-pc.meu-tailnet.ts.net:48800/direct
  relayUrl: string; // relay: wss://notebook.meu-tailnet.ts.net
  user: string;
  accountPassword: string;
  peerId: string;
  accessPassword: string;
};

export type Monitors = { count: number; current: number };
export type Remote = { w: number; h: number; frameW: number; frameH: number };

function clientId(): string {
  let id = localStorage.getItem("sd_mobile_id");
  if (!id) {
    id = (crypto.randomUUID?.() || String(Math.random()).slice(2)).replace(/-/g, "");
    localStorage.setItem("sd_mobile_id", id);
  }
  return id;
}

function openWs(url: string): Promise<WebSocket> {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";
    ws.onopen = () => resolve(ws);
    ws.onerror = () => reject(new Error("Não consegui conectar. Confira se o Tailscale está ligado no celular e o endereço."));
  });
}

async function loginOnce(url: string, user: string, password: string): Promise<string> {
  const ws = await openWs(url);
  try {
    const t = new StreamTransport((d) => ws.send(d));
    ws.onmessage = (e) => t.feed(new Uint8Array(e.data as ArrayBuffer));
    return await relayLogin(t, user, password);
  } finally {
    ws.close();
  }
}

export function useSession(canvasRef: React.RefObject<HTMLCanvasElement | null>) {
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [connected, setConnected] = useState(false);
  const [monitors, setMonitors] = useState<Monitors>({ count: 0, current: 0 });
  const [control, setControl] = useState(true);
  const [notice, setNotice] = useState("");
  const remoteRef = useRef<Remote>({ w: 1, h: 1, frameW: 1, frameH: 1 });

  const chanRef = useRef<SecureChannel | null>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const paramsRef = useRef<ConnectParams | null>(null);
  const closedByUser = useRef(false);
  const retry = useRef(0);
  const retryTimer = useRef<number | undefined>(undefined);

  const drawTiles = useCallback(async (payload: Uint8Array) => {
    const ctx = canvasRef.current?.getContext("2d");
    if (!ctx) return;
    for (const tile of parseTiles(payload)) {
      try {
        const bmp = await createImageBitmap(new Blob([tile.jpeg], { type: "image/jpeg" }));
        ctx.drawImage(bmp, tile.x, tile.y);
        bmp.close();
      } catch {
        /* a dropped tile fixes itself on the next full frame */
      }
    }
  }, [canvasRef]);

  const recvLoop = useCallback(
    async (chan: SecureChannel) => {
      for (;;) {
        const [type, payload] = await chan.recv();
        if (type === Msg.TILES) {
          await drawTiles(payload);
        } else if (type === Msg.SCREEN_INFO) {
          const s = parseScreenInfo(payload);
          remoteRef.current = { w: s.w, h: s.h, frameW: s.frameW, frameH: s.frameH };
          const c = canvasRef.current;
          if (c && (c.width !== s.frameW || c.height !== s.frameH)) {
            c.width = s.frameW;
            c.height = s.frameH;
          }
        } else if (type === Msg.MONITORS) {
          const m = parseMonitors(payload);
          setMonitors({ count: m.count, current: m.current });
        } else if (type === Msg.PERMS) {
          const p = parseJson(payload);
          setControl(p.control !== false);
          setNotice(typeof p.notice === "string" ? p.notice : "");
        } else if (type === Msg.DENIED) {
          throw new AuthError("O dono do PC bloqueou este acesso.");
        } else if (type === Msg.PING) {
          await chan.send(Msg.PONG);
        }
        // AUDIO/CLIPBOARD: not handled on mobile yet (see README/plan)
      }
    },
    [canvasRef, drawTiles]
  );

  const run = useCallback(
    async (p: ConnectParams) => {
      const direct = p.mode === "direct";
      let token = "";
      if (!direct) {
        setStatus("Entrando na sua conta...");
        token = await loginOnce(p.relayUrl, p.user, p.accountPassword);
      }
      setStatus("Conectando ao PC...");
      const ws = await openWs(direct ? p.pcUrl : p.relayUrl);
      wsRef.current = ws;
      const t = new StreamTransport((d) => ws.send(d));
      ws.onmessage = (e) => t.feed(new Uint8Array(e.data as ArrayBuffer));
      ws.onclose = () => {
        if (wsRef.current === ws) wsRef.current = null;
        chanRef.current = null;
        setConnected(false);
        if (closedByUser.current) return;
        const delay = Math.min(10000, 1000 * 2 ** retry.current);
        retry.current += 1;
        setStatus(`Conexão perdida — reconectando em ${Math.round(delay / 1000)}s...`);
        retryTimer.current = window.setTimeout(() => run(p).catch(onFail), delay);
      };
      const who = { accessPassword: p.accessPassword, clientName: "Celular", clientId: clientId(), appVersion: APP_VERSION };
      const chan = direct ? await connectDirect(t, who) : await connectViewer(t, { ...who, peerId: p.peerId, token });
      chanRef.current = chan;
      retry.current = 0;
      setConnected(true);
      setError("");
      setStatus("");
      await recvLoop(chan); // returns only when the channel/socket ends
    },
    [recvLoop]
  );

  const onFail = useCallback((e: unknown) => {
    if (e instanceof RelayError || e instanceof AuthError) setError(e.message);
    else if (e instanceof Error) setError(e.message);
    else setError("Erro ao conectar.");
    setStatus("");
  }, []);

  const disconnect = useCallback(() => {
    closedByUser.current = true;
    window.clearTimeout(retryTimer.current);
    wsRef.current?.close();
    wsRef.current = null;
    chanRef.current = null;
    setConnected(false);
    setStatus("");
  }, []);

  const connect = useCallback(
    (p: ConnectParams) => {
      disconnect();
      closedByUser.current = false;
      retry.current = 0;
      paramsRef.current = p;
      setError("");
      run(p).catch(onFail);
    },
    [disconnect, run, onFail]
  );

  useEffect(() => () => disconnect(), [disconnect]);

  // Keep the relay/host from dropping an idle session.
  useEffect(() => {
    const id = window.setInterval(() => {
      chanRef.current?.send(Msg.PING).catch(() => undefined);
    }, 15000);
    return () => window.clearInterval(id);
  }, []);

  const send = {
    move: (x: number, y: number) => control && chanRef.current?.send(Msg.INPUT, moveInput(x, y)).catch(() => undefined),
    click: (button: number, down: boolean, x: number, y: number) =>
      control && chanRef.current?.send(Msg.INPUT, clickInput(button, down, x, y)).catch(() => undefined),
    wheel: (delta: number) => control && chanRef.current?.send(Msg.INPUT, wheelInput(delta)).catch(() => undefined),
    key: (vk: number, down: boolean) => control && chanRef.current?.send(Msg.INPUT, keyInput(vk, down)).catch(() => undefined),
    text: (s: string) => control && chanRef.current?.send(Msg.INPUT, textInput(s)).catch(() => undefined),
    monitor: (index: number) => {
      chanRef.current?.send(Msg.SELECT_MONITOR, selectMonitorPayload(index)).catch(() => undefined);
      setMonitors((m) => ({ ...m, current: index }));
    },
  };

  return { status, error, connected, monitors, control, notice, remoteRef, connect, disconnect, send };
}
