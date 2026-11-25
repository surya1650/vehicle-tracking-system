import { ArrowDownLeft, ArrowUpRight } from "lucide-react";
import { useState, type FormEvent } from "react";
import { number, percent, request, useResource, type Crossing, type CrossingDirection, type GateCountReport } from "./api";
import { Badge, Dialog, Empty, ErrorNote, Pager } from "./components";
import { MovementChart } from "./Overview";

const pageSize = 30;
const types = ["car", "motorcycle", "bus", "truck", "unknown"];

function ReviewCrossing({ crossing, token, close, saved }: {
  crossing: Crossing; token: string; close: () => void; saved: () => void;
}) {
  const [notes, setNotes] = useState("");
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const action = crossing.excluded ? "Restore crossing" : "Exclude crossing";

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setWorking(true);
    setError("");
    try {
      await request<void>(`/crossings/${crossing.event_uuid}/review`, token, {
        method: "PUT", body: JSON.stringify({ excluded: !crossing.excluded, notes: notes.trim() }),
      });
      saved();
    } catch (reason) {
      setError((reason as Error).message);
      setWorking(false);
    }
  }

  return <Dialog title={action} close={close}>
    <form className="gate-review-form" onSubmit={submit}>
      <p className="muted">{crossing.camera_id} · Track {crossing.track_id}</p>
      <label>Reason<input required maxLength={120} value={notes} onChange={event => setNotes(event.target.value)} /></label>
      {error && <ErrorNote message={error} />}
      <button className="button primary" disabled={working || !notes.trim()}>{working ? "Saving…" : action}</button>
    </form>
  </Dialog>;
}

export function GateCounts({ token, revision, refresh, operator, selectEvent }: {
  token: string; revision: number; refresh: () => void; operator: boolean; selectEvent: (id: string) => void;
}) {
  const [day, setDay] = useState("");
  const [gate, setGate] = useState("");
  const [direction, setDirection] = useState<CrossingDirection | "">("");
  const [vehicleType, setVehicleType] = useState("");
  const [excluded, setExcluded] = useState(false);
  const [page, setPage] = useState(0);
  const [review, setReview] = useState<Crossing>();
  const [message, setMessage] = useState("");
  const query = new URLSearchParams();
  if (day) query.set("day", day);
  if (gate) query.set("gate", gate);
  const report = useResource<GateCountReport>(`/crossings/report?${query}`, token, 15000, revision);
  if (direction) query.set("direction", direction);
  if (vehicleType) query.set("vehicle_type", vehicleType);
  if (excluded) query.set("include_excluded", "true");
  query.set("limit", String(pageSize));
  query.set("offset", String(page * pageSize));
  const crossingList = useResource<Crossing[]>(`/crossings?${query}`, token, 15000, revision);
  const rows = crossingList.data;
  const data = report.data;
  const gates = data?.gates ?? [];
  const clock = data ? new Intl.DateTimeFormat(undefined, { timeZone: data.timezone, timeStyle: "medium" }) : null;

  function filterCrossings(type: string, movement: CrossingDirection) {
    setVehicleType(type);
    setDirection(movement);
    setPage(0);
    document.getElementById("crossing-log")?.scrollIntoView({ block: "start" });
  }

  return <>
    <header className="page-heading"><div><h1>Gate counts</h1>
      <p>Daily entries and exits from camera crossings.</p></div></header>
    <div className="card gate-count-filters">
      <label>Report date<input aria-label="Report date" type="date" value={day || data?.date || ""}
        onChange={event => { setDay(event.target.value); setPage(0); }} /></label>
      <label>Gate<select value={gate} onChange={event => { setGate(event.target.value); setPage(0); }}>
        <option value="">All gates</option>
        {gate && !gates.some(item => item.id === gate) && <option value={gate}>{gate}</option>}
        {gates.map(item => <option value={item.id} key={item.id}>{item.name} ({item.id})</option>)}
      </select></label>
      {data && <p className="muted">Site time · {data.timezone}</p>}
    </div>
    {report.error && <ErrorNote message={report.error} />}
    {!data && !report.error && <p className="muted" role="status">Loading gate counts…</p>}
    {data && <>
      <div className="gate-count-stats">
        <div className="card stat"><span className="stat-icon green"><ArrowDownLeft size={17} /></span>
          <span className="stat-label">Entered</span><strong>{number(data.entries)}</strong></div>
        <div className="card stat"><span className="stat-icon blue"><ArrowUpRight size={17} /></span>
          <span className="stat-label">Exited</span><strong>{number(data.exits)}</strong></div>
      </div>
      <div className="overview-grid">
        <section className="card chart-card"><div className="section-heading"><h2>Crossings by hour</h2></div>
          <MovementChart points={data.hourly} daily={false} />
          <div className="legend"><span><i className="entry" />Entries</span><span><i className="exit" />Exits</span></div>
        </section>
        <section className="card gate-category-card"><div className="section-heading"><h2>Vehicle types</h2></div>
          <div className="table-wrap"><table><thead><tr><th>Type</th><th>Entered</th><th>Exited</th></tr></thead>
            <tbody>{data.categories.map(({ vehicle_type, entries, exits }) => <tr key={vehicle_type}>
              <td className="capitalize">{vehicle_type}</td>
              <td>{entries ? <button className="text-button" aria-label={`View ${vehicle_type} entries`}
                onClick={() => filterCrossings(vehicle_type, "IN")}>{number(entries)}</button> : "0"}</td>
              <td>{exits ? <button className="text-button" aria-label={`View ${vehicle_type} exits`}
                onClick={() => filterCrossings(vehicle_type, "OUT")}>{number(exits)}</button> : "0"}</td>
            </tr>)}</tbody>
          </table></div>
        </section>
      </div>
    </>}
    <section className="card table-card" id="crossing-log"><div className="section-heading"><h2>Crossing log</h2></div>
      <div className="gate-count-filters">
        <label>Direction<select value={direction} onChange={event => { setDirection(event.target.value as CrossingDirection | ""); setPage(0); }}>
          <option value="">All directions</option><option value="IN">Entries</option><option value="OUT">Exits</option>
        </select></label>
        <label>Vehicle type<select value={vehicleType} onChange={event => { setVehicleType(event.target.value); setPage(0); }}>
          <option value="">All types</option>{types.map(type => <option key={type} value={type}>{type}</option>)}
        </select></label>
        <label className="check-label"><input type="checkbox" checked={excluded}
          onChange={event => { setExcluded(event.target.checked); setPage(0); }} />Include excluded crossings</label>
      </div>
      {message && <p className="form-status" role="status">{message}</p>}
      {crossingList.error && <ErrorNote message={crossingList.error} />}
      {rows?.length ? <div className="table-wrap"><table>
        <thead><tr><th>Time</th><th>Direction</th><th>Vehicle</th><th>Gate and camera</th><th>Track</th><th>Status</th>
          <th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{rows.map(row => <tr key={row.event_uuid}>
          <td><time dateTime={row.timestamp}>{clock?.format(new Date(row.timestamp)) || row.timestamp}</time></td>
          <td><Badge value={row.direction} /></td>
          <td><span className="capitalize">{row.vehicle_type || "Unknown"}</span>
            {row.class_confidence !== null && <small className="subtle">{percent(row.class_confidence)} confidence</small>}</td>
          <td>{row.gate_id}<small className="subtle">{row.camera_id}</small></td><td>{row.track_id}</td>
          <td><Badge value={row.excluded ? "EXCLUDED" : "COUNTED"} /></td>
          <td><div className="record-actions">
            {row.recognition_event && <button className="text-button" onClick={() => selectEvent(row.event_uuid)}>Recognition</button>}
            {operator && <button className="text-button" onClick={() => setReview(row)}>{row.excluded ? "Restore" : "Exclude"}</button>}
          </div></td>
        </tr>)}</tbody>
      </table></div> : !crossingList.error && <Empty title={rows ? "No crossings match these filters" : "Loading crossings"} />}
      {rows && <Pager page={page} length={rows.length} size={pageSize} onPage={setPage} />}
    </section>
    {review && <ReviewCrossing crossing={review} token={token} close={() => setReview(undefined)} saved={() => {
      setMessage(review.excluded ? "Crossing restored to the report." : "Crossing excluded from the report.");
      setReview(undefined);
      refresh();
    }} />}
  </>;
}
