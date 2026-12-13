// Package kagi implements isolated Kagi News batch capture, checksum-verified
// offline replay, rich story normalization, cross-category duplicate merging,
// and selected-image caching.
package kagi

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/drinduka383/agu/internal/config"
	"github.com/drinduka383/agu/internal/images"
	"github.com/drinduka383/agu/internal/model"
	"github.com/drinduka383/agu/internal/netguard"
)

const (
	APIBase          = "https://kite.kagi.com"
	SnapshotSchema   = 1
	ImageCacheSchema = 1
)

var (
	citationRE     = regexp.MustCompile(`\[([A-Za-z0-9][A-Za-z0-9.\-]*\.[A-Za-z]{2,})#(\d+)\]`)
	safeCIDRE      = regexp.MustCompile(`[^A-Za-z0-9._-]+`)
	imageTokenRE   = regexp.MustCompile(`[a-z0-9]+`)
	paraSplitRE    = regexp.MustCompile(`\n\s*\n`)
	imageStopwords = func() map[string]bool {
		m := map[string]bool{}
		for _, w := range strings.Fields("a an and are as at be been by can did do for from has have how in into is it its of on or our said that the their this to was were what when where which who with will would new says report reports update story image photo credit") {
			m[w] = true
		}
		return m
	}()
)

type blockFieldSpec struct {
	key     string
	kind    string
	heading string
}

var blockFields = []blockFieldSpec{
	{"historical_background", "background", "Background"},
	{"geopolitical_context", "context", "Geopolitical context"},
	{"humanitarian_impact", "context", "Humanitarian impact"},
	{"economic_implications", "context", "Economic implications"},
	{"future_outlook", "context", "What happens next"},
	{"business_angle_text", "context", "Business context"},
	{"destination_highlights", "context", "Destination context"},
	{"culinary_significance", "context", "Culinary context"},
	{"league_standings", "context", "Standings"},
	{"diy_tips", "context", "Practical context"},
	{"design_principles", "context", "Design context"},
	{"technical_specifications", "technical_detail", "Technical specifications"},
	{"technical_details", "technical_detail", "Technical details"},
	{"scientific_significance", "scientific_detail", "Scientific significance"},
	{"business_angle_points", "context", "Business context"},
	{"business_angle", "context", "Business context"},
	{"international_reactions", "context", "International reactions"},
	{"industry_impact", "context", "Industry impact"},
	{"travel_advisory", "context", "Travel advisory"},
	{"key_players", "context", "Key players"},
	{"performance_statistics", "technical_detail", "Performance"},
	{"gameplay_mechanics", "technical_detail", "Gameplay"},
	{"user_experience_impact", "context", "User experience"},
	{"did_you_know", "context", "Did you know"},
}

// CategoryMeta pairs a Kagi category ID with its display name.
type CategoryMeta struct {
	ID   string
	Name string
}

// KagiCorpus is the normalized offline replay result of one Kagi News batch.
type KagiCorpus struct {
	BatchID      string
	CreatedAt    time.Time
	Categories   []CategoryMeta
	Stories      []model.Story
	SnapshotPath string
}

type manifestResponse struct {
	Kind       string `json:"kind"`
	URL        string `json:"url"`
	Path       string `json:"path"`
	SHA256     string `json:"sha256"`
	CategoryID string `json:"category_id,omitempty"`
	Offset     int    `json:"offset,omitempty"`
}

type snapshotManifest struct {
	Schema             int                `json:"schema"`
	Kind               string             `json:"kind"`
	BatchID            string             `json:"batch_id"`
	CreatedAt          string             `json:"created_at"`
	CapturedAt         string             `json:"captured_at"`
	Language           string             `json:"language"`
	CategoryIDs        []string           `json:"category_ids"`
	HistoryInputSHA256 string             `json:"history_input_sha256"`
	Responses          []manifestResponse `json:"responses"`
}

type imageCacheEntry struct {
	Status    string `json:"status"`
	Path      string `json:"path,omitempty"`
	SHA256    string `json:"sha256,omitempty"`
	MediaType string `json:"media_type,omitempty"`
	Width     int    `json:"width,omitempty"`
	Height    int    `json:"height,omitempty"`
	Reason    string `json:"reason,omitempty"`
}

type imageCacheManifest struct {
	Schema  int                        `json:"schema"`
	Entries map[string]imageCacheEntry `json:"entries"`
}

// CanonicalSourceURL normalizes an HTTP(S) URL for deduplication and provenance.
func CanonicalSourceURL(raw any) string {
	s, ok := raw.(string)
	if !ok || strings.TrimSpace(s) == "" {
		return ""
	}
	u, err := url.Parse(strings.TrimSpace(s))
	if err != nil {
		return ""
	}
	scheme := strings.ToLower(u.Scheme)
	host := strings.TrimRight(strings.ToLower(u.Hostname()), ".")
	if (scheme != "http" && scheme != "https") || host == "" || u.User != nil {
		return ""
	}
	port := u.Port()
	netloc := host
	if port != "" && !((scheme == "http" && port == "80") || (scheme == "https" && port == "443")) {
		netloc = host + ":" + port
	}
	path := strings.TrimRight(u.Path, "/")
	if path == "" {
		path = "/"
	}
	out := &url.URL{Scheme: scheme, Host: netloc, Path: path, RawQuery: u.RawQuery}
	return out.String()
}

func sha256Hex(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

func jsonIndentBytes(v any) ([]byte, error) {
	b, err := json.MarshalIndent(v, "", "  ")
	if err != nil {
		return nil, err
	}
	return append(b, '\n'), nil
}

func parseTime(raw any) *time.Time {
	s, ok := raw.(string)
	if !ok || strings.TrimSpace(s) == "" {
		return nil
	}
	s = strings.TrimSpace(s)
	for _, layout := range []string{time.RFC3339Nano, time.RFC3339, "2006-01-02T15:04:05.999999", "2006-01-02T15:04:05", "2006-01-02"} {
		if t, err := time.Parse(layout, s); err == nil {
			u := t.UTC()
			return &u
		}
	}
	return nil
}

// CaptureSnapshot fetches one pinned Kagi batch and atomically stores every raw response.
func CaptureSnapshot(ctx context.Context, client *http.Client, categoryIDs []string, destination string, history map[string]any, language string) (string, error) {
	if len(categoryIDs) == 0 {
		return "", errors.New("at least one explicit Kagi category ID is required")
	}
	seenCID := map[string]bool{}
	for _, c := range categoryIDs {
		tc := strings.TrimSpace(c)
		if tc == "" {
			return "", errors.New("at least one explicit Kagi category ID is required")
		}
		lc := strings.ToLower(tc)
		if seenCID[lc] {
			return "", errors.New("Kagi category IDs must be unique")
		}
		seenCID[lc] = true
	}
	if language == "" {
		language = "en"
	}
	staging := destination + ".tmp"
	if _, err := os.Stat(destination); err == nil {
		return "", fmt.Errorf("snapshot path already exists: %s", destination)
	}
	if _, err := os.Stat(staging); err == nil {
		return "", fmt.Errorf("snapshot staging path already exists: %s", staging)
	}
	if client == nil {
		client = netguard.NewPublicClient(10*time.Second, 30*time.Second, false)
	}

	type rawResp struct {
		kind       string
		reqURL     string
		body       []byte
		categoryID string
		offset     int
	}
	var responses []rawResp
	fetchJSON := func(reqURL string) ([]byte, map[string]any, error) {
		body, _, _, err := netguard.FetchBytes(ctx, client, reqURL, netguard.FetchOptions{
			MaxBytes:        10_000_000,
			FollowRedirects: true,
			Headers:         map[string]string{"Accept": "application/json", "User-Agent": "agu/0.1"},
		})
		if err != nil {
			return nil, nil, err
		}
		var obj map[string]any
		if err := json.Unmarshal(body, &obj); err != nil {
			return nil, nil, fmt.Errorf("invalid JSON from %s: %w", reqURL, err)
		}
		return body, obj, nil
	}

	qLang := url.Values{"lang": {language}}.Encode()
	latestURL := APIBase + "/api/batches/latest/categories?" + qLang
	latestRaw, latest, err := fetchJSON(latestURL)
	if err != nil {
		return "", err
	}
	batchID := fmt.Sprint(latest["batchId"])
	if latest["batchId"] == nil || strings.TrimSpace(batchID) == "" {
		return "", errors.New("Kagi latest categories response has no batchId")
	}
	responses = append(responses, rawResp{kind: "latest_categories", reqURL: latestURL, body: latestRaw})

	catURL := APIBase + "/api/batches/" + url.PathEscape(batchID) + "/categories?" + qLang
	catRaw, catPayload, err := fetchJSON(catURL)
	if err != nil {
		return "", err
	}
	if fmt.Sprint(catPayload["batchId"]) != batchID {
		return "", errors.New("pinned Kagi category response does not match the latest batch")
	}
	responses = append(responses, rawResp{kind: "batch_categories", reqURL: catURL, body: catRaw})

	upstream, ok := catPayload["categories"].([]any)
	if !ok {
		return "", errors.New("Kagi categories response has no categories array")
	}
	byID := map[string]map[string]any{}
	for _, r := range upstream {
		if m, ok := r.(map[string]any); ok && m["categoryId"] != nil {
			byID[fmt.Sprint(m["categoryId"])] = m
		}
	}

	for _, cid := range categoryIDs {
		row := byID[cid]
		if row == nil || row["id"] == nil || strings.TrimSpace(fmt.Sprint(row["id"])) == "" {
			return "", fmt.Errorf("Kagi category unavailable in batch %s: %s", batchID, cid)
		}
		rowID := fmt.Sprint(row["id"])
		offset := 0
		for page := 0; page < 50; page++ {
			params := url.Values{
				"lang":   {language},
				"limit":  {"100"},
				"offset": {strconv.Itoa(offset)},
			}
			sURL := APIBase + "/api/batches/" + url.PathEscape(batchID) + "/categories/" + url.PathEscape(rowID) + "/stories?" + params.Encode()
			sRaw, sPayload, err := fetchJSON(sURL)
			if err != nil {
				return "", err
			}
			storiesArr, ok := sPayload["stories"].([]any)
			if !ok {
				return "", fmt.Errorf("Kagi stories response is malformed for %s", cid)
			}
			responses = append(responses, rawResp{
				kind:       "stories",
				reqURL:     sURL,
				body:       sRaw,
				categoryID: cid,
				offset:     offset,
			})
			if len(storiesArr) < 100 || len(storiesArr) == 0 {
				break
			}
			offset += len(storiesArr)
		}
	}

	createdAt := parseTime(catPayload["createdAt"])
	if createdAt == nil {
		createdAt = parseTime(latest["createdAt"])
	}
	if createdAt == nil {
		return "", errors.New("Kagi batch is missing a valid createdAt timestamp")
	}

	if err := os.MkdirAll(filepath.Dir(destination), 0o755); err != nil {
		return "", err
	}
	if err := os.MkdirAll(filepath.Join(staging, "raw"), 0o755); err != nil {
		return "", err
	}
	cleanup := true
	defer func() {
		if cleanup {
			_ = os.RemoveAll(staging)
		}
	}()

	var manifestResps []manifestResponse
	for idx, r := range responses {
		suffix := ""
		if r.kind == "stories" {
			safeCID := strings.Trim(safeCIDRE.ReplaceAllString(r.categoryID, "_"), "._")
			if safeCID == "" {
				safeCID = "category"
			}
			suffix = fmt.Sprintf("-%s-%06d", safeCID, r.offset)
		}
		rel := fmt.Sprintf("raw/%03d-%s%s.json", idx, r.kind, suffix)
		target := filepath.Join(staging, filepath.FromSlash(rel))
		if err := os.WriteFile(target, r.body, 0o644); err != nil {
			return "", err
		}
		mr := manifestResponse{
			Kind:       r.kind,
			URL:        r.reqURL,
			Path:       rel,
			SHA256:     sha256Hex(r.body),
			CategoryID: r.categoryID,
		}
		if r.kind == "stories" {
			mr.Offset = r.offset
		}
		manifestResps = append(manifestResps, mr)
	}

	if history == nil {
		history = map[string]any{"schema": 1, "stories": map[string]any{}}
	}
	histRaw, err := jsonIndentBytes(history)
	if err != nil {
		return "", err
	}
	if err := os.WriteFile(filepath.Join(staging, "history-input.json"), histRaw, 0o644); err != nil {
		return "", err
	}
	manifest := snapshotManifest{
		Schema:             SnapshotSchema,
		Kind:               "kaagu-kagi-batch",
		BatchID:            batchID,
		CreatedAt:          createdAt.Format(time.RFC3339),
		CapturedAt:         time.Now().UTC().Format(time.RFC3339),
		Language:           language,
		CategoryIDs:        append([]string(nil), categoryIDs...),
		HistoryInputSHA256: sha256Hex(histRaw),
		Responses:          manifestResps,
	}
	manifestRaw, err := jsonIndentBytes(manifest)
	if err != nil {
		return "", err
	}
	if err := os.WriteFile(filepath.Join(staging, "manifest.json"), manifestRaw, 0o644); err != nil {
		return "", err
	}
	if err := os.Rename(staging, destination); err != nil {
		return "", err
	}
	cleanup = false
	return destination, nil
}

func safeRelativePath(rel string) (string, error) {
	if rel == "" || filepath.IsAbs(rel) || strings.HasPrefix(rel, "/") || strings.HasPrefix(rel, "\\") {
		return "", errors.New("snapshot path is unsafe")
	}
	clean := filepath.Clean(filepath.FromSlash(rel))
	if clean == ".." || strings.HasPrefix(clean, ".."+string(filepath.Separator)) {
		return "", errors.New("snapshot path is unsafe")
	}
	return clean, nil
}

// LoadSnapshot verifies all SHA-256 checksums and normalizes a saved Kagi batch offline.
func LoadSnapshot(root string) (KagiCorpus, error) {
	manifestBytes, err := os.ReadFile(filepath.Join(root, "manifest.json"))
	if err != nil {
		return KagiCorpus{}, err
	}
	var manifest snapshotManifest
	if err := json.Unmarshal(manifestBytes, &manifest); err != nil {
		return KagiCorpus{}, err
	}
	if manifest.Schema != SnapshotSchema || manifest.Kind != "kaagu-kagi-batch" {
		return KagiCorpus{}, errors.New("unsupported Kagi snapshot format")
	}
	type loadedResp struct {
		meta manifestResponse
		data map[string]any
	}
	payloads := make([]loadedResp, 0, len(manifest.Responses))
	for _, meta := range manifest.Responses {
		rel, err := safeRelativePath(meta.Path)
		if err != nil {
			return KagiCorpus{}, err
		}
		raw, err := os.ReadFile(filepath.Join(root, rel))
		if err != nil {
			return KagiCorpus{}, err
		}
		if sha256Hex(raw) != meta.SHA256 {
			return KagiCorpus{}, fmt.Errorf("snapshot checksum mismatch: %s", meta.Path)
		}
		var obj map[string]any
		if err := json.Unmarshal(raw, &obj); err != nil {
			return KagiCorpus{}, fmt.Errorf("snapshot response is not a JSON object: %s", meta.Path)
		}
		payloads = append(payloads, loadedResp{meta: meta, data: obj})
	}
	histRaw, err := os.ReadFile(filepath.Join(root, "history-input.json"))
	if err != nil {
		return KagiCorpus{}, err
	}
	if sha256Hex(histRaw) != manifest.HistoryInputSHA256 {
		return KagiCorpus{}, errors.New("snapshot history input checksum mismatch")
	}

	var catPayload map[string]any
	for _, p := range payloads {
		if p.meta.Kind == "batch_categories" {
			catPayload = p.data
			break
		}
	}
	if catPayload == nil {
		return KagiCorpus{}, errors.New("snapshot has no pinned category response")
	}
	catRows := map[string]map[string]any{}
	if cats, ok := catPayload["categories"].([]any); ok {
		for _, r := range cats {
			if m, ok := r.(map[string]any); ok && m["categoryId"] != nil {
				catRows[fmt.Sprint(m["categoryId"])] = m
			}
		}
	}
	var categories []CategoryMeta
	catNames := map[string]string{}
	for _, cid := range manifest.CategoryIDs {
		row := catRows[cid]
		if row == nil {
			return KagiCorpus{}, fmt.Errorf("snapshot is missing category metadata: %s", cid)
		}
		name := cid
		if s, ok := row["categoryName"].(string); ok && strings.TrimSpace(s) != "" {
			name = s
		}
		categories = append(categories, CategoryMeta{ID: cid, Name: name})
		catNames[cid] = name
	}
	createdAt := parseTime(manifest.CreatedAt)
	if createdAt == nil {
		return KagiCorpus{}, errors.New("Kagi batch is missing a valid createdAt timestamp")
	}

	var stories []model.Story
	for _, p := range payloads {
		if p.meta.Kind != "stories" {
			continue
		}
		rawStories, _ := p.data["stories"].([]any)
		for _, rs := range rawStories {
			m, ok := rs.(map[string]any)
			if !ok {
				continue
			}
			if st, ok := NormalizeStory(m, p.meta.CategoryID, catNames[p.meta.CategoryID], *createdAt); ok {
				stories = append(stories, st)
			}
		}
	}
	merged := MergeCategoryDuplicates(stories)
	hydrated, err := loadCachedImages(root, merged)
	if err != nil {
		return KagiCorpus{}, err
	}
	return KagiCorpus{
		BatchID:      manifest.BatchID,
		CreatedAt:    *createdAt,
		Categories:   categories,
		Stories:      hydrated,
		SnapshotPath: root,
	}, nil
}

func safeKagiImageURL(raw any) string {
	u := CanonicalSourceURL(raw)
	if u == "" {
		return ""
	}
	parsed, err := url.Parse(u)
	if err != nil {
		return ""
	}
	host := strings.TrimPrefix(strings.ToLower(parsed.Hostname()), "www.")
	port := parsed.Port()
	if parsed.Scheme == "https" && host == "kagiproxy.com" && (port == "" || port == "443") {
		return u
	}
	return ""
}

func imageScore(title, summary string, cand model.ArticleImage) int {
	terms := func(s string) map[string]bool {
		out := map[string]bool{}
		for _, tok := range imageTokenRE.FindAllString(strings.ToLower(s), -1) {
			if len(tok) > 2 && !imageStopwords[tok] {
				out[tok] = true
			}
		}
		return out
	}
	weight := func(a, b map[string]bool) int {
		sum := 0
		for k := range a {
			if b[k] {
				w := len(k)
				if w > 12 {
					w = 12
				}
				sum += w
			}
		}
		return sum
	}
	tt, st := terms(title), terms(summary)
	ct := terms(cand.Caption + " " + cand.Alt)
	lt := terms(cand.SourcePageURL)
	cr := terms(cand.Credit)
	union := map[string]bool{}
	for k := range tt {
		union[k] = true
	}
	for k := range st {
		union[k] = true
	}
	return 4*weight(tt, ct) + 2*weight(st, ct) + weight(tt, lt) + weight(st, lt) + weight(union, cr)/2
}

func rankImageCandidates(title, summary string, cands []model.ArticleImage) []model.ArticleImage {
	type indexed struct {
		idx   int
		img   model.ArticleImage
		score int
	}
	rows := make([]indexed, len(cands))
	for i, c := range cands {
		rows[i] = indexed{idx: i, img: c, score: imageScore(title, summary, c)}
	}
	sort.Slice(rows, func(i, j int) bool {
		ai, aj := rows[i].img.ProvenanceType == "source_article", rows[j].img.ProvenanceType == "source_article"
		if ai != aj {
			return !ai
		}
		if rows[i].score != rows[j].score {
			return rows[i].score > rows[j].score
		}
		pi, pj := rows[i].img.ProvenanceType != "story_primary", rows[j].img.ProvenanceType != "story_primary"
		if pi != pj {
			return !pi
		}
		return rows[i].idx < rows[j].idx
	})
	var storyImgs []model.ArticleImage
	var artImg *model.ArticleImage
	for _, r := range rows {
		if r.img.ProvenanceType != "source_article" {
			storyImgs = append(storyImgs, r.img)
		} else if artImg == nil {
			cp := r.img
			artImg = &cp
		}
	}
	if artImg != nil {
		storyImgs = append(storyImgs, *artImg)
	}
	return storyImgs
}

func extractImageCandidates(raw map[string]any) []model.ArticleImage {
	var cands []model.ArticleImage
	seen := map[string]bool{}
	for _, pair := range [][2]string{{"primary_image", "story_primary"}, {"secondary_image", "story_secondary"}} {
		m, ok := raw[pair[0]].(map[string]any)
		if !ok {
			continue
		}
		u := safeKagiImageURL(m["url"])
		if u == "" || seen[u] {
			continue
		}
		seen[u] = true
		capStr, _ := m["caption"].(string)
		capStr = strings.TrimSpace(capStr)
		cred, _ := m["credit"].(string)
		cred = strings.TrimSpace(cred)
		alt := capStr
		if alt == "" {
			alt = "Story image"
		}
		cands = append(cands, model.ArticleImage{
			SourceURL:      u,
			Alt:            alt,
			Caption:        capStr,
			Credit:         cred,
			SourcePageURL:  CanonicalSourceURL(m["link"]),
			ProvenanceType: pair[1],
		})
	}
	if arts, ok := raw["articles"].([]any); ok {
		for _, a := range arts {
			m, ok := a.(map[string]any)
			if !ok {
				continue
			}
			u := safeKagiImageURL(m["image"])
			if u == "" || seen[u] {
				continue
			}
			capStr, _ := m["image_caption"].(string)
			capStr = strings.TrimSpace(capStr)
			cred := ""
			for _, k := range []string{"image_credit", "image_credit_name", "credit"} {
				if v, ok := m[k].(string); ok && strings.TrimSpace(v) != "" {
					cred = strings.TrimSpace(v)
					break
				}
			}
			alt := capStr
			if alt == "" {
				if v, ok := m["title"].(string); ok && strings.TrimSpace(v) != "" {
					alt = strings.TrimSpace(v)
				} else if v, ok := raw["title"].(string); ok && strings.TrimSpace(v) != "" {
					alt = strings.TrimSpace(v)
				} else {
					alt = "Story image"
				}
			}
			cands = append(cands, model.ArticleImage{
				SourceURL:      u,
				Alt:            alt,
				Caption:        capStr,
				Credit:         cred,
				SourcePageURL:  CanonicalSourceURL(m["link"]),
				ProvenanceType: "source_article",
			})
			break
		}
	}
	return cands
}

func readImageCache(root string) (map[string]imageCacheEntry, error) {
	path := filepath.Join(root, "image-cache", "manifest.json")
	raw, err := os.ReadFile(path)
	if os.IsNotExist(err) {
		return map[string]imageCacheEntry{}, nil
	}
	if err != nil {
		return nil, err
	}
	var m imageCacheManifest
	if err := json.Unmarshal(raw, &m); err != nil {
		return nil, err
	}
	if m.Schema != ImageCacheSchema || m.Entries == nil {
		return nil, errors.New("unsupported Kagi image cache format")
	}
	return m.Entries, nil
}

func writeImageCache(root string, entries map[string]imageCacheEntry) error {
	path := filepath.Join(root, "image-cache", "manifest.json")
	raw, err := jsonIndentBytes(imageCacheManifest{Schema: ImageCacheSchema, Entries: entries})
	if err != nil {
		return err
	}
	return config.AtomicWriteFile(path, raw, 0o644)
}

// AttachCachedImages loads any cached selected images from root into stories.
func AttachCachedImages(root string, stories []model.Story) ([]model.Story, error) {
	return loadCachedImages(root, stories)
}

func loadCachedImages(root string, stories []model.Story) ([]model.Story, error) {
	entries, err := readImageCache(root)
	if err != nil || len(entries) == 0 {
		return stories, err
	}
	out := make([]model.Story, len(stories))
	for i, s := range stories {
		out[i] = s
		if len(s.ImageCandidates) == 0 {
			continue
		}
		imgs := make([]model.ArticleImage, len(s.ImageCandidates))
		for j, cand := range s.ImageCandidates {
			imgs[j] = cand
			ent, ok := entries[cand.SourceURL]
			if !ok || ent.Status != "embedded" {
				continue
			}
			rel, err := safeRelativePath(ent.Path)
			if err != nil {
				return nil, err
			}
			data, err := os.ReadFile(filepath.Join(root, rel))
			if err != nil {
				return nil, err
			}
			if len(data) > images.MaxPackagedBytes || sha256Hex(data) != ent.SHA256 || (ent.MediaType != "image/jpeg" && ent.MediaType != "image/png") {
				return nil, fmt.Errorf("image cache checksum mismatch: %s", ent.Path)
			}
			imgs[j].Data = data
			imgs[j].MediaType = ent.MediaType
			imgs[j].Width = ent.Width
			imgs[j].Height = ent.Height
		}
		out[i].ImageCandidates = imgs
	}
	return out, nil
}

// StoriesNeedingImages returns selected Kagi stories whose candidate images are not yet cached.
func StoriesNeedingImages(root string, stories []model.Story) ([]model.Story, error) {
	entries, err := readImageCache(root)
	if err != nil {
		return nil, err
	}
	var pending []model.Story
	for _, s := range stories {
		for _, cand := range s.ImageCandidates {
			if ent, ok := entries[cand.SourceURL]; ok {
				if ent.Status == "embedded" {
					break
				}
				if ent.Status == "failed" {
					continue
				}
			}
			pending = append(pending, s)
			break
		}
	}
	return pending, nil
}

// CaptureSelectedImages downloads only selected Kagi-supplied images and caches results for replay.
func CaptureSelectedImages(ctx context.Context, client *http.Client, root string, selected []model.Story) error {
	corpus, err := LoadSnapshot(root)
	if err != nil {
		return err
	}
	urls := map[string]bool{}
	for _, s := range selected {
		for _, c := range s.ImageCandidates {
			urls[c.SourceURL] = true
		}
	}
	var stories []model.Story
	known := map[string]bool{}
	for _, s := range corpus.Stories {
		for _, c := range s.ImageCandidates {
			if urls[c.SourceURL] {
				stories = append(stories, s)
				known[s.ID] = true
				break
			}
		}
	}
	for _, s := range selected {
		if !known[s.ID] && len(s.ImageCandidates) > 0 {
			stories = append(stories, s)
		}
	}
	entries, err := readImageCache(root)
	if err != nil {
		return err
	}
	if client == nil {
		client = netguard.NewPublicClient(5*time.Second, 20*time.Second, false)
	}
	for _, story := range stories {
		for _, cand := range story.ImageCandidates {
			u := safeKagiImageURL(cand.SourceURL)
			if u == "" {
				entries[cand.SourceURL] = imageCacheEntry{Status: "failed", Reason: "rejected image URL"}
				_ = writeImageCache(root, entries)
				continue
			}
			if ent, ok := entries[u]; ok {
				if ent.Status == "embedded" {
					break
				}
				if ent.Status == "failed" {
					continue
				}
			}
			body, hdr, _, err := netguard.FetchBytes(ctx, client, u, netguard.FetchOptions{
				MaxBytes:        images.MaxDownloadBytes,
				FollowRedirects: false,
				Headers:         map[string]string{"User-Agent": "agu/0.1", "Accept": "image/jpeg, image/png, image/webp"},
			})
			if err != nil {
				entries[u] = imageCacheEntry{Status: "failed", Reason: netguard.SafeError(err)}
				_ = writeImageCache(root, entries)
				continue
			}
			img, err := images.PrepareImage(cand, body, hdr.Get("Content-Type"), images.MaxDimension, false, true)
			if err != nil {
				entries[u] = imageCacheEntry{Status: "failed", Reason: netguard.SafeError(err)}
				_ = writeImageCache(root, entries)
				continue
			}
			digest := sha256Hex(img.Data)
			ext := "png"
			if img.MediaType == "image/jpeg" {
				ext = "jpg"
			}
			rel := fmt.Sprintf("image-cache/%s.%s", digest, ext)
			target := filepath.Join(root, filepath.FromSlash(rel))
			if _, err := os.Stat(target); os.IsNotExist(err) {
				if err := config.AtomicWriteFile(target, img.Data, 0o644); err != nil {
					return err
				}
			}
			entries[u] = imageCacheEntry{
				Status:    "embedded",
				Path:      rel,
				SHA256:    digest,
				MediaType: img.MediaType,
				Width:     img.Width,
				Height:    img.Height,
			}
			if err := writeImageCache(root, entries); err != nil {
				return err
			}
			break
		}
	}
	return nil
}

func optionalStrings(v any) []string {
	switch x := v.(type) {
	case string:
		if strings.TrimSpace(x) != "" {
			return []string{strings.TrimSpace(x)}
		}
	case []any:
		var out []string
		for _, el := range x {
			if s, ok := el.(string); ok && strings.TrimSpace(s) != "" {
				out = append(out, strings.TrimSpace(s))
			}
		}
		return out
	}
	return nil
}

func addSource(items map[string]model.Item, order *[]string, rawURL any, title, domain, author, published any, seenAt time.Time) *model.Item {
	canonical := CanonicalSourceURL(rawURL)
	if canonical == "" {
		return nil
	}
	key := sha256Hex([]byte(canonical))
	if existing, ok := items[key]; ok {
		return &existing
	}
	host := ""
	if d, ok := domain.(string); ok && strings.TrimSpace(d) != "" {
		host = strings.ToLower(strings.TrimSpace(d))
	} else if u, err := url.Parse(canonical); err == nil {
		host = strings.ToLower(u.Hostname())
	}
	titleStr := host
	if t, ok := title.(string); ok && strings.TrimSpace(t) != "" {
		titleStr = strings.TrimSpace(t)
	}
	if titleStr == "" {
		titleStr = canonical
	}
	authorStr := ""
	if a, ok := author.(string); ok && strings.TrimSpace(a) != "" {
		authorStr = strings.TrimSpace(a)
	}
	srcName := host
	if srcName == "" {
		srcName = "Source"
	}
	it := model.Item{
		Key:          key,
		SourceID:     host,
		SourceName:   srcName,
		SourceItemID: canonical,
		CanonicalURL: canonical,
		Title:        titleStr,
		Author:       authorStr,
		PublishedAt:  parseTime(published),
		FirstSeenAt:  seenAt.UTC(),
	}
	items[key] = it
	*order = append(*order, key)
	return &it
}

func extractCitations(s string, byDomain map[string][]model.Item) (string, []model.StoryCitation) {
	locs := citationRE.FindAllStringSubmatchIndex(s, -1)
	if len(locs) == 0 {
		return s, nil
	}
	var out strings.Builder
	var cites []model.StoryCitation
	cursor := 0
	for _, loc := range locs {
		prefix := s[cursor:loc[0]]
		out.WriteString(prefix)
		dom := strings.ToLower(s[loc[2]:loc[3]])
		num, _ := strconv.Atoi(s[loc[4]:loc[5]])
		bare := strings.TrimPrefix(dom, "www.")
		cands := byDomain[dom]
		if len(cands) == 0 {
			cands = byDomain[bare]
		}
		if len(cands) == 0 {
			var matches [][]model.Item
			for k, rows := range byDomain {
				if strings.HasPrefix(k, bare+".") {
					matches = append(matches, rows)
				}
			}
			if len(matches) == 1 {
				cands = matches[0]
			}
		}
		if num >= 1 && num <= len(cands) {
			cites = append(cites, model.StoryCitation{SourceItemKey: cands[num-1].Key, CharOffset: len([]rune(out.String()))})
		} else {
			out.WriteString(s[loc[0]:loc[1]])
		}
		cursor = loc[1]
	}
	out.WriteString(s[cursor:])
	return out.String(), cites
}

// NormalizeStory converts one raw Kagi story JSON map into a canonical model.Story.
func NormalizeStory(raw map[string]any, categoryID, categoryName string, batchCreatedAt time.Time) (model.Story, bool) {
	title, ok1 := raw["title"].(string)
	summary, ok2 := raw["short_summary"].(string)
	if !ok1 || !ok2 || strings.TrimSpace(title) == "" || strings.TrimSpace(summary) == "" {
		return model.Story{}, false
	}
	title = strings.TrimSpace(title)
	sourceItems := map[string]model.Item{}
	var sourceOrder []string
	byDomain := map[string][]model.Item{}
	if arts, ok := raw["articles"].([]any); ok {
		for _, a := range arts {
			m, ok := a.(map[string]any)
			if !ok {
				continue
			}
			it := addSource(sourceItems, &sourceOrder, m["link"], m["title"], m["domain"], m["author"], m["date"], batchCreatedAt)
			if it != nil {
				dom := ""
				if d, ok := m["domain"].(string); ok && strings.TrimSpace(d) != "" {
					dom = strings.ToLower(strings.TrimSpace(d))
				} else if u, err := url.Parse(it.CanonicalURL); err == nil {
					dom = strings.ToLower(u.Hostname())
				}
				byDomain[dom] = append(byDomain[dom], *it)
				bare := strings.TrimPrefix(dom, "www.")
				if bare != dom {
					byDomain[bare] = byDomain[dom]
				}
			}
		}
	}
	if len(sourceItems) == 0 {
		return model.Story{}, false
	}

	var blocks []model.StoryContentBlock
	for _, para := range paraSplitRE.Split(strings.TrimSpace(summary), -1) {
		txt, cites := extractCitations(para, byDomain)
		if strings.TrimSpace(txt) != "" {
			blocks = append(blocks, model.StoryContentBlock{Kind: "summary", Text: strings.TrimSpace(txt), Citations: cites})
		}
	}
	for _, val := range optionalStrings(raw["talking_points"]) {
		txt, cites := extractCitations(val, byDomain)
		blocks = append(blocks, model.StoryContentBlock{Kind: "talking_point", Text: strings.TrimSpace(txt), Heading: "Talking points", Citations: cites})
	}
	if timeline, ok := raw["timeline"].([]any); ok {
		for _, entry := range timeline {
			var disp, iso, content string
			switch e := entry.(type) {
			case map[string]any:
				if d, ok := e["date"].(string); ok {
					disp = strings.TrimSpace(d)
				}
				if i, ok := e["date_iso"].(string); ok {
					iso = strings.TrimSpace(i)
				}
				if c, ok := e["content"].(string); ok {
					content = c
				}
			case string:
				if left, right, ok := strings.Cut(e, "::"); ok {
					disp = strings.TrimSpace(left)
					content = right
				}
			}
			if strings.TrimSpace(content) != "" {
				txt, cites := extractCitations(content, byDomain)
				blocks = append(blocks, model.StoryContentBlock{Kind: "timeline", Text: strings.TrimSpace(txt), Heading: "Timeline", DisplayDate: disp, ISODate: iso, Citations: cites})
			}
		}
	}
	if persps, ok := raw["perspectives"].([]any); ok {
		for _, p := range persps {
			m, ok := p.(map[string]any)
			if !ok {
				continue
			}
			ptxt, ok := m["text"].(string)
			if !ok {
				continue
			}
			txt, cites := extractCitations(ptxt, byDomain)
			if srcs, ok := m["sources"].([]any); ok {
				for _, ref := range srcs {
					if rm, ok := ref.(map[string]any); ok {
						if it := addSource(sourceItems, &sourceOrder, rm["url"], rm["name"], rm["name"], nil, nil, batchCreatedAt); it != nil {
							cites = append(cites, model.StoryCitation{SourceItemKey: it.Key, CharOffset: len([]rune(txt))})
						}
					}
				}
			}
			blocks = append(blocks, model.StoryContentBlock{Kind: "perspective", Text: strings.TrimSpace(txt), Heading: "Perspectives", Citations: cites})
		}
	}
	for _, bf := range blockFields {
		for _, val := range optionalStrings(raw[bf.key]) {
			txt, cites := extractCitations(val, byDomain)
			blocks = append(blocks, model.StoryContentBlock{Kind: bf.kind, Text: strings.TrimSpace(txt), Heading: bf.heading, Citations: cites})
		}
	}
	if quote, ok := raw["quote"].(string); ok && strings.TrimSpace(quote) != "" {
		var attrParts []string
		for _, k := range []string{"quote_author", "quote_attribution"} {
			if v, ok := raw[k].(string); ok && strings.TrimSpace(v) != "" {
				attrParts = append(attrParts, strings.TrimSpace(v))
			}
		}
		attr := strings.Join(attrParts, ", ")
		txt, cites := extractCitations(quote, byDomain)
		if raw["quote_source_url"] != nil {
			qTitle := any(attr)
			if attr == "" {
				qTitle = raw["quote_source_domain"]
			}
			if it := addSource(sourceItems, &sourceOrder, raw["quote_source_url"], qTitle, raw["quote_source_domain"], nil, nil, batchCreatedAt); it != nil {
				cites = append(cites, model.StoryCitation{SourceItemKey: it.Key, CharOffset: len([]rune(txt))})
			}
		}
		blocks = append(blocks, model.StoryContentBlock{Kind: "quote", Text: strings.TrimSpace(txt), Heading: attr, Citations: cites})
	}
	if corrs, ok := raw["corrections"].([]any); ok {
		for _, c := range corrs {
			if cm, ok := c.(map[string]any); ok {
				if note, ok := cm["note"].(string); ok && strings.TrimSpace(note) != "" {
					iso, _ := cm["appliedAt"].(string)
					blocks = append(blocks, model.StoryContentBlock{Kind: "context", Text: strings.TrimSpace(note), Heading: "Correction", ISODate: iso})
				}
			}
		}
	}

	var urls []string
	orderedItems := make([]model.Item, 0, len(sourceOrder))
	for _, k := range sourceOrder {
		it := sourceItems[k]
		orderedItems = append(orderedItems, it)
		if it.CanonicalURL != "" {
			urls = append(urls, it.CanonicalURL)
		}
	}
	sort.Strings(urls)
	if len(urls) == 0 || len(blocks) == 0 {
		return model.Story{}, false
	}
	topics := []string{categoryName}
	if sub, ok := raw["category"].(string); ok && strings.TrimSpace(sub) != "" && !strings.EqualFold(strings.TrimSpace(sub), categoryName) {
		topics = append(topics, strings.TrimSpace(sub))
	}
	var locs []string
	if loc, ok := raw["location"].(string); ok && strings.TrimSpace(loc) != "" {
		locs = []string{strings.TrimSpace(loc)}
	}
	var sumParts []string
	for _, b := range blocks {
		if b.Kind == "summary" {
			sumParts = append(sumParts, b.Text)
		}
	}
	rawID := ""
	if raw["id"] != nil {
		rawID = fmt.Sprint(raw["id"])
	}
	return model.Story{
		ID:               "kaagu:" + sha256Hex([]byte(strings.Join(urls, "\n"))),
		Title:            title,
		SourceItems:      orderedItems,
		Topics:           topics,
		Locations:        locs,
		Scope:            "global",
		PublicImportance: 1,
		Confidence:       2,
		ContentBlocks:    blocks,
		Provenance:       []model.StoryProvenance{{SourceSystem: "kagi-news", RecordID: rawID, GroupID: categoryID, GroupLabel: categoryName}},
		ImageCandidates:  rankImageCandidates(title, strings.Join(sumParts, " "), extractImageCandidates(raw)),
	}, true
}

// MergeCategoryDuplicates merges Kagi stories across categories that share >=2 and >=50% canonical source URLs.
func MergeCategoryDuplicates(stories []model.Story) []model.Story {
	n := len(stories)
	if n <= 1 {
		return append([]model.Story(nil), stories...)
	}
	parent := make([]int, n)
	urlSets := make([]map[string]bool, n)
	for i, s := range stories {
		parent[i] = i
		u := map[string]bool{}
		for _, it := range s.SourceItems {
			if it.CanonicalURL != "" {
				u[it.CanonicalURL] = true
			}
		}
		urlSets[i] = u
	}
	var find func(int) int
	find = func(x int) int {
		for parent[x] != x {
			parent[x] = parent[parent[x]]
			x = parent[x]
		}
		return x
	}
	for i := 0; i < n; i++ {
		for j := i + 1; j < n; j++ {
			shared := 0
			for u := range urlSets[i] {
				if urlSets[j][u] {
					shared++
				}
			}
			smaller := len(urlSets[i])
			if len(urlSets[j]) < smaller {
				smaller = len(urlSets[j])
			}
			if shared >= 2 && smaller > 0 && float64(shared)/float64(smaller) >= 0.5 {
				ri, rj := find(i), find(j)
				if ri != rj {
					parent[rj] = ri
				}
			}
		}
	}
	var groupOrder []int
	groups := map[int][]model.Story{}
	for i, s := range stories {
		r := find(i)
		if _, ok := groups[r]; !ok {
			groupOrder = append(groupOrder, r)
		}
		groups[r] = append(groups[r], s)
	}
	out := make([]model.Story, 0, len(groupOrder))
	for _, r := range groupOrder {
		g := groups[r]
		if len(g) == 1 {
			out = append(out, g[0])
			continue
		}
		rep := g[0]
		scoreStory := func(s model.Story) (int, int, string) {
			nonSrc, chars := 0, 0
			for _, b := range s.ContentBlocks {
				if b.Kind != "sources" {
					nonSrc++
				}
				chars += len(b.Text)
			}
			return nonSrc, chars, s.ID
		}
		for _, s := range g[1:] {
			a1, a2, a3 := scoreStory(s)
			b1, b2, b3 := scoreStory(rep)
			if a1 > b1 || (a1 == b1 && (a2 > b2 || (a2 == b2 && a3 > b3))) {
				rep = s
			}
		}
		itemMap := map[string]model.Item{}
		var itemOrder []string
		var blocks []model.StoryContentBlock
		blockSeen := map[string]bool{}
		imgMap := map[string]model.ArticleImage{}
		var imgOrder []string
		var topics, locs []string
		topicSeen, locSeen := map[string]bool{}, map[string]bool{}
		var provs []model.StoryProvenance
		provSeen := map[string]bool{}

		for _, s := range g {
			for _, it := range s.SourceItems {
				if _, ok := itemMap[it.Key]; !ok {
					itemOrder = append(itemOrder, it.Key)
				}
				itemMap[it.Key] = it
			}
			for _, b := range s.ContentBlocks {
				bk := b.Kind + "\x00" + b.Heading + "\x00" + b.DisplayDate + "\x00" + b.ISODate + "\x00" + b.Text
				if !blockSeen[bk] {
					blockSeen[bk] = true
					blocks = append(blocks, b)
				}
			}
			for _, img := range s.ImageCandidates {
				if _, ok := imgMap[img.SourceURL]; !ok {
					imgOrder = append(imgOrder, img.SourceURL)
				}
				imgMap[img.SourceURL] = img
			}
			for _, t := range s.Topics {
				if !topicSeen[t] {
					topicSeen[t] = true
					topics = append(topics, t)
				}
			}
			for _, l := range s.Locations {
				if !locSeen[l] {
					locSeen[l] = true
					locs = append(locs, l)
				}
			}
			for _, p := range s.Provenance {
				pk := p.SourceSystem + "\x00" + p.RecordID + "\x00" + p.GroupID + "\x00" + p.GroupLabel
				if !provSeen[pk] {
					provSeen[pk] = true
					provs = append(provs, p)
				}
			}
		}
		var mergedItems []model.Item
		urlSet := map[string]bool{}
		for _, k := range itemOrder {
			it := itemMap[k]
			mergedItems = append(mergedItems, it)
			if it.CanonicalURL != "" {
				urlSet[it.CanonicalURL] = true
			}
		}
		var mergedURLs []string
		for u := range urlSet {
			mergedURLs = append(mergedURLs, u)
		}
		sort.Strings(mergedURLs)
		var imgs []model.ArticleImage
		for _, u := range imgOrder {
			imgs = append(imgs, imgMap[u])
		}
		var sumParts []string
		for _, b := range blocks {
			if b.Kind == "summary" {
				sumParts = append(sumParts, b.Text)
			}
		}
		merged := rep
		merged.ID = "kaagu:" + sha256Hex([]byte(strings.Join(mergedURLs, "\n")))
		merged.SourceItems = mergedItems
		merged.Topics = topics
		merged.Locations = locs
		merged.ContentBlocks = blocks
		merged.Provenance = provs
		merged.ImageCandidates = rankImageCandidates(rep.Title, strings.Join(sumParts, " "), imgs)
		out = append(out, merged)
	}
	return out
}
