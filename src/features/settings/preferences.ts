"use client";

import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { AuthUserBundle } from "@/services/api";

export type StudioTheme = "dark" | "light" | "system";

export type StudioPreferences = {
  name: string;
  email: string;
  theme: StudioTheme;
  reducedMotion: boolean;
  notifyProjects: boolean;
  notifyPublishing: boolean;
  language: string;
  ratio: string;
  remember: boolean;
  speechModel: string;
  speechLanguage: string;
  provider: { provider: string; model: string; baseUrl: string };
};

const defaults: StudioPreferences = {
  name: "Alex Morgan", email: "", theme: "dark", reducedMotion: false, notifyProjects: true, notifyPublishing: false,
  language: "English", ratio: "9:16", remember: true, speechModel: "Whisper base", speechLanguage: "Auto-detect",
  provider: { provider: "OpenAI", model: "GPT-4.1 mini", baseUrl: "" },
};

let demoSnapshot: StudioPreferences | null = null;
let accountId: string | null = null;

export const useStudioPreferences = create<StudioPreferences & {
  syncError: string;
  update: (values: Partial<StudioPreferences>) => void;
}>()(persist(
  (set) => ({ ...defaults, syncError: "", update: (values) => set(values) }),
  {
    name: "spliceform-preferences", version: 1,
    partialize: ({ update, syncError, ...preferences }) => {
      void update;
      void syncError;
      const local = demoSnapshot ?? preferences;
      return local.remember ? local : { remember: false };
    },
  },
));

export function loadAccountPreferences(user: AuthUserBundle | null) {
  if (!user) {
    if (demoSnapshot) {
      const previous = demoSnapshot;
      demoSnapshot = null;
      accountId = null;
      useStudioPreferences.setState({ ...previous, syncError: "" });
    }
    return;
  }
  if (!demoSnapshot) {
    const { update, syncError, ...local } = useStudioPreferences.getState();
    void update;
    void syncError;
    demoSnapshot = local;
  }
  const switched = user.id !== accountId;
  accountId = user.id;
  // Only copy studio preference fields. Server data must never replace store methods.
  const settings = Object.fromEntries(Object.entries(user.preferences ?? {}).filter(([key, value]) =>
    Object.hasOwn(defaults, key) && typeof value === typeof defaults[key as keyof StudioPreferences] &&
    key !== "provider" && key !== "name" && key !== "email",
  ));
  useStudioPreferences.setState({
    ...(switched ? defaults : {}), ...settings, name: user.display_name, email: user.email, syncError: "",
  });
}
