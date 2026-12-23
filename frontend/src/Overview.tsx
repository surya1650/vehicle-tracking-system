import { ArrowDownLeft, ArrowUpRight, ClipboardCheck, Hourglass, ParkingSquare, RefreshCw, Siren } from "lucide-react";
import { useState } from "react";
import { AlertList } from "./Alerts";
import { duration, number, useResource, when, type AlertRow, type Camera, type EventRow, type Summary } from "./api";
import { Badge, Empty, ErrorNote, EventTable } from "./components";
import { MovementChart } from "./MovementChart";

const stats = [
  ["inside", "Vehicles inside", ParkingSquare, "blue", "inside"],
  ["entries", "Entries today", ArrowDownLeft, "green", "history"],
  ["exits", "Exits today", ArrowUpRight, "blue", "history"],
  ["open_alerts", "Open alerts", Siren, "gold", "alerts"],
  ["pending", "Awaiting review", ClipboardCheck, "gold", "review"],
  ["overstays", "Overstays", Hourglass, "gold", "inside"],
] as const;

export function Overview({ token, revision, summary, error, operator, refresh, selectEvent }: {
  token: string; revision: number; summary?: Summary; error?: string; operator: boolean;
  refresh: () => void; selectEvent: (id: string) => void;
}) {
  const [range, setRange] = useState<"hourly" | "daily">("hourly");
  const events = useResource<EventRow[]>("/events?limit=6", token, 5000, revision);
  const alerts = useResource<AlertRow[]>("/alerts?status=open&limit=4", token, 5000, revision);
  const cameras = useResource<Camera[]>("/cameras", token, 10000, revision);
  const categories = Object.entries(summary?.categories || {}).sort((a, b) => b[1] - a[1]);
  const sum = categories.reduce((total, [, count]) => total + count, 0);
  return <>
    <header className="page-heading"><div><h1>Overview</h1>
      <p>{summary ? `${summary.date} · ${summary.timezone}` : "Plate-verified movements, visits, and camera activity."}</p></div>
      <button className="button secondary" onClick={refresh}><RefreshCw size={15} /> Refresh</button></header>
    {error && <ErrorNote message={error} />}
    <div className="stat-grid">{stats.map(([field, label, Icon, tone, page]) => <a href={`#/${page}`} key={field} className="card stat">
      <span className={`stat-icon ${tone}`}><Icon size={18} /></span><span className="stat-label">{label}</span>
      <strong>{summary ? number(summary[field]) : "—"}</strong>
      {field === "overstays" && summary && <small className="muted">Over {duration(summary.overstay_seconds)}</small>}
    </a>)}</div>
    {!!alerts.data?.length && <section className="card table-card"><div className="section-heading"><h2>Needs attention</h2>
      <a className="text-button" href="#/alerts">All alerts</a></div>
      <AlertList rows={alerts.data} token={token} operator={operator} selectEvent={selectEvent} saved={refresh} /></section>}
    <div className="overview-grid mt-4">
      <section className="card chart-card">
        <div className="section-heading"><h2>Movement volume</h2>
          <div className="segmented"><button aria-pressed={range === "hourly"} className={range === "hourly" ? "selected" : ""} onClick={() => setRange("hourly")}>Today</button>
          <button aria-pressed={range === "daily"} className={range === "daily" ? "selected" : ""} onClick={() => setRange("daily")}>7 days</button></div></div>
        {summary ? <MovementChart points={summary[range]} daily={range === "daily"} /> : !error && <Empty title="Loading movement data" />}
      </section>
      <section className="card chart-card">
        <div className="section-heading"><div><h2>Vehicle categories</h2><p>Today's verified entries</p></div></div>
        {sum ? <div className="mix">{categories.map(([kind, count]) =>
          <div key={kind}><div><span className="capitalize">{kind}</span><strong>{count}</strong></div>
            <div className="mix-track"><i style={{ width: `${count / sum * 100}%` }} /></div></div>)}</div>
          : <Empty title="No verified entries today" />}
      </section>
    </div>
    <section className="card table-card"><div className="section-heading"><h2>Recent activity</h2><a className="text-button" href="#/history">Movement history</a></div>
      {events.error && <ErrorNote message={events.error} />}
      {events.data ? <EventTable rows={events.data} onEvent={selectEvent} /> : !events.error && <Empty title="Loading activity" />}
    </section>
    <section className="card table-card"><div className="section-heading"><h2>Camera health</h2>
      {summary && <p>{summary.active_cameras} active · {summary.reconnecting_cameras} reconnecting · {summary.offline_cameras} offline</p>}</div>
      {cameras.error && <ErrorNote message={cameras.error} />}
      {cameras.data?.length ? <div className="camera-health">{cameras.data.map(camera => <a key={camera.id} href={`#/live/${camera.id}`}>
        <span><strong>{camera.name}</strong><small>{camera.last_seen ? `Last seen ${when(camera.last_seen)}` : "Never connected"}</small></span>
        <Badge value={camera.enabled ? camera.status : "DISABLED"} /></a>)}</div>
        : cameras.data && <Empty title="No cameras configured" />}
    </section>
  </>;
}
