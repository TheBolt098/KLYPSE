"use client";

import { editorHref } from "@/lib/studio-routes"
import { Activity, Clapperboard, Crosshair, Link2, Play, Radio, Scissors, Settings2, Square, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import type { CSSProperties, FormEvent } from "react";
import { useStudio } from "@/stores/studio";
import { sampleProjects } from "@/data/studio";
import { WorkflowDialog } from "../workflow/dialog";
import common from "../workflow/workspace.module.css";
import { clock, moments, transcript, waveform } from "./demo";
import styles from "./live.module.css";

function identifySource(value: string) {
  if (!URL.canParse(value)) return null;
  const { protocol, username, password, hostname } = new URL(value);
  if (!["https:", "http:"].includes(protocol) || username || password) return null;
  const domain = hostname.replace(/^(www\.|m\.)/, "");
  if (["youtube.com", "youtu.be"].includes(domain)) return "YouTube";
  if (domain === "twitch.tv") return "Twitch";
  if (domain === "kick.com") return "Kick";
  return hostname;
}

export function Live() {
  const video = useRef<HTMLVideoElement>(null);
  const clips = useStudio((state) => state.clips);
  const queuedIds = useStudio((state) => state.exportQueue);
  const creatorId = useStudio((state) => state.activeCreatorId);
  const captureProjectId = `live-demo-${creatorId}`;
  const queue = clips.filter((clip) => clip.projectId === captureProjectId && queuedIds.includes(clip.id));
  const [source, setSource] = useState("Demo footage");
  const [url, setUrl] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [running, setRunning] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [duration, setDuration] = useState(sampleProjects[0].duration);
  const [bufferSize, setBufferSize] = useState(45);
  const [showTranscript, setShowTranscript] = useState(true);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const populated = Math.min(elapsed, bufferSize);
  const barsFilled = Math.floor(populated / bufferSize * waveform.length);
  const visibleTranscript = transcript.filter((line) => line.at <= elapsed).slice(-3);
  const visibleMoments = moments.filter((moment) => moment.at <= elapsed);
  const canCapture = Number.isFinite(duration) && duration > 0;

  useEffect(() => {
    if (!running) return;
    const started = Date.now();
    const timer = window.setInterval(() => setElapsed(Math.floor((Date.now() - started) / 1000)), 400);
    return () => window.clearInterval(timer);
  }, [running]);

  function start(label: string) {
    setSource(label);
    setRunning(true);
    setElapsed(0);
    setNotice("");
    setError("");
    if (video.current) {
      video.current.currentTime = 0;
      void video.current.play().catch(() => setNotice("Use the preview’s play control to start playback."));
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const label = identifySource(url.trim());
    if (label) start(label);
    else setError("Enter a public stream URL starting with https:// or http://.");
  }

  function stop() {
    setRunning(false);
    video.current?.pause();
  }

  function capture(moment?: (typeof moments)[number]) {
    if (!canCapture) return;
    const store = useStudio.getState();
    const width = Math.min(duration, moment ? moment.at - moment.start : 8);
    const playhead = moment ? (moment.at % duration || duration) : video.current?.currentTime ?? 0;
    const end = Math.min(duration, Math.max(width, playhead));
    const start = end - width;
    const id = `live-${crypto.randomUUID()}`;
    if (!store.projects.some((project) => project.id === captureProjectId)) {
      store.addProject({
        id: captureProjectId, title: "Live demo captures", source: "sample", thumbnail: "/media/hero.webp",
        duration, size: 0, creatorId, createdAt: new Date().toISOString(), status: "ready",
      });
    }
    store.addClips([{
      id, projectId: captureProjectId, title: moment?.title ?? `Buffer capture ${clock(elapsed)}`,
      hook: "Made from sample footage in the live demo.", category: "Live demo", transcript: "", score: 0,
      start, end, thumbnail: "/media/hero.webp", selected: false,
    }]);
    store.toggleExport(id);
    setNotice("Sample clip added to the export queue.");
  }

  return (
    <section className={common.root}>
      <header className={common.heading}>
        <div>
          <div className={common.eyebrow}><Radio size={14} /> Live workspace</div>
          <h1>Live clipping</h1>
          <p>Follow the broadcast. Keep the moments worth cutting.</p>
        </div>
        <span className={common.tag}>Frontend demo</span>
      </header>

      <div className={`${common.panel} ${styles.setup}`}>
        <form className={styles.sourceForm} onSubmit={submit} noValidate>
          <div className={styles.sourceField}>
            <label htmlFor="stream-url">Stream URL</label>
            <div className={styles.input}>
              <Link2 size={16} aria-hidden="true" />
              <input id="stream-url" type="url" inputMode="url" placeholder="YouTube, Twitch or Kick URL" autoComplete="off" value={url} onChange={(event) => { setUrl(event.target.value); setError(""); }} disabled={running} aria-invalid={!!error} aria-describedby={error ? "stream-url-error" : undefined} />
            </div>
            {error && <p className={common.error} id="stream-url-error" role="alert">{error}</p>}
          </div>
          {running
            ? <button type="button" className={common.secondary} onClick={stop}><Square size={14} /> Stop demo</button>
            : <button type="submit" className={common.primary}><Play size={14} /> Start demo</button>}
        </form>
        <div className={styles.setupActions}>
          {!running && <button type="button" className={common.secondary} onClick={() => start("Demo footage")}>Use demo footage</button>}
          <button type="button" className={common.icon} aria-label="Stream settings" title="Stream settings" onClick={() => setSettingsOpen(true)}><Settings2 size={17} /></button>
        </div>
      </div>

      <div className={styles.grid}>
        <div className={`${common.panel} ${styles.monitor}`}>
          <header className={styles.strip}>
            <strong><Crosshair size={16} /> Preview monitor</strong>
            <span className={styles.states}><span className={styles.feed} data-running={running}><i />{running ? "Demo running" : "Standby"}</span><span>Recording off</span></span>
          </header>
          <div className={styles.screen}>
            <video ref={video} muted loop controls playsInline preload="metadata" poster="/media/hero.webp" src="/media/sample.mp4" aria-label="Sample stream footage" onLoadedMetadata={(event) => {
              const seconds = event.currentTarget.duration;
              if (Number.isFinite(seconds) && seconds > 0) setDuration(seconds);
            }} onError={() => setNotice("Sample video unavailable. The simulation timeline is still available.")} />
            <div className={`${styles.plate} ${common.mono}`} aria-hidden="true"><span>Sample feed · 01</span><span>{clock(elapsed)}</span></div>
          </div>
          <footer className={styles.strip}>
            <span className={common.muted}>{source} · Sample video plays locally.</span>
            <button type="button" className={common.primary} disabled={!running || !canCapture} onClick={() => capture()}><Scissors size={15} /> Capture recent moment</button>
          </footer>
        </div>
        <aside className={`${common.panel} ${styles.activity}`}>
          <h2 className={styles.panelTitle}><Activity size={16} /> Signal activity</h2>
          <div className={styles.activityBody}>
            <h3>Sample transcript</h3>
            {showTranscript && visibleTranscript.length ? <ol className={styles.transcript}>
              {visibleTranscript.map((line) => <li key={line.at}><time className={common.mono}>{clock(line.at)}</time><span>{line.text}</span></li>)}
            </ol> : <p className={common.muted}>{showTranscript ? "Transcript excerpts appear as the demo progresses." : "Transcript display is off in stream settings."}</p>}
          </div>
          <div className={styles.activityBody}>
            <h3>Detected moments <span className={common.tag}>{visibleMoments.length}</span></h3>
            {visibleMoments.length ? <ol className={styles.rows}>{visibleMoments.map((moment) => <li key={moment.at}>
              <div><strong>{moment.title}</strong><span className={common.muted}>{moment.kind} · {clock(moment.at)}</span></div>
              <button type="button" className={common.icon} aria-label={`Queue ${moment.title}`} onClick={() => capture(moment)} disabled={!canCapture}><Scissors size={14} /></button>
            </li>)}</ol> : <p className={common.muted}>Moments appear as the sample timeline advances.</p>}
          </div>
        </aside>
        <div className={`${common.panel} ${styles.buffer}`}>
          <header><div><h2>Rolling buffer</h2><p className={common.muted}>{populated}s of {bufferSize}s · Simulation</p></div><span className={common.mono}>{clock(elapsed)}</span></header>
          <div role="progressbar" aria-label="Simulated rolling buffer" aria-valuemin={0} aria-valuemax={bufferSize} aria-valuenow={populated} className={styles.waveform}>
            {waveform.map((height, index) => <i key={index} aria-hidden="true" data-filled={index < barsFilled} style={{ "--wave-height": `${height}%` } as CSSProperties} />)}
          </div>
          <div className={`${common.mono} ${styles.bufferLabels}`}><span>−{bufferSize}s</span><span>−{Math.round(bufferSize / 2)}s</span><span>Now</span></div>
        </div>
        <aside className={`${common.panel} ${styles.queue}`}>
          <h2 className={styles.panelTitle}><Clapperboard size={16} /> Clip queue <span className={common.tag}>{queue.length}</span></h2>
          <div className={styles.activityBody}>{queue.length ? <ul className={styles.rows}>{queue.map((clip) => <li key={clip.id}>
            <Link href={editorHref(clip.id)}>{clip.title}</Link>
            <button type="button" className={common.icon} aria-label={`Remove ${clip.title} from queue`} onClick={() => useStudio.getState().toggleExport(clip.id)}><X size={14} /></button>
          </li>)}</ul> : <p className={common.muted}>Captured samples appear here and in the export queue.</p>}</div>
        </aside>
      </div>

      <p className={common.notice} role="status">{notice}</p>
      <WorkflowDialog open={settingsOpen} onClose={() => setSettingsOpen(false)} title="Stream settings" description="These settings apply to the local live demo.">
        <div className={common.form}>
          <div className={common.field}><label htmlFor="live-buffer">Buffer window</label><select id="live-buffer" value={bufferSize} onChange={(event) => setBufferSize(Number(event.target.value))}>
            <option value={30}>30 seconds</option><option value={45}>45 seconds</option><option value={60}>60 seconds</option>
          </select></div>
          <label className={styles.check}><input type="checkbox" checked={showTranscript} onChange={(event) => setShowTranscript(event.target.checked)} /> Show sample transcript</label>
          <button type="button" className={common.primary} onClick={() => setSettingsOpen(false)}>Done</button>
        </div>
      </WorkflowDialog>
    </section>
  );
}
