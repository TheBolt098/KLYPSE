"use client"

import Link from "next/link"
import { ArrowLeft, Check, Clapperboard, Film, Focus, Maximize, Pause, Play, Plus, Save, Volume2, VolumeX } from "lucide-react"
import { motion, MotionConfig } from "motion/react"
import { useEffect, useEffectEvent, useRef, useState, type CSSProperties } from "react"
import { useBrowserReady } from "@/hooks/use-browser-ready"
import { useMediaUrl } from "@/hooks/use-media-url"
import { useStudio } from "@/stores/studio"
import type { Clip, Project } from "@/types/studio"
import { useStudioPreferences } from "@/features/settings/preferences"
import { Inspector } from "./inspector"
import { Timeline } from "./timeline"
import { aspectRatios, clamp, defaultEditorSettings, timecode, type EditorSettings } from "./model"
import styles from "./editor.module.css"

type Draft = { title: string; hook: string; start: number; end: number; settings: EditorSettings }

function Caption({ settings, time, start, end }: { settings: EditorSettings; time: number; start: number; end: number }) {
  const style = settings.captionStyle
  const words = settings.caption.trim().split(/\s+/).filter(Boolean)
  if (!style.enabled || !words.length || time < start || time > end) return null
  const index = Math.floor(clamp((time - start) / Math.max(end - start, .1), 0, .99999) * words.length)
  const group = Math.floor(index / 6) * 6
  return <div className={styles.caption} data-position={style.position} aria-hidden="true" style={{
    color: style.color,
    fontFamily: style.font === "Geist" ? "var(--font-geist-sans), Arial, sans-serif" : style.font === "Georgia" ? "Georgia, serif" : "monospace",
    fontWeight: style.weight,
    fontSize: `clamp(11px, ${style.size / 3}cqw, 46px)`,
    textAlign: style.alignment,
    textShadow: style.shadow ? "0 2px 7px #000d, 0 1px 1px #000" : undefined,
    WebkitTextStroke: style.outline ? ".066em #111" : undefined,
    paintOrder: "stroke fill",
  }}><span data-background={style.background}>{words.slice(group, group + 6).map((word, i) => <span key={group + i}
    style={{ color: style.preset === "dynamic" && i + group === index ? style.highlight : undefined }}>{i > 0 ? " " : ""}{word}</span>)}</span></div>
}

function Workspace({ clip, project }: { clip: Clip; project?: Project }) {
  const updateClip = useStudio((state) => state.updateClip)
  const toggleQueue = useStudio((state) => state.toggleExport)
  const queued = useStudio((state) => state.exportQueue.includes(clip.id))
  const reduceMotion = useStudioPreferences((state) => state.reducedMotion)
  const source = useMediaUrl(project)
  const poster = clip.thumbnail || project?.thumbnail
  const videoRef = useRef<HTMLVideoElement>(null)
  const canvasRef = useRef<HTMLDivElement>(null)
  const [duration, setDuration] = useState(project?.duration || Math.max(clip.end, .1))
  const [time, setTime] = useState(clip.start)
  const [playing, setPlaying] = useState(false)
  const [failedSource, setFailedSource] = useState<string>()
  const [notice, setNotice] = useState("")
  const [changed, setChanged] = useState(false)
  const [draft, setDraft] = useState<Draft>(() => ({
    title: clip.title, hook: clip.hook, start: clip.start, end: clip.end,
    settings: clip.settings ?? defaultEditorSettings(clip.transcript),
  }))
  const { settings } = draft
  const minLength = Math.min(.1, duration)
  const start = clamp(draft.start, 0, duration - minLength)
  const end = clamp(draft.end, start + minLength, duration)
  const canPlay = Boolean(source && source !== failedSource)
  const track = `data:text/vtt;charset=utf-8,${encodeURIComponent(`WEBVTT\n\n00:00:00.000 --> 23:59:59.999\n${settings.caption.replace(/\n{2,}/g, "\n")}`)}`

  useEffect(() => {
    if (videoRef.current) videoRef.current.volume = settings.volume / 100
  }, [settings.volume, source])

  function seek(value: number) {
    const nextTime = clamp(value, 0, duration)
    const video = videoRef.current
    if (video && video.readyState >= 1) video.currentTime = nextTime
    setTime(nextTime)
  }

  function update(changes: Partial<Draft>) {
    setDraft((current) => ({ ...current, ...changes }))
    setChanged(true)
    setNotice("")
  }

  function updateSettings(changes: Partial<EditorSettings>) {
    setDraft((current) => ({ ...current, settings: { ...current.settings, ...changes } }))
    setChanged(true)
    setNotice("")
  }

  function save() {
    const title = draft.title.trim()
    if (!title) {
      setNotice("Add a title in the Frame inspector to save this clip.")
      return false
    }
    updateClip(clip.id, { title, hook: draft.hook.trim(), start, end, settings })
    setDraft((current) => ({ ...current, title, start, end }))
    setChanged(false)
    setNotice("Edits saved in this browser.")
    return true
  }

  async function playback() {
    const video = videoRef.current
    if (!video || !canPlay) return
    if (!video.paused) {
      video.pause()
      return
    }
    if (video.currentTime < start || video.currentTime >= end) seek(start)
    try {
      await video.play()
    } catch {
      setNotice("Playback is unavailable for this source.")
    }
  }

  const onShortcut = useEffectEvent((event: KeyboardEvent) => {
    const target = event.target
    if (target instanceof HTMLElement && target.closest("[role='dialog'], dialog")) return
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
      event.preventDefault()
      save()
    }
    if (event.code !== "Space" || event.repeat || event.defaultPrevented) return
    if (target instanceof HTMLElement && target.closest("button, a, input, select, textarea, [contenteditable]")) return
    event.preventDefault()
    void playback()
  })

  useEffect(() => {
    function shortcut(event: KeyboardEvent) { onShortcut(event) }
    window.addEventListener("keydown", shortcut)
    return () => window.removeEventListener("keydown", shortcut)
  }, [])

  return <MotionConfig reducedMotion={reduceMotion ? "always" : "user"}>
    <motion.div className={styles.editor} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ type: "spring", stiffness: 420, damping: 38 }}>
      <header className={styles.header}>
        <div className={styles.title}>
          <Link href="/clips" className={styles.icon} aria-label="Back to clips"><ArrowLeft size={19} /></Link>
          <div><p><Film size={13} aria-hidden="true" />{project?.title || "Clip library"} <span>/</span> Editor</p><h1>{draft.title || "Untitled clip"}</h1></div>
        </div>
        <div className={styles.actions}>
          <span className={styles.saveState} data-dirty={changed}><i />{changed ? "Unsaved changes" : "Local preview"}</span>
          <button type="button" className={styles.secondary} onClick={save}><Save size={15} /> Save edits</button>
          <button type="button" className={styles.primary} onClick={() => {
            if (queued) {
              toggleQueue(clip.id)
              setNotice("Removed from the local export queue.")
            } else if (save()) {
              toggleQueue(clip.id)
              setNotice("Added to the local export queue. Video rendering requires an integration.")
            }
          }}>{queued ? <Check size={16} /> : <Plus size={16} />}{queued ? "Remove from export queue" : "Queue export"}</button>
        </div>
      </header>
      <div className={styles.workspace}>
        <section className={styles.stage} aria-label="Video preview">
          <header className={styles.panelHeader}>
            <i className={styles.lamp} aria-hidden="true" /><h2>Preview</h2>
            <button type="button" className={styles.icon} aria-label="Safe-zone guides in preview" aria-pressed={settings.safeZone}
              onClick={() => updateSettings({ safeZone: !settings.safeZone })}><Focus size={16} /></button>
          </header>
          <div className={styles.stageFloor}>
            <div ref={canvasRef} className={styles.canvas} data-aspect={settings.aspect} data-crop={settings.crop} style={{
              "--ratio": aspectRatios[settings.aspect],
              "--position": `${settings.positionX}% ${settings.positionY}%`,
            } as CSSProperties}>
              {poster && (settings.crop === "blur" || !canPlay) && <div className={styles.poster} data-blur={settings.crop === "blur"} style={{ backgroundImage: `url("${poster}")` }} aria-hidden="true" />}
              {source && <video key={source} ref={videoRef} aria-label="Source video" src={source} poster={poster} muted={settings.muted}
                preload="metadata" playsInline
                onLoadedMetadata={(event) => {
                  const video = event.currentTarget
                  if (!Number.isFinite(video.duration) || video.duration <= 0) return
                  const firstFrame = draft.start < video.duration ? draft.start : 0
                  setDuration(video.duration)
                  if (firstFrame !== draft.start) setDraft((current) => ({ ...current, start: firstFrame }))
                  video.currentTime = firstFrame
                  setTime(firstFrame)
                }}
                onTimeUpdate={(event) => {
                  const video = event.currentTarget
                  if (!video.paused && video.currentTime >= end) {
                    video.currentTime = end
                    video.pause()
                  }
                  setTime(video.currentTime)
                }}
                onPlay={() => setPlaying(true)}
                onPause={() => setPlaying(false)}
                onEnded={() => setPlaying(false)}
                onError={() => { setFailedSource(source); setPlaying(false) }}>
                <track kind="captions" label="Clip caption" srcLang="en" src={track} />
              </video>}
              {settings.safeZone && <div className={styles.guide} aria-hidden="true"><i /><i /><i /><i /></div>}
              {settings.crop === "smart" && <div className={styles.subject} aria-hidden="true" />}
              <Caption settings={settings} time={time} start={start} end={end} />
              {canPlay && !playing && <button className={styles.canvasPlay} type="button" aria-label="Play preview on canvas" onClick={() => void playback()}><Play size={19} fill="currentColor" /></button>}
              {!canPlay && <div className={styles.noMedia} role="status">{source ? "Couldn’t load this video" : "No playable source"}</div>}
            </div>
          </div>
          <footer className={styles.transport}>
            <button type="button" className={styles.icon} aria-label={playing ? "Pause preview" : "Play preview"} onClick={() => void playback()} disabled={!canPlay}>
              {playing ? <Pause size={16} fill="currentColor" /> : <Play size={16} fill="currentColor" />}
            </button>
            <span className={styles.timecode}>{timecode(time, true)} <span>/ {timecode(duration, true)}</span></span>
            <span className={styles.aspectPill}>{settings.aspect}</span>
            <button type="button" className={styles.icon} aria-label={settings.muted ? "Unmute preview" : "Mute preview"} onClick={() => updateSettings({ muted: !settings.muted })}>
              {settings.muted ? <VolumeX size={16} /> : <Volume2 size={16} />}
            </button>
            <button type="button" className={styles.icon} aria-label="Expand preview" disabled={!canPlay} onClick={() => {
              void canvasRef.current?.requestFullscreen?.().catch(() => setNotice("Fullscreen is unavailable in this browser."))
            }}><Maximize size={16} /></button>
          </footer>
        </section>
        <Timeline source={source} bytes={project?.size ?? 0} duration={duration} time={time}
          start={start} end={end} poster={poster} caption={settings.captionStyle.enabled ? settings.caption : ""} seek={seek}
          trimStart={(value) => {
            const next = clamp(Math.round(value * 100) / 100, 0, end - minLength)
            update({ start: next, end })
            seek(next)
          }}
          trimEnd={(value) => {
            const next = clamp(Math.round(value * 100) / 100, start + minLength, duration)
            update({ start, end: next })
            seek(next)
          }} />
        <Inspector details={draft} settings={settings} updateDetails={update} update={updateSettings} />
      </div>
      <footer className={styles.editorFooter}><span>Settings affect the local preview.</span><output role="status">{notice}</output></footer>
    </motion.div>
  </MotionConfig>
}

export function Editor({ clipId }: { clipId?: string }) {
  const ready = useBrowserReady()
  const clip = useStudio((state) => clipId
    ? state.clips.find((item) => item.id === clipId)
    : state.clips.find((item) => state.projects.some((project) => project.id === item.projectId && project.creatorId === state.activeCreatorId)))
  const project = useStudio((state) => state.projects.find((item) => item.id === clip?.projectId))
  if (!ready) return <section className={styles.empty} aria-busy="true">Loading editor…</section>
  if (!clip) return <section className={styles.empty}>
    <Clapperboard size={31} aria-hidden="true" /><h1>Open a clip to edit</h1>
    <p>Choose a clip from your library to edit the frame, timing, and captions.</p>
    <Link href="/clips" className={styles.primary}>Browse clips</Link>
  </section>
  return <Workspace key={clip.id} clip={clip} project={project} />
}
