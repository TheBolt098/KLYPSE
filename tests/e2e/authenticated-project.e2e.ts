import { randomUUID } from "node:crypto"
import { expect, test } from "@playwright/test"

// This test creates accounts. Enable it only against an isolated local FastAPI database.
test.skip(process.env.KLYPSE_TEST_API !== "1", "Requires the local FastAPI integration environment.")

test("a cloud project survives a fresh sign-in and stays out of the signed-out studio", async ({ page, browser, baseURL }) => {
  const email = `studio-${randomUUID()}@example.test`
  const password = `Studio-${randomUUID()}`
  const title = `Private cut ${randomUUID()}`
  await page.goto("/dashboard/")
  await page.getByRole("button", { name: "Sign in", exact: true }).click()
  const dialog = page.getByRole("dialog", { name: "Account authentication" })
  await dialog.getByRole("button", { name: "Create account" }).click()
  await dialog.getByLabel("Display name").fill("Browser editor")
  await dialog.getByLabel("Email address").fill(email)
  await dialog.getByLabel("Password", { exact: true }).fill(password)
  await dialog.getByRole("button", { name: "Create account" }).click()
  await expect(dialog).toBeHidden()

  await page.goto("/projects/new/")
  await page.getByRole("button", { name: "Use sample video" }).click()
  await page.getByLabel("Project title").fill(title)
  const created = page.waitForResponse(response =>
    response.url().endsWith("/api/v1/projects") && response.request().method() === "POST")
  await page.getByRole("button", { name: "Save draft" }).click()
  expect((await created).ok()).toBeTruthy()
  await expect(page).toHaveURL(/\/projects\/view\/\?id=/)
  await page.goto("/projects/")
  const project = page.getByRole("link").filter({ hasText: title })
  await expect(project).toBeVisible()
  await page.getByRole("button", { name: "Sign out", exact: true }).click()
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeVisible()
  await expect(project).toHaveCount(0)
  await page.reload()
  await expect(project).toHaveCount(0)
  expect(await page.evaluate(() => localStorage.getItem("spliceform-studio-v1") ?? "")).not.toContain(title)

  const fresh = await browser.newContext({ baseURL })
  try {
    const editor = await fresh.newPage()
    await editor.goto("/projects/")
    await editor.getByRole("button", { name: "Sign in", exact: true }).click()
    const login = editor.getByRole("dialog", { name: "Account authentication" })
    await login.getByLabel("Email address").fill(email)
    await login.getByLabel("Password", { exact: true }).fill(password)
    await login.getByRole("button", { name: "Sign in", exact: true }).click()
    await expect(login).toBeHidden()
    await expect(editor.getByRole("link").filter({ hasText: title })).toBeVisible()
  } finally {
    await fresh.close()
  }
})
