import HomePage from "./pages/HomePage";
import ViewerPage from "./pages/ViewerPage";
import { SessionsProvider, useSessions } from "./components/SessionTabs";

/** Home and every open session stay mounted; only the active tab is shown. */
function Tabs() {
  const { sessions, active } = useSessions();
  return (
    <>
      <div className="sd-tab-pane" style={{ display: active === "home" ? undefined : "none" }}>
        <HomePage />
      </div>
      {sessions.map((s) => (
        <div key={s.key} className="sd-tab-pane" style={{ display: active === s.key ? undefined : "none" }}>
          <ViewerPage sessionKey={s.key} target={s.target} active={active === s.key} />
        </div>
      ))}
    </>
  );
}

export default function App() {
  return (
    <SessionsProvider>
      <Tabs />
    </SessionsProvider>
  );
}
