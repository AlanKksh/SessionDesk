import { useState } from "react";
import { api, DeviceInfo } from "../api/client";

/**
 * Login with the account the administrator created on our server.
 * Without it the program cannot be reached by ID nor connect to anyone.
 */
export function LoginScreen({
  device,
  onDone,
  onSkip,
}: {
  device: DeviceInfo;
  onDone: () => void;
  onSkip?: () => void;
}) {
  const acc = device.account;
  const [user, setUser] = useState(acc?.user || "");
  const [password, setPassword] = useState("");
  const [server, setServer] = useState(acc?.server || device.relayServer || "");
  // The address normally comes built into the program (server_config.DEFAULT_RELAY):
  // the login asks only for user and password. This field is a one-time setup
  // for a program built before the server address was known.
  const [showServer, setShowServer] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    // Password may be empty: fixed accounts of notebook users can have no password.
    if (!user.trim()) return setError("Informe o usuário.");
    if (!server.trim()) {
      setShowServer(true);
      return setError("Este programa ainda não conhece o servidor. Informe o endereço uma única vez.");
    }
    setBusy(true);
    try {
      await api.login(user.trim(), password, server.trim());
      setPassword("");
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erro ao entrar");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="sd-profile-page">
      <form className="sd-profile-card sd-login-card" onSubmit={submit}>
        <div className="sd-profile-head">
          <img src="/app-icon.png" alt="" onError={(e) => (e.currentTarget.style.display = "none")} />
          <div>
            <h2>Entrar no SessionDesk</h2>
            <p className="sd-muted">Use o usuário e a senha que o administrador criou para você.</p>
          </div>
        </div>
        <div className="ad-form-row">
          <label>Usuário</label>
          <input className="ad-input" value={user} onChange={(e) => setUser(e.target.value)} autoFocus autoComplete="username" />
        </div>
        <div className="ad-form-row">
          <label>Senha</label>
          <input
            className="ad-input"
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
          />
        </div>
        {showServer && (
          <div className="ad-form-row">
            <label>Endereço do servidor (só na primeira vez)</label>
            <input className="ad-input" value={server} onChange={(e) => setServer(e.target.value)} placeholder="Ex.: 100.64.0.1:21116" />
          </div>
        )}
        {error && <p className="sd-error">{error}</p>}
        <button type="submit" className="ad-btn" disabled={busy} style={{ marginTop: 14, width: "100%" }}>
          {busy ? "Entrando..." : "Entrar"}
        </button>
        {onSkip && (
          <button type="button" className="ad-btn secondary" onClick={onSkip} style={{ marginTop: 8, width: "100%" }}>
            Usar sem conta (só conexão direta por IP:porta)
          </button>
        )}
        <p className="sd-muted sd-small" style={{ marginTop: 12 }}>
          Esqueceu a senha? Peça ao administrador para redefinir. Ele não consegue ver a sua senha.
        </p>
        {!showServer && (
          <button type="button" className="sd-link sd-small sd-login-server" onClick={() => setShowServer(true)}>
            Configurar servidor
          </button>
        )}
      </form>
    </div>
  );
}

/** First login (or after a reset): the default password must be replaced by one only this person knows. */
export function ChangePasswordScreen({ device, onDone }: { device: DeviceInfo; onDone: () => void }) {
  const [old, setOld] = useState("");
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [show, setShow] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    if (pw.length < 8) return setError("A nova senha precisa ter pelo menos 8 caracteres.");
    if (pw !== pw2) return setError("As duas senhas não são iguais.");
    if (pw === old) return setError("A nova senha precisa ser diferente da senha padrão.");
    setBusy(true);
    try {
      await api.changeAccountPassword(old, pw);
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erro ao trocar a senha");
    } finally {
      setBusy(false);
    }
  };

  const leave = async () => {
    await api.logout().catch(() => undefined);
    onDone();
  };

  return (
    <div className="sd-profile-page">
      <form className="sd-profile-card sd-login-card" onSubmit={submit}>
        <div className="sd-profile-head">
          <img src="/app-icon.png" alt="" onError={(e) => (e.currentTarget.style.display = "none")} />
          <div>
            <h2>Crie sua senha</h2>
            <p className="sd-muted">
              Olá, <b>{device.account?.name || device.account?.user}</b>. Você entrou com a senha padrão. Crie agora uma
              senha nova que só você vai saber (nem o administrador terá acesso a ela).
            </p>
          </div>
        </div>
        <div className="ad-form-row">
          <label>Senha padrão (recebida do administrador)</label>
          <input className="ad-input" type={show ? "text" : "password"} value={old} onChange={(e) => setOld(e.target.value)} autoFocus />
        </div>
        <div className="ad-form-row">
          <label>Nova senha (mínimo 8 caracteres)</label>
          <input className="ad-input" type={show ? "text" : "password"} value={pw} onChange={(e) => setPw(e.target.value)} autoComplete="new-password" />
        </div>
        <div className="ad-form-row">
          <label>Repita a nova senha</label>
          <input className="ad-input" type={show ? "text" : "password"} value={pw2} onChange={(e) => setPw2(e.target.value)} autoComplete="new-password" />
        </div>
        <label className="ad-check">
          <input type="checkbox" checked={show} onChange={(e) => setShow(e.target.checked)} />
          Mostrar senhas
        </label>
        {error && <p className="sd-error">{error}</p>}
        <div style={{ display: "flex", gap: 8, marginTop: 14 }}>
          <button type="submit" className="ad-btn" disabled={busy}>
            {busy ? "Salvando..." : "Salvar nova senha"}
          </button>
          <button type="button" className="ad-btn secondary" onClick={leave}>
            Sair
          </button>
        </div>
      </form>
    </div>
  );
}
