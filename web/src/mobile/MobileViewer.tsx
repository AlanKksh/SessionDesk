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
  onBack,
}: {
  session: ReturnType<typeof useSession>;
  canvasRef: React.RefObject<HTMLCanvasElement | null>;
  params: ConnectParams;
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
      session.send.move(x, y);
    });
  };

  const clickAt = (button: number) => {
    const [x, y] = curPx();
    session.send.move(x, y);
    session.send.click(button, true, x, y);
    session.send.click(button, false, x, y);
  };

  // Connect once the canvas is mounted (so SCREEN_INFO can size it without a race).
  useEffect(() => {
    session.connect(params);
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
          session.send.click(0, true, x, y);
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
          session.send.wheel(-120); // finger down = scroll content down
          scrollAcc -= 18;
        }
        while (scrollAcc <= -18) {
          session.send.wheel(120);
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
        session.send.click(0, false, x, y);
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
        session.send.key(VK.BACK, true);
        session.send.key(VK.BACK, false);
        return;
      }
      const data = ie.data;
      if (!data) return;
      const m = mods.current;
      if (m.ctrl || m.alt || m.win) {
        for (const ch of data) {
          const vk = vkForChar(ch);
          if (vk) {
            session.send.key(vk, true);
            session.send.key(vk, false);
          } else session.send.text(ch);
        }
      } else session.send.text(data);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Enter") {
        e.preventDefault();
        session.send.key(VK.ENTER, true);
        session.send.key(VK.ENTER, false);
      } else if (e.key === "Tab") {
        e.preventDefault();
        session.send.key(VK.TAB, true);
        session.send.key(VK.TAB, false);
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
    session.send.key(vk, on); // hold it down / release it at the host
    forceMods((n) => n + 1);
    kbRef.current?.focus();
  };

  const tapKey = (vk: number) => {
    session.send.key(vk, true);
    session.send.key(vk, false);
    kbRef.current?.focus();
  };

  const m = mods.current;
  const { monitors } = session;

  return (
    <div className="mv-root">
      <div className="mv-bar">
        <button className="mv-btn" onClick={onBack}>◀ Sair</button>
        {monitors.count > 1 && (
          <span className="mv-mons">
            <button className={`mv-btn mon${monitors.current === 0 ? " on" : ""}`} onClick={() => session.send.monitor(0)}>Todas</button>
            {Array.from({ length: monitors.count }, (_, i) => (
              <button key={i} className={`mv-btn mon${monitors.current === i + 1 ? " on" : ""}`} onClick={() => session.send.monitor(i + 1)}>
                {i + 1}
              </button>
            ))}
          </span>
        )}
        <span className="mv-spacer" />
        {!session.control && <span className="mv-badge">Só visualização</span>}
        <button className={`mv-btn${kbOpen ? " on" : ""}`} onClick={toggleKb}>⌨</button>
      </div>

      {session.notice && <div className="mv-notice">⚠ {session.notice}</div>}

      <div ref={stageRef} className="mv-stage" onContextMenu={(e) => e.preventDefault()}>
        <canvas ref={canvasRef} className="mv-canvas" />
        <div ref={dotRef} className="mv-cursor" />
        {(session.status || session.error) && (
          <div className="mv-status">{session.error || session.status}</div>
        )}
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
