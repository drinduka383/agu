package kagi

import (
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/drinduka383/agu/internal/model"
)

func TestNormalizeAndMergeKagiStories(t *testing.T) {
	now := time.Date(2026, 12, 10, 6, 0, 0, 0, time.UTC)
	raw1 := map[string]any{
		"id":            "k-1",
		"title":         "European Grid Battery Milestone",
		"short_summary": "Storage capacity doubled in 2026 [reuters.com#1].",
		"talking_points": []any{
			"Grid stability improved during winter peaks [reuters.com#1].",
		},
		"articles": []any{
			map[string]any{"link": "https://reuters.com/energy/grid", "title": "Reuters grid", "domain": "reuters.com"},
			map[string]any{"link": "https://ft.com/content/grid", "title": "FT grid", "domain": "ft.com"},
		},
		"primary_image": map[string]any{
			"url":     "https://kagiproxy.com/img/abc.jpg",
			"caption": "Grid battery facility",
		},
	}
	raw2 := map[string]any{
		"id":            "k-2",
		"title":         "European Grid Battery Milestone",
		"short_summary": "Storage capacity doubled across Europe.",
		"articles": []any{
			map[string]any{"link": "https://reuters.com/energy/grid", "title": "Reuters grid", "domain": "reuters.com"},
			map[string]any{"link": "https://ft.com/content/grid", "title": "FT grid", "domain": "ft.com"},
		},
	}
	s1, ok := NormalizeStory(raw1, "world", "World", now)
	if !ok {
		t.Fatal("NormalizeStory 1 failed")
	}
	if len(s1.ContentBlocks) < 2 || len(s1.ContentBlocks[0].Citations) != 1 {
		t.Fatalf("expected citation extracted on summary, got %+v", s1.ContentBlocks)
	}
	s2, ok := NormalizeStory(raw2, "business", "Business", now)
	if !ok {
		t.Fatal("NormalizeStory 2 failed")
	}
	merged := MergeCategoryDuplicates([]model.Story{s1, s2})
	if len(merged) != 1 {
		t.Fatalf("expected duplicate merge into 1 story, got %d", len(merged))
	}
	if len(merged[0].Topics) != 2 {
		t.Fatalf("expected both category topics preserved, got %v", merged[0].Topics)
	}
}

func TestLoadSnapshotChecksumVerification(t *testing.T) {
	dir := t.TempDir()
	rawDir := filepath.Join(dir, "raw")
	if err := os.MkdirAll(rawDir, 0o755); err != nil {
		t.Fatal(err)
	}
	catBytes := []byte(`{"batchId":"b1","createdAt":"2026-12-10T06:00:00Z","categories":[{"categoryId":"world","id":"1","categoryName":"World"}]}`)
	storyBytes := []byte(`{"stories":[{"id":"s1","title":"Test Story","short_summary":"Summary text.","articles":[{"link":"https://example.org/a","title":"A","domain":"example.org"}]}]}`)
	histBytes := []byte(`{"schema":1,"stories":{}}`)
	_ = os.WriteFile(filepath.Join(rawDir, "000-batch_categories.json"), catBytes, 0o644)
	_ = os.WriteFile(filepath.Join(rawDir, "001-stories.json"), storyBytes, 0o644)
	_ = os.WriteFile(filepath.Join(dir, "history-input.json"), histBytes, 0o644)
	m := snapshotManifest{
		Schema:             1,
		Kind:               "kaagu-kagi-batch",
		BatchID:            "b1",
		CreatedAt:          "2026-12-10T06:00:00Z",
		CapturedAt:         "2026-12-10T06:05:00Z",
		Language:           "en",
		CategoryIDs:        []string{"world"},
		HistoryInputSHA256: sha256Hex(histBytes),
		Responses: []manifestResponse{
			{Kind: "batch_categories", URL: "https://kite.kagi.com/api/batches/b1/categories", Path: "raw/000-batch_categories.json", SHA256: sha256Hex(catBytes)},
			{Kind: "stories", URL: "https://kite.kagi.com/api/batches/b1/categories/1/stories", Path: "raw/001-stories.json", SHA256: sha256Hex(storyBytes), CategoryID: "world"},
		},
	}
	mb, _ := jsonIndentBytes(m)
	_ = os.WriteFile(filepath.Join(dir, "manifest.json"), mb, 0o644)

	corpus, err := LoadSnapshot(dir)
	if err != nil {
		t.Fatalf("LoadSnapshot failed: %v", err)
	}
	if corpus.BatchID != "b1" || len(corpus.Stories) != 1 {
		t.Fatalf("unexpected corpus: %+v", corpus)
	}
}
