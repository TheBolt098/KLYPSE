import { Analysis } from "@/features/projects"

export const metadata = { title: "Project analysis" }

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params
  return <Analysis projectId={id} />
}
