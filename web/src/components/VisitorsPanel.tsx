import { useCallback, useEffect, useState } from "react";
import { api, Visitor } from "../api/client";
import { ConfirmDialog, InputDialog } from "./PcDialogs";

function when(iso: string) {
  if (!iso) return "—";
  const d = new Date(iso);
  return isNaN(d.getTime()) ? iso : d.toLocaleString("pt-BR");
}

/**
 * People who connected to THIS Windows user. The owner (whoever installed
 * SessionDesk here) names them and decides, per visitor ID, what they may do.
 * The choice is stored and applies again every time that ID connects.
 */
export default function VisitorsPanel({ onCount }: { onCount?: (online: number) => void }) {
  const [visitors, setVisitors] = useState<Visitor[] | null>(null);
  const [defaultControl, setDefaultControl] = useState(true);
  const [renaming, setRenaming] = useState<Visitor | null>(null);
  const [forgetting, setForgetting] = useState<Visitor | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await api.visitors();
      setVisitors(data.visitors);
      setDefaultControl(data.defaultControl);
      onCount?.(data.visitors.filter((v) => v.online).length);
    } catch {
      setVisitors([]);
    }
  }, [onCount]);

  useEffect(() => {
    load();
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [load]);

  const update = async (v: Visitor, body: Partial<Pick<Visitor, "nickname" | "control" | "blocked">>) => {
    await api.updateVisitor(v.key, body);
    load();
  };

  if (!visitors) return <p className="ad-muted-line">Carregando visitantes...</p>;

  const online = visitors.filter((v) => v.online);
  const known = visitors.filter((v) => !v.online);

  const card = (v: Visitor) => (
    <article key={v.key} className={`ad-visitor${v.online ? " online" : ""}${v.blocked ? " blocked" : ""}`}>
      <div className="ad-visitor-head">
        <span className={`ad-status-dot inline ${v.online ? "online" : "offline"}`} />
        <div className="ad-visitor-title">
          <strong>{v.nickname || v.lastName || "Visitante"}</strong>
          <span>
            ID {v.idFormatted}
            {v.nickname && v.lastName ? ` · perfil: ${v.lastName}` : ""}
            {v.account ? ` · conta: ${v.account}` : ""}
            {v.role ? ` · ${v.role}` : ""}
            {v.contact ? ` · ${v.contact}` : ""}
          </span>
        </div>
        <button type="button" className="ad-btn secondary small" onClick={() => setRenaming(v)}>
          Renomear
        </button>
      </div>
      {v.suspect && (
        <p className="ad-visitor-warn">
          ⚠ ID não confere: alguém usou este ID sem o código secreto do PC original. Ficou só com visualização.
        </p>
      )}
      <div className="ad-visitor-info">
        {v.online ? (
          <>
            <span>Conectado desde {when(v.connectedAt)}</span>
            <span>Origem: {v.address}</span>
          </>
        ) : (
          <span>Última vez: {when(v.lastSeen)}</span>
        )}
      </div>
      <div className="ad-perms">
        <label className="ad-check">
          <input
            type="checkbox"
            checked={v.control}
            disabled={v.blocked}
            onChange={(e) => update(v, { control: e.target.checked })}
          />
          Usar mouse e teclado {v.control ? "" : "(só pode olhar a tela)"}
        </label>
        <label className="ad-check">
          <input type="checkbox" checked={v.blocked} onChange={(e) => update(v, { blocked: e.target.checked })} />
          Bloquear acesso
        </label>
      </div>
      <div className="ad-visitor-actions">
        {v.online && (
          <button type="button" className="ad-btn secondary small" onClick={() => api.disconnectVisitor(v.key).then(load)}>
            Desconectar agora
          </button>
        )}
        <button type="button" className="ad-btn secondary small" onClick={() => setForgetting(v)}>
          Esquecer
        </button>
      </div>
    </article>
  );

  return (
    <div className="ad-users-layout">
      <section className="ad-users-card">
        <h3>Conectados agora nesta sessão ({online.length})</h3>
        {online.length === 0 ? (
          <p className="ad-muted-line">Ninguém conectado no momento.</p>
        ) : (
          <div className="ad-visitor-grid">{online.map(card)}</div>
        )}
      </section>

      <section className="ad-users-card">
        <h3>Visitantes conhecidos</h3>
        <p className="ad-muted-line">
          As permissões ficam salvas para o ID de cada pessoa e valem toda vez que ela se conectar de novo.
        </p>
        <label className="ad-check">
          <input
            type="checkbox"
            checked={defaultControl}
            onChange={async (e) => {
              await api.updateConfig({ defaultControl: e.target.checked });
              load();
            }}
          />
          Visitantes novos podem usar mouse e teclado (desmarque para novos entrarem só olhando)
        </label>
        {known.length === 0 ? (
          <p className="ad-muted-line">Nenhum outro visitante ainda.</p>
        ) : (
          <div className="ad-visitor-grid">{known.map(card)}</div>
        )}
      </section>

      {renaming && (
        <InputDialog
          title="Renomear visitante"
          label={`Nome para reconhecer o ID ${renaming.idFormatted}`}
          initial={renaming.nickname || renaming.lastName}
          confirmText="Salvar"
          onCancel={() => setRenaming(null)}
          onConfirm={async (name) => {
            await update(renaming, { nickname: name });
            setRenaming(null);
          }}
        />
      )}
      {forgetting && (
        <ConfirmDialog
          title="Esquecer visitante"
          text={`Apagar ${forgetting.nickname || forgetting.lastName || forgetting.idFormatted} e as permissões dele? Se voltar a conectar, entra como visitante novo.`}
          confirmText="Esquecer"
          onCancel={() => setForgetting(null)}
          onConfirm={async () => {
            await api.forgetVisitor(forgetting.key);
            setForgetting(null);
            load();
          }}
        />
      )}
    </div>
  );
}
