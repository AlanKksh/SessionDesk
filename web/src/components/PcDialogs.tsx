import { useEffect, useRef, useState } from "react";
import { SavedConnection } from "../api/client";

/** "⋮" menu on each PC card. */
export function CardMenu({
  onRename,
  onPassword,
  onMove,
  onDelete,
}: {
  onRename: () => void;
  onPassword: () => void;
  onMove?: () => void;
  onDelete: () => void;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  const pick = (fn: () => void) => (e: React.MouseEvent) => {
    e.stopPropagation();
    setOpen(false);
    fn();
  };

  return (
    <div className="ad-card-menu" ref={ref} onDoubleClick={(e) => e.stopPropagation()}>
      <button
        type="button"
        className="ad-card-menu-btn"
        title="Opções"
        onClick={(e) => {
          e.stopPropagation();
          setOpen((o) => !o);
        }}
      >
        ⋮
      </button>
      {open && (
        <div className="ad-card-menu-list">
          <button type="button" onClick={pick(onRename)}>Renomear</button>
          <button type="button" onClick={pick(onPassword)}>Alterar senha salva</button>
          {onMove && <button type="button" onClick={pick(onMove)}>Mover para pasta…</button>}
          <button type="button" className="danger" onClick={pick(onDelete)}>Remover</button>
        </div>
      )}
    </div>
  );
}

/** Generic small dialog with one text field (rename / password). */
export function InputDialog({
  title,
  label,
  initial = "",
  password = false,
  confirmText = "OK",
  allowEmpty = false,
  extra,
  onCancel,
  onConfirm,
}: {
  title: string;
  label: string;
  initial?: string;
  password?: boolean;
  confirmText?: string;
  allowEmpty?: boolean;
  extra?: (value: string) => React.ReactNode;
  onCancel: () => void;
  onConfirm: (value: string, remember: boolean) => void;
}) {
  const [value, setValue] = useState(initial);
  const [remember, setRemember] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    inputRef.current?.focus();
    inputRef.current?.select();
  }, []);

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!allowEmpty && !value.trim()) return;
    onConfirm(value, remember);
  };

  return (
    <div className="ad-modal-backdrop" onClick={onCancel}>
      <form className="ad-modal" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
        <h2>{title}</h2>
        <div className="ad-form-row">
          <label>{label}</label>
          <input
            ref={inputRef}
            className="ad-input"
            type={password ? "password" : "text"}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={(e) => e.key === "Escape" && onCancel()}
          />
        </div>
        {password && extra === undefined && (
          <label className="ad-check">
            <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
            Lembrar senha e salvar em Meus PCs (entrar direto nas próximas vezes)
          </label>
        )}
        {extra?.(value)}
        <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
          <button type="submit" className="ad-btn">
            {confirmText}
          </button>
          <button type="button" className="ad-btn secondary" onClick={onCancel}>
            Cancelar
          </button>
        </div>
      </form>
    </div>
  );
}

export type PcDialogState =
  | { kind: "connect"; pc: SavedConnection }
  | { kind: "rename"; pc: SavedConnection }
  | { kind: "password"; pc: SavedConnection }
  | { kind: "delete"; pc: SavedConnection }
  | { kind: "move"; pc: SavedConnection }
  | { kind: "renameFolder"; folder: string }
  | null;

/** Choose a folder for a PC: an existing one, a new one, or none. */
export function MoveToFolderDialog({
  pc,
  folders,
  onCancel,
  onPick,
}: {
  pc: SavedConnection;
  folders: string[];
  onCancel: () => void;
  onPick: (folder: string) => void;
}) {
  const [name, setName] = useState("");
  const current = pc.group || "";
  return (
    <div className="ad-modal-backdrop" onClick={onCancel}>
      <form
        className="ad-modal"
        onClick={(e) => e.stopPropagation()}
        onSubmit={(e) => {
          e.preventDefault();
          if (name.trim()) onPick(name.trim());
        }}
      >
        <h2>Mover "{pc.name}" para pasta</h2>
        {folders.length > 0 && (
          <div className="sd-folder-pick">
            {folders.map((f) => (
              <button
                key={f}
                type="button"
                className={`ad-btn secondary${f === current ? " active" : ""}`}
                onClick={() => onPick(f)}
              >
                📁 {f}
              </button>
            ))}
          </div>
        )}
        <div className="ad-form-row">
          <label>Nova pasta</label>
          <input
            autoFocus
            className="ad-input"
            placeholder="Ex.: Notebook, Cliente X, João..."
            value={name}
            maxLength={60}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => e.key === "Escape" && onCancel()}
          />
        </div>
        <div style={{ display: "flex", gap: 8, marginTop: 12, flexWrap: "wrap" }}>
          <button type="submit" className="ad-btn" disabled={!name.trim()}>
            Criar e mover
          </button>
          {current && (
            <button type="button" className="ad-btn secondary" onClick={() => onPick("")}>
              Tirar da pasta
            </button>
          )}
          <button type="button" className="ad-btn secondary" onClick={onCancel}>
            Cancelar
          </button>
        </div>
      </form>
    </div>
  );
}

export function ConfirmDialog({
  title,
  text,
  confirmText,
  onCancel,
  onConfirm,
}: {
  title: string;
  text: string;
  confirmText: string;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  return (
    <div className="ad-modal-backdrop" onClick={onCancel}>
      <div className="ad-modal" onClick={(e) => e.stopPropagation()}>
        <h2>{title}</h2>
        <p className="ad-muted-line">{text}</p>
        <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
          <button type="button" className="ad-btn" onClick={onConfirm}>
            {confirmText}
          </button>
          <button type="button" className="ad-btn secondary" onClick={onCancel}>
            Cancelar
          </button>
        </div>
      </div>
    </div>
  );
}
