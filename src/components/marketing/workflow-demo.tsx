"use client";
import { editorHref } from "@/lib/studio-routes"
import Image from "next/image";
import Link from "next/link";
import { ArrowUpRight, Captions, Crop, ScanLine, Scissors, Upload } from "lucide-react";
import { MotionConfig, motion } from "motion/react";
import { useSyncExternalStore } from "react";
import { Tabs } from "radix-ui";
import styles from "./marketing.module.css";

const stages = [
  { value: "import", label: "Bring your footage", summary: "Drop in a video or start from a source link. Preview local files in the browser.", action: "Import a video", href: "/projects/new", icon: Upload },
  { value: "discover", label: "Find the moments", summary: "See how simulated analysis surfaces, scores, and organizes example clip candidates.", action: "Explore clip discovery", href: "/clips", icon: ScanLine },
  { value: "edit", label: "Shape the cut", summary: "Set your in and out points, reframe the shot, and make the captions your own.", action: "Open the example editor", href: editorHref("sample-clip"), icon: Scissors },
] as const;

const clips = [
  { title: "The quiet miles", image: "/media/hero.webp", score: "94", length: "0:38" },
  { title: "Where the wind turns", image: "/media/dunes.webp", score: "87", length: "0:52" },
  { title: "At the edge", image: "/media/coast.webp", score: "79", length: "0:28" },
];

const mobileQuery = "(width < 768px)";
function listen(listener: () => void) {
  const media = window.matchMedia(mobileQuery);
  media.addEventListener("change", listener);
  return () => media.removeEventListener("change", listener);
}
function isMobile() { return window.matchMedia(mobileQuery).matches; }
function isServerMobile() { return false; }

function ImportView() {
  return (
    <div className={styles.demoImport}>
      <Image src="/media/hero.webp" alt="Still from the example Field Notes project" fill sizes="(max-width: 800px) 90vw, 62vw" />
      <div className={styles.importInfo}><div><strong>Field Notes</strong><span>Source footage</span></div><span>16:9 · 42:18</span></div>
    </div>
  );
}

function DiscoverView() {
  return (
    <div className={styles.demoDiscover}>
      {clips.map(clip => <div className={styles.demoClip} key={clip.title}>
        <div className={styles.demoClipImage}><Image src={clip.image} alt="" fill sizes="(max-width: 800px) 28vw, 20vw" /><span>{clip.length}</span></div>
        <div className={styles.demoClipText}><strong>{clip.title}</strong><span aria-label={`Example score ${clip.score}`}>{clip.score}</span></div>
      </div>)}
    </div>
  );
}

function EditView() {
  return (
    <div className={styles.demoEdit}>
      <div className={styles.demoCanvas}><Image src="/media/hero.webp" alt="" fill sizes="118px" /><span>The quiet miles.</span></div>
      <div className={styles.demoTools}>
        <div><Crop size={16} aria-hidden="true" /> Format <strong>9:16</strong></div>
        <div><Captions size={16} aria-hidden="true" /> Captions <strong>Minimal</strong></div>
        <div className={styles.demoTimeline} aria-label="Example video and caption tracks"><span>00:00</span><div><i /><i /><i /></div><span>00:38</span></div>
      </div>
    </div>
  );
}

const views = { import: ImportView, discover: DiscoverView, edit: EditView };

export function WorkflowDemo() {
  const mobile = useSyncExternalStore(listen, isMobile, isServerMobile);
  return (
    <MotionConfig reducedMotion="user">
      <Tabs.Root className={styles.demo} defaultValue="import" orientation={mobile ? "horizontal" : "vertical"}>
        <Tabs.List className={styles.demoTabs} aria-label="Explore the editing workflow">
          {stages.map(({ value, label, summary, icon: Icon }) => <Tabs.Trigger key={value} className={styles.demoTab} value={value}><Icon size={21} aria-hidden="true" /><span><strong>{label}</strong><span>{summary}</span></span></Tabs.Trigger>)}
        </Tabs.List>
        {stages.map(({ value, summary, action, href }) => {
          const View = views[value];
          return <Tabs.Content key={value} value={value} className={styles.demoContent}>
            <motion.div className={styles.monitor} initial={{opacity: 0.6, y: 6}} animate={{opacity: 1, y: 0}} transition={{duration: 0.24, ease: [0.22, 1, 0.36, 1]}}>
              <div className={styles.monitorLabel}><span><i /> Example workspace</span><span>FIELD NOTES</span></div>
              <View />
            </motion.div>
            <p className={styles.demoSummary}>{summary}</p>
            <Link href={href} className={styles.demoLink}>{action}<ArrowUpRight size={15} aria-hidden="true" /></Link>
          </Tabs.Content>;
        })}
      </Tabs.Root>
    </MotionConfig>
  );
}
