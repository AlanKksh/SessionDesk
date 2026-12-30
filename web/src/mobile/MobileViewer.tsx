// Mobile viewer: the remote screen on a canvas, driven like a laptop trackpad with touch.
// One finger moves a cursor (relative), tap = left click, double-tap-drag = hold-drag,
// long-press = right click, two fingers = scroll. Monitor buttons 1..N like AnyDesk, plus a
// soft keyboard (text + a bar of special keys and sticky modifiers). Coordinates sent to the
// host are the remote MONITOR pixels (see input_inject.apply_input_payload), which is why the
// cursor is kept as a 0..1 fraction and scaled with remoteRef at send time.
import { useEffect, useRef, useState } from "react";
import type { ConnectParams } from "./useSession.ts";
import { useSession } from "./useSession.ts";

const SENS = 1.6; // trackpad feel: finger travel -> cursor travel
const VK = { BACK: 8, TAB: 9, ENTER: 13, SHIFT: 16, CTRL: 17, ALT: 18, ESC: 27, DEL: 46, WIN: 91, LEFT: 37, UP: 38, RIGHT: 39, DOWN: 40 };

const clamp01 = (n: number) => Math.min(1, Math.max(0, n));
const vkForChar = (ch: string): number | null => {
  if (/^[a-zA-Z]$/.test(ch)) return ch.toUpperCase().charCodeAt(0);
  if (/^[0-9]$/.test(ch)) return ch.charCodeAt(0);
  return null;
};

export default function MobileViewer({
  session,
  canvasRef,
  params,
  demo = false,
  onBack,
}: {
  session: ReturnType<typeof useSession>;
  canvasRef: React.RefObject<HTMLCanvasElement | null>;
  params: ConnectParams | null;
  demo?: boolean;
  onBack: () => void;
}) {
  const stageRef = useRef<HTMLDivElement>(null);
  const dotRef = useRef<HTMLDivElement>(null);
  const kbRef = useRef<HTMLInputElement>(null);
  const cursor = useRef({ fx: 0.5, fy: 0.5 });
  const mods = useRef({ ctrl: false, alt: false, shift: false, win: false });
  const [, forceMods] = useState(0);
  const [kbOpen, setKbOpen] = useState(false);
  const movePending = useRef(false);

  // Demo mode: no real connection — a fake desktop and on-screen feedback, so the layout and
  // the touch controls can be tried from a plain localhost page before the APK exists.
  const [toast, setToast] = useState("");
  const toastTimer = useRef<number | undefined>(undefined);
  const [demoMon, setDemoMon] = useState({ count: 3, current: 1 });
  const showToast = (s: string) => {
    setToast(s);
    window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(""), 900);
  };
  const vkName = (vk: number): string => {
    const named: Record<number, string> = { 8: "Backspace", 9: "Tab", 13: "Enter", 16: "Shift", 17: "Ctrl", 18: "Alt", 27: "Esc", 46: "Del", 91: "Win", 37: "←", 38: "↑", 39: "→", 40: "↓" };
    if (named[vk]) return named[vk];
    if ((vk >= 65 && vk <= 90) || (vk >= 48 && vk <= 57)) return String.fromCharCode(vk);
    return String(vk);
  };
  const demoSend = {
    move: () => undefined,
    click: (b: number, down: boolean) => down && showToast(b === 1 ? "Clique direito" : b === 2 ? "Clique do meio" : "Clique esquerdo"),
    wheel: (d: number) => showToast(d > 0 ? "Rolar ↑" : "Rolar ↓"),
    key: (vk: number, down: boolean) => down && showToast("Tecla: " + vkName(vk)),
    text: (s: string) => showToast('Texto: "' + s + '"'),
    monitor: (i: number) => {
      setDemoMon((m) => ({ ...m, current: i }));
      showToast(i === 0 ? "Monitor: Todas" : "Monitor " + i);
    },
  };

  const send = demo ? demoSend : session.send;
  const monitors = demo ? demoMon : session.monitors;
  const control = demo ? true : session.control;
  const notice = demo ? "" : session.notice;
  const status = demo ? "" : session.status;
  const error = demo ? "" : session.error;

  const drawDemo = () => {
    const c = canvasRef.current;
    if (!c) return;
    c.width = 1366;
    c.height = 768;
    session.remoteRef.current = { w: 1366, h: 768, frameW: 1366, frameH: 768 };
    const ctx = c.getContext("2d");
    if (!ctx) return;
    const g = ctx.createLinearGradient(0, 0, 1366, 768);
    g.addColorStop(0, "#1b3a5b");
    g.addColorStop(1, "#2d6a9f");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, 1366, 768);
    const win = (x: number, y: number, w: number, h: number, title: string) => {
      ctx.fillStyle = "#f4f6fb";
      ctx.fillRect(x, y, w, h);
      ctx.fillStyle = "#2b3442";
      ctx.fillRect(x, y, w, 34);
      ctx.fillStyle = "#e8eaed";
      ctx.font = "16px system-ui";
      ctx.textBaseline = "middle";
      ctx.fillText(title, x + 12, y + 17);
      ctx.fillStyle = "#c7ced9";
      for (let i = 0; i < 6; i++) ctx.fillRect(x + 16, y + 60 + i * 34, w - 32, 16);
    };
    win(120, 90, 620, 380, "Explorador de Arquivos");
    win(540, 230, 700, 430, "Navegador — SessionDesk");
    ctx.fillStyle = "rgba(10,14,20,0.92)";
    ctx.fillRect(0, 728, 1366, 40);
    ctx.fillStyle = "#e03e3e";
    ctx.fillRect(10, 736, 24, 24);
    ctx.fillStyle = "#cfd6e4";
    ctx.font = "16px system-ui";
    ctx.fillText("14:32", 1296, 748);
    ctx.fillStyle = "rgba(255,255,255,0.12)";
    ctx.font = "bold 92px system-ui";
    ctx.textAlign = "center";
    ctx.fillText("DEMONSTRAÇÃO", 683, 400);
    ctx.textAlign = "left";
  };

  // Where the remote picture really sits on screen (letterboxed inside the canvas box).
  const layout = () => {
    const c = canvasRef.current;
    if (!c || !c.width || !c.height) return null;
    const r = c.getBoundingClientRect();
    const scale = Math.min(r.width / c.width, r.height / c.height);
    const w = c.width * scale;
    const h = c.height * scale;
    return { left: r.left + (r.width - w) / 2, top: r.top + (r.height - h) / 2, w, h };
  };

  const updateDot = () => {
    const lay = layout();
    const d = dotRef.current;
    if (!lay || !d) return;
    d.style.transform = `translate(${lay.left + cursor.current.fx * lay.w}px, ${lay.top + cursor.current.fy * lay.h}px)`;
  };

  const curPx = (): [number, number] => {
    const rm = session.remoteRef.current;
    return [Math.round(cursor.current.fx * rm.w), Math.round(cursor.current.fy * rm.h)];
  };

  const queueMove = () => {
    if (movePending.current) return;
    movePending.current = true;
    requestAnimationFrame(() => {
      movePending.current = false;
      const [x, y] = curPx();
      send.move(x, y);
    });
  };

  const clickAt = (button: number) => {
    const [x, y] = curPx();
    send.move(x, y);
    send.click(button, true, x, y);
    send.click(button, false, x, y);
  };

  // Connect once the canvas is mounted (so SCREEN_INFO can size it without a race).
  useEffect(() => {
    if (demo) drawDemo();
    else if (params) session.connect(params);
    updateDot();
    const orient = (screen.orientation as unknown as { lock?: (o: string) => Promise<void> })?.lock;
    orient?.call(screen.orientation, "landscape").catch(() => undefined);
    const onResize = () => updateDot();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Touch trackpad. Native listeners so we can preventDefault the page's own scroll/zoom.
  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    let mode: "none" | "move" | "drag" | "scroll" | "done" = "none";
    let lastX = 0;
    let lastY = 0;
    let startTime = 0;
    let moved = false;
    let longTimer: number | undefined;
    let lastTapUp = 0;
    let scrollLastY = 0;
    let scrollAcc = 0;

    const avgY = (ts: TouchList) => (ts.length >= 2 ? (ts[0].clientY + ts[1].clientY) / 2 : ts[0].clientY);

    const onStart = (e: TouchEvent) => {
      e.preventDefault();
      if (e.touches.length === 1) {
        const t = e.touches[0];
        lastX = t.clientX;
        lastY = t.clientY;
        startTime = Date.now();
        moved = false;
        if (Date.now() - lastTapUp < 300) {
          mode = "drag"; // double-tap then hold-drag with the left button down
          const [x, y] = curPx();
          send.click(0, true, x, y);
        } else {
          mode = "move";
          longTimer = window.setTimeout(() => {
            if (mode === "move" && !moved) {
              mode = "done";
              clickAt(1); // long press = right click
            }
          }, 500);
        }
      } else if (e.touches.length === 2) {
        window.clearTimeout(longTimer);
        mode = "scroll";
        scrollLastY = avgY(e.touches);
        scrollAcc = 0;
      }
    };

    const onMove = (e: TouchEvent) => {
      e.preventDefault();
      if (mode === "scroll" && e.touches.length >= 2) {
        const y = avgY(e.touches);
        scrollAcc += y - scrollLastY;
        scrollLastY = y;
        while (scrollAcc >= 18) {
          send.wheel(-120); // finger down = scroll content down
          scrollAcc -= 18;
        }
        while (scrollAcc <= -18) {
          send.wheel(120);
          scrollAcc += 18;
        }
        return;
      }
      if ((mode === "move" || mode === "drag") && e.touches.length === 1) {
        const t = e.touches[0];
        const dx = t.clientX - lastX;
        const dy = t.clientY - lastY;
        lastX = t.clientX;
        lastY = t.clientY;
        if (Math.abs(dx) > 2 || Math.abs(dy) > 2) {
          moved = true;
          window.clearTimeout(longTimer);
        }
        const lay = layout();
        if (!lay) return;
        cursor.current.fx = clamp01(cursor.current.fx + (dx * SENS) / lay.w);
        cursor.current.fy = clamp01(cursor.current.fy + (dy * SENS) / lay.h);
        updateDot();
        queueMove();
      }
    };

    const onEnd = (e: TouchEvent) => {
      e.preventDefault();
      window.clearTimeout(longTimer);
      if (mode === "move" && !moved && Date.now() - startTime < 300) {
        clickAt(0); // tap = left click
        lastTapUp = Date.now();
      } else if (mode === "drag") {
        const [x, y] = curPx();
        send.click(0, false, x, y);
      }
      if (e.touches.length === 0) mode = "none";
    };

    stage.addEventListener("touchstart", onStart, { passive: false });
    stage.addEventListener("touchmove", onMove, { passive: false });
    stage.addEventListener("touchend", onEnd, { passive: false });
    stage.addEventListener("touchcancel", onEnd, { passive: false });
    return () => {
      stage.removeEventListener("touchstart", onStart);
      stage.removeEventListener("touchmove", onMove);
      stage.removeEventListener("touchend", onEnd);
      stage.removeEventListener("touchcancel", onEnd);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Soft keyboard: text via the input event; Ctrl/Alt/Win + letter become key combos so
  // Ctrl+C and friends work even though Android delivers letters as text, not key codes.
  useEffect(() => {
    const el = kbRef.current;
    if (!el) return;
    const onInput = (e: Event) => {
      const ie = e as InputEvent;
      el.value = "";
      if (ie.inputType === "deleteContentBackward") {
        send.key(VK.BACK, true);
        send.key(VK.BACK, false);
        return;
      }
      const data = ie.data;
      if (!data) return;
      const m = mods.current;
      if (m.ctrl || m.alt || m.win) {
        for (const ch of data) {
          const vk = vkForChar(ch);
          if (vk) {
            send.key(vk, true);
            send.key(vk, false);
          } else send.text(ch);
        }
      } else send.text(data);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Enter") {
        e.preventDefault();
        send.key(VK.ENTER, true);
        send.key(VK.ENTER, false);
      } else if (e.key === "Tab") {
        e.preventDefault();
        send.key(VK.TAB, true);
        send.key(VK.TAB, false);
      }
    };
    el.addEventListener("input", onInput);
    el.addEventListener("keydown", onKeyDown);
    return () => {
      el.removeEventListener("input", onInput);
      el.removeEventListener("keydown", onKeyDown);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const toggleKb = () => {
    const open = !kbOpen;
    setKbOpen(open);
    if (open) kbRef.current?.focus();
    else kbRef.current?.blur();
  };

  const toggleMod = (name: keyof typeof mods.current, vk: number) => {
    const on = !mods.current[name];
    mods.current[name] = on;
    send.key(vk, on); // hold it down / release it at the host
    forceMods((n) => n + 1);
    kbRef.current?.focus();
  };

  const tapKey = (vk: number) => {
    send.key(vk, true);
    send.key(vk, false);
    kbRef.current?.focus();
  };

  const m = mods.current;

  return (
    <div className="mv-root">
      <div className="mv-bar">
        <button className="mv-btn" onClick={onBack}>◀ Sair</button>
        {monitors.count > 1 && (
          <span className="mv-mons">
            <button className={`mv-btn mon${monitors.current === 0 ? " on" : ""}`} onClick={() => send.monitor(0)}>Todas</button>
            {Array.from({ length: monitors.count }, (_, i) => (
              <button key={i} className={`mv-btn mon${monitors.current === i + 1 ? " on" : ""}`} onClick={() => send.monitor(i + 1)}>
                {i + 1}
              </button>
            ))}
          </span>
        )}
        <span className="mv-spacer" />
        {!control && <span className="mv-badge">Só visualização</span>}
        <button className={`mv-btn${kbOpen ? " on" : ""}`} onClick={toggleKb}>⌨</button>
      </div>

      {notice && <div className="mv-notice">⚠ {notice}</div>}

      <div ref={stageRef} className="mv-stage" onContextMenu={(e) => e.preventDefault()}>
        <canvas ref={canvasRef} className="mv-canvas" />
        <div ref={dotRef} className="mv-cursor" />
        {(status || error) && <div className="mv-status">{error || status}</div>}
        {toast && <div className="mv-toast">{toast}</div>}
      </div>

      {/* off-screen input that drives the Android soft keyboard */}
      <input
        ref={kbRef}
        className="mv-hidden-input"
        autoCapitalize="off"
        autoCorrect="off"
        autoComplete="off"
        spellCheck={false}
        aria-hidden="true"
      />

      {kbOpen && (
        <div className="mv-keys">
          <button className="mv-btn" onClick={() => tapKey(VK.ESC)}>Esc</button>
          <button className="mv-btn" onClick={() => tapKey(VK.TAB)}>Tab</button>
          <button className={`mv-btn${m.ctrl ? " on" : ""}`} onClick={() => toggleMod("ctrl", VK.CTRL)}>Ctrl</button>
          <button className={`mv-btn${m.alt ? " on" : ""}`} onClick={() => toggleMod("alt", VK.ALT)}>Alt</button>
          <button className={`mv-btn${m.shift ? " on" : ""}`} onClick={() => toggleMod("shift", VK.SHIFT)}>Shift</button>
          <button className={`mv-btn${m.win ? " on" : ""}`} onClick={() => toggleMod("win", VK.WIN)}>Win</button>
          <button className="mv-btn" onClick={() => tapKey(VK.DEL)}>Del</button>
          <button className="mv-btn" onClick={() => tapKey(VK.LEFT)}>←</button>
          <button className="mv-btn" onClick={() => tapKey(VK.UP)}>↑</button>
          <button className="mv-btn" onClick={() => tapKey(VK.DOWN)}>↓</button>
          <button className="mv-btn" onClick={() => tapKey(VK.RIGHT)}>→</button>
        </div>
      )}
    </div>
  );
}
