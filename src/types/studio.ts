import type { EditorSettings } from "@/features/editor/model"
export type { EditorSettings }

export interface Project {
  id: string
  title: string
  source: "upload" | "url" | "sample"
  sourceUrl?: string
  mediaId?: string
  thumbnail: string
  duration: number
  size: number
  createdAt: string
  creatorId: string
  status: "draft" | "analyzing" | "ready"
  analysisStartedAt?: number
}

export interface Clip {
  id: string
  projectId: string
  title: string
  hook: string
  category: string
  transcript: string
  start: number
  end: number
  score: number
  thumbnail: string
  selected: boolean
  settings?: EditorSettings
}

export interface Creator {
  id: string
  name: string
  avatar: string
  color: string
  language: string
  captionStyle: string
  aspectRatio: string
  clipDuration: number
  aiPreference: string
  publishingPreference: string
}

export interface Post {
  id: string
  clipId: string
  title: string
  description: string
  platform: "YouTube" | "Instagram" | "TikTok"
  scheduledAt: string
  status: "scheduled" | "published" | "failed"
}
