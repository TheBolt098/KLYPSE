import { Editor } from "@/features/editor"

export const metadata = { title: "Editor" }

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params
  return <Editor clipId={id} />
}
