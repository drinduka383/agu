// Package config loads, validates, renders, and safely updates agu.toml and
// standalone ReaderProfile TOML files, plus offline OPML feed imports.
package config

import (
	"bytes"
	"encoding/json"
	"encoding/xml"
	"errors"
	"fmt"
	"io"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"time"
	_ "time/tzdata"

	"github.com/BurntSushi/toml"

	"github.com/drinduka383/agu/internal/netguard"
	"github.com/drinduka383/agu/internal/text"
)

var (
	feedIDRE      = regexp.MustCompile(`^[a-z0-9][a-z0-9_-]*$`)
	hostRE        = regexp.MustCompile(`^(?i)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?$`)
	bareTOMLKeyRE = regexp.MustCompile(`^[A-Za-z0-9_-]+$`)
	nonSlugRE     = regexp.MustCompile(`[^a-z0-9]+`)
)

// AllResearchSources enumerates the supported credential-free research archives.
var AllResearchSources = []string{"arxiv", "openalex", "github", "pubmed", "eric", "plos"}

// DefaultKagiCategories are used when [providers.kagi] omits categories.
var DefaultKagiCategories = []string{"world", "tech", "science"}

// LocalUsefulCategories enumerates the canonical useful local category keys.
var LocalUsefulCategories = []string{
	"education", "university", "science_research", "technology_engineering",
	"startups", "maker_spaces", "student_opportunities", "scholarships_grants",
	"conferences_workshops", "public_events", "design_art_culture",
	"civic_infrastructure", "public_services", "local_economy",
}

type LocalInformationPreferences struct {
	Appetite         int
	Policy           string
	UsefulCategories []string
}

type ReaderProfile struct {
	TargetReadingMinutes  int
	MinimumReadingMinutes int
	MaximumReadingMinutes int
	Location              string
	City                  string
	CountryRegion         string
	Languages             []string
	Interests             map[string]int
	BroadInterests        map[string]int
	SpecificInterests     map[string]int
	Exclusions            []string
	WorldNewsAppetite     int
	LocalInformation      LocalInformationPreferences
	PreferredSources      []string
	NearbyRegions         []string
	Tools                 []string
	ContextualInterests   map[string][]string
	EnabledProviders      []string
}

type FeedConfig struct {
	ID                 string   `json:"id"`
	Name               string   `json:"name"`
	URL                string   `json:"url"`
	Priority           int      `json:"priority"`
	ExtractLinkedPages bool     `json:"extract_linked_pages"`
	TrustedImageHosts  []string `json:"trusted_image_hosts"`
	Language           string   `json:"language"`
	Section            string   `json:"section"`
	Topics             []string `json:"topics"`
}

type EditionSettings struct {
	Title                 string
	Timezone              string
	Language              string
	Languages             []string
	MinimumMinutes        int
	TargetMinutes         int
	MaximumMinutes        int
	LookbackHours         int
	OutputDir             string
	StateDB               string
	FetchImages           bool
	StrictLicensedText    bool
	MaxPerFeed            int
	MaxPerSection         int
	MaxArticleSeconds     int // 0 means automatic
	FontScale             float64
	CoverStyle            string // "aperture" or ""
	GrayscaleImages       bool
	Concurrency           int
	ConnectTimeoutSeconds float64
	ReadTimeoutSeconds    float64
	MaxResponseBytes      int64
}

type KagiProviderConfig struct {
	Enabled    bool
	Categories []string
	Language   string
}

type ResearchProviderConfig struct {
	Enabled      bool
	Sources      []string
	WindowDays   int
	RequestDelay float64
}

type EmailDeliveryConfig struct {
	Enabled     bool
	SMTPHost    string
	SMTPPort    int
	Username    string
	PasswordEnv string
	From        string
	To          string
}

type FolderDeliveryConfig struct {
	Enabled    bool
	Path       string
	RawPath    string
	KeepLatest int
}

type AguConfig struct {
	Edition        EditionSettings
	Profile        ReaderProfile
	Feeds          []FeedConfig
	Kagi           KagiProviderConfig
	Research       ResearchProviderConfig
	KoboStateDir   string
	KoboKeepLatest int // 0 means unset
	Email          EmailDeliveryConfig
	Folder         FolderDeliveryConfig
	ProfileName    string
	RawOutputDir   string
	RawStateDB     string
	RawKoboDir     string
}

// --- TOML helper decoding on map[string]any ---

func asMap(v any) (map[string]any, bool) {
	if v == nil {
		return nil, false
	}
	m, ok := v.(map[string]any)
	return m, ok
}

func requireTable(parent map[string]any, key, label string) (map[string]any, error) {
	raw, exists := parent[key]
	if !exists || raw == nil {
		return map[string]any{}, nil
	}
	m, ok := raw.(map[string]any)
	if !ok {
		if label == "" {
			label = key
		}
		return nil, fmt.Errorf("[%s] must be a table", label)
	}
	return m, nil
}

func intOpt(tbl map[string]any, key string, def, minVal, maxVal int, hasMax bool) (int, error) {
	raw, exists := tbl[key]
	if !exists || raw == nil {
		return def, nil
	}
	var val int
	switch n := raw.(type) {
	case int64:
		val = int(n)
	case int:
		val = n
	case float64:
		if n != float64(int(n)) {
			return 0, fmt.Errorf("%s must be an integer", key)
		}
		val = int(n)
	case json.Number:
		i, err := n.Int64()
		if err != nil {
			return 0, fmt.Errorf("%s must be an integer", key)
		}
		val = int(i)
	default:
		return 0, fmt.Errorf("%s must be an integer", key)
	}
	if val < minVal {
		return 0, fmt.Errorf("%s must be at least %d", key, minVal)
	}
	if hasMax && val > maxVal {
		return 0, fmt.Errorf("%s must be at most %d", key, maxVal)
	}
	return val, nil
}

func boolOpt(tbl map[string]any, key string, def bool) (bool, error) {
	raw, exists := tbl[key]
	if !exists || raw == nil {
		return def, nil
	}
	b, ok := raw.(bool)
	if !ok {
		return false, fmt.Errorf("%s must be a boolean", key)
	}
	return b, nil
}

func floatOpt(tbl map[string]any, key string, def, minVal float64) (float64, error) {
	raw, exists := tbl[key]
	if !exists || raw == nil {
		return def, nil
	}
	var val float64
	switch n := raw.(type) {
	case float64:
		val = n
	case int64:
		val = float64(n)
	case int:
		val = float64(n)
	case json.Number:
		f, err := n.Float64()
		if err != nil {
			return 0, fmt.Errorf("%s must be a number of at least %g", key, minVal)
		}
		val = f
	default:
		return 0, fmt.Errorf("%s must be a number of at least %g", key, minVal)
	}
	if val < minVal {
		return 0, fmt.Errorf("%s must be a number of at least %g", key, minVal)
	}
	return val, nil
}

func strListOpt(tbl map[string]any, key string, def []string) ([]string, error) {
	raw, exists := tbl[key]
	if !exists || raw == nil {
		return append([]string(nil), def...), nil
	}
	slice, ok := raw.([]any)
	if !ok {
		return nil, fmt.Errorf("%s must be a list of non-empty strings", key)
	}
	seen := make(map[string]struct{}, len(slice))
	out := make([]string, 0, len(slice))
	for _, elem := range slice {
		s, ok := elem.(string)
		if !ok || strings.TrimSpace(s) == "" {
			return nil, fmt.Errorf("%s must be a list of non-empty strings", key)
		}
		clean := strings.TrimSpace(s)
		if _, dup := seen[clean]; !dup {
			seen[clean] = struct{}{}
			out = append(out, clean)
		}
	}
	return out, nil
}

func resolvePath(base string, raw any, def string) (string, string, error) {
	val := def
	if raw != nil {
		s, ok := raw.(string)
		if !ok || strings.TrimSpace(s) == "" {
			return "", "", errors.New("configured path must be non-empty text")
		}
		val = strings.TrimSpace(s)
	}
	expanded := val
	if strings.HasPrefix(expanded, "~/") || expanded == "~" {
		if home, err := os.UserHomeDir(); err == nil {
			expanded = filepath.Join(home, strings.TrimPrefix(expanded, "~"))
		}
	}
	if !filepath.IsAbs(expanded) {
		expanded = filepath.Join(base, expanded)
	}
	abs, err := filepath.Abs(expanded)
	if err != nil {
		return "", "", err
	}
	return abs, val, nil
}

func parseWeightsMap(raw any, label string, minVal int) (map[string]int, error) {
	out := make(map[string]int)
	if raw == nil {
		return out, nil
	}
	m, ok := raw.(map[string]any)
	if !ok {
		return nil, fmt.Errorf("%s must map topic names to weights", label)
	}
	for k, v := range m {
		topic := strings.ToLower(strings.TrimSpace(k))
		if topic == "" {
			return nil, fmt.Errorf("%s topic must be non-empty text", label)
		}
		if _, dup := out[topic]; dup {
			return nil, fmt.Errorf("%s topics must be unique ignoring case and whitespace", label)
		}
		w, err := intOpt(map[string]any{"w": v}, "w", 0, minVal, 3, true)
		if err != nil {
			return nil, fmt.Errorf("%s weight must be an integer from %d to 3", label, minVal)
		}
		out[topic] = w
	}
	return out, nil
}

func parseContextualMap(raw any) (map[string][]string, error) {
	out := make(map[string][]string)
	if raw == nil {
		return out, nil
	}
	m, ok := raw.(map[string]any)
	if !ok {
		return nil, errors.New("contextual_interests must map topics to non-empty lists of terms")
	}
	for k, v := range m {
		topic := strings.ToLower(strings.TrimSpace(k))
		if topic == "" {
			return nil, errors.New("contextual interest topic must be non-empty text")
		}
		terms, err := strListOpt(map[string]any{"v": v}, "v", nil)
		if err != nil || len(terms) == 0 {
			return nil, errors.New("contextual_interests must map topics to non-empty lists of terms")
		}
		out[topic] = terms
	}
	return out, nil
}

// CompileReaderProfile normalizes and validates a ReaderProfile.
func CompileReaderProfile(p ReaderProfile) (ReaderProfile, error) {
	p.City = strings.TrimSpace(p.City)
	p.CountryRegion = strings.TrimSpace(p.CountryRegion)
	if p.CountryRegion == "" {
		return ReaderProfile{}, errors.New("country_region must be non-empty text")
	}
	if len(p.Languages) == 0 {
		return ReaderProfile{}, errors.New("languages must not be empty")
	}
	p.Languages = dedupeLabels(p.Languages)
	p.Exclusions = dedupeLabels(p.Exclusions)
	p.PreferredSources = dedupeLabels(p.PreferredSources)
	p.NearbyRegions = dedupeLabels(p.NearbyRegions)
	p.Tools = dedupeLabels(p.Tools)
	p.EnabledProviders = dedupeLabels(p.EnabledProviders)
	if p.MinimumReadingMinutes <= 0 || p.TargetReadingMinutes <= 0 || p.MaximumReadingMinutes <= 0 {
		return ReaderProfile{}, errors.New("reading minutes must be positive integers")
	}
	if !(p.MinimumReadingMinutes <= p.TargetReadingMinutes && p.TargetReadingMinutes <= p.MaximumReadingMinutes) {
		return ReaderProfile{}, errors.New("reading-time target must be within the configured range")
	}
	if p.WorldNewsAppetite < 0 || p.WorldNewsAppetite > 3 {
		return ReaderProfile{}, errors.New("world_news_appetite must be an integer from 0 to 3")
	}
	if p.LocalInformation.Appetite < 0 || p.LocalInformation.Appetite > 3 {
		return ReaderProfile{}, errors.New("local information appetite must be an integer from 0 to 3")
	}
	if p.LocalInformation.Policy == "" {
		p.LocalInformation.Policy = "none"
	}
	switch p.LocalInformation.Policy {
	case "ordinary", "utility_only", "exception_only", "none":
	default:
		return ReaderProfile{}, errors.New("unknown local information policy")
	}
	p.LocalInformation.UsefulCategories = dedupeLabels(p.LocalInformation.UsefulCategories)

	broad := make(map[string]int, len(p.BroadInterests))
	for k, w := range p.BroadInterests {
		if w < 0 || w > 3 {
			return ReaderProfile{}, errors.New("broad interests weight must be 0..3")
		}
		broad[strings.ToLower(strings.TrimSpace(k))] = w
	}
	specific := make(map[string]int, len(p.SpecificInterests))
	for k, w := range p.SpecificInterests {
		if w < 0 || w > 3 {
			return ReaderProfile{}, errors.New("specific interests weight must be 0..3")
		}
		specific[strings.ToLower(strings.TrimSpace(k))] = w
	}
	p.BroadInterests = broad
	p.SpecificInterests = specific

	selector := make(map[string]int)
	for k, w := range broad {
		if w > 0 {
			selector[k] = w
		}
	}
	for k, w := range specific {
		if w > 0 {
			selector[k] = w
		}
	}
	if p.WorldNewsAppetite > 0 {
		selector["world"] = p.WorldNewsAppetite
	} else {
		delete(selector, "world")
	}
	p.Interests = selector
	if p.City != "" {
		p.Location = p.City + ", " + p.CountryRegion
	} else {
		p.Location = p.CountryRegion
	}
	if p.ContextualInterests == nil {
		p.ContextualInterests = map[string][]string{}
	}
	return p, nil
}

func dedupeLabels(in []string) []string {
	seen := make(map[string]struct{}, len(in))
	out := make([]string, 0, len(in))
	for _, v := range in {
		clean := strings.TrimSpace(v)
		if clean == "" {
			continue
		}
		k := strings.ToLower(clean)
		if _, ok := seen[k]; !ok {
			seen[k] = struct{}{}
			out = append(out, clean)
		}
	}
	return out
}

// LoadReaderProfile loads a standalone ReaderProfile TOML (modern or historical).
func LoadReaderProfile(path string) (ReaderProfile, error) {
	var data map[string]any
	if _, err := toml.DecodeFile(path, &data); err != nil {
		return ReaderProfile{}, err
	}
	modernKeys := map[string]bool{
		"city": true, "country_region": true, "languages": true, "reading_time": true,
		"broad_interests": true, "specific_interests": true, "exclusions": true,
		"world_news_appetite": true, "local_information": true,
		"contextual_interests": true, "enabled_providers": true,
	}
	isModern := false
	for k := range data {
		if modernKeys[k] {
			isModern = true
			break
		}
	}
	if isModern {
		allowed := map[string]bool{"preferred_sources": true, "nearby_regions": true, "tools": true}
		for k := range modernKeys {
			allowed[k] = true
		}
		for k := range data {
			if !allowed[k] {
				return ReaderProfile{}, fmt.Errorf("unknown reader profile field: %s", k)
			}
		}
		reading, ok := asMap(data["reading_time"])
		if !ok {
			return ReaderProfile{}, errors.New("reading_time must be a table")
		}
		local, err := requireTable(data, "local_information", "local_information")
		if err != nil {
			return ReaderProfile{}, err
		}
		targetMin, err := intOpt(reading, "target_minutes", 12, 1, 0, false)
		if err != nil {
			return ReaderProfile{}, err
		}
		minMin, err := intOpt(reading, "minimum_minutes", targetMin, 1, 0, false)
		if err != nil {
			return ReaderProfile{}, err
		}
		maxMin, err := intOpt(reading, "maximum_minutes", targetMin, 1, 0, false)
		if err != nil {
			return ReaderProfile{}, err
		}
		langs, err := strListOpt(data, "languages", nil)
		if err != nil || len(langs) == 0 {
			return ReaderProfile{}, errors.New("languages must not be empty")
		}
		broad, err := parseWeightsMap(data["broad_interests"], "broad_interests", 0)
		if err != nil {
			return ReaderProfile{}, err
		}
		specific, err := parseWeightsMap(data["specific_interests"], "specific_interests", 0)
		if err != nil {
			return ReaderProfile{}, err
		}
		ctxMap, err := parseContextualMap(data["contextual_interests"])
		if err != nil {
			return ReaderProfile{}, err
		}
		worldApp, err := intOpt(data, "world_news_appetite", 0, 0, 3, true)
		if err != nil {
			return ReaderProfile{}, err
		}
		localApp, err := intOpt(local, "appetite", 0, 0, 3, true)
		if err != nil {
			return ReaderProfile{}, err
		}
		policy, _ := local["policy"].(string)
		if policy == "" {
			policy = "none"
		}
		usefulCats, err := strListOpt(local, "useful_categories", nil)
		if err != nil {
			return ReaderProfile{}, err
		}
		exclusions, err := strListOpt(data, "exclusions", nil)
		if err != nil {
			return ReaderProfile{}, err
		}
		prefSources, err := strListOpt(data, "preferred_sources", nil)
		if err != nil {
			return ReaderProfile{}, err
		}
		nearby, err := strListOpt(data, "nearby_regions", nil)
		if err != nil {
			return ReaderProfile{}, err
		}
		tools, err := strListOpt(data, "tools", nil)
		if err != nil {
			return ReaderProfile{}, err
		}
		providers, err := strListOpt(data, "enabled_providers", nil)
		if err != nil {
			return ReaderProfile{}, err
		}
		city, _ := data["city"].(string)
		country, _ := data["country_region"].(string)
		return CompileReaderProfile(ReaderProfile{
			City:                  city,
			CountryRegion:         country,
			Languages:             langs,
			MinimumReadingMinutes: minMin,
			TargetReadingMinutes:  targetMin,
			MaximumReadingMinutes: maxMin,
			BroadInterests:        broad,
			SpecificInterests:     specific,
			Exclusions:            exclusions,
			WorldNewsAppetite:     worldApp,
			LocalInformation: LocalInformationPreferences{
				Appetite:         localApp,
				Policy:           policy,
				UsefulCategories: usefulCats,
			},
			PreferredSources:    prefSources,
			NearbyRegions:       nearby,
			Tools:               tools,
			ContextualInterests: ctxMap,
			EnabledProviders:    providers,
		})
	}

	// Historical compact format
	target, err := intOpt(data, "target_reading_minutes", 12, 1, 0, false)
	if err != nil {
		return ReaderProfile{}, err
	}
	interests, err := parseWeightsMap(data["interests"], "interests", 1)
	if err != nil {
		return ReaderProfile{}, err
	}
	world := interests["world"]
	delete(interests, "world")
	loc, _ := data["location"].(string)
	prefSources, _ := strListOpt(data, "preferred_sources", nil)
	nearby, _ := strListOpt(data, "nearby_regions", nil)
	tools, _ := strListOpt(data, "tools", nil)
	return CompileReaderProfile(ReaderProfile{
		CountryRegion:         loc,
		Languages:             []string{"en"},
		MinimumReadingMinutes: target,
		TargetReadingMinutes:  target,
		MaximumReadingMinutes: target,
		BroadInterests:        map[string]int{},
		SpecificInterests:     interests,
		WorldNewsAppetite:     world,
		LocalInformation:      LocalInformationPreferences{Policy: "none"},
		PreferredSources:      prefSources,
		NearbyRegions:         nearby,
		Tools:                 tools,
	})
}

func parseFeed(entry any) (FeedConfig, error) {
	m, ok := asMap(entry)
	if !ok {
		return FeedConfig{}, errors.New("each [[feeds]] entry must be a table")
	}
	rawID, _ := m["id"].(string)
	feedID := strings.TrimSpace(rawID)
	if !feedIDRE.MatchString(feedID) {
		return FeedConfig{}, fmt.Errorf("invalid feed id: %q", rawID)
	}
	name, _ := m["name"].(string)
	name = strings.TrimSpace(name)
	if name == "" {
		return FeedConfig{}, fmt.Errorf("feed %q name must be non-empty text", feedID)
	}
	rawURL, _ := m["url"].(string)
	rawURL = strings.TrimSpace(rawURL)
	u, err := url.Parse(rawURL)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Hostname() == "" {
		return FeedConfig{}, fmt.Errorf("feed %q URL must use http or https", feedID)
	}
	priority, err := intOpt(m, "priority", 0, 0, 10, true)
	if err != nil {
		return FeedConfig{}, err
	}
	extract, err := boolOpt(m, "extract_linked_pages", false)
	if err != nil {
		return FeedConfig{}, err
	}
	rawHosts, err := strListOpt(m, "trusted_image_hosts", nil)
	if err != nil {
		return FeedConfig{}, fmt.Errorf("feed %q trusted_image_hosts: %w", feedID, err)
	}
	hosts := make([]string, 0, len(rawHosts))
	seenH := make(map[string]struct{})
	for _, h := range rawHosts {
		norm := strings.TrimRight(strings.ToLower(strings.TrimSpace(h)), ".")
		if len(norm) > 253 || !hostRE.MatchString(norm) {
			return FeedConfig{}, fmt.Errorf("feed %q has invalid trusted image host: %q", feedID, h)
		}
		if _, dup := seenH[norm]; !dup {
			seenH[norm] = struct{}{}
			hosts = append(hosts, norm)
		}
	}
	lang := ""
	if rawLang, exists := m["language"]; exists && rawLang != nil {
		s, _ := rawLang.(string)
		normLang, ok := text.NormalizeLanguageTag(s)
		if !ok {
			return FeedConfig{}, fmt.Errorf("feed %q has invalid language tag: %q", feedID, s)
		}
		lang = normLang
	}
	sec := ""
	if rawSec, exists := m["section"]; exists && rawSec != nil {
		s, ok := rawSec.(string)
		if !ok || strings.TrimSpace(s) == "" {
			return FeedConfig{}, fmt.Errorf("feed %q section must be non-empty text", feedID)
		}
		sec = strings.TrimSpace(s)
	}
	topics, err := strListOpt(m, "topics", nil)
	if err != nil {
		return FeedConfig{}, err
	}
	return FeedConfig{
		ID:                 feedID,
		Name:               name,
		URL:                rawURL,
		Priority:           priority,
		ExtractLinkedPages: extract,
		TrustedImageHosts:  hosts,
		Language:           lang,
		Section:            sec,
		Topics:             topics,
	}, nil
}

// LoadAguConfig loads and validates a unified agu.toml configuration file.
func LoadAguConfig(path string) (AguConfig, error) {
	absPath, err := filepath.Abs(path)
	if err != nil {
		return AguConfig{}, err
	}
	var data map[string]any
	if _, err := toml.DecodeFile(absPath, &data); err != nil {
		return AguConfig{}, err
	}
	return decodeAguConfigMap(data, filepath.Dir(absPath), strings.TrimSuffix(filepath.Base(absPath), filepath.Ext(absPath)))
}

// ParseAguConfigBytes parses and validates TOML bytes directly in memory.
func ParseAguConfigBytes(raw []byte, baseDir, profileName string) (AguConfig, error) {
	var data map[string]any
	if _, err := toml.Decode(string(raw), &data); err != nil {
		return AguConfig{}, err
	}
	return decodeAguConfigMap(data, baseDir, profileName)
}

func decodeAguConfigMap(data map[string]any, baseDir, profileName string) (AguConfig, error) {
	ed, err := requireTable(data, "edition", "edition")
	if err != nil {
		return AguConfig{}, err
	}
	title := "agu"
	if s, ok := ed["title"].(string); ok && strings.TrimSpace(s) != "" {
		title = strings.TrimSpace(s)
	}
	tz := "UTC"
	if s, ok := ed["timezone"].(string); ok && strings.TrimSpace(s) != "" {
		tz = strings.TrimSpace(s)
	}
	if _, err := time.LoadLocation(tz); err != nil {
		return AguConfig{}, fmt.Errorf("unknown timezone: %s", tz)
	}
	rawPrimary := "en"
	if s, ok := ed["language"].(string); ok && strings.TrimSpace(s) != "" {
		rawPrimary = s
	}
	primaryLang, ok := text.NormalizeLanguageTag(rawPrimary)
	if !ok {
		return AguConfig{}, errors.New("edition.language must be a valid BCP-47 language tag")
	}
	rawLangs, err := strListOpt(ed, "languages", []string{primaryLang})
	if err != nil {
		return AguConfig{}, err
	}
	languages := make([]string, 0, len(rawLangs))
	for _, r := range rawLangs {
		tag, ok := text.NormalizeLanguageTag(r)
		if !ok {
			return AguConfig{}, errors.New("edition.languages must contain valid BCP-47 language tags")
		}
		languages = append(languages, tag)
	}
	if len(languages) == 0 {
		return AguConfig{}, errors.New("edition.languages must contain valid BCP-47 language tags")
	}

	targetMin, err := intOpt(ed, "target_minutes", 11, 1, 0, false)
	if err != nil {
		return AguConfig{}, err
	}
	defMin := 8
	if targetMin < defMin {
		defMin = targetMin
	}
	minMin, err := intOpt(ed, "minimum_minutes", defMin, 1, 0, false)
	if err != nil {
		return AguConfig{}, err
	}
	maxMin, err := intOpt(ed, "maximum_minutes", targetMin+3, 1, 0, false)
	if err != nil {
		return AguConfig{}, err
	}
	if !(minMin <= targetMin && targetMin <= maxMin) {
		return AguConfig{}, errors.New("edition reading minutes must satisfy minimum <= target <= maximum")
	}
	lookback, err := intOpt(ed, "lookback_hours", 36, 1, 720, true)
	if err != nil {
		return AguConfig{}, err
	}
	outputDir, rawOutputDir, err := resolvePath(baseDir, ed["output_dir"], "output")
	if err != nil {
		return AguConfig{}, err
	}
	stateDB, rawStateDB, err := resolvePath(baseDir, ed["state_db"], "var/agu.sqlite3")
	if err != nil {
		return AguConfig{}, err
	}
	fetchImages, err := boolOpt(ed, "fetch_images", true)
	if err != nil {
		return AguConfig{}, err
	}
	strictLicensed, err := boolOpt(ed, "strict_licensed_text", false)
	if err != nil {
		return AguConfig{}, err
	}
	maxPerFeed, err := intOpt(ed, "max_per_feed", 3, 1, 0, false)
	if err != nil {
		return AguConfig{}, err
	}
	maxPerSection, err := intOpt(ed, "max_per_section", 6, 1, 0, false)
	if err != nil {
		return AguConfig{}, err
	}
	maxArticleSecs := 0
	if _, exists := ed["max_article_seconds"]; exists {
		maxArticleSecs, err = intOpt(ed, "max_article_seconds", 240, 30, 0, false)
		if err != nil {
			return AguConfig{}, err
		}
	}
	fontScale, err := floatOpt(ed, "font_scale", 1.0, 0.5)
	if err != nil {
		return AguConfig{}, err
	}
	if fontScale > 3.0 {
		return AguConfig{}, errors.New("font_scale must be at most 3.0")
	}
	coverStyle := ""
	if rawCover, ok := ed["cover_style"].(string); ok {
		switch strings.ToLower(strings.TrimSpace(rawCover)) {
		case "", "none":
			coverStyle = ""
		case "aperture", "broadsheet":
			coverStyle = "aperture"
		default:
			return AguConfig{}, errors.New("edition.cover_style must be 'none' or 'aperture'")
		}
	}
	grayscaleImages, err := boolOpt(ed, "grayscale_images", false)
	if err != nil {
		return AguConfig{}, err
	}
	concurrency, err := intOpt(ed, "concurrency", 3, 1, 10, true)
	if err != nil {
		return AguConfig{}, err
	}
	connTimeout, err := floatOpt(ed, "connect_timeout_seconds", 5.0, 0.1)
	if err != nil {
		return AguConfig{}, err
	}
	readTimeout, err := floatOpt(ed, "read_timeout_seconds", 20.0, 0.1)
	if err != nil {
		return AguConfig{}, err
	}
	maxRespBytes, err := intOpt(ed, "max_response_bytes", 5_000_000, 1024, 0, false)
	if err != nil {
		return AguConfig{}, err
	}

	edition := EditionSettings{
		Title: title, Timezone: tz, Language: primaryLang, Languages: languages,
		MinimumMinutes: minMin, TargetMinutes: targetMin, MaximumMinutes: maxMin,
		LookbackHours: lookback, OutputDir: outputDir, StateDB: stateDB,
		FetchImages: fetchImages, StrictLicensedText: strictLicensed,
		MaxPerFeed: maxPerFeed, MaxPerSection: maxPerSection, MaxArticleSeconds: maxArticleSecs,
		FontScale: fontScale, CoverStyle: coverStyle, GrayscaleImages: grayscaleImages,
		Concurrency: concurrency, ConnectTimeoutSeconds: connTimeout,
		ReadTimeoutSeconds: readTimeout, MaxResponseBytes: int64(maxRespBytes),
	}

	// Profile
	profRaw, err := requireTable(data, "profile", "profile")
	if err != nil {
		return AguConfig{}, err
	}
	var profile ReaderProfile
	if rawPath, exists := profRaw["path"]; exists {
		pPath, _, err := resolvePath(baseDir, rawPath, "")
		if err != nil {
			return AguConfig{}, err
		}
		profile, err = LoadReaderProfile(pPath)
		if err != nil {
			return AguConfig{}, err
		}
		profileName = strings.TrimSuffix(filepath.Base(pPath), filepath.Ext(pPath))
	} else if len(profRaw) > 0 {
		locRaw, err := requireTable(profRaw, "local_information", "profile.local_information")
		if err != nil {
			return AguConfig{}, err
		}
		pLangs, err := strListOpt(profRaw, "languages", edition.Languages)
		if err != nil {
			return AguConfig{}, err
		}
		broad, err := parseWeightsMap(profRaw["broad_interests"], "broad_interests", 0)
		if err != nil {
			return AguConfig{}, err
		}
		specific, err := parseWeightsMap(profRaw["specific_interests"], "specific_interests", 0)
		if err != nil {
			return AguConfig{}, err
		}
		ctxMap, err := parseContextualMap(profRaw["contextual_interests"])
		if err != nil {
			return AguConfig{}, err
		}
		exclusions, err := strListOpt(profRaw, "exclusions", nil)
		if err != nil {
			return AguConfig{}, err
		}
		worldApp, err := intOpt(profRaw, "world_news_appetite", 1, 0, 3, true)
		if err != nil {
			return AguConfig{}, err
		}
		localApp, err := intOpt(locRaw, "appetite", 0, 0, 3, true)
		if err != nil {
			return AguConfig{}, err
		}
		localPol, _ := locRaw["policy"].(string)
		if localPol == "" {
			localPol = "none"
		}
		usefulCats, err := strListOpt(locRaw, "useful_categories", nil)
		if err != nil {
			return AguConfig{}, err
		}
		prefSources, err := strListOpt(profRaw, "preferred_sources", nil)
		if err != nil {
			return AguConfig{}, err
		}
		nearby, err := strListOpt(profRaw, "nearby_regions", nil)
		if err != nil {
			return AguConfig{}, err
		}
		tools, err := strListOpt(profRaw, "tools", nil)
		if err != nil {
			return AguConfig{}, err
		}
		city, _ := profRaw["city"].(string)
		country, _ := profRaw["country_region"].(string)
		if strings.TrimSpace(country) == "" {
			country = "World"
		}
		profile, err = CompileReaderProfile(ReaderProfile{
			City: city, CountryRegion: country, Languages: pLangs,
			MinimumReadingMinutes: edition.MinimumMinutes,
			TargetReadingMinutes:  edition.TargetMinutes,
			MaximumReadingMinutes: edition.MaximumMinutes,
			BroadInterests:        broad, SpecificInterests: specific,
			Exclusions: exclusions, WorldNewsAppetite: worldApp,
			LocalInformation: LocalInformationPreferences{
				Appetite: localApp, Policy: localPol, UsefulCategories: usefulCats,
			},
			PreferredSources: prefSources, NearbyRegions: nearby, Tools: tools,
			ContextualInterests: ctxMap,
		})
		if err != nil {
			return AguConfig{}, err
		}
	} else {
		profile, err = CompileReaderProfile(ReaderProfile{
			CountryRegion: "World", Languages: edition.Languages,
			MinimumReadingMinutes: edition.MinimumMinutes,
			TargetReadingMinutes:  edition.TargetMinutes,
			MaximumReadingMinutes: edition.MaximumMinutes,
			BroadInterests:        map[string]int{"world_affairs": 1, "technology": 1, "science": 1},
			SpecificInterests:     map[string]int{},
			WorldNewsAppetite:     1,
			LocalInformation:      LocalInformationPreferences{Policy: "none"},
		})
		if err != nil {
			return AguConfig{}, err
		}
	}

	// Feeds
	var feeds []FeedConfig
	if rawFeeds, exists := data["feeds"]; exists && rawFeeds != nil {
		// BurntSushi/toml decodes [[feeds]] as []map[string]any or []any.
		switch typed := rawFeeds.(type) {
		case []map[string]any:
			for _, f := range typed {
				parsed, err := parseFeed(f)
				if err != nil {
					return AguConfig{}, err
				}
				feeds = append(feeds, parsed)
			}
		case []any:
			for _, f := range typed {
				parsed, err := parseFeed(f)
				if err != nil {
					return AguConfig{}, err
				}
				feeds = append(feeds, parsed)
			}
		default:
			return AguConfig{}, errors.New("[[feeds]] must be an array of tables")
		}
	}
	seenIDs := make(map[string]struct{}, len(feeds))
	for _, f := range feeds {
		if _, dup := seenIDs[f.ID]; dup {
			return AguConfig{}, errors.New("feed IDs must be unique")
		}
		seenIDs[f.ID] = struct{}{}
	}

	// Providers
	providers, err := requireTable(data, "providers", "providers")
	if err != nil {
		return AguConfig{}, err
	}
	kagiRaw, err := requireTable(providers, "kagi", "providers.kagi")
	if err != nil {
		return AguConfig{}, err
	}
	kagiEnabled, err := boolOpt(kagiRaw, "enabled", false)
	if err != nil {
		return AguConfig{}, err
	}
	kagiCats, err := strListOpt(kagiRaw, "categories", DefaultKagiCategories)
	if err != nil {
		return AguConfig{}, err
	}
	kagiLang := edition.Language
	if s, ok := kagiRaw["language"].(string); ok {
		if norm, ok := text.NormalizeLanguageTag(s); ok {
			kagiLang = norm
		}
	}
	kagiCfg := KagiProviderConfig{Enabled: kagiEnabled, Categories: kagiCats, Language: kagiLang}

	resRaw, err := requireTable(providers, "research", "providers.research")
	if err != nil {
		return AguConfig{}, err
	}
	resEnabled, err := boolOpt(resRaw, "enabled", false)
	if err != nil {
		return AguConfig{}, err
	}
	resSources, err := strListOpt(resRaw, "sources", AllResearchSources)
	if err != nil {
		return AguConfig{}, err
	}
	allowedRes := make(map[string]bool, len(AllResearchSources))
	for _, s := range AllResearchSources {
		allowedRes[s] = true
	}
	var unknown []string
	for _, s := range resSources {
		if !allowedRes[s] {
			unknown = append(unknown, s)
		}
	}
	if len(unknown) > 0 {
		sort.Strings(unknown)
		return AguConfig{}, fmt.Errorf("unknown research provider(s): %s", strings.Join(unknown, ", "))
	}
	resWindow, err := intOpt(resRaw, "window_days", 14, 1, 90, true)
	if err != nil {
		return AguConfig{}, err
	}
	resDelay, err := floatOpt(resRaw, "request_delay", 1.0, 0.0)
	if err != nil {
		return AguConfig{}, err
	}
	resCfg := ResearchProviderConfig{Enabled: resEnabled, Sources: resSources, WindowDays: resWindow, RequestDelay: resDelay}

	// Delivery (device-neutral [delivery] with full backwards compatibility for [kobo])
	delivRaw, err := requireTable(data, "delivery", "delivery")
	if err != nil {
		return AguConfig{}, err
	}
	koboRaw, err := requireTable(data, "kobo", "kobo")
	if err != nil {
		return AguConfig{}, err
	}
	koboStateDir, rawKoboDir := "", ""
	pickShelfDir := func(tbl map[string]any) error {
		if koboStateDir != "" || tbl["state_dir"] == nil {
			return nil
		}
		if s, ok := tbl["state_dir"].(string); ok && strings.TrimSpace(s) != "" {
			var rerr error
			koboStateDir, rawKoboDir, rerr = resolvePath(baseDir, s, "")
			return rerr
		}
		return nil
	}
	if err := pickShelfDir(delivRaw); err != nil {
		return AguConfig{}, err
	}
	if err := pickShelfDir(koboRaw); err != nil {
		return AguConfig{}, err
	}
	koboKeep := 0
	if _, exists := delivRaw["keep_latest"]; exists {
		koboKeep, err = intOpt(delivRaw, "keep_latest", 14, 1, 0, false)
		if err != nil {
			return AguConfig{}, err
		}
	} else if _, exists := koboRaw["keep_latest"]; exists {
		koboKeep, err = intOpt(koboRaw, "keep_latest", 14, 1, 0, false)
		if err != nil {
			return AguConfig{}, err
		}
	}

	// [delivery.email] (Send-to-Kindle @kindle.com, Send-to-PocketBook @pbsync.com, etc.)
	emailRaw, err := requireTable(delivRaw, "email", "delivery.email")
	if err != nil {
		return AguConfig{}, err
	}
	emailEnabled, err := boolOpt(emailRaw, "enabled", false)
	if err != nil {
		return AguConfig{}, err
	}
	smtpPort, err := intOpt(emailRaw, "smtp_port", 587, 1, 65535, true)
	if err != nil {
		return AguConfig{}, err
	}
	smtpHost, _ := emailRaw["smtp_host"].(string)
	smtpUser, _ := emailRaw["username"].(string)
	passEnv, _ := emailRaw["password_env"].(string)
	if strings.TrimSpace(passEnv) == "" {
		passEnv = "AGU_SMTP_PASSWORD"
	}
	emailFrom, _ := emailRaw["from"].(string)
	emailTo, _ := emailRaw["to"].(string)
	emailCfg := EmailDeliveryConfig{
		Enabled:     emailEnabled,
		SMTPHost:    strings.TrimSpace(smtpHost),
		SMTPPort:    smtpPort,
		Username:    strings.TrimSpace(smtpUser),
		PasswordEnv: strings.TrimSpace(passEnv),
		From:        strings.TrimSpace(emailFrom),
		To:          strings.TrimSpace(emailTo),
	}

	// [delivery.folder] (Syncthing, Dropbox, Nextcloud, BooxDrop, microSD/Xteink folder)
	folderRaw, err := requireTable(delivRaw, "folder", "delivery.folder")
	if err != nil {
		return AguConfig{}, err
	}
	folderEnabled, err := boolOpt(folderRaw, "enabled", false)
	if err != nil {
		return AguConfig{}, err
	}
	folderPath, rawFolderPath := "", ""
	if folderRaw["path"] != nil {
		if s, ok := folderRaw["path"].(string); ok && strings.TrimSpace(s) != "" {
			folderPath, rawFolderPath, err = resolvePath(baseDir, s, "")
			if err != nil {
				return AguConfig{}, err
			}
		}
	}
	folderKeep := 0
	if _, exists := folderRaw["keep_latest"]; exists {
		folderKeep, err = intOpt(folderRaw, "keep_latest", 0, 0, 365, true)
		if err != nil {
			return AguConfig{}, err
		}
	}
	folderCfg := FolderDeliveryConfig{
		Enabled:    folderEnabled && folderPath != "",
		Path:       folderPath,
		RawPath:    rawFolderPath,
		KeepLatest: folderKeep,
	}

	if len(feeds) == 0 && !kagiCfg.Enabled && !resCfg.Enabled {
		return AguConfig{}, errors.New("enable at least one source: [[feeds]], [providers.kagi], or [providers.research]")
	}

	return AguConfig{
		Edition:        edition,
		Profile:        profile,
		Feeds:          feeds,
		Kagi:           kagiCfg,
		Research:       resCfg,
		KoboStateDir:   koboStateDir,
		KoboKeepLatest: koboKeep,
		Email:          emailCfg,
		Folder:         folderCfg,
		ProfileName:    profileName,
		RawOutputDir:   rawOutputDir,
		RawStateDB:     rawStateDB,
		RawKoboDir:     rawKoboDir,
	}, nil
}

// --- Feed TOML & OPML ---

func SlugifyFeedID(name, rawURL string) string {
	base := strings.Trim(nonSlugRE.ReplaceAllString(strings.ToLower(name), "-"), "-")
	if base == "" || !((base[0] >= 'a' && base[0] <= 'z') || (base[0] >= '0' && base[0] <= '9')) {
		host := "feed"
		if u, err := url.Parse(rawURL); err == nil && u.Hostname() != "" {
			host = strings.TrimPrefix(strings.ToLower(u.Hostname()), "www.")
		}
		base = strings.Trim(nonSlugRE.ReplaceAllString(host, "-"), "-")
		if base == "" {
			base = "feed"
		}
	}
	if len(base) > 48 {
		base = strings.TrimRight(base[:48], "-")
	}
	if base == "" {
		return "feed"
	}
	return base
}

func uniqueID(candidate string, used map[string]struct{}) string {
	if _, exists := used[candidate]; !exists {
		used[candidate] = struct{}{}
		return candidate
	}
	for suffix := 2; ; suffix++ {
		next := fmt.Sprintf("%s-%d", candidate, suffix)
		if _, exists := used[next]; !exists {
			used[next] = struct{}{}
			return next
		}
	}
}

func TOMLStr(v string) string {
	b, _ := json.Marshal(v)
	return string(b)
}

func TOMLKey(name string) (string, error) {
	clean := strings.TrimSpace(name)
	if clean == "" {
		return "", errors.New("TOML key must not be empty")
	}
	if bareTOMLKeyRE.MatchString(clean) {
		return clean, nil
	}
	return TOMLStr(clean), nil
}

func TOMLStrList(vals []string) string {
	parts := make([]string, len(vals))
	for i, v := range vals {
		parts[i] = TOMLStr(v)
	}
	return "[" + strings.Join(parts, ", ") + "]"
}

func FormatFeedTOML(f FeedConfig) string {
	var b strings.Builder
	b.WriteString("[[feeds]]\n")
	fmt.Fprintf(&b, "id = %s\nname = %s\nurl = %s\n", TOMLStr(f.ID), TOMLStr(f.Name), TOMLStr(f.URL))
	if f.Language != "" {
		fmt.Fprintf(&b, "language = %s\n", TOMLStr(f.Language))
	}
	if f.Section != "" {
		fmt.Fprintf(&b, "section = %s\n", TOMLStr(f.Section))
	}
	if len(f.Topics) > 0 {
		fmt.Fprintf(&b, "topics = %s\n", TOMLStrList(f.Topics))
	}
	fmt.Fprintf(&b, "priority = %d\nextract_linked_pages = %t\n", f.Priority, f.ExtractLinkedPages)
	if len(f.TrustedImageHosts) > 0 {
		fmt.Fprintf(&b, "trusted_image_hosts = %s\n", TOMLStrList(f.TrustedImageHosts))
	}
	return b.String()
}

type opmlDoc struct {
	XMLName xml.Name      `xml:"opml"`
	Body    *opmlBodyNode `xml:"body"`
}

type opmlBodyNode struct {
	Outlines []opmlOutline `xml:"outline"`
}

type opmlOutline struct {
	Text     string        `xml:"text,attr"`
	Title    string        `xml:"title,attr"`
	XMLURL   string        `xml:"xmlUrl,attr"`
	XMLURLLo string        `xml:"xmlurl,attr"`
	Children []opmlOutline `xml:"outline"`
}

// ParseOPMLBytes parses OPML 1.0/2.0 bytes into SSRF-validated FeedConfigs.
func ParseOPMLBytes(raw []byte, defaultLanguage, defaultSection string, extractLinked bool) ([]FeedConfig, error) {
	lang := ""
	if strings.TrimSpace(defaultLanguage) != "" {
		norm, ok := text.NormalizeLanguageTag(defaultLanguage)
		if !ok {
			return nil, fmt.Errorf("invalid language tag: %q", defaultLanguage)
		}
		lang = norm
	}
	dec := xml.NewDecoder(bytes.NewReader(raw))
	dec.Entity = map[string]string{} // disable custom external entities
	var doc opmlDoc
	if err := dec.Decode(&doc); err != nil && !errors.Is(err, io.EOF) {
		return nil, fmt.Errorf("invalid OPML XML: %w", err)
	}
	if !strings.EqualFold(doc.XMLName.Local, "opml") {
		return nil, errors.New("expected <opml> root element")
	}
	if doc.Body == nil {
		return nil, errors.New("OPML file is missing <body>")
	}
	var feeds []FeedConfig
	seenURLs := make(map[string]struct{})
	usedIDs := make(map[string]struct{})

	var walk func(nodes []opmlOutline, folder string)
	walk = func(nodes []opmlOutline, folder string) {
		for _, n := range nodes {
			xmlURL := strings.TrimSpace(n.XMLURL)
			if xmlURL == "" {
				xmlURL = strings.TrimSpace(n.XMLURLLo)
			}
			label := strings.TrimSpace(n.Title)
			if label == "" {
				label = strings.TrimSpace(n.Text)
			}
			if xmlURL != "" {
				validated, err := netguard.ValidatePublicURL(xmlURL, false, false)
				if err != nil {
					continue
				}
				ukey := text.DedupeURLKey(validated)
				if ukey == "" {
					continue
				}
				if _, dup := seenURLs[ukey]; dup {
					continue
				}
				seenURLs[ukey] = struct{}{}
				name := label
				if name == "" {
					if u, err := url.Parse(validated); err == nil && u.Hostname() != "" {
						name = u.Hostname()
					} else {
						name = validated
					}
				}
				sec := strings.TrimSpace(defaultSection)
				if sec == "" {
					sec = folder
				}
				feeds = append(feeds, FeedConfig{
					ID:                 uniqueID(SlugifyFeedID(name, validated), usedIDs),
					Name:               name,
					URL:                validated,
					Priority:           1,
					ExtractLinkedPages: extractLinked,
					Language:           lang,
					Section:            sec,
					Topics:             []string{},
					TrustedImageHosts:  []string{},
				})
			} else {
				nextFolder := folder
				if label != "" {
					nextFolder = label
				}
				walk(n.Children, nextFolder)
			}
		}
	}
	walk(doc.Body.Outlines, "")
	return feeds, nil
}

// AppendFeedsToConfig safely appends non-duplicate feeds to agu.toml with validation.
func AppendFeedsToConfig(configPath string, incoming []FeedConfig, dryRun bool) (map[string]any, error) {
	target, err := filepath.Abs(configPath)
	if err != nil {
		return nil, err
	}
	existing, err := LoadAguConfig(target)
	if err != nil {
		return nil, err
	}
	usedIDs := make(map[string]struct{}, len(existing.Feeds))
	seenURLs := make(map[string]struct{}, len(existing.Feeds))
	for _, f := range existing.Feeds {
		usedIDs[f.ID] = struct{}{}
		if k := text.DedupeURLKey(f.URL); k != "" {
			seenURLs[k] = struct{}{}
		}
	}
	var added []FeedConfig
	var skipped []map[string]string
	for _, f := range incoming {
		validated, err := netguard.ValidatePublicURL(f.URL, false, false)
		if err != nil {
			return nil, err
		}
		ukey := text.DedupeURLKey(validated)
		if ukey != "" {
			if _, dup := seenURLs[ukey]; dup {
				skipped = append(skipped, map[string]string{"name": f.Name, "url": validated, "reason": "duplicate_url"})
				continue
			}
			seenURLs[ukey] = struct{}{}
		}
		candID := f.ID
		if candID == "" {
			candID = SlugifyFeedID(f.Name, validated)
		}
		fid := uniqueID(candID, usedIDs)
		name := strings.TrimSpace(f.Name)
		if name == "" {
			name = fid
		}
		f.ID = fid
		f.Name = name
		f.URL = validated
		added = append(added, f)
	}
	if len(added) > 0 && !dryRun {
		origBytes, err := os.ReadFile(target)
		if err != nil {
			return nil, err
		}
		orig := string(origBytes)
		prefix := orig
		if prefix != "" && !strings.HasSuffix(prefix, "\n") {
			prefix += "\n"
		}
		var blocks []string
		for _, f := range added {
			blocks = append(blocks, FormatFeedTOML(f))
		}
		sep := ""
		if strings.TrimSpace(prefix) != "" {
			sep = "\n"
		}
		updated := prefix + sep + strings.Join(blocks, "\n")
		if _, err := ParseAguConfigBytes([]byte(updated), filepath.Dir(target), existing.ProfileName); err != nil {
			return nil, err
		}
		if err := AtomicWriteFile(target, []byte(updated), 0o644); err != nil {
			return nil, err
		}
	}
	addedOut := make([]map[string]any, len(added))
	for i, f := range added {
		addedOut[i] = map[string]any{
			"id": f.ID, "name": f.Name, "url": f.URL, "language": f.Language, "section": f.Section,
		}
	}
	if skipped == nil {
		skipped = []map[string]string{}
	}
	return map[string]any{
		"config_path":   target,
		"added_count":   len(added),
		"skipped_count": len(skipped),
		"dry_run":       dryRun,
		"added":         addedOut,
		"skipped":       skipped,
	}, nil
}

// AtomicWriteFile writes data atomically to path using a temp file + fsync + rename.
func AtomicWriteFile(path string, data []byte, perm os.FileMode) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	tmp, err := os.CreateTemp(filepath.Dir(path), "."+filepath.Base(path)+".*.tmp")
	if err != nil {
		return err
	}
	tmpName := tmp.Name()
	cleanup := true
	defer func() {
		if cleanup {
			_ = os.Remove(tmpName)
		}
	}()
	if _, err := tmp.Write(data); err != nil {
		tmp.Close()
		return err
	}
	if err := tmp.Sync(); err != nil {
		tmp.Close()
		return err
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	_ = os.Chmod(tmpName, perm)
	if err := os.Rename(tmpName, path); err != nil {
		return err
	}
	cleanup = false
	return nil
}
