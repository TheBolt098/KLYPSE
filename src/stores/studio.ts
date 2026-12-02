"use client"

import { create } from "zustand"
import { persist } from "zustand/middleware"
import { sampleClips, sampleCreators, samplePosts, sampleProjects } from "@/data/studio"
import type { Clip, Creator, Post, Project } from "@/types/studio"

interface StudioData {
  projects: Project[]
  clips: Clip[]
  creators: Creator[]
  activeCreatorId: string
  exportQueue: string[]
  posts: Post[]
}

interface StudioActions {
  addProject: (project: Project) => void
  updateProject: (id: string, change: Partial<Project>) => void
  removeProject: (id: string) => void
  addClips: (clips: Clip[]) => void
  updateClip: (id: string, change: Partial<Clip>) => void
  removeClip: (id: string) => void
  addCreator: (creator: Creator) => void
  updateCreator: (id: string, change: Partial<Creator>) => void
  removeCreator: (id: string) => void
  setActiveCreator: (id: string) => void
  toggleExport: (id: string) => void
  addPost: (post: Post) => void
  updatePost: (id: string, change: Partial<Post>) => void
  removePost: (id: string) => void
}

function updateById<Item extends { id: string }>(items: Item[], id: string, change: Partial<Item>) {
  return items.map((item) => item.id === id ? { ...item, ...change, id } : item)
}

function upsert<Item extends { id: string }>(items: Item[], item: Item) {
  return [item, ...items.filter(({ id }) => id !== item.id)]
}

function omitClips(state: StudioData, ids: Set<string>) {
  return {
    clips: state.clips.filter((clip) => !ids.has(clip.id)),
    posts: state.posts.filter((post) => !ids.has(post.clipId)),
    exportQueue: state.exportQueue.filter((id) => !ids.has(id)),
  }
}

export const useStudio = create<StudioData & StudioActions>()(persist((set) => ({
  projects: sampleProjects,
  clips: sampleClips,
  creators: sampleCreators,
  activeCreatorId: sampleCreators[0].id,
  exportQueue: [],
  posts: samplePosts,
  addProject: (project) => set((state) => ({ projects: upsert(state.projects, project) })),
  updateProject: (id, change) => set((state) => ({ projects: updateById(state.projects, id, change) })),
  removeProject: (id) => set((state) => ({
    projects: state.projects.filter((project) => project.id !== id),
    ...omitClips(state, new Set(state.clips.filter((clip) => clip.projectId === id).map((clip) => clip.id))),
  })),
  addClips: (clips) => set((state) => {
    const projects = new Set(state.projects.map((project) => project.id))
    const combined = [...state.clips, ...clips.filter((clip) => projects.has(clip.projectId))]
    return { clips: [...new Map(combined.map((clip) => [clip.id, clip])).values()] }
  }),
  updateClip: (id, change) => set((state) => ({ clips: updateById(state.clips, id, change) })),
  removeClip: (id) => set((state) => omitClips(state, new Set([id]))),
  addCreator: (creator) => set((state) => ({
    creators: [...state.creators, creator],
    activeCreatorId: creator.id,
  })),
  updateCreator: (id, change) => set((state) => ({ creators: updateById(state.creators, id, change) })),
  removeCreator: (id) => set((state) => {
    const creators = state.creators.filter((creator) => creator.id !== id)
    if (!creators.length) return state
    const activeCreatorId = state.activeCreatorId === id ? creators[0].id : state.activeCreatorId
    return {
      creators, activeCreatorId,
      projects: state.projects.map((project) => project.creatorId === id ? { ...project, creatorId: activeCreatorId } : project),
    }
  }),
  setActiveCreator: (id) => set((state) => state.creators.some((creator) => creator.id === id) ? { activeCreatorId: id } : state),
  toggleExport: (id) => set((state) => ({
    exportQueue: state.exportQueue.includes(id)
      ? state.exportQueue.filter((queuedId) => queuedId !== id)
      : state.clips.some((clip) => clip.id === id) ? [...state.exportQueue, id] : state.exportQueue,
  })),
  addPost: (post) => set((state) => ({ posts: upsert(state.posts, post) })),
  updatePost: (id, change) => set((state) => ({ posts: updateById(state.posts, id, change) })),
  removePost: (id) => set((state) => ({ posts: state.posts.filter((post) => post.id !== id) })),
}), {
  name: "spliceform-studio-v1",
  partialize: ({ projects, clips, creators, activeCreatorId, exportQueue, posts }) => ({
    projects, clips, creators, activeCreatorId, exportQueue, posts,
  }),
}))
