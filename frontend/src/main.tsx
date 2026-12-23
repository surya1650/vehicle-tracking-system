import { ArrowRight, Camera, CarFront, ChartColumn, ClipboardCheck, History as HistoryIcon, LayoutDashboard, ListChecks, LogOut, Moon, ParkingSquare, Route, ScrollText, Search, Settings, ShieldAlert, Siren, Sun, Video } from "lucide-react";
import { createRoot } from "react-dom/client";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Alerts, alertTitle } from "./Alerts";
import { request, useResource, type AlertRow, type Credential, type Summary } from "./api";
import { Audit } from "./Audit";
import { Cameras, Live } from "./Cameras";
import { CommandPalette } from "./CommandPalette";
import { ErrorNote } from "./components";
import { GateCounts } from "./GateCounts";
import { EventPanel, History, Inside } from "./Movements";
import { Overview } from "./Overview";
import { SampleReplay } from "./SampleReplay";
import { useTheme } from "./theme";
import { VehicleTracking } from "./VehicleTracking";
import { Watchlist } from "./Watchlist";
import "./styles.css";

const navigation = [
  { key: "overview", label: "Overview", icon: LayoutDashboard, group: "Monitor" },
  { key: "live", label: "Live monitoring", icon: Camera, group: "Monitor" },
  { key: "alerts", label: "Alerts", icon: Siren, group: "Monitor" },
  { key: "review", label: "Recognition review", icon: ClipboardCheck, group: "Monitor" },
  { key: "tracking", label: "Vehicle tracking", icon: Route, group: "Vehicles" },
  { key: "inside", label: "Vehicles inside", icon: ParkingSquare, group: "Vehicles" },
  { key: "watchlist", label: "Watchlist", icon: ShieldAlert, group: "Vehicles", roles: ["OPERATOR", "ADMIN"] },
  { key: "history", label: "Movement history", icon: HistoryIcon, group: "Records" },
  { key: "counts", label: "Gate counts", icon: ChartColumn, group: "Records" },
  { key: "audit", label: "Audit log", icon: ScrollText, group: "Records", roles: ["ADMIN"] },
  { key: "cameras", label: "Camera administration", icon: Settings, group: "Setup" },
  { key: "sample", label: "Sample replay", icon: Video, group: "Setup" },
];
const groups = ["Monitor", "Vehicles", "Records", "Setup"];
const SESSION = "gate-monitor-session";

function useRoute() {
  const read = () => {
    const [page = "", argument = ""] = window.location.hash.replace(/^#\/?/, "").split("/");
    try { return { page, argument: decodeURIComponent(argument) }; } catch { return { page, argument: "" }; }
  };
  const [route, setRoute] = useState(read);
  useEffect(() => {
    const update = () => setRoute(read());
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  return route;
}

function Logo() {
  return <div className="brand"><span><CarFront size={22} /></span><div><strong>Gate Monitor</strong><small>Vehicle tracking</small></div></div>;
}

function SignIn({ onLogin }: { onLogin: (credential: Credential) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setWorking(true);
    setError("");
    try {
      const session = await request<Credential>("/auth/login", "", {
        method: "POST", body: JSON.stringify({ username, password }),
      });
      if (session.role === "INGEST") throw new Error("Use a dashboard account to sign in.");
      onLogin(session);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setWorking(false);
    }
  }
  return <div className="login-shell">
    <div className="login-brand"><Logo /></div>
    <form className="card login-card" onSubmit={submit}>
      <h1>Sign in</h1><p>Open your vehicle monitoring workspace.</p>
      <label>Username<input autoComplete="username" value={username} required onChange={e => setUsername(e.target.value)} /></label>
      <label>Password<input type="password" autoComplete="current-password" value={password} required onChange={e => setPassword(e.target.value)} /></label>
      {error && <ErrorNote message={error} />}
      <button className="button primary" disabled={working}>{working ? "Signing in…" : "Sign in"} <ArrowRight size={16} /></button>
    </form>
  </div>;
}

function App() {
  const [credential, setCredential] = useState<Credential | null>(() => {
    try { return JSON.parse(sessionStorage.getItem(SESSION) || "null"); } catch { return null; }
  });
  useEffect(() => {
    // The address keeps its page, so signing in again returns to the same place.
    const expire = () => { sessionStorage.removeItem(SESSION); setCredential(null); };
    window.addEventListener("session-expired", expire);
    return () => window.removeEventListener("session-expired", expire);
  }, []);
  if (!credential) return <SignIn onLogin={session => {
    sessionStorage.setItem(SESSION, JSON.stringify(session));
    setCredential(session);
  }} />;
  return <Workspace credential={credential} signOut={() => {
    sessionStorage.removeItem(SESSION);
    window.location.hash = "";
    setCredential(null);
  }} />;
}

function Workspace({ credential, signOut }: { credential: Credential; signOut: () => void }) {
  const { page: requested, argument } = useRoute();
  const [revision, setRevision] = useState(0);
  const [event, setEvent] = useState<string | null>(null);
  const [searching, setSearching] = useState(false);
  const main = useRef<HTMLElement>(null);
  const theme = useTheme();
  const token = credential.access_token;
  const operator = ["OPERATOR", "ADMIN"].includes(credential.role);
  const refresh = () => setRevision(value => value + 1);
  const pages = navigation.filter(item => !item.roles || item.roles.includes(credential.role));
  const current = pages.find(item => item.key === requested) ?? pages[0];
  const page = current.key;
  const summary = useResource<Summary>("/dashboard/summary", token, 10000, revision);
  const critical = useResource<AlertRow[]>("/alerts?status=open&severity=CRITICAL&limit=20", token, 5000, revision);
  const urgent = critical.data ?? [];
  const counts: Record<string, number | undefined> = { alerts: summary.data?.open_alerts, review: summary.data?.pending };

  const previous = useRef(page);
  useEffect(() => {
    document.title = `${current.label} · Gate Monitor`;
    if (previous.current !== page) {
      main.current?.focus();
      window.scrollTo(0, 0);
    }
    previous.current = page;
    setEvent(null);
  }, [page]);
  useEffect(() => {
    function shortcut(key: KeyboardEvent) {
      if ((key.ctrlKey || key.metaKey) && key.key.toLowerCase() === "k") {
        key.preventDefault();
        // An open dialog keeps the keyboard until it is closed.
        if (!document.querySelector("dialog[open]")) setSearching(true);
      }
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, []);

  return <div className="shell">
    <aside className="sidebar"><Logo /><nav aria-label="Main navigation">
      {groups.map(group => <div className="nav-group" key={group}><small>{group}</small>
        {pages.filter(item => item.group === group).map(({ key, label, icon: Icon }) => <a key={key} href={`#/${key}`} title={label}
          aria-label={counts[key] ? `${label}, ${counts[key]} open` : label} aria-current={page === key ? "page" : undefined} className={page === key ? "active" : ""}>
          <Icon size={18} /><span>{label}</span>
          {!!counts[key] && <span className={`nav-count ${key === "alerts" && urgent.length ? "urgent" : ""}`}>{counts[key]! > 99 ? "99+" : counts[key]}</span>}
        </a>)}</div>)}
    </nav></aside>
    <div className="workspace"><header className="topbar">
      <button className="search-trigger" onClick={() => setSearching(true)}><Search size={15} />Search<span>vehicles and pages</span><kbd>Ctrl K</kbd></button>
      <div className="profile"><button className="icon-button" aria-label={theme.dark ? "Switch to light theme" : "Switch to dark theme"} onClick={theme.toggle}>
        {theme.dark ? <Sun size={17} /> : <Moon size={17} />}</button>
        <span className="avatar">{credential.username.slice(0, 2).toUpperCase()}</span>
        <div><strong>{credential.username}</strong><small>{credential.role.toLowerCase()}</small></div>
        <button className="icon-button" aria-label="Sign out" onClick={signOut}><LogOut size={17} /></button></div>
    </header>
      <div role="alert">{urgent[0] && page !== "alerts" && <div className="critical-banner"><ShieldAlert size={19} />
        <span><strong>{alertTitle(urgent[0])} <span className="plate">{urgent[0].registration_number}</span></strong> at {urgent[0].gate_id}
          {urgent[0].detail && `. ${urgent[0].detail}`}{urgent.length > 1 && ` (and ${urgent.length === 20 ? "19+" : urgent.length - 1} more)`}</span>
        <button onClick={() => setEvent(urgent[0].event_uuid)}>View evidence</button>
        <button onClick={() => { window.location.hash = "/alerts"; }}><ListChecks size={15} className="inline" /> Respond</button></div>}</div>
      <main className="content" ref={main} tabIndex={-1}>
        {page === "overview" && <Overview token={token} revision={revision} summary={summary.data} error={summary.error}
          operator={operator} refresh={refresh} selectEvent={setEvent} />}
        {page === "alerts" && <Alerts token={token} revision={revision} operator={operator} refresh={refresh} selectEvent={setEvent} />}
        {page === "watchlist" && <Watchlist token={token} revision={revision} refresh={refresh} />}
        {page === "audit" && <Audit token={token} revision={revision} />}
        {page === "counts" && <GateCounts token={token} revision={revision} refresh={refresh} operator={operator} selectEvent={setEvent} />}
        {page === "live" && <Live key={argument} token={token} selectEvent={setEvent} initialCamera={argument} />}
        {page === "sample" && <SampleReplay token={token} />}
        {page === "tracking" && <VehicleTracking key={argument} plate={argument} token={token} role={credential.role} revision={revision} selectEvent={setEvent}
          openCamera={id => { window.location.hash = `/live/${id}`; }} />}
        {page === "inside" && <Inside token={token} revision={revision} overstay={summary.data?.overstay_seconds} selectEvent={setEvent} />}
        {page === "history" && <History key="history" token={token} operator={operator} revision={revision} selectEvent={setEvent} />}
        {page === "review" && <History key="review" review token={token} revision={revision} selectEvent={setEvent} />}
        {page === "cameras" && <Cameras token={token} admin={credential.role === "ADMIN"} revision={revision} refresh={refresh} />}
      </main>
    </div>
    {event && <EventPanel key={event} id={event} token={token} operator={operator}
      close={() => setEvent(null)} onSaved={refresh} />}
    {searching && <CommandPalette pages={pages} token={token} close={() => setSearching(false)} />}
  </div>;
}

createRoot(document.getElementById("root")!).render(<App />);
