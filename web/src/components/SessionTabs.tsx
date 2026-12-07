import { createContext, useCallback, useContext, useMemo, useRef, useState } from "react";
import type { ViewerTarget } from "../pages/ViewerPage";

/**
 * Several remote sessions at once, one tab each (like AnyDesk). Every open session
 * stays connected while another tab is shown; closing its tab disconnects it.
 */
export type OpenSession = { key: string; target: ViewerTarget; label: string };

type Ctx = {
  sessions: OpenSession[];
  active: string; // "home" or a session key
  open: (target: ViewerTarget) => void;
  close: (key: string) => void;
  activate: (key: string) => void;
  setLabel: (key: string, label: string) => void;
  /** Moves a tab to the place of another one (drag and drop, like Chrome). */
  move: (key: string, toKey: string) => void;
};

const SessionsContext = createContext<Ctx | null>(null);

const sameTarget = (a: ViewerTarget, b: ViewerTarget) =>
  (!!a.connectionId && a.connectionId === b.connectionId) ||
  (!!a.peerId && a.peerId === b.peerId) ||
  (!a.peerId && !b.peerId && !!a.host && a.host === b.host && a.port === b.port);

let counter = 0;

export function SessionsProvider({ children }: { children: React.ReactNode }) {
  const [sessions, setSessions] = useState<OpenSession[]>([]);
  const [active, setActive] = useState("home");

  const open = useCallback((target: ViewerTarget) => {
    setSessions((list) => {
      const existing = list.find((s) => sameTarget(s.target, target));
      if (existing) {
        setActive(existing.key); // already open: just show it
        return list;
      }
      counter += 1;
      const key = `s${Date.now()}_${counter}`;
      setActive(key);
      return [...list, { key, target, label: target.name || target.peerId || `${target.host}:${target.port}` }];
    });
  }, []);

  const close = useCallback((key: string) => {
    setSessions((list) => {
      const i = list.findIndex((s) => s.key === key);
      const next = list.filter((s) => s.key !== key);
      setActive((cur) => (cur !== key ? cur : next[Math.min(i, next.length - 1)]?.key || "home"));
      return next;
    });
  }, []);

  const setLabel = useCallback((key: string, label: string) => {
    setSessions((list) => list.map((s) => (s.key === key && s.label !== label ? { ...s, label } : s)));
  }, []);

  const move = useCallback((key: string, toKey: string) => {
    setSessions((list) => {
      const from = list.findIndex((s) => s.key === key);
      const to = list.findIndex((s) => s.key === toKey);
      if (from < 0 || to < 0 || from === to) return list;
      const next = [...list];
      const [item] = next.splice(from, 1);
      next.splice(to, 0, item);
      return next;
    });
  }, []);

  const value = useMemo(
    () => ({ sessions, active, open, close, activate: setActive, setLabel, move }),
    [sessions, active, open, close, setLabel, move]
  );
  return <SessionsContext.Provider value={value}>{children}</SessionsContext.Provider>;
}

export function useSessions(): Ctx {
  const ctx = useContext(SessionsContext);
  if (!ctx) throw new Error("useSessions outside SessionsProvider");
  return ctx;
}

/** Tab strip shown on the home screen and on top of every session. */
export function TabStrip() {
  const { sessions, active, activate, close, move } = useSessions();
  // Tab being dragged: the others make room as it passes over them (live, like Chrome).
  const dragging = useRef<string | null>(null);
  const [draggingKey, setDraggingKey] = useState<string | null>(null);
  return (
    <div className="sd-tabstrip" role="tablist">
      <button
        type="button"
        role="tab"
        className={`sd-tabstrip-tab home${active === "home" ? " active" : ""}`}
        onClick={() => activate("home")}
        title="Início: meus PCs, recentes e configurações"
      >
        <img src="/app-icon.png" alt="" onError={(e) => (e.currentTarget.style.display = "none")} />
        Início
      </button>
      {sessions.map((s) => (
        <div
          key={s.key}
          role="tab"
          className={`sd-tabstrip-tab${active === s.key ? " active" : ""}${draggingKey === s.key ? " dragging" : ""}`}
          draggable
          onDragStart={(e) => {
            dragging.current = s.key;
            setDraggingKey(s.key);
            e.dataTransfer.effectAllowed = "move";
            e.dataTransfer.setData("text/plain", s.label);
          }}
          onDragOver={(e) => {
            const from = dragging.current;
            if (!from) return;
            e.preventDefault();
            e.dataTransfer.dropEffect = "move";
            if (from === s.key) return;
            // Swap only after crossing the middle of the other tab (no flicker).
            const rect = e.currentTarget.getBoundingClientRect();
            const fromIdx = sessions.findIndex((x) => x.key === from);
            const toIdx = sessions.findIndex((x) => x.key === s.key);
            const pastMiddle = e.clientX > rect.left + rect.width / 2;
            if ((fromIdx < toIdx && pastMiddle) || (fromIdx > toIdx && !pastMiddle)) move(from, s.key);
          }}
          onDrop={(e) => e.preventDefault()}
          onDragEnd={() => {
            dragging.current = null;
            setDraggingKey(null);
          }}
          onClick={() => activate(s.key)}
          onAuxClick={(e) => e.button === 1 && close(s.key)}
          title={s.label}
        >
          <span className="sd-tabstrip-label">{s.label}</span>
          <button
            type="button"
            className="sd-tabstrip-close"
            title="Desconectar e fechar esta aba"
            onClick={(e) => {
              e.stopPropagation();
              close(s.key);
            }}
          >
            ×
          </button>
        </div>
      ))}
      <button
        type="button"
        className="sd-tabstrip-add"
        title="Nova conexão: escolha outro PC em Início (as sessões abertas continuam conectadas)"
        onClick={() => {
          activate("home");
          // straight to typing the next ID
          setTimeout(() => document.querySelector<HTMLInputElement>(".sd-address input")?.focus(), 0);
        }}
      >
        +
      </button>
    </div>
  );
}
