// Package state implements agu's atomic SQLite WAL state store for feed conditional-GET
// caching, multilingual story continuity, and edition ledger history.
// Schema matches agu's canonical var/agu.sqlite3 1:1 for zero-migration upgrades.
package state

import (
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"time"

	_ "modernc.org/sqlite"

	"github.com/drinduka383/agu/internal/feeds"
	"github.com/drinduka383/agu/internal/text"
)

const StateSnapshotSchema = 2

const schemaSQL = `
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS feed_cache (
    feed_id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    etag TEXT,
    last_modified TEXT,
    feed_body BLOB,
    last_fetched_at TEXT NOT NULL,
    last_error TEXT,
    item_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS published_stories (
    story_key TEXT PRIMARY KEY,
    canonical_url TEXT,
    doi TEXT,
    title TEXT NOT NULL,
    language TEXT,
    provider TEXT NOT NULL,
    published_at TEXT,
    first_published_in TEXT NOT NULL,
    last_published_in TEXT NOT NULL,
    update_fingerprint TEXT NOT NULL,
    update_claims_json TEXT NOT NULL,
    source_urls_json TEXT NOT NULL,
    title_tokens_json TEXT NOT NULL,
    content_hash TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_published_canonical_url ON published_stories(canonical_url);
CREATE INDEX IF NOT EXISTS idx_published_doi ON published_stories(doi);
CREATE INDEX IF NOT EXISTS idx_published_last_in ON published_stories(last_published_in);

CREATE TABLE IF NOT EXISTS editions (
    edition_id TEXT PRIMARY KEY,
    issue_date TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    title TEXT NOT NULL,
    epub_path TEXT NOT NULL,
    epub_sha256 TEXT NOT NULL,
    snapshot_dir TEXT NOT NULL,
    reading_seconds INTEGER NOT NULL,
    story_count INTEGER NOT NULL,
    kagi_batch_id TEXT,
    kagi_batch_created_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_editions_generated ON editions(generated_at);

CREATE TABLE IF NOT EXISTS edition_stories (
    edition_id TEXT NOT NULL REFERENCES editions(edition_id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    story_key TEXT NOT NULL,
    section TEXT NOT NULL,
    title TEXT NOT NULL,
    provider TEXT NOT NULL,
    language TEXT,
    reading_seconds INTEGER NOT NULL,
    PRIMARY KEY (edition_id, position)
);
`

// PriorStory is one entry in state-input.json / published_stories.
type PriorStory struct {
	StoryKey          string       `json:"story_key"`
	CanonicalURL      string       `json:"canonical_url,omitempty"`
	DOI               string       `json:"doi,omitempty"`
	Title             string       `json:"title"`
	Language          string       `json:"language,omitempty"`
	Provider          string       `json:"provider"`
	PublishedAt       string       `json:"published_at,omitempty"`
	FirstPublishedIn  string       `json:"first_published_in"`
	LastPublishedIn   string       `json:"last_published_in"`
	UpdateFingerprint string       `json:"update_fingerprint"`
	UpdateClaims      []text.Claim `json:"update_claims"`
	SourceURLs        []string     `json:"source_urls"`
	TitleTokens       []string     `json:"title_tokens"`
	ContentHash       string       `json:"content_hash"`
}

// ContinuitySnapshot is the immutable snapshot input captured alongside each edition.
type ContinuitySnapshot struct {
	Schema  int                   `json:"schema"`
	Stories map[string]PriorStory `json:"stories"`
}

// LedgerStory is one story recorded when committing a built edition.
type LedgerStory struct {
	StoryKey            string       `json:"story_key"`
	CanonicalURL        string       `json:"canonical_url,omitempty"`
	DOI                 string       `json:"doi,omitempty"`
	Title               string       `json:"title"`
	Language            string       `json:"language,omitempty"`
	Provider            string       `json:"provider"`
	Section             string       `json:"section"`
	PublishedAt         string       `json:"published_at,omitempty"`
	ReadingSeconds      int          `json:"reading_seconds"`
	UpdateClaims        []text.Claim `json:"update_claims"`
	SourceURLs          []string     `json:"source_urls"`
	ContentHash         string       `json:"content_hash"`
	FreshSinceKagiBatch bool         `json:"fresh_since_kagi_batch"`
	Continuity          string       `json:"continuity"`
	HasImage            bool         `json:"has_image"`
}

// AguState wraps the SQLite WAL database.
type AguState struct {
	Path string
	db   *sql.DB
}

// Open opens (and initializes if needed) an agu SQLite WAL database.
func Open(path string) (*AguState, error) {
	abs, err := filepath.Abs(path)
	if err != nil {
		return nil, err
	}
	if err := os.MkdirAll(filepath.Dir(abs), 0o755); err != nil {
		return nil, err
	}
	db, err := sql.Open("sqlite", abs)
	if err != nil {
		return nil, err
	}
	db.SetMaxOpenConns(1)
	if _, err := db.Exec("PRAGMA journal_mode = WAL; PRAGMA busy_timeout = 5000;"); err != nil {
		db.Close()
		return nil, err
	}
	if _, err := db.Exec(schemaSQL); err != nil {
		db.Close()
		return nil, err
	}
	return &AguState{Path: abs, db: db}, nil
}

func (s *AguState) Close() error {
	if s == nil || s.db == nil {
		return nil
	}
	return s.db.Close()
}

// SourceStates loads cached feed conditional-GET headers and bodies.
func (s *AguState) SourceStates() (map[string]feeds.SourceState, error) {
	rows, err := s.db.Query("SELECT feed_id, url, etag, last_modified, feed_body FROM feed_cache")
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := map[string]feeds.SourceState{}
	for rows.Next() {
		var id, u string
		var etag, lastMod sql.NullString
		var body []byte
		if err := rows.Scan(&id, &u, &etag, &lastMod, &body); err != nil {
			return nil, err
		}
		out[id] = feeds.SourceState{
			URL:          u,
			ETag:         etag.String,
			LastModified: lastMod.String,
			Body:         body,
		}
	}
	return out, rows.Err()
}

// SaveFeedResults updates feed_cache atomically inside a transaction.
func (s *AguState) SaveFeedResults(results []feeds.FeedResult, now time.Time) error {
	ts := now.UTC().Format(time.RFC3339)
	tx, err := s.db.Begin()
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback() }()
	stmt, err := tx.Prepare(`
		INSERT INTO feed_cache(
			feed_id, url, etag, last_modified, feed_body,
			last_fetched_at, last_error, item_count
		) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
		ON CONFLICT(feed_id) DO UPDATE SET
			url=excluded.url,
			etag=COALESCE(excluded.etag, feed_cache.etag),
			last_modified=COALESCE(excluded.last_modified, feed_cache.last_modified),
			feed_body=COALESCE(excluded.feed_body, feed_cache.feed_body),
			last_fetched_at=excluded.last_fetched_at,
			last_error=excluded.last_error,
			item_count=excluded.item_count`)
	if err != nil {
		return err
	}
	defer stmt.Close()
	for _, r := range results {
		var body any
		if len(r.Body) > 0 {
			body = r.Body
		}
		if _, err := stmt.Exec(r.Feed.ID, r.Feed.URL, nullStr(r.ETag), nullStr(r.LastModified), body, ts, nullStr(r.Error), len(r.Items)); err != nil {
			return err
		}
	}
	return tx.Commit()
}

// ContinuitySnapshot exports all published_stories for snapshot capture.
func (s *AguState) ContinuitySnapshot() (ContinuitySnapshot, error) {
	rows, err := s.db.Query(`
		SELECT story_key, canonical_url, doi, title, language, provider,
		       published_at, first_published_in, last_published_in,
		       update_fingerprint, update_claims_json, source_urls_json,
		       title_tokens_json, content_hash
		FROM published_stories
		ORDER BY story_key`)
	if err != nil {
		return ContinuitySnapshot{}, err
	}
	defer rows.Close()
	stories := map[string]PriorStory{}
	for rows.Next() {
		var ps PriorStory
		var canon, doi, lang, pubAt sql.NullString
		var claimsJSON, urlsJSON, toksJSON string
		if err := rows.Scan(
			&ps.StoryKey, &canon, &doi, &ps.Title, &lang, &ps.Provider,
			&pubAt, &ps.FirstPublishedIn, &ps.LastPublishedIn,
			&ps.UpdateFingerprint, &claimsJSON, &urlsJSON, &toksJSON, &ps.ContentHash,
		); err != nil {
			return ContinuitySnapshot{}, err
		}
		ps.CanonicalURL = canon.String
		ps.DOI = doi.String
		ps.Language = lang.String
		ps.PublishedAt = pubAt.String
		_ = json.Unmarshal([]byte(claimsJSON), &ps.UpdateClaims)
		_ = json.Unmarshal([]byte(urlsJSON), &ps.SourceURLs)
		_ = json.Unmarshal([]byte(toksJSON), &ps.TitleTokens)
		stories[ps.StoryKey] = ps
	}
	return ContinuitySnapshot{Schema: StateSnapshotSchema, Stories: stories}, rows.Err()
}

// RecordEdition commits one published edition and updates published_stories atomically.
func (s *AguState) RecordEdition(
	editionID, issueDate string,
	generatedAt time.Time,
	title, epubPath, epubSHA256, snapshotDir string,
	readingSeconds int,
	stories []LedgerStory,
	kagiBatchID, kagiBatchCreatedAt string,
) error {
	ts := generatedAt.UTC().Format(time.RFC3339)
	absEPUB, _ := filepath.Abs(epubPath)
	absSnap, _ := filepath.Abs(snapshotDir)

	tx, err := s.db.Begin()
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback() }()

	if _, err := tx.Exec(`
		INSERT INTO editions(
			edition_id, issue_date, generated_at, title, epub_path,
			epub_sha256, snapshot_dir, reading_seconds, story_count,
			kagi_batch_id, kagi_batch_created_at
		) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
		ON CONFLICT(edition_id) DO UPDATE SET
			epub_path=excluded.epub_path,
			epub_sha256=excluded.epub_sha256,
			snapshot_dir=excluded.snapshot_dir,
			reading_seconds=excluded.reading_seconds,
			story_count=excluded.story_count`,
		editionID, issueDate, ts, title, absEPUB, epubSHA256, absSnap,
		readingSeconds, len(stories), nullStr(kagiBatchID), nullStr(kagiBatchCreatedAt),
	); err != nil {
		return err
	}
	if _, err := tx.Exec("DELETE FROM edition_stories WHERE edition_id = ?", editionID); err != nil {
		return err
	}

	for pos, st := range stories {
		if _, err := tx.Exec(`
			INSERT INTO edition_stories(
				edition_id, position, story_key, section, title,
				provider, language, reading_seconds
			) VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
			editionID, pos+1, st.StoryKey, st.Section, st.Title, st.Provider, nullStr(st.Language), st.ReadingSeconds,
		); err != nil {
			return err
		}

		var firstIn, priorClaimsJSON, priorURLsJSON string
		err := tx.QueryRow(`
			SELECT first_published_in, update_claims_json, source_urls_json
			FROM published_stories WHERE story_key = ?`, st.StoryKey).Scan(&firstIn, &priorClaimsJSON, &priorURLsJSON)
		var priorClaims []text.Claim
		var priorURLs []string
		if err == nil {
			_ = json.Unmarshal([]byte(priorClaimsJSON), &priorClaims)
			_ = json.Unmarshal([]byte(priorURLsJSON), &priorURLs)
		} else {
			firstIn = ts
		}
		mergedClaims := text.MergeUpdateClaims(priorClaims, st.UpdateClaims)
		urlSet := map[string]bool{}
		for _, u := range priorURLs {
			if u != "" {
				urlSet[u] = true
			}
		}
		for _, u := range st.SourceURLs {
			if u != "" {
				urlSet[u] = true
			}
		}
		if st.CanonicalURL != "" {
			urlSet[st.CanonicalURL] = true
		}
		var mergedURLs []string
		for u := range urlSet {
			mergedURLs = append(mergedURLs, u)
		}
		sort.Strings(mergedURLs)
		if mergedURLs == nil {
			mergedURLs = []string{}
		}
		if mergedClaims == nil {
			mergedClaims = []text.Claim{}
		}

		tokSet := text.TitleTokens(st.Title)
		tokens := make([]string, 0, len(tokSet))
		for t := range tokSet {
			tokens = append(tokens, t)
		}
		sort.Strings(tokens)

		fp := text.UpdateFingerprint(mergedClaims)
		ch := st.ContentHash
		if ch == "" {
			sum := sha256.Sum256([]byte(st.Title))
			ch = hex.EncodeToString(sum[:])
		}
		claimsBytes, _ := json.Marshal(mergedClaims)
		urlsBytes, _ := json.Marshal(mergedURLs)
		toksBytes, _ := json.Marshal(tokens)

		if _, err := tx.Exec(`
			INSERT INTO published_stories(
				story_key, canonical_url, doi, title, language, provider,
				published_at, first_published_in, last_published_in,
				update_fingerprint, update_claims_json, source_urls_json,
				title_tokens_json, content_hash
			) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
			ON CONFLICT(story_key) DO UPDATE SET
				canonical_url=COALESCE(excluded.canonical_url, published_stories.canonical_url),
				doi=COALESCE(excluded.doi, published_stories.doi),
				title=excluded.title,
				language=COALESCE(excluded.language, published_stories.language),
				provider=excluded.provider,
				published_at=COALESCE(excluded.published_at, published_stories.published_at),
				last_published_in=excluded.last_published_in,
				update_fingerprint=excluded.update_fingerprint,
				update_claims_json=excluded.update_claims_json,
				source_urls_json=excluded.source_urls_json,
				title_tokens_json=excluded.title_tokens_json,
				content_hash=excluded.content_hash`,
			st.StoryKey, nullStr(st.CanonicalURL), nullStr(st.DOI), st.Title, nullStr(st.Language),
			st.Provider, nullStr(st.PublishedAt), firstIn, ts, fp,
			string(claimsBytes), string(urlsBytes), string(toksBytes), ch,
		); err != nil {
			return err
		}
	}
	return tx.Commit()
}

// ImportLegacyHistory imports a schema-1 history.json file idempotently.
func (s *AguState) ImportLegacyHistory(historyJSONPath string) (int, error) {
	raw, err := os.ReadFile(historyJSONPath)
	if err != nil {
		return 0, err
	}
	var payload struct {
		Schema  int `json:"schema"`
		Stories map[string]struct {
			Title             string       `json:"title"`
			PublishedIn       string       `json:"published_in"`
			SourceURLs        []string     `json:"source_urls"`
			UpdateClaims      []text.Claim `json:"update_claims"`
			UpdateFingerprint string       `json:"update_fingerprint"`
		} `json:"stories"`
	}
	if err := json.Unmarshal(raw, &payload); err != nil || payload.Schema != 1 || payload.Stories == nil {
		return 0, fmt.Errorf("unsupported legacy history format: %s", historyJSONPath)
	}
	tx, err := s.db.Begin()
	if err != nil {
		return 0, err
	}
	defer func() { _ = tx.Rollback() }()
	imported := 0
	for key, row := range payload.Stories {
		if strings.TrimSpace(row.Title) == "" {
			continue
		}
		var exists int
		if err := tx.QueryRow("SELECT 1 FROM published_stories WHERE story_key = ?", key).Scan(&exists); err == nil {
			continue
		}
		pubIn := row.PublishedIn
		if pubIn == "" {
			pubIn = time.Now().UTC().Format(time.RFC3339)
		}
		tokSet := text.TitleTokens(row.Title)
		toks := make([]string, 0, len(tokSet))
		for t := range tokSet {
			toks = append(toks, t)
		}
		sort.Strings(toks)
		claims := row.UpdateClaims
		if claims == nil {
			claims = []text.Claim{}
		}
		urls := row.SourceURLs
		if urls == nil {
			urls = []string{}
		}
		fp := row.UpdateFingerprint
		if fp == "" {
			fp = text.UpdateFingerprint(claims)
		}
		canon := ""
		if len(urls) > 0 {
			canon = urls[0]
		}
		sum := sha256.Sum256([]byte(row.Title))
		claimsB, _ := json.Marshal(claims)
		urlsB, _ := json.Marshal(urls)
		toksB, _ := json.Marshal(toks)
		if _, err := tx.Exec(`
			INSERT INTO published_stories(
				story_key, canonical_url, doi, title, language, provider,
				published_at, first_published_in, last_published_in,
				update_fingerprint, update_claims_json, source_urls_json,
				title_tokens_json, content_hash
			) VALUES (?, ?, NULL, ?, NULL, 'legacy', NULL, ?, ?, ?, ?, ?, ?, ?)`,
			key, nullStr(canon), row.Title, pubIn, pubIn, fp,
			string(claimsB), string(urlsB), string(toksB), hex.EncodeToString(sum[:]),
		); err != nil {
			return 0, err
		}
		imported++
	}
	return imported, tx.Commit()
}

// StatusSummary reports counts, recent editions, and feed cache health.
func (s *AguState) StatusSummary(limit int) (map[string]any, error) {
	if limit <= 0 {
		limit = 10
	}
	var storyCount, editionCount int
	if err := s.db.QueryRow("SELECT COUNT(*) FROM published_stories").Scan(&storyCount); err != nil {
		return nil, err
	}
	if err := s.db.QueryRow("SELECT COUNT(*) FROM editions").Scan(&editionCount); err != nil {
		return nil, err
	}
	edRows, err := s.db.Query(`
		SELECT edition_id, issue_date, generated_at, title, epub_path,
		       reading_seconds, story_count, kagi_batch_id, kagi_batch_created_at
		FROM editions ORDER BY generated_at DESC LIMIT ?`, limit)
	if err != nil {
		return nil, err
	}
	defer edRows.Close()
	editions := []map[string]any{}
	for edRows.Next() {
		var id, issueDate, genAt, title, epubPath string
		var secs, cnt int
		var kID, kAt sql.NullString
		if err := edRows.Scan(&id, &issueDate, &genAt, &title, &epubPath, &secs, &cnt, &kID, &kAt); err != nil {
			return nil, err
		}
		editions = append(editions, map[string]any{
			"edition_id":            id,
			"issue_date":            issueDate,
			"generated_at":          genAt,
			"title":                 title,
			"epub_path":             epubPath,
			"reading_seconds":       secs,
			"story_count":           cnt,
			"kagi_batch_id":         nullableVal(kID),
			"kagi_batch_created_at": nullableVal(kAt),
		})
	}

	fRows, err := s.db.Query(`
		SELECT feed_id, url, last_fetched_at, last_error, item_count
		FROM feed_cache ORDER BY feed_id`)
	if err != nil {
		return nil, err
	}
	defer fRows.Close()
	feedList := []map[string]any{}
	for fRows.Next() {
		var id, u, fetched string
		var lastErr sql.NullString
		var cnt int
		if err := fRows.Scan(&id, &u, &fetched, &lastErr, &cnt); err != nil {
			return nil, err
		}
		feedList = append(feedList, map[string]any{
			"feed_id":         id,
			"url":             u,
			"last_fetched_at": fetched,
			"last_error":      nullableVal(lastErr),
			"item_count":      cnt,
		})
	}
	return map[string]any{
		"database":              s.Path,
		"edition_count":         editionCount,
		"published_story_count": storyCount,
		"recent_editions":       editions,
		"feeds":                 feedList,
	}, nil
}

// MatchPriorStory matches a candidate against prior published stories by key, DOI, URL, or 7-day title Jaccard.
func MatchPriorStory(
	prior ContinuitySnapshot,
	storyKey, canonicalURL, doi string,
	sourceURLs []string,
	title string,
	now time.Time,
	titleWindowDays int,
) (string, PriorStory, string, bool) {
	if len(prior.Stories) == 0 {
		return "", PriorStory{}, "", false
	}
	if rec, ok := prior.Stories[storyKey]; ok {
		return storyKey, rec, "story_key", true
	}
	if titleWindowDays <= 0 {
		titleWindowDays = 7
	}
	normDOI := strings.ToLower(strings.TrimSpace(doi))
	urlSet := map[string]bool{}
	if u := text.DedupeURLKey(canonicalURL); u != "" {
		urlSet[u] = true
	}
	for _, raw := range sourceURLs {
		if u := text.DedupeURLKey(raw); u != "" {
			urlSet[u] = true
		}
	}

	// Deterministic iteration order
	keys := make([]string, 0, len(prior.Stories))
	for k := range prior.Stories {
		keys = append(keys, k)
	}
	sort.Strings(keys)

	if normDOI != "" {
		for _, k := range keys {
			rec := prior.Stories[k]
			if strings.ToLower(strings.TrimSpace(rec.DOI)) == normDOI {
				return k, rec, "doi", true
			}
		}
	}
	if len(urlSet) > 0 {
		for _, k := range keys {
			rec := prior.Stories[k]
			if u := text.DedupeURLKey(rec.CanonicalURL); u != "" && urlSet[u] {
				return k, rec, "url", true
			}
			for _, raw := range rec.SourceURLs {
				if u := text.DedupeURLKey(raw); u != "" && urlSet[u] {
					return k, rec, "url", true
				}
			}
		}
	}

	candTokens := text.TitleTokens(title)
	if len(candTokens) >= 3 {
		cutoff := now.UTC().Add(-time.Duration(titleWindowDays) * 24 * time.Hour)
		bestScore := 0.0
		bestKey := ""
		var bestRec PriorStory
		for _, k := range keys {
			rec := prior.Stories[k]
			if t := parseISO(rec.LastPublishedIn); t != nil && t.Before(cutoff) {
				continue
			}
			pToks := map[string]struct{}{}
			if len(rec.TitleTokens) > 0 {
				for _, t := range rec.TitleTokens {
					pToks[t] = struct{}{}
				}
			} else {
				pToks = text.TitleTokens(rec.Title)
			}
			shared := 0
			for t := range candTokens {
				if _, ok := pToks[t]; ok {
					shared++
				}
			}
			if shared < 3 {
				continue
			}
			score := text.TokenJaccard(candTokens, pToks)
			if score >= 0.65 && score > bestScore {
				bestScore = score
				bestKey = k
				bestRec = rec
			}
		}
		if bestKey != "" {
			return bestKey, bestRec, "title_similarity", true
		}
	}
	return "", PriorStory{}, "", false
}

// EditionForDate returns the most recent recorded edition for issueDate (YYYY-MM-DD), if any.
func (s *AguState) EditionForDate(issueDate string) (map[string]any, bool, error) {
	var edID, day, genAt, title, epubPath string
	var readSecs, storyCnt int
	err := s.db.QueryRow(`
		SELECT edition_id, issue_date, generated_at, title, epub_path, reading_seconds, story_count
		FROM editions
		WHERE issue_date = ?
		ORDER BY generated_at DESC
		LIMIT 1
	`, issueDate).Scan(&edID, &day, &genAt, &title, &epubPath, &readSecs, &storyCnt)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, false, nil
	}
	if err != nil {
		return nil, false, err
	}
	return map[string]any{
		"edition_id":      edID,
		"issue_date":      day,
		"generated_at":    genAt,
		"title":           title,
		"epub_path":       epubPath,
		"reading_seconds": readSecs,
		"story_count":     storyCnt,
	}, true, nil
}

func parseISO(val string) *time.Time {
	if strings.TrimSpace(val) == "" {
		return nil
	}
	for _, layout := range []string{time.RFC3339Nano, time.RFC3339, "2006-01-02T15:04:05", "2006-01-02"} {
		if t, err := time.Parse(layout, strings.TrimSpace(val)); err == nil {
			u := t.UTC()
			return &u
		}
	}
	return nil
}

func nullStr(s string) any {
	if s == "" {
		return nil
	}
	return s
}

func nullableVal(ns sql.NullString) any {
	if !ns.Valid {
		return nil
	}
	return ns.String
}

// Keep unused error reference clean.
var _ = errors.New
