"use client";

import { useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { Activity, ArrowRight, Bell, Database, KeyRound, Laptop, Mic, Moon, Settings2, SlidersHorizontal, Sun, UserRound } from "lucide-react";
import Link from "next/link";
import { Tabs } from "radix-ui";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { useStudio } from "@/stores/studio";
import { Choice, Demo, Field, ToolHeader, ToolPanel } from "./shared";
import { useStudioPreferences, type StudioTheme } from "./preferences";
import { ProviderPanel } from "./provider-panel";
import css from "./tools.module.css";
import styles from "./settings.module.css";

const accountSchema = z.object({
  name: z.string().trim().min(2, "Enter at least two characters.").max(60),
  email: z.union([z.literal(""), z.email("Enter a valid email address.")]),
});

function Account() {
  const name = useStudioPreferences((state) => state.name);
  const email = useStudioPreferences((state) => state.email);
  const update = useStudioPreferences((state) => state.update);
  const [status, setStatus] = useState("");
  const { register, handleSubmit, formState: { errors } } = useForm({
    resolver: zodResolver(accountSchema), values: { name, email },
  });
  return <form noValidate onSubmit={handleSubmit((values) => { update(values); setStatus("Account preferences saved."); })} onChange={() => setStatus("")}>
    <ToolPanel title="Account" description="Manage the profile displayed in your studio." footer={
      <><span className={css.status} role="status">{status}</span><button className={css.primary}>Save profile <ArrowRight size={16} /></button></>
    }>
      <div className={styles.profile}>
        <span>{name.split(/\s+/).slice(0, 2).map((part) => part[0]).join("").toUpperCase()}</span>
        <div><strong>{name}</strong><small>Local profile</small></div>
      </div>
      <div className={css.form}>
        <Field label="Display name" error={errors.name?.message}><input autoComplete="name" {...register("name")} /></Field>
        <Field label="Email address" error={errors.email?.message}><input type="email" autoComplete="email" placeholder="Optional" {...register("email")} /></Field>
      </div>
    </ToolPanel>
  </form>;
}

function Toggle({ title, detail, value, change }: {
  title: string; detail: string; value: boolean; change: (value: boolean) => void;
}) {
  return <label className={styles.toggle}><span><strong>{title}</strong><small>{detail}</small></span><input type="checkbox" checked={value} onChange={(event) => change(event.target.checked)} /></label>;
}

const themes: { id: StudioTheme; label: string; icon: typeof Moon }[] = [
  { id: "dark", label: "Dark", icon: Moon }, { id: "light", label: "Light", icon: Sun }, { id: "system", label: "System", icon: Laptop },
];

function Appearance() {
  const theme = useStudioPreferences((state) => state.theme);
  const reducedMotion = useStudioPreferences((state) => state.reducedMotion);
  const update = useStudioPreferences((state) => state.update);
  return <ToolPanel title="Appearance" description="Set the visual environment for your editing sessions.">
    <p className={styles.formLabel}>Theme</p>
    <div className={styles.themes} role="group" aria-label="Theme">
      {themes.map(({ id, label, icon: Icon }) => <button key={id} className={styles.theme} aria-pressed={theme === id} data-preview={id} onClick={() => update({ theme: id })}>
        <span className={styles.swatch} aria-hidden="true"><i /><i /><i /></span>
        <span><Icon size={14} />{label}</span>
      </button>)}
    </div>
    <Toggle title="Reduce motion" detail="Use shorter transitions throughout the studio." value={reducedMotion} change={(value) => update({ reducedMotion: value })} />
  </ToolPanel>;
}

function Preferences() {
  const language = useStudioPreferences((state) => state.language);
  const ratio = useStudioPreferences((state) => state.ratio);
  const remember = useStudioPreferences((state) => state.remember);
  const update = useStudioPreferences((state) => state.update);
  return <ToolPanel title="Application preferences" description="Set defaults for working in the studio.">
    <div className={css.form}>
      <Field label="Preferred language"><Choice value={language} values={["English","Spanish","French","German","Hindi","Japanese","Portuguese"]} onChange={(event) => update({ language: event.target.value })} /></Field>
      <Field label="Default aspect ratio"><Choice value={ratio} values={["9:16","1:1","16:9","4:5"]} onChange={(event) => update({ ratio: event.target.value })} /></Field>
    </div>
    <Toggle title="Remember settings on this device" detail="Keep studio preferences between browser sessions." value={remember} change={(value) => update({ remember: value })} />
  </ToolPanel>;
}

function Notifications() {
  const projects = useStudioPreferences((state) => state.notifyProjects);
  const publishing = useStudioPreferences((state) => state.notifyPublishing);
  const update = useStudioPreferences((state) => state.update);
  return <ToolPanel title="Notifications" description="Choose which studio events to follow.">
    <Toggle title="Project updates" detail="Show project progress in studio activity." value={projects} change={(value) => update({ notifyProjects: value })} />
    <Toggle title="Publishing activity" detail="Follow changes to the local publishing queue." value={publishing} change={(value) => update({ notifyPublishing: value })} />
  </ToolPanel>;
}

function Speech() {
  const model = useStudioPreferences((state) => state.speechModel);
  const language = useStudioPreferences((state) => state.speechLanguage);
  const update = useStudioPreferences((state) => state.update);
  return <ToolPanel title="Speech models" description="Set transcription preferences." action={<Demo>Backend required</Demo>}>
    <div className={css.form}>
      <Field label="Speech model"><Choice value={model} values={["Whisper tiny","Whisper base","Whisper small","Whisper large v3"]} onChange={(event) => update({ speechModel: event.target.value })} /></Field>
      <Field label="Transcript language"><Choice value={language} values={["Auto-detect","English","Spanish","French","Hindi","Japanese"]} onChange={(event) => update({ speechLanguage: event.target.value })} /></Field>
    </div>
  </ToolPanel>;
}

function StorageSettings() {
  const uploads = useStudio((state) => state.projects.filter(({ source }) => source === "upload").length);
  return <ToolPanel title="Storage settings" description="Review media stored in this browser." footer={<Link className={css.button} href="/storage">Manage storage <ArrowRight size={16} /></Link>}>
    <div className={styles.integration}><span><Database size={22} /></span><div><strong>{uploads} local {uploads === 1 ? "upload" : "uploads"}</strong><small>Media is stored on this device.</small></div></div>
  </ToolPanel>;
}

function Admin() {
  const creators = useStudio((state) => state.creators.length);
  const projects = useStudio((state) => state.projects.length);
  const clips = useStudio((state) => state.clips.length);
  return <ToolPanel title="Admin overview" description="Review this studio installation." footer={<Link className={css.button} href="/analytics"><Activity size={16} /> View analytics</Link>}>
    <ul className={css.rows}>
      <li className={css.row}><div><strong>Studio mode</strong><small>Local browser workspace</small></div><Demo>Frontend demo</Demo></li>
      <li className={css.row}><div><strong>Creator profiles</strong><small>Workspaces on this device</small></div><span>{creators}</span></li>
      <li className={css.row}><div><strong>Media library</strong><small>{projects} projects · {clips} clips</small></div><Link className={css.button} href="/projects">View projects</Link></li>
    </ul>
  </ToolPanel>;
}

const sections = [
  { id: "account", label: "Account", icon: UserRound, Panel: Account },
  { id: "appearance", label: "Appearance", icon: Sun, Panel: Appearance },
  { id: "preferences", label: "Preferences", icon: SlidersHorizontal, Panel: Preferences },
  { id: "notifications", label: "Notifications", icon: Bell, Panel: Notifications },
  { id: "providers", label: "AI providers", icon: KeyRound, Panel: ProviderPanel },
  { id: "speech", label: "Speech models", icon: Mic, Panel: Speech },
  { id: "storage", label: "Storage", icon: Database, Panel: StorageSettings },
  { id: "admin", label: "Admin overview", icon: Settings2, Panel: Admin },
];

export function Settings() {
  return <div className={css.page}>
    <ToolHeader label="Studio preferences" title="Settings" description="Make Spliceform work the way you do." />
    <Tabs.Root defaultValue="account" className={styles.layout}>
      <Tabs.List aria-label="Settings sections" className={styles.nav}>
        {sections.map(({ id, label, icon: Icon }) => <Tabs.Trigger key={id} value={id}><Icon size={17} />{label}</Tabs.Trigger>)}
      </Tabs.List>
      {sections.map(({ id, Panel }) => <Tabs.Content key={id} value={id} className={styles.content}><Panel /></Tabs.Content>)}
    </Tabs.Root>
  </div>;
}
