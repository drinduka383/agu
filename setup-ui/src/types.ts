export interface EditionState {
  title: string;
  timezone: string;
  language: string;
  languages: string[];
  minimum_minutes: number;
  target_minutes: number;
  maximum_minutes: number;
  lookback_hours: number;
  output_dir: string;
  state_db: string;
  fetch_images: boolean;
  grayscale_images: boolean;
  strict_licensed_text: boolean;
  max_per_feed: number;
  max_per_section: number;
  font_scale: number;
  cover_style: "aperture" | "broadsheet" | "none" | string;
}

export interface LocalInfoState {
  appetite: number;
  policy: "none" | "utility_only" | "ordinary" | "exception_only" | string;
  useful_categories: string[];
}

export interface ProfileState {
  city: string;
  country_region: string;
  nearby_regions: string[];
  world_news_appetite: number;
  exclusions: string[];
  broad_interests: Record<string, number>;
  specific_interests: Record<string, number>;
  preferred_sources: string[];
  tools: string[];
  contextual_interests: Record<string, string[]>;
  local_information: LocalInfoState;
}

export interface FeedState {
  id: string;
  name: string;
  url: string;
  language: string;
  section: string;
  topics: string[];
  priority: number;
  extract_linked_pages: boolean;
  trusted_image_hosts: string[];
}

export interface ProvidersState {
  kagi: {
    enabled: boolean;
    categories: string[];
    language: string;
  };
  research: {
    enabled: boolean;
    sources: string[];
    window_days: number;
  };
}

export interface KoboState {
  enabled: boolean;
  state_dir: string;
  keep_latest: number;
}

export interface EmailDeliveryState {
  enabled: boolean;
  smtp_host: string;
  smtp_port: number;
  username: string;
  password_env: string;
  from: string;
  to: string;
}

export interface FolderDeliveryState {
  enabled: boolean;
  path: string;
  keep_latest: number;
}

export interface DeliveryState {
  email: EmailDeliveryState;
  folder: FolderDeliveryState;
}

export interface AguFormState {
  edition: EditionState;
  profile: ProfileState;
  providers: ProvidersState;
  kobo: KoboState;
  delivery: DeliveryState;
  feeds: FeedState[];
}

export interface SetupSchema {
  broad_keys: string[];
  topics: Array<{ key: string; label: string }>;
  languages: Array<{ code: string; label: string }>;
  local_categories: Array<{ key: string; label: string }>;
  research_sources: Array<{ id: string; label: string }>;
  kagi_categories: Array<{ id: string; label: string }>;
  starter_feeds: FeedState[];
}

export interface AguBootstrap {
  csrf: string;
  target_path: string;
  target_name: string;
  exists: boolean;
  fresh: boolean;
  state: AguFormState;
  schema: SetupSchema;
}

export interface SaveResult {
  ok: boolean;
  path?: string;
  backup?: string | null;
  toml?: string;
  error?: string;
}
