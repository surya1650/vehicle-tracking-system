import { Info, OctagonAlert, TriangleAlert } from "lucide-react";
import { useState, type FormEvent } from "react";
import { request, useResource, when, type AlertRow } from "./api";
import { Badge, Dialog, Empty, ErrorNote, Pager, PlateLink } from "./components";

const PAGE_SIZE = 20;
const icons = { CRITICAL: OctagonAlert, WARNING: TriangleAlert, NOTICE: Info };
const titles: Record<string, string> = {
  WATCHLIST_HIT: "Watchlist vehicle", WATCHLIST_POSSIBLE: "Possible watchlist vehicle",
  DUPLICATE_ENTRY: "Entered twice without an exit", UNMATCHED_EXIT: "Exited without an entry",
};
export const alertTitle = (alert: AlertRow) => titles[alert.kind] || alert.kind;
const movement = { IN: "Entry", OUT: "Exit", SIGHTING: "Sighting" };

function Acknowledge({ alert, token, close, saved }: {
  alert: AlertRow; token: string; close: () => void; saved: () => void;
}) {
  const [notes, setNotes] = useState("");
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setWorking(true);
    setError("");
    try {
      await request(`/alerts/${alert.id}/acknowledge`, token, { method: "POST", body: JSON.stringify({ notes }) });
      saved();
    } catch (reason) {
      setError((reason as Error).message);
      setWorking(false);
    }
  }
  return <Dialog title="Acknowledge alert" close={close}>
    <form className="gate-review-form" onSubmit={submit}>
      <p className="muted">{alertTitle(alert)} · <span className="plate">{alert.registration_number}</span></p>
      <label>Action taken<input required autoFocus maxLength={500} value={notes} onChange={event => setNotes(event.target.value)} /></label>
      {error && <ErrorNote message={error} />}
      <button className="button primary" disabled={working || !notes.trim()}>{working ? "Saving…" : "Acknowledge"}</button>
    </form>
  </Dialog>;
}

export function AlertList({ rows, token, operator, selectEvent, saved }: {
  rows: AlertRow[]; token: string; operator: boolean; selectEvent: (id: string) => void; saved: () => void;
}) {
  const [selected, setSelected] = useState<AlertRow>();
  return <>
    <ul>{rows.map(alert => {
      const Icon = icons[alert.severity];
      return <li key={alert.id} className="alert-row">
        <span className={`alert-icon ${alert.severity}`}><Icon size={18} /></span>
        <div><strong>{alertTitle(alert)}</strong> <PlateLink plate={alert.registration_number} /> {alert.severity !== "NOTICE" && <Badge value={alert.severity} />}
          <p>{alert.detail && <>{alert.detail} · </>}{movement[alert.direction]} at {alert.gate_id} · {when(alert.timestamp)}</p>
          {alert.acknowledged_at && <p>Acknowledged by {alert.acknowledged_by}, {when(alert.acknowledged_at)}{alert.acknowledgement_notes && `: ${alert.acknowledgement_notes}`}</p>}
        </div>
        <div className="record-actions"><button className="text-button" onClick={() => selectEvent(alert.event_uuid)}>Evidence</button>
          {operator && !alert.acknowledged_at && <button className="button secondary" onClick={() => setSelected(alert)}>Acknowledge</button>}</div>
      </li>;
    })}</ul>
    {selected && <Acknowledge alert={selected} token={token} close={() => setSelected(undefined)}
      saved={() => { setSelected(undefined); saved(); }} />}
  </>;
}

export function Alerts({ token, revision, operator, refresh, selectEvent }: {
  token: string; revision: number; operator: boolean; refresh: () => void; selectEvent: (id: string) => void;
}) {
  const [status, setStatus] = useState<"open" | "acknowledged">("open");
  const [severity, setSeverity] = useState("");
  const [page, setPage] = useState(0);
  const params = new URLSearchParams({ status, limit: String(PAGE_SIZE), offset: String(page * PAGE_SIZE) });
  if (severity) params.set("severity", severity);
  const { data, error } = useResource<AlertRow[]>(`/alerts?${params}`, token, 5000, revision);
  return <>
    <header className="page-heading"><div><h1>Alerts</h1><p>Watchlist matches and movements that do not add up.</p></div></header>
    <section className="card"><div className="section-heading">
      <div className="segmented">{(["open", "acknowledged"] as const).map(value => <button key={value} aria-pressed={status === value}
        className={`capitalize ${status === value ? "selected" : ""}`} onClick={() => { setStatus(value); setPage(0); }}>{value}</button>)}</div>
      <label className="camera-selector"><select aria-label="Severity" value={severity} onChange={event => { setSeverity(event.target.value); setPage(0); }}>
        <option value="">All severities</option><option value="CRITICAL">Critical</option><option value="WARNING">Warning</option><option value="NOTICE">Notice</option>
      </select></label></div>
      {error && <ErrorNote message={error} />}
      {data ? data.length ? <AlertList rows={data} token={token} operator={operator} selectEvent={selectEvent} saved={refresh} />
        : <Empty title={status === "open" ? "No open alerts" : "Nothing acknowledged yet"} /> : !error && <Empty title="Loading alerts" />}
      {data && <Pager page={page} length={data.length} size={PAGE_SIZE} onPage={setPage} />}
    </section>
  </>;
}
