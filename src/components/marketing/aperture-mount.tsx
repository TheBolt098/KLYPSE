"use client";
import dynamic from "next/dynamic";
import { Component, type ReactNode, useEffect, useRef, useState } from "react";

const ApertureScene = dynamic(() => import("./aperture-scene"), { ssr: false });

class SceneBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? null : this.props.children;
  }
}

export function ApertureMount({ className }: { className: string }) {
  const host = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    const element = host.current;
    const media = window.matchMedia("(min-width: 960px) and (prefers-reduced-motion: no-preference) and (pointer: fine)");
    if (!element || !("IntersectionObserver" in window) || navigator.hardwareConcurrency < 4) return;
    let inView = false;
    let capable: boolean | undefined;
    function update() {
      const shouldRender = media.matches && inView && !document.hidden;
      if (!shouldRender) {
        setVisible(false);
        return;
      }
      if (capable === undefined) {
        try {
          const context = document.createElement("canvas").getContext("webgl2", { failIfMajorPerformanceCaveat: true });
          capable = Boolean(context);
          context?.getExtension("WEBGL_lose_context")?.loseContext();
        } catch {
          capable = false;
        }
      }
      setVisible(capable);
      if (capable) setReady(true);
    }
    const observer = new IntersectionObserver(([entry]) => {
      inView = entry.isIntersecting;
      update();
    });
    observer.observe(element);
    media.addEventListener("change", update);
    document.addEventListener("visibilitychange", update);
    return () => {
      observer.disconnect();
      media.removeEventListener("change", update);
      document.removeEventListener("visibilitychange", update);
    };
  }, []);

  return <div className={className} ref={host} aria-hidden="true">{ready && <SceneBoundary><ApertureScene active={visible} /></SceneBoundary>}</div>;
}
