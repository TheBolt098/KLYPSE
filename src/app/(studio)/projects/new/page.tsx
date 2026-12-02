import { ImportWorkspace } from "@/features/projects"

export const metadata = { title: "New project" }

export default async function Page({ searchParams }: { searchParams: Promise<{ sample?: string }> }) {
  const { sample } = await searchParams
  return <ImportWorkspace initialSample={sample === "1"} />
}
