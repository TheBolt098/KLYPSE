"use client"

import { ArrowRight, KeyRound, LogIn, MailCheck, UserPlus, X } from "lucide-react"
import { useEffect, useState, type FormEvent, type RefObject } from "react"
import { getSupabaseClient } from "@/lib/supabase"
import { api } from "@/services/api"
import { useAuth } from "@/stores/auth"
import { useStudio } from "@/stores/studio"

type AuthMode = "login" | "register" | "forgot" | "reset"

export function AuthDialog({ panel }: { panel: RefObject<HTMLDialogElement | null> }) {
  const login = useAuth((s) => s.login)
  const register = useAuth((s) => s.register)
  const syncFromBackend = useStudio((s) => s.syncFromBackend)
  const [mode, setMode] = useState<AuthMode>("login")
  const [email, setEmail] = useState("")
  const [password, setPassword] = useState("")
  const [displayName, setDisplayName] = useState("")
  const [token, setToken] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [notice, setNotice] = useState("")

  const [supabaseRecovery, setSupabaseRecovery] = useState(false)

  useEffect(() => {
    const sb = getSupabaseClient()
    if (!sb) return
    const { data } = sb.auth.onAuthStateChange((event, session) => {
      if (event !== "PASSWORD_RECOVERY" || !session || !panel.current) return
      if (document.querySelector('dialog[aria-label="Account authentication"][open]') && !panel.current.open) return
      setSupabaseRecovery(true)
      setMode("reset")
      setPassword("")
      setError("")
      if (!panel.current.open) panel.current.showModal()
    })
    return () => data.subscription.unsubscribe()
  }, [panel])

  async function onSubmit(event: FormEvent) {
    event.preventDefault()
    setError("")
    setNotice("")
    setBusy(true)
    try {
      if (mode === "login") {
        await login(email.trim(), password)
        await syncFromBackend()
        panel.current?.close()
      } else if (mode === "register") {
        const result = await register(email.trim(), password, displayName.trim())
        setPassword("")
        if (result === "confirm-email") {
          setNotice("Check your email to confirm your account, then sign in.")
          setMode("login")
        } else {
          await syncFromBackend()
          panel.current?.close()
        }
      } else if (mode === "forgot") {
        const sb = getSupabaseClient()
        setPassword("")
        if (sb) {
          const { error } = await sb.auth.resetPasswordForEmail(email.trim(), {
            redirectTo: new URL("/settings/", window.location.origin).href,
          })
          if (error) throw error
          setNotice("Check your email for a password reset link.")
        } else {
          const result = await api.auth.forgotPassword(email.trim())
          setNotice(result.message)
          setToken("")
          setMode("reset")
        }
      } else if (mode === "reset") {
        const sb = getSupabaseClient()
        if (supabaseRecovery && sb) {
          const { error } = await sb.auth.updateUser({ password })
          if (error) throw error
          await sb.auth.signOut()
          useAuth.getState().clearSession()
          setSupabaseRecovery(false)
          setNotice("Password updated. Sign in with your new password.")
        } else {
          const result = await api.auth.resetPassword(token.trim(), password)
          setNotice(result.message)
        }
        setToken("")
        setPassword("")
        setMode("login")
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed.")
    } finally {
      setBusy(false)
    }
  }

  return (
    <dialog
      ref={panel}
      aria-label="Account authentication"
      className="sf-panel"
      onClose={() => { setPassword(""); setToken(""); setError(""); setNotice(""); setSupabaseRecovery(false); setMode("login") }}
      onClick={(event) => {
        if (event.target !== event.currentTarget) return
        const bounds = event.currentTarget.getBoundingClientRect()
        if (
          event.clientX < bounds.left ||
          event.clientX > bounds.right ||
          event.clientY < bounds.top ||
          event.clientY > bounds.bottom
        ) {
          event.currentTarget.close()
        }
      }}
    >
      <header className="sf-panel-heading">
        <h2>
          {mode === "login"
            ? "Sign in to KLYPSE"
            : mode === "register"
              ? "Create your studio account"
              : mode === "forgot"
                ? "Recover password"
                : "Set new password"}
        </h2>
        <form method="dialog">
          <button className="sf-icon" aria-label="Close authentication dialog">
            <X size={18} aria-hidden="true" />
          </button>
        </form>
      </header>
      <p className="sf-panel-copy">
        Sign in to sync projects, media, edits, exports, and analytics across devices.
      </p>
      <form onSubmit={onSubmit} style={{ display: "grid", gap: "12px", marginTop: "12px" }}>
        {mode === "register" && (
          <label style={{ display: "grid", gap: "6px", fontSize: "13px" }}>
            Display name
            <input
              type="text"
              className="pj-field"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder="Alex Morgan"
              required
            />
          </label>
        )}
        {mode !== "reset" && (
          <label style={{ display: "grid", gap: "6px", fontSize: "13px" }}>
            Email address
            <input
              type="email"
              className="pj-field"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@studio.com"
              required
            />
          </label>
        )}
        {mode === "reset" && !supabaseRecovery && (
          <label style={{ display: "grid", gap: "6px", fontSize: "13px" }}>
            Recovery token
            <input
              type="text"
              className="pj-field"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              required
            />
          </label>
        )}
        {(mode === "login" || mode === "register" || mode === "reset") && (
          <label style={{ display: "grid", gap: "6px", fontSize: "13px" }}>
            {mode === "reset" ? "New password" : "Password"}
            <input
              type="password"
              className="pj-field"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              minLength={8}
              maxLength={256}
              placeholder="Minimum 8 characters"
              required
            />
          </label>
        )}

        {error && (
          <p className="pj-error" role="alert" style={{ margin: 0 }}>
            {error}
          </p>
        )}
        {notice && (
          <p role="status" style={{ margin: 0, fontSize: "13px", color: "var(--accent, #dcf66b)" }}>
            {notice}
          </p>
        )}

        <button type="submit" className="sf-primary" disabled={busy}>
          {mode === "login" ? (
            <>
              <LogIn size={16} aria-hidden="true" /> {busy ? "Signing in…" : "Sign in"}
            </>
          ) : mode === "register" ? (
            <>
              <UserPlus size={16} aria-hidden="true" /> {busy ? "Creating account…" : "Create account"}
            </>
          ) : mode === "forgot" ? (
            <>
              <MailCheck size={16} aria-hidden="true" /> {busy ? "Sending…" : "Send recovery instructions"}
            </>
          ) : (
            <>
              <KeyRound size={16} aria-hidden="true" /> {busy ? "Updating…" : "Update password"}
            </>
          )}
          <ArrowRight size={15} aria-hidden="true" />
        </button>
      </form>
      <div style={{ display: "flex", gap: "12px", marginTop: "14px", flexWrap: "wrap", fontSize: "13px" }}>
        {mode !== "login" && (
          <button type="button" className="pj-btn pj-ghost" onClick={() => { setMode("login"); setError(""); }}>
            Sign in instead
          </button>
        )}
        {mode !== "register" && (
          <button type="button" className="pj-btn pj-ghost" onClick={() => { setMode("register"); setError(""); }}>
            Create account
          </button>
        )}
        {mode === "login" && (
          <button type="button" className="pj-btn pj-ghost" onClick={() => { setMode("forgot"); setError(""); }}>
            Forgot password?
          </button>
        )}
      </div>
    </dialog>
  )
}
