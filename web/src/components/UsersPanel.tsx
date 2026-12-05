import { useEffect, useState } from "react";
import { api, UsersPayload } from "../api/client";

export default function UsersPanel() {
  const [data, setData] = useState<UsersPayload | null>(null);

  useEffect(() => {
    const load = () => {
      api.users().then(setData).catch(() => setData(null));
    };
    load();
    const timer = setInterval(load, 3000);
    return () => clearInterval(timer);
  }, []);

  if (!data) {
    return <p className="ad-muted-line">Carregando usuários...</p>;
  }

  return (
    <div className="ad-users-layout">
      <section className="ad-users-card">
        <h3>Esta sessão Windows</h3>
        <div className="ad-user-row">
          <span className="ad-user-label">Nome da sessão</span>
          <strong>{data.localSession.displayName}</strong>
        </div>
        <div className="ad-user-row">
          <span className="ad-user-label">ID desta sessão</span>
          <strong>{data.localSession.idFormatted}</strong>
        </div>
        <div className="ad-user-row">
          <span className="ad-user-label">Porta</span>
          <strong>{data.localSession.port}</strong>
        </div>
        <div className="ad-user-row">
          <span className="ad-user-label">Seu nome ao conectar em outros PCs</span>
          <strong>{data.localSession.operatorName}</strong>
        </div>
      </section>

      <section className="ad-users-card">
        <h3>Conectados agora nesta sessão</h3>
        {data.active.length === 0 ? (
          <p className="ad-muted-line">Ninguém está controlando esta sessão no momento.</p>
        ) : (
          <table className="ad-users-table">
            <thead>
              <tr>
                <th>Nome</th>
                <th>ID origem</th>
                <th>Endereço</th>
                <th>Desde</th>
              </tr>
            </thead>
            <tbody>
              {data.active.map((u) => (
                <tr key={`${u.address}-${u.connectedAt}`}>
                  <td>{u.name}</td>
                  <td>{u.clientIdFormatted || u.clientId || "—"}</td>
                  <td>{u.address}</td>
                  <td>{u.connectedAt}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section className="ad-users-card">
        <h3>Histórico recente</h3>
        {data.history.length === 0 ? (
          <p className="ad-muted-line">Ainda não há acessos registrados nesta sessão.</p>
        ) : (
          <table className="ad-users-table">
            <thead>
              <tr>
                <th>Nome</th>
                <th>ID</th>
                <th>IP</th>
                <th>Entrada</th>
                <th>Saída</th>
              </tr>
            </thead>
            <tbody>
              {data.history.map((h, idx) => (
                <tr key={`${h.connectedAt}-${idx}`}>
                  <td>{h.name}</td>
                  <td>{h.clientId || "—"}</td>
                  <td>{h.address}</td>
                  <td>{h.connectedAt}</td>
                  <td>{h.disconnectedAt || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}