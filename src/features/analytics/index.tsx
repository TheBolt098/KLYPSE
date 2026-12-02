"use client";

import { useState, type CSSProperties } from "react";
import { ArrowUpRight, Film, FolderOpen, HardDrive, Scissors, Send } from "lucide-react";
import Link from "next/link";
import { useStudio } from "@/stores/studio";
import { Demo, ToolHeader, ToolPanel } from "../settings/shared";
import css from "../settings/tools.module.css";
import { formatMediaSize } from "../storage/format";
import { activity } from "./activity-data";
import styles from "./analytics.module.css";

function ActivityChart() {
  const [range, setRange] = useState<keyof typeof activity>("7 days");
  const points = activity[range];
  const max = Math.ceil(Math.max(...points.map(([, , clips]) => clips)) / 4) * 4;
  return <ToolPanel title="Processing activity" description="Sources and candidate clips over time" action={
    <select className={styles.range} aria-label="Activity date range" value={range} onChange={(event) => setRange(event.target.value as keyof typeof activity)}>
      {Object.keys(activity).map((option) => <option key={option}>{option}</option>)}
    </select>
  }>
    <div className={styles.chartMeta}><Demo /><div className={styles.legend}><span><i /> Videos processed</span><span><i /> Clips created</span></div></div>
    <div className={styles.chart} aria-label={`Processing activity over ${range}`} role="group">
      <div className={styles.axis} aria-hidden="true">{[max,max*.75,max*.5,max*.25,0].map((tick) => <span key={tick}>{tick}</span>)}</div>
      <div className={styles.columns} style={{ "--chart-count": points.length } as CSSProperties}>
        {points.map(([label, videos, clips]) => <div className={styles.point} key={label} tabIndex={0} role="img" aria-label={`${label}: ${videos} videos and ${clips} clips`}>
          <div className={styles.bars} aria-hidden="true"><i style={{ "--bar": `${100*videos/max}%` } as CSSProperties} /><i style={{ "--bar": `${100*clips/max}%` } as CSSProperties} /></div>
          <span aria-hidden="true">{label}</span><small aria-hidden="true">{videos} videos · {clips} clips</small>
        </div>)}
      </div>
    </div>
  </ToolPanel>;
}

export function Analytics() {
  const projects = useStudio((state) => state.projects);
  const clipCount = useStudio((state) => state.clips.length);
  const queue = useStudio((state) => state.exportQueue.length);
  const posts = useStudio((state) => state.posts);
  const ready = projects.filter(({ status }) => status === "ready").length;
  const analyzing = projects.filter(({ status }) => status === "analyzing").length;
  const uploads = projects.filter(({ source }) => source === "upload");
  const uploadedBytes = uploads.reduce((total, item) => total + item.size, 0);
  const scheduled = posts.filter(({ status }) => status === "scheduled").length;
  const metrics = [
    { label: "Total projects", value: projects.length, icon: FolderOpen },
    { label: "Videos processed", value: ready, icon: Film },
    { label: "Clips created", value: clipCount, icon: Scissors },
  ];
  return <div className={css.page}>
    <ToolHeader label="Studio activity" title="Analytics" description="See how work flows from source footage to your publishing queue." actions={
      projects.some(({ source }) => source === "sample") ? <Demo>Totals include samples</Demo> : undefined
    } />
    <div className={styles.metrics}>
      {metrics.map(({ icon: Icon, label, value }) => <article className={styles.metric} key={label}><span><Icon size={17} />{label}</span><strong>{value}</strong></article>)}
    </div>
    <div className={styles.overview}>
      <ActivityChart />
      <ToolPanel title="Studio pipeline" description="Totals across creator workspaces">
        <ul className={css.rows}>
          <li className={css.row}><div><strong>Draft sources</strong><small>Waiting for preview analysis</small></div><span>{projects.length-ready-analyzing}</span></li>
          <li className={css.row}><div><strong>Analyzing</strong><small>Preview simulation</small></div><span>{analyzing}</span></li>
          <li className={css.row}><div><strong>Export queue</strong><small>Clips marked for export</small></div><span>{queue}</span></li>
          <li className={css.row}><div><strong>AI usage</strong><small>Provider integration required</small></div><span>0 requests</span></li>
        </ul>
      </ToolPanel>
    </div>
    <div className={css.grid}>
      <ToolPanel title="Storage usage" description="Upload data in this browser" action={<HardDrive size={18} />} footer={<Link className={css.button} href="/storage">View storage <ArrowUpRight size={15} /></Link>}>
        <div className={styles.amount}><strong>{formatMediaSize(uploadedBytes)}</strong><span>{uploads.length} uploaded {uploads.length === 1 ? "source" : "sources"}</span></div>
      </ToolPanel>
      <ToolPanel title="Publishing history" description="Local scheduling activity" action={<Send size={18} />} footer={<><Demo>Local demo</Demo><Link className={css.button} href="/publishing">View schedule <ArrowUpRight size={15} /></Link></>}>
        <ul className={css.rows}>
          <li className={css.row}><div><strong>Scheduled</strong><small>Local queue entries</small></div><span>{scheduled}</span></li>
          <li className={css.row}><div><strong>Example history</strong><small>Demo completed and failed entries</small></div><span>{posts.length - scheduled}</span></li>
        </ul>
      </ToolPanel>
    </div>
  </div>;
}
