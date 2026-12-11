package config

import (
	"errors"
	"fmt"
	"math"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"strings"

	"github.com/drinduka383/agu/internal/netguard"
	"github.com/drinduka383/agu/internal/text"
)

var BroadInterestKeys = []string{
	"architecture", "business_economy", "culture_arts", "education",
	"environment_climate", "health_medicine", "philosophy", "science",
	"technology", "world_affairs",
}

type KV struct {
	Key   string `json:"key,omitempty"`
	Code  string `json:"code,omitempty"`
	ID    string `json:"id,omitempty"`
	Label string `json:"label"`
}

var TopicSuggestions = []KV{
	{Key: "world_affairs", Label: "World Affairs"},
	{Key: "science", Label: "Science"},
	{Key: "culture_arts", Label: "Culture & Arts"},
	{Key: "business_economy", Label: "Economics & Business"},
	{Key: "health_medicine", Label: "Health & Medicine"},
	{Key: "environment_climate", Label: "Climate & Environment"},
	{Key: "education", Label: "Education"},
	{Key: "philosophy", Label: "Philosophy"},
	{Key: "psychology", Label: "Psychology"},
	{Key: "architecture", Label: "Architecture"},
	{Key: "design", Label: "Design"},
	{Key: "craftsmanship", Label: "Craftsmanship"},
	{Key: "technology", Label: "Technology"},
	{Key: "artificial_intelligence", Label: "AI & Models"},
	{Key: "open_source", Label: "Open Source"},
	{Key: "unusual_science", Label: "Unusual Science"},
	{Key: "neuroscience", Label: "Neuroscience"},
	{Key: "pedagogy", Label: "Teaching & Pedagogy"},
	{Key: "robotics", Label: "Robotics"},
}

var LanguageChoices = []KV{
	{Code: "en", Label: "English"}, {Code: "sq", Label: "Shqip"},
	{Code: "de", Label: "Deutsch"}, {Code: "fr", Label: "Français"},
	{Code: "es", Label: "Español"}, {Code: "it", Label: "Italiano"},
	{Code: "pt", Label: "Português"}, {Code: "nl", Label: "Nederlands"},
	{Code: "ja", Label: "日本語"}, {Code: "zh", Label: "中文"},
	{Code: "ko", Label: "한국어"},
}

var LocalCategoryLabels = map[string]string{
	"education": "Schools & education", "university": "Universities",
	"science_research": "Science & labs", "technology_engineering": "Tech & engineering",
	"startups": "Startups & builders", "maker_spaces": "Workshops & makerspaces",
	"student_opportunities": "Student opportunities", "scholarships_grants": "Scholarships & grants",
	"conferences_workshops": "Talks & conferences", "public_events": "Public events & festivals",
	"design_art_culture": "Art, museums & culture", "civic_infrastructure": "Transit, roads & power",
	"public_services": "Weather & public services", "local_economy": "Local economy & jobs",
}

var ResearchSourceOptions = []KV{
	{ID: "openalex", Label: "OpenAlex"}, {ID: "pubmed", Label: "PubMed"},
	{ID: "eric", Label: "ERIC"}, {ID: "plos", Label: "PLOS"},
	{ID: "arxiv", Label: "arXiv"}, {ID: "github", Label: "GitHub"},
}

var KagiCategoryOptions = []KV{
	{ID: "world", Label: "World"}, {ID: "business", Label: "Business"},
	{ID: "science", Label: "Science"}, {ID: "tech", Label: "Tech"},
	{ID: "ai", Label: "AI"}, {ID: "linux", Label: "Linux"},
}

var StarterFeeds = []FeedConfig{
	{ID: "bbc-world", Name: "BBC World", URL: "https://feeds.bbci.co.uk/news/world/rss.xml", Language: "en", Section: "World", Topics: []string{"world_affairs"}, Priority: 2, TrustedImageHosts: []string{}},
	{ID: "quanta", Name: "Quanta Magazine", URL: "https://www.quantamagazine.org/feed/", Language: "en", Section: "Science", Topics: []string{"science", "unusual_science"}, Priority: 2, TrustedImageHosts: []string{}},
	{ID: "guardian-culture", Name: "The Guardian Culture", URL: "https://www.theguardian.com/culture/rss", Language: "en", Section: "Culture & Arts", Topics: []string{"culture_arts"}, Priority: 1, TrustedImageHosts: []string{}},
	{ID: "aeon", Name: "Aeon Essays", URL: "https://aeon.co/feed.rss", Language: "en", Section: "Ideas & Culture", Topics: []string{"philosophy", "culture_arts"}, Priority: 1, TrustedImageHosts: []string{}},
	{ID: "lwn", Name: "LWN.net", URL: "https://lwn.net/headlines/rss", Language: "en", Section: "Software & Linux", Topics: []string{"open_source"}, Priority: 1, TrustedImageHosts: []string{}},
}

// FormState mirrors the JSON structure expected by setup-ui/src/types.ts.
type FormState struct {
	Edition   EditionForm   `json:"edition"`
	Profile   ProfileForm   `json:"profile"`
	Providers ProvidersForm `json:"providers"`
	Kobo      KoboForm      `json:"kobo"`
	Delivery  DeliveryForm  `json:"delivery"`
	Feeds     []FeedConfig  `json:"feeds"`
}

type EditionForm struct {
	Title              string   `json:"title"`
	Timezone           string   `json:"timezone"`
	Language           string   `json:"language"`
	Languages          []string `json:"languages"`
	MinimumMinutes     int      `json:"minimum_minutes"`
	TargetMinutes      int      `json:"target_minutes"`
	MaximumMinutes     int      `json:"maximum_minutes"`
	LookbackHours      int      `json:"lookback_hours"`
	OutputDir          string   `json:"output_dir"`
	StateDB            string   `json:"state_db"`
	FetchImages        bool     `json:"fetch_images"`
	GrayscaleImages    bool     `json:"grayscale_images"`
	StrictLicensedText bool     `json:"strict_licensed_text"`
	MaxPerFeed         int      `json:"max_per_feed"`
	MaxPerSection      int      `json:"max_per_section"`
	FontScale          float64  `json:"font_scale"`
	CoverStyle         string   `json:"cover_style"`
}

type LocalInfoForm struct {
	Appetite         int      `json:"appetite"`
	Policy           string   `json:"policy"`
	UsefulCategories []string `json:"useful_categories"`
}

type ProfileForm struct {
	City                string              `json:"city"`
	CountryRegion       string              `json:"country_region"`
	NearbyRegions       []string            `json:"nearby_regions"`
	WorldNewsAppetite   int                 `json:"world_news_appetite"`
	Exclusions          []string            `json:"exclusions"`
	BroadInterests      map[string]int      `json:"broad_interests"`
	SpecificInterests   map[string]int      `json:"specific_interests"`
	PreferredSources    []string            `json:"preferred_sources"`
	Tools               []string            `json:"tools"`
	ContextualInterests map[string][]string `json:"contextual_interests"`
	LocalInformation    LocalInfoForm       `json:"local_information"`
}

type KagiForm struct {
	Enabled    bool     `json:"enabled"`
	Categories []string `json:"categories"`
	Language   string   `json:"language"`
}

type ResearchForm struct {
	Enabled    bool     `json:"enabled"`
	Sources    []string `json:"sources"`
	WindowDays int      `json:"window_days"`
}

type ProvidersForm struct {
	Kagi     KagiForm     `json:"kagi"`
	Research ResearchForm `json:"research"`
}

type KoboForm struct {
	Enabled    bool   `json:"enabled"`
	StateDir   string `json:"state_dir"`
	KeepLatest int    `json:"keep_latest"`
}

type EmailDeliveryForm struct {
	Enabled     bool   `json:"enabled"`
	SMTPHost    string `json:"smtp_host"`
	SMTPPort    int    `json:"smtp_port"`
	Username    string `json:"username"`
	PasswordEnv string `json:"password_env"`
	From        string `json:"from"`
	To          string `json:"to"`
}

type FolderDeliveryForm struct {
	Enabled    bool   `json:"enabled"`
	Path       string `json:"path"`
	KeepLatest int    `json:"keep_latest"`
}

type DeliveryForm struct {
	Email  EmailDeliveryForm  `json:"email"`
	Folder FolderDeliveryForm `json:"folder"`
}

func BlankFormState() FormState {
	sources := make([]string, len(ResearchSourceOptions))
	for i, s := range ResearchSourceOptions {
		sources[i] = s.ID
	}
	return FormState{
		Edition: EditionForm{
			Title: "agu", Timezone: "UTC", Language: "en", Languages: []string{"en"},
			MinimumMinutes: 8, TargetMinutes: 11, MaximumMinutes: 14, LookbackHours: 36,
			OutputDir: "output", StateDB: "var/agu.sqlite3", FetchImages: true,
			MaxPerFeed: 3, MaxPerSection: 6, FontScale: 1.0, CoverStyle: "aperture",
		},
		Profile: ProfileForm{
			CountryRegion: "World", NearbyRegions: []string{}, WorldNewsAppetite: 1,
			Exclusions: []string{}, BroadInterests: map[string]int{}, SpecificInterests: map[string]int{},
			PreferredSources: []string{}, Tools: []string{}, ContextualInterests: map[string][]string{},
			LocalInformation: LocalInfoForm{Appetite: 0, Policy: "none", UsefulCategories: []string{}},
		},
		Providers: ProvidersForm{
			Kagi:     KagiForm{Enabled: false, Categories: []string{"world", "science", "business"}, Language: "en"},
			Research: ResearchForm{Enabled: false, Sources: sources, WindowDays: 14},
		},
		Kobo: KoboForm{Enabled: false, StateDir: "var/shelf", KeepLatest: 14},
		Delivery: DeliveryForm{
			Email:  EmailDeliveryForm{Enabled: false, SMTPPort: 587, PasswordEnv: "AGU_SMTP_PASSWORD"},
			Folder: FolderDeliveryForm{Enabled: false, Path: "", KeepLatest: 14},
		},
		Feeds: []FeedConfig{},
	}
}

func DefaultFormState() FormState {
	s := BlankFormState()
	s.Profile.BroadInterests = map[string]int{"world_affairs": 2, "science": 2, "culture_arts": 2}
	s.Feeds = append([]FeedConfig(nil), StarterFeeds[:2]...)
	return s
}

func SchemaPayload() map[string]any {
	localCats := make([]KV, len(LocalUsefulCategories))
	for i, k := range LocalUsefulCategories {
		lbl := LocalCategoryLabels[k]
		if lbl == "" {
			lbl = strings.ReplaceAll(k, "_", " ")
		}
		localCats[i] = KV{Key: k, Label: lbl}
	}
	return map[string]any{
		"broad_keys":       BroadInterestKeys,
		"topics":           TopicSuggestions,
		"languages":        LanguageChoices,
		"local_categories": localCats,
		"research_sources": ResearchSourceOptions,
		"kagi_categories":  KagiCategoryOptions,
		"starter_feeds":    StarterFeeds,
	}
}

func nonNilSlice(s []string) []string {
	if s == nil {
		return []string{}
	}
	return append([]string(nil), s...)
}

func nonNilIntMap(m map[string]int) map[string]int {
	out := make(map[string]int, len(m))
	for k, v := range m {
		out[k] = v
	}
	return out
}

// LoadFormState hydrates FormState from an existing agu.toml or returns blank/starter state.
func LoadFormState(configPath string, fresh bool) (FormState, bool, error) {
	if fresh {
		return BlankFormState(), false, nil
	}
	if configPath == "" {
		return DefaultFormState(), false, nil
	}
	if st, err := os.Stat(configPath); err != nil || st.IsDir() {
		return DefaultFormState(), false, nil
	}
	cfg, err := LoadAguConfig(configPath)
	if err != nil {
		return FormState{}, false, err
	}
	coverStyle := cfg.Edition.CoverStyle
	if coverStyle == "" {
		coverStyle = "none"
	}
	koboDir := cfg.RawKoboDir
	if koboDir == "" {
		koboDir = "var/shelf"
	}
	koboKeep := cfg.KoboKeepLatest
	if koboKeep == 0 {
		koboKeep = 14
	}
	ctxCopy := make(map[string][]string, len(cfg.Profile.ContextualInterests))
	for k, v := range cfg.Profile.ContextualInterests {
		ctxCopy[k] = nonNilSlice(v)
	}
	feeds := make([]FeedConfig, len(cfg.Feeds))
	for i, f := range cfg.Feeds {
		f.Topics = nonNilSlice(f.Topics)
		f.TrustedImageHosts = nonNilSlice(f.TrustedImageHosts)
		feeds[i] = f
	}
	return FormState{
		Edition: EditionForm{
			Title: cfg.Edition.Title, Timezone: cfg.Edition.Timezone,
			Language: cfg.Edition.Language, Languages: nonNilSlice(cfg.Edition.Languages),
			MinimumMinutes: cfg.Edition.MinimumMinutes, TargetMinutes: cfg.Edition.TargetMinutes,
			MaximumMinutes: cfg.Edition.MaximumMinutes, LookbackHours: cfg.Edition.LookbackHours,
			OutputDir: cfg.RawOutputDir, StateDB: cfg.RawStateDB,
			FetchImages: cfg.Edition.FetchImages, GrayscaleImages: cfg.Edition.GrayscaleImages,
			StrictLicensedText: cfg.Edition.StrictLicensedText,
			MaxPerFeed: cfg.Edition.MaxPerFeed, MaxPerSection: cfg.Edition.MaxPerSection,
			FontScale: cfg.Edition.FontScale, CoverStyle: coverStyle,
		},
		Profile: ProfileForm{
			City: cfg.Profile.City, CountryRegion: cfg.Profile.CountryRegion,
			NearbyRegions: nonNilSlice(cfg.Profile.NearbyRegions),
			WorldNewsAppetite: cfg.Profile.WorldNewsAppetite,
			Exclusions: nonNilSlice(cfg.Profile.Exclusions),
			BroadInterests: nonNilIntMap(cfg.Profile.BroadInterests),
			SpecificInterests: nonNilIntMap(cfg.Profile.SpecificInterests),
			PreferredSources: nonNilSlice(cfg.Profile.PreferredSources),
			Tools: nonNilSlice(cfg.Profile.Tools),
			ContextualInterests: ctxCopy,
			LocalInformation: LocalInfoForm{
				Appetite: cfg.Profile.LocalInformation.Appetite,
				Policy: cfg.Profile.LocalInformation.Policy,
				UsefulCategories: nonNilSlice(cfg.Profile.LocalInformation.UsefulCategories),
			},
		},
		Providers: ProvidersForm{
			Kagi:     KagiForm{Enabled: cfg.Kagi.Enabled, Categories: nonNilSlice(cfg.Kagi.Categories), Language: cfg.Kagi.Language},
			Research: ResearchForm{Enabled: cfg.Research.Enabled, Sources: nonNilSlice(cfg.Research.Sources), WindowDays: cfg.Research.WindowDays},
		},
		Kobo: KoboForm{Enabled: cfg.KoboStateDir != "", StateDir: koboDir, KeepLatest: koboKeep},
		Delivery: DeliveryForm{
			Email: EmailDeliveryForm{
				Enabled:     cfg.Email.Enabled,
				SMTPHost:    cfg.Email.SMTPHost,
				SMTPPort:    cfg.Email.SMTPPort,
				Username:    cfg.Email.Username,
				PasswordEnv: cfg.Email.PasswordEnv,
				From:        cfg.Email.From,
				To:          cfg.Email.To,
			},
			Folder: FolderDeliveryForm{
				Enabled:    cfg.Folder.Enabled,
				Path:       cfg.Folder.RawPath,
				KeepLatest: cfg.Folder.KeepLatest,
			},
		},
		Feeds: feeds,
	}, true, nil
}

func cleanWeightsForm(raw map[string]int, label string) (map[string]int, error) {
	out := make(map[string]int)
	seen := make(map[string]struct{})
	keys := make([]string, 0, len(raw))
	for k := range raw {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, k := range keys {
		clean := strings.TrimSpace(k)
		if clean == "" {
			continue
		}
		w := raw[k]
		if w < 0 || w > 3 {
			return nil, fmt.Errorf("%s.%s must be between 0 and 3", label, clean)
		}
		folded := strings.ToLower(clean)
		if w == 0 || folded == "world" {
			continue
		}
		if _, dup := seen[folded]; dup {
			continue
		}
		seen[folded] = struct{}{}
		out[clean] = w
	}
	return out, nil
}

// RenderAguTOML renders FormState into deterministic agu.toml text.
func RenderAguTOML(state FormState) (string, error) {
	ed := state.Edition
	title := strings.TrimSpace(ed.Title)
	if title == "" {
		title = "agu"
	}
	tz := strings.TrimSpace(ed.Timezone)
	if tz == "" {
		tz = "UTC"
	}
	rawLangs := dedupeLabels(ed.Languages)
	if len(rawLangs) == 0 {
		rawLangs = []string{"en"}
	}
	languages := make([]string, 0, len(rawLangs))
	langSet := make(map[string]struct{})
	for _, r := range rawLangs {
		tag, ok := text.NormalizeLanguageTag(r)
		if !ok {
			return "", fmt.Errorf("invalid language code: %q", r)
		}
		if _, dup := langSet[tag]; !dup {
			langSet[tag] = struct{}{}
			languages = append(languages, tag)
		}
	}
	primaryRaw := strings.TrimSpace(ed.Language)
	if primaryRaw == "" {
		primaryRaw = languages[0]
	}
	primaryLang, ok := text.NormalizeLanguageTag(primaryRaw)
	if !ok {
		return "", fmt.Errorf("invalid primary language code: %q", primaryRaw)
	}
	if _, exists := langSet[primaryLang]; !exists {
		languages = append([]string{primaryLang}, languages...)
	}

	minM, targetM, maxM := ed.MinimumMinutes, ed.TargetMinutes, ed.MaximumMinutes
	if minM == 0 {
		minM = 8
	}
	if targetM == 0 {
		targetM = 11
	}
	if maxM == 0 {
		maxM = 14
	}
	if minM < 1 || maxM > 120 || !(minM <= targetM && targetM <= maxM) {
		return "", errors.New("reading minutes must satisfy 1 <= minimum <= target <= maximum <= 120")
	}
	lookback := ed.LookbackHours
	if lookback == 0 {
		lookback = 36
	}
	if lookback < 1 || lookback > 720 {
		return "", errors.New("lookback_hours must be between 1 and 720")
	}
	outDir := strings.TrimSpace(ed.OutputDir)
	if outDir == "" {
		outDir = "output"
	}
	stateDB := strings.TrimSpace(ed.StateDB)
	if stateDB == "" {
		stateDB = "var/agu.sqlite3"
	}
	maxPerFeed := ed.MaxPerFeed
	if maxPerFeed == 0 {
		maxPerFeed = 3
	}
	maxPerSec := ed.MaxPerSection
	if maxPerSec == 0 {
		maxPerSec = 6
	}
	fontScale := ed.FontScale
	if fontScale == 0 {
		fontScale = 1.0
	}
	if fontScale < 0.5 || fontScale > 3.0 {
		return "", errors.New("font_scale must be between 0.5 and 3.0")
	}
	coverStyle := strings.ToLower(strings.TrimSpace(ed.CoverStyle))
	if coverStyle == "" || coverStyle == "broadsheet" {
		coverStyle = "aperture"
	}
	if coverStyle != "aperture" && coverStyle != "none" {
		return "", errors.New("cover_style must be 'aperture' or 'none'")
	}

	prof := state.Profile
	city := strings.TrimSpace(prof.City)
	country := strings.TrimSpace(prof.CountryRegion)
	if country == "" {
		country = "World"
	}
	if prof.WorldNewsAppetite < 0 || prof.WorldNewsAppetite > 3 {
		return "", errors.New("world_news_appetite must be between 0 and 3")
	}
	broad, err := cleanWeightsForm(prof.BroadInterests, "broad_interests")
	if err != nil {
		return "", err
	}
	specific, err := cleanWeightsForm(prof.SpecificInterests, "specific_interests")
	if err != nil {
		return "", err
	}
	specFolded := make(map[string]struct{}, len(specific))
	for k := range specific {
		specFolded[strings.ToLower(k)] = struct{}{}
	}
	for k := range broad {
		if _, dup := specFolded[strings.ToLower(k)]; dup {
			delete(broad, k)
		}
	}
	localApp := prof.LocalInformation.Appetite
	if localApp < 0 || localApp > 3 {
		return "", errors.New("local_information.appetite must be between 0 and 3")
	}
	localPolicy := strings.TrimSpace(prof.LocalInformation.Policy)
	if localPolicy == "" {
		if localApp > 0 {
			localPolicy = "ordinary"
		} else {
			localPolicy = "none"
		}
	}
	switch localPolicy {
	case "ordinary", "utility_only", "exception_only", "none":
	default:
		return "", fmt.Errorf("unknown local policy: %q", localPolicy)
	}
	if localApp == 0 {
		localPolicy = "none"
	}
	localCats := dedupeLabels(prof.LocalInformation.UsefulCategories)

	kagiCats := dedupeLabels(state.Providers.Kagi.Categories)
	if len(kagiCats) == 0 {
		kagiCats = []string{"world", "science", "business"}
	}
	kagiLang, ok := text.NormalizeLanguageTag(state.Providers.Kagi.Language)
	if !ok {
		kagiLang = primaryLang
	}
	allowedRes := make(map[string]bool, len(AllResearchSources))
	for _, s := range AllResearchSources {
		allowedRes[s] = true
	}
	var resSources []string
	for _, s := range dedupeLabels(state.Providers.Research.Sources) {
		if allowedRes[s] {
			resSources = append(resSources, s)
		}
	}
	if len(resSources) == 0 {
		resSources = append([]string(nil), AllResearchSources...)
	}
	resWin := state.Providers.Research.WindowDays
	if resWin == 0 {
		resWin = 14
	}
	if resWin < 1 || resWin > 90 {
		return "", errors.New("research.window_days must be between 1 and 90")
	}
	koboDir := strings.TrimSpace(state.Kobo.StateDir)
	if koboDir == "" {
		koboDir = "var/shelf"
	}
	koboKeep := state.Kobo.KeepLatest
	if koboKeep == 0 {
		koboKeep = 14
	}
	if koboKeep < 1 || koboKeep > 365 {
		return "", errors.New("delivery.keep_latest must be between 1 and 365")
	}
	emailCfg := state.Delivery.Email
	if emailCfg.SMTPPort == 0 {
		emailCfg.SMTPPort = 587
	}
	if emailCfg.SMTPPort < 1 || emailCfg.SMTPPort > 65535 {
		return "", errors.New("delivery.email.smtp_port must be between 1 and 65535")
	}
	if strings.TrimSpace(emailCfg.PasswordEnv) == "" {
		emailCfg.PasswordEnv = "AGU_SMTP_PASSWORD"
	}
	if emailCfg.Enabled {
		if strings.TrimSpace(emailCfg.SMTPHost) == "" {
			return "", errors.New("delivery.email.smtp_host is required when email delivery is enabled")
		}
		if strings.TrimSpace(emailCfg.From) == "" || strings.TrimSpace(emailCfg.To) == "" {
			return "", errors.New("delivery.email.from and delivery.email.to are required when email delivery is enabled")
		}
	}
	folderCfg := state.Delivery.Folder
	if folderCfg.KeepLatest < 0 || folderCfg.KeepLatest > 365 {
		return "", errors.New("delivery.folder.keep_latest must be between 0 and 365")
	}
	if folderCfg.Enabled && strings.TrimSpace(folderCfg.Path) == "" {
		return "", errors.New("delivery.folder.path is required when folder export is enabled")
	}

	var b strings.Builder
	b.WriteString("# agu configuration — created with agu setup.\n")
	b.WriteString("# Build an edition:   agu build --config agu.toml\n")
	b.WriteString("# Check offline:      agu doctor --config agu.toml\n")
	b.WriteString("# Replay offline:     agu replay output/<date>/snapshot --config agu.toml\n\n")
	b.WriteString("[edition]\n")
	fmt.Fprintf(&b, "title = %s\ntimezone = %s\nlanguage = %s\nlanguages = %s\n", TOMLStr(title), TOMLStr(tz), TOMLStr(primaryLang), TOMLStrList(languages))
	fmt.Fprintf(&b, "minimum_minutes = %d\ntarget_minutes = %d\nmaximum_minutes = %d\nlookback_hours = %d\n", minM, targetM, maxM, lookback)
	fmt.Fprintf(&b, "output_dir = %s\nstate_db = %s\nfetch_images = %t\n", TOMLStr(outDir), TOMLStr(stateDB), ed.FetchImages)
	if ed.GrayscaleImages {
		b.WriteString("grayscale_images = true\n")
	}
	fmt.Fprintf(&b, "strict_licensed_text = %t\nmax_per_feed = %d\nmax_per_section = %d\n", ed.StrictLicensedText, maxPerFeed, maxPerSec)
	if math.Abs(fontScale-1.0) > 1e-6 {
		fmt.Fprintf(&b, "font_scale = %.2f\n", fontScale)
	}
	fmt.Fprintf(&b, "cover_style = %s\n\n[profile]\n", TOMLStr(coverStyle))
	if city != "" {
		fmt.Fprintf(&b, "city = %s\n", TOMLStr(city))
	}
	fmt.Fprintf(&b, "country_region = %s\n", TOMLStr(country))
	for _, field := range []struct {
		name string
		vals []string
	}{
		{"nearby_regions", dedupeLabels(prof.NearbyRegions)},
		{"exclusions", dedupeLabels(prof.Exclusions)},
		{"preferred_sources", dedupeLabels(prof.PreferredSources)},
		{"tools", dedupeLabels(prof.Tools)},
	} {
		if len(field.vals) > 0 {
			fmt.Fprintf(&b, "%s = %s\n", field.name, TOMLStrList(field.vals))
		}
	}
	fmt.Fprintf(&b, "world_news_appetite = %d\n", prof.WorldNewsAppetite)

	writeWeightSection := func(sec string, m map[string]int) error {
		if len(m) == 0 {
			return nil
		}
		fmt.Fprintf(&b, "\n[profile.%s]\n", sec)
		ks := make([]string, 0, len(m))
		for k := range m {
			ks = append(ks, k)
		}
		sort.Strings(ks)
		for _, k := range ks {
			tk, err := TOMLKey(k)
			if err != nil {
				return err
			}
			fmt.Fprintf(&b, "%s = %d\n", tk, m[k])
		}
		return nil
	}
	if err := writeWeightSection("broad_interests", broad); err != nil {
		return "", err
	}
	if err := writeWeightSection("specific_interests", specific); err != nil {
		return "", err
	}
	if len(prof.ContextualInterests) > 0 {
		ks := make([]string, 0, len(prof.ContextualInterests))
		for k := range prof.ContextualInterests {
			if strings.TrimSpace(k) != "" && len(dedupeLabels(prof.ContextualInterests[k])) > 0 {
				ks = append(ks, k)
			}
		}
		sort.Strings(ks)
		if len(ks) > 0 {
			b.WriteString("\n[profile.contextual_interests]\n")
			for _, k := range ks {
				tk, err := TOMLKey(strings.ToLower(strings.TrimSpace(k)))
				if err != nil {
					return "", err
				}
				fmt.Fprintf(&b, "%s = %s\n", tk, TOMLStrList(dedupeLabels(prof.ContextualInterests[k])))
			}
		}
	}

	fmt.Fprintf(&b, "\n[profile.local_information]\nappetite = %d\npolicy = %s\n", localApp, TOMLStr(localPolicy))
	if len(localCats) > 0 {
		fmt.Fprintf(&b, "useful_categories = %s\n", TOMLStrList(localCats))
	}
	fmt.Fprintf(&b, "\n[providers.kagi]\nenabled = %t\ncategories = %s\nlanguage = %s\n", state.Providers.Kagi.Enabled, TOMLStrList(kagiCats), TOMLStr(kagiLang))
	fmt.Fprintf(&b, "\n[providers.research]\nenabled = %t\nsources = %s\nwindow_days = %d\n", state.Providers.Research.Enabled, TOMLStrList(resSources), resWin)
	b.WriteString("\n[delivery]\n")
	if state.Kobo.Enabled && koboDir != "" {
		fmt.Fprintf(&b, "state_dir = %s\nkeep_latest = %d\n", TOMLStr(koboDir), koboKeep)
	} else {
		fmt.Fprintf(&b, "# state_dir = \"var/shelf\"\n# keep_latest = %d\n", koboKeep)
	}
	if emailCfg.Enabled || strings.TrimSpace(emailCfg.SMTPHost) != "" || strings.TrimSpace(emailCfg.To) != "" {
		b.WriteString("\n[delivery.email]\n")
		fmt.Fprintf(&b, "enabled = %t\nsmtp_host = %s\nsmtp_port = %d\n", emailCfg.Enabled, TOMLStr(strings.TrimSpace(emailCfg.SMTPHost)), emailCfg.SMTPPort)
		if strings.TrimSpace(emailCfg.Username) != "" {
			fmt.Fprintf(&b, "username = %s\n", TOMLStr(strings.TrimSpace(emailCfg.Username)))
		}
		fmt.Fprintf(&b, "password_env = %s\n", TOMLStr(strings.TrimSpace(emailCfg.PasswordEnv)))
		if strings.TrimSpace(emailCfg.From) != "" {
			fmt.Fprintf(&b, "from = %s\n", TOMLStr(strings.TrimSpace(emailCfg.From)))
		}
		if strings.TrimSpace(emailCfg.To) != "" {
			fmt.Fprintf(&b, "to = %s\n", TOMLStr(strings.TrimSpace(emailCfg.To)))
		}
	}
	if folderCfg.Enabled || strings.TrimSpace(folderCfg.Path) != "" {
		b.WriteString("\n[delivery.folder]\n")
		fmt.Fprintf(&b, "enabled = %t\npath = %s\n", folderCfg.Enabled, TOMLStr(strings.TrimSpace(folderCfg.Path)))
		if folderCfg.KeepLatest > 0 {
			fmt.Fprintf(&b, "keep_latest = %d\n", folderCfg.KeepLatest)
		}
	}

	usedIDs := make(map[string]struct{})
	for i, f := range state.Feeds {
		rawURL := strings.TrimSpace(f.URL)
		name := strings.TrimSpace(f.Name)
		if rawURL == "" && name == "" {
			continue
		}
		if rawURL == "" {
			return "", fmt.Errorf("feed #%d (%s) is missing a URL", i+1, name)
		}
		validatedURL, err := netguard.ValidatePublicURL(rawURL, false, false)
		if err != nil {
			return "", err
		}
		if name == "" {
			if u, err := url.Parse(validatedURL); err == nil && u.Hostname() != "" {
				name = u.Hostname()
			} else {
				name = validatedURL
			}
		}
		candID := strings.ToLower(strings.TrimSpace(f.ID))
		if candID == "" || !feedIDRE.MatchString(candID) {
			candID = SlugifyFeedID(name, validatedURL)
		}
		fid := uniqueID(candID, usedIDs)
		lang := ""
		if strings.TrimSpace(f.Language) != "" {
			normLang, ok := text.NormalizeLanguageTag(f.Language)
			if !ok {
				return "", fmt.Errorf("feed %q has invalid language code: %q", fid, f.Language)
			}
			lang = normLang
		}
		if f.Priority < 0 || f.Priority > 3 {
			return "", fmt.Errorf("feed %s priority must be between 0 and 3", fid)
		}
		cleanFeed := FeedConfig{
			ID: fid, Name: name, URL: validatedURL, Priority: f.Priority,
			ExtractLinkedPages: f.ExtractLinkedPages,
			TrustedImageHosts:  dedupeLabels(f.TrustedImageHosts),
			Language: lang, Section: strings.TrimSpace(f.Section),
			Topics: dedupeLabels(f.Topics),
		}
		b.WriteByte('\n')
		b.WriteString(FormatFeedTOML(cleanFeed))
	}
	return b.String(), nil
}

// ValidateFormState renders TOML and proves it passes ParseAguConfigBytes.
func ValidateFormState(state FormState, baseDir string) (string, AguConfig, error) {
	tomlText, err := RenderAguTOML(state)
	if err != nil {
		return tomlText, AguConfig{}, err
	}
	if baseDir == "" {
		baseDir = "."
	}
	cfg, err := ParseAguConfigBytes([]byte(tomlText), baseDir, "agu")
	return tomlText, cfg, err
}

// SaveAguTOML validates and atomically writes agu.toml, creating a .bak backup on overwrite.
func SaveAguTOML(targetPath string, state FormState) (map[string]any, error) {
	resolved, err := filepath.Abs(targetPath)
	if err != nil {
		return nil, err
	}
	tomlText, cfg, err := ValidateFormState(state, filepath.Dir(resolved))
	if err != nil {
		return nil, err
	}
	var backupPath any
	if _, err := os.Stat(resolved); err == nil {
		bak := resolved + ".bak"
		if prev, readErr := os.ReadFile(resolved); readErr == nil {
			_ = AtomicWriteFile(bak, prev, 0o644)
			backupPath = bak
		}
	}
	if err := AtomicWriteFile(resolved, []byte(tomlText), 0o644); err != nil {
		return nil, err
	}
	return map[string]any{
		"ok":     true,
		"path":   resolved,
		"backup": backupPath,
		"toml":   tomlText,
		"summary": map[string]any{
			"title":            cfg.Edition.Title,
			"languages":        cfg.Edition.Languages,
			"feed_count":       len(cfg.Feeds),
			"kagi_enabled":     cfg.Kagi.Enabled,
			"research_enabled": cfg.Research.Enabled,
			"kobo_enabled":     cfg.KoboStateDir != "",
		},
	}, nil
}
