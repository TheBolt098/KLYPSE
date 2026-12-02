import { editorHref } from "@/lib/studio-routes"
import type { Metadata } from "next";
import Image from "next/image";
import Link from "next/link";
import { ArrowDown, ArrowDownRight, ArrowRight, ArrowUpRight, CalendarDays, Captions, Clapperboard, Crop, Radio, ScanLine, Scissors } from "lucide-react";
import { ApertureMount } from "@/components/marketing/aperture-mount";
import { WorkflowDemo } from "@/components/marketing/workflow-demo";
import styles from "@/components/marketing/marketing.module.css";

export const metadata: Metadata = {
  title: { absolute: "Spliceform — The short-form video studio" },
  description: "Find the strongest moments in long-form footage, refine your clips, and plan the next release in one creative studio.",
};

function Wordmark() {
  return <span className={styles.wordmark}><span className={styles.mark} aria-hidden="true" />Spliceform<span>.</span></span>;
}

function StudioLink({ children = "Open the studio" }: { children?: string }) {
  return <Link href="/dashboard" className={styles.primary}>{children}<ArrowUpRight size={17} aria-hidden="true" /></Link>;
}

function ContactSheet() {
  return (
    <figure className={styles.sheet} aria-label="Illustration showing a widescreen source reframed as a vertical short">
      <div className={styles.sheetHeader}>
        <span><Clapperboard size={14} aria-hidden="true" /> FIELD NOTES</span>
        <span>EXAMPLE PROJECT <i /></span>
      </div>
      <div className={styles.stage}>
        <div className={styles.source}><Image src="/media/hero.webp" alt="" sizes="(max-width: 800px) 90vw, 52vw" fill preload /></div>
        <span className={styles.sourceLabel}>SOURCE · 16:9</span>
        <div className={styles.grid} aria-hidden="true" />
        <div className={styles.cross} aria-hidden="true">+</div>
        <div className={styles.crop} aria-hidden="true"><i /><i /><i /><i /></div>
        <ApertureMount className={styles.aperture} />
        <div className={styles.short}>
          <Image src="/media/hero.webp" alt="" fill sizes="(max-width: 800px) 34vw, 235px" />
          <div className={styles.safe} />
          <span className={styles.shortLabel}><i /> SHORT · 9:16</span>
          <p>The quiet<br /><em>miles.</em></p>
          <span className={styles.shortTime}>00:38</span>
        </div>
      </div>
      <div className={styles.sheetFooter}>
        <span>00:00:00</span><div className={styles.ruler} aria-hidden="true"><i /></div><span>00:42:18</span>
      </div>
    </figure>
  );
}

const platformPlan = [
  { name: "YouTube Shorts", time: "09:00", clip: "The quiet miles", letter: "Y" },
  { name: "Instagram Reels", time: "12:30", clip: "At the edge of the frame", letter: "I" },
  { name: "TikTok", time: "18:00", clip: "What the wind takes", letter: "T" },
];

export default function Home() {
  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div className={styles.headerInner}>
          <Link href="/" aria-label="Spliceform home"><Wordmark /></Link>
          <nav className={styles.nav} aria-label="Landing page">
            <a href="#workflow">Workflow</a><a href="#editing">Editing</a><a href="#publishing">Publishing</a>
          </nav>
          <Link className={styles.outline} href="/dashboard">Open studio <ArrowUpRight size={14} aria-hidden="true" /></Link>
        </div>
      </header>
      <main>
        <section className={styles.hero} aria-labelledby="hero-title">
          <div>
            <p className={styles.kicker}>The short-form video studio</p>
            <h1 id="hero-title">Long stories.<br /><em>Sharp cuts.</em></h1>
            <p className={styles.description}>Find the moments worth keeping. Turn long recordings into short, considered edits with a studio built around your footage.</p>
            <div className={styles.actions}>
              <StudioLink /><a className={styles.textLink} href="#workflow">See the workflow <ArrowDown size={15} aria-hidden="true" /></a>
            </div>
          </div>
          <ContactSheet />
        </section>
        <div className={styles.heroFoot}>
          <span><Crop size={15} aria-hidden="true" /> From wide frame to vertical cut</span>
          <a href="#workflow" aria-label="Explore the workflow below"><ArrowDownRight size={17} aria-hidden="true" /></a>
          <span>Import · Discover · Edit · Plan</span>
        </div>

        <section className={styles.workflow} id="workflow" aria-labelledby="workflow-title">
          <div className={styles.section}>
            <div className={styles.workflowIntro}>
              <div><p className={styles.kicker}>The workflow</p><h2 id="workflow-title">Find the <em>good part.</em></h2></div>
              <p>Start with a recording. Explore example clip suggestions and see how a wide source becomes a cut you can shape.</p>
            </div>
            <WorkflowDemo />
          </div>
        </section>

        <section id="editing" aria-labelledby="editing-title">
          <div className={styles.section}>
            <div className={styles.featureIntro}>
              <p className={styles.kicker}>Editing and live clipping</p>
              <h2 id="editing-title">Make the frame <em>yours.</em></h2>
              <p>Keep the timeline, canvas, and details close when you edit. Give live moments their own space to develop.</p>
            </div>
            <div className={styles.featureGrid}>
              <article className={styles.feature}>
                <div className={styles.featureVisual}>
                  <Image src="/media/coast.webp" alt="Waves breaking along a rocky coast" fill sizes="(max-width: 620px) 90vw, 50vw" />
                  <div className={styles.editorCrop} aria-hidden="true"><i /><i /><i /><i /></div>
                  <span className={styles.featureStatus}><ScanLine size={13} aria-hidden="true" /> 9:16</span>
                  <span className={styles.featureCaption}>Follow the coastline.</span>
                </div>
                <div className={styles.featureHeading}><Captions size={22} aria-hidden="true" /><h3>Tools for the finer cuts</h3></div>
                <p>Trim precisely, reframe across four ratios, and see caption typography and safe zones directly in the preview.</p>
                <Link className={styles.textLink} href={editorHref("sample-clip")}>Explore the editor <ArrowUpRight size={15} aria-hidden="true" /></Link>
              </article>
              <article className={styles.feature}>
                <div className={styles.featureVisual}>
                  <Image src="/media/portrait.webp" alt="" fill sizes="(max-width: 620px) 90vw, 50vw" />
                  <div className={styles.featureStatus}><i /> SIMULATED SIGNAL</div>
                  <div className={styles.liveMoment}>
                    <p><Radio size={16} aria-hidden="true" /> Example moment <time>12:48</time></p>
                    <div className={styles.bars} aria-hidden="true">{[10,18,14,26,19,31,15,25,11,20,27,12,19,11,24,26,10,19,27,15,22,14,19,10].map((height,index)=><i key={index} style={{height}} />)}</div>
                  </div>
                </div>
                <div className={styles.featureHeading}><Radio size={22} aria-hidden="true" /><h3>Catch it while it happens</h3></div>
                <p>Explore a rolling buffer and save moments to a clip queue in the live studio simulation.</p>
                <Link className={styles.textLink} href="/live">Visit live studio <ArrowUpRight size={15} aria-hidden="true" /></Link>
              </article>
            </div>
          </div>
        </section>

        <section className={styles.publishing} id="publishing" aria-labelledby="publishing-title">
          <div className={styles.section}>
            <div>
              <p className={styles.kicker}>Publishing workflow</p><h2 id="publishing-title">A place for <em>every cut.</em></h2>
              <p>Choose a channel, draft your post, and lay out a release plan for Shorts, Reels, and TikTok in the local calendar.</p>
              <Link className={styles.textLink} href="/publishing">Explore publishing <ArrowUpRight size={15} aria-hidden="true" /></Link>
            </div>
            <div className={styles.schedule} aria-label="Example day in the publishing calendar">
              <div className={styles.scheduleHead}><CalendarDays size={19} aria-hidden="true" /><strong>Release plan</strong><span>EXAMPLE DAY</span></div>
              {platformPlan.map(post=><div className={styles.scheduleRow} key={post.name}><time>{post.time}</time><span aria-hidden="true">{post.letter}</span><div><strong>{post.clip}</strong><small>{post.name}</small></div></div>)}
            </div>
          </div>
        </section>

        <section className={styles.cta} aria-labelledby="cta-title">
          <div className={styles.section}>
            <div><Scissors size={27} aria-hidden="true" /><h2 id="cta-title">Your next cut <em>starts here.</em></h2></div>
            <StudioLink>Launch Spliceform</StudioLink>
          </div>
        </section>
      </main>
      <footer className={styles.footer}>
        <div className={styles.section}>
          <Link href="/" aria-label="Spliceform home"><Wordmark /></Link>
          <nav aria-label="Footer"><a href="#workflow">Workflow</a><a href="#editing">Editing</a><a href="#publishing">Publishing</a><Link href="/dashboard">Studio <ArrowRight size={13} aria-hidden="true" /></Link></nav>
          <small>Local studio demo</small>
        </div>
      </footer>
    </div>
  );
}
