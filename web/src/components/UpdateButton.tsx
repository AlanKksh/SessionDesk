import { useEffect, useState } from "react";
import { api, UpdateInfo } from "../api/client";

/**
 * "Atualizar agora" button with progress. The program downloads the signed
 * update from our relay server, installs it and restarts by itself.
 */
export default function UpdateButton({ label = "Atualizar agora", autoCheck = true }: { label?: string; autoCheck?: boolean }) {
  const [info, setInfo] = useState<UpdateInfo | null>(null);
  const [started, setStarted] = useState(false);

  useEffect(() => {
    let alive = true;
    // Ask for a fresh check only once (when the card appears); afterwards just read
    // the program's last result, which it refreshes by itself every 10 minutes.
    const fetchInfo = (fresh: boolean) =>
      (fresh ? api.checkUpdate() : api.update()).then((u) => alive && setInfo(u)).catch(() => undefined);
    const load = () => fetchInfo(false);
    fetchInfo(autoCheck && !started);
    const t = setInterval(load, started ? 700 : 5000);
    return () => {
      alive = false;
      clearInterval(t);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [started]);

  const start = async () => {
    setStarted(true);
    setInfo(await api.installUpdate());
  };

  if (info?.working || started) {
    return (
      <div className="sd-update-progress">
        <div className="sd-progress">
          <div style={{ width: `${info?.progress ?? 0}%` }} />
        </div>
        <span>{info?.status || "Preparando atualização..."}</span>
      </div>
    );
  }
  if (info && !info.available) {
    return <span className="sd-muted">{info.status || `Versão ${info.current}`}</span>;
  }
  return (
    <span className="sd-update-inline">
      <button type="button" className="ad-btn" onClick={start} disabled={info ? !info.canInstall : false}>
        {label}
        {info?.latest ? ` (versão ${info.latest})` : ""}
      </button>
      {info && !info.canInstall && <span className="sd-muted"> Só no programa instalado.</span>}
    </span>
  );
}
