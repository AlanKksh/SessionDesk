import { TabStrip, useSessions } from "../components/SessionTabs";
import { useCallback, useEffect, useState } from "react";
import { api, DeviceInfo, RecentSession, Resolved, SavedConnection, UpdateInfo } from "../api/client";
import ProfileSetup from "../components/ProfileSetup";
import AdminUsersPanel from "../components/AdminUsersPanel";
import { ChangePasswordScreen, LoginScreen } from "../components/AccountGate";
import { CardMenu, ConfirmDialog, InputDialog, MoveToFolderDialog, PcDialogState } from "../components/PcDialogs";
import SettingsModal from "../components/SettingsModal";
import UpdateButton from "../components/UpdateButton";
import VisitorsPanel from "../components/VisitorsPanel";
import { thumbGradient } from "../utils/thumb";
import type { ViewerTarget } from "./ViewerPage";

const TABS = ["Início", "Recentes", "Favoritos", "Visitantes", "Usuários"] as const;

function ago(iso: string) {
  const d = new Date(iso).getTime();
  if (isNaN(d)) return "";
  const m = Math.round((Date.now() - d) / 60000);
  if (m < 1) return "agora há pouco";
  if (m < 60) return `há ${m} min`;
  const h = Math.round(m / 60);
  if (h < 24) return `há ${h} h`;
  return new Date(iso).toLocaleDateString("pt-BR");
}
type Tab = (typeof TABS)[number];

type PendingConnect = { resolved: Resolved; label: string };

export default function HomePage() {
  const sessionsCtx = useSessions();
  const [tab, setTab] = useState<Tab>("Início");
  const [device, setDevice] = useState<DeviceInfo | null>(null);
  // Direct IP:porta never needed an account; this lets the app open while the server is offline.
  const [noAccount, setNoAccount] = useState(false);
  const [connections, setConnections] = useState<SavedConnection[]>([]);
  const [update, setUpdate] = useState<UpdateInfo | null>(null);
  const [target, setTarget] = useState("");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [addOpen, setAddOpen] = useState(false);
  const [dialog, setDialog] = useState<PcDialogState>(null);
  const [pending, setPending] = useState<PendingConnect | null>(null);
  const [toast, setToast] = useState("");
  const [recent, setRecent] = useState<RecentSession[]>([]);
  const [profileOpen, setProfileOpen] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const [d, list, rec] = await Promise.all([api.device(), api.connections(), api.recent()]);
      setDevice(d);
      setConnections(list);
      setRecent(rec);
    } catch {
      /* server restarting */
    }
  }, []);

  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, 5000);
    return () => clearInterval(timer);
  }, [refresh]);

  useEffect(() => {
    api.update().then(setUpdate).catch(() => undefined);
    const t = setInterval(() => api.update().then(setUpdate).catch(() => undefined), 30000);
    return () => clearInterval(t);
  }, []);

  const flash = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(""), 2500);
  };

  const openViewer = (state: ViewerTarget) => sessionsCtx.open(state);

  const connectSaved = (c: SavedConnection) => {
    if (c.hasPassword) {
      openViewer({ host: c.host, port: c.port, password: "", connectionId: c.id, name: c.name, peerId: c.peerId });
    } else {
      setDialog({ kind: "connect", pc: c });
    }
  };

  // Top bar: type an ID (or IP:porta) and connect, like AnyDesk.
  const connectFromBar = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const value = target.trim();
    if (!value) return;
    const r = await api.resolve(value);
    if (r.error === "id_not_saved") {
      flash("Configure o servidor de passagem para conectar só pelo ID (ou use IP:porta).");
      return;
    }
    if (r.error) return;
    const saved = connections.find((c) => c.id === r.connectionId);
    if (saved) {
      connectSaved(saved);
      return;
    }
    setPending({ resolved: r, label: r.name || value });
  };

  // New PC: it always shows up in "Recentes"; it goes to "Meus PCs" if the
  // person ticks "Lembrar senha".
  const confirmPending = async (pwd: string, remember: boolean) => {
    if (!pending) return;
    const r = pending.resolved;
    setPending(null);
    setTarget("");
    if (!remember) {
      openViewer({ host: r.host || "", port: r.port || 0, password: pwd, name: r.name, peerId: r.peerId });
      return;
    }
    const created = await api.createConnection({
      name: r.name || pending.label,
      host: r.host || "",
      port: r.port || 0,
      peerId: r.peerId || "",
      password: remember ? pwd : "",
    });
    refresh();
    openViewer({
      host: created.host,
      port: created.port,
      password: remember ? "" : pwd,
      connectionId: created.id,
      name: created.name,
      peerId: created.peerId,
    });
  };

  const copy = async (text: string, msg: string) => {
    try {
      await navigator.clipboard.writeText(text);
      flash(msg);
    } catch {
      flash(text);
    }
  };

  const invite = () => {
    if (!device) return;
    copy(
      `Acesse meu PC pelo SessionDesk.\nID: ${device.idFormatted}\nA senha eu te passo separadamente.`,
      "Convite copiado — cole no WhatsApp/e-mail. Envie a senha separadamente."
    );
  };

  const toggleFavorite = async (c: SavedConnection) => {
    await api.updateConnection(c.id, { favorite: !c.favorite });
    refresh();
  };

  const toggleAutostart = async () => {
    if (!device) return;
    await api.updateConfig({ autostart: !device.autostart });
    refresh();
  };

  const visible = tab === "Favoritos" ? connections.filter((c) => c.favorite) : connections;

  // ---- folders in "Meus PCs" ----
  const folders = Array.from(new Set(connections.map((c) => c.group || "").filter(Boolean))).sort((x, y) =>
    x.localeCompare(y, "pt-BR")
  );
  const [collapsed, setCollapsed] = useState<string[]>(() => {
    try {
      return JSON.parse(localStorage.getItem("sd_folders_closed") || "[]");
    } catch {
      return [];
    }
  });
  const toggleFolder = (f: string) => {
    setCollapsed((cur) => {
      const next = cur.includes(f) ? cur.filter((x) => x !== f) : [...cur, f];
      localStorage.setItem("sd_folders_closed", JSON.stringify(next));
      return next;
    });
  };
  const [dragOver, setDragOver] = useState<string | null>(null);
  const moveTo = async (id: string, folder: string) => {
    const pc = connections.find((c) => c.id === id);
    if (!pc || (pc.group || "") === folder) return;
    await api.updateConnection(id, { group: folder });
    flash(folder ? `"${pc.name}" movido para a pasta ${folder}` : `"${pc.name}" tirado da pasta`);
    refresh();
  };
  // Drop a PC card on a folder (or on "Sem pasta").
  const dropTo = (folder: string) => ({
    onDragOver: (e: React.DragEvent) => {
      if (!e.dataTransfer.types.includes("application/x-sd-pc")) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      if (dragOver !== folder) setDragOver(folder);
    },
    onDragLeave: (e: React.DragEvent) => {
      if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragOver(null);
    },
    onDrop: (e: React.DragEvent) => {
      e.preventDefault();
      setDragOver(null);
      const id = e.dataTransfer.getData("application/x-sd-pc");
      if (id) void moveTo(id, folder);
    },
  });
  const renderCard = (c: SavedConnection) => (
                  <article
                    key={c.id}
                    className="sd-pc"
                    onDoubleClick={() => connectSaved(c)}
                    title="Dois cliques para conectar · arraste para uma pasta"
                    draggable
                    onDragStart={(e) => {
                      e.dataTransfer.setData("application/x-sd-pc", c.id);
                      e.dataTransfer.effectAllowed = "move";
                    }}
                  >
                    <div
                      className="sd-pc-thumb"
                      style={{
                        backgroundImage: c.thumb
                          ? `url(/api/connections/${c.id}/thumb?v=${c.thumb})`
                          : thumbGradient(c.name),
                      }}
                    />
                    <span className={`sd-pc-dot ${c.online ? "online" : "offline"}`} title={c.online ? "Online" : "Offline"} />
                    <button
                      type="button"
                      className={`sd-pc-star${c.favorite ? " on" : ""}`}
                      title="Favorito"
                      onClick={(e) => {
                        e.stopPropagation();
                        toggleFavorite(c);
                      }}
                      onDoubleClick={(e) => e.stopPropagation()}
                    >
                      {c.favorite ? "★" : "☆"}
                    </button>
                    <div className="sd-pc-footer">
                      <span className="sd-pc-monitor">🖥</span>
                      <div className="sd-pc-text" onClick={() => connectSaved(c)}>
                        <strong>{c.name}</strong>
                        <span>
                          {c.peerIdFormatted || `${c.host}:${c.port}`}
                          {c.route === "servidor" ? "" : " · direto"}
                        </span>
                      </div>
                      <CardMenu
                        onRename={() => setDialog({ kind: "rename", pc: c })}
                        onPassword={() => setDialog({ kind: "password", pc: c })}
                        onMove={() => setDialog({ kind: "move", pc: c })}
                        onDelete={() => setDialog({ kind: "delete", pc: c })}
                      />
                    </div>
                  </article>
  );

  const connectRecent = (r: RecentSession) => {
    const saved = connections.find((c) => c.id === r.savedId);
    if (saved) return connectSaved(saved);
    setPending({
      resolved: { host: r.host, port: r.port, peerId: r.peerId, name: r.name },
      label: r.name || r.peerIdFormatted || r.key,
    });
  };

  const saveRecent = async (r: RecentSession) => {
    await api.createConnection({ name: r.name, host: r.host, port: r.port, peerId: r.peerId });
    flash(`"${r.name}" salvo em Meus PCs`);
    refresh();
  };

  // The update notice also shows before login, so an old version never blocks anyone.
  const gateBanner = update?.available ? (
    <div className="sd-update-banner sd-update-float">
      Nova versão {update.latest} disponível.
      <UpdateButton autoCheck={false} />
    </div>
  ) : null;

  // Order: account login (created by the admin) -> own password -> profile -> home.
  if (device && device.account && !device.account.loggedIn && !noAccount) {
    return (
      <>
        {gateBanner}
        <LoginScreen device={device} onDone={refresh} onSkip={() => setNoAccount(true)} />
      </>
    );
  }
  if (device?.account?.mustChange) {
    return (
      <>
        {gateBanner}
        <ChangePasswordScreen device={device} onDone={refresh} />
      </>
    );
  }
  // First run in this Windows user: create the profile before anything else.
  if (device && !device.profileDone) {
    return (
      <>
        {gateBanner}
        <ProfileSetup device={device} onDone={refresh} />
      </>
    );
  }

  return (
    <div className="sd-app">
      <TabStrip />
      {/* ---------- top bar ---------- */}
      <div className="sd-topbar">
        <div className="sd-brand">
          <img src="/app-icon.png" alt="" onError={(e) => (e.currentTarget.style.display = "none")} />
          SessionDesk
        </div>
        <form className="sd-address" onSubmit={connectFromBar}>
          <span className={`sd-dot ${device?.relayOnline || !device?.relayServer ? "ok" : "warn"}`} />
          <input
            placeholder="Digite o ID remoto (ou IP:porta)"
            value={target}
            onChange={(e) => setTarget(e.target.value)}
          />
          <button type="submit" className="sd-icon-btn" title="Conectar">
            →
          </button>
        </form>
        <button type="button" className="sd-icon-btn" title="Configurações" onClick={() => setSettingsOpen(true)}>
          ⚙
        </button>
      </div>

      {update?.available && (
        <div className="sd-update-banner">
          Nova versão {update.latest} disponível.
          <UpdateButton autoCheck={false} />
        </div>
      )}

      {/* ---------- this device ---------- */}
      <header className="sd-device">
        <div className="sd-device-row">
          <span className="sd-device-label">Este dispositivo</span>
          <span className="sd-device-id">{device?.idFormatted ?? "··· ··· ···"}</span>
          <button
            type="button"
            className="sd-icon-btn small"
            title="Copiar ID"
            onClick={() => device && copy(device.id, "ID copiado")}
          >
            ⧉
          </button>
          <button type="button" className="sd-outline-btn" onClick={invite}>
            ↗ Convidar
          </button>
        </div>
        {device?.profileName && (
          <div className="sd-hello">
            Olá, <b>{device.profileName}</b>
            {device.profileRole ? ` · ${device.profileRole}` : ""} ·{" "}
            <button type="button" className="sd-link" onClick={() => setProfileOpen(true)}>
              Meu perfil
            </button>
            {device.account?.loggedIn && (
              <>
                {" · conta "}
                <b>{device.account.user}</b>
                {device.account.admin ? " (administrador)" : ""} ·{" "}
                <button
                  type="button"
                  className="sd-link"
                  onClick={async () => {
                    if (!window.confirm("Sair da conta? Esta sessão deixa de ficar acessível pelo ID até você entrar de novo.")) return;
                    await api.logout().catch(() => undefined);
                    refresh();
                  }}
                >
                  Sair da conta
                </button>
              </>
            )}
          </div>
        )}
        <div className="sd-device-sub">
          {device ? (
            <>
              {device.displayName} · porta {device.port} ·{" "}
              {device.relayServer ? (
                <span className={device.relayOnline ? "sd-ok" : "sd-warn"}>
                  servidor {device.relayOnline ? "online — acessível pelo ID de qualquer lugar" : device.relayStatus}
                </span>
              ) : (
                <span className="sd-warn">servidor de passagem não configurado</span>
              )}
              {device.connectedClients > 0 && (
                <span className="sd-ok"> · {device.connectedClients} visitante(s) conectado(s)</span>
              )}
            </>
          ) : (
            "Carregando..."
          )}
        </div>
        {device?.hostError && <div className="sd-warn">{device.hostError} Troque a porta em Configurações.</div>}
      </header>

      {/* ---------- tabs ---------- */}
      <nav className="sd-tabs">
        {TABS.filter((t) => t !== "Usuários" || device?.account?.admin).map((t) => (
          <button key={t} type="button" className={`sd-tab${tab === t ? " active" : ""}`} onClick={() => setTab(t)}>
            {t}
            {t === "Visitantes" && device && device.connectedClients > 0 ? ` (${device.connectedClients})` : ""}
          </button>
        ))}
      </nav>

      <main className="sd-content">
        {tab === "Visitantes" && <VisitorsPanel />}
        {tab === "Usuários" && device?.account?.admin && <AdminUsersPanel me={device.account.user} />}

        {tab === "Recentes" && (
          <>
            <div className="sd-section-title">Conectados recentemente (mesmo sem salvar)</div>
            {recent.length === 0 ? (
              <p className="sd-muted">Nenhuma conexão ainda. As conexões que você fizer aparecem aqui automaticamente.</p>
            ) : (
              <div className="sd-recent-list">
                {recent.map((r) => (
                  <div key={r.key} className="sd-recent" onDoubleClick={() => connectRecent(r)}>
                    <span className="sd-recent-icon">🖥</span>
                    <div className="sd-recent-text">
                      <strong>{r.name}</strong>
                      <span>
                        {r.peerIdFormatted || `${r.host}:${r.port}`}
                        {r.role ? ` · ${r.role}` : ""} · {ago(r.lastAt)}
                        {r.count > 1 ? ` · ${r.count} conexões` : ""}
                      </span>
                    </div>
                    <button type="button" className="ad-btn small" onClick={() => connectRecent(r)}>
                      Conectar
                    </button>
                    {r.savedId ? (
                      <span className="sd-muted">em Meus PCs</span>
                    ) : (
                      <button type="button" className="ad-btn secondary small" onClick={() => saveRecent(r)}>
                        Salvar
                      </button>
                    )}
                    <button
                      type="button"
                      className="sd-icon-btn small"
                      title="Remover dos recentes"
                      onClick={() => api.deleteRecent(r.key).then(refresh)}
                    >
                      ✕
                    </button>
                  </div>
                ))}
              </div>
            )}
          </>
        )}

        {tab === "Início" && device && (
          <>
            <div className="sd-section-title">Funções</div>
            <div className="sd-tiles">
              <div className="sd-tile pink">
                <h4>Status SessionDesk</h4>
                <p>Versão {update?.current ?? "—"}</p>
                <UpdateButton label="Atualizar" />
              </div>
              <div className="sd-tile blue">
                <h4>Servidor de passagem</h4>
                <p>
                  {device.relayServer
                    ? device.relayOnline
                      ? "Online: outros PCs te acham pelo ID, de qualquer lugar."
                      : `Status: ${device.relayStatus}`
                    : "Não configurado: só conexões diretas por IP:porta."}
                </p>
                {device.relayServer && !device.relayOnline && (
                  <button
                    type="button"
                    className="sd-link"
                    onClick={async () => {
                      await api.retryRelay();
                      setTimeout(refresh, 1500); // give the attempt time to finish before re-reading the status
                    }}
                  >
                    Tentar novamente
                  </button>
                )}
                <button type="button" className="sd-link" onClick={() => setSettingsOpen(true)}>
                  Configurar
                </button>
              </div>
              {device.allowDirect && (
                <div className="sd-tile blue">
                  <h4>Acesso pelo celular</h4>
                  {device.phoneUrl ? (
                    <>
                      <p>No celular (com Tailscale), abra:</p>
                      <p className="sd-phone-url">{device.phoneUrl}</p>
                      <button type="button" className="sd-link" onClick={() => navigator.clipboard.writeText(device.phoneUrl || "")}>
                        Copiar link
                      </button>
                    </>
                  ) : (
                    <p>{device.phoneStatus || "iniciando..."}</p>
                  )}
                </div>
              )}
              <div className="sd-tile purple">
                <h4>Visitantes agora</h4>
                <p className="sd-big">{device.connectedClients}</p>
                <button type="button" className="sd-link" onClick={() => setTab("Visitantes")}>
                  Ver e definir permissões
                </button>
              </div>
              <div className="sd-tile red">
                <h4>Senha de acesso</h4>
                <p>Quem conecta nesta sessão precisa dela. Você define.</p>
                <button type="button" className="sd-link" onClick={() => setSettingsOpen(true)}>
                  Alterar senha
                </button>
              </div>
              <div className="sd-tile teal">
                <h4>Iniciar com o Windows</h4>
                <p>{device.autostart ? "Ligado: fica acessível após reiniciar." : "Desligado."}</p>
                <label className="sd-switch">
                  <input type="checkbox" checked={device.autostart} onChange={toggleAutostart} />
                  <span />
                </label>
              </div>
            </div>
          </>
        )}

        {(tab === "Início" || tab === "Favoritos") && (
          <>
            <div className="sd-section-title">
              {tab === "Favoritos" ? "Favoritos" : "Meus PCs"}
              <button type="button" className="sd-link" onClick={() => setAddOpen(true)}>
                + Adicionar PC
              </button>
            </div>
            {visible.length === 0 ? (
              <p className="sd-muted">
                {tab === "Favoritos"
                  ? "Marque a estrela ☆ de um PC para ele aparecer aqui."
                  : "Nenhum PC ainda. Digite um ID lá em cima e clique em → para conectar."}
              </p>
            ) : (
              tab === "Favoritos" || folders.length === 0 ? (
                <div className="sd-pc-grid" {...dropTo("")}>
                  {visible.map(renderCard)}
                </div>
              ) : (
                <>
                  {folders.map((f) => {
                    const items = visible.filter((c) => (c.group || "") === f);
                    const closed = collapsed.includes(f);
                    return (
                      <section key={f} className={`sd-folder${dragOver === f ? " drop" : ""}`} {...dropTo(f)}>
                        <div className="sd-folder-head">
                          <button type="button" className="sd-folder-toggle" onClick={() => toggleFolder(f)}>
                            <span className="sd-folder-caret">{closed ? "▸" : "▾"}</span>📁 {f}
                            <span className="sd-muted"> ({items.length})</span>
                          </button>
                          <span className="sd-folder-actions">
                            <button type="button" className="sd-link" onClick={() => setDialog({ kind: "renameFolder", folder: f })}>
                              Renomear
                            </button>
                            <button
                              type="button"
                              className="sd-link"
                              title="Os PCs voltam para fora da pasta (nada é apagado)"
                              onClick={async () => {
                                await api.renameGroup(f, "");
                                refresh();
                              }}
                            >
                              Desfazer pasta
                            </button>
                          </span>
                        </div>
                        {!closed && <div className="sd-pc-grid">{items.map(renderCard)}</div>}
                      </section>
                    );
                  })}
                  <section className={`sd-folder loose${dragOver === "" ? " drop" : ""}`} {...dropTo("")}>
                    <div className="sd-folder-head">
                      <span className="sd-muted">Sem pasta</span>
                    </div>
                    <div className="sd-pc-grid">{visible.filter((c) => !c.group).map(renderCard)}</div>
                  </section>
                </>
              )
            )}
          </>
        )}
      </main>

      {toast && <div className="sd-toast">{toast}</div>}

      {/* ---------- dialogs ---------- */}
      {pending && (
        <InputDialog
          title={`Conectar em ${pending.label}`}
          label="Senha de acesso (definida por quem instalou nesse PC)"
          password
          confirmText="Conectar"
          onCancel={() => setPending(null)}
          onConfirm={confirmPending}
        />
      )}
      {dialog?.kind === "connect" && (
        <InputDialog
          title={`Conectar em ${dialog.pc.name}`}
          label="Senha de acesso (definida por quem instalou nesse PC)"
          password
          confirmText="Conectar"
          onCancel={() => setDialog(null)}
          onConfirm={async (pwd, remember) => {
            const pc = dialog.pc;
            setDialog(null);
            if (remember) await api.updateConnection(pc.id, { password: pwd });
            openViewer({
              host: pc.host,
              port: pc.port,
              password: remember ? "" : pwd,
              connectionId: pc.id,
              name: pc.name,
              peerId: pc.peerId,
            });
          }}
        />
      )}
      {dialog?.kind === "rename" && (
        <InputDialog
          title="Renomear PC"
          label="Nome"
          initial={dialog.pc.name}
          confirmText="Salvar"
          onCancel={() => setDialog(null)}
          onConfirm={async (name) => {
            await api.updateConnection(dialog.pc.id, { name: name.trim() });
            setDialog(null);
            refresh();
          }}
        />
      )}
      {dialog?.kind === "password" && (
        <InputDialog
          title={`Senha salva de ${dialog.pc.name}`}
          label="Nova senha (fica salva para entrar direto)"
          password
          confirmText="Salvar"
          extra={() => null}
          onCancel={() => setDialog(null)}
          onConfirm={async (pwd) => {
            await api.updateConnection(dialog.pc.id, { password: pwd });
            setDialog(null);
            refresh();
          }}
        />
      )}
      {dialog?.kind === "move" && (
        <MoveToFolderDialog
          pc={dialog.pc}
          folders={folders}
          onCancel={() => setDialog(null)}
          onPick={async (folder) => {
            const pc = dialog.pc;
            setDialog(null);
            await moveTo(pc.id, folder);
          }}
        />
      )}
      {dialog?.kind === "renameFolder" && (
        <InputDialog
          title="Renomear pasta"
          label="Nome da pasta"
          initial={dialog.folder}
          confirmText="Salvar"
          onCancel={() => setDialog(null)}
          onConfirm={async (name) => {
            const old = dialog.folder;
            setDialog(null);
            await api.renameGroup(old, name.trim());
            setCollapsed((cur) => cur.filter((x) => x !== old));
            refresh();
          }}
        />
      )}
      {dialog?.kind === "delete" && (
        <ConfirmDialog
          title="Remover PC"
          text={`Remover "${dialog.pc.name}" da sua lista? (O PC em si não é afetado.)`}
          confirmText="Remover"
          onCancel={() => setDialog(null)}
          onConfirm={async () => {
            await api.deleteConnection(dialog.pc.id);
            setDialog(null);
            refresh();
          }}
        />
      )}
      {addOpen && (
        <AddPcModal
          onClose={() => setAddOpen(false)}
          onSaved={() => {
            setAddOpen(false);
            refresh();
          }}
        />
      )}
      {profileOpen && device && (
        <ProfileSetup
          device={device}
          onCancel={() => setProfileOpen(false)}
          onDone={() => {
            setProfileOpen(false);
            refresh();
          }}
        />
      )}
      <SettingsModal open={settingsOpen} onClose={() => setSettingsOpen(false)} onSaved={refresh} />
    </div>
  );
}

function AddPcModal({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [name, setName] = useState("");
  const [peerId, setPeerId] = useState("");
  const [host, setHost] = useState("");
  const [port, setPort] = useState(47800);
  const [pwd, setPwd] = useState("");
  const [error, setError] = useState("");

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!peerId.trim() && !host.trim()) {
      setError("Informe o ID (com servidor) ou o IP.");
      return;
    }
    await api.createConnection({
      name: name.trim() || peerId || host,
      host: host.trim(),
      port: host.trim() ? port : 0,
      peerId,
      password: pwd,
    });
    onSaved();
  };

  return (
    <div className="ad-modal-backdrop" onClick={onClose}>
      <form className="ad-modal" onClick={(e) => e.stopPropagation()} onSubmit={save}>
        <h2>Adicionar PC</h2>
        <p className="ad-muted-line">Com servidor de passagem basta o ID. Sem servidor, informe IP e porta.</p>
        <div className="ad-form-row">
          <label>Nome (para você reconhecer)</label>
          <input className="ad-input" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
        </div>
        <div className="ad-form-row">
          <label>ID remoto (11 dígitos)</label>
          <input className="ad-input" value={peerId} onChange={(e) => setPeerId(e.target.value)} />
        </div>
        <div className="ad-form-row">
          <label>IP (opcional com servidor)</label>
          <input className="ad-input" value={host} onChange={(e) => setHost(e.target.value)} />
        </div>
        {host.trim() && (
          <div className="ad-form-row">
            <label>Porta</label>
            <input className="ad-input" type="number" value={port} onChange={(e) => setPort(Number(e.target.value))} />
          </div>
        )}
        <div className="ad-form-row">
          <label>Senha (opcional: salva para entrar direto)</label>
          <input className="ad-input" type="password" value={pwd} onChange={(e) => setPwd(e.target.value)} />
        </div>
        {error && <p style={{ color: "#ff6b6b", fontSize: 13 }}>{error}</p>}
        <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
          <button type="submit" className="ad-btn">
            Salvar
          </button>
          <button type="button" className="ad-btn secondary" onClick={onClose}>
            Cancelar
          </button>
        </div>
      </form>
    </div>
  );
}
