import { useState } from "react";
import { readable, useResource, when, type AuditRow } from "./api";
import { Empty, ErrorNote, Pager } from "./components";

const PAGE_SIZE = 50;
const show = (value: unknown) => value === null || value === "" ? "none" : typeof value === "object" ? JSON.stringify(value) : String(value);

export function Audit({ token, revision }: { token: string; revision: number }) {
  const [page, setPage] = useState(0);
  const { data, error } = useResource<AuditRow[]>(`/audit?limit=${PAGE_SIZE}&offset=${page * PAGE_SIZE}`, token, 15000, revision);
  return <>
    <header className="page-heading"><div><h1>Audit log</h1><p>Sign-ins, submissions, corrections, and configuration changes.</p></div></header>
    <section className="card table-card">
      {error && <ErrorNote message={error} />}
      {data?.length ? <div className="table-wrap"><table><thead><tr><th>Time</th><th>Account</th><th>Action</th><th>Details</th></tr></thead>
        <tbody>{data.map((row, index) => <tr key={`${row.timestamp}-${index}`}><td>{when(row.timestamp)}</td><td>{row.actor}</td>
          <td className="first-letter:uppercase">{readable(row.action)}</td>
          <td className="audit-details">{Object.entries(row.details).map(([key, value]) => `${readable(key)}: ${show(value)}`).join(" · ") || "—"}</td></tr>)}</tbody>
      </table></div> : !error && <Empty title={data ? "No audit records" : "Loading audit log"} />}
      {data && <Pager page={page} length={data.length} size={PAGE_SIZE} onPage={setPage} />}
    </section>
  </>;
}
