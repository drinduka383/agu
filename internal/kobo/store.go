// Package kobo implements agu's native, Calibre-free Kobo Nickel Sync server,
// private /shelf UI, and OPDS 1.2 catalog backed by a SQLite store matching
// agu's canonical kobo-sync.sqlite3 schema 1:1.
package kobo

import (
	"archive/zip"
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"database/sql"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"encoding/xml"
	"errors"
	"fmt"
	"io"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"time"

	"github.com/google/uuid"
	_ "modernc.org/sqlite"

	"github.com/drinduka383/agu/internal/epub"
)

const (
	MaxBookBytes  = 25 * 1024 * 1024
	syncPrefix    = "AGU."
	syncPageLimit = 50
)

var (
	aguUUIDNamespace = uuid.MustParse("6f7a9c18-5f8d-4f63-9f25-3c1a6e82b4d1")
	slugRE           = regexp.MustCompile(`^[a-z0-9][a-z0-9-]{0,31}$`)
	tokenRE          = regexp.MustCompile(`^[a-f0-9]{32,64}$`)
	redactTokenRE    = regexp.MustCompile(`(?i)/(kobo|shelf|opds)/[a-f0-9]{16,128}`)
	isoDateRE        = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}$`)
	lang23RE         = regexp.MustCompile(`^[a-z]{2,3}$`)
)

const koboSchemaSQL = `
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS editions (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT NOT NULL UNIQUE,
    profile TEXT NOT NULL,
    issue_date TEXT NOT NULL,
    title TEXT NOT NULL,
    author TEXT NOT NULL,
    language TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    filename TEXT NOT NULL,
    published_at TEXT NOT NULL,
    modified_at TEXT NOT NULL,
    removed INTEGER NOT NULL DEFAULT 0,
    pinned INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS editions_identity ON editions(profile, issue_date, sha256);
CREATE TABLE IF NOT EXISTS reading_states (
    book_id TEXT PRIMARY KEY,
    state_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(book_id) REFERENCES editions(book_id)
);
CREATE TABLE IF NOT EXISTS kobo_tags (
    tag_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    modified_at TEXT NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS kobo_tag_items (
    tag_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    added_at TEXT NOT NULL,
    PRIMARY KEY (tag_id, book_id)
);
`

const insertEditionSQL = `
INSERT INTO editions(
    book_id, profile, issue_date, title, author, language,
    sha256, size_bytes, filename, published_at, modified_at, removed, pinned
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
`

// RedactSecrets masks private /kobo/<token>, /shelf/<token>, and /opds/<token> URL segments before logging.
func RedactSecrets(s string) string {
	return redactTokenRE.ReplaceAllString(s, "/$1/[redacted]")
}

// SyncToken tracks monotonic local SQLite sequence plus upstream Kobo Store sync token.
type SyncToken struct {
	Seq  int    `json:"seq"`
	Kobo string `json:"kobo"`
}

func (t SyncToken) Encode() string {
	raw, _ := json.Marshal(t)
	return syncPrefix + base64.URLEncoding.EncodeToString(raw)
}

func DecodeSyncToken(header string) SyncToken {
	v := strings.TrimSpace(header)
	if v == "" {
		return SyncToken{}
	}
	if strings.HasPrefix(v, syncPrefix) {
		payload := v[len(syncPrefix):]
		if rem := len(payload) % 4; rem != 0 {
			payload += strings.Repeat("=", 4-rem)
		}
		if raw, err := base64.URLEncoding.DecodeString(payload); err == nil {
			var tok SyncToken
			if json.Unmarshal(raw, &tok) == nil {
				if tok.Seq < 0 {
					tok.Seq = 0
				}
				return tok
			}
		}
		return SyncToken{}
	}
	if strings.Contains(v, ".") {
		return SyncToken{Seq: 0, Kobo: v}
	}
	pad := v
	if rem := len(pad) % 4; rem != 0 {
		pad += strings.Repeat("=", 4-rem)
	}
	if raw, err := base64.StdEncoding.DecodeString(pad); err == nil {
		var obj struct {
			Data struct {
				RawToken string `json:"raw_kobo_store_token"`
			} `json:"data"`
		}
		if json.Unmarshal(raw, &obj) == nil && obj.Data.RawToken != "" {
			return SyncToken{Seq: 0, Kobo: obj.Data.RawToken}
		}
	}
	return SyncToken{}
}

// PublishedEdition represents one registered edition in kobo-sync.sqlite3.
type PublishedEdition struct {
	Seq         int    `json:"seq"`
	BookID      string `json:"book_id"`
	Profile     string `json:"profile"`
	IssueDate   string `json:"issue_date"`
	Title       string `json:"title"`
	Author      string `json:"author"`
	Language    string `json:"language"`
	SHA256      string `json:"sha256"`
	SizeBytes   int64  `json:"size_bytes"`
	Filename    string `json:"filename"`
	PublishedAt string `json:"published_at"`
	ModifiedAt  string `json:"modified_at"`
	Removed     bool   `json:"removed"`
	Pinned      bool   `json:"pinned"`
}

// Store is a thread-safe SQLite-backed store of immutable agu EPUBs and Kobo reading states.
type Store struct {
	Root      string
	BooksDir  string
	DBPath    string
	TokenPath string
	mu        sync.Mutex
	db        *sql.DB
}

func OpenStore(root string) (*Store, error) {
	abs, err := filepath.Abs(root)
	if err != nil {
		return nil, err
	}
	booksDir := filepath.Join(abs, "books")
	if err := os.MkdirAll(booksDir, 0o755); err != nil {
		return nil, err
	}
	dbPath := filepath.Join(abs, "kobo-sync.sqlite3")
	db, err := sql.Open("sqlite", dbPath)
	if err != nil {
		return nil, err
	}
	db.SetMaxOpenConns(1)
	if _, err := db.Exec("PRAGMA busy_timeout = 30000;"); err != nil {
		db.Close()
		return nil, err
	}
	if _, err := db.Exec(koboSchemaSQL); err != nil {
		db.Close()
		return nil, err
	}
	// Backfill pinned column on older DBs if absent.
	rows, err := db.Query("PRAGMA table_info(editions)")
	if err == nil {
		hasPinned := false
		for rows.Next() {
			var cid int
			var name, ctype string
			var notnull, pk int
			var dflt sql.NullString
			if rows.Scan(&cid, &name, &ctype, &notnull, &dflt, &pk) == nil && name == "pinned" {
				hasPinned = true
			}
		}
		rows.Close()
		if !hasPinned {
			_, _ = db.Exec("ALTER TABLE editions ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
		}
	}
	return &Store{
		Root:      abs,
		BooksDir:  booksDir,
		DBPath:    dbPath,
		TokenPath: filepath.Join(abs, "token"),
		db:        db,
	}, nil
}

func (s *Store) Close() error {
	if s == nil || s.db == nil {
		return nil
	}
	return s.db.Close()
}

func isoUTC() string {
	return time.Now().UTC().Format("2006-01-02T15:04:05Z")
}

func randomHex(nBytes int) string {
	b := make([]byte, nBytes)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

func privateWriteNew(path, content string) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
	if err != nil {
		return err
	}
	_, wErr := f.WriteString(content)
	sErr := f.Sync()
	cErr := f.Close()
	if wErr != nil {
		return wErr
	}
	if sErr != nil {
		return sErr
	}
	return cErr
}

// EnsureToken returns the store's private 128-bit hex token, generating it once if absent.
func (s *Store) EnsureToken() (string, error) {
	if _, err := os.Stat(s.TokenPath); err == nil {
		return s.ReadToken()
	}
	tok := randomHex(16)
	if err := privateWriteNew(s.TokenPath, tok+"\n"); err != nil {
		if os.IsExist(err) {
			return s.ReadToken()
		}
		return "", err
	}
	return tok, nil
}

// ReadToken reads and validates the existing token file.
func (s *Store) ReadToken() (string, error) {
	raw, err := os.ReadFile(s.TokenPath)
	if err != nil {
		return "", err
	}
	tok := strings.TrimSpace(string(raw))
	if !tokenRE.MatchString(tok) {
		return "", errors.New("invalid Kobo sync token file (expected 32-64 lowercase hex characters)")
	}
	return tok, nil
}

func dedupeShelfTitle(title, author, issueDate string) string {
	clean := strings.TrimSpace(title)
	authClean := strings.TrimSpace(author)
	if clean == "" {
		return epub.FormatDisplayDate(issueDate)
	}
	if authClean != "" {
		lowT, lowA := strings.ToLower(clean), strings.ToLower(authClean)
		if lowT == lowA {
			return epub.FormatDisplayDate(issueDate)
		}
		for _, sep := range []string{" — ", " – ", " - ", ": "} {
			pref := lowA + sep
			if strings.HasPrefix(lowT, pref) {
				if rem := strings.TrimSpace(clean[len(pref):]); rem != "" {
					return rem
				}
			}
		}
	}
	return clean
}

func extractEPUBMeta(epubPath, fallbackTitle string) (string, string) {
	zr, err := zip.OpenReader(epubPath)
	if err != nil {
		return fallbackTitle, "en"
	}
	defer zr.Close()
	for _, f := range zr.File {
		if f.Name != "EPUB/package.opf" {
			continue
		}
		rc, err := f.Open()
		if err != nil {
			break
		}
		raw, _ := io.ReadAll(rc)
		rc.Close()
		title := ""
		lang := ""
		dec := xml.NewDecoder(bytes.NewReader(raw))
		for {
			tok, err := dec.Token()
			if err != nil {
				break
			}
			se, ok := tok.(xml.StartElement)
			if !ok {
				continue
			}
			if se.Name.Local == "title" && title == "" {
				var v string
				if dec.DecodeElement(&v, &se) == nil {
					title = strings.TrimSpace(v)
				}
			} else if se.Name.Local == "language" && lang == "" {
				var v string
				if dec.DecodeElement(&v, &se) == nil {
					base := strings.ToLower(strings.Split(strings.TrimSpace(v), "-")[0])
					if lang23RE.MatchString(base) {
						lang = base
					}
				}
			}
		}
		if title == "" {
			title = fallbackTitle
		}
		if lang == "" {
			lang = "en"
		}
		return title, lang
	}
	return fallbackTitle, "en"
}

// Publish validates, immutably copies, and idempotently registers an EPUB for Kobo Sync & OPDS.
func (s *Store) Publish(epubPath, profile, day, title, author string) (PublishedEdition, error) {
	if profile == "" {
		profile = "default"
	}
	if !slugRE.MatchString(profile) {
		return PublishedEdition{}, errors.New("profile must be a lowercase slug (letters, digits, hyphens)")
	}
	if author == "" {
		author = "agu"
	}
	issueDate := day
	if issueDate == "" {
		issueDate = time.Now().UTC().Format("2006-01-02")
	}
	if t, err := time.Parse("2006-01-02", issueDate); err != nil || t.Format("2006-01-02") != issueDate {
		return PublishedEdition{}, errors.New("date must be YYYY-MM-DD")
	}

	st, err := os.Stat(epubPath)
	if err != nil {
		return PublishedEdition{}, err
	}
	if st.IsDir() || st.Size() <= 0 || st.Size() > MaxBookBytes {
		return PublishedEdition{}, fmt.Errorf("EPUB size must be between 1 and %d bytes", MaxBookBytes)
	}

	tmp, err := os.CreateTemp(s.BooksDir, ".publish-*.tmp")
	if err != nil {
		return PublishedEdition{}, err
	}
	tmpPath := tmp.Name()
	cleanup := true
	defer func() {
		if cleanup {
			_ = os.Remove(tmpPath)
		}
	}()

	srcFile, err := os.Open(epubPath)
	if err != nil {
		tmp.Close()
		return PublishedEdition{}, err
	}
	hasher := sha256.New()
	total, err := io.Copy(io.MultiWriter(tmp, hasher), io.LimitReader(srcFile, MaxBookBytes+1))
	srcFile.Close()
	if err != nil {
		tmp.Close()
		return PublishedEdition{}, err
	}
	if total > MaxBookBytes {
		tmp.Close()
		return PublishedEdition{}, fmt.Errorf("EPUB exceeds %d bytes", MaxBookBytes)
	}
	_ = tmp.Sync()
	if err := tmp.Close(); err != nil {
		return PublishedEdition{}, err
	}
	if err := epub.ValidateEPUB(tmpPath); err != nil {
		return PublishedEdition{}, err
	}

	digest := hex.EncodeToString(hasher.Sum(nil))
	extTitle, language := extractEPUBMeta(tmpPath, epub.FormatDisplayDate(issueDate))
	finalTitle := strings.TrimSpace(title)
	if finalTitle == "" {
		finalTitle = dedupeShelfTitle(extTitle, author, issueDate)
	}
	filename := fmt.Sprintf("%s-%s.epub", issueDate, digest)
	target := filepath.Join(s.BooksDir, filename)
	if existingBytes, err := os.ReadFile(target); err == nil {
		sum := sha256.Sum256(existingBytes)
		if hex.EncodeToString(sum[:]) != digest {
			return PublishedEdition{}, errors.New("existing stored EPUB copy has mismatched checksum")
		}
	} else {
		if err := os.Rename(tmpPath, target); err != nil {
			return PublishedEdition{}, err
		}
		cleanup = false
	}

	bookID := uuid.NewSHA1(aguUUIDNamespace, []byte(fmt.Sprintf("%s:%s:%s", profile, issueDate, digest))).String()
	nowISO := isoUTC()

	s.mu.Lock()
	defer s.mu.Unlock()
	var existing PublishedEdition
	err = scanEditionRow(s.db.QueryRow(
		"SELECT seq, book_id, profile, issue_date, title, author, language, sha256, size_bytes, filename, published_at, modified_at, removed, pinned FROM editions WHERE profile = ? AND issue_date = ? AND sha256 = ?",
		profile, issueDate, digest,
	), &existing)
	if err == nil {
		if !existing.Removed {
			return existing, nil
		}
		_, _ = s.db.Exec("DELETE FROM reading_states WHERE book_id = ?", existing.BookID)
		_, _ = s.db.Exec("DELETE FROM editions WHERE book_id = ?", existing.BookID)
		bookID = uuid.NewSHA1(aguUUIDNamespace, []byte(fmt.Sprintf("%s:%s:%s:republish:%s", profile, issueDate, digest, randomHex(8)))).String()
	}
	if _, err := s.db.Exec(insertEditionSQL, bookID, profile, issueDate, finalTitle, author, language, digest, total, filename, nowISO, nowISO, 0, 0); err != nil {
		return PublishedEdition{}, err
	}
	var created PublishedEdition
	if err := scanEditionRow(s.db.QueryRow(
		"SELECT seq, book_id, profile, issue_date, title, author, language, sha256, size_bytes, filename, published_at, modified_at, removed, pinned FROM editions WHERE book_id = ?", bookID,
	), &created); err != nil {
		return PublishedEdition{}, err
	}
	return created, nil
}

func (s *Store) MarkRemoved(bookID string) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	var existing PublishedEdition
	if err := scanEditionRow(s.db.QueryRow(
		"SELECT seq, book_id, profile, issue_date, title, author, language, sha256, size_bytes, filename, published_at, modified_at, removed, pinned FROM editions WHERE book_id = ?", bookID,
	), &existing); err != nil {
		return false
	}
	tx, err := s.db.Begin()
	if err != nil {
		return false
	}
	defer func() { _ = tx.Rollback() }()
	_, _ = tx.Exec("DELETE FROM reading_states WHERE book_id = ?", bookID)
	_, _ = tx.Exec("DELETE FROM kobo_tag_items WHERE book_id = ?", bookID)
	_, _ = tx.Exec("DELETE FROM editions WHERE book_id = ?", bookID)
	if _, err := tx.Exec(insertEditionSQL,
		existing.BookID, existing.Profile, existing.IssueDate, existing.Title, existing.Author,
		existing.Language, existing.SHA256, existing.SizeBytes, existing.Filename,
		existing.PublishedAt, isoUTC(), 1, 0,
	); err != nil {
		return false
	}
	return tx.Commit() == nil
}

func (s *Store) ResolveEdition(identifier string, includeRemoved bool) (*PublishedEdition, error) {
	key := strings.TrimSpace(identifier)
	if key == "" {
		return nil, nil
	}
	clause := "AND removed = 0"
	if includeRemoved {
		clause = ""
	}
	var ed PublishedEdition
	if err := scanEditionRow(s.db.QueryRow(
		"SELECT seq, book_id, profile, issue_date, title, author, language, sha256, size_bytes, filename, published_at, modified_at, removed, pinned FROM editions WHERE book_id = ? "+clause, key,
	), &ed); err == nil {
		return &ed, nil
	}
	if isoDateRE.MatchString(key) {
		if err := scanEditionRow(s.db.QueryRow(
			"SELECT seq, book_id, profile, issue_date, title, author, language, sha256, size_bytes, filename, published_at, modified_at, removed, pinned FROM editions WHERE issue_date = ? "+clause+" ORDER BY seq DESC LIMIT 1", key,
		), &ed); err == nil {
			return &ed, nil
		}
	}
	rows, err := s.db.Query(
		"SELECT seq, book_id, profile, issue_date, title, author, language, sha256, size_bytes, filename, published_at, modified_at, removed, pinned FROM editions WHERE book_id LIKE ? "+clause+" ORDER BY seq DESC LIMIT 2", key+"%",
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var matches []PublishedEdition
	for rows.Next() {
		var m PublishedEdition
		if scanEditionRow(rows, &m) == nil {
			matches = append(matches, m)
		}
	}
	if len(matches) == 1 {
		return &matches[0], nil
	}
	return nil, nil
}

func (s *Store) SetPinned(identifier string, pinned bool) (*PublishedEdition, error) {
	ed, err := s.ResolveEdition(identifier, false)
	if err != nil || ed == nil {
		return nil, err
	}
	pinInt := 0
	if pinned {
		pinInt = 1
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, err := s.db.Exec("UPDATE editions SET pinned = ?, modified_at = ? WHERE book_id = ? AND removed = 0", pinInt, isoUTC(), ed.BookID); err != nil {
		return nil, err
	}
	var updated PublishedEdition
	if err := scanEditionRow(s.db.QueryRow(
		"SELECT seq, book_id, profile, issue_date, title, author, language, sha256, size_bytes, filename, published_at, modified_at, removed, pinned FROM editions WHERE book_id = ?", ed.BookID,
	), &updated); err != nil {
		return nil, err
	}
	return &updated, nil
}

func (s *Store) Restore(identifier string, pin bool) (*PublishedEdition, error) {
	ed, err := s.ResolveEdition(identifier, true)
	if err != nil || ed == nil {
		return nil, err
	}
	if !ed.Removed {
		if pin {
			return s.SetPinned(ed.BookID, true)
		}
		return ed, nil
	}
	p, err := s.safeBookPath(ed.Filename)
	if err != nil {
		return nil, nil
	}
	restored, err := s.Publish(p, ed.Profile, ed.IssueDate, ed.Title, ed.Author)
	if err != nil {
		return nil, err
	}
	if pin {
		if pinnedEd, err := s.SetPinned(restored.BookID, true); err == nil && pinnedEd != nil {
			return pinnedEd, nil
		}
	}
	return &restored, nil
}

func (s *Store) CreateTag(name string, bookIDs []string) (string, []string) {
	tagID := uuid.NewString()
	nowISO := isoUTC()
	cleanName := strings.TrimSpace(name)
	if cleanName == "" {
		cleanName = "Saved"
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	_, _ = s.db.Exec("INSERT INTO kobo_tags(tag_id, name, created_at, modified_at, deleted) VALUES (?, ?, ?, ?, 0)", tagID, cleanName, nowISO, nowISO)
	return tagID, s.pinTagBooksLocked(tagID, bookIDs, nowISO)
}

func (s *Store) AddTagItems(tagID string, bookIDs []string) []string {
	nowISO := isoUTC()
	s.mu.Lock()
	defer s.mu.Unlock()
	matched := s.pinTagBooksLocked(tagID, bookIDs, nowISO)
	if len(matched) > 0 {
		_, _ = s.db.Exec("UPDATE kobo_tags SET modified_at = ?, deleted = 0 WHERE tag_id = ?", nowISO, tagID)
	}
	return matched
}

func (s *Store) RemoveTagItems(tagID string, bookIDs []string) []string {
	nowISO := isoUTC()
	s.mu.Lock()
	defer s.mu.Unlock()
	var matched []string
	for _, bid := range bookIDs {
		var ok int
		if s.db.QueryRow("SELECT 1 FROM editions WHERE book_id = ? AND removed = 0", bid).Scan(&ok) != nil {
			continue
		}
		matched = append(matched, bid)
		_, _ = s.db.Exec("DELETE FROM kobo_tag_items WHERE tag_id = ? AND book_id = ?", tagID, bid)
		s.unpinIfUntaggedLocked(bid, nowISO)
	}
	return matched
}

func (s *Store) DeleteTag(tagID string) (bool, int) {
	nowISO := isoUTC()
	s.mu.Lock()
	defer s.mu.Unlock()
	var one int
	hadLocal := s.db.QueryRow("SELECT 1 FROM kobo_tags WHERE tag_id = ?", tagID).Scan(&one) == nil
	rows, err := s.db.Query("SELECT book_id FROM kobo_tag_items WHERE tag_id = ?", tagID)
	var bookIDs []string
	if err == nil {
		for rows.Next() {
			var bid string
			if rows.Scan(&bid) == nil {
				bookIDs = append(bookIDs, bid)
			}
		}
		rows.Close()
	}
	if !hadLocal && len(bookIDs) == 0 {
		return false, 0
	}
	if hadLocal {
		_, _ = s.db.Exec("UPDATE kobo_tags SET deleted = 1, modified_at = ? WHERE tag_id = ?", nowISO, tagID)
	}
	_, _ = s.db.Exec("DELETE FROM kobo_tag_items WHERE tag_id = ?", tagID)
	for _, bid := range bookIDs {
		s.unpinIfUntaggedLocked(bid, nowISO)
	}
	return hadLocal, len(bookIDs)
}

func (s *Store) pinTagBooksLocked(tagID string, bookIDs []string, nowISO string) []string {
	var matched []string
	for _, bid := range bookIDs {
		var one int
		if s.db.QueryRow("SELECT 1 FROM editions WHERE book_id = ? AND removed = 0", bid).Scan(&one) == nil {
			_, _ = s.db.Exec("INSERT OR IGNORE INTO kobo_tag_items(tag_id, book_id, added_at) VALUES (?, ?, ?)", tagID, bid, nowISO)
			_, _ = s.db.Exec("UPDATE editions SET pinned = 1, modified_at = ? WHERE book_id = ?", nowISO, bid)
			matched = append(matched, bid)
		}
	}
	return matched
}

func (s *Store) unpinIfUntaggedLocked(bookID, nowISO string) {
	var one int
	if s.db.QueryRow("SELECT 1 FROM kobo_tag_items WHERE book_id = ? LIMIT 1", bookID).Scan(&one) != nil {
		_, _ = s.db.Exec("UPDATE editions SET pinned = 0, modified_at = ? WHERE book_id = ?", nowISO, bookID)
	}
}

func (s *Store) Prune(keepLatest int, profile string, deleteFiles bool) ([]PublishedEdition, error) {
	if keepLatest < 1 {
		return nil, errors.New("keep_latest must be a positive integer")
	}
	if profile != "" && !slugRE.MatchString(profile) {
		return nil, errors.New("profile must be a lowercase slug (letters, digits, hyphens)")
	}
	query := "SELECT seq, book_id, profile, issue_date, title, author, language, sha256, size_bytes, filename, published_at, modified_at, removed, pinned FROM editions WHERE removed = 0 AND pinned = 0"
	var args []any
	if profile != "" {
		query += " AND profile = ?"
		args = append(args, profile)
	}
	query += " ORDER BY issue_date DESC, seq DESC"
	rows, err := s.db.Query(query, args...)
	if err != nil {
		return nil, err
	}
	var active []PublishedEdition
	for rows.Next() {
		var ed PublishedEdition
		if scanEditionRow(rows, &ed) == nil {
			active = append(active, ed)
		}
	}
	rows.Close()
	if len(active) <= keepLatest {
		return nil, nil
	}
	var pruned []PublishedEdition
	for _, ed := range active[keepLatest:] {
		if s.MarkRemoved(ed.BookID) {
			pruned = append(pruned, ed)
		}
	}
	if deleteFiles && len(pruned) > 0 {
		stillUsed := map[string]bool{}
		r2, err := s.db.Query("SELECT DISTINCT filename FROM editions WHERE removed = 0")
		if err == nil {
			for r2.Next() {
				var fn string
				if r2.Scan(&fn) == nil {
					stillUsed[fn] = true
				}
			}
			r2.Close()
		}
		for _, ed := range pruned {
			if !stillUsed[ed.Filename] {
				if p, err := s.safeBookPath(ed.Filename); err == nil {
					_ = os.Remove(p)
				}
			}
		}
	}
	return pruned, nil
}

func (s *Store) ListEditions(includeRemoved bool) ([]PublishedEdition, error) {
	q := "SELECT seq, book_id, profile, issue_date, title, author, language, sha256, size_bytes, filename, published_at, modified_at, removed, pinned FROM editions"
	if !includeRemoved {
		q += " WHERE removed = 0"
	}
	q += " ORDER BY seq DESC"
	rows, err := s.db.Query(q)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var out []PublishedEdition
	for rows.Next() {
		var ed PublishedEdition
		if err := scanEditionRow(rows, &ed); err != nil {
			return nil, err
		}
		out = append(out, ed)
	}
	return out, rows.Err()
}

func (s *Store) GetEdition(bookID string) (*PublishedEdition, error) {
	var ed PublishedEdition
	err := scanEditionRow(s.db.QueryRow(
		"SELECT seq, book_id, profile, issue_date, title, author, language, sha256, size_bytes, filename, published_at, modified_at, removed, pinned FROM editions WHERE book_id = ? AND removed = 0", bookID,
	), &ed)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &ed, nil
}

func (s *Store) ChangesSince(seq int, limit int) ([]PublishedEdition, bool, error) {
	if limit <= 0 {
		limit = syncPageLimit
	}
	var rows *sql.Rows
	var err error
	if seq == 0 {
		rows, err = s.db.Query("SELECT seq, book_id, profile, issue_date, title, author, language, sha256, size_bytes, filename, published_at, modified_at, removed, pinned FROM editions WHERE removed = 0 ORDER BY seq ASC LIMIT ?", limit+1)
	} else {
		rows, err = s.db.Query("SELECT seq, book_id, profile, issue_date, title, author, language, sha256, size_bytes, filename, published_at, modified_at, removed, pinned FROM editions WHERE seq > ? ORDER BY seq ASC LIMIT ?", seq, limit+1)
	}
	if err != nil {
		return nil, false, err
	}
	defer rows.Close()
	var all []PublishedEdition
	for rows.Next() {
		var ed PublishedEdition
		if err := scanEditionRow(rows, &ed); err != nil {
			return nil, false, err
		}
		all = append(all, ed)
	}
	hasMore := len(all) > limit
	if hasMore {
		all = all[:limit]
	}
	return all, hasMore, rows.Err()
}

func (s *Store) LatestSeq() int {
	var mx int
	_ = s.db.QueryRow("SELECT COALESCE(MAX(seq), 0) FROM editions").Scan(&mx)
	return mx
}

func (s *Store) safeBookPath(filename string) (string, error) {
	p, err := filepath.Abs(filepath.Join(s.BooksDir, filename))
	if err != nil {
		return "", err
	}
	if filepath.Dir(p) != s.BooksDir {
		return "", errors.New("unsafe book path")
	}
	if st, err := os.Stat(p); err != nil || st.IsDir() {
		return "", os.ErrNotExist
	}
	return p, nil
}

func (s *Store) EPUBFile(ed PublishedEdition) (string, error) {
	return s.safeBookPath(ed.Filename)
}

func (s *Store) GetReadingState(ed PublishedEdition) map[string]any {
	return s.GetReadingStateAt(ed, "")
}

func (s *Store) GetReadingStateAt(ed PublishedEdition, deliveredAt string) map[string]any {
	var raw string
	if err := s.db.QueryRow("SELECT state_json FROM reading_states WHERE book_id = ?", ed.BookID).Scan(&raw); err == nil {
		var obj map[string]any
		if json.Unmarshal([]byte(raw), &obj) == nil {
			return obj
		}
	}
	created := ed.PublishedAt
	modified := ed.ModifiedAt
	if deliveredAt != "" && deliveredAt > created {
		created = deliveredAt
		if deliveredAt > modified {
			modified = deliveredAt
		}
	}
	return map[string]any{
		"EntitlementId":     ed.BookID,
		"Created":           created,
		"LastModified":      modified,
		"PriorityTimestamp": modified,
		"CurrentBookmark":   map[string]any{"LastModified": modified},
		"Statistics":        map[string]any{"LastModified": modified},
		"StatusInfo":        map[string]any{"LastModified": modified, "Status": "ReadyToRead", "TimesStartedReading": 0},
	}
}

func (s *Store) SaveReadingState(bookID string, state map[string]any) error {
	raw, err := json.Marshal(state)
	if err != nil {
		return err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	_, err = s.db.Exec(`
		INSERT INTO reading_states(book_id, state_json, updated_at) VALUES (?, ?, ?)
		ON CONFLICT(book_id) DO UPDATE SET state_json = excluded.state_json, updated_at = excluded.updated_at`,
		bookID, string(raw), isoUTC(),
	)
	return err
}

func NormalizePublicURL(raw string) (string, error) {
	clean := strings.TrimRight(strings.TrimSpace(raw), "/")
	u, err := url.Parse(clean)
	if err != nil {
		return "", err
	}
	if (u.Scheme != "http" && u.Scheme != "https") || u.Hostname() == "" || u.User != nil {
		return "", errors.New("public URL must be an http(s) origin without embedded credentials")
	}
	if u.RawQuery != "" || u.Fragment != "" {
		return "", errors.New("public URL must not include query parameters or fragments")
	}
	return clean, nil
}

// WriteKoboConfigSnippet writes a private [OneStoreServices] fragment for Kobo eReader.conf.
func WriteKoboConfigSnippet(store *Store, publicURL, outputPath string) (string, error) {
	origin, err := NormalizePublicURL(publicURL)
	if err != nil {
		return "", err
	}
	u, _ := url.Parse(origin)
	h := strings.ToLower(u.Hostname())
	if h == "localhost" || h == "127.0.0.1" || h == "::1" {
		return "", errors.New("Kobo cannot reach localhost; provide your Tailscale or HTTPS URL")
	}
	tok, err := store.EnsureToken()
	if err != nil {
		return "", err
	}
	snippet := fmt.Sprintf(
		"# Private bearer credential: never commit or share this file.\n"+
			"# Back up .kobo/Kobo/Kobo eReader.conf before editing.\n"+
			"# Replace only these two keys inside [OneStoreServices]:\n"+
			"[OneStoreServices]\n"+
			"api_endpoint=%s/kobo/%s\n"+
			"image_host=%s\n",
		origin, tok, origin,
	)
	if err := privateWriteNew(outputPath, snippet); err != nil {
		return "", err
	}
	return outputPath, nil
}

// KoboSnippetText returns the [OneStoreServices] config text in memory without writing to disk.
func KoboSnippetText(store *Store, publicURL string) (string, string, error) {
	origin, err := NormalizePublicURL(publicURL)
	if err != nil {
		return "", "", err
	}
	tok, err := store.EnsureToken()
	if err != nil {
		return "", "", err
	}
	apiEndpoint := fmt.Sprintf("%s/kobo/%s", origin, tok)
	snippet := fmt.Sprintf("[OneStoreServices]\napi_endpoint=%s\nimage_host=%s\n", apiEndpoint, origin)
	return apiEndpoint, snippet, nil
}

type rowScanner interface {
	Scan(dest ...any) error
}

func scanEditionRow(r rowScanner, ed *PublishedEdition) error {
	var rem, pin int
	if err := r.Scan(
		&ed.Seq, &ed.BookID, &ed.Profile, &ed.IssueDate, &ed.Title, &ed.Author, &ed.Language,
		&ed.SHA256, &ed.SizeBytes, &ed.Filename, &ed.PublishedAt, &ed.ModifiedAt, &rem, &pin,
	); err != nil {
		return err
	}
	ed.Removed = rem != 0
	ed.Pinned = pin != 0
	return nil
}
