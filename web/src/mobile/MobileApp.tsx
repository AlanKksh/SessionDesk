// Entry screen for the phone app. Default: straight to a PC over Tailscale (its phone link,
// only the access password; works with the notebook server offline). Alternative: through the
// server by account + PC ID. Addresses, user and ID are remembered (never the passwords).
import { useRef, useState } from "react";
import { useSession, type ConnectParams } from "./useSession.ts";
import MobileViewer from "./MobileViewer.tsx";

const remember = (k: string, v: string) => localStorage.setItem(k, v);
const recall = (k: string) => localStorage.getItem(k) || "";

// Opened from a PC's phone link (https://pc.tailnet.ts.net:48800/): that PC is the default.
const servedByPc = location.protocol === "https:" && location.hostname.endsWith(".ts.net");

/** "pc.tailnet.ts.net:48800" (or a pasted https:// link) -> wss://pc.tailnet.ts.net:48800/direct */
function directUrl(address: string): string {
  const host = address
    .trim()
    .replace(/^(https?|wss?):\/\//, "")
    .split("/")[0];
  return `wss://${host}/direct`;
}

export default function MobileApp() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const session = useSession(canvasRef);
  const demoFromUrl = new URLSearchParams(location.search).get("demo") === "1";
  const [started, setStarted] = useState(demoFromUrl);
  const [demo, setDemo] = useState(demoFromUrl);
  const [params, setParams] = useState<ConnectParams | null>(null);

  const [mode, setMode] = useState<"direct" | "relay">((recall("sd_m_mode") as "relay") || "direct");
  const [pcAddress, setPcAddress] = useState(recall("sd_m_pc") || (servedByPc ? location.host : ""));
  const [relayUrl, setRelayUrl] = useState(recall("sd_m_relay"));
  const [user, setUser] = useState(recall("sd_m_user"));
  const [accountPassword, setAccountPassword] = useState("");
  const [peerId, setPeerId] = useState(recall("sd_m_peer"));
  const [accessPassword, setAccessPassword] = useState("");

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    remember("sd_m_mode", mode);
    remember("sd_m_pc", pcAddress.trim());
    remember("sd_m_relay", relayUrl.trim());
    remember("sd_m_user", user.trim());
    remember("sd_m_peer", peerId.trim());
    const p: ConnectParams = {
      mode,
      pcUrl: directUrl(pcAddress),
      relayUrl: relayUrl.trim(),
      user: user.trim(),
      accountPassword,
      peerId: peerId.trim(),
      accessPassword,
    };
    setParams(p);
    setStarted(true);
    document.documentElement.requestFullscreen?.().catch(() => undefined);
  };

  if (started && (params || demo)) {
    return (
      <MobileViewer
        session={session}
        canvasRef={canvasRef}
        params={params}
        demo={demo}
        onBack={() => {
          session.disconnect();
          setStarted(false);
          setDemo(false);
        }}
      />
    );
  }

  const ready =
    accessPassword &&
    (mode === "direct" ? pcAddress.trim() : relayUrl.trim() && user.trim() && accountPassword && peerId.trim());
  return (
    <form className="ml-root" onSubmit={submit}>
      <h1 className="ml-title">SessionDesk</h1>
      <p className="ml-sub">Acesse um PC pelo celular</p>
      {session.error && <div className="ml-error">{session.error}</div>}
      <div className="ml-modes">
        <button type="button" className={mode === "direct" ? "on" : ""} onClick={() => setMode("direct")}>
          Direto no PC
        </button>
        <button type="button" className={mode === "relay" ? "on" : ""} onClick={() => setMode("relay")}>
          Pelo servidor (ID)
        </button>
      </div>
      {mode === "direct" ? (
        <label className="ml-field">
          <span>Endereço do PC (link do celular)</span>
          <input
            value={pcAddress}
            onChange={(e) => setPcAddress(e.target.value)}
            placeholder="meu-pc.minha-rede.ts.net:48800"
            autoCapitalize="off"
            autoCorrect="off"
            inputMode="url"
          />
        </label>
      ) : (
        <>
          <label className="ml-field">
            <span>Servidor (Tailscale)</span>
            <input
              value={relayUrl}
              onChange={(e) => setRelayUrl(e.target.value)}
              placeholder="wss://meu-pc.minha-rede.ts.net"
              autoCapitalize="off"
              autoCorrect="off"
              inputMode="url"
            />
          </label>
          <label className="ml-field">
            <span>Usuário da conta</span>
            <input value={user} onChange={(e) => setUser(e.target.value)} autoCapitalize="off" autoCorrect="off" />
          </label>
          <label className="ml-field">
            <span>Senha da conta</span>
            <input type="password" value={accountPassword} onChange={(e) => setAccountPassword(e.target.value)} />
          </label>
          <label className="ml-field">
            <span>ID do PC</span>
            <input
              value={peerId}
              onChange={(e) => setPeerId(e.target.value)}
              autoCapitalize="off"
              autoCorrect="off"
              inputMode="numeric"
            />
          </label>
        </>
      )}
      <label className="ml-field">
        <span>Senha da sessão (do PC)</span>
        <input type="password" value={accessPassword} onChange={(e) => setAccessPassword(e.target.value)} />
      </label>
      <button className="ml-connect" type="submit" disabled={!ready}>
        Conectar
      </button>
      <button
        className="ml-demo"
        type="button"
        onClick={() => {
          setDemo(true);
          setStarted(true);
        }}
      >
        Ver demonstração (sem conectar)
      </button>
    </form>
  );
}
