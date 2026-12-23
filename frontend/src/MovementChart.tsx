import type { MovementPoint } from "./api";

export function chartTop(highest: number) {
  // The axis shows zero, the midpoint, and the top, so the top must halve to a whole number.
  if (highest <= 2) return 2;
  const magnitude = 10 ** Math.floor(Math.log10(highest));
  return [1, 2, 4, 6, 8, 10].map(step => step * magnitude).find(top => top >= highest && top % 2 === 0) ?? magnitude * 10;
}

export function MovementChart({ points, daily }: { points: MovementPoint[]; daily: boolean }) {
  const top = chartTop(Math.max(...points.flatMap(point => [point.entries, point.exits])));
  const unit = daily ? "Date" : "Hour";
  return <>
    <div className="chart" aria-hidden="true">
      <div className="chart-scale"><span>{top}</span><span>{top / 2}</span><span>0</span></div>
      <div className="chart-plot">{points.map((item, index) => <div className="chart-column" key={item.label}>
        <span className="bar entry" style={{ height: `${item.entries / top * 100}%` }} />
        <span className="bar exit" style={{ height: `${item.exits / top * 100}%` }} />
        <div className={`chart-tip ${index < points.length / 2 ? "after" : "before"}`}><strong>{item.label}</strong>
          <span><i className="entry" />{item.entries} entries</span><span><i className="exit" />{item.exits} exits</span></div>
      </div>)}</div>
      <div className="chart-axis">{points.map((item, index) => <span key={item.label}>
        {daily ? item.label.slice(5) : index % 4 === 0 ? item.label : ""}</span>)}</div>
    </div>
    <div className="legend"><span><i className="entry" />Entries</span><span><i className="exit" />Exits</span></div>
    <details className="chart-data"><summary>View as table</summary><div className="table-wrap"><table>
      <thead><tr><th>{unit}</th><th>Entries</th><th>Exits</th></tr></thead>
      <tbody>{points.map(item => <tr key={item.label}><td>{item.label}</td><td>{item.entries}</td><td>{item.exits}</td></tr>)}</tbody>
    </table></div></details>
  </>;
}
