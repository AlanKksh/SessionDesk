import { InputDialog } from "./PcDialogs";
import { useEffect, useState } from "react";
import { api, type AdminAccess } from "../api/client";

type Props = {
  open: boolean;
  onClose: () => void;
  onSaved: () => void;
};

export default function SettingsModal({ open, onClose, onSaved }: Props) {
  const [displayName, setDisplayName] = useState("");
  const [operatorName, setOperatorName] = useState("");
  const [port, setPort] = useState(47800);
  const [password, setPassword] = useState("");
  const [allowIncoming, setAllowIncoming] = useState(true);
  const [unattended, setUnattended] = useState(true);
  const [autostart, setAutostart] = useState(false);
  const [relayServer, setRelayServer] = useState("");
  const [allowDirect, setAllowDirect] = useState(false);
  const [agentOn, setAgentOn] = useState(false);
  const [adminOn, setAdminOn] = useState(false);
  const [savedAdmin, setSavedAdmin] = useState(false);
  const [admin, setAdmin] = useState<AdminAccess | null>(null);
  const [adminMsg, setAdminMsg] = useState("");
  const [agentInfo, setAgentInfo] = useState<{ pipe: string; hotkey: string; error: string } | null>(null);
  const [minPw, setMinPw] = useState(8);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [idDialog, setIdDialog] = useState(false);

  useEffect(() => {
    if (!open) return;
    api.configWithPassword().then((c) => {
      setDisplayName(c.device.displayName);
      setMinPw(c.device.account?.minAccessPassword ?? 8);
      setOperatorName(c.device.operatorName || c.device.displayName);
      setPort(c.device.port);
      setPassword(c.password);
      setAllowIncoming(c.device.allowIncoming);
      setUnattended(c.device.unattendedAccess);
      setAutostart(c.device.autostart);
      setRelayServer(c.device.relayServer || "");
      setAllowDirect(!!c.device.allowDirect);
      setAgentOn(!!c.device.agent?.enabled);
      setAdminOn(!!c.device.adminAccess);
      setSavedAdmin(!!c.device.adminAccess);
      setAgentInfo(c.device.agent || null);
    });
  }, [open]);

  // Service state: refreshed while the window is open (installing takes a few seconds).
  useEffect(() => {
    if (!open) return;
    let alive = true;
    const load = () =>
      api
        .adminAccess()
        .then((a) => alive && setAdmin(a))
        .catch(() => undefined);
    load();
    const t = window.setInterval(load, 2000);
    return () => {
      alive = false;
      window.clearInterval(t);
    };
  }, [open]);

  if (!open) return null;

  const installAdmin = async () => {
    setAdminMsg("Confirme na janela do Windows (pede a senha de um administrador deste PC)...");
    try {
      await api.installAdminAccess();
      setAdminMsg("Instalando... leva alguns segundos.");
    } catch (e) {
      setAdminMsg(e instanceof Error ? e.message : "Instalação cancelada.");
    }
  };

  const adminState = !admin
    ? ""
    : !admin.installed
      ? "Ainda não instalado neste PC: precisa da senha de um administrador do Windows uma única vez."
      : !admin.agentRunning
        ? "Instalado. Iniciando o serviço nesta sessão..."
        : adminOn && admin.active
          ? "Ativo: quem conecta com controle pode usar janelas de administrador, o UAC e a tela de bloqueio."
          : adminOn && !savedAdmin
            ? "Instalado. Clique em Salvar para ligar nesta conta."
            : adminOn
              ? "Ligado. Passa a valer quando alguém conectar (feche e abra a aba da sessão se já estava conectado)."
              : "Serviço instalado. Marque a opção e clique em Salvar para usar nesta conta.";

  const save = async () => {
    setError("");
    if (password.trim().length < minPw) {
      setError(`A senha de acesso precisa ter pelo menos ${minPw} caracteres.`);
      return;
    }
    try {
      await api.updateConfig({
      displayName,
      operatorName,
      listenPort: port,
      password,
      allowIncoming,
      unattendedAccess: unattended,
      autostart,
      relayServer,
      allowDirect,
      agentEnabled: agentOn,
      adminAccess: adminOn,
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Erro ao salvar");
      return;
    }
    onSaved();
    onClose();
  };

  const changeId = async (pw: string) => {
    setError("");
    try {
      const d = await api.changeId(pw);
      setIdDialog(false);
      setInfo(`ID trocado. Novo ID: ${d.idFormatted}`);
      onSaved();
    } catch (e) {
      setIdDialog(false);
      setError(e instanceof Error ? e.message : "Não foi possível trocar o ID");
    }
  };

  return (
    <div className="ad-modal-backdrop" onClick={onClose}>
      <div className="ad-modal" onClick={(e) => e.stopPropagation()}>
        <h2>Configuração desta sessão Windows</h2>
        <div className="ad-form-row">
          <label>Nome desta sessão Windows</label>
          <input className="ad-input" value={displayName} onChange={(e) => setDisplayName(e.target.value)} />
        </div>
        <div className="ad-form-row">
          <label>Seu nome ao conectar em outro PC</label>
          <input className="ad-input" value={operatorName} onChange={(e) => setOperatorName(e.target.value)} />
        </div>
        <div className="ad-form-row">
          <label>Porta exclusiva deste usuário</label>
          <input
            className="ad-input"
            type="number"
            value={port}
            onChange={(e) => setPort(Number(e.target.value))}
          />
        </div>
        <div className="ad-form-row">
          <label>Senha de acesso a esta sessão (mín. {minPw} caracteres — você define, e quem conecta precisa dela)</label>
          <input
            className="ad-input"
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </div>
        <div className="ad-form-row">
          <label>Servidor de passagem (ex.: 123.45.67.89:21116)</label>
          <input
            className="ad-input"
            placeholder="endereço do servidor (fornecido pelo administrador)"
            value={relayServer}
            onChange={(e) => setRelayServer(e.target.value)}
          />
        </div>
        <label className="ad-check">
          <input type="checkbox" checked={allowIncoming} onChange={(e) => setAllowIncoming(e.target.checked)} />
          Programa aberto para conexões
        </label>
        <label className="ad-check">
          <input type="checkbox" checked={unattended} onChange={(e) => setUnattended(e.target.checked)} />
          Acesso remoto com senha (estilo AnyDesk)
        </label>
        <label className="ad-check">
          <input type="checkbox" checked={allowDirect} onChange={(e) => setAllowDirect(e.target.checked)} />
          Aceitar conexão direta por IP:porta e pelo celular via Tailscale (menos seguro: não exige conta, só a senha de acesso)
        </label>
        <label className="ad-check">
          <input type="checkbox" checked={autostart} onChange={(e) => setAutostart(e.target.checked)} />
          Iniciar automaticamente com o Windows neste usuário
        </label>
        <label className="ad-check">
          <input type="checkbox" checked={adminOn} onChange={(e) => setAdminOn(e.target.checked)} />
          Permitir acesso de administrador (janelas de administrador, confirmação do UAC e tela de bloqueio)
        </label>
        {(adminOn || admin?.installed) && admin && (
          <div style={{ color: "#aaa", fontSize: 12, margin: "2px 0 8px 26px", lineHeight: 1.5 }}>
            {adminState}
            {adminMsg && (
              <>
                <br />
                {adminMsg}
              </>
            )}
            {!admin.installed && admin.canInstall && (
              <div style={{ marginTop: 6 }}>
                <button type="button" className="ad-btn secondary" onClick={installAdmin}>
                  Instalar no PC (administrador)
                </button>
              </div>
            )}
          </div>
        )}
        <label className="ad-check">
          <input type="checkbox" checked={agentOn} onChange={(e) => setAgentOn(e.target.checked)} />
          Permitir que um assistente neste PC use as sessões abertas em segundo plano
        </label>
        {agentOn && agentInfo && (
          <p style={{ color: "#aaa", fontSize: 12, margin: "2px 0 8px 26px", lineHeight: 1.5 }}>
            Canal local (só este usuário do Windows, sem porta de rede): <code>{agentInfo.pipe}</code>
            <br />
            Desligar na hora: <b>{agentInfo.hotkey}</b>
            {agentInfo.error && (
              <>
                <br />
                <span style={{ color: "#ff6b6b" }}>{agentInfo.error}</span>
              </>
            )}
          </p>
        )}
        {error && <p style={{ color: "#ff6b6b", fontSize: 13 }}>{error}</p>}
        {info && <p className="sd-ok" style={{ fontSize: 13 }}>{info}</p>}
        <div style={{ display: "flex", gap: 8, marginTop: 16 }}>
          <button type="button" className="ad-btn" onClick={save}>
            Salvar
          </button>
          <button type="button" className="ad-btn secondary" onClick={() => setIdDialog(true)}>
            Trocar ID
          </button>
          <button type="button" className="ad-btn secondary" onClick={onClose}>
            Cancelar
          </button>
        </div>
      </div>
      {idDialog && (
        <div onClick={(e) => e.stopPropagation()}>
          <InputDialog
            title="Trocar o ID desta sessão"
            label="Senha de troca de ID (definida pelo administrador). Quem tiver o ID antigo salvo não vai mais encontrar este PC."
            password
            extra={() => null}
            confirmText="Trocar ID"
            onCancel={() => setIdDialog(false)}
            onConfirm={(pw) => changeId(pw)}
          />
        </div>
      )}
    </div>
  );
}