"use client"

import { create } from "zustand"
import { persist } from "zustand/middleware"
import { loadAccountPreferences } from "@/features/settings/preferences"
import { getSupabaseClient, isSupabaseConfigured } from "@/lib/supabase"
import { api, ApiError, registerTokenProvider, type AuthUserBundle } from "@/services/api"

interface AuthState {
  accessToken: string | null
  refreshToken: string | null
  user: AuthUserBundle | null
  mode: "demo" | "local" | "supabase"
  hydrated: boolean
  loading: boolean
  setSession: (accessToken: string, refreshToken: string, user: AuthUserBundle, mode: "local" | "supabase") => void
  clearSession: () => void
  hydrate: () => Promise<void>
  login: (email: string, password: string) => Promise<void>
  register: (email: string, password: string, displayName: string) => Promise<"signed-in" | "confirm-email">
  logout: () => Promise<void>
  refresh: () => Promise<string | null>
  deleteAccount: () => Promise<void>
}

let refreshFlight: { token: string; request: Promise<string | null> } | null = null

export const useAuth = create<AuthState>()(
  persist(
    (set, get) => ({
      accessToken: null,
      refreshToken: null,
      user: null,
      mode: "demo",
      hydrated: false,
      loading: false,

      setSession: (accessToken, refreshToken, user, mode) =>
        set({ accessToken, refreshToken, user, mode, hydrated: true }),

      clearSession: () =>
        set({ accessToken: null, refreshToken: null, user: null, mode: "demo", hydrated: true }),

      hydrate: async () => {
        if (get().loading) return
        set({ loading: true })
        try {
          const sb = getSupabaseClient()
          if (sb) {
            const { data } = await sb.auth.getSession()
            if (data.session) {
              set({
                accessToken: data.session.access_token,
                refreshToken: data.session.refresh_token,
                mode: "supabase",
              })
              const me = await api.auth.me()
              set({ user: me, hydrated: true, loading: false })
              return
            }
          }

          const previous = get().accessToken
          if (previous) {
            try {
              const user = await api.auth.me()
              if (get().accessToken === previous || get().user?.id === user.id) set({ user })
            } catch (error) {
              if (error instanceof ApiError && error.status === 401 && get().accessToken === previous) {
                const refreshed = await get().refresh()
                if (!refreshed && get().accessToken === previous) get().clearSession()
              }
            }
          }
        } catch {
          // An unavailable identity provider must not invalidate a saved session.
        } finally {
          set({ hydrated: true, loading: false })
        }
      },

      login: async (email, password) => {
        const sb = getSupabaseClient()
        if (sb && isSupabaseConfigured()) {
          const { data, error } = await sb.auth.signInWithPassword({ email, password })
          if (error || !data.session) throw new Error(error?.message || "Sign in failed.")
          set({
            accessToken: data.session.access_token,
            refreshToken: data.session.refresh_token,
            mode: "supabase",
          })
          const me = await api.auth.me()
          set({ user: me, hydrated: true })
          return
        }
        const res = await api.auth.login({ email, password })
        set({
          accessToken: res.access_token,
          refreshToken: res.refresh_token,
          user: res.user,
          mode: "local",
          hydrated: true,
        })
      },

      register: async (email, password, displayName) => {
        const sb = getSupabaseClient()
        if (sb && isSupabaseConfigured()) {
          const { data, error } = await sb.auth.signUp({
            email,
            password,
            options: { data: { display_name: displayName } },
          })
          if (error) throw new Error(error.message)
          if (data.session) {
            set({
              accessToken: data.session.access_token,
              refreshToken: data.session.refresh_token,
              mode: "supabase",
            })
            const me = await api.auth.me()
            set({ user: me, hydrated: true })
            return "signed-in"
          }
          return "confirm-email"
        }
        const res = await api.auth.register({ email, password, display_name: displayName })
        get().setSession(res.access_token, res.refresh_token, res.user, "local")
        return "signed-in"
      },

      logout: async () => {
        try {
          const sb = getSupabaseClient()
          if (sb) await sb.auth.signOut()
          if (get().accessToken) await api.auth.logout().catch(() => {})
        } finally {
          get().clearSession()
        }
      },

      refresh: async () => {
        const { refreshToken, mode } = get()
        if (!refreshToken) return null
        if (refreshFlight?.token === refreshToken) return refreshFlight.request
        const request = (async () => {
          const sb = getSupabaseClient()
          if (sb && mode === "supabase") {
            const { data, error } = await sb.auth.refreshSession()
            if (get().refreshToken !== refreshToken) return null
            if (error || !data.session) return null
            set({ accessToken: data.session.access_token, refreshToken: data.session.refresh_token })
            return data.session.access_token
          }
          try {
            const res = await api.auth.refresh(refreshToken)
            if (get().refreshToken !== refreshToken) return null
            get().setSession(res.access_token, res.refresh_token, res.user, "local")
            return res.access_token
          } catch (error) {
            if (error instanceof ApiError && error.status === 401 && get().refreshToken === refreshToken) {
              get().clearSession()
              return null
            }
            throw error
          }
        })()
        refreshFlight = { token: refreshToken, request }
        try {
          return await request
        } finally {
          if (refreshFlight?.request === request) refreshFlight = null
        }
      },

      deleteAccount: async () => {
        await api.users.deleteAccount()
        const sb = getSupabaseClient()
        if (sb) await sb.auth.signOut().catch(() => {})
        get().clearSession()
      },
    }),
    {
      name: "spliceform-auth-v1",
      partialize: ({ accessToken, refreshToken, user, mode }) => ({
        accessToken,
        refreshToken,
        user,
        mode,
      }),
    },
  ),
)

if (typeof window !== "undefined") {
  const auth = useAuth.getState()
  loadAccountPreferences(auth.accessToken ? auth.user : null)
  useAuth.subscribe((state, previous) => {
    if (state.user !== previous.user || Boolean(state.accessToken) !== Boolean(previous.accessToken)) {
      loadAccountPreferences(state.accessToken ? state.user : null)
    }
  })
}

registerTokenProvider({
  getSubject: () => useAuth.getState().user?.id ?? null,
  getAccessToken: () => useAuth.getState().accessToken,
  refreshAccessToken: () => useAuth.getState().refresh(),
})
