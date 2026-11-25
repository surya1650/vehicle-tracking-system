import { useRef, useState } from "react";
import { api, percent, readable, useProtectedImage, useResource } from "./api";
import { Badge, Empty, ErrorNote } from "./components";

type ReplayEvent = {
  timestamp: string; camera_id: string; event: "IN" | "OUT" | "PARKED"; vehicle_id: string;
  frame: number; registration: string; bay: string;
};
type OcrEvent = {
  camera_id: string; vehicle_id: string; exact_frames: number;
  samples: { frame: number; plates: { raw_text: string | null; ocr_confidence: number | null }[] }[];
};
type Replay = {
  date: string; timezone: string; fps: number; entries: number; exits: number; parked: number;
  cameras: { camera_id: string; start_time: string; duration_seconds: number }[];
  events: ReplayEvent[];
  ocr: { frames_tested: number; exact_frames: number; results: OcrEvent[] } | null;
  worker: { observed: { frame_number: number; plate_number: string | null; verification_status: string; reason: string }[] } | null;
};

const path = "/samples/journey";
const cameraName = (id: string) => id.replaceAll("-", " ").replace(/^./, character => character.toUpperCase());

function ReplayPlate({ event, token }: { event: ReplayEvent; token: string }) {
  const image = useProtectedImage(`${path}/${event.camera_id}/plates/${event.vehicle_id}`, token);
  return image ? <img className="replay-plate" src={image} alt={`Plate crop for ${event.registration}`} />
    : <p className="muted">Plate crop unavailable</p>;
}

export function JourneyReplay({ token }: { token: string }) {
  const { data, error, errorStatus } = useResource<Replay>(path, token);
  const video = useRef<HTMLVideoElement>(null);
  const pendingSeek = useRef<{ key: string; seconds: number } | null>(null);
  const [camera, setCamera] = useState("entry-gate");
  const [version, setVersion] = useState<"annotated" | "input">("annotated");
  const [selected, setSelected] = useState<string>();
  const [videoError, setVideoError] = useState(false);
  const events = data?.events.filter(event => event.camera_id === camera) ?? [];
  const event = events.find(item => item.vehicle_id === selected) || events[0];
  const result = data?.ocr?.results.find(item => item.camera_id === camera && item.vehicle_id === event?.vehicle_id);
  const worker = camera === "entry-gate" && data && event
    ? data.worker?.observed.find(item => Math.abs(item.frame_number - event.frame) <= data.fps) : undefined;
  const siteTime = data ? new Intl.DateTimeFormat(undefined, { timeZone: data.timezone, timeStyle: "medium" }) : null;

  function jump(target: ReplayEvent, frame = target.frame) {
    if (!data) return;
    const seconds = frame / data.fps;
    if (camera === target.camera_id && video.current && video.current.readyState >= 1) {
      video.current.currentTime = seconds;
      video.current.pause();
    } else {
      pendingSeek.current = { key: `${target.camera_id}-${version}`, seconds };
    }
    setCamera(target.camera_id);
    setSelected(target.vehicle_id);
    setVideoError(false);
  }

  return <>
    <header className="page-heading"><div><h1>15-vehicle OCR replay</h1>
      <p>Synthetic footage with timestamped gate and parking events.</p></div></header>
    {error && <ErrorNote message={errorStatus === 404 ? "The OCR test pack is unavailable on this portal host." : error} />}
    {!data && !error && <p className="muted" role="status">Loading OCR test replay…</p>}
    {data && <>
      <div className="card replay-summary" aria-label="Replay totals">
        <span><strong>{data.entries}</strong> expected entries</span>
        <span><strong>{data.exits}</strong> expected exits</span>
        <span><strong>{data.parked}</strong> expected parked</span>
        {data.ocr && <span><strong>{data.ocr.exact_frames}/{data.ocr.frames_tested}</strong> exact OCR frames</span>}
      </div>
      <div className="replay-grid">
        <section className="card sample-card">
          <div className="section-heading sample-heading">
            <label>Camera<select value={camera} onChange={change => {
              pendingSeek.current = null;
              setSelected(undefined);
              setVideoError(false);
              setCamera(change.target.value);
            }}>
              {data.cameras.map(item => <option key={item.camera_id} value={item.camera_id}>{cameraName(item.camera_id)}</option>)}
            </select></label>
            <label>Video<select value={version} onChange={change => {
              const nextVersion = change.target.value as "annotated" | "input";
              const seconds = pendingSeek.current?.seconds ?? video.current?.currentTime ?? 0;
              pendingSeek.current = { key: `${camera}-${nextVersion}`, seconds };
              setVersion(nextVersion);
              setVideoError(false);
            }}><option value="annotated">Annotated</option><option value="input">Clean input</option></select></label>
          </div>
          <div className="sample-video replay-video">
            <video key={`${camera}-${version}`} ref={video} controls playsInline preload="metadata"
              aria-label={`${cameraName(camera)} ${version === "input" ? "clean" : "annotated"} recording`}
              src={`${api}${path}/${camera}/video/${version}`} onError={() => setVideoError(true)}
              onLoadedMetadata={load => {
                if (pendingSeek.current?.key === `${camera}-${version}`) {
                  load.currentTarget.currentTime = pendingSeek.current.seconds;
                  pendingSeek.current = null;
                }
              }} />
          </div>
          {videoError && <ErrorNote message="This replay video could not be loaded." />}
          <div className="sample-stats"><span>{data.date} · {data.timezone}</span>
            <span>{data.fps} fps</span></div>
        </section>
        <section className="card replay-details">
          <div className="section-heading"><h2>Plate inspection</h2></div>
          {event ? <div className="replay-details-body">
            <div><p className="muted">Expected registration · {event.vehicle_id}</p>
              <strong className="plate">{event.registration}</strong></div>
            <ReplayPlate key={`${camera}-${event.vehicle_id}`} event={event} token={token} />
            {result ? <>
              <p><strong>{result.exact_frames}/{result.samples.length} exact reads</strong> on sampled vehicle crops</p>
              <ul className="replay-reads">{result.samples.map(sample => <li key={sample.frame}>
                <button type="button" className="text-button" onClick={() => jump(event, sample.frame)}>Frame {sample.frame}</button>
                <span>{sample.plates.length ? sample.plates.map((plate, index) => <span key={index}>
                  <code>{plate.raw_text || "Unreadable"}</code> <small>{percent(plate.ocr_confidence)}</small>
                </span>) : "No plate detected"}</span>
              </li>)}</ul>
            </> : <p className="muted">OCR measurements are unavailable for this event.</p>}
            {worker && <div className="replay-worker"><strong>Full worker check</strong> <Badge value={worker.verification_status} />
              <p><code>{worker.plate_number || "No plate read"}</code> · {readable(worker.reason)}</p></div>}
            <div><strong>Same vehicle in other views</strong>
              <div className="replay-related">{data.events.filter(item => item.vehicle_id === event.vehicle_id && item.camera_id !== camera)
                .map(item => <button type="button" className="button secondary" key={item.camera_id} onClick={() => jump(item)}>
                  {cameraName(item.camera_id)}
                </button>)}</div>
            </div>
          </div> : <Empty title="No labeled events for this camera" />}
        </section>
      </div>
      <section className="card table-card">
        <div className="section-heading"><h2>{cameraName(camera)} events</h2></div>
        <div className="table-wrap"><table><thead><tr><th>Site time</th><th>Vehicle</th><th>Plate</th><th>Event</th><th>Bay</th></tr></thead>
          <tbody>{events.map(item => <tr key={item.vehicle_id} className={event?.vehicle_id === item.vehicle_id ? "replay-active" : undefined}>
            <td><button type="button" className="text-button" onClick={() => jump(item)} aria-label={`Seek to ${item.registration}`}>
              {siteTime?.format(new Date(item.timestamp))}
            </button></td><td>{item.vehicle_id}</td><td><code>{item.registration}</code></td>
            <td><Badge value={item.event} /></td><td>{item.bay || "—"}</td>
          </tr>)}</tbody>
        </table></div>
      </section>
    </>}
  </>;
}
