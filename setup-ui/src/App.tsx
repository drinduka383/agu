import * as React from "react";
import {
  BookOpen,
  Check,
  CircleAlert,
  Compass,
  Copy,
  Download,
  FileCode2,
  Info,
  MapPin,
  Menu,
  Moon,
  Plus,
  Power,
  Rss,
  Search,
  Sun,
  Tablet,
  Upload,
  X,
} from "lucide-react";

import { RemovableBadge } from "@/components/RemovableBadge";
import { SettingsRow } from "@/components/SettingsRow";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Separator } from "@/components/ui/separator";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";
import type { AguBootstrap, AguFormState, FeedState, SaveResult } from "@/types";

interface ToastItem {
  id: number;
  message: string;
  undoLabel?: string;
  onUndo?: () => void;
}

interface FilteredRow {
  id: string;
  keywords: string;
  node: React.ReactNode;
}

const READING_PRESETS = [
  { value: "brief", label: "7m", min: 6, target: 7, max: 9 },
  { value: "classic", label: "11m", min: 8, target: 11, max: 14 },
  { value: "long", label: "16m", min: 12, target: 16, max: 20 },
] as const;

const LOCAL_POLICIES = [
  { value: "none", label: "Off", appetite: 0 },
  { value: "utility_only", label: "Practical & civic", appetite: 2 },
  { value: "ordinary", label: "Full local news", appetite: 3 },
  { value: "exception_only", label: "Major stories only", appetite: 1 },
] as const;

function initFormState(boot: AguBootstrap): AguFormState {
  const cloned: AguFormState = JSON.parse(JSON.stringify(boot.state));
  if (!boot.exists && cloned.edition.timezone === "UTC") {
    try {
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
      if (tz && tz.includes("/")) {
        cloned.edition.timezone = tz;
      }
    } catch {
      // Keep UTC when browser timezone is unavailable.
    }
  }
  return cloned;
}

function getInitialDarkMode(): boolean {
  try {
    const stored = window.localStorage.getItem("agu-setup-theme");
    if (stored === "dark") return true;
    if (stored === "light") return false;
  } catch {
    // Ignore storage failures in restricted browsers.
  }
  return Boolean(
    window.matchMedia &&
      window.matchMedia("(prefers-color-scheme: dark)").matches
  );
}

export default function App({ boot }: { boot: AguBootstrap }) {
  const [state, setState] = React.useState<AguFormState>(() =>
    initFormState(boot)
  );
  const [darkMode, setDarkMode] = React.useState<boolean>(getInitialDarkMode);
  const [activeSection, setActiveSection] = React.useState<string>("general");
  const [searchQuery, setSearchQuery] = React.useState<string>("");
  const [mobileNavOpen, setMobileNavOpen] = React.useState<boolean>(false);

  const [isValid, setIsValid] = React.useState<boolean>(false);
  const [isValidating, setIsValidating] = React.useState<boolean>(true);
  const [isSaving, setIsSaving] = React.useState<boolean>(false);
  const [serverStopped, setServerStopped] = React.useState<boolean>(false);
  const [lastError, setLastError] = React.useState<string>("");
  const [lastToml, setLastToml] = React.useState<string>("");
  const [savedResult, setSavedResult] = React.useState<SaveResult | null>(null);

  const [showCustomPace, setShowCustomPace] = React.useState<boolean>(false);
  const [showTopicSuggestions, setShowTopicSuggestions] =
    React.useState<boolean>(false);
  const [showStarterFeeds, setShowStarterFeeds] =
    React.useState<boolean>(false);
  const [showRawConfig, setShowRawConfig] = React.useState<boolean>(false);
  const [editingFeeds, setEditingFeeds] = React.useState<Set<string>>(
    () => new Set()
  );

  // Local input draft values
  const [customLangDraft, setCustomLangDraft] = React.useState<string>("");
  const [topicDraft, setTopicDraft] = React.useState<string>("");
  const [exclusionDraft, setExclusionDraft] = React.useState<string>("");
  const [feedUrlDraft, setFeedUrlDraft] = React.useState<string>("");
  const [kagiCategoryDraft, setKagiCategoryDraft] = React.useState<string>("");
  const [nearbyDraft, setNearbyDraft] = React.useState<string>(() =>
    (boot.state.profile.nearby_regions || []).join(", ")
  );

  // Select reset keys so "Add ..." dropdowns stay ready for another choice
  const [langSelectValue, setLangSelectValue] = React.useState<string>("");
  const [localCatSelectValue, setLocalCatSelectValue] =
    React.useState<string>("");
  const [kagiSelectValue, setKagiSelectValue] = React.useState<string>("");
  const [researchSelectValue, setResearchSelectValue] =
    React.useState<string>("");

  const [toasts, setToasts] = React.useState<ToastItem[]>([]);
  const toastIdRef = React.useRef<number>(1);
  const opmlInputRef = React.useRef<HTMLInputElement | null>(null);

  const broadKeys = React.useMemo(
    () => new Set(boot.schema.broad_keys || []),
    [boot.schema.broad_keys]
  );
  const topicLabels = React.useMemo(
    () => new Map(boot.schema.topics.map((t) => [t.key, t.label])),
    [boot.schema.topics]
  );
  const langLabels = React.useMemo(
    () => new Map(boot.schema.languages.map((l) => [l.code, l.label])),
    [boot.schema.languages]
  );
  const localCatLabels = React.useMemo(
    () => new Map(boot.schema.local_categories.map((c) => [c.key, c.label])),
    [boot.schema.local_categories]
  );
  const resLabels = React.useMemo(
    () => new Map(boot.schema.research_sources.map((s) => [s.id, s.label])),
    [boot.schema.research_sources]
  );
  const kagiLabels = React.useMemo(
    () => new Map(boot.schema.kagi_categories.map((c) => [c.id, c.label])),
    [boot.schema.kagi_categories]
  );

  React.useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle("dark", darkMode);
    root.dataset.mode = darkMode ? "dark" : "light";
    try {
      window.localStorage.setItem(
        "agu-setup-theme",
        darkMode ? "dark" : "light"
      );
    } catch {
      // Ignore storage failures.
    }
  }, [darkMode]);

  const pushToast = React.useCallback(
    (message: string, undo?: { label: string; action: () => void }) => {
      const id = toastIdRef.current++;
      setToasts((prev) => [
        ...prev.slice(-2),
        { id, message, undoLabel: undo?.label, onUndo: undo?.action },
      ]);
      window.setTimeout(() => {
        setToasts((prev) => prev.filter((item) => item.id !== id));
      }, undo ? 6000 : 2800);
    },
    []
  );

  const dismissToast = React.useCallback((id: number) => {
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const postJson = React.useCallback(
    async <T = Record<string, unknown>,>(
      endpoint: string,
      payload: unknown
    ): Promise<T & { ok?: boolean; error?: string }> => {
      try {
        const res = await fetch(endpoint, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Agu-Csrf": boot.csrf,
          },
          body: JSON.stringify(payload),
        });
        return (await res.json()) as T & { ok?: boolean; error?: string };
      } catch (err) {
        return { ok: false, error: String(err) } as T & {
          ok?: boolean;
          error?: string;
        };
      }
    },
    [boot.csrf]
  );

  const updateState = React.useCallback(
    (updater: (prev: AguFormState) => AguFormState) => {
      setSavedResult(null);
      setState(updater);
    },
    []
  );

  React.useEffect(() => {
    if (serverStopped) return;
    let cancelled = false;
    setIsValidating(true);
    const timer = window.setTimeout(async () => {
      const res = await postJson<{ toml?: string }>("/api/validate", state);
      if (cancelled) return;
      setIsValidating(false);
      if (res.ok) {
        setIsValid(true);
        setLastError("");
        if (typeof res.toml === "string") setLastToml(res.toml);
      } else {
        setIsValid(false);
        setLastError(res.error || "Check settings before saving.");
        if (typeof res.toml === "string") setLastToml(res.toml);
      }
    }, 140);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [postJson, serverStopped, state]);

  React.useEffect(() => {
    if (searchQuery.trim() || showRawConfig) return;
    if (!("IntersectionObserver" in window)) return;
    const sections = Array.from(
      document.querySelectorAll<HTMLElement>("section[data-section-id]")
    ).filter((el) => el.dataset.sectionId !== "config");
    if (!sections.length) return;

    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((entry) => entry.isIntersecting)
          .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
        if (visible.length > 0) {
          const next = (visible[0].target as HTMLElement).dataset.sectionId;
          if (next) setActiveSection(next);
        }
      },
      { rootMargin: "-12% 0px -68% 0px", threshold: 0 }
    );
    sections.forEach((sec) => observer.observe(sec));
    return () => observer.disconnect();
  }, [searchQuery, showRawConfig]);

  const prettyTopic = React.useCallback(
    (key: string) =>
      topicLabels.get(key) ||
      key.replace(/_/g, " ").replace(/\b\w/g, (ch) => ch.toUpperCase()),
    [topicLabels]
  );

  const chosenTopics = React.useMemo(() => {
    const out: Array<{ key: string; weight: number; bucket: "broad" | "specific" }> = [];
    for (const [key, weight] of Object.entries(state.profile.broad_interests || {})) {
      out.push({ key, weight: Number(weight), bucket: "broad" });
    }
    for (const [key, weight] of Object.entries(state.profile.specific_interests || {})) {
      out.push({ key, weight: Number(weight), bucket: "specific" });
    }
    return out;
  }, [state.profile.broad_interests, state.profile.specific_interests]);

  const activeSourceCount = React.useMemo(() => {
    return (
      state.feeds.filter((f) => (f.url || "").trim()).length +
      (state.providers.kagi.enabled ? 1 : 0) +
      (state.providers.research.enabled ? 1 : 0)
    );
  }, [state.feeds, state.providers.kagi.enabled, state.providers.research.enabled]);

  const addTopic = React.useCallback(
    (raw: string) => {
      const key = raw.trim().toLowerCase().replace(/\s+/g, "_");
      if (!key || key === "world") return;
      updateState((prev) => {
        const broad = { ...prev.profile.broad_interests };
        const specific = { ...prev.profile.specific_interests };
        if (broadKeys.has(key)) {
          delete specific[key];
          broad[key] = broad[key] || 2;
        } else {
          delete broad[key];
          specific[key] = specific[key] || 2;
        }
        return {
          ...prev,
          profile: {
            ...prev.profile,
            broad_interests: broad,
            specific_interests: specific,
          },
        };
      });
    },
    [broadKeys, updateState]
  );

  const setTopicWeight = React.useCallback(
    (key: string, bucket: "broad" | "specific", weight: number) => {
      updateState((prev) => {
        const nextProfile = { ...prev.profile };
        if (bucket === "broad") {
          nextProfile.broad_interests = {
            ...prev.profile.broad_interests,
            [key]: weight,
          };
        } else {
          nextProfile.specific_interests = {
            ...prev.profile.specific_interests,
            [key]: weight,
          };
        }
        return { ...prev, profile: nextProfile };
      });
    },
    [updateState]
  );

  const removeTopic = React.useCallback(
    (key: string, bucket: "broad" | "specific") => {
      updateState((prev) => {
        const nextProfile = { ...prev.profile };
        if (bucket === "broad") {
          const next = { ...prev.profile.broad_interests };
          delete next[key];
          nextProfile.broad_interests = next;
        } else {
          const next = { ...prev.profile.specific_interests };
          delete next[key];
          nextProfile.specific_interests = next;
        }
        return { ...prev, profile: nextProfile };
      });
    },
    [updateState]
  );

  const addLanguage = React.useCallback(
    (rawCode: string) => {
      const code = rawCode.trim();
      if (!code) return;
      updateState((prev) => {
        if (prev.edition.languages.includes(code)) return prev;
        return {
          ...prev,
          edition: {
            ...prev.edition,
            languages: [...prev.edition.languages, code],
          },
        };
      });
    },
    [updateState]
  );

  const removeLanguage = React.useCallback(
    (idx: number) => {
      updateState((prev) => {
        if (prev.edition.languages.length <= 1) return prev;
        const nextLangs = prev.edition.languages.filter((_, i) => i !== idx);
        return {
          ...prev,
          edition: {
            ...prev.edition,
            languages: nextLangs,
            language: nextLangs[0] || "en",
          },
        };
      });
    },
    [updateState]
  );

  const addExclusion = React.useCallback(() => {
    const val = exclusionDraft.trim();
    if (!val) return;
    setExclusionDraft("");
    updateState((prev) => {
      if (prev.profile.exclusions.includes(val)) return prev;
      return {
        ...prev,
        profile: {
          ...prev.profile,
          exclusions: [...prev.profile.exclusions, val],
        },
      };
    });
  }, [exclusionDraft, updateState]);

  const addFeedUrl = React.useCallback(() => {
    const url = feedUrlDraft.trim();
    if (!url) return;
    setFeedUrlDraft("");
    const guessedName = url
      .replace(/^https?:\/\//i, "")
      .split("/")[0]
      .replace(/^www\./i, "");
    updateState((prev) => ({
      ...prev,
      feeds: [
        ...prev.feeds,
        {
          id: "",
          name: guessedName || url,
          url,
          language: prev.edition.language || "en",
          section: "",
          topics: [],
          priority: 1,
          extract_linked_pages: false,
          trusted_image_hosts: [],
        },
      ],
    }));
  }, [feedUrlDraft, updateState]);

  const removeFeed = React.useCallback(
    (idx: number) => {
      const removed = state.feeds[idx];
      if (!removed) return;
      updateState((prev) => ({
        ...prev,
        feeds: prev.feeds.filter((_, i) => i !== idx),
      }));
      pushToast(`Removed ${removed.name || "feed"}`, {
        label: "Undo",
        action: () => {
          updateState((prev) => {
            const next = [...prev.feeds];
            next.splice(Math.min(idx, next.length), 0, removed);
            return { ...prev, feeds: next };
          });
        },
      });
    },
    [pushToast, state.feeds, updateState]
  );

  const updateFeed = React.useCallback(
    (idx: number, patch: Partial<FeedState>) => {
      updateState((prev) => ({
        ...prev,
        feeds: prev.feeds.map((feed, i) =>
          i === idx ? { ...feed, ...patch } : feed
        ),
      }));
    },
    [updateState]
  );

  const handleOpmlFile = React.useCallback(
    async (event: React.ChangeEvent<HTMLInputElement>) => {
      const file = event.target.files?.[0];
      if (!file) return;
      const text = await file.text();
      event.target.value = "";
      const res = await postJson<{ feeds?: FeedState[] }>("/api/parse-opml", {
        opml: text,
        default_language: state.edition.language || "",
      });
      if (!res.ok || !Array.isArray(res.feeds)) {
        pushToast(`OPML import failed: ${res.error || "invalid file"}`);
        return;
      }
      const existing = new Set(
        state.feeds.map((f) => (f.url || "").trim().toLowerCase())
      );
      const freshFeeds = res.feeds.filter((f) => {
        const key = (f.url || "").trim().toLowerCase();
        if (!key || existing.has(key)) return false;
        existing.add(key);
        return true;
      });
      if (freshFeeds.length > 0) {
        updateState((prev) => ({
          ...prev,
          feeds: [...prev.feeds, ...freshFeeds],
        }));
      }
      pushToast(
        `Imported ${freshFeeds.length} feed${freshFeeds.length === 1 ? "" : "s"}`
      );
    },
    [postJson, pushToast, state.edition.language, state.feeds, updateState]
  );

  const handleSave = React.useCallback(async () => {
    if (!isValid || isSaving || serverStopped) return;
    setIsSaving(true);
    const res = await postJson<SaveResult>("/api/save", state);
    setIsSaving(false);
    if (!res.ok) {
      setIsValid(false);
      setLastError(res.error || "Could not save configuration.");
      pushToast(res.error || "Save failed");
      return;
    }
    setSavedResult(res);
    setIsValid(true);
    if (typeof res.toml === "string") setLastToml(res.toml);
    pushToast(`Saved ${boot.target_name}`);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }, [boot.target_name, isSaving, isValid, postJson, pushToast, serverStopped, state]);

  const handleDownload = React.useCallback(() => {
    if (!lastToml) return;
    const blob = new Blob([lastToml], { type: "application/toml;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = boot.target_name || "agu.toml";
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    pushToast(`Downloaded ${boot.target_name || "agu.toml"}`);
  }, [boot.target_name, lastToml, pushToast]);

  const handleStopServer = React.useCallback(async () => {
    await postJson("/api/shutdown", {});
    setServerStopped(true);
    pushToast("Server stopped. You can close this tab.");
  }, [postJson, pushToast]);

  const copyText = React.useCallback(
    async (text: string, label: string) => {
      try {
        await navigator.clipboard.writeText(text);
        pushToast(label);
      } catch {
        pushToast("Could not access clipboard");
      }
    },
    [pushToast]
  );

  const jumpToSection = React.useCallback((sectionId: string) => {
    setShowRawConfig(false);
    setSearchQuery("");
    setActiveSection(sectionId);
    setMobileNavOpen(false);
    window.requestAnimationFrame(() => {
      const target = document.getElementById(`sec-${sectionId}`);
      if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  }, []);

  const toggleConfigSection = React.useCallback(() => {
    setMobileNavOpen(false);
    setShowRawConfig((prev) => {
      const next = !prev;
      if (next) {
        window.requestAnimationFrame(() => {
          const target = document.getElementById("sec-config");
          if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
        });
      }
      return next;
    });
  }, []);

  // Derived data for controls
  const matchedPreset = READING_PRESETS.find(
    (p) =>
      state.edition.minimum_minutes === p.min &&
      state.edition.target_minutes === p.target &&
      state.edition.maximum_minutes === p.max
  );

  const remainingLanguages = boot.schema.languages.filter(
    (l) => !state.edition.languages.includes(l.code)
  );
  const chosenTopicKeys = new Set(chosenTopics.map((t) => t.key));
  const remainingTopics = boot.schema.topics.filter(
    (t) => !chosenTopicKeys.has(t.key)
  );

  const localPolicy = state.profile.local_information.policy || "none";
  const selectedLocalCats =
    state.profile.local_information.useful_categories || [];
  const remainingLocalCats = boot.schema.local_categories.filter(
    (c) => !selectedLocalCats.includes(c.key)
  );

  const existingFeedUrls = new Set(
    state.feeds.map((f) => (f.url || "").trim().toLowerCase())
  );
  const availableStarterFeeds = boot.schema.starter_feeds.filter(
    (f) => !existingFeedUrls.has(f.url.toLowerCase())
  );

  const remainingKagiCats = boot.schema.kagi_categories.filter(
    (c) => !state.providers.kagi.categories.includes(c.id)
  );
  const remainingResearchSources = boot.schema.research_sources.filter(
    (s) => !state.providers.research.sources.includes(s.id)
  );

  const isBasicCover = state.edition.cover_style === "none";

  // Build searchable section models
  const sections: Array<{
    id: string;
    title: string;
    icon: React.ComponentType<{
      className?: string;
      "aria-hidden"?: boolean | "true" | "false";
    }>;
    badge?: string | number | null;
    rows: FilteredRow[];
  }> = [
    {
      id: "general",
      title: "General",
      icon: BookOpen,
      rows: [
        {
          id: "reading-length",
          keywords: "reading length minutes time duration pace budget",
          node: (
            <SettingsRow
              key="reading-length"
              title="Reading length"
              description="Target duration for each morning edition. Underfill is allowed, with no filler added."
              control={
                <>
                  <Tabs
                    value={matchedPreset ? matchedPreset.value : ""}
                    onValueChange={(val) => {
                      const preset = READING_PRESETS.find((p) => p.value === val);
                      if (!preset) return;
                      setShowCustomPace(false);
                      updateState((prev) => ({
                        ...prev,
                        edition: {
                          ...prev.edition,
                          minimum_minutes: preset.min,
                          target_minutes: preset.target,
                          maximum_minutes: preset.max,
                        },
                      }));
                    }}
                  >
                    <TabsList aria-label="Reading length preset">
                      {READING_PRESETS.map((preset) => (
                        <TabsTrigger key={preset.value} value={preset.value}>
                          {preset.label}
                        </TabsTrigger>
                      ))}
                    </TabsList>
                  </Tabs>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setShowCustomPace((v) => !v)}
                  >
                    {showCustomPace ? "Done" : "Custom"}
                  </Button>
                </>
              }
            >
              {showCustomPace ? (
                <div className="grid grid-cols-1 gap-3 border-t border-border pt-3.5 sm:grid-cols-3">
                  <div className="space-y-1.5">
                    <Label htmlFor="min-minutes" className="text-xs text-muted-foreground">
                      Minimum (min)
                    </Label>
                    <Input
                      id="min-minutes"
                      type="number"
                      min={1}
                      max={120}
                      value={state.edition.minimum_minutes}
                      onChange={(e) =>
                        updateState((prev) => ({
                          ...prev,
                          edition: {
                            ...prev.edition,
                            minimum_minutes: Number(e.target.value),
                          },
                        }))
                      }
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="target-minutes" className="text-xs text-muted-foreground">
                      Target (min)
                    </Label>
                    <Input
                      id="target-minutes"
                      type="number"
                      min={1}
                      max={120}
                      value={state.edition.target_minutes}
                      onChange={(e) =>
                        updateState((prev) => ({
                          ...prev,
                          edition: {
                            ...prev.edition,
                            target_minutes: Number(e.target.value),
                          },
                        }))
                      }
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="max-minutes" className="text-xs text-muted-foreground">
                      Maximum (min)
                    </Label>
                    <Input
                      id="max-minutes"
                      type="number"
                      min={1}
                      max={120}
                      value={state.edition.maximum_minutes}
                      onChange={(e) =>
                        updateState((prev) => ({
                          ...prev,
                          edition: {
                            ...prev.edition,
                            maximum_minutes: Number(e.target.value),
                          },
                        }))
                      }
                    />
                  </div>
                </div>
              ) : null}
            </SettingsRow>
          ),
        },
        {
          id: "languages",
          keywords: "languages multilingual bcp47 hyphenation",
          node: (
            <SettingsRow
              key="languages"
              title="Languages"
              description="Stories remain in their original language with matching e-reader hyphenation."
            >
              <div className="flex flex-wrap gap-1.5">
                {state.edition.languages.map((code, idx) => (
                  <RemovableBadge
                    key={code}
                    label={langLabels.get(code) || code}
                    onRemove={
                      state.edition.languages.length > 1
                        ? () => removeLanguage(idx)
                        : undefined
                    }
                  />
                ))}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {remainingLanguages.length > 0 ? (
                  <Select
                    value={langSelectValue}
                    onValueChange={(code) => {
                      addLanguage(code);
                      setLangSelectValue("");
                    }}
                  >
                    <SelectTrigger className="w-44" aria-label="Add language">
                      <SelectValue placeholder="Add language…" />
                    </SelectTrigger>
                    <SelectContent>
                      {remainingLanguages.map((lang) => (
                        <SelectItem key={lang.code} value={lang.code}>
                          {lang.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                ) : null}
                <Input
                  aria-label="Custom language code"
                  value={customLangDraft}
                  onChange={(e) => setCustomLangDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      addLanguage(customLangDraft);
                      setCustomLangDraft("");
                    }
                  }}
                  placeholder="Code (sv, pl, ar)…"
                  className="w-40"
                />
                {customLangDraft.trim() ? (
                  <Button
                    variant="outline"
                    onClick={() => {
                      addLanguage(customLangDraft);
                      setCustomLangDraft("");
                    }}
                  >
                    Add
                  </Button>
                ) : null}
              </div>
            </SettingsRow>
          ),
        },
        {
          id: "edition-title",
          keywords: "edition title name publication cover",
          node: (
            <SettingsRow
              key="edition-title"
              htmlFor="edition-title-input"
              title="Edition title"
              description="Shown on your cover and title page."
              control={
                <Input
                  id="edition-title-input"
                  value={state.edition.title}
                  onChange={(e) =>
                    updateState((prev) => ({
                      ...prev,
                      edition: { ...prev.edition, title: e.target.value },
                    }))
                  }
                  placeholder="agu"
                  className="w-full sm:w-52"
                />
              }
            />
          ),
        },
        {
          id: "timezone",
          keywords: "timezone clock region iana date",
          node: (
            <SettingsRow
              key="timezone"
              htmlFor="timezone-input"
              title="Timezone"
              description="Sets your daily issue date and article freshness window."
              control={
                <Input
                  id="timezone-input"
                  value={state.edition.timezone}
                  onChange={(e) =>
                    updateState((prev) => ({
                      ...prev,
                      edition: { ...prev.edition, timezone: e.target.value },
                    }))
                  }
                  placeholder="Europe/Berlin"
                  className="w-full sm:w-52"
                />
              }
            />
          ),
        },
      ],
    },
    {
      id: "interests",
      title: "Interests",
      icon: Compass,
      badge: chosenTopics.length > 0 ? chosenTopics.length : null,
      rows: [
        {
          id: "topics",
          keywords: "topics subjects interests broad specific priority core light regular",
          node: (
            <SettingsRow
              key="topics"
              title="Topics"
              description="Add subjects you want to follow and set how strongly each one is prioritized."
            >
              {chosenTopics.length > 0 ? (
                <div className="divide-y divide-border border-y border-border">
                  {chosenTopics.map((item) => (
                    <div
                      key={item.key}
                      className="flex flex-wrap items-center justify-between gap-3 py-2.5"
                    >
                      <span className="min-w-0 flex-1 text-sm font-medium text-foreground">
                        {prettyTopic(item.key)}
                      </span>
                      <div className="flex shrink-0 items-center gap-1.5">
                        <Tabs
                          value={String(item.weight)}
                          onValueChange={(val) =>
                            setTopicWeight(item.key, item.bucket, Number(val))
                          }
                        >
                          <TabsList
                            size="sm"
                            aria-label={`${prettyTopic(item.key)} priority`}
                          >
                            <TabsTrigger value="1" className="px-2 text-xs">
                              Light
                            </TabsTrigger>
                            <TabsTrigger value="2" className="px-2 text-xs">
                              Regular
                            </TabsTrigger>
                            <TabsTrigger value="3" className="px-2 text-xs">
                              Core
                            </TabsTrigger>
                          </TabsList>
                        </Tabs>
                        <Button
                          variant="ghost"
                          size="icon-sm"
                          aria-label={`Remove ${prettyTopic(item.key)}`}
                          onClick={() => removeTopic(item.key, item.bucket)}
                          className="text-muted-foreground hover:text-foreground"
                        >
                          <X className="size-3.5" aria-hidden="true" />
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              ) : null}

              <div className="flex flex-wrap items-center gap-2">
                <Input
                  aria-label="Add a topic"
                  value={topicDraft}
                  onChange={(e) => setTopicDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      addTopic(topicDraft);
                      setTopicDraft("");
                    }
                  }}
                  placeholder="Add a topic (architecture, cinema)…"
                  className="min-w-[190px] flex-1"
                />
                <Button
                  variant="outline"
                  onClick={() => {
                    addTopic(topicDraft);
                    setTopicDraft("");
                  }}
                >
                  Add
                </Button>
                {remainingTopics.length > 0 ? (
                  <Button
                    variant="ghost"
                    onClick={() => setShowTopicSuggestions((v) => !v)}
                  >
                    {showTopicSuggestions ? "Hide suggestions" : "Suggestions"}
                  </Button>
                ) : null}
              </div>

              {showTopicSuggestions && remainingTopics.length > 0 ? (
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {remainingTopics.map((topic) => (
                    <Button
                      key={topic.key}
                      variant="outline"
                      size="xs"
                      onClick={() => addTopic(topic.key)}
                    >
                      <Plus className="size-3" aria-hidden="true" />
                      {topic.label}
                    </Button>
                  ))}
                </div>
              ) : null}
            </SettingsRow>
          ),
        },
        {
          id: "world-news",
          keywords: "world news international global appetite",
          node: (
            <SettingsRow
              key="world-news"
              title="World news"
              description="Include major international developments alongside your topics."
              control={
                <Tabs
                  value={String(state.profile.world_news_appetite || 0)}
                  onValueChange={(val) =>
                    updateState((prev) => ({
                      ...prev,
                      profile: {
                        ...prev.profile,
                        world_news_appetite: Number(val),
                      },
                    }))
                  }
                >
                  <TabsList aria-label="World news level">
                    <TabsTrigger value="0">Off</TabsTrigger>
                    <TabsTrigger value="1">Light</TabsTrigger>
                    <TabsTrigger value="2">Regular</TabsTrigger>
                    <TabsTrigger value="3">Core</TabsTrigger>
                  </TabsList>
                </Tabs>
              }
            />
          ),
        },
        {
          id: "exclusions",
          keywords: "exclusions filter mute hide block words phrases",
          node: (
            <SettingsRow
              key="exclusions"
              title="Exclusions"
              description="Never include stories matching these words or phrases."
            >
              {state.profile.exclusions.length > 0 ? (
                <div className="flex flex-wrap gap-1.5">
                  {state.profile.exclusions.map((term, idx) => (
                    <RemovableBadge
                      key={term}
                      label={term}
                      onRemove={() =>
                        updateState((prev) => ({
                          ...prev,
                          profile: {
                            ...prev.profile,
                            exclusions: prev.profile.exclusions.filter(
                              (_, i) => i !== idx
                            ),
                          },
                        }))
                      }
                    />
                  ))}
                </div>
              ) : null}
              <div className="flex flex-wrap items-center gap-2">
                <Input
                  aria-label="Word or phrase to exclude"
                  value={exclusionDraft}
                  onChange={(e) => setExclusionDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      addExclusion();
                    }
                  }}
                  placeholder="Add a word or phrase to block…"
                  className="min-w-[200px] flex-1"
                />
                <Button variant="outline" onClick={addExclusion}>
                  Block
                </Button>
              </div>
            </SettingsRow>
          ),
        },
      ],
    },
    {
      id: "local",
      title: "Local",
      icon: MapPin,
      badge: localPolicy !== "none" ? "On" : null,
      rows: [
        {
          id: "local-policy",
          keywords: "local news city region country civic utility",
          node: (
            <SettingsRow
              key="local-policy"
              title="Local news"
              description="Include civic updates or everyday reporting from where you live."
              control={
                <Select
                  value={localPolicy}
                  onValueChange={(nextPolicy) => {
                    const matched = LOCAL_POLICIES.find(
                      (p) => p.value === nextPolicy
                    );
                    updateState((prev) => ({
                      ...prev,
                      profile: {
                        ...prev.profile,
                        local_information: {
                          ...prev.profile.local_information,
                          policy: nextPolicy,
                          appetite: matched ? matched.appetite : 0,
                        },
                      },
                    }));
                  }}
                >
                  <SelectTrigger className="w-48" aria-label="Local news mode">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {LOCAL_POLICIES.map((p) => (
                      <SelectItem key={p.value} value={p.value}>
                        {p.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              }
            />
          ),
        },
        ...(localPolicy !== "none"
          ? [
              {
                id: "location",
                keywords: "location city country region",
                node: (
                  <SettingsRow
                    key="location"
                    title="Location"
                    description="City and country used to recognize local reporting."
                  >
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      <div className="space-y-1.5">
                        <Label htmlFor="city-input" className="text-xs text-muted-foreground">
                          City
                        </Label>
                        <Input
                          id="city-input"
                          value={state.profile.city}
                          onChange={(e) =>
                            updateState((prev) => ({
                              ...prev,
                              profile: { ...prev.profile, city: e.target.value },
                            }))
                          }
                          placeholder="Lisbon"
                        />
                      </div>
                      <div className="space-y-1.5">
                        <Label htmlFor="country-input" className="text-xs text-muted-foreground">
                          Country or region
                        </Label>
                        <Input
                          id="country-input"
                          value={
                            state.profile.country_region === "World"
                              ? ""
                              : state.profile.country_region
                          }
                          onChange={(e) =>
                            updateState((prev) => ({
                              ...prev,
                              profile: {
                                ...prev.profile,
                                country_region:
                                  e.target.value.trim() || "World",
                              },
                            }))
                          }
                          placeholder="Portugal"
                        />
                      </div>
                    </div>
                  </SettingsRow>
                ),
              },
              {
                id: "nearby-regions",
                keywords: "nearby regions surrounding area",
                node: (
                  <SettingsRow
                    key="nearby-regions"
                    htmlFor="nearby-regions-input"
                    title="Nearby regions"
                    description="Optional surrounding areas, separated by commas."
                    control={
                      <Input
                        id="nearby-regions-input"
                        value={nearbyDraft}
                        onChange={(e) => {
                          const raw = e.target.value;
                          setNearbyDraft(raw);
                          updateState((prev) => ({
                            ...prev,
                            profile: {
                              ...prev.profile,
                              nearby_regions: raw
                                .split(",")
                                .map((part) => part.trim())
                                .filter(Boolean),
                            },
                          }));
                        }}
                        placeholder="Iberia, Balkans"
                        className="w-full sm:w-52"
                      />
                    }
                  />
                ),
              },
              {
                id: "local-categories",
                keywords: "useful categories civic education transit events culture",
                node: (
                  <SettingsRow
                    key="local-categories"
                    title="Useful categories"
                    description="Specific local subjects to prioritize in your edition."
                  >
                    {selectedLocalCats.length > 0 ? (
                      <div className="flex flex-wrap gap-1.5">
                        {selectedLocalCats.map((catKey, idx) => (
                          <RemovableBadge
                            key={catKey}
                            label={localCatLabels.get(catKey) || catKey}
                            onRemove={() =>
                              updateState((prev) => ({
                                ...prev,
                                profile: {
                                  ...prev.profile,
                                  local_information: {
                                    ...prev.profile.local_information,
                                    useful_categories:
                                      prev.profile.local_information.useful_categories.filter(
                                        (_, i) => i !== idx
                                      ),
                                  },
                                },
                              }))
                            }
                          />
                        ))}
                      </div>
                    ) : null}
                    {remainingLocalCats.length > 0 ? (
                      <Select
                        value={localCatSelectValue}
                        onValueChange={(catKey) => {
                          setLocalCatSelectValue("");
                          updateState((prev) => ({
                            ...prev,
                            profile: {
                              ...prev.profile,
                              local_information: {
                                ...prev.profile.local_information,
                                useful_categories: [
                                  ...prev.profile.local_information
                                    .useful_categories,
                                  catKey,
                                ],
                              },
                            },
                          }));
                        }}
                      >
                        <SelectTrigger className="w-56" aria-label="Add local category">
                          <SelectValue placeholder="Add local category…" />
                        </SelectTrigger>
                        <SelectContent>
                          {remainingLocalCats.map((c) => (
                            <SelectItem key={c.key} value={c.key}>
                              {c.label}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    ) : null}
                  </SettingsRow>
                ),
              },
            ]
          : []),
      ],
    },
    {
      id: "sources",
      title: "Sources",
      icon: Rss,
      badge: activeSourceCount > 0 ? activeSourceCount : null,
      rows: [
        {
          id: "rss-feeds",
          keywords: "websites rss atom feeds opml blogs direct sources",
          node: (
            <SettingsRow
              key="rss-feeds"
              title="Websites & RSS feeds"
              description="Continuous feeds fetched up to morning build time in their original voice."
            >
              {state.feeds.length > 0 ? (
                <div className="divide-y divide-border border-y border-border">
                  {state.feeds.map((feed, idx) => {
                    const rowKey = `${idx}:${feed.url}`;
                    const isOpen = editingFeeds.has(rowKey);
                    return (
                      <div key={rowKey} className="py-3">
                        <div className="flex items-start justify-between gap-3">
                          <div className="min-w-0 flex-1 space-y-0.5">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="text-sm font-medium text-foreground">
                                {feed.name || "Untitled feed"}
                              </span>
                              {feed.section ? (
                                <Badge variant="outline">{feed.section}</Badge>
                              ) : null}
                            </div>
                            <p className="truncate text-xs text-muted-foreground">
                              {feed.url}
                            </p>
                          </div>
                          <div className="flex shrink-0 items-center gap-1">
                            <Button
                              variant="ghost"
                              size="xs"
                              onClick={() => {
                                setEditingFeeds((prev) => {
                                  const next = new Set(prev);
                                  if (next.has(rowKey)) next.delete(rowKey);
                                  else next.add(rowKey);
                                  return next;
                                });
                              }}
                            >
                              {isOpen ? "Done" : "Edit"}
                            </Button>
                            <Button
                              variant="ghost"
                              size="icon-xs"
                              aria-label={`Remove ${feed.name || "feed"}`}
                              onClick={() => removeFeed(idx)}
                              className="text-muted-foreground hover:text-foreground"
                            >
                              <X className="size-3.5" aria-hidden="true" />
                            </Button>
                          </div>
                        </div>

                        {isOpen ? (
                          <div className="mt-3 grid grid-cols-1 gap-3 border-t border-border pt-3 sm:grid-cols-2">
                            <div className="space-y-1.5">
                              <Label
                                htmlFor={`feed-name-${idx}`}
                                className="text-xs text-muted-foreground"
                              >
                                Name
                              </Label>
                              <Input
                                id={`feed-name-${idx}`}
                                value={feed.name}
                                onChange={(e) =>
                                  updateFeed(idx, { name: e.target.value })
                                }
                              />
                            </div>
                            <div className="space-y-1.5">
                              <Label
                                htmlFor={`feed-section-${idx}`}
                                className="text-xs text-muted-foreground"
                              >
                                Section
                              </Label>
                              <Input
                                id={`feed-section-${idx}`}
                                value={feed.section}
                                placeholder="World, Culture, Local"
                                onChange={(e) =>
                                  updateFeed(idx, { section: e.target.value })
                                }
                              />
                            </div>
                            <div className="space-y-1.5">
                              <Label
                                htmlFor={`feed-lang-${idx}`}
                                className="text-xs text-muted-foreground"
                              >
                                Language
                              </Label>
                              <Input
                                id={`feed-lang-${idx}`}
                                value={feed.language}
                                placeholder="en"
                                onChange={(e) =>
                                  updateFeed(idx, { language: e.target.value })
                                }
                              />
                            </div>
                            <div className="space-y-1.5">
                              <Label
                                htmlFor={`feed-pri-${idx}`}
                                className="text-xs text-muted-foreground"
                              >
                                Priority (0 to 3)
                              </Label>
                              <Input
                                id={`feed-pri-${idx}`}
                                type="number"
                                min={0}
                                max={3}
                                value={feed.priority}
                                onChange={(e) =>
                                  updateFeed(idx, {
                                    priority: Number(e.target.value),
                                  })
                                }
                              />
                            </div>
                            <div className="flex items-center gap-2 pt-1 sm:col-span-2">
                              <Checkbox
                                id={`feed-extract-${idx}`}
                                checked={Boolean(feed.extract_linked_pages)}
                                onCheckedChange={(checked) =>
                                  updateFeed(idx, {
                                    extract_linked_pages: Boolean(checked),
                                  })
                                }
                              />
                              <Label
                                htmlFor={`feed-extract-${idx}`}
                                className="cursor-pointer text-xs font-normal text-muted-foreground"
                              >
                                Fetch full linked article page for teaser-only feeds
                              </Label>
                            </div>
                          </div>
                        ) : null}
                      </div>
                    );
                  })}
                </div>
              ) : null}

              <div className="flex flex-wrap items-center gap-2">
                <Input
                  type="url"
                  aria-label="RSS or Atom feed URL"
                  value={feedUrlDraft}
                  onChange={(e) => setFeedUrlDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      addFeedUrl();
                    }
                  }}
                  placeholder="Paste an RSS or Atom feed URL…"
                  className="min-w-[200px] flex-1"
                />
                <Button variant="outline" onClick={addFeedUrl}>
                  Add
                </Button>
                <input
                  ref={opmlInputRef}
                  type="file"
                  accept=".opml,.xml,text/xml,application/xml"
                  onChange={handleOpmlFile}
                  className="hidden"
                />
                <Button
                  variant="outline"
                  onClick={() => opmlInputRef.current?.click()}
                >
                  <Upload className="size-3.5" aria-hidden="true" />
                  Import OPML
                </Button>
                {availableStarterFeeds.length > 0 ? (
                  <Button
                    variant="ghost"
                    onClick={() => setShowStarterFeeds((v) => !v)}
                  >
                    {showStarterFeeds ? "Hide examples" : "Examples"}
                  </Button>
                ) : null}
              </div>

              {showStarterFeeds && availableStarterFeeds.length > 0 ? (
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {availableStarterFeeds.map((starter) => (
                    <Button
                      key={starter.url}
                      variant="outline"
                      size="xs"
                      onClick={() =>
                        updateState((prev) => ({
                          ...prev,
                          feeds: [...prev.feeds, { ...starter }],
                        }))
                      }
                    >
                      <Plus className="size-3" aria-hidden="true" />
                      {starter.name}
                    </Button>
                  ))}
                </div>
              ) : null}
            </SettingsRow>
          ),
        },
        {
          id: "kagi",
          keywords: "kagi news briefs curated summaries",
          node: (
            <SettingsRow
              key="kagi"
              htmlFor="kagi-switch"
              title="Kagi News briefs"
              description="Optional curated multi-source daily summaries. Noncommercial."
              control={
                <Switch
                  id="kagi-switch"
                  checked={state.providers.kagi.enabled}
                  onCheckedChange={(checked) =>
                    updateState((prev) => ({
                      ...prev,
                      providers: {
                        ...prev.providers,
                        kagi: { ...prev.providers.kagi, enabled: checked },
                      },
                    }))
                  }
                />
              }
            >
              {state.providers.kagi.enabled ? (
                <div className="space-y-3 border-t border-border pt-3.5">
                  <div className="flex flex-wrap gap-1.5">
                    {state.providers.kagi.categories.map((cat, idx) => (
                      <RemovableBadge
                        key={cat}
                        label={kagiLabels.get(cat) || cat}
                        onRemove={
                          state.providers.kagi.categories.length > 1
                            ? () =>
                                updateState((prev) => ({
                                  ...prev,
                                  providers: {
                                    ...prev.providers,
                                    kagi: {
                                      ...prev.providers.kagi,
                                      categories:
                                        prev.providers.kagi.categories.filter(
                                          (_, i) => i !== idx
                                        ),
                                    },
                                  },
                                }))
                            : undefined
                        }
                      />
                    ))}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    {remainingKagiCats.length > 0 ? (
                      <Select
                        value={kagiSelectValue}
                        onValueChange={(cat) => {
                          setKagiSelectValue("");
                          updateState((prev) => ({
                            ...prev,
                            providers: {
                              ...prev.providers,
                              kagi: {
                                ...prev.providers.kagi,
                                categories: [
                                  ...prev.providers.kagi.categories,
                                  cat,
                                ],
                              },
                            },
                          }));
                        }}
                      >
                        <SelectTrigger className="w-44" aria-label="Add Kagi category">
                          <SelectValue placeholder="Add category…" />
                        </SelectTrigger>
                        <SelectContent>
                          {remainingKagiCats.map((c) => (
                            <SelectItem key={c.id} value={c.id}>
                              {c.label}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    ) : null}
                    <Input
                      aria-label="Custom Kagi category"
                      value={kagiCategoryDraft}
                      onChange={(e) => setKagiCategoryDraft(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") {
                          e.preventDefault();
                          const v = kagiCategoryDraft.trim().toLowerCase();
                          if (v && !state.providers.kagi.categories.includes(v)) {
                            setKagiCategoryDraft("");
                            updateState((prev) => ({
                              ...prev,
                              providers: {
                                ...prev.providers,
                                kagi: {
                                  ...prev.providers.kagi,
                                  categories: [
                                    ...prev.providers.kagi.categories,
                                    v,
                                  ],
                                },
                              },
                            }));
                          }
                        }
                      }}
                      placeholder="Custom (kosovo, japan)…"
                      className="min-w-[180px] flex-1 sm:max-w-56"
                    />
                  </div>
                </div>
              ) : null}
            </SettingsRow>
          ),
        },
        {
          id: "research",
          keywords: "research publications papers arxiv pubmed openalex eric plos github",
          node: (
            <SettingsRow
              key="research"
              htmlFor="research-switch"
              title="Research & publications"
              description="Optional academic papers and software releases matched to your interests."
              control={
                <Switch
                  id="research-switch"
                  checked={state.providers.research.enabled}
                  onCheckedChange={(checked) =>
                    updateState((prev) => ({
                      ...prev,
                      providers: {
                        ...prev.providers,
                        research: {
                          ...prev.providers.research,
                          enabled: checked,
                        },
                      },
                    }))
                  }
                />
              }
            >
              {state.providers.research.enabled ? (
                <div className="space-y-3 border-t border-border pt-3.5">
                  <div className="flex flex-wrap gap-1.5">
                    {state.providers.research.sources.map((src, idx) => (
                      <RemovableBadge
                        key={src}
                        label={resLabels.get(src) || src}
                        onRemove={
                          state.providers.research.sources.length > 1
                            ? () =>
                                updateState((prev) => ({
                                  ...prev,
                                  providers: {
                                    ...prev.providers,
                                    research: {
                                      ...prev.providers.research,
                                      sources:
                                        prev.providers.research.sources.filter(
                                          (_, i) => i !== idx
                                        ),
                                    },
                                  },
                                }))
                            : undefined
                        }
                      />
                    ))}
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    {remainingResearchSources.length > 0 ? (
                      <Select
                        value={researchSelectValue}
                        onValueChange={(src) => {
                          setResearchSelectValue("");
                          updateState((prev) => ({
                            ...prev,
                            providers: {
                              ...prev.providers,
                              research: {
                                ...prev.providers.research,
                                sources: [
                                  ...prev.providers.research.sources,
                                  src,
                                ],
                              },
                            },
                          }));
                        }}
                      >
                        <SelectTrigger className="w-44" aria-label="Add research archive">
                          <SelectValue placeholder="Add archive…" />
                        </SelectTrigger>
                        <SelectContent>
                          {remainingResearchSources.map((s) => (
                            <SelectItem key={s.id} value={s.id}>
                              {s.label}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    ) : (
                      <span className="text-xs text-muted-foreground">
                        All archives included.
                      </span>
                    )}
                    <div className="flex items-center gap-2">
                      <Label
                        htmlFor="research-window-input"
                        className="text-xs font-normal text-muted-foreground"
                      >
                        Lookback days
                      </Label>
                      <Input
                        id="research-window-input"
                        type="number"
                        min={1}
                        max={90}
                        value={state.providers.research.window_days}
                        onChange={(e) =>
                          updateState((prev) => ({
                            ...prev,
                            providers: {
                              ...prev.providers,
                              research: {
                                ...prev.providers.research,
                                window_days: Number(e.target.value),
                              },
                            },
                          }))
                        }
                        className="w-20"
                      />
                    </div>
                  </div>
                </div>
              ) : null}
            </SettingsRow>
          ),
        },
      ],
    },
    {
      id: "delivery",
      title: "Delivery",
      icon: Tablet,
      rows: [
        {
          id: "basic-cover",
          keywords: "basic cover poster aperture minimal title page inter",
          node: (
            <SettingsRow
              key="basic-cover"
              htmlFor="basic-cover-switch"
              title="Basic cover"
              description="Use a plain centered “agu” title page in Inter instead of the morning poster cover."
              control={
                <Switch
                  id="basic-cover-switch"
                  checked={isBasicCover}
                  onCheckedChange={(checked) =>
                    updateState((prev) => ({
                      ...prev,
                      edition: {
                        ...prev.edition,
                        cover_style: checked ? "none" : "aperture",
                      },
                    }))
                  }
                />
              }
            />
          ),
        },
        {
          id: "article-photos",
          keywords: "article photos images pictures epub",
          node: (
            <SettingsRow
              key="article-photos"
              htmlFor="article-photos-switch"
              title="Article photos"
              description="Embed selected images from stories inside your EPUB."
              control={
                <Switch
                  id="article-photos-switch"
                  checked={state.edition.fetch_images}
                  onCheckedChange={(checked) =>
                    updateState((prev) => ({
                      ...prev,
                      edition: { ...prev.edition, fetch_images: checked },
                    }))
                  }
                />
              }
            />
          ),
        },
        ...(state.edition.fetch_images
          ? [
              {
                id: "grayscale-photos",
                keywords: "grayscale photos monochrome eink black white",
                node: (
                  <SettingsRow
                    key="grayscale-photos"
                    htmlFor="grayscale-photos-switch"
                    title="Grayscale photos"
                    description="Convert embedded story images to monochrome for e-ink screens."
                    control={
                      <Switch
                        id="grayscale-photos-switch"
                        checked={state.edition.grayscale_images}
                        onCheckedChange={(checked) =>
                          updateState((prev) => ({
                            ...prev,
                            edition: {
                              ...prev.edition,
                              grayscale_images: checked,
                            },
                          }))
                        }
                      />
                    }
                  />
                ),
              },
            ]
          : []),
        {
          id: "kobo-sync",
          keywords: "auto publish kobo sync clara wireless prune shelf",
          node: (
            <SettingsRow
              key="kobo-sync"
              htmlFor="kobo-sync-switch"
              title="Auto-publish to Kobo Sync"
              description="Send each morning build to your Kobo shelf and prune older unpinned issues. Editions in Kobo Collections stay permanently."
              control={
                <Switch
                  id="kobo-sync-switch"
                  checked={state.kobo.enabled}
                  onCheckedChange={(checked) =>
                    updateState((prev) => ({
                      ...prev,
                      kobo: { ...prev.kobo, enabled: checked },
                    }))
                  }
                />
              }
            >
              {state.kobo.enabled ? (
                <div className="grid grid-cols-1 gap-3 border-t border-border pt-3.5 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <Label
                      htmlFor="kobo-dir-input"
                      className="text-xs text-muted-foreground"
                    >
                      Kobo store folder
                    </Label>
                    <Input
                      id="kobo-dir-input"
                      value={state.kobo.state_dir}
                      onChange={(e) =>
                        updateState((prev) => ({
                          ...prev,
                          kobo: { ...prev.kobo, state_dir: e.target.value },
                        }))
                      }
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label
                      htmlFor="kobo-keep-input"
                      className="text-xs text-muted-foreground"
                    >
                      Keep latest unpinned issues
                    </Label>
                    <Input
                      id="kobo-keep-input"
                      type="number"
                      min={1}
                      max={365}
                      value={state.kobo.keep_latest}
                      onChange={(e) =>
                        updateState((prev) => ({
                          ...prev,
                          kobo: {
                            ...prev.kobo,
                            keep_latest: Number(e.target.value),
                          },
                        }))
                      }
                    />
                  </div>
                </div>
              ) : null}
            </SettingsRow>
          ),
        },
      ],
    },
  ];

  const normalizedQuery = searchQuery.trim().toLowerCase();
  const visibleSections = sections
    .map((sec) => ({
      ...sec,
      rows: normalizedQuery
        ? sec.rows.filter((r) => r.keywords.includes(normalizedQuery))
        : sec.rows,
    }))
    .filter((sec) => sec.rows.length > 0);

  // Semantic status presentation (no decorative dot — crisp icon + clear message)
  let statusKind: "ok" | "error" | "idle" = "idle";
  let statusMessage = "Checking configuration…";
  if (serverStopped) {
    statusKind = "ok";
    statusMessage = "Server stopped";
  } else if (savedResult?.ok) {
    statusKind = "ok";
    statusMessage = "Saved";
  } else if (isValidating) {
    statusKind = "idle";
    statusMessage = "Validating…";
  } else if (isValid) {
    statusKind = "ok";
    statusMessage = "Ready to save";
  } else if (activeSourceCount === 0) {
    statusKind = "idle";
    statusMessage = "Add a source to save";
  } else {
    statusKind = "error";
    statusMessage = lastError || "Check settings";
  }

  const sidebarContent = (
    <>
      <div className="space-y-3 border-b border-border p-4">
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <span className="text-[15px] font-semibold tracking-tight text-foreground">
              agu
            </span>
            <Badge variant="secondary" className="max-w-[130px] truncate">
              {boot.fresh ? "Fresh" : boot.target_name}
            </Badge>
          </div>
          <Button
            variant="ghost"
            size="icon-sm"
            onClick={() => setDarkMode((prev) => !prev)}
            aria-label={darkMode ? "Switch to light theme" : "Switch to dark theme"}
            title={darkMode ? "Light theme" : "Dark theme"}
          >
            {darkMode ? (
              <Sun className="size-4" aria-hidden="true" />
            ) : (
              <Moon className="size-4" aria-hidden="true" />
            )}
          </Button>
        </div>

        <div className="relative">
          <Search
            className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground"
            aria-hidden="true"
          />
          <Input
            type="search"
            aria-label="Search settings"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search settings…"
            className="h-8 bg-background pl-8 text-sm"
          />
        </div>
      </div>

      <nav
        aria-label="Settings sections"
        className="flex-1 space-y-0.5 overflow-y-auto p-3"
      >
        {sections.map((sec) => {
          const Icon = sec.icon;
          const isCurrent = activeSection === sec.id && !showRawConfig;
          return (
            <button
              key={sec.id}
              type="button"
              onClick={() => jumpToSection(sec.id)}
              aria-current={isCurrent ? "location" : undefined}
              className={cn(
                "flex h-9 w-full cursor-pointer items-center justify-between gap-2 rounded-md px-2.5 text-sm whitespace-nowrap transition-[color,background-color] duration-150 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring",
                isCurrent
                  ? "bg-secondary font-medium text-foreground"
                  : "font-normal text-muted-foreground hover:bg-secondary/60 hover:text-foreground"
              )}
            >
              <span className="flex items-center gap-2.5">
                <Icon className="size-4 shrink-0" aria-hidden="true" />
                <span>{sec.title}</span>
              </span>
              {sec.badge !== null && sec.badge !== undefined ? (
                <span className="tabular-nums-val text-xs text-muted-foreground">
                  {sec.badge}
                </span>
              ) : null}
            </button>
          );
        })}

        <Separator className="my-2.5" />

        <button
          type="button"
          onClick={toggleConfigSection}
          aria-pressed={showRawConfig}
          className={cn(
            "flex h-9 w-full cursor-pointer items-center justify-between gap-2 rounded-md px-2.5 text-sm whitespace-nowrap transition-[color,background-color] duration-150 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring",
            showRawConfig
              ? "bg-secondary font-medium text-foreground"
              : "font-normal text-muted-foreground hover:bg-secondary/60 hover:text-foreground"
          )}
        >
          <span className="flex items-center gap-2.5">
            <FileCode2 className="size-4 shrink-0" aria-hidden="true" />
            <span>{showRawConfig ? "Hide config file" : "Config file"}</span>
          </span>
        </button>
      </nav>

      <div className="space-y-2.5 border-t border-border p-3.5">
        <div
          role="status"
          aria-live="polite"
          className={cn(
            "flex items-center gap-2 text-xs leading-4",
            statusKind === "error"
              ? "text-destructive"
              : statusKind === "ok"
                ? "text-foreground"
                : "text-muted-foreground"
          )}
        >
          {statusKind === "ok" ? (
            <Check
              className="size-3.5 shrink-0 text-success"
              aria-hidden="true"
            />
          ) : statusKind === "error" ? (
            <CircleAlert
              className="size-3.5 shrink-0 text-destructive"
              aria-hidden="true"
            />
          ) : (
            <Info
              className="size-3.5 shrink-0 text-muted-foreground"
              aria-hidden="true"
            />
          )}
          <span className="truncate">{statusMessage}</span>
        </div>

        <Button
          variant="default"
          className="w-full"
          disabled={!isValid || isSaving || serverStopped}
          onClick={handleSave}
        >
          {isSaving ? "Saving…" : "Save settings"}
        </Button>

        <div className="flex items-center justify-between gap-2">
          <Button
            variant="ghost"
            size="xs"
            disabled={!lastToml}
            onClick={handleDownload}
            className="text-muted-foreground hover:text-foreground"
          >
            <Download className="size-3" aria-hidden="true" />
            Download .toml
          </Button>
          <Button
            variant="ghost"
            size="xs"
            disabled={serverStopped}
            onClick={handleStopServer}
            className="text-muted-foreground hover:text-foreground"
          >
            <Power className="size-3" aria-hidden="true" />
            Stop server
          </Button>
        </div>
      </div>
    </>
  );

  return (
    <div className="min-h-dvh bg-background text-foreground lg:flex">
      {/* Mobile / tablet sticky top bar */}
      <header className="sticky top-0 z-30 flex items-center justify-between gap-3 border-b border-border bg-card px-4 py-2.5 lg:hidden">
        <div className="flex items-center gap-2">
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={mobileNavOpen ? "Close menu" : "Open menu"}
            aria-expanded={mobileNavOpen}
            onClick={() => setMobileNavOpen((v) => !v)}
          >
            {mobileNavOpen ? (
              <X className="size-4" aria-hidden="true" />
            ) : (
              <Menu className="size-4" aria-hidden="true" />
            )}
          </Button>
          <span className="text-[15px] font-semibold tracking-tight text-foreground">
            agu
          </span>
          <Badge variant="secondary">
            {boot.fresh ? "Fresh" : boot.target_name}
          </Badge>
        </div>
        <div className="flex items-center gap-1.5">
          <Button
            variant="ghost"
            size="icon-sm"
            onClick={() => setDarkMode((prev) => !prev)}
            aria-label={darkMode ? "Switch to light theme" : "Switch to dark theme"}
          >
            {darkMode ? (
              <Sun className="size-4" aria-hidden="true" />
            ) : (
              <Moon className="size-4" aria-hidden="true" />
            )}
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={!isValid || isSaving || serverStopped}
            onClick={handleSave}
          >
            {isSaving ? "Saving…" : "Save"}
          </Button>
        </div>
      </header>

      {/* Mobile collapsible navigation drawer */}
      {mobileNavOpen ? (
        <div className="border-b border-border bg-card lg:hidden">
          {sidebarContent}
        </div>
      ) : null}

      {/* Desktop sticky sidebar */}
      <aside
        aria-label="Settings sidebar"
        className="hidden h-dvh w-[252px] shrink-0 flex-col border-r border-border bg-card lg:sticky lg:top-0 lg:flex"
      >
        {sidebarContent}
      </aside>

      {/* Main settings canvas */}
      <main className="min-w-0 flex-1">
        <div className="mx-auto w-full max-w-[720px] space-y-8 px-4 py-7 sm:px-8 sm:py-10">
          <h1 className="text-xl font-semibold tracking-tight text-foreground">
            Settings
          </h1>

          {savedResult?.ok && savedResult.path ? (
            <section
              aria-label="Saved configuration"
              className="space-y-3 rounded-xl border border-border bg-card p-5"
            >
              <div className="flex items-center gap-2 text-sm font-medium text-foreground">
                <Check className="size-4 text-success" aria-hidden="true" />
                <span>Saved to {savedResult.path}</span>
              </div>
              <div className="divide-y divide-border border-t border-border">
                {[
                  `agu doctor --config ${savedResult.path}`,
                  `agu build --config ${savedResult.path}`,
                ].map((cmd) => (
                  <div
                    key={cmd}
                    className="flex items-center justify-between gap-3 py-2.5"
                  >
                    <code className="min-w-0 flex-1 truncate font-mono text-xs text-muted-foreground">
                      {cmd}
                    </code>
                    <Button
                      variant="outline"
                      size="xs"
                      onClick={() => copyText(cmd, "Copied command")}
                    >
                      <Copy className="size-3" aria-hidden="true" />
                      Copy
                    </Button>
                  </div>
                ))}
              </div>
            </section>
          ) : null}

          {visibleSections.length > 0 ? (
            visibleSections.map((sec) => (
              <section
                key={sec.id}
                id={`sec-${sec.id}`}
                data-section-id={sec.id}
                className="scroll-mt-8 space-y-3"
              >
                <h2 className="text-[15px] font-semibold tracking-tight text-foreground">
                  {sec.title}
                </h2>
                <div className="divide-y divide-border rounded-xl border border-border bg-card">
                  {sec.rows.map((row) => row.node)}
                </div>
              </section>
            ))
          ) : (
            <div className="space-y-3 rounded-xl border border-border bg-card px-5 py-8 text-center">
              <p className="text-sm font-medium text-foreground">
                No settings match “{searchQuery.trim()}”.
              </p>
              <p className="text-xs text-muted-foreground">
                Try another keyword such as language, topic, local, or Kobo.
              </p>
              <div className="pt-1">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setSearchQuery("")}
                >
                  Clear search
                </Button>
              </div>
            </div>
          )}

          {showRawConfig ? (
            <section
              id="sec-config"
              data-section-id="config"
              className="scroll-mt-8 space-y-3"
            >
              <div className="flex items-center justify-between gap-3">
                <h2 className="text-[15px] font-semibold tracking-tight text-foreground">
                  Config file
                </h2>
                <Button
                  variant="outline"
                  size="xs"
                  disabled={!lastToml}
                  onClick={() => copyText(lastToml, "Copied configuration")}
                >
                  <Copy className="size-3" aria-hidden="true" />
                  Copy TOML
                </Button>
              </div>
              <div className="overflow-hidden rounded-xl border border-border bg-card">
                <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-2.5">
                  <code className="truncate font-mono text-xs text-muted-foreground">
                    {boot.target_path}
                  </code>
                  {!isValid && lastError ? (
                    <span className="shrink-0 text-xs text-destructive">
                      {lastError}
                    </span>
                  ) : null}
                </div>
                <pre className="overflow-x-auto p-4 font-mono text-xs leading-relaxed text-foreground">
                  {lastToml || "# Generating configuration…"}
                </pre>
              </div>
            </section>
          ) : null}
        </div>
      </main>

      {/* Accessible toast host for errors and invisible actions */}
      {toasts.length > 0 ? (
        <div
          aria-live="polite"
          className="fixed right-4 bottom-4 z-50 flex flex-col gap-2"
        >
          {toasts.map((item) => (
            <div
              key={item.id}
              className="flex items-center gap-3 rounded-lg border border-border bg-primary px-3.5 py-2.5 text-sm text-primary-foreground shadow-[var(--shadow-popover)]"
            >
              <span>{item.message}</span>
              {item.onUndo && item.undoLabel ? (
                <button
                  type="button"
                  onClick={() => {
                    item.onUndo?.();
                    dismissToast(item.id);
                  }}
                  className="cursor-pointer text-xs font-medium underline underline-offset-4 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-foreground"
                >
                  {item.undoLabel}
                </button>
              ) : null}
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}
