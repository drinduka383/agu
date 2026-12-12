package state

import (
	"path/filepath"
	"testing"
	"time"

	"github.com/drinduka383/agu/internal/config"
	"github.com/drinduka383/agu/internal/feeds"
	"github.com/drinduka383/agu/internal/text"
)

func TestAguStateRoundTripAndContinuity(t *testing.T) {
	dbPath := filepath.Join(t.TempDir(), "agu.sqlite3")
	st, err := Open(dbPath)
	if err != nil {
		t.Fatalf("Open failed: %v", err)
	}
	defer st.Close()

	now := time.Date(2026, 12, 10, 6, 0, 0, 0, time.UTC)
	if err := st.SaveFeedResults([]feeds.FeedResult{{
		Feed:         config.FeedConfig{ID: "f1", URL: "https://example.org/rss"},
		ETag:         `"abc"`,
		LastModified: "Thu, 10 Dec 2026 05:00:00 GMT",
		Body:         []byte("<rss/>"),
	}}, now); err != nil {
		t.Fatalf("SaveFeedResults failed: %v", err)
	}
	states, err := st.SourceStates()
	if err != nil || states["f1"].ETag != `"abc"` {
		t.Fatalf("unexpected SourceStates: %+v err=%v", states, err)
	}

	claims := text.MultilingualUpdateClaims("RISC-V group ratified vector spec 1.0 in 2025.", "en")
	if err := st.RecordEdition(
		"urn:sha256:ed1", "2026-12-10", now, "agu",
		filepath.Join(t.TempDir(), "ed.epub"), "deadbeef", t.TempDir(),
		420,
		[]LedgerStory{{
			StoryKey:       "story:1",
			CanonicalURL:   "https://example.org/riscv?utm_source=x",
			Title:          "RISC-V Ratifies Vector Extension Specification",
			Language:       "en",
			Provider:       "feed:f1",
			Section:        "Technology",
			ReadingSeconds: 420,
			UpdateClaims:   claims,
			SourceURLs:     []string{"https://example.org/riscv"},
			ContentHash:    "hash1",
		}},
		"", "",
	); err != nil {
		t.Fatalf("RecordEdition failed: %v", err)
	}

	snap, err := st.ContinuitySnapshot()
	if err != nil || len(snap.Stories) != 1 {
		t.Fatalf("unexpected ContinuitySnapshot: %+v err=%v", snap, err)
	}

	// Match by URL with different tracking query params
	if pk, _, reason, ok := MatchPriorStory(snap, "other:key", "http://www.example.org/riscv/?fbclid=99", "", nil, "Different title", now, 7); !ok || pk != "story:1" || reason != "url" {
		t.Fatalf("expected URL match, got ok=%v key=%q reason=%q", ok, pk, reason)
	}
	// Match by 7-day title similarity
	if pk, _, reason, ok := MatchPriorStory(snap, "other:key2", "https://other.org/a", "", nil, "RISC-V Ratifies Vector Extension Specification Today", now, 7); !ok || pk != "story:1" || reason != "title_similarity" {
		t.Fatalf("expected title_similarity match, got ok=%v key=%q reason=%q", ok, pk, reason)
	}

	summary, err := st.StatusSummary(5)
	if err != nil || summary["edition_count"].(int) != 1 || summary["published_story_count"].(int) != 1 {
		t.Fatalf("unexpected StatusSummary: %+v err=%v", summary, err)
	}

	ed, found, err := st.EditionForDate("2026-12-10")
	if err != nil || !found || ed["edition_id"] != "urn:sha256:ed1" {
		t.Fatalf("expected EditionForDate hit, got found=%v ed=%+v err=%v", found, ed, err)
	}
	if _, found, err := st.EditionForDate("2026-12-11"); err != nil || found {
		t.Fatalf("expected EditionForDate miss, got found=%v err=%v", found, err)
	}
}
