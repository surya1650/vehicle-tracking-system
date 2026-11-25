import { useEffect, useRef, useState } from "react";
import { api, useResource } from "./api";
import { ErrorNote } from "./components";
import { JourneyReplay } from "./JourneyReplay";

type TrackBox = [id: number, left: number, top: number, right: number, bottom: number];
type HighwaySample = {
  camera_id: string; source_video_id: number; width: number; height: number; fps: number;
  frames: TrackBox[][]; tracks: number[];
};

const project = "https://ecosystem.supervisely.com/projects/static-camera-vehicle-tracking-sample";
const samplePath = "/samples/highway";

export function SampleReplay({ token }: { token: string }) {
  const [replay, setReplay] = useState<"journey" | "highway">("journey");
  return <>
    <div className="segmented replay-selector" aria-label="Sample dataset">
      <button className={replay === "journey" ? "selected" : ""} aria-pressed={replay === "journey"}
        onClick={() => setReplay("journey")}>15-vehicle OCR test</button>
      <button className={replay === "highway" ? "selected" : ""} aria-pressed={replay === "highway"}
        onClick={() => setReplay("highway")}>Highway tracking</button>
    </div>
    {replay === "journey" ? <JourneyReplay token={token} /> : <HighwayReplay token={token} />}
  </>;
}

function HighwayReplay({ token }: { token: string }) {
  const resource = useResource<HighwaySample>(samplePath, token);
  const sample = resource.data;
  const video = useRef<HTMLVideoElement>(null);
  const [frame, setFrame] = useState(0);
  const [track, setTrack] = useState("");
  const [videoError, setVideoError] = useState(false);

  useEffect(() => {
    const element = video.current;
    if (!sample || !element?.requestVideoFrameCallback) return;
    let callback: number;
    const updateFrame: VideoFrameRequestCallback = (_time, info) => {
      setFrame(Math.round(info.mediaTime * sample.fps));
      callback = element.requestVideoFrameCallback(updateFrame);
    };
    callback = element.requestVideoFrameCallback(updateFrame);
    return () => element.cancelVideoFrameCallback(callback);
  }, [sample]);

  const boxes = sample?.frames[Math.min(frame, sample.frames.length - 1)] || [];
  return <>
    <header className="page-heading"><div><h1>Highway sample replay</h1>
      <p>Explore vehicle tracks annotated by Supervisely.</p></div>
      <a className="button secondary" href={project} target="_blank" rel="noreferrer">Supervisely project</a>
    </header>
    {resource.error && <ErrorNote message={resource.errorStatus === 404
      ? "Import the sample on this host with python -m validation.supervisely_sample."
      : resource.error} />}
    {!sample && !resource.error && <p className="muted" role="status">Loading sample…</p>}
    {sample && <section className="card sample-card">
      <div className="section-heading sample-heading">
        <div><h2>Highway camera</h2>
          <p>Camera ID <code>{sample.camera_id}</code> · Supervisely video {sample.source_video_id}</p></div>
        <label>Highlight track <select value={track} onChange={event => setTrack(event.target.value)}>
          <option value="">All tracks</option>
          {sample.tracks.map(id => <option key={id} value={id}>{id}</option>)}
        </select></label>
      </div>
      <div className="sample-video" style={{ aspectRatio: `${sample.width} / ${sample.height}` }}>
        <video ref={video} controls playsInline preload="metadata" aria-label="Annotated highway camera recording"
          src={`${api}${samplePath}/video`} onError={() => setVideoError(true)}
          onSeeked={event => setFrame(Math.round(event.currentTarget.currentTime * sample.fps))}
          onTimeUpdate={event => {
            if (!event.currentTarget.requestVideoFrameCallback) {
              setFrame(Math.floor(event.currentTarget.currentTime * sample.fps));
            }
          }} />
        <div className="sample-overlay" aria-hidden="true">
          {boxes.filter(([id]) => !track || String(id) === track).map(([id, left, top, right, bottom]) => (
            <span className="sample-box" key={id} style={{
              left: `${left / sample.width * 100}%`, top: `${top / sample.height * 100}%`,
              width: `${(right - left) / sample.width * 100}%`, height: `${(bottom - top) / sample.height * 100}%`,
            }}><span>{id}</span></span>
          ))}
        </div>
      </div>
      {videoError && <ErrorNote message="The sample video could not play in this browser." />}
      <div className="sample-stats"><span>{sample.tracks.length} annotated tracks</span>
        <span>{boxes.length} visible vehicles</span><span>{sample.width} × {sample.height} · {sample.fps} fps</span></div>
    </section>}
  </>;
}
