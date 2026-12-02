import { Clips } from "@/features/projects"

export const metadata = { title: "Clip library" }

export default async function Page({ searchParams }: { searchParams: Promise<{ project?: string | string[] }> }) {
  const { project } = await searchParams
  return <Clips projectId={typeof project === "string" ? project : undefined} />
}
