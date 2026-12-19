package kobo

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/drinduka383/agu/internal/config"
	"github.com/drinduka383/agu/internal/epub"
	"github.com/drinduka383/agu/internal/model"
)

func buildTestEPUB(t *testing.T, day, title string) string {
	t.Helper()
	now := time.Date(2026, 12, 10, 6, 0, 0, 0, time.UTC)
	out := filepath.Join(t.TempDir(), "test-"+day+".epub")
	ed := config.EditionSettings{Title: "agu", Language: "en", CoverStyle: "aperture", FontScale: 1.0}
	edition := model.Edition{
		ID:              "urn:test:" + day,
		GeneratedAt:     now,
		PublicationDate: day,
		Items: []model.Item{{
			Key:                     "k-" + day,
			SourceID:                "s1",
			SourceName:              "Wire",
			Title:                   title,
			BodyXHTML:               "<p>Morning prose for e-ink testing.</p>",
			EstimatedReadingMinutes: 3,
			Section:                 "News",
			Language:                "en",
		}},
	}
	if _, err := epub.BuildEPUB(edition, ed, out); err != nil {
		t.Fatalf("BuildEPUB failed: %v", err)
	}
	return out
}

func TestKoboStoreSyncOPDSAndCollections(t *testing.T) {
	store, err := OpenStore(t.TempDir())
	if err != nil {
		t.Fatalf("OpenStore failed: %v", err)
	}
	defer store.Close()

	tok, err := store.EnsureToken()
	if err != nil || len(tok) != 32 {
		t.Fatalf("unexpected token: %q err=%v", tok, err)
	}
	ep1 := buildTestEPUB(t, "2026-12-09", "First Edition Lead")
	ep2 := buildTestEPUB(t, "2026-12-10", "Second Edition Lead")

	pub1, err := store.Publish(ep1, "default", "2026-12-09", "", "agu")
	if err != nil {
		t.Fatalf("Publish 1 failed: %v", err)
	}
	pub2, err := store.Publish(ep2, "default", "2026-12-10", "", "agu")
	if err != nil {
		t.Fatalf("Publish 2 failed: %v", err)
	}

	h, err := NewHandler(store, ServerOptions{
		PublicURL:  "https://agu.example.ts.net",
		ProxyStore: false,
		KePub:      true,
		CoverStyle: "aperture",
	})
	if err != nil {
		t.Fatalf("NewHandler failed: %v", err)
	}

	// /ping works unauthenticated
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/ping", nil))
	if rec.Code != 200 || rec.Body.String() != "pong" {
		t.Fatalf("unexpected /ping: %d %q", rec.Code, rec.Body.String())
	}

	// Bad token rejected
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/kobo/deadbeef/v1/library/sync", nil))
	if rec.Code != 401 {
		t.Fatalf("expected 401 for bad token, got %d", rec.Code)
	}

	// Library sync delivers both editions as KEPUB
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/kobo/"+tok+"/v1/library/sync", nil))
	if rec.Code != 200 {
		t.Fatalf("sync failed: %d", rec.Code)
	}
	var syncItems []map[string]any
	if err := json.Unmarshal(rec.Body.Bytes(), &syncItems); err != nil || len(syncItems) != 2 {
		t.Fatalf("expected 2 sync items, got %d err=%v", len(syncItems), err)
	}
	if !strings.Contains(rec.Body.String(), `"Format":"KEPUB"`) {
		t.Fatalf("expected KEPUB format in sync payload")
	}

	// OPDS 1.2 catalog returns valid Atom acquisition feed with EPUB links
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/kobo/"+tok+"/opds.xml", nil))
	if rec.Code != 200 || !strings.Contains(rec.Body.String(), "opds-spec.org/acquisition") || !strings.Contains(rec.Body.String(), pub2.BookID+".epub") {
		t.Fatalf("unexpected OPDS catalog: %d %s", rec.Code, rec.Body.String())
	}

	// Kobo collection tag auto-pins pub1 so Prune(1) spares pub1 and prunes nothing if pub2 is latest!
	tagBody := `{"Name":"Saved","Items":[{"RevisionId":"` + pub1.BookID + `"}]}`
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodPost, "/kobo/"+tok+"/v1/library/tags", strings.NewReader(tagBody)))
	if rec.Code != 201 {
		t.Fatalf("expected 201 creating tag, got %d", rec.Code)
	}
	pruned, err := store.Prune(1, "default", false)
	if err != nil || len(pruned) != 0 {
		t.Fatalf("expected pinned edition spared by Prune(1), got pruned=%d err=%v", len(pruned), err)
	}

	// Cover thumbnail JPEG renders cleanly
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/kobo/"+tok+"/v1/books/"+pub2.BookID+"/thumbnail/355/530/false/image.jpg", nil))
	if rec.Code != 200 || rec.Header().Get("Content-Type") != "image/jpeg" || rec.Body.Len() < 1000 {
		t.Fatalf("unexpected cover thumbnail response: code=%d ct=%s len=%d", rec.Code, rec.Header().Get("Content-Type"), rec.Body.Len())
	}

	// Device-neutral /shelf/<token>/, /shelf/<token>/opds.xml, /opds/<token>, and /shelf/<token>/latest.epub
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/shelf/"+tok+"/", nil))
	if rec.Code != 200 || !strings.Contains(rec.Body.String(), "agu shelf") {
		t.Fatalf("expected 200 on /shelf/<token>/, got %d", rec.Code)
	}
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/opds/"+tok, nil))
	if rec.Code != 200 || !strings.Contains(rec.Body.String(), "/shelf/"+tok+"/v1/download/"+pub2.BookID+".epub") {
		t.Fatalf("expected device-neutral OPDS links on /opds/<token>, got %d %s", rec.Code, rec.Body.String())
	}
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/shelf/"+tok+"/latest.epub", nil))
	if rec.Code != 200 || rec.Header().Get("Content-Type") != "application/epub+zip" {
		t.Fatalf("expected 200 EPUB on /shelf/<token>/latest.epub, got %d", rec.Code)
	}
	if got := RedactSecrets("https://x.ts.net/shelf/" + tok + "/opds.xml"); strings.Contains(got, tok) || !strings.Contains(got, "/shelf/[redacted]") {
		t.Fatalf("RedactSecrets failed on /shelf/ token: %q", got)
	}
}

func TestSyncDeliveryTimestampStampsNewEntitlement(t *testing.T) {
	ed := PublishedEdition{
		BookID:      "book-1",
		PublishedAt: "2026-12-19T05:05:01Z",
		ModifiedAt:  "2026-12-19T05:05:01Z",
	}
	deliveredAt := "2026-12-19T06:15:00Z"
	ent := bookEntitlement(ed, deliveredAt)
	if ent["Created"] != deliveredAt || ent["LastModified"] != deliveredAt {
		t.Fatalf("expected Created/LastModified stamped with delivery time %q, got %+v", deliveredAt, ent)
	}
	store, err := OpenStore(t.TempDir())
	if err != nil {
		t.Fatalf("OpenStore: %v", err)
	}
	defer store.Close()
	rs := store.GetReadingStateAt(ed, deliveredAt)
	if rs["PriorityTimestamp"] != deliveredAt || rs["Created"] != deliveredAt {
		t.Fatalf("expected default ReadingState stamped with delivery time %q, got %+v", deliveredAt, rs)
	}
}
