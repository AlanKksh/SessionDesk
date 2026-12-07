import { useState } from "react";
import { api, DeviceInfo } from "../api/client";

/**
 * Profile of the person who installed SessionDesk in this Windows user.
 * First run: full screen, required. Later: opened from "Meu perfil".
 * The name/role are shown to the PCs this person connects to, and to visitors.
 */
export default function ProfileSetup({
  device,
  onDone,
  onCancel,
}: {
  device: DeviceInfo;
  onDone: () => void;
  onCancel?: () => void;
}) {
  const first = !device.profileDone;
  const minPw = device.account?.minAccessPassword ?? 8;
  const [name, setName] = useState(device.profileDone ? device.profileName || "" : "");
  const [role, setRole] = useState(device.profileRole || "");
  const [contact, setContact] = useState(device.profileContact || "");
  const [sessionName, setSessionName] = useState(device.displayName || "");
  const [password, setPassword] = useState("");
  const [password2, setPassword2] = useState("");
  const [show, setShow] = useState(false);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    if (name.trim().length < 2) return setError("Informe seu nome.");
    if (first || password) {
      if (password.length < minPw) return setError(`A senha de acesso precisa ter pelo menos ${minPw} caracteres.`);
      if (password !== password2) return setError("As duas senhas não são iguais.");
    }
    setSaving(true);
    try {
      await api.saveProfile({ name, role, contact, sessionName, password });
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erro ao salvar");
    } finally {
      setSaving(false);
    }
  };

  const form = (
    <form className="sd-profile-card" onSubmit={submit} onClick={(e) => e.stopPropagation()}>
      <div className="sd-profile-head">
        <img src="/app-icon.png" alt="" onError={(e) => (e.currentTarget.style.display = "none")} />
        <div>
          <h2>{first ? "Bem-vindo ao SessionDesk" : "Meu perfil"}</h2>
          <p className="sd-muted">
            {first
              ? "Crie seu perfil. Ele identifica você quando acessar outros PCs, e protege o acesso a esta sessão do Windows."
              : "Seu nome e setor aparecem para quem você acessar e para quem acessar você."}
          </p>
        </div>
      </div>

      <div className="sd-profile-id">
        Seu ID nesta sessão: <strong>{device.idFormatted}</strong>
      </div>

      <div className="ad-form-row">
        <label>Seu nome *</label>
        <input className="ad-input" value={name} onChange={(e) => setName(e.target.value)} autoFocus placeholder="Ex.: Maria Souza" />
      </div>
      <div className="sd-profile-grid">
        <div className="ad-form-row">
          <label>Setor / função</label>
          <input className="ad-input" value={role} onChange={(e) => setRole(e.target.value)} placeholder="Ex.: Financeiro" />
        </div>
        <div className="ad-form-row">
          <label>Contato (opcional)</label>
          <input className="ad-input" value={contact} onChange={(e) => setContact(e.target.value)} placeholder="Telefone ou e-mail" />
        </div>
      </div>
      <div className="ad-form-row">
        <label>Nome desta sessão / PC</label>
        <input className="ad-input" value={sessionName} onChange={(e) => setSessionName(e.target.value)} placeholder="Ex.: Notebook — usuário 3" />
      </div>

      <h3 className="sd-profile-sub">{first ? "Senha de acesso a esta sessão *" : "Trocar senha de acesso (deixe vazio para manter)"}</h3>
      <p className="sd-muted">
        Quem quiser acessar esta sessão do Windows vai precisar do seu ID <b>e</b> desta senha. Mínimo {minPw} caracteres.
      </p>
      <div className="sd-profile-grid">
        <div className="ad-form-row">
          <label>Senha</label>
          <input className="ad-input" type={show ? "text" : "password"} value={password} onChange={(e) => setPassword(e.target.value)} />
        </div>
        <div className="ad-form-row">
          <label>Repita a senha</label>
          <input className="ad-input" type={show ? "text" : "password"} value={password2} onChange={(e) => setPassword2(e.target.value)} />
        </div>
      </div>
      <label className="ad-check">
        <input type="checkbox" checked={show} onChange={(e) => setShow(e.target.checked)} />
        Mostrar senha
      </label>

      {error && <p className="sd-error">{error}</p>}
      <div style={{ display: "flex", gap: 8, marginTop: 14 }}>
        <button type="submit" className="ad-btn" disabled={saving}>
          {first ? "Criar perfil e começar" : "Salvar"}
        </button>
        {onCancel && (
          <button type="button" className="ad-btn secondary" onClick={onCancel}>
            Cancelar
          </button>
        )}
      </div>
    </form>
  );

  return first ? (
    <div className="sd-profile-page">{form}</div>
  ) : (
    <div className="ad-modal-backdrop" onClick={onCancel}>
      {form}
    </div>
  );
}
