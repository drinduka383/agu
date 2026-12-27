// Package pipeline orchestrates agu's unified multilingual edition build and
// deterministic offline replay across direct feeds, optional Kagi News, and
// optional credential-free research providers.
package pipeline

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	stdhtml "html"
	"math"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"time"

	"github.com/drinduka383/agu/internal/config"
	"github.com/drinduka383/agu/internal/discovery"
	"github.com/drinduka383/agu/internal/epub"
	"github.com/drinduka383/agu/internal/feeds"
	"github.com/drinduka383/agu/internal/images"
	"github.com/drinduka383/agu/internal/kagi"
	"github.com/drinduka383/agu/internal/model"
	"github.com/drinduka383/agu/internal/netguard"
	"github.com/drinduka383/agu/internal/render"
	"github.com/drinduka383/agu/internal/state"
	"github.com/drinduka383/agu/internal/text"
)

const (
	SnapshotSchema           = 2
	SnapshotKind             = "agu-unified-edition"
	SelectedImageCacheSchema = 1
	maxUndatedPerFeed        = 8
	pass1MinScore            = 6.0
)

var (
	doiExtractRE     = regexp.MustCompile(`(?i)10\.\d{4,9}/[^\s<>"']+`)
	slugCleanRE      = regexp.MustCompile(`[^a-z0-9-]+`)
	podcastEpisodeRE = regexp.MustCompile(`(?i)(?:\bpodcast\b(?:\s*(?:episode|ep\.?|#)\s*\d+|\s*[:—–-])|^\s*episode\s+\d+\s*[:—–-])`)
	listItemTagRE    = regexp.MustCompile(`(?i)<li\b`)
	paraTagRE        = regexp.MustCompile(`(?i)<p\b`)
)

var localUsefulCategoryTerms = map[string][]string{
	"education":              {"education", "school", "schools", "curriculum", "students", "teachers", "arsim", "arsimi", "arsimit", "shkoll", "shkolla", "shkollat", "shkollave", "nxënës", "student", "studentët", "studentëve"},
	"university":             {"university", "faculty", "campus", "academic", "universitet", "universiteti", "universitetin", "universitetit", "fakultet", "fakulteti", "fakultetit"},
	"science_research":       {"research", "laboratory", "science", "scientific", "study", "kërkim", "shkenc", "shkenca", "shkencor", "laborator"},
	"technology_engineering": {"technology", "engineering", "robotics", "software", "hardware", "tekno", "teknologji", "inxhinier", "inxhinieri", "robotik"},
	"startups":               {"startup", "startups", "incubator", "founder", "venture", "innovation hub", "inovacion"},
	"maker_spaces":           {"makerspace", "maker space", "fablab", "hackerspace", "workshop", "prototyping", "prototipim"},
	"student_opportunities":  {"fellowship", "internship", "hackathon", "student competition", "exchange program", "bursa", "konkurs"},
	"scholarships_grants":    {"scholarship", "scholarships", "grant", "grants", "funding", "bursë", "bursa", "grant"},
	"conferences_workshops":  {"conference", "symposium", "workshop", "summit", "lecture", "konferencë", "punëtori"},
	"public_events":          {"festival", "exhibition", "concert", "biennale", "public event", "ekspozitë", "festival"},
	"design_art_culture":     {"museum", "gallery", "architecture", "theater", "cinema", "heritage", "art", "artist", "artists", "artistit", "artistik", "arteve", "kultur", "kultura", "kulturës", "muze", "muzeu", "arkitektur", "arkitektura"},
	"civic_infrastructure":   {"bridge", "road", "transit", "railway", "power grid", "grid", "electricity", "energy", "power outage", "power outages", "outage", "outages", "water supply", "heating", "pollution", "air quality", "ura", "infrastruktur", "infrastruktura", "energji", "energjia", "energjinë", "energjisë", "rrymë", "rryma", "rrymës", "ndërprerje", "ndërprerjet", "ndotja", "ndotjes", "fatura", "faturat", "qymyr", "qymyrit", "ujësjellës", "ngrohje"},
	"public_services":        {"weather", "frost", "storm", "flood", "hydrometeorological", "hospital", "clinic", "public health", "warning", "mot", "ngrica", "paralajmërim", "spital", "spitali", "shëndetësi", "shëndetësia", "komun", "komuna", "komunës"},
	"local_economy":          {"economy", "economic", "gdp", "inflation", "exports", "investment", "wages", "jobs", "trade", "budget", "tariff", "tariffs", "customs", "pension", "pensioners", "subsidy", "subsidies", "ekonomi", "ekonomia", "ekonomike", "paga", "investim", "investime", "tregti", "mesataren", "buxhet", "buxheti", "buxhetin", "tarifën", "tarifat", "doganore", "pensionistët", "pensionistëve"},
}

var partisanPoliticsTerms = []string{
	"prime minister", "parliament", "election", "coalition", "opposition", "diplomatic",
	"persona non grata", "ambassador", "embassy", "bilateral cooperation", "pretrial detention",
	"indictment", "sanctions", "cabinet reshuffle", "party leader", "political party",
	"constitutional court", "legislative session", "court hearing", "eu commissioner",
	"kuvendi", "kryeministër", "kryeministri", "zgjedhjet", "zgjedhje", "partia", "opozita",
	"koalicioni", "ambasada", "të padëshiruar", "diplomatik", "deputet", "gjykata",
}

// KoboPublisher optionally publishes a built EPUB to a local shelf/OPDS/Kobo Sync store.
type KoboPublisher func(storeDir, epubPath, profileSlug, issueDate string, keepLatest int) (map[string]any, error)

// EmailDeliverer optionally emails a built EPUB (e.g. Send-to-Kindle / Send-to-PocketBook).
type EmailDeliverer func(cfg config.EmailDeliveryConfig, epubPath, issueDate, title string) (map[string]any, error)

// FolderDeliverer optionally copies a built EPUB into a synced folder (Syncthing / Dropbox / SD).
type FolderDeliverer func(cfg config.FolderDeliveryConfig, epubPath, issueDate string) (map[string]any, error)

// UnifiedCandidate represents a single normalized story candidate from any provider.
type UnifiedCandidate struct {
	StoryKey               string
	Provider               string
	ProviderKind           string // "feed", "kagi", "research"
	SourceID               string
	SourceName             string
	Section                string
	Title                  string
	Language               string
	CanonicalURL           string
	SourceURLs             []string
	DOI                    string
	PublishedAt            *time.Time
	PublicationDateDisplay string
	BodyXHTML              string
	PlainText              string
	Image                  *model.ArticleImage
	ReadingSeconds         int
	EffectiveWords         int
	UpdateClaims           []text.Claim
	ContentHash            string
	BasePriority           float64
	Topics                 []string
	IsLocal                bool
	FreshSinceKagiBatch    bool
	MergedProviders        []string
	RawStory               *model.Story
}

// BuildOptions controls BuildEdition behavior.
type BuildOptions struct {
	AsOf            *time.Time
	OutputPath      string
	SnapshotDir     string
	Review          bool
	IfMissing       bool
	PublishKobo     string
	NoKobo          bool
	Publisher       KoboPublisher
	EmailDeliverer  EmailDeliverer
	FolderDeliverer FolderDeliverer
}

type snapshotManifest struct {
	Schema            int      `json:"schema"`
	Kind              string   `json:"kind"`
	CreatedAt         string   `json:"created_at"`
	Timezone          string   `json:"timezone"`
	StateInputFile    string   `json:"state_input_file"`
	StateInputSHA256  string   `json:"state_input_sha256"`
	FeedsFile         string   `json:"feeds_file"`
	FeedsSHA256       string   `json:"feeds_sha256"`
	KagiManifest      string   `json:"kagi_manifest,omitempty"`
	KagiManifestSHA   string   `json:"kagi_manifest_sha256,omitempty"`
	KagiError         string   `json:"kagi_error,omitempty"`
	DiscoveryFile     string   `json:"discovery_file,omitempty"`
	DiscoverySHA256   string   `json:"discovery_sha256,omitempty"`
	ResearchErrors    []string `json:"research_errors"`
}

type serializedImage struct {
	SourceURL     string `json:"source_url"`
	Alt           string `json:"alt"`
	Caption       string `json:"caption"`
	MediaType     string `json:"media_type"`
	Width         int    `json:"width"`
	Height        int    `json:"height"`
	Credit        string `json:"credit"`
	SourcePageURL string `json:"source_page_url,omitempty"`
	SHA256        string `json:"sha256"`
	File          string `json:"file,omitempty"`
	Path          string `json:"path,omitempty"`
	Status        string `json:"status,omitempty"`
}

type serializedItem struct {
	Key                     string           `json:"key"`
	SourceID                string           `json:"source_id"`
	SourceName              string           `json:"source_name"`
	SourcePriority          int              `json:"source_priority"`
	SourceItemID            string           `json:"source_item_id,omitempty"`
	CanonicalURL            string           `json:"canonical_url,omitempty"`
	Title                   string           `json:"title"`
	Author                  string           `json:"author,omitempty"`
	PublishedAt             string           `json:"published_at,omitempty"`
	FirstSeenAt             string           `json:"first_seen_at"`
	BodyXHTML               string           `json:"body_xhtml"`
	HasFullFeedContent      bool             `json:"has_full_feed_content"`
	EstimatedReadingMinutes int              `json:"estimated_reading_minutes"`
	Section                 string           `json:"section,omitempty"`
	Language                string           `json:"language,omitempty"`
	Image                   *serializedImage `json:"image,omitempty"`
}

type feedsPayload struct {
	CapturedAt      string           `json:"captured_at"`
	FeedHealth      []map[string]any `json:"feed_health"`
	ArticleFailures int              `json:"article_failures"`
	Items           []serializedItem `json:"items"`
}

func sha256Hex(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

func writeJSONAtomic(path string, v any) error {
	raw, err := json.MarshalIndent(v, "", "  ")
	if err != nil {
		return err
	}
	raw = append(raw, '\n')
	return config.AtomicWriteFile(path, raw, 0o644)
}

func baseLang(tag string) string {
	if tag == "" {
		return "en"
	}
	return strings.ToLower(strings.Split(tag, "-")[0])
}

func parseISO(s string) *time.Time {
	s = strings.TrimSpace(s)
	if s == "" {
		return nil
	}
	for _, layout := range []string{time.RFC3339Nano, time.RFC3339, "2006-01-02T15:04:05.999999", "2006-01-02T15:04:05", "2006-01-02"} {
		if t, err := time.Parse(layout, s); err == nil {
			u := t.UTC()
			return &u
		}
	}
	return nil
}

func loadLocationOrUTC(tz string) *time.Location {
	if loc, err := time.LoadLocation(tz); err == nil {
		return loc
	}
	return time.UTC
}

func safeRel(rel string) (string, error) {
	if rel == "" || filepath.IsAbs(rel) || strings.HasPrefix(rel, "/") || strings.HasPrefix(rel, "\\") {
		return "", fmt.Errorf("unsafe snapshot path: %s", rel)
	}
	clean := filepath.Clean(filepath.FromSlash(rel))
	if clean == ".." || strings.HasPrefix(clean, ".."+string(filepath.Separator)) {
		return "", fmt.Errorf("unsafe snapshot path: %s", rel)
	}
	return clean, nil
}

func serializeItem(it model.Item, snapDir string) (serializedItem, error) {
	var imgRec *serializedImage
	if it.Image != nil && len(it.Image.Data) > 0 {
		rel := it.Image.Href()
		target := filepath.Join(snapDir, filepath.FromSlash(rel))
		if _, err := os.Stat(target); os.IsNotExist(err) {
			if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
				return serializedItem{}, err
			}
			if err := os.WriteFile(target, it.Image.Data, 0o644); err != nil {
				return serializedItem{}, err
			}
		}
		imgRec = &serializedImage{
			SourceURL:     it.Image.SourceURL,
			Alt:           it.Image.Alt,
			Caption:       it.Image.Caption,
			MediaType:     it.Image.MediaType,
			Width:         it.Image.Width,
			Height:        it.Image.Height,
			Credit:        it.Image.Credit,
			SourcePageURL: it.Image.SourcePageURL,
			SHA256:        sha256Hex(it.Image.Data),
			File:          rel,
		}
	}
	pub := ""
	if it.PublishedAt != nil {
		pub = it.PublishedAt.UTC().Format(time.RFC3339)
	}
	return serializedItem{
		Key:                     it.Key,
		SourceID:                it.SourceID,
		SourceName:              it.SourceName,
		SourcePriority:          it.SourcePriority,
		SourceItemID:            it.SourceItemID,
		CanonicalURL:            it.CanonicalURL,
		Title:                   it.Title,
		Author:                  it.Author,
		PublishedAt:             pub,
		FirstSeenAt:             it.FirstSeenAt.UTC().Format(time.RFC3339),
		BodyXHTML:               it.BodyXHTML,
		HasFullFeedContent:      it.HasFullFeedContent,
		EstimatedReadingMinutes: it.EstimatedReadingMinutes,
		Section:                 it.Section,
		Language:                it.Language,
		Image:                   imgRec,
	}, nil
}

func readImageRecord(rec *serializedImage, root string, pathKey string, strictMedia bool) (*model.ArticleImage, error) {
	if rec == nil {
		return nil, nil
	}
	rawPath := rec.File
	if pathKey == "path" {
		rawPath = rec.Path
	}
	if rawPath == "" {
		return nil, nil
	}
	rel, err := safeRel(rawPath)
	if err != nil {
		return nil, err
	}
	data, err := os.ReadFile(filepath.Join(root, rel))
	if err != nil {
		return nil, err
	}
	if rec.SHA256 != "" && sha256Hex(data) != rec.SHA256 {
		return nil, fmt.Errorf("snapshot image checksum mismatch: %s", rawPath)
	}
	if strictMedia && rec.MediaType != "image/jpeg" && rec.MediaType != "image/png" {
		return nil, fmt.Errorf("unsupported cached image media type: %s", rec.MediaType)
	}
	return &model.ArticleImage{
		SourceURL:     rec.SourceURL,
		Alt:           rec.Alt,
		Caption:       rec.Caption,
		Data:          data,
		MediaType:     rec.MediaType,
		Width:         rec.Width,
		Height:        rec.Height,
		Credit:        rec.Credit,
		SourcePageURL: rec.SourcePageURL,
	}, nil
}

func deserializeItem(row serializedItem, root string) (model.Item, error) {
	img, err := readImageRecord(row.Image, root, "file", false)
	if err != nil {
		return model.Item{}, err
	}
	firstSeen := time.Now().UTC()
	if t := parseISO(row.FirstSeenAt); t != nil {
		firstSeen = *t
	}
	mins := row.EstimatedReadingMinutes
	if mins < 1 {
		mins = 1
	}
	return model.Item{
		Key:                     row.Key,
		SourceID:                row.SourceID,
		SourceName:              row.SourceName,
		SourcePriority:          row.SourcePriority,
		SourceItemID:            row.SourceItemID,
		CanonicalURL:            row.CanonicalURL,
		Title:                   row.Title,
		Author:                  row.Author,
		PublishedAt:             parseISO(row.PublishedAt),
		FirstSeenAt:             firstSeen,
		BodyXHTML:               row.BodyXHTML,
		HasFullFeedContent:      row.HasFullFeedContent,
		EstimatedReadingMinutes: mins,
		Image:                   img,
		Section:                 row.Section,
		Language:                row.Language,
	}, nil
}

func captureFeeds(ctx context.Context, client *http.Client, cfg config.AguConfig, st *state.AguState, now time.Time, updateCache bool) ([]model.Item, []map[string]any, int) {
	if len(cfg.Feeds) == 0 {
		return nil, []map[string]any{}, 0
	}
	sourceStates, _ := st.SourceStates()
	results := feeds.FetchFeeds(ctx, client, cfg.Feeds, sourceStates, cfg.Edition, now)
	if updateCache {
		_ = st.SaveFeedResults(results, now)
	}
	feedByID := make(map[string]config.FeedConfig, len(cfg.Feeds))
	for _, f := range cfg.Feeds {
		feedByID[f.ID] = f
	}
	cutoff := now.Add(-time.Duration(cfg.Edition.LookbackHours) * time.Hour)
	var fresh []model.Item
	health := make([]map[string]any, 0, len(results))
	for _, res := range results {
		var errVal any
		if res.Error != "" {
			errVal = res.Error
		}
		health = append(health, map[string]any{
			"feed_id":      res.Feed.ID,
			"name":         res.Feed.Name,
			"url":          res.Feed.URL,
			"language":     res.Feed.Language,
			"section":      res.Feed.Section,
			"not_modified": res.NotModified,
			"entry_count":  len(res.Items),
			"error":        errVal,
		})
		undatedKept := 0
		for _, it := range res.Items {
			refTime := it.FirstSeenAt
			if it.PublishedAt != nil {
				refTime = *it.PublishedAt
			}
			if refTime.After(now.Add(15 * time.Minute)) {
				continue
			}
			if it.PublishedAt != nil && it.PublishedAt.Before(cutoff) {
				continue
			}
			if it.PublishedAt == nil {
				undatedKept++
				if undatedKept > maxUndatedPerFeed {
					continue
				}
			}
			fresh = append(fresh, it)
		}
	}
	extracted, failures := feeds.ExtractLinkedPages(ctx, client, fresh, feedByID, cfg.Edition)
	if cfg.Edition.FetchImages && len(extracted) > 0 {
		extracted = images.EmbedArticleImages(ctx, client, extracted, feedByID, cfg.Edition)
	}
	out := make([]model.Item, len(extracted))
	for i, it := range extracted {
		out[i] = render.MorningItem(it)
	}
	return out, health, failures
}

// CaptureUnifiedSnapshot fetches all enabled providers into an immutable, checksum-verified directory.
func CaptureUnifiedSnapshot(ctx context.Context, cfg config.AguConfig, destination string, st *state.AguState, asOf *time.Time, updateFeedCache bool) (string, error) {
	staging := destination + ".tmp"
	if _, err := os.Stat(destination); err == nil {
		return "", fmt.Errorf("snapshot path already exists: %s", destination)
	}
	if _, err := os.Stat(staging); err == nil {
		return "", fmt.Errorf("snapshot staging path already exists: %s", staging)
	}
	now := time.Now().UTC()
	if asOf != nil {
		now = asOf.UTC()
	}
	if err := os.MkdirAll(staging, 0o755); err != nil {
		return "", err
	}
	cleanup := true
	defer func() {
		if cleanup {
			_ = os.RemoveAll(staging)
		}
	}()

	priorSnap, err := st.ContinuitySnapshot()
	if err != nil {
		return "", err
	}
	stateInputPath := filepath.Join(staging, "state-input.json")
	if err := writeJSONAtomic(stateInputPath, priorSnap); err != nil {
		return "", err
	}

	client := netguard.NewPublicClient(
		time.Duration(cfg.Edition.ConnectTimeoutSeconds*float64(time.Second)),
		time.Duration(cfg.Edition.ReadTimeoutSeconds*float64(time.Second)),
		false,
	)

	feedItems, feedHealth, articleFailures := captureFeeds(ctx, client, cfg, st, now, updateFeedCache)
	serItems := make([]serializedItem, 0, len(feedItems))
	for _, it := range feedItems {
		si, err := serializeItem(it, staging)
		if err != nil {
			return "", err
		}
		serItems = append(serItems, si)
	}
	feedsPath := filepath.Join(staging, "feeds.json")
	if err := writeJSONAtomic(feedsPath, feedsPayload{
		CapturedAt:      now.Format(time.RFC3339),
		FeedHealth:      feedHealth,
		ArticleFailures: articleFailures,
		Items:           serItems,
	}); err != nil {
		return "", err
	}

	kagiRel, kagiSHA, kagiErr := "", "", ""
	if cfg.Kagi.Enabled {
		if _, err := kagi.CaptureSnapshot(ctx, client, cfg.Kagi.Categories, filepath.Join(staging, "kagi"), nil, cfg.Kagi.Language); err != nil {
			kagiErr = netguard.SafeError(err)
		} else {
			kagiRel = "kagi/manifest.json"
			if b, err := os.ReadFile(filepath.Join(staging, "kagi", "manifest.json")); err == nil {
				kagiSHA = sha256Hex(b)
			}
		}
	}

	discRel, discSHA := "", ""
	researchErrors := []string{}
	if cfg.Research.Enabled && len(cfg.Research.Sources) > 0 {
		prof := cfg.Profile
		prof.EnabledProviders = append([]string(nil), cfg.Research.Sources...)
		hours := cfg.Research.WindowDays * 24
		if hours > 720 {
			hours = 720
		}
		plan, err := discovery.CompilePlan(prof, now, hours, discovery.DefaultBudgets())
		if err != nil {
			researchErrors = append(researchErrors, "discovery: "+err.Error())
		} else if _, err := discovery.Capture(ctx, client, plan, filepath.Join(staging, "discovery.json")); err != nil {
			researchErrors = append(researchErrors, "discovery: "+netguard.SafeError(err))
		} else {
			discRel = "discovery.json"
			if b, err := os.ReadFile(filepath.Join(staging, discRel)); err == nil {
				discSHA = sha256Hex(b)
			}
		}
	}

	stBytes, _ := os.ReadFile(stateInputPath)
	fBytes, _ := os.ReadFile(feedsPath)
	manifest := snapshotManifest{
		Schema:           SnapshotSchema,
		Kind:             SnapshotKind,
		CreatedAt:        now.Format(time.RFC3339),
		Timezone:         cfg.Edition.Timezone,
		StateInputFile:   "state-input.json",
		StateInputSHA256: sha256Hex(stBytes),
		FeedsFile:        "feeds.json",
		FeedsSHA256:      sha256Hex(fBytes),
		KagiManifest:     kagiRel,
		KagiManifestSHA:  kagiSHA,
		KagiError:        kagiErr,
		DiscoveryFile:    discRel,
		DiscoverySHA256:  discSHA,
		ResearchErrors:   researchErrors,
	}
	if err := writeJSONAtomic(filepath.Join(staging, "manifest.json"), manifest); err != nil {
		return "", err
	}
	if err := os.Rename(staging, destination); err != nil {
		return "", err
	}
	cleanup = false
	return destination, nil
}

func extractDOI(story model.Story) string {
	for _, p := range story.Provenance {
		for k, v := range p.RecordMetadata {
			if strings.EqualFold(k, "doi") {
				if m := doiExtractRE.FindString(v); m != "" {
					return strings.ToLower(strings.TrimRight(m, ".,;:"))
				}
			}
		}
	}
	for _, it := range story.SourceItems {
		if strings.Contains(strings.ToLower(it.CanonicalURL), "doi.org/") {
			parts := strings.Split(it.CanonicalURL, "/")
			return strings.ToLower(parts[len(parts)-1])
		}
	}
	return ""
}

func feedItemToCandidate(it model.Item, feed *config.FeedConfig, defaultLang string, kagiBatchAt *time.Time, strictLicensed bool) UnifiedCandidate {
	canon := ""
	if it.CanonicalURL != "" {
		canon = kagi.CanonicalSourceURL(it.CanonicalURL)
	}
	bodyXHTML := it.BodyXHTML
	if strictLicensed {
		bodyXHTML = fmt.Sprintf("<p>%s: linked article metadata only.</p>", stdhtml.EscapeString(it.SourceName))
	}
	bodyPlain := text.PlainText(bodyXHTML)
	placeholder := bodyPlain == "No article text was provided by this feed." || bodyPlain == "No readable article text was provided by this feed."

	lang := ""
	if l, ok := text.NormalizeLanguageTag(it.Language); ok {
		lang = l
	} else if feed != nil {
		if l, ok := text.NormalizeLanguageTag(feed.Language); ok {
			lang = l
		}
	}
	if lang == "" {
		lang = text.DetectScriptLanguage(it.Title+" "+bodyPlain, defaultLang)
	}
	sec := it.Section
	if sec == "" && feed != nil {
		sec = feed.Section
	}
	if sec == "" {
		sec = it.SourceName
	}
	dispDate := it.PublicationDateDisplay
	if dispDate == "" && it.PublishedAt != nil {
		dispDate = epub.FormatDisplayDate(it.PublishedAt.UTC().Format("2006-01-02"))
	}
	caption := ""
	if it.Image != nil && len(it.Image.Data) > 0 {
		caption = it.Image.Caption
	}
	cost := text.EstimateReadingSeconds(fmt.Sprintf("%s %s %s %s %s Read original", it.Title, it.SourceName, dispDate, bodyPlain, caption), 200, 450)
	isLocal := strings.EqualFold(sec, "local") || strings.EqualFold(sec, "city") || strings.EqualFold(sec, "regional")
	var topics []string
	if feed != nil {
		topics = feed.Topics
		for _, t := range feed.Topics {
			if strings.EqualFold(t, "local") {
				isLocal = true
			}
		}
	}
	effWords := 0
	if !placeholder {
		effWords = text.EffectiveWordCount(it.Title + " " + bodyPlain)
	}
	var srcURLs []string
	if canon != "" {
		srcURLs = []string{canon}
	}
	fresh := kagiBatchAt != nil && it.PublishedAt != nil && it.PublishedAt.After(*kagiBatchAt)
	return UnifiedCandidate{
		StoryKey:               fmt.Sprintf("feed:%s:%s", it.SourceID, it.Key),
		Provider:               "feed:" + it.SourceID,
		ProviderKind:           "feed",
		SourceID:               it.SourceID,
		SourceName:             it.SourceName,
		Section:                sec,
		Title:                  it.Title,
		Language:               lang,
		CanonicalURL:           canon,
		SourceURLs:             srcURLs,
		PublishedAt:            it.PublishedAt,
		PublicationDateDisplay: dispDate,
		BodyXHTML:              bodyXHTML,
		PlainText:              bodyPlain,
		Image:                  it.Image,
		ReadingSeconds:         cost,
		EffectiveWords:         effWords,
		UpdateClaims:           text.MultilingualUpdateClaims(it.Title+". "+bodyPlain, lang),
		ContentHash:            sha256Hex([]byte(it.Title + "\n" + bodyXHTML)),
		BasePriority:           float64(it.SourcePriority),
		Topics:                 topics,
		IsLocal:                isLocal,
		FreshSinceKagiBatch:    fresh,
		MergedProviders:        []string{"feed:" + it.SourceID},
	}
}

func storyToCandidate(story model.Story, providerKind, defaultLang string, kagiBatchAt *time.Time, strictLicensed bool, localPlaces []string) (UnifiedCandidate, error) {
	provider := providerKind
	var meta map[string]string
	var rank int
	if len(story.Provenance) > 0 {
		if story.Provenance[0].SourceSystem != "" {
			provider = story.Provenance[0].SourceSystem
		}
		meta = story.Provenance[0].RecordMetadata
		rank = story.Provenance[0].ProviderRank
	}
	working := story
	if strictLicensed && providerKind == "research" && !render.SourceTextIsReusable(provider, meta) {
		working.ContentBlocks = nil
		working.ImageCandidates = nil
	}
	srcName := render.StorySourceLabel(working, providerKind)
	cost, bodyXHTML, err := render.RenderedStoryCost(working, srcName)
	if err != nil {
		return UnifiedCandidate{}, err
	}
	bodyPlain := text.PlainText(bodyXHTML)
	lang := ""
	if l, ok := text.NormalizeLanguageTag(working.Language); ok {
		lang = l
	} else {
		lang = text.DetectScriptLanguage(working.Title+" "+bodyPlain, defaultLang)
	}
	urlSet := map[string]bool{}
	for _, it := range working.SourceItems {
		if u := kagi.CanonicalSourceURL(it.CanonicalURL); u != "" {
			urlSet[u] = true
		}
	}
	var urls []string
	for u := range urlSet {
		urls = append(urls, u)
	}
	sort.Strings(urls)

	sec := "News"
	if providerKind == "kagi" {
		for _, p := range working.Provenance {
			if p.GroupLabel != "" {
				sec = p.GroupLabel
				break
			}
		}
	} else {
		sec = "Research & Releases"
	}
	isLocal := working.Scope == "local"
	if providerKind == "kagi" && !isLocal {
		for _, lp := range localPlaces {
			if lp != "" && strings.EqualFold(sec, lp) {
				isLocal = true
				break
			}
		}
	}
	if providerKind == "kagi" && isLocal {
		sec = "Local"
	}
	pub := working.PublishedAt()
	basePri := 0.5
	if rank > 0 {
		basePri = math.Max(0.0, 2.0-float64(rank-1)*0.15)
	}
	var chosenImg *model.ArticleImage
	for i := range working.ImageCandidates {
		if len(working.ImageCandidates[i].Data) > 0 {
			cp := working.ImageCandidates[i]
			chosenImg = &cp
			break
		}
	}
	canon := ""
	if len(urls) > 0 {
		canon = urls[0]
	}
	dispDate := meta["publication_date_display"]
	if dispDate == "" && pub != nil {
		dispDate = epub.FormatDisplayDate(pub.UTC().Format("2006-01-02"))
	}
	fresh := providerKind != "kagi" && kagiBatchAt != nil && pub != nil && pub.After(*kagiBatchAt)
	wCopy := working
	return UnifiedCandidate{
		StoryKey:               working.ID,
		Provider:               provider,
		ProviderKind:           providerKind,
		SourceID:               provider,
		SourceName:             srcName,
		Section:                sec,
		Title:                  working.Title,
		Language:               lang,
		CanonicalURL:           canon,
		SourceURLs:             urls,
		DOI:                    extractDOI(working),
		PublishedAt:            pub,
		PublicationDateDisplay: dispDate,
		BodyXHTML:              bodyXHTML,
		PlainText:              bodyPlain,
		Image:                  chosenImg,
		ReadingSeconds:         cost,
		EffectiveWords:         text.EffectiveWordCount(working.Title + " " + bodyPlain),
		UpdateClaims:           text.MultilingualUpdateClaims(working.Title+". "+bodyPlain, lang),
		ContentHash:            sha256Hex([]byte(working.Title + "\n" + bodyXHTML)),
		BasePriority:           basePri,
		Topics:                 working.Topics,
		IsLocal:                isLocal,
		FreshSinceKagiBatch:    fresh,
		MergedProviders:        []string{provider},
		RawStory:               &wCopy,
	}, nil
}

func loadSelectedFeedImageCache(root string) (map[string]*model.ArticleImage, error) {
	p := filepath.Join(root, "selected-images", "manifest.json")
	raw, err := os.ReadFile(p)
	if os.IsNotExist(err) {
		return map[string]*model.ArticleImage{}, nil
	}
	if err != nil {
		return nil, err
	}
	var payload struct {
		Schema  int                         `json:"schema"`
		Entries map[string]*serializedImage `json:"entries"`
	}
	if err := json.Unmarshal(raw, &payload); err != nil || payload.Schema != SelectedImageCacheSchema || payload.Entries == nil {
		return nil, errors.New("unsupported selected image cache format")
	}
	out := map[string]*model.ArticleImage{}
	for k, e := range payload.Entries {
		if e != nil && e.Status == "embedded" {
			img, err := readImageRecord(e, root, "path", true)
			if err != nil {
				return nil, err
			}
			out[k] = img
		}
	}
	return out, nil
}

func saveSelectedFeedImages(root string, embedded map[string]*model.ArticleImage) error {
	if len(embedded) == 0 {
		return nil
	}
	p := filepath.Join(root, "selected-images", "manifest.json")
	entries := map[string]*serializedImage{}
	if raw, err := os.ReadFile(p); err == nil {
		var existing struct {
			Entries map[string]*serializedImage `json:"entries"`
		}
		if json.Unmarshal(raw, &existing) == nil && existing.Entries != nil {
			entries = existing.Entries
		}
	}
	for skey, img := range embedded {
		if img == nil || len(img.Data) == 0 || (img.MediaType != "image/jpeg" && img.MediaType != "image/png") {
			continue
		}
		digest := sha256Hex(img.Data)
		ext := "png"
		if img.MediaType == "image/jpeg" {
			ext = "jpg"
		}
		rel := fmt.Sprintf("selected-images/%s.%s", digest, ext)
		target := filepath.Join(root, filepath.FromSlash(rel))
		if _, err := os.Stat(target); os.IsNotExist(err) {
			if err := config.AtomicWriteFile(target, img.Data, 0o644); err != nil {
				return err
			}
		}
		entries[skey] = &serializedImage{
			Status:        "embedded",
			Path:          rel,
			SourceURL:     img.SourceURL,
			Alt:           img.Alt,
			Caption:       img.Caption,
			MediaType:     img.MediaType,
			Width:         img.Width,
			Height:        img.Height,
			Credit:        img.Credit,
			SourcePageURL: img.SourcePageURL,
			SHA256:        digest,
		}
	}
	return writeJSONAtomic(p, map[string]any{"schema": SelectedImageCacheSchema, "entries": entries})
}

// LoadUnifiedSnapshot verifies checksums and loads candidates from an immutable snapshot offline.
func LoadUnifiedSnapshot(root string, cfg config.AguConfig) ([]UnifiedCandidate, state.ContinuitySnapshot, map[string]any, error) {
	absRoot, _ := filepath.Abs(root)
	mBytes, err := os.ReadFile(filepath.Join(absRoot, "manifest.json"))
	if err != nil {
		return nil, state.ContinuitySnapshot{}, nil, err
	}
	var manifest snapshotManifest
	if err := json.Unmarshal(mBytes, &manifest); err != nil {
		return nil, state.ContinuitySnapshot{}, nil, err
	}
	if manifest.Schema != SnapshotSchema || manifest.Kind != SnapshotKind {
		return nil, state.ContinuitySnapshot{}, nil, fmt.Errorf("unsupported unified snapshot at %s", absRoot)
	}
	verifyRead := func(rel, expected string) ([]byte, error) {
		clean, err := safeRel(rel)
		if err != nil {
			return nil, err
		}
		b, err := os.ReadFile(filepath.Join(absRoot, clean))
		if err != nil {
			return nil, err
		}
		if sha256Hex(b) != expected {
			return nil, fmt.Errorf("snapshot checksum mismatch: %s", rel)
		}
		return b, nil
	}

	stBytes, err := verifyRead(manifest.StateInputFile, manifest.StateInputSHA256)
	if err != nil {
		return nil, state.ContinuitySnapshot{}, nil, err
	}
	var priorState state.ContinuitySnapshot
	if err := json.Unmarshal(stBytes, &priorState); err != nil {
		return nil, state.ContinuitySnapshot{}, nil, err
	}

	fBytes, err := verifyRead(manifest.FeedsFile, manifest.FeedsSHA256)
	if err != nil {
		return nil, state.ContinuitySnapshot{}, nil, err
	}
	var fPayload feedsPayload
	if err := json.Unmarshal(fBytes, &fPayload); err != nil {
		return nil, state.ContinuitySnapshot{}, nil, err
	}

	var kagiBatchID string
	var kagiBatchAt *time.Time
	var kagiStories []model.Story
	if manifest.KagiManifest != "" {
		if _, err := verifyRead(manifest.KagiManifest, manifest.KagiManifestSHA); err != nil {
			return nil, state.ContinuitySnapshot{}, nil, err
		}
		corpus, err := kagi.LoadSnapshot(filepath.Join(absRoot, "kagi"))
		if err != nil {
			return nil, state.ContinuitySnapshot{}, nil, err
		}
		kagiBatchID = corpus.BatchID
		t := corpus.CreatedAt
		kagiBatchAt = &t
		kagiStories = corpus.Stories
	}

	selectedImgs, err := loadSelectedFeedImageCache(absRoot)
	if err != nil {
		return nil, state.ContinuitySnapshot{}, nil, err
	}
	feedByID := map[string]config.FeedConfig{}
	for _, f := range cfg.Feeds {
		feedByID[f.ID] = f
	}

	var candidates []UnifiedCandidate
	for _, row := range fPayload.Items {
		it, err := deserializeItem(row, absRoot)
		if err != nil {
			return nil, state.ContinuitySnapshot{}, nil, err
		}
		skey := fmt.Sprintf("feed:%s:%s", it.SourceID, it.Key)
		if (it.Image == nil || len(it.Image.Data) == 0) && selectedImgs[skey] != nil {
			it.Image = selectedImgs[skey]
		}
		var fp *config.FeedConfig
		if f, ok := feedByID[it.SourceID]; ok {
			fc := f
			fp = &fc
		}
		candidates = append(candidates, feedItemToCandidate(it, fp, cfg.Edition.Language, kagiBatchAt, cfg.Edition.StrictLicensedText))
	}

	var localPlaces []string
	if cfg.Profile.City != "" {
		localPlaces = append(localPlaces, cfg.Profile.City)
	}
	if cfg.Profile.CountryRegion != "" {
		localPlaces = append(localPlaces, cfg.Profile.CountryRegion)
	}
	localPlaces = append(localPlaces, cfg.Profile.NearbyRegions...)

	for _, st := range kagiStories {
		if c, err := storyToCandidate(st, "kagi", cfg.Edition.Language, kagiBatchAt, cfg.Edition.StrictLicensedText, localPlaces); err == nil {
			candidates = append(candidates, c)
		}
	}

	capturedAt := time.Now().UTC()
	if t := parseISO(manifest.CreatedAt); t != nil {
		capturedAt = *t
	}
	if manifest.DiscoveryFile != "" {
		dBytes, err := verifyRead(manifest.DiscoveryFile, manifest.DiscoverySHA256)
		if err != nil {
			return nil, state.ContinuitySnapshot{}, nil, err
		}
		var dSnap discovery.Snapshot
		if err := json.Unmarshal(dBytes, &dSnap); err != nil {
			return nil, state.ContinuitySnapshot{}, nil, err
		}
		sigs, err := discovery.NormalizeSnapshot(dSnap)
		if err != nil {
			return nil, state.ContinuitySnapshot{}, nil, err
		}
		for _, sig := range sigs {
			st, err := render.StoryFromSignal(sig, capturedAt)
			if err != nil {
				continue
			}
			if !cfg.Edition.StrictLicensedText && strings.TrimSpace(sig.Text) != "" && len(st.ContentBlocks) == 0 {
				st.ContentBlocks = []model.StoryContentBlock{{Kind: "summary", Text: strings.TrimSpace(sig.Text)}}
			}
			if c, err := storyToCandidate(st, "research", cfg.Edition.Language, kagiBatchAt, cfg.Edition.StrictLicensedText, nil); err == nil {
				candidates = append(candidates, c)
			}
		}
	}

	var kagiAtStr any
	if kagiBatchAt != nil {
		kagiAtStr = kagiBatchAt.Format(time.RFC3339)
	}
	var kagiIDVal, kagiErrVal any
	if kagiBatchID != "" {
		kagiIDVal = kagiBatchID
	}
	if manifest.KagiError != "" {
		kagiErrVal = manifest.KagiError
	}
	meta := map[string]any{
		"snapshot_path":         absRoot,
		"captured_at":           capturedAt.Format(time.RFC3339),
		"kagi_batch_id":         kagiIDVal,
		"kagi_batch_created_at": kagiAtStr,
		"kagi_error":            kagiErrVal,
		"research_errors":       manifest.ResearchErrors,
		"feed_health":           fPayload.FeedHealth,
		"article_failures":      fPayload.ArticleFailures,
	}
	return candidates, priorState, meta, nil
}

// DeduplicateCandidates merges cross-provider duplicates via permutation-invariant Union-Find.
func DeduplicateCandidates(candidates []UnifiedCandidate, preferredLangs []string) ([]UnifiedCandidate, []map[string]any) {
	n := len(candidates)
	if n <= 1 {
		return append([]UnifiedCandidate(nil), candidates...), nil
	}
	prefNonEN := map[string]bool{}
	for _, l := range preferredLangs {
		if b := baseLang(l); b != "en" {
			prefNonEN[b] = true
		}
	}

	tokList := make([]map[string]struct{}, n)
	hasTS := make([]bool, n)
	tsList := make([]float64, n)
	byDOI := map[string][]int{}
	byURL := map[string][]int{}
	byTok := map[string][]int{}

	for i, c := range candidates {
		toks := text.TitleTokens(c.Title)
		tokList[i] = toks
		if c.PublishedAt != nil {
			hasTS[i] = true
			tsList[i] = float64(c.PublishedAt.Unix())
		}
		if c.DOI != "" {
			k := strings.ToLower(c.DOI)
			byDOI[k] = append(byDOI[k], i)
		}
		seenU := map[string]bool{}
		for _, raw := range append([]string{c.CanonicalURL}, c.SourceURLs...) {
			if u := text.DedupeURLKey(raw); u != "" && !seenU[u] {
				seenU[u] = true
				byURL[u] = append(byURL[u], i)
			}
		}
		if len(toks) >= 3 {
			for tok := range toks {
				byTok[tok] = append(byTok[tok], i)
			}
		}
	}

	parent := make([]int, n)
	for i := range parent {
		parent[i] = i
	}
	var find func(int) int
	find = func(x int) int {
		for parent[x] != x {
			parent[x] = parent[parent[x]]
			x = parent[x]
		}
		return x
	}
	union := func(a, b int) {
		ra, rb := find(a), find(b)
		if ra != rb {
			if ra < rb {
				parent[rb] = ra
			} else {
				parent[ra] = rb
			}
		}
	}
	for _, idxs := range byDOI {
		for _, o := range idxs[1:] {
			union(idxs[0], o)
		}
	}
	for _, idxs := range byURL {
		for _, o := range idxs[1:] {
			union(idxs[0], o)
		}
	}
	rawLeadToks := make([]map[string]struct{}, n)
	hasDigit := func(s string) bool {
		for i := 0; i < len(s); i++ {
			if s[i] >= '0' && s[i] <= '9' {
				return true
			}
		}
		return false
	}
	getRawLead := func(idx int) map[string]struct{} {
		if rawLeadToks[idx] != nil {
			return rawLeadToks[idx]
		}
		c := candidates[idx]
		words := strings.Fields(c.PlainText)
		if len(words) > 120 {
			words = words[:120]
		}
		set := map[string]struct{}{}
		for _, tok := range text.NormalizedTokens(c.Title + " " + strings.Join(words, " ")) {
			// Drop short function-word-length ASCII tokens while preserving numbers and CJK bigrams.
			if len(tok) >= 4 || hasDigit(tok) {
				set[tok] = struct{}{}
			}
		}
		rawLeadToks[idx] = set
		return set
	}

	// Lazily derive language-agnostic corpus stopwords per language (tokens appearing in >45%
	// of same-language candidates when >=6 candidates exist in that language).
	langCorpusStop := map[string]map[string]struct{}{}
	getCorpusStop := func(lang string) map[string]struct{} {
		if stop, ok := langCorpusStop[lang]; ok {
			return stop
		}
		var idxs []int
		for idx, c := range candidates {
			if baseLang(c.Language) == lang {
				idxs = append(idxs, idx)
			}
		}
		stop := map[string]struct{}{}
		if len(idxs) >= 6 {
			df := map[string]int{}
			for _, idx := range idxs {
				for tok := range getRawLead(idx) {
					df[tok]++
				}
			}
			maxDF := int(float64(len(idxs)) * 0.45)
			for tok, cnt := range df {
				if cnt > maxDF {
					stop[tok] = struct{}{}
				}
			}
		}
		langCorpusStop[lang] = stop
		return stop
	}

	filteredLead := make([]map[string]struct{}, n)
	getLead := func(idx int) map[string]struct{} {
		if filteredLead[idx] != nil {
			return filteredLead[idx]
		}
		raw := getRawLead(idx)
		stop := getCorpusStop(baseLang(candidates[idx].Language))
		if len(stop) == 0 {
			filteredLead[idx] = raw
			return raw
		}
		out := make(map[string]struct{}, len(raw))
		for tok := range raw {
			if _, drop := stop[tok]; !drop {
				out[tok] = struct{}{}
			}
		}
		filteredLead[idx] = out
		return out
	}

	for i, cToks := range tokList {
		if len(cToks) < 3 {
			continue
		}
		sharedCnt := map[int]int{}
		for tok := range cToks {
			for _, j := range byTok[tok] {
				if j > i {
					sharedCnt[j]++
				}
			}
		}
		for j, shared := range sharedCnt {
			if shared < 3 || find(i) == find(j) {
				continue
			}
			if hasTS[i] && hasTS[j] && math.Abs(tsList[i]-tsList[j]) > 48*3600 {
				continue
			}
			minLen := len(cToks)
			if len(tokList[j]) < minLen {
				minLen = len(tokList[j])
			}
			if text.TokenJaccard(cToks, tokList[j]) >= 0.60 || float64(shared)/float64(minLen) >= 0.75 {
				union(i, j)
				continue
			}
			// Language-agnostic second-stage lead-text check for cross-outlet rewrites of the
			// same event that share >=3 headline tokens within 36h in the same language.
			if baseLang(candidates[i].Language) != baseLang(candidates[j].Language) {
				continue
			}
			if hasTS[i] && hasTS[j] && math.Abs(tsList[i]-tsList[j]) > 36*3600 {
				continue
			}
			li, lj := getLead(i), getLead(j)
			minLead := len(li)
			if len(lj) < minLead {
				minLead = len(lj)
			}
			if minLead < 20 {
				continue
			}
			leadShared := 0
			for tok := range li {
				if _, ok := lj[tok]; ok {
					leadShared++
				}
			}
			if leadShared >= 16 && text.TokenJaccard(li, lj) >= 0.16 && float64(leadShared)/float64(minLead) >= 0.28 {
				union(i, j)
			}
		}
	}

	var order []int
	grouped := map[int][]UnifiedCandidate{}
	for i, c := range candidates {
		r := find(i)
		if _, ok := grouped[r]; !ok {
			order = append(order, r)
		}
		grouped[r] = append(grouped[r], c)
	}

	betterWinner := func(a, b UnifiedCandidate) bool {
		score := func(c UnifiedCandidate) (int, int, int, float64, string) {
			orig := 0
			if c.ProviderKind == "feed" && prefNonEN[baseLang(c.Language)] && c.EffectiveWords >= 25 {
				orig = 1
			}
			fresh := 0
			if c.ProviderKind == "feed" && c.FreshSinceKagiBatch && c.EffectiveWords >= 25 {
				fresh = 1
			}
			rich := c.EffectiveWords
			if rich > 500 {
				rich = 500
			}
			if c.Image != nil && len(c.Image.Data) > 0 {
				rich += 60
			}
			return orig, fresh, rich, c.BasePriority, c.StoryKey
		}
		a1, a2, a3, a4, a5 := score(a)
		b1, b2, b3, b4, b5 := score(b)
		if a1 != b1 {
			return a1 > b1
		}
		if a2 != b2 {
			return a2 > b2
		}
		if a3 != b3 {
			return a3 > b3
		}
		if a4 != b4 {
			return a4 > b4
		}
		return a5 > b5
	}

	var merged []UnifiedCandidate
	var notes []map[string]any
	for _, r := range order {
		g := grouped[r]
		if len(g) == 1 {
			merged = append(merged, g[0])
			continue
		}
		winner := g[0]
		for _, c := range g[1:] {
			if betterWinner(c, winner) {
				winner = c
			}
		}
		urlSet := map[string]bool{}
		provSet := map[string]bool{}
		freshAny := false
		doi := winner.DOI
		sortedByKey := append([]UnifiedCandidate(nil), g...)
		sort.Slice(sortedByKey, func(i, j int) bool { return sortedByKey[i].StoryKey < sortedByKey[j].StoryKey })
		for _, m := range sortedByKey {
			if m.CanonicalURL != "" {
				urlSet[m.CanonicalURL] = true
			}
			for _, u := range m.SourceURLs {
				if u != "" {
					urlSet[u] = true
				}
			}
			provSet[m.Provider] = true
			if m.FreshSinceKagiBatch {
				freshAny = true
			}
			if doi == "" && m.DOI != "" {
				doi = m.DOI
			}
		}
		var allURLs, allProvs []string
		for u := range urlSet {
			allURLs = append(allURLs, u)
		}
		for p := range provSet {
			allProvs = append(allProvs, p)
		}
		sort.Strings(allURLs)
		sort.Strings(allProvs)
		winner.SourceURLs = allURLs
		winner.MergedProviders = allProvs
		winner.FreshSinceKagiBatch = freshAny
		winner.DOI = doi
		merged = append(merged, winner)
		notes = append(notes, map[string]any{
			"kept_story_key":   winner.StoryKey,
			"kept_provider":    winner.Provider,
			"kept_language":    winner.Language,
			"merged_providers": allProvs,
			"title":            winner.Title,
		})
	}
	return merged, notes
}

func localCivicAdjustment(textIdx, titleIdx discovery.TextIndex, isLocal, localHit bool, profile config.ReaderProfile, hasSpec bool) (float64, bool) {
	usefulHit, titleUseful := false, false
	if (isLocal || localHit) && len(profile.LocalInformation.UsefulCategories) > 0 {
		for _, cat := range profile.LocalInformation.UsefulCategories {
			vocab, ok := localUsefulCategoryTerms[cat]
			if !ok {
				vocab = []string{strings.ReplaceAll(cat, "_", " ")}
			}
			if discovery.HasTermIndexed(titleIdx, vocab) {
				usefulHit = true
				titleUseful = true
				break
			}
			if discovery.HasTermIndexed(textIdx, vocab) {
				usefulHit = true
			}
		}
	}
	polWeight, hasPolKey := profile.BroadInterests["politics_government"]
	noPolitics := hasPolKey && polWeight == 0 && !hasSpec
	partisanTitle := discovery.HasTermIndexed(titleIdx, partisanPoliticsTerms)
	if noPolitics && partisanTitle && !titleUseful {
		return -1.6, false
	}
	adj := 0.0
	if titleUseful {
		adj = 1.8
	} else if usefulHit {
		adj = 0.6
	}
	if noPolitics && !usefulHit && (partisanTitle || discovery.HasTermIndexed(textIdx, partisanPoliticsTerms)) {
		adj -= 1.6
	}
	return math.Round(adj*1000) / 1000, usefulHit
}

func profileBoost(c UnifiedCandidate, profile config.ReaderProfile) (float64, []string) {
	full := c.Title + " " + c.PlainText
	textIdx := discovery.NewTextIndex(full)
	titleIdx := discovery.NewTextIndex(c.Title)

	type contrib struct {
		score  float64
		topic  string
		isSpec bool
	}
	var contribs []contrib
	seen := map[string]bool{}
	specTable := profile.SpecificInterests
	if len(specTable) == 0 {
		specTable = profile.Interests
	}
	eval := func(isSpec bool, table map[string]int, mult float64) {
		for topic, w := range table {
			if w <= 0 || seen[topic] {
				continue
			}
			if !discovery.ProfileTopicMatches(full, topic, c.Title, &textIdx, &titleIdx) {
				continue
			}
			if ctxTerms := profile.ContextualInterests[topic]; len(ctxTerms) > 0 && !discovery.HasTermIndexed(textIdx, ctxTerms) {
				continue
			}
			if topic == "artificial_intelligence" && !render.HasAIMechanism(full, c.Title) {
				continue
			}
			seen[topic] = true
			bonus := 0.9
			if discovery.HasTermIndexed(titleIdx, discovery.Terms(topic)) {
				bonus = 1.35
			}
			contribs = append(contribs, contrib{
				score:  math.Round(float64(w)*mult*bonus*1000) / 1000,
				topic:  topic,
				isSpec: isSpec,
			})
		}
	}
	eval(true, specTable, 1.0)
	eval(false, profile.BroadInterests, 0.45)

	sort.Slice(contribs, func(i, j int) bool {
		if contribs[i].score != contribs[j].score {
			return contribs[i].score > contribs[j].score
		}
		return contribs[i].topic < contribs[j].topic
	})
	var matched []string
	hasSpec := false
	topScore := 0.0
	for i, row := range contribs {
		matched = append(matched, row.topic)
		if row.isSpec {
			hasSpec = true
		}
		if i < 3 {
			w := 1.0
			if i == 1 {
				w = 0.5
			} else if i == 2 {
				w = 0.25
			}
			topScore += row.score * w
		}
	}

	isNonEN := baseLang(c.Language) != "en"
	feedTagBonus := 0.0
	if len(c.Topics) > 0 {
		if isNonEN && len(contribs) == 0 {
			bestTag := 0.0
			for _, topic := range c.Topics {
				if w := specTable[topic]; w > 0 {
					v := math.Min(2.4, float64(w)*0.8)
					if v > bestTag {
						bestTag = v
					}
					if !seen[topic] {
						matched = append(matched, topic)
						seen[topic] = true
						hasSpec = true
					}
				} else if w := profile.BroadInterests[topic]; w > 0 {
					v := math.Min(1.2, float64(w)*0.4)
					if v > bestTag {
						bestTag = v
					}
					if !seen[topic] {
						matched = append(matched, topic)
						seen[topic] = true
					}
				}
			}
			feedTagBonus = bestTag
		} else if len(contribs) > 0 {
			sum := 0.0
			for _, t := range c.Topics {
				if specTable[t] > 0 {
					sum += 0.15
				} else if profile.BroadInterests[t] > 0 {
					sum += 0.08
				}
			}
			feedTagBonus = math.Min(0.30, sum)
		}
	}

	var places []string
	if profile.City != "" {
		places = append(places, profile.City)
	}
	if profile.CountryRegion != "" {
		places = append(places, profile.CountryRegion)
	}
	places = append(places, profile.NearbyRegions...)
	localAllowed := profile.LocalInformation.Policy != "none" && profile.LocalInformation.Appetite > 0
	localHit := localAllowed && ((len(places) > 0 && discovery.HasTermIndexed(textIdx, places)) || (c.IsLocal && isNonEN))
	localScore := 0.0
	if localHit {
		localScore = 1.05 * float64(profile.LocalInformation.Appetite)
		matched = append(matched, "local_place")
	}

	civicAdj, usefulHit := localCivicAdjustment(textIdx, titleIdx, c.IsLocal, localHit, profile, hasSpec)
	if usefulHit {
		found := false
		for _, m := range matched {
			if m == "local_useful" {
				found = true
				break
			}
		}
		if !found {
			matched = append(matched, "local_useful")
		}
	}
	return math.Round(math.Max(0.0, topScore+feedTagBonus+localScore+civicAdj)*1000) / 1000, matched
}

func isLinkListDump(bodyXHTML string) bool {
	if bodyXHTML == "" {
		return false
	}
	lis := len(listItemTagRE.FindAllStringIndex(bodyXHTML, -1))
	if lis < 15 {
		return false
	}
	ps := len(paraTagRE.FindAllStringIndex(bodyXHTML, -1))
	return float64(lis)/float64(lis+ps) >= 0.65
}

func scoreCandidate(c UnifiedCandidate, profile config.ReaderProfile, now time.Time) (bool, float64, string, []string) {
	if c.ProviderKind == "feed" {
		if c.EffectiveWords < 12 {
			return false, 0, "headline_only_thin_entry", nil
		}
		if podcastEpisodeRE.MatchString(c.Title) {
			return false, 0, "audio_podcast_episode", nil
		}
		if isLinkListDump(c.BodyXHTML) {
			return false, 0, "link_list_or_show_notes", nil
		}
	}
	var recency float64
	if c.ProviderKind == "research" {
		if c.PublishedAt != nil {
			ageD := math.Max(0, now.Sub(*c.PublishedAt).Hours()/24.0)
			switch {
			case ageD <= 7:
				recency = 1.4
			case ageD <= 21:
				recency = 0.9
			case ageD <= 60:
				recency = 0.3
			default:
				recency = -0.8
			}
		}
	} else if c.PublishedAt != nil {
		ageH := math.Max(0, now.Sub(*c.PublishedAt).Hours())
		switch {
		case ageH <= 12:
			recency = 1.2
		case ageH <= 24:
			recency = 0.8
		case ageH <= 48:
			recency = 0.4
		default:
			recency = 0.1
		}
	} else {
		recency = 0.15
	}

	if c.ProviderKind == "feed" {
		boost, matched := profileBoost(c, profile)
		priBonus := math.Min(math.Max(c.BasePriority, 0), 3.0) * 0.45
		w := c.EffectiveWords
		lengthAdj := 0.0
		switch {
		case w >= 180:
			lengthAdj = 0.7
		case w >= 100:
			lengthAdj = 0.2
		case c.IsLocal:
			if w < 40 {
				lengthAdj = -0.6
			}
		case baseLang(c.Language) == "en":
			if w < 65 {
				lengthAdj = -3.5
			} else {
				lengthAdj = -2.2
			}
		default:
			if w < 40 {
				lengthAdj = -1.0
			}
		}
		if len(matched) > 0 {
			freshBonus := 0.0
			reason := "direct_feed_matched"
			if c.FreshSinceKagiBatch {
				freshBonus = 0.45
				reason = "fresh_since_kagi_batch"
			}
			sc := 2.6 + boost + priBonus + recency + lengthAdj + freshBonus
			return true, math.Round(sc*1000) / 1000, reason, matched
		}
		sc := math.Max(0.5, 1.5+priBonus+recency*0.5+lengthAdj)
		return true, math.Round(sc*1000) / 1000, "direct_feed_unmatched", matched
	}

	if c.ProviderKind == "kagi" && c.RawStory != nil {
		rel := render.ProfileRelevance(*c.RawStory, profile)
		info := render.EditorialInformationValue(*c.RawStory)
		var matched []string
		hasSpec := false
		for _, m := range rel.MatchedInterests {
			matched = append(matched, m.Interest)
			if m.Level == "specific" {
				hasSpec = true
			}
		}
		localHit := rel.LocalQualifies || (c.IsLocal && profile.LocalInformation.Policy != "none" && profile.LocalInformation.Appetite > 0)
		civicAdj, usefulHit := localCivicAdjustment(
			discovery.NewTextIndex(c.Title+" "+c.PlainText),
			discovery.NewTextIndex(c.Title),
			c.IsLocal, localHit, profile, hasSpec,
		)
		if usefulHit {
			matched = append(matched, "local_useful")
		}
		if rel.Passed || localHit {
			infoBonus := 0.0
			if info.Level == "substantial" {
				infoBonus = 1.4
			} else if info.Level == "supported" {
				infoBonus = 0.7
			}
			baseRel := rel.Score
			reason := rel.Reason
			if !rel.Passed {
				baseRel = math.Round(1.05*float64(profile.LocalInformation.Appetite)*1000) / 1000
				reason = "matches configured local area"
			}
			sc := math.Max(1.0, 2.8+baseRel+civicAdj+infoBonus+c.BasePriority*0.5+recency*0.6)
			return true, math.Round(sc*1000) / 1000, reason, matched
		}
		if profile.WorldNewsAppetite > 0 && (info.Level == "substantial" || info.Level == "supported") {
			infoBonus := 0.2
			if info.Level == "substantial" {
				infoBonus = 0.6
			}
			sc := math.Max(1.0, 2.4+float64(profile.WorldNewsAppetite)*1.1+infoBonus+c.BasePriority*0.5+recency*0.4+math.Min(0.0, civicAdj))
			return true, math.Round(sc*1000) / 1000, "world_news_digest", []string{"world"}
		}
		return false, 0, rel.Reason, matched
	}

	if c.RawStory != nil {
		rel := render.ProfileRelevance(*c.RawStory, profile)
		info := render.EditorialInformationValue(*c.RawStory)
		var matched []string
		for _, m := range rel.MatchedInterests {
			matched = append(matched, m.Interest)
		}
		if rel.Passed {
			infoBonus := 0.0
			if info.Level == "substantial" {
				infoBonus = 1.2
			} else if info.Level == "supported" {
				infoBonus = 0.5
			}
			lenBonus := 0.0
			if c.EffectiveWords >= 80 {
				lenBonus = 0.5
			}
			sc := 2.8 + rel.Score + infoBonus + recency*0.6 + lenBonus
			return true, math.Round(sc*1000) / 1000, rel.Reason, matched
		}
	}
	boost, matched := profileBoost(c, profile)
	if boost > 0 {
		return true, math.Round((2.5+boost+recency*0.4)*1000) / 1000, "profile_topic_match", matched
	}
	return false, 0, "no_profile_interest_match", nil
}

// ComposeUnified filters, deduplicates, scores, and organically packs candidates into a finite Edition.
func ComposeUnified(
	candidates []UnifiedCandidate,
	cfg config.AguConfig,
	priorState state.ContinuitySnapshot,
	now time.Time,
	issueDate string,
) (model.Edition, []state.LedgerStory, []map[string]any, []map[string]any, int) {
	allowedLangs := map[string]bool{}
	for _, l := range cfg.Edition.Languages {
		allowedLangs[baseLang(l)] = true
	}
	for _, l := range cfg.Profile.Languages {
		allowedLangs[baseLang(l)] = true
	}

	deduped, mergeNotes := DeduplicateCandidates(candidates, cfg.Edition.Languages)

	type evalRow struct {
		score float64
		cand  UnifiedCandidate
		dec   map[string]any
	}
	var evaluated []evalRow
	decisions := make([]map[string]any, 0, len(deduped))

	type foldedExcl struct {
		raw    string
		folded string
	}
	exclusions := make([]foldedExcl, 0, len(cfg.Profile.Exclusions))
	for _, term := range cfg.Profile.Exclusions {
		if f := strings.ToLower(strings.TrimSpace(term)); f != "" {
			exclusions = append(exclusions, foldedExcl{raw: term, folded: f})
		}
	}

	for _, c := range deduped {
		dec := map[string]any{
			"story_key":              c.StoryKey,
			"title":                  c.Title,
			"provider":               c.Provider,
			"merged_providers":       c.MergedProviders,
			"language":               c.Language,
			"section":                c.Section,
			"reading_seconds":        c.ReadingSeconds,
			"effective_words":        c.EffectiveWords,
			"fresh_since_kagi_batch": c.FreshSinceKagiBatch,
			"selected":               false,
			"continuity":             "new",
		}
		decisions = append(decisions, dec)

		contentLower := strings.ToLower(c.Title + " " + c.PlainText)
		excluded := ""
		for _, ex := range exclusions {
			if text.MatchesExclusionTermFolded(ex.folded, contentLower) {
				excluded = ex.raw
				break
			}
		}
		if excluded != "" {
			dec["status"] = "excluded"
			dec["reason"] = "matched exclusion: " + excluded
			continue
		}
		if c.ProviderKind != "feed" && len(allowedLangs) > 0 && !allowedLangs[baseLang(c.Language)] {
			dec["status"] = "filtered_language"
			dec["reason"] = fmt.Sprintf("language %s not in configured languages", c.Language)
			continue
		}

		working := c
		if pk, priorRow, matchReason, ok := state.MatchPriorStory(priorState, c.StoryKey, c.CanonicalURL, c.DOI, c.SourceURLs, c.Title, now, 7); ok {
			newClaims := text.NewUpdateClaims(c.UpdateClaims, priorRow.UpdateClaims)
			changed := c.ContentHash != priorRow.ContentHash && c.EffectiveWords >= 40 && len(newClaims) > 0
			if len(newClaims) == 0 && !changed {
				dec["status"] = "suppressed_repeat"
				dec["continuity"] = "repeat"
				dec["prior_story_key"] = pk
				dec["reason"] = fmt.Sprintf("already published (%s)", matchReason)
				continue
			}
			updSecs := text.EstimateReadingSeconds("Update "+c.Title+" "+c.PlainText, 200, 450)
			if c.ReadingSeconds > updSecs {
				updSecs = c.ReadingSeconds
			}
			dec["continuity"] = "material_update"
			dec["prior_story_key"] = pk
			dec["reading_seconds"] = updSecs
			working.StoryKey = pk
			working.BodyXHTML = `<p class="editorial-label">Update</p>` + c.BodyXHTML
			working.ReadingSeconds = updSecs
		}

		admitted, sc, reason, matched := scoreCandidate(working, cfg.Profile, now)
		dec["score"] = sc
		dec["matched_topics"] = matched
		dec["reason"] = reason
		if admitted {
			dec["status"] = "eligible"
			evaluated = append(evaluated, evalRow{score: sc, cand: working, dec: dec})
		} else {
			dec["status"] = "filtered_relevance"
		}
	}

	sort.Slice(evaluated, func(i, j int) bool {
		if evaluated[i].score != evaluated[j].score {
			return evaluated[i].score > evaluated[j].score
		}
		var ti, tj int64
		if evaluated[i].cand.PublishedAt != nil {
			ti = evaluated[i].cand.PublishedAt.Unix()
		}
		if evaluated[j].cand.PublishedAt != nil {
			tj = evaluated[j].cand.PublishedAt.Unix()
		}
		if ti != tj {
			return ti > tj
		}
		return evaluated[i].cand.StoryKey < evaluated[j].cand.StoryKey
	})

	targetSecs := cfg.Edition.TargetMinutes * 60
	maxSecs := cfg.Edition.MaximumMinutes * 60
	articleCap := cfg.Edition.MaxArticleSeconds
	if articleCap <= 0 {
		cap35 := int(float64(targetSecs) * 0.35)
		if cap35 < 180 {
			cap35 = 180
		}
		if cap35 > maxSecs {
			cap35 = maxSecs
		}
		articleCap = cap35
	}
	resProviders := map[string]bool{}
	hasSubstantive := false
	for _, r := range evaluated {
		if r.cand.ProviderKind == "research" {
			resProviders[r.cand.SourceID] = true
		}
		if r.score >= pass1MinScore {
			hasSubstantive = true
		}
	}
	resCap := cfg.Edition.MaxPerFeed
	if len(resProviders) >= 2 {
		resCap = 1
	}

	usedSecs := 0
	feedCounts := map[string]int{}
	resCounts := map[string]int{}
	secCounts := map[string]int{}
	selectedKeys := map[string]bool{}
	var selected []evalRow

	for _, r := range evaluated {
		c := r.cand
		if selectedKeys[c.StoryKey] {
			continue
		}
		if c.ReadingSeconds > articleCap {
			r.dec["status"] = "too_long"
			r.dec["reason"] = fmt.Sprintf("exceeds single-article morning cap (%ds)", articleCap)
			continue
		}
		if hasSubstantive && r.score < 4.5 {
			r.dec["status"] = "filtered_low_score"
			r.dec["reason"] = "below edition quality floor (underfill preferred over filler)"
			continue
		}
		if c.ProviderKind == "feed" && feedCounts[c.SourceID] >= cfg.Edition.MaxPerFeed {
			r.dec["status"] = "capped_feed"
			r.dec["reason"] = fmt.Sprintf("reached max_per_feed (%d)", cfg.Edition.MaxPerFeed)
			continue
		}
		if c.ProviderKind == "research" && resCounts[c.SourceID] >= resCap {
			r.dec["status"] = "capped_provider"
			r.dec["reason"] = fmt.Sprintf("reached research provider diversity cap (%d)", resCap)
			continue
		}
		if secCounts[c.Section] >= cfg.Edition.MaxPerSection {
			r.dec["status"] = "capped_section"
			r.dec["reason"] = fmt.Sprintf("reached max_per_section (%d)", cfg.Edition.MaxPerSection)
			continue
		}
		if usedSecs+c.ReadingSeconds > maxSecs {
			r.dec["status"] = "over_budget"
			r.dec["reason"] = "exceeds maximum reading-time budget"
			continue
		}
		if usedSecs >= targetSecs && r.score < 6.5 {
			r.dec["status"] = "budget_full"
			r.dec["reason"] = "target reading-time budget reached"
			continue
		}
		usedSecs += c.ReadingSeconds
		selectedKeys[c.StoryKey] = true
		if c.ProviderKind == "feed" {
			feedCounts[c.SourceID]++
		} else if c.ProviderKind == "research" {
			resCounts[c.SourceID]++
		}
		secCounts[c.Section]++
		r.dec["selected"] = true
		r.dec["status"] = "selected"
		selected = append(selected, r)
	}

	sectionBest := map[string]float64{}
	for _, r := range selected {
		if cur, ok := sectionBest[r.cand.Section]; !ok || r.score > cur {
			sectionBest[r.cand.Section] = r.score
		}
	}
	prioritizeLocal := cfg.Profile.LocalInformation.Policy != "none" && cfg.Profile.LocalInformation.Appetite >= 2
	sort.Slice(selected, func(i, j int) bool {
		ci, cj := selected[i].cand, selected[j].cand
		li := 1
		if prioritizeLocal && strings.EqualFold(ci.Section, "local") && sectionBest[ci.Section] >= 5.0 {
			li = 0
		}
		lj := 1
		if prioritizeLocal && strings.EqualFold(cj.Section, "local") && sectionBest[cj.Section] >= 5.0 {
			lj = 0
		}
		if li != lj {
			return li < lj
		}
		if sectionBest[ci.Section] != sectionBest[cj.Section] {
			return sectionBest[ci.Section] > sectionBest[cj.Section]
		}
		si, sj := strings.ToLower(ci.Section), strings.ToLower(cj.Section)
		if si != sj {
			return si < sj
		}
		if selected[i].score != selected[j].score {
			return selected[i].score > selected[j].score
		}
		return ci.StoryKey < cj.StoryKey
	})

	items := make([]model.Item, 0, len(selected))
	ledger := make([]state.LedgerStory, 0, len(selected))
	type idItem struct {
		K string `json:"k"`
		L string `json:"l"`
		S string `json:"s"`
		B string `json:"b"`
	}
	idItems := make([]idItem, 0, len(selected))

	for _, r := range selected {
		c := r.cand
		mins := (c.ReadingSeconds + 30) / 60
		if mins < 1 {
			mins = 1
		}
		items = append(items, model.Item{
			Key:                     c.StoryKey,
			SourceID:                c.SourceID,
			SourceName:              c.SourceName,
			SourcePriority:          int(math.Round(c.BasePriority)),
			SourceItemID:            c.StoryKey,
			CanonicalURL:            c.CanonicalURL,
			Title:                   c.Title,
			PublishedAt:             c.PublishedAt,
			FirstSeenAt:             now.UTC(),
			BodyXHTML:               c.BodyXHTML,
			HasFullFeedContent:      c.ProviderKind == "feed",
			EstimatedReadingMinutes: mins,
			Image:                   c.Image,
			Section:                 c.Section,
			NavigationTitle:         render.NavigationTitle(c.Title),
			PublicationDateDisplay:  c.PublicationDateDisplay,
			Language:                c.Language,
		})
		pubStr := ""
		if c.PublishedAt != nil {
			pubStr = c.PublishedAt.UTC().Format(time.RFC3339)
		}
		contStr, _ := r.dec["continuity"].(string)
		ledger = append(ledger, state.LedgerStory{
			StoryKey:            c.StoryKey,
			CanonicalURL:        c.CanonicalURL,
			DOI:                 c.DOI,
			Title:               c.Title,
			Language:            c.Language,
			Provider:            c.Provider,
			Section:             c.Section,
			PublishedAt:         pubStr,
			ReadingSeconds:      c.ReadingSeconds,
			UpdateClaims:        c.UpdateClaims,
			SourceURLs:          c.SourceURLs,
			ContentHash:         c.ContentHash,
			FreshSinceKagiBatch: c.FreshSinceKagiBatch,
			Continuity:          contStr,
			HasImage:            c.Image != nil && len(c.Image.Data) > 0,
		})
		idItems = append(idItems, idItem{K: c.StoryKey, L: c.Language, S: c.Section, B: c.BodyXHTML})
	}
	idRaw, _ := json.Marshal(map[string]any{"issue_date": issueDate, "profile": cfg.ProfileName, "items": idItems})
	edID := "urn:sha256:" + sha256Hex(idRaw)
	edition := model.Edition{
		ID:                   edID,
		ProfileName:          cfg.ProfileName,
		GeneratedAt:          now.UTC(),
		PublicationDate:      issueDate,
		TargetReadingMinutes: cfg.Edition.TargetMinutes,
		Items:                items,
		ReadingTimeSeconds:   usedSecs,
	}
	return edition, ledger, decisions, mergeNotes, usedSecs
}

func defaultSnapshotDir(parent string, now time.Time) string {
	base := filepath.Join(parent, "snapshot")
	if _, err := os.Stat(base); os.IsNotExist(err) {
		return base
	}
	stamp := now.UTC().Format("150405")
	cand := filepath.Join(parent, "snapshot-"+stamp)
	for n := 1; ; n++ {
		if _, err := os.Stat(cand); os.IsNotExist(err) {
			return cand
		}
		cand = filepath.Join(parent, fmt.Sprintf("snapshot-%s-%d", stamp, n))
	}
}

func defaultEPUBFilename(title, issueDate string) string {
	sl := strings.Trim(slugCleanRE.ReplaceAllString(strings.ToLower(title), "-"), "-")
	if sl == "" {
		sl = "agu"
	}
	return fmt.Sprintf("%s-%s.epub", sl, issueDate)
}

func fetchMissingSelectedImages(ctx context.Context, targetSnapshot string, candidates []UnifiedCandidate, decisions []map[string]any, cfg config.AguConfig, now time.Time) map[string]*model.ArticleImage {
	selKeys := map[string]bool{}
	for _, d := range decisions {
		if sel, _ := d["selected"].(bool); sel {
			if k, _ := d["story_key"].(string); k != "" {
				selKeys[k] = true
			}
		}
	}
	client := netguard.NewPublicClient(
		time.Duration(cfg.Edition.ConnectTimeoutSeconds*float64(time.Second)),
		time.Duration(cfg.Edition.ReadTimeoutSeconds*float64(time.Second)),
		false,
	)

	var kagiToFetch []model.Story
	existingHrefs := map[string]struct{}{}
	feedByID := map[string]config.FeedConfig{}
	for _, f := range cfg.Feeds {
		feedByID[f.ID] = f
	}
	var missingFeeds []model.Item
	for _, c := range candidates {
		if !selKeys[c.StoryKey] {
			continue
		}
		if c.Image != nil && len(c.Image.Data) > 0 {
			existingHrefs[c.Image.Href()] = struct{}{}
			continue
		}
		if c.ProviderKind == "kagi" && c.RawStory != nil && len(c.RawStory.ImageCandidates) > 0 {
			kagiToFetch = append(kagiToFetch, *c.RawStory)
		} else if c.ProviderKind == "feed" && c.CanonicalURL != "" {
			if _, ok := feedByID[c.SourceID]; ok {
				missingFeeds = append(missingFeeds, model.Item{
					Key:          c.StoryKey,
					SourceID:     c.SourceID,
					SourceName:   c.SourceName,
					CanonicalURL: c.CanonicalURL,
					Title:        c.Title,
					PublishedAt:  c.PublishedAt,
					FirstSeenAt:  now,
					BodyXHTML:    c.BodyXHTML,
				})
			}
		}
	}

	out := map[string]*model.ArticleImage{}
	kagiDir := filepath.Join(targetSnapshot, "kagi")
	if len(kagiToFetch) > 0 {
		if _, err := os.Stat(filepath.Join(kagiDir, "manifest.json")); err == nil {
			if err := kagi.CaptureSelectedImages(ctx, client, kagiDir, kagiToFetch); err == nil {
				if attached, err := kagi.AttachCachedImages(kagiDir, kagiToFetch); err == nil {
					for _, s := range attached {
						for i := range s.ImageCandidates {
							if len(s.ImageCandidates[i].Data) > 0 {
								cp := s.ImageCandidates[i]
								out[s.ID] = &cp
								break
							}
						}
					}
				}
			}
		}
	}
	if len(missingFeeds) > 0 {
		if fetched := images.EmbedSelectedFeedImages(ctx, client, missingFeeds, feedByID, cfg.Edition, existingHrefs); len(fetched) > 0 {
			if saveSelectedFeedImages(targetSnapshot, fetched) == nil {
				for skey, img := range fetched {
					if img != nil && len(img.Data) > 0 {
						out[skey] = img
					}
				}
			}
		}
	}
	return out
}

func applyFetchedCandidateImages(candidates []UnifiedCandidate, fetched map[string]*model.ArticleImage) bool {
	if len(fetched) == 0 {
		return false
	}
	costChanged := false
	for i := range candidates {
		img, ok := fetched[candidates[i].StoryKey]
		if !ok || img == nil || len(img.Data) == 0 {
			continue
		}
		previousCost := candidates[i].ReadingSeconds
		candidates[i].Image = img
		if candidates[i].ProviderKind == "feed" {
			candidates[i].ReadingSeconds = text.EstimateReadingSeconds(
				fmt.Sprintf("%s %s %s %s %s Read original",
					candidates[i].Title, candidates[i].SourceName, candidates[i].PublicationDateDisplay, candidates[i].PlainText, img.Caption),
				200, 450,
			)
		} else if candidates[i].RawStory != nil {
			stCopy := *candidates[i].RawStory
			cands := make([]model.ArticleImage, len(stCopy.ImageCandidates))
			copy(cands, stCopy.ImageCandidates)
			matched := false
			for j := range cands {
				if cands[j].SourceURL == img.SourceURL {
					cands[j] = *img
					matched = true
					break
				}
			}
			if !matched {
				cands = append([]model.ArticleImage{*img}, cands...)
			}
			stCopy.ImageCandidates = cands
			candidates[i].RawStory = &stCopy
			if cost, _, err := render.RenderedStoryCost(stCopy, candidates[i].SourceName); err == nil {
				candidates[i].ReadingSeconds = cost
			}
		}
		if candidates[i].ReadingSeconds != previousCost {
			costChanged = true
		}
	}
	return costChanged
}

// BuildEdition captures live sources, builds the EPUB, commits SQLite state, and optionally publishes to Kobo.
func BuildEdition(ctx context.Context, cfg config.AguConfig, opts BuildOptions) (map[string]any, error) {
	now := time.Now().UTC()
	if opts.AsOf != nil {
		now = opts.AsOf.UTC()
	}
	loc := loadLocationOrUTC(cfg.Edition.Timezone)
	issueDate := now.In(loc).Format("2006-01-02")
	edCfg := cfg.Edition
	if opts.Review {
		edCfg.Title = edCfg.Title + " (Review)"
	}
	targetEPUB := opts.OutputPath
	if targetEPUB == "" {
		targetEPUB = filepath.Join(cfg.Edition.OutputDir, issueDate, defaultEPUBFilename(edCfg.Title, issueDate))
	}
	targetSnap := opts.SnapshotDir
	if targetSnap == "" {
		targetSnap = defaultSnapshotDir(filepath.Dir(targetEPUB), now)
	}

	st, err := state.Open(cfg.Edition.StateDB)
	if err != nil {
		return nil, err
	}
	defer st.Close()

	if opts.IfMissing && !opts.Review {
		if existing, ok, err := st.EditionForDate(issueDate); err == nil && ok {
			return map[string]any{
				"skipped":         true,
				"reason":          "edition already recorded for issue_date",
				"issue_date":      issueDate,
				"edition_id":      existing["edition_id"],
				"epub_path":       existing["epub_path"],
				"story_count":     existing["story_count"],
				"reading_seconds": existing["reading_seconds"],
				"state_written":   false,
			}, nil
		}
	}

	if _, err := CaptureUnifiedSnapshot(ctx, cfg, targetSnap, st, &now, !opts.Review); err != nil {
		return nil, err
	}
	candidates, priorState, meta, err := LoadUnifiedSnapshot(targetSnap, cfg)
	if err != nil {
		return nil, err
	}
	edition, ledger, decisions, mergeNotes, usedSecs := ComposeUnified(candidates, cfg, priorState, now, issueDate)
	if cfg.Edition.FetchImages && len(edition.Items) > 0 {
		fetched := fetchMissingSelectedImages(ctx, targetSnap, candidates, decisions, cfg, now)
		// Only a changed caption cost can require a new selection to fit the budget.
		if applyFetchedCandidateImages(candidates, fetched) {
			edition, ledger, decisions, mergeNotes, usedSecs = ComposeUnified(candidates, cfg, priorState, now, issueDate)
		} else {
			for i, item := range edition.Items {
				if img := fetched[item.Key]; img != nil {
					edition.Items[i].Image = img
					ledger[i].HasImage = true
				}
			}
		}
	}
	if _, err := epub.BuildEPUB(edition, edCfg, targetEPUB); err != nil {
		return nil, err
	}
	epubBytes, err := os.ReadFile(targetEPUB)
	if err != nil {
		return nil, err
	}
	epubSHA := sha256Hex(epubBytes)

	if !opts.Review {
		kID, _ := meta["kagi_batch_id"].(string)
		kAt, _ := meta["kagi_batch_created_at"].(string)
		if err := st.RecordEdition(edition.ID, issueDate, now, edCfg.Title, targetEPUB, epubSHA, targetSnap, usedSecs, ledger, kID, kAt); err != nil {
			return nil, err
		}
	}

	var koboRec map[string]any
	koboDir := opts.PublishKobo
	if koboDir == "" {
		koboDir = cfg.KoboStateDir
	}
	if !opts.Review && !opts.NoKobo && koboDir != "" && opts.Publisher != nil {
		slug := strings.Trim(slugCleanRE.ReplaceAllString(strings.ToLower(cfg.ProfileName), "-"), "-")
		if slug == "" {
			slug = "default"
		}
		rec, err := opts.Publisher(koboDir, targetEPUB, slug, issueDate, cfg.KoboKeepLatest)
		if err != nil {
			return nil, err
		}
		koboRec = rec
	}

	var emailRec, folderRec map[string]any
	if !opts.Review && cfg.Folder.Enabled && opts.FolderDeliverer != nil {
		rec, err := opts.FolderDeliverer(cfg.Folder, targetEPUB, issueDate)
		if err != nil {
			folderRec = map[string]any{"exported": false, "error": err.Error()}
		} else {
			folderRec = rec
		}
	}
	if !opts.Review && cfg.Email.Enabled && opts.EmailDeliverer != nil {
		rec, err := opts.EmailDeliverer(cfg.Email, targetEPUB, issueDate, edCfg.Title)
		if err != nil {
			emailRec = map[string]any{"sent": false, "error": err.Error()}
		} else {
			emailRec = rec
		}
	}

	report := buildReport(edition, targetEPUB, epubSHA, meta, ledger, decisions, mergeNotes, usedSecs, cfg, false, opts.Review, koboRec)
	if folderRec != nil {
		report["folder_delivery"] = folderRec
	}
	if emailRec != nil {
		report["email_delivery"] = emailRec
	}
	_ = writeJSONAtomic(filepath.Join(filepath.Dir(targetEPUB), "diagnostics.json"), report)
	return report, nil
}

// ReplayEdition deterministically rebuilds an EPUB from an immutable snapshot with zero network or DB writes.
func ReplayEdition(cfg config.AguConfig, snapshotDir, outputPath string) (map[string]any, error) {
	candidates, priorState, meta, err := LoadUnifiedSnapshot(snapshotDir, cfg)
	if err != nil {
		return nil, err
	}
	now := time.Now().UTC()
	if s, _ := meta["captured_at"].(string); s != "" {
		if t := parseISO(s); t != nil {
			now = *t
		}
	}
	loc := loadLocationOrUTC(cfg.Edition.Timezone)
	issueDate := now.In(loc).Format("2006-01-02")
	targetEPUB := outputPath
	if targetEPUB == "" {
		targetEPUB = filepath.Join(filepath.Dir(snapshotDir), "replay-"+defaultEPUBFilename(cfg.Edition.Title, issueDate))
	}
	edition, ledger, decisions, mergeNotes, usedSecs := ComposeUnified(candidates, cfg, priorState, now, issueDate)
	if _, err := epub.BuildEPUB(edition, cfg.Edition, targetEPUB); err != nil {
		return nil, err
	}
	epubBytes, err := os.ReadFile(targetEPUB)
	if err != nil {
		return nil, err
	}
	epubSHA := sha256Hex(epubBytes)
	report := buildReport(edition, targetEPUB, epubSHA, meta, ledger, decisions, mergeNotes, usedSecs, cfg, true, true, nil)
	_ = writeJSONAtomic(filepath.Join(filepath.Dir(targetEPUB), "replay-diagnostics.json"), report)
	return report, nil
}

func buildReport(
	edition model.Edition, epubPath, epubSHA string, meta map[string]any,
	ledger []state.LedgerStory, decisions []map[string]any, mergeNotes []map[string]any,
	usedSecs int, cfg config.AguConfig, replay, review bool, koboRec map[string]any,
) map[string]any {
	absEPUB, _ := filepath.Abs(epubPath)
	absDB, _ := filepath.Abs(cfg.Edition.StateDB)
	langs := map[string]int{}
	provs := map[string]int{}
	freshCnt := 0
	selectedSummary := make([]map[string]any, 0, len(ledger))
	for _, s := range ledger {
		langs[s.Language]++
		provs[s.Provider]++
		if s.FreshSinceKagiBatch {
			freshCnt++
		}
		selectedSummary = append(selectedSummary, map[string]any{
			"story_key":              s.StoryKey,
			"title":                  s.Title,
			"section":                s.Section,
			"provider":               s.Provider,
			"language":               s.Language,
			"reading_seconds":        s.ReadingSeconds,
			"fresh_since_kagi_batch": s.FreshSinceKagiBatch,
			"continuity":             s.Continuity,
			"has_image":              s.HasImage,
			"canonical_url":          s.CanonicalURL,
		})
	}
	return map[string]any{
		"edition_id":             edition.ID,
		"issue_date":             edition.PublicationDate,
		"generated_at":           edition.GeneratedAt.UTC().Format(time.RFC3339),
		"epub_path":              absEPUB,
		"epub_sha256":            epubSHA,
		"snapshot_path":          meta["snapshot_path"],
		"reading_seconds":        usedSecs,
		"target_seconds":         cfg.Edition.TargetMinutes * 60,
		"maximum_seconds":        cfg.Edition.MaximumMinutes * 60,
		"story_count":            len(ledger),
		"candidate_count":        len(decisions),
		"merged_duplicates":      mergeNotes,
		"fresh_since_kagi_count": freshCnt,
		"languages":              langs,
		"providers":              provs,
		"kagi_batch_id":          meta["kagi_batch_id"],
		"kagi_batch_created_at":  meta["kagi_batch_created_at"],
		"kagi_error":             meta["kagi_error"],
		"research_errors":        meta["research_errors"],
		"feed_health":            meta["feed_health"],
		"selected_stories":       selectedSummary,
		"decisions":              decisions,
		"state_db":               absDB,
		"state_written":          !review && !replay,
		"replay":                 replay,
		"review":                 review,
		"kobo":                   koboRec,
	}
}
