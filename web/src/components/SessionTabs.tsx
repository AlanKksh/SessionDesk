import { createContext, useCallback, useContext, useMemo, useState } from "react";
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

  const value = useMemo(
    () => ({ sessions, active, open, close, activate: setActive, setLabel }),
    [sessions, active, open, close, setLabel]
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
  const { sessions, active, activate, close } = useSessions();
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
          className={`sd-tabstrip-tab${active === s.key ? " active" : ""}`}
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
