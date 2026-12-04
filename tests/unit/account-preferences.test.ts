import { expect, it, vi } from "vitest"

it("keeps demo settings separate from signed-in preferences across account switches", async () => {
  const values = new Map<string, string>()
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, item: string) => values.set(key, item),
    removeItem: (key: string) => values.delete(key),
  })
  vi.stubGlobal("window", { localStorage: globalThis.localStorage })
  try {
    const { loadAccountPreferences, useStudioPreferences } = await import("../../src/features/settings/preferences")
    useStudioPreferences.getState().update({ name: "Local editor", theme: "light" })
    const user = {
      id: "first", email: "first@example.com", display_name: "First editor",
      active_workspace_id: null, workspaces: [], preferences: { theme: "system", notifyProjects: false },
    }
    loadAccountPreferences(user)
    expect(useStudioPreferences.getState()).toMatchObject({ name: "First editor", theme: "system", notifyProjects: false })
    expect(values.get("spliceform-preferences")).not.toContain("first@example.com")
    loadAccountPreferences({ ...user, id: "second", display_name: "Second editor", email: "second@example.com", preferences: {} })
    expect(useStudioPreferences.getState()).toMatchObject({ name: "Second editor", theme: "dark", notifyProjects: true })
    loadAccountPreferences(null)
    expect(useStudioPreferences.getState()).toMatchObject({ name: "Local editor", email: "", theme: "light" })
  } finally {
    vi.unstubAllGlobals()
  }
})
