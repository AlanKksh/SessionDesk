// Entry screen for the phone app: log in to the SessionDesk account and connect to a PC by
// its ID + session password, then hand off to MobileViewer. The relay address, user and PC ID
// are remembered (never the passwords).
import { useRef, useState } from "react";
import { useSession, type ConnectParams } from "./useSession.ts";
import MobileViewer from "./MobileViewer.tsx";

const remember = (k: string, v: string) => localStorage.setItem(k, v);
const recall = (k: string) => localStorage.getItem(k) || "";

export default function MobileApp() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const session = useSession(canvasRef);
  const [started, setStarted] = useState(false);
  const [params, setParams] = useState<ConnectParams | null>(null);

  const [relayUrl, setRelayUrl] = useState(recall("sd_m_relay"));
  const [user, setUser] = useState(recall("sd_m_user"));
  const [accountPassword, setAccountPassword] = useState("");
  const [peerId, setPeerId] = useState(recall("sd_m_peer"));
  const [accessPassword, setAccessPassword] = useState("");

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    remember("sd_m_relay", relayUrl.trim());
    remember("sd_m_user", user.trim());
    remember("sd_m_peer", peerId.trim());
    const p: ConnectParams = {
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

  if (started && params) {
    return (
      <MobileViewer
        session={session}
        canvasRef={canvasRef}
        params={params}
        onBack={() => {
          session.disconnect();
          setStarted(false);
        }}
      />
    );
  }

  const ready = relayUrl.trim() && user.trim() && accountPassword && peerId.trim() && accessPassword;
  return (
    <form className="ml-root" onSubmit={submit}>
      <h1 className="ml-title">SessionDesk</h1>
      <p className="ml-sub">Acesse um PC pelo celular</p>
      {session.error && <div className="ml-error">{session.error}</div>}
      <label className="ml-field">
        <span>Servidor (Tailscale)</span>
        <input value={relayUrl} onChange={(e) => setRelayUrl(e.target.value)} placeholder="wss://meu-pc.minha-rede.ts.net" autoCapitalize="off" autoCorrect="off" inputMode="url" />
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
        <input value={peerId} onChange={(e) => setPeerId(e.target.value)} autoCapitalize="off" autoCorrect="off" inputMode="numeric" />
      </label>
      <label className="ml-field">
        <span>Senha da sessão (do PC)</span>
        <input type="password" value={accessPassword} onChange={(e) => setAccessPassword(e.target.value)} />
      </label>
      <button className="ml-connect" type="submit" disabled={!ready}>Conectar</button>
    </form>
  );
}
