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

import { ChipSelectField } from "@/components/ChipSelectField";
import { HostingPanel } from "@/components/HostingPanel";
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

function LabeledField({
  id,
  label,
  children,
}: {
  id: string;
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id} className="text-xs text-muted-foreground">
        {label}
      </Label>
      {children}
    </div>
  );
}

function initFormState(boot: AguBootstrap): AguFormState {
  const cloned: AguFormState = JSON.parse(JSON.stringify(boot.state));
  cloned.delivery = {
    email: {
      enabled: Boolean(cloned.delivery?.email?.enabled),
      smtp_host: cloned.delivery?.email?.smtp_host || "",
      smtp_port: cloned.delivery?.email?.smtp_port || 587,
      username: cloned.delivery?.email?.username || "",
      password_env: cloned.delivery?.email?.password_env || "AGU_SMTP_PASSWORD",
      from: cloned.delivery?.email?.from || "",
      to: cloned.delivery?.email?.to || "",
    },
    folder: {
      enabled: Boolean(cloned.delivery?.folder?.enabled),
      path: cloned.delivery?.folder?.path || "",
      keep_latest: cloned.delivery?.folder?.keep_latest || 14,
    },
  };
  if (!boot.exists && cloned.edition.timezone === "UTC") {
    try {
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
      if (tz && tz.includes("/")) cloned.edition.timezone = tz;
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
    // Ignore restricted storage.
  }
  return Boolean(window.matchMedia?.("(prefers-color-scheme: dark)").matches);
}

export default function App({ boot }: { boot: AguBootstrap }) {
  const [state, setState] = React.useState<AguFormState>(() => initFormState(boot));
  const [darkMode, setDarkMode] = React.useState(getInitialDarkMode);
  const [activeSection, setActiveSection] = React.useState("general");
  const [searchQuery, setSearchQuery] = React.useState("");
  const [mobileNavOpen, setMobileNavOpen] = React.useState(false);

  const [isValid, setIsValid] = React.useState(false);
  const [isValidating, setIsValidating] = React.useState(true);
  const [isSaving, setIsSaving] = React.useState(false);
  const [serverStopped, setServerStopped] = React.useState(false);
  const [lastError, setLastError] = React.useState("");
  const [lastToml, setLastToml] = React.useState("");
  const [savedResult, setSavedResult] = React.useState<SaveResult | null>(null);

  const [showCustomPace, setShowCustomPace] = React.useState(false);
  const [showTopicSuggestions, setShowTopicSuggestions] = React.useState(false);
  const [showStarterFeeds, setShowStarterFeeds] = React.useState(false);
  const [showRawConfig, setShowRawConfig] = React.useState(false);
  const [editingFeeds, setEditingFeeds] = React.useState<Set<string>>(() => new Set());

  const [topicDraft, setTopicDraft] = React.useState("");
  const [exclusionDraft, setExclusionDraft] = React.useState("");
  const [feedUrlDraft, setFeedUrlDraft] = React.useState("");
  const [nearbyDraft, setNearbyDraft] = React.useState(() =>
    (boot.state.profile.nearby_regions || []).join(", ")
  );
  const [testEmailPassword, setTestEmailPassword] = React.useState("");
  const [testingEmail, setTestingEmail] = React.useState(false);
  const [testEmailNote, setTestEmailNote] = React.useState<{ ok: boolean; text: string } | null>(null);

  const [toasts, setToasts] = React.useState<ToastItem[]>([]);
  const toastIdRef = React.useRef(1);
  const opmlInputRef = React.useRef<HTMLInputElement | null>(null);

  const broadKeys = React.useMemo(() => new Set(boot.schema.broad_keys || []), [boot.schema.broad_keys]);
  const topicLabels = React.useMemo(() => new Map(boot.schema.topics.map((t) => [t.key, t.label])), [boot.schema.topics]);
  const langLabels = React.useMemo(() => new Map(boot.schema.languages.map((l) => [l.code, l.label])), [boot.schema.languages]);
  const localCatLabels = React.useMemo(() => new Map(boot.schema.local_categories.map((c) => [c.key, c.label])), [boot.schema.local_categories]);
  const resLabels = React.useMemo(() => new Map(boot.schema.research_sources.map((s) => [s.id, s.label])), [boot.schema.research_sources]);
  const kagiLabels = React.useMemo(() => new Map(boot.schema.kagi_categories.map((c) => [c.id, c.label])), [boot.schema.kagi_categories]);

  React.useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle("dark", darkMode);
    root.dataset.mode = darkMode ? "dark" : "light";
    try {
      window.localStorage.setItem("agu-setup-theme", darkMode ? "dark" : "light");
    } catch {
      // Ignore storage failures.
    }
  }, [darkMode]);

  const pushToast = React.useCallback((message: string, undo?: { label: string; action: () => void }) => {
    const id = toastIdRef.current++;
    setToasts((prev) => [...prev.slice(-2), { id, message, undoLabel: undo?.label, onUndo: undo?.action }]);
    window.setTimeout(() => setToasts((prev) => prev.filter((item) => item.id !== id)), undo ? 6000 : 2800);
  }, []);

  const postJson = React.useCallback(
    async <T = Record<string, unknown>,>(endpoint: string, payload: unknown): Promise<T & { ok?: boolean; error?: string }> => {
      try {
        const res = await fetch(endpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Agu-Csrf": boot.csrf },
          body: JSON.stringify(payload),
        });
        return (await res.json()) as T & { ok?: boolean; error?: string };
      } catch (err) {
        return { ok: false, error: String(err) } as T & { ok?: boolean; error?: string };
      }
    },
    [boot.csrf]
  );

  // Concise state patchers
  const mutate = React.useCallback((fn: (prev: AguFormState) => AguFormState) => {
    setSavedResult(null);
    setState(fn);
  }, []);
  const patchEdition = React.useCallback(
    (patch: Partial<AguFormState["edition"]>) =>
      mutate((p) => ({ ...p, edition: { ...p.edition, ...patch } })),
    [mutate]
  );
  const patchProfile = React.useCallback(
    (patch: Partial<AguFormState["profile"]>) =>
      mutate((p) => ({ ...p, profile: { ...p.profile, ...patch } })),
    [mutate]
  );
  const patchLocal = React.useCallback(
    (patch: Partial<AguFormState["profile"]["local_information"]>) =>
      mutate((p) => ({
        ...p,
        profile: { ...p.profile, local_information: { ...p.profile.local_information, ...patch } },
      })),
    [mutate]
  );
  const patchKagi = React.useCallback(
    (patch: Partial<AguFormState["providers"]["kagi"]>) =>
      mutate((p) => ({ ...p, providers: { ...p.providers, kagi: { ...p.providers.kagi, ...patch } } })),
    [mutate]
  );
  const patchResearch = React.useCallback(
    (patch: Partial<AguFormState["providers"]["research"]>) =>
      mutate((p) => ({ ...p, providers: { ...p.providers, research: { ...p.providers.research, ...patch } } })),
    [mutate]
  );
  const patchKobo = React.useCallback(
    (patch: Partial<AguFormState["kobo"]>) =>
      mutate((p) => ({ ...p, kobo: { ...p.kobo, ...patch } })),
    [mutate]
  );
  const patchEmail = React.useCallback(
    (patch: Partial<AguFormState["delivery"]["email"]>) =>
      mutate((p) => ({
        ...p,
        delivery: { ...p.delivery, email: { ...p.delivery.email, ...patch } },
      })),
    [mutate]
  );
  const patchFolder = React.useCallback(
    (patch: Partial<AguFormState["delivery"]["folder"]>) =>
      mutate((p) => ({
        ...p,
        delivery: { ...p.delivery, folder: { ...p.delivery.folder, ...patch } },
      })),
    [mutate]
  );

  React.useEffect(() => {
    if (serverStopped) return;
    let cancelled = false;
    setIsValidating(true);
    const timer = window.setTimeout(async () => {
      const res = await postJson<{ toml?: string }>("/api/validate", state);
      if (cancelled) return;
      setIsValidating(false);
      setIsValid(Boolean(res.ok));
      setLastError(res.ok ? "" : res.error || "Check settings before saving.");
      if (typeof res.toml === "string") setLastToml(res.toml);
    }, 140);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [postJson, serverStopped, state]);

  React.useEffect(() => {
    if (searchQuery.trim() || showRawConfig || !("IntersectionObserver" in window)) return;
    const nodes = Array.from(document.querySelectorAll<HTMLElement>("section[data-section-id]")).filter(
      (el) => el.dataset.sectionId !== "config"
    );
    if (!nodes.length) return;
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
        const next = (visible[0]?.target as HTMLElement | undefined)?.dataset.sectionId;
        if (next) setActiveSection(next);
      },
      { rootMargin: "-12% 0px -68% 0px", threshold: 0 }
    );
    nodes.forEach((sec) => observer.observe(sec));
    return () => observer.disconnect();
  }, [searchQuery, showRawConfig]);

  const prettyTopic = (key: string) =>
    topicLabels.get(key) || key.replace(/_/g, " ").replace(/\b\w/g, (ch) => ch.toUpperCase());

  const chosenTopics = [
    ...Object.entries(state.profile.broad_interests || {}).map(([key, w]) => ({ key, weight: Number(w), bucket: "broad" as const })),
    ...Object.entries(state.profile.specific_interests || {}).map(([key, w]) => ({ key, weight: Number(w), bucket: "specific" as const })),
  ];
  const activeSourceCount =
    state.feeds.filter((f) => (f.url || "").trim()).length +
    (state.providers.kagi.enabled ? 1 : 0) +
    (state.providers.research.enabled ? 1 : 0);

  const addTopic = (raw: string) => {
    const key = raw.trim().toLowerCase().replace(/\s+/g, "_");
    if (!key || key === "world") return;
    mutate((p) => {
      const broad = { ...p.profile.broad_interests };
      const specific = { ...p.profile.specific_interests };
      if (broadKeys.has(key)) {
        delete specific[key];
        broad[key] = broad[key] || 2;
      } else {
        delete broad[key];
        specific[key] = specific[key] || 2;
      }
      return { ...p, profile: { ...p.profile, broad_interests: broad, specific_interests: specific } };
    });
  };

  const setTopicWeight = (key: string, bucket: "broad" | "specific", weight: number) =>
    mutate((p) => ({
      ...p,
      profile: {
        ...p.profile,
        [bucket === "broad" ? "broad_interests" : "specific_interests"]: {
          ...p.profile[bucket === "broad" ? "broad_interests" : "specific_interests"],
          [key]: weight,
        },
      },
    }));

  const removeTopic = (key: string, bucket: "broad" | "specific") =>
    mutate((p) => {
      const field = bucket === "broad" ? "broad_interests" : "specific_interests";
      const next = { ...p.profile[field] };
      delete next[key];
      return { ...p, profile: { ...p.profile, [field]: next } };
    });

  const addExclusion = () => {
    const val = exclusionDraft.trim();
    if (!val) return;
    setExclusionDraft("");
    if (!state.profile.exclusions.includes(val)) {
      patchProfile({ exclusions: [...state.profile.exclusions, val] });
    }
  };

  const addFeedUrl = () => {
    const url = feedUrlDraft.trim();
    if (!url) return;
    setFeedUrlDraft("");
    const guessedName = url.replace(/^https?:\/\//i, "").split("/")[0].replace(/^www\./i, "");
    mutate((p) => ({
      ...p,
      feeds: [
        ...p.feeds,
        {
          id: "",
          name: guessedName || url,
          url,
          language: p.edition.language || "en",
          section: "",
          topics: [],
          priority: 1,
          extract_linked_pages: false,
          trusted_image_hosts: [],
        },
      ],
    }));
  };

  const updateFeed = (idx: number, patch: Partial<FeedState>) =>
    mutate((p) => ({ ...p, feeds: p.feeds.map((f, i) => (i === idx ? { ...f, ...patch } : f)) }));

  const removeFeed = (idx: number) => {
    const removed = state.feeds[idx];
    if (!removed) return;
    mutate((p) => ({ ...p, feeds: p.feeds.filter((_, i) => i !== idx) }));
    pushToast(`Removed ${removed.name || "feed"}`, {
      label: "Undo",
      action: () =>
        mutate((p) => {
          const next = [...p.feeds];
          next.splice(Math.min(idx, next.length), 0, removed);
          return { ...p, feeds: next };
        }),
    });
  };

  const handleOpmlFile = async (event: React.ChangeEvent<HTMLInputElement>) => {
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
    const existing = new Set(state.feeds.map((f) => (f.url || "").trim().toLowerCase()));
    const freshFeeds = res.feeds.filter((f) => {
      const key = (f.url || "").trim().toLowerCase();
      if (!key || existing.has(key)) return false;
      existing.add(key);
      return true;
    });
    if (freshFeeds.length > 0) mutate((p) => ({ ...p, feeds: [...p.feeds, ...freshFeeds] }));
    pushToast(`Imported ${freshFeeds.length} feed${freshFeeds.length === 1 ? "" : "s"}`);
  };

  const handleSave = async () => {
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
  };

  const handleDownload = () => {
    if (!lastToml) return;
    const url = URL.createObjectURL(new Blob([lastToml], { type: "application/toml;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = boot.target_name || "agu.toml";
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    pushToast(`Downloaded ${boot.target_name || "agu.toml"}`);
  };

  const handleStopServer = async () => {
    await postJson("/api/shutdown", {});
    setServerStopped(true);
    pushToast("Server stopped. You can close this tab.");
  };

  const handleTestEmail = async () => {
    if (testingEmail || serverStopped) return;
    setTestingEmail(true);
    setTestEmailNote(null);
    const res = await postJson<{ receipt?: { to?: string; filename?: string } }>("/api/deliver/test-email", {
      smtp_host: state.delivery.email.smtp_host,
      smtp_port: state.delivery.email.smtp_port,
      username: state.delivery.email.username,
      password_env: state.delivery.email.password_env,
      password: testEmailPassword,
      from: state.delivery.email.from,
      to: state.delivery.email.to,
    });
    setTestingEmail(false);
    setTestEmailPassword("");
    if (!res.ok) {
      setTestEmailNote({ ok: false, text: res.error || "Could not send test email." });
      return;
    }
    const target = res.receipt?.to || state.delivery.email.to;
    setTestEmailNote({ ok: true, text: `Test EPUB sent to ${target}.` });
    pushToast(`Sent test EPUB to ${target}`);
  };

  const copyText = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      pushToast(label);
    } catch {
      pushToast("Could not access clipboard");
    }
  };

  const jumpToSection = (sectionId: string) => {
    setShowRawConfig(false);
    setSearchQuery("");
    setActiveSection(sectionId);
    setMobileNavOpen(false);
    window.requestAnimationFrame(() =>
      document.getElementById(`sec-${sectionId}`)?.scrollIntoView({ behavior: "smooth", block: "start" })
    );
  };

  const toggleConfigSection = () => {
    setMobileNavOpen(false);
    setShowRawConfig((prev) => {
      const next = !prev;
      if (next) {
        window.requestAnimationFrame(() =>
          document.getElementById("sec-config")?.scrollIntoView({ behavior: "smooth", block: "start" })
        );
      }
      return next;
    });
  };

  const matchedPreset = READING_PRESETS.find(
    (p) =>
      state.edition.minimum_minutes === p.min &&
      state.edition.target_minutes === p.target &&
      state.edition.maximum_minutes === p.max
  );
  const chosenTopicKeys = new Set(chosenTopics.map((t) => t.key));
  const remainingTopics = boot.schema.topics.filter((t) => !chosenTopicKeys.has(t.key));
  const localPolicy = state.profile.local_information.policy || "none";
  const existingFeedUrls = new Set(state.feeds.map((f) => (f.url || "").trim().toLowerCase()));
  const availableStarterFeeds = boot.schema.starter_feeds.filter((f) => !existingFeedUrls.has(f.url.toLowerCase()));

  const sections: Array<{
    id: string;
    title: string;
    icon: React.ComponentType<{ className?: string; "aria-hidden"?: boolean | "true" | "false" }>;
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
                      patchEdition({
                        minimum_minutes: preset.min,
                        target_minutes: preset.target,
                        maximum_minutes: preset.max,
                      });
                    }}
                  >
                    <TabsList aria-label="Reading length preset">
                      {READING_PRESETS.map((p) => (
                        <TabsTrigger key={p.value} value={p.value}>
                          {p.label}
                        </TabsTrigger>
                      ))}
                    </TabsList>
                  </Tabs>
                  <Button variant="ghost" size="sm" onClick={() => setShowCustomPace((v) => !v)}>
                    {showCustomPace ? "Done" : "Custom"}
                  </Button>
                </>
              }
            >
              {showCustomPace ? (
                <div className="grid grid-cols-1 gap-3 border-t border-border pt-3.5 sm:grid-cols-3">
                  {(
                    [
                      ["min-minutes", "Minimum (min)", "minimum_minutes"],
                      ["target-minutes", "Target (min)", "target_minutes"],
                      ["max-minutes", "Maximum (min)", "maximum_minutes"],
                    ] as const
                  ).map(([id, label, field]) => (
                    <LabeledField key={id} id={id} label={label}>
                      <Input
                        id={id}
                        type="number"
                        min={1}
                        max={120}
                        value={state.edition[field]}
                        onChange={(e) => patchEdition({ [field]: Number(e.target.value) })}
                      />
                    </LabeledField>
                  ))}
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
              <ChipSelectField
                items={state.edition.languages}
                options={boot.schema.languages.map((l) => ({ value: l.code, label: l.label }))}
                labelOf={(code) => langLabels.get(code) || code}
                minItems={1}
                selectPlaceholder="Add language…"
                selectAriaLabel="Add language"
                onAdd={(code) => {
                  if (!state.edition.languages.includes(code)) {
                    patchEdition({ languages: [...state.edition.languages, code] });
                  }
                }}
                onRemove={(idx) => {
                  const next = state.edition.languages.filter((_, i) => i !== idx);
                  patchEdition({ languages: next, language: next[0] || "en" });
                }}
                customPlaceholder="Code (sv, pl, ar)…"
                customAriaLabel="Custom language code"
                customWidthClass="w-40"
                customShowButton
              />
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
                  onChange={(e) => patchEdition({ title: e.target.value })}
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
                  onChange={(e) => patchEdition({ timezone: e.target.value })}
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
      badge: chosenTopics.length || null,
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
                    <div key={item.key} className="flex flex-wrap items-center justify-between gap-3 py-2.5">
                      <span className="min-w-0 flex-1 text-sm font-medium text-foreground">
                        {prettyTopic(item.key)}
                      </span>
                      <div className="flex shrink-0 items-center gap-1.5">
                        <Tabs
                          value={String(item.weight)}
                          onValueChange={(val) => setTopicWeight(item.key, item.bucket, Number(val))}
                        >
                          <TabsList size="sm" aria-label={`${prettyTopic(item.key)} priority`}>
                            <TabsTrigger value="1" className="px-2 text-xs">Light</TabsTrigger>
                            <TabsTrigger value="2" className="px-2 text-xs">Regular</TabsTrigger>
                            <TabsTrigger value="3" className="px-2 text-xs">Core</TabsTrigger>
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
                  <Button variant="ghost" onClick={() => setShowTopicSuggestions((v) => !v)}>
                    {showTopicSuggestions ? "Hide suggestions" : "Suggestions"}
                  </Button>
                ) : null}
              </div>

              {showTopicSuggestions && remainingTopics.length > 0 ? (
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {remainingTopics.map((topic) => (
                    <Button key={topic.key} variant="outline" size="xs" onClick={() => addTopic(topic.key)}>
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
                  onValueChange={(val) => patchProfile({ world_news_appetite: Number(val) })}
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
                        patchProfile({ exclusions: state.profile.exclusions.filter((_, i) => i !== idx) })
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
                    const matched = LOCAL_POLICIES.find((p) => p.value === nextPolicy);
                    patchLocal({ policy: nextPolicy, appetite: matched ? matched.appetite : 0 });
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
                      <LabeledField id="city-input" label="City">
                        <Input
                          id="city-input"
                          value={state.profile.city}
                          onChange={(e) => patchProfile({ city: e.target.value })}
                          placeholder="Lisbon"
                        />
                      </LabeledField>
                      <LabeledField id="country-input" label="Country or region">
                        <Input
                          id="country-input"
                          value={state.profile.country_region === "World" ? "" : state.profile.country_region}
                          onChange={(e) => patchProfile({ country_region: e.target.value.trim() || "World" })}
                          placeholder="Portugal"
                        />
                      </LabeledField>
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
                          setNearbyDraft(e.target.value);
                          patchProfile({
                            nearby_regions: e.target.value.split(",").map((s) => s.trim()).filter(Boolean),
                          });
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
                    <ChipSelectField
                      items={state.profile.local_information.useful_categories || []}
                      options={boot.schema.local_categories.map((c) => ({ value: c.key, label: c.label }))}
                      labelOf={(k) => localCatLabels.get(k) || k}
                      selectPlaceholder="Add local category…"
                      selectAriaLabel="Add local category"
                      selectWidthClass="w-56"
                      onAdd={(k) =>
                        patchLocal({
                          useful_categories: [...(state.profile.local_information.useful_categories || []), k],
                        })
                      }
                      onRemove={(idx) =>
                        patchLocal({
                          useful_categories: (state.profile.local_information.useful_categories || []).filter(
                            (_, i) => i !== idx
                          ),
                        })
                      }
                    />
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
      badge: activeSourceCount || null,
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
                              {feed.section ? <Badge variant="outline">{feed.section}</Badge> : null}
                            </div>
                            <p className="truncate text-xs text-muted-foreground">{feed.url}</p>
                          </div>
                          <div className="flex shrink-0 items-center gap-1">
                            <Button
                              variant="ghost"
                              size="xs"
                              onClick={() =>
                                setEditingFeeds((prev) => {
                                  const next = new Set(prev);
                                  if (next.has(rowKey)) next.delete(rowKey);
                                  else next.add(rowKey);
                                  return next;
                                })
                              }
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
                            <LabeledField id={`feed-name-${idx}`} label="Name">
                              <Input
                                id={`feed-name-${idx}`}
                                value={feed.name}
                                onChange={(e) => updateFeed(idx, { name: e.target.value })}
                              />
                            </LabeledField>
                            <LabeledField id={`feed-section-${idx}`} label="Section">
                              <Input
                                id={`feed-section-${idx}`}
                                value={feed.section}
                                placeholder="World, Culture, Local"
                                onChange={(e) => updateFeed(idx, { section: e.target.value })}
                              />
                            </LabeledField>
                            <LabeledField id={`feed-lang-${idx}`} label="Language">
                              <Input
                                id={`feed-lang-${idx}`}
                                value={feed.language}
                                placeholder="en"
                                onChange={(e) => updateFeed(idx, { language: e.target.value })}
                              />
                            </LabeledField>
                            <LabeledField id={`feed-pri-${idx}`} label="Priority (0 to 3)">
                              <Input
                                id={`feed-pri-${idx}`}
                                type="number"
                                min={0}
                                max={3}
                                value={feed.priority}
                                onChange={(e) => updateFeed(idx, { priority: Number(e.target.value) })}
                              />
                            </LabeledField>
                            <div className="flex items-center gap-2 pt-1 sm:col-span-2">
                              <Checkbox
                                id={`feed-extract-${idx}`}
                                checked={Boolean(feed.extract_linked_pages)}
                                onCheckedChange={(checked) =>
                                  updateFeed(idx, { extract_linked_pages: Boolean(checked) })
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
                <Button variant="outline" onClick={addFeedUrl}>Add</Button>
                <input
                  ref={opmlInputRef}
                  type="file"
                  accept=".opml,.xml,text/xml,application/xml"
                  onChange={handleOpmlFile}
                  className="hidden"
                />
                <Button variant="outline" onClick={() => opmlInputRef.current?.click()}>
                  <Upload className="size-3.5" aria-hidden="true" />
                  Import OPML
                </Button>
                {availableStarterFeeds.length > 0 ? (
                  <Button variant="ghost" onClick={() => setShowStarterFeeds((v) => !v)}>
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
                      onClick={() => mutate((p) => ({ ...p, feeds: [...p.feeds, { ...starter }] }))}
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
                  onCheckedChange={(enabled) => patchKagi({ enabled })}
                />
              }
            >
              {state.providers.kagi.enabled ? (
                <div className="space-y-3 border-t border-border pt-3.5">
                  <ChipSelectField
                    items={state.providers.kagi.categories}
                    options={boot.schema.kagi_categories.map((c) => ({ value: c.id, label: c.label }))}
                    labelOf={(c) => kagiLabels.get(c) || c}
                    minItems={1}
                    selectPlaceholder="Add category…"
                    selectAriaLabel="Add Kagi category"
                    onAdd={(cat) => patchKagi({ categories: [...state.providers.kagi.categories, cat] })}
                    onRemove={(idx) =>
                      patchKagi({ categories: state.providers.kagi.categories.filter((_, i) => i !== idx) })
                    }
                    customPlaceholder="Custom (kosovo, japan)…"
                    customAriaLabel="Custom Kagi category"
                    customWidthClass="min-w-[180px] flex-1 sm:max-w-56"
                    normalizeCustom={(raw) => raw.trim().toLowerCase()}
                  />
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
                  onCheckedChange={(enabled) => patchResearch({ enabled })}
                />
              }
            >
              {state.providers.research.enabled ? (
                <div className="space-y-3 border-t border-border pt-3.5">
                  <ChipSelectField
                    items={state.providers.research.sources}
                    options={boot.schema.research_sources.map((s) => ({ value: s.id, label: s.label }))}
                    labelOf={(s) => resLabels.get(s) || s}
                    minItems={1}
                    selectPlaceholder="Add archive…"
                    selectAriaLabel="Add research archive"
                    emptyOptionsNote="All archives included."
                    onAdd={(src) => patchResearch({ sources: [...state.providers.research.sources, src] })}
                    onRemove={(idx) =>
                      patchResearch({ sources: state.providers.research.sources.filter((_, i) => i !== idx) })
                    }
                    trailing={
                      <div className="flex items-center gap-2">
                        <Label htmlFor="research-window-input" className="text-xs font-normal text-muted-foreground">
                          Lookback days
                        </Label>
                        <Input
                          id="research-window-input"
                          type="number"
                          min={1}
                          max={90}
                          value={state.providers.research.window_days}
                          onChange={(e) => patchResearch({ window_days: Number(e.target.value) })}
                          className="w-20"
                        />
                      </div>
                    }
                  />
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
                  checked={state.edition.cover_style === "none"}
                  onCheckedChange={(basic) => patchEdition({ cover_style: basic ? "none" : "aperture" })}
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
                  onCheckedChange={(fetch_images) => patchEdition({ fetch_images })}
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
                        onCheckedChange={(grayscale_images) => patchEdition({ grayscale_images })}
                      />
                    }
                  />
                ),
              },
            ]
          : []),
        {
          id: "kobo-sync",
          keywords: "wireless shelf opds kobo sync koreader pocketbook boox clara web epub prune",
          node: (
            <SettingsRow
              key="kobo-sync"
              htmlFor="kobo-sync-switch"
              title="Wireless shelf & sync"
              description="Publish each morning edition to your private OPDS 1.2 catalog, web shelf, and Kobo Sync store. Pinned editions stay permanently."
              control={
                <Switch
                  id="kobo-sync-switch"
                  checked={state.kobo.enabled}
                  onCheckedChange={(enabled) => patchKobo({ enabled })}
                />
              }
            >
              {state.kobo.enabled ? (
                <div className="space-y-4">
                  <div className="grid grid-cols-1 gap-3 border-t border-border pt-3.5 sm:grid-cols-2">
                    <LabeledField id="kobo-dir-input" label="Shelf store folder">
                      <Input
                        id="kobo-dir-input"
                        value={state.kobo.state_dir}
                        onChange={(e) => patchKobo({ state_dir: e.target.value })}
                      />
                    </LabeledField>
                    <LabeledField id="kobo-keep-input" label="Keep latest unpinned issues">
                      <Input
                        id="kobo-keep-input"
                        type="number"
                        min={1}
                        max={365}
                        value={state.kobo.keep_latest}
                        onChange={(e) => patchKobo({ keep_latest: Number(e.target.value) })}
                      />
                    </LabeledField>
                  </div>
                  <HostingPanel
                    stateDir={state.kobo.state_dir}
                    postJson={postJson}
                    onToast={(msg) => pushToast(msg)}
                  />
                </div>
              ) : null}
            </SettingsRow>
          ),
        },
        {
          id: "email-delivery",
          keywords: "email kindle pbsync pocketbook smtp send to kindle tls",
          node: (
            <SettingsRow
              key="email-delivery"
              htmlFor="email-delivery-switch"
              title="Email delivery"
              description="Email each morning EPUB to Kindle (@kindle.com) or PocketBook (@pbsync.com) over SMTP/TLS. Passwords are read from an environment variable and never written to agu.toml."
              control={
                <Switch
                  id="email-delivery-switch"
                  checked={state.delivery.email.enabled}
                  onCheckedChange={(enabled) => patchEmail({ enabled })}
                />
              }
            >
              {state.delivery.email.enabled ? (
                <div className="space-y-3.5 border-t border-border pt-3.5">
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <LabeledField id="email-to-input" label="Reader address">
                      <Input
                        id="email-to-input"
                        type="email"
                        value={state.delivery.email.to}
                        onChange={(e) => patchEmail({ to: e.target.value })}
                        placeholder="you@kindle.com or you@pbsync.com"
                      />
                    </LabeledField>
                    <LabeledField id="email-from-input" label="Approved sender address">
                      <Input
                        id="email-from-input"
                        type="email"
                        value={state.delivery.email.from}
                        onChange={(e) => patchEmail({ from: e.target.value })}
                        placeholder="you@example.com"
                      />
                    </LabeledField>
                    <LabeledField id="email-host-input" label="SMTP host">
                      <Input
                        id="email-host-input"
                        value={state.delivery.email.smtp_host}
                        onChange={(e) => patchEmail({ smtp_host: e.target.value })}
                        placeholder="smtp.fastmail.com"
                      />
                    </LabeledField>
                    <LabeledField id="email-port-input" label="SMTP port">
                      <Input
                        id="email-port-input"
                        type="number"
                        min={1}
                        max={65535}
                        value={state.delivery.email.smtp_port}
                        onChange={(e) => patchEmail({ smtp_port: Number(e.target.value) })}
                      />
                    </LabeledField>
                    <LabeledField id="email-user-input" label="SMTP username">
                      <Input
                        id="email-user-input"
                        value={state.delivery.email.username}
                        onChange={(e) => patchEmail({ username: e.target.value })}
                        placeholder="you@example.com"
                      />
                    </LabeledField>
                    <LabeledField id="email-env-input" label="Password env variable">
                      <Input
                        id="email-env-input"
                        value={state.delivery.email.password_env}
                        onChange={(e) => patchEmail({ password_env: e.target.value })}
                        placeholder="AGU_SMTP_PASSWORD"
                      />
                    </LabeledField>
                  </div>
                  <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
                    <Input
                      type="password"
                      aria-label="One-time SMTP password for test send (never saved)"
                      value={testEmailPassword}
                      onChange={(e) => setTestEmailPassword(e.target.value)}
                      placeholder="Optional one-time password for test (never saved)…"
                      className="min-w-[220px] flex-1"
                    />
                    <Button variant="outline" size="sm" disabled={testingEmail || serverStopped} onClick={handleTestEmail}>
                      {testingEmail ? "Sending…" : "Send test email"}
                    </Button>
                  </div>
                  {testEmailNote ? (
                    <p className={testEmailNote.ok ? "text-xs text-foreground" : "text-xs text-destructive"}>
                      {testEmailNote.text}
                    </p>
                  ) : null}
                </div>
              ) : null}
            </SettingsRow>
          ),
        },
        {
          id: "folder-delivery",
          keywords: "folder sync syncthing dropbox nextcloud booxdrop xteink sd card remarkable supernote usb",
          node: (
            <SettingsRow
              key="folder-delivery"
              htmlFor="folder-delivery-switch"
              title="Sync folder export"
              description="Write agu-YYYY-MM-DD.epub and agu-latest.epub into a local folder for Syncthing, Dropbox, Nextcloud, BooxDrop, reMarkable, Supernote, or Xteink microSD."
              control={
                <Switch
                  id="folder-delivery-switch"
                  checked={state.delivery.folder.enabled}
                  onCheckedChange={(enabled) => patchFolder({ enabled })}
                />
              }
            >
              {state.delivery.folder.enabled ? (
                <div className="grid grid-cols-1 gap-3 border-t border-border pt-3.5 sm:grid-cols-2">
                  <LabeledField id="folder-path-input" label="Export folder path">
                    <Input
                      id="folder-path-input"
                      value={state.delivery.folder.path}
                      onChange={(e) => patchFolder({ path: e.target.value })}
                      placeholder="~/Sync/agu"
                    />
                  </LabeledField>
                  <LabeledField id="folder-keep-input" label="Keep latest issues">
                    <Input
                      id="folder-keep-input"
                      type="number"
                      min={1}
                      max={365}
                      value={state.delivery.folder.keep_latest}
                      onChange={(e) => patchFolder({ keep_latest: Number(e.target.value) })}
                    />
                  </LabeledField>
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
      rows: normalizedQuery ? sec.rows.filter((r) => r.keywords.includes(normalizedQuery)) : sec.rows,
    }))
    .filter((sec) => sec.rows.length > 0);

  const [statusKind, statusMessage]: ["ok" | "error" | "idle", string] = serverStopped
    ? ["ok", "Server stopped"]
    : savedResult?.ok
      ? ["ok", "Saved"]
      : isValidating
        ? ["idle", "Validating…"]
        : isValid
          ? ["ok", "Ready to save"]
          : activeSourceCount === 0
            ? ["idle", "Add a source to save"]
            : ["error", lastError || "Check settings"];

  const sidebarContent = (
    <>
      <div className="space-y-3 border-b border-border p-4">
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <span className="text-[15px] font-semibold tracking-tight text-foreground">agu</span>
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
            {darkMode ? <Sun className="size-4" aria-hidden="true" /> : <Moon className="size-4" aria-hidden="true" />}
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

      <nav aria-label="Settings sections" className="flex-1 space-y-0.5 overflow-y-auto p-3">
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
              {sec.badge ? <span className="tabular-nums-val text-xs text-muted-foreground">{sec.badge}</span> : null}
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
            <Check className="size-3.5 shrink-0 text-success" aria-hidden="true" />
          ) : statusKind === "error" ? (
            <CircleAlert className="size-3.5 shrink-0 text-destructive" aria-hidden="true" />
          ) : (
            <Info className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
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
      <header className="sticky top-0 z-30 flex items-center justify-between gap-3 border-b border-border bg-card px-4 py-2.5 lg:hidden">
        <div className="flex items-center gap-2">
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={mobileNavOpen ? "Close menu" : "Open menu"}
            aria-expanded={mobileNavOpen}
            onClick={() => setMobileNavOpen((v) => !v)}
          >
            {mobileNavOpen ? <X className="size-4" aria-hidden="true" /> : <Menu className="size-4" aria-hidden="true" />}
          </Button>
          <span className="text-[15px] font-semibold tracking-tight text-foreground">agu</span>
          <Badge variant="secondary">{boot.fresh ? "Fresh" : boot.target_name}</Badge>
        </div>
        <div className="flex items-center gap-1.5">
          <Button
            variant="ghost"
            size="icon-sm"
            onClick={() => setDarkMode((prev) => !prev)}
            aria-label={darkMode ? "Switch to light theme" : "Switch to dark theme"}
          >
            {darkMode ? <Sun className="size-4" aria-hidden="true" /> : <Moon className="size-4" aria-hidden="true" />}
          </Button>
          <Button variant="outline" size="sm" disabled={!isValid || isSaving || serverStopped} onClick={handleSave}>
            {isSaving ? "Saving…" : "Save"}
          </Button>
        </div>
      </header>

      {mobileNavOpen ? <div className="border-b border-border bg-card lg:hidden">{sidebarContent}</div> : null}

      <aside
        aria-label="Settings sidebar"
        className="hidden h-dvh w-[252px] shrink-0 flex-col border-r border-border bg-card lg:sticky lg:top-0 lg:flex"
      >
        {sidebarContent}
      </aside>

      <main className="min-w-0 flex-1">
        <div className="mx-auto w-full max-w-[720px] space-y-8 px-4 py-7 sm:px-8 sm:py-10">
          <h1 className="text-xl font-semibold tracking-tight text-foreground">Settings</h1>

          {savedResult?.ok && savedResult.path ? (
            <section aria-label="Saved configuration" className="space-y-3 rounded-xl border border-border bg-card p-5">
              <div className="flex items-center gap-2 text-sm font-medium text-foreground">
                <Check className="size-4 text-success" aria-hidden="true" />
                <span>Saved to {savedResult.path}</span>
              </div>
              <div className="divide-y divide-border border-t border-border">
                {[`agu doctor --config ${savedResult.path}`, `agu build --config ${savedResult.path}`].map((cmd) => (
                  <div key={cmd} className="flex items-center justify-between gap-3 py-2.5">
                    <code className="min-w-0 flex-1 truncate font-mono text-xs text-muted-foreground">{cmd}</code>
                    <Button variant="outline" size="xs" onClick={() => copyText(cmd, "Copied command")}>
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
              <section key={sec.id} id={`sec-${sec.id}`} data-section-id={sec.id} className="scroll-mt-8 space-y-3">
                <h2 className="text-[15px] font-semibold tracking-tight text-foreground">{sec.title}</h2>
                <div className="divide-y divide-border rounded-xl border border-border bg-card">
                  {sec.rows.map((row) => row.node)}
                </div>
              </section>
            ))
          ) : (
            <div className="space-y-3 rounded-xl border border-border bg-card px-5 py-8 text-center">
              <p className="text-sm font-medium text-foreground">No settings match “{searchQuery.trim()}”.</p>
              <p className="text-xs text-muted-foreground">Try another keyword such as language, topic, local, OPDS, or email.</p>
              <div className="pt-1">
                <Button variant="outline" size="sm" onClick={() => setSearchQuery("")}>
                  Clear search
                </Button>
              </div>
            </div>
          )}

          {showRawConfig ? (
            <section id="sec-config" data-section-id="config" className="scroll-mt-8 space-y-3">
              <div className="flex items-center justify-between gap-3">
                <h2 className="text-[15px] font-semibold tracking-tight text-foreground">Config file</h2>
                <Button variant="outline" size="xs" disabled={!lastToml} onClick={() => copyText(lastToml, "Copied configuration")}>
                  <Copy className="size-3" aria-hidden="true" />
                  Copy TOML
                </Button>
              </div>
              <div className="overflow-hidden rounded-xl border border-border bg-card">
                <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-2.5">
                  <code className="truncate font-mono text-xs text-muted-foreground">{boot.target_path}</code>
                  {!isValid && lastError ? <span className="shrink-0 text-xs text-destructive">{lastError}</span> : null}
                </div>
                <pre className="overflow-x-auto p-4 font-mono text-xs leading-relaxed text-foreground">
                  {lastToml || "# Generating configuration…"}
                </pre>
              </div>
            </section>
          ) : null}
        </div>
      </main>

      {toasts.length > 0 ? (
        <div aria-live="polite" className="fixed right-4 bottom-4 z-50 flex flex-col gap-2">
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
                    setToasts((prev) => prev.filter((t) => t.id !== item.id));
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
