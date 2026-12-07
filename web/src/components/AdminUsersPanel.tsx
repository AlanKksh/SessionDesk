import { useCallback, useEffect, useState } from "react";
import { api, ServerUser } from "../api/client";
import { ConfirmDialog, InputDialog } from "./PcDialogs";

/** Same default password for everyone (new users and resets); each person changes it at first login. */
export const DEFAULT_PASSWORD = "Inicial123456";
const defaultPassword = (_user: string) => DEFAULT_PASSWORD;

function when(iso: string) {
  if (!iso) return "nunca";
  const d = new Date(iso);
  return isNaN(d.getTime()) ? iso : d.toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });
}

const fmtId = (id: string) => id.replace(/^(\d{2})(\d{3})(\d{3})(\d{3})$/, "$1 $2 $3 $4");

type Dialog =
  | { kind: "reset"; u: ServerUser }
  | { kind: "rename"; u: ServerUser }
  | { kind: "delete"; u: ServerUser }
  | null;

/** Only shown to the master/admin account: manage who can use the program. */
export default function AdminUsersPanel({ me }: { me: string }) {
  const [users, setUsers] = useState<ServerUser[]>([]);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [dialog, setDialog] = useState<Dialog>(null);
  const [nu, setNu] = useState({ user: "", name: "", password: "", admin: false, fixed: false });
  const [pwTouched, setPwTouched] = useState(false);
  const [idPwSet, setIdPwSet] = useState(false);
  const [idPw, setIdPw] = useState("");

  const load = useCallback(async () => {
    try {
      const r = await api.adminList();
      setUsers(r.users);
      setIdPwSet(r.idPasswordSet);
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Erro ao carregar");
    }
  }, []);

  useEffect(() => {
    load();
    const t = setInterval(load, 8000);
    return () => clearInterval(t);
  }, [load]);

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setError("");
    try {
      await fn();
      setInfo(ok);
      setTimeout(() => setInfo(""), 6000);
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Erro");
    }
  };

  const create = (e: React.FormEvent) => {
    e.preventDefault();
    const user = nu.user.trim().toLowerCase();
    const password = nu.fixed ? nu.password : nu.password || defaultPassword(user);
    if (!user) return setError("Informe o usuário.");
    run(async () => {
      await api.admin("create", { user, name: nu.name.trim() || user, password, admin: nu.admin && !nu.fixed, fixed: nu.fixed });
      setNu({ user: "", name: "", password: "", admin: false, fixed: false });
      setPwTouched(false);
    }, nu.fixed
      ? `Conta fixa "${user}" criada. Senha: ${password ? password : "(vazia: só apertar Enter)"}. Ela nunca precisa trocar.`
      : `Usuário "${user}" criado. Senha padrão: ${password} — no 1º login ele cria a senha dele.`);
  };

  return (
    <section className="sd-panel">
      <h3 className="sd-section-title">Administração de usuários</h3>
      <p className="sd-muted">
        Só quem tem uma conta criada aqui consegue usar o SessionDesk (ser acessado ou acessar), mesmo sabendo o ID.
        Você define a senha padrão; no primeiro login a pessoa é obrigada a criar a própria senha, que nem você fica
        sabendo.
      </p>

      <form className="sd-admin-new" onSubmit={create}>
        <input
          className="ad-input"
          placeholder="usuário (ex.: maria)"
          value={nu.user}
          onChange={(e) => {
            const user = e.target.value;
            setNu((s) => ({ ...s, user, password: pwTouched || s.fixed ? s.password : user ? defaultPassword(user) : "" }));
          }}
        />
        <input className="ad-input" placeholder="Nome completo" value={nu.name} onChange={(e) => setNu({ ...nu, name: e.target.value })} />
        <input
          className="ad-input"
          placeholder={nu.fixed ? "senha fixa (pode ficar vazia)" : "senha padrão"}
          value={nu.password}
          onChange={(e) => {
            setPwTouched(true);
            setNu({ ...nu, password: e.target.value });
          }}
        />
        <label className="ad-check" title="Para um usuário do Windows do notebook: a senha é a que você escolher e nunca precisa trocar.">
          <input
            type="checkbox"
            checked={nu.fixed}
            onChange={(e) => {
              const fixed = e.target.checked;
              setPwTouched(false);
              setNu({ ...nu, fixed, admin: false, password: fixed ? "" : nu.user ? defaultPassword(nu.user) : "" });
            }}
          />
          conta fixa (notebook)
        </label>
        {!nu.fixed && (
          <label className="ad-check">
            <input type="checkbox" checked={nu.admin} onChange={(e) => setNu({ ...nu, admin: e.target.checked })} />
            administrador
          </label>
        )}
        <button type="submit" className="ad-btn">
          + Criar usuário
        </button>
      </form>

      <form
        className="sd-admin-new"
        onSubmit={(e) => {
          e.preventDefault();
          if (idPw.length < 6) return setError("A senha de troca de ID precisa ter pelo menos 6 caracteres.");
          run(async () => {
            await api.admin("set_id_password", { password: idPw });
            setIdPw("");
          }, "Senha de troca de ID salva. Só quem souber essa senha consegue trocar o ID de um PC.");
        }}
      >
        <span className="sd-small" style={{ flex: "1 1 100%" }}>
          <b>Senha de troca de ID</b> ({idPwSet ? <span className="sd-ok">definida</span> : <span className="sd-warn">não definida: ninguém consegue trocar o ID</span>}).
          O ID de cada PC nunca muda sozinho; para trocar, a pessoa precisa desta senha.
        </span>
        <input className="ad-input" type="password" placeholder={idPwSet ? "nova senha de troca de ID" : "defina a senha de troca de ID"} value={idPw} onChange={(e) => setIdPw(e.target.value)} />
        <button type="submit" className="ad-btn secondary">
          {idPwSet ? "Alterar senha" : "Definir senha"}
        </button>
      </form>

      {info && <p className="sd-ok">{info}</p>}
      {error && <p className="sd-error">{error}</p>}

      <table className="sd-admin-table">
        <thead>
          <tr>
            <th>Usuário</th>
            <th>Situação</th>
            <th>Online agora</th>
            <th>Último login</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {users.map((u) => (
            <tr key={u.user} className={u.disabled ? "disabled" : ""}>
              <td>
                <b>{u.name}</b>
                <div className="sd-muted sd-small">
                  {u.user}
                  {u.master ? <span className="sd-badge">mestre</span> : u.admin && <span className="sd-badge">admin</span>}
                  {u.fixed && <span className="sd-badge">conta fixa</span>}
                  {u.user === me && <span className="sd-badge">você</span>}
                </div>
              </td>
              <td>
                {u.disabled ? (
                  <span className="sd-warn">desativado</span>
                ) : u.mustChange ? (
                  <span className="sd-warn">aguardando criar senha</span>
                ) : (
                  <span className="sd-ok">ativo</span>
                )}
              </td>
              <td className="sd-small">{u.onlineIds.length ? u.onlineIds.map(fmtId).join(", ") : "—"}</td>
              <td className="sd-small">{when(u.lastLogin)}</td>
              <td className="sd-admin-actions">
                <div>
                {(!u.master || u.user === me) && (
                  <>
                    {!u.master && (
                      <button type="button" className="ad-btn small" onClick={() => setDialog({ kind: "reset", u })}>
                        Redefinir senha
                      </button>
                    )}
                    <button type="button" className="ad-btn small secondary" onClick={() => setDialog({ kind: "rename", u })}>
                      Renomear
                    </button>
                  </>
                )}
                {u.user !== me && !u.master && (
                  <>
                    <button
                      type="button"
                      className="ad-btn small secondary"
                      onClick={() =>
                        run(() => api.admin(u.disabled ? "enable" : "disable", { user: u.user }), u.disabled ? `${u.user} reativado.` : `${u.user} desativado e desconectado.`)
                      }
                    >
                      {u.disabled ? "Reativar" : "Desativar"}
                    </button>
                    {!u.fixed && (
                      <button
                        type="button"
                        className="ad-btn small secondary"
                        onClick={() => run(() => api.admin("set_admin", { user: u.user, admin: !u.admin }), "Permissão alterada.")}
                      >
                        {u.admin ? "Tirar admin" : "Tornar admin"}
                      </button>
                    )}
                    <button type="button" className="ad-btn small danger" onClick={() => setDialog({ kind: "delete", u })}>
                      Excluir
                    </button>
                  </>
                )}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {dialog?.kind === "reset" && (
        <InputDialog
          title={`Redefinir senha de ${dialog.u.name}`}
          label={
            dialog.u.fixed
              ? "Nova senha fixa (pode ficar vazia; nunca precisa trocar)"
              : "Nova senha padrão (a pessoa terá que trocar no próximo login)"
          }
          initial={dialog.u.fixed ? "" : defaultPassword(dialog.u.user)}
          allowEmpty={dialog.u.fixed}
          confirmText="Redefinir"
          onCancel={() => setDialog(null)}
          onConfirm={(pw) => {
            const u = dialog.u;
            setDialog(null);
            run(
              () => api.admin("reset", { user: u.user, password: pw }),
              u.fixed
                ? `Senha fixa de ${u.user} redefinida.`
                : `Senha de ${u.user} redefinida para "${pw}". Ele foi desconectado e vai criar uma nova no próximo login.`,
            );
          }}
        />
      )}
      {dialog?.kind === "rename" && (
        <InputDialog
          title={`Renomear ${dialog.u.user}`}
          label="Nome completo"
          initial={dialog.u.name}
          confirmText="Salvar"
          onCancel={() => setDialog(null)}
          onConfirm={(name) => {
            const u = dialog.u;
            setDialog(null);
            run(() => api.admin("rename", { user: u.user, name }), "Nome alterado.");
          }}
        />
      )}
      {dialog?.kind === "delete" && (
        <ConfirmDialog
          title={`Excluir ${dialog.u.name}?`}
          text="A conta é apagada e a pessoa é desconectada na hora. Para voltar a usar, será preciso criar a conta de novo."
          confirmText="Excluir"
          onCancel={() => setDialog(null)}
          onConfirm={() => {
            const u = dialog.u;
            setDialog(null);
            run(() => api.admin("delete", { user: u.user }), `${u.user} excluído.`);
          }}
        />
      )}
    </section>
  );
}
