import { Plus } from "lucide-react";
import { useState, type FormEvent } from "react";
import { request, useResource, when, type WatchlistEntry } from "./api";
import { Badge, Dialog, Empty, ErrorNote, Pager, PlateLink } from "./components";

const PAGE_SIZE = 20;
const blank = { plate: "", level: "BLOCK", reason: "", expires: "" };

export function Watchlist({ token, revision, refresh }: { token: string; revision: number; refresh: () => void }) {
  const [form, setForm] = useState(blank);
  const [page, setPage] = useState(0);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [removing, setRemoving] = useState<WatchlistEntry>();
  const list = useResource<WatchlistEntry[]>(`/watchlist?limit=${PAGE_SIZE}&offset=${page * PAGE_SIZE}`, token, 15000, revision);
  const change = (key: keyof typeof blank, value: string) => setForm(current => ({ ...current, [key]: value }));
  async function send(path: string, options: RequestInit) {
    setWorking(true);
    setError("");
    try {
      await request<void>(path, token, options);
      refresh();
      return true;
    } catch (reason) {
      setError((reason as Error).message);
      return false;
    } finally {
      setWorking(false);
    }
  }
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const body = { level: form.level, reason: form.reason, expires_at: form.expires ? new Date(form.expires).toISOString() : null };
    if (await send(`/watchlist/${form.plate}`, { method: "PUT", body: JSON.stringify(body) })) setForm(blank);
  }
  return <>
    <header className="page-heading"><div><h1>Watchlist</h1>
      <p>New movements by a listed vehicle raise an alert. Reads that differ only by easily confused characters are flagged for checking.</p></div></header>
    <form className="card watch-form" onSubmit={save}>
      <label>Registration<input className="plate" required maxLength={24} spellCheck={false} value={form.plate}
        onChange={event => change("plate", event.target.value.toUpperCase().replace(/[^A-Z0-9]/g, ""))} /></label>
      <label>Level<select value={form.level} onChange={event => change("level", event.target.value)}>
        <option value="BLOCK">Block (critical)</option><option value="WATCH">Watch (warning)</option></select></label>
      <label>Reason<input required maxLength={120} value={form.reason} onChange={event => change("reason", event.target.value)} /></label>
      <label>Expires (optional)<input type="datetime-local" value={form.expires} onChange={event => change("expires", event.target.value)} /></label>
      <button className="button primary" disabled={working || !form.reason.trim()}><Plus size={15} /> Save</button>
      {error && !removing && <ErrorNote message={error} />}
    </form>
    <section className="card table-card">
      {list.error && <ErrorNote message={list.error} />}
      {list.data?.length ? <div className="table-wrap"><table>
        <thead><tr><th>Registration</th><th>Level</th><th>Reason</th><th>On site</th><th>Expires</th><th>Updated</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>{list.data.map(row => <tr key={row.registration_number}><td><PlateLink plate={row.registration_number} /></td>
          <td><Badge value={row.active ? row.level : "EXPIRED"} /></td><td>{row.reason}</td><td>{row.inside ? "Inside now" : "No"}</td>
          <td>{row.expires_at ? when(row.expires_at) : "Never"}</td><td>{when(row.updated_at)}<div className="subtle">{row.updated_by}</div></td>
          <td><button className="text-button" onClick={() => { setError(""); setRemoving(row); }}>Remove</button></td></tr>)}</tbody>
      </table></div> : !list.error && <Empty title={list.data ? "No vehicles on the watchlist" : "Loading watchlist"} />}
      {list.data && <Pager page={page} length={list.data.length} size={PAGE_SIZE} onPage={setPage} />}
    </section>
    {removing && <Dialog title="Remove from watchlist" close={() => setRemoving(undefined)}>
      <div className="gate-review-form"><p><span className="plate">{removing.registration_number}</span> will stop raising alerts. Existing alerts stay.</p>
        {error && <ErrorNote message={error} />}
        <button className="button primary" disabled={working} onClick={async () => {
          if (await send(`/watchlist/${removing.registration_number}`, { method: "DELETE" })) setRemoving(undefined);
        }}>Remove vehicle</button></div>
    </Dialog>}
  </>;
}
