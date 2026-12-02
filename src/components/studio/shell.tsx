"use client"

import { projectHref, editorHref } from "@/lib/studio-routes"
import Link from "next/link"
import { usePathname } from "next/navigation"
import { Bell, CalendarDays, Check, ChevronRight, Download, FolderOpen, ListVideo, Menu, Plus, Search, X } from "lucide-react"
import { MotionConfig } from "motion/react"
import { useEffect, useRef, useState, type ReactNode } from "react"
import { useStudioPreferences } from "@/features/settings/preferences"
import { useStudio } from "@/stores/studio"
import { Avatar, Dock, Mark } from "./dock"
import { breadcrumb } from "./navigation"
import { Panel, SearchPanel } from "./panels"
import "./studio.css"

export function StudioShell({ children }: { children: ReactNode }) {
  const path = usePathname().replace(/\/$/, "") || "/"
  const creators = useStudio((state) => state.creators)
  const studioId = useStudio((state) => state.activeCreatorId)
  const select = useStudio((state) => state.setActiveCreator)
  const projects = useStudio((state) => state.projects)
  const clips = useStudio((state) => state.clips)
  const queue = useStudio((state) => state.exportQueue)
  const posts = useStudio((state) => state.posts)
  const toggleExport = useStudio((state) => state.toggleExport)
  const preferences = useStudioPreferences()
  const active = creators.find((creator) => creator.id === studioId)
  const workspaceProjects = projects.filter(({ creatorId }) => creatorId === studioId)
  const projectIds = new Set(workspaceProjects.map(({ id }) => id))
  const workspaceClips = clips.filter(({ projectId }) => projectIds.has(projectId))
  const queued = workspaceClips.filter(({ id }) => queue.includes(id))
  const recent = preferences.notifyProjects ? workspaceProjects.filter(({ status }) => status === "ready").slice(0, 3) : []
  const recentPosts = preferences.notifyPublishing ? posts.filter(({ clipId }) => workspaceClips.some(({ id }) => id === clipId)).slice(0, 3) : []
  const activityKey = [...recent, ...recentPosts].map(({ id }) => id).join(",")
  const [seen, setSeen] = useState("")
  const search = useRef<HTMLDialogElement>(null)
  const workspace = useRef<HTMLDialogElement>(null)
  const notifications = useRef<HTMLDialogElement>(null)
  const exports = useRef<HTMLDialogElement>(null)
  const menu = useRef<HTMLDialogElement>(null)
  const initials = preferences.name.trim().split(/\s+/).slice(0, 2).map((word) => word[0]).join("").toUpperCase() || "S"

  useEffect(() => {
    document.documentElement.dataset.studioTheme = preferences.theme
    document.documentElement.dataset.studioReduced = String(preferences.reducedMotion)
    const onKeyDown = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "k") return
      event.preventDefault()
      if (search.current?.open) search.current.close()
      else search.current?.showModal()
    }
    window.addEventListener("keydown", onKeyDown)
    return () => {
      delete document.documentElement.dataset.studioTheme
      delete document.documentElement.dataset.studioReduced
      window.removeEventListener("keydown", onKeyDown)
    }
  }, [preferences.theme, preferences.reducedMotion])

  function downloadPlan() {
    const plan = queued.map(({ id, projectId, title, hook, transcript, start, end, settings }) =>
      ({ id, projectId, title, hook, transcript, start, end, settings }),
    )
    const url = URL.createObjectURL(new Blob([JSON.stringify({ version: 1, clips: plan }, null, 2)], { type: "application/json" }))
    const download = document.createElement("a")
    download.href = url
    download.download = "spliceform-edit-plan.json"
    download.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  return <MotionConfig reducedMotion={preferences.reducedMotion ? "always" : "user"}>
    <div className="sf-studio">
      <a className="sf-skip" href="#studio-content">Skip to workspace content</a>
      <aside className="sf-dock" aria-label="Workspace sidebar">
        <Dock path={path} creator={active} chooseWorkspace={() => workspace.current?.showModal()} />
      </aside>
      <div className="sf-frame">
        <header className="sf-topbar">
          <div className="sf-breadcrumb">
            <button type="button" className="sf-icon sf-mobile-menu" aria-label="Open navigation" aria-haspopup="dialog" onClick={() => menu.current?.showModal()}><Menu size={20} aria-hidden="true" /></button>
            <Link href="/" className="sf-mobile-mark" aria-label="Spliceform home"><Mark /></Link>
            <Link href="/dashboard" className="sf-crumb-studio">Studio</Link><ChevronRight size={14} aria-hidden="true" />
            <span>{breadcrumb(path)}</span>
          </div>
          <div className="sf-top-actions">
            <div className="sf-search-wrap">
              <button type="button" className="sf-search" aria-label="Search studio" aria-keyshortcuts="Control+K Meta+K" aria-haspopup="dialog" onClick={() => search.current?.showModal()}><Search size={16} aria-hidden="true" /><span>Search</span></button>
              <kbd aria-hidden="true">⌘ K</kbd>
            </div>
            <button type="button" className="sf-icon" aria-label={`Export queue${queued.length ? `, ${queued.length} clips` : ""}`} aria-haspopup="dialog" onClick={() => exports.current?.showModal()}>
              <ListVideo size={19} aria-hidden="true" />{queued.length > 0 && <i className="sf-dot" />}
            </button>
            <button type="button" className="sf-icon" aria-label="Notifications" aria-haspopup="dialog" onClick={() => {
              setSeen(activityKey)
              notifications.current?.showModal()
            }}><Bell size={18} aria-hidden="true" />{activityKey && activityKey !== seen && <i className="sf-dot" />}</button>
            <Link href="/settings" className="sf-account" aria-label={`${initials}, profile settings for ${preferences.name}`}>{initials}</Link>
          </div>
        </header>
        <main className="sf-content" id="studio-content" tabIndex={-1}>{children}</main>
      </div>
      <SearchPanel panel={search} />
      <Panel label="Workspaces" panel={workspace}>
        <p className="sf-panel-copy">Switch the projects and clips visible in your studio.</p>
        {creators.map((creator) => <button key={creator.id} className="sf-panel-item" type="button" aria-pressed={creator.id === studioId} onClick={() => {
          select(creator.id)
          workspace.current?.close()
        }}><Avatar creator={creator} /><span>{creator.name}</span>{creator.id === studioId && <Check size={17} aria-hidden="true" />}</button>)}
        <Link className="sf-panel-item" href="/creators" onClick={() => workspace.current?.close()}><Plus size={17} aria-hidden="true" /><span>Manage creators</span></Link>
      </Panel>
      <Panel label="Notifications" panel={notifications} className="sf-corner-panel">
        <p className="sf-panel-copy">Recent activity in {active?.name ?? "this workspace"}.</p>
        {!activityKey && <p className="sf-panel-copy">No updates match your notification preferences.</p>}
        {recent.map(({ id, title }) => <Link key={id} className="sf-panel-item" href={projectHref(id)} onClick={() => notifications.current?.close()}>
          <FolderOpen size={17} aria-hidden="true" /><span>{title}<small>Ready for review</small></span>
        </Link>)}
        {recentPosts.map(({ id, title, platform, status }) => <Link key={id} className="sf-panel-item" href="/publishing" onClick={() => notifications.current?.close()}>
          <CalendarDays size={17} aria-hidden="true" /><span>{title}<small>{platform} · Demo {status}</small></span>
        </Link>)}
      </Panel>
      <Panel label="Export queue" panel={exports} className="sf-corner-panel">
        <p className="sf-panel-copy">Save a JSON edit plan for queued clips. Rendering video requires an integration.</p>
        {queued.length ? queued.map(({ id, title }) => <div className="sf-queue-row" key={id}>
          <Link href={editorHref(id)} onClick={() => exports.current?.close()}>{title}</Link>
          <button type="button" className="sf-icon" aria-label={`Remove ${title} from export queue`} onClick={() => toggleExport(id)}><X size={16} aria-hidden="true" /></button>
        </div>) : <Link className="sf-panel-item" href="/clips" onClick={() => exports.current?.close()}>Choose clips from the library</Link>}
        {queued.length > 0 && <button type="button" className="sf-primary sf-download" onClick={downloadPlan}><Download size={16} aria-hidden="true" /> Download edit plan</button>}
      </Panel>
      <Panel label="Studio navigation" panel={menu} className="sf-menu-panel">
        <Dock path={path} creator={active} mobile close={() => menu.current?.close()} chooseWorkspace={() => {
          menu.current?.close()
          workspace.current?.showModal()
        }} />
      </Panel>
    </div>
  </MotionConfig>
}
