package pipeline

import (
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/drinduka383/agu/internal/config"
	"github.com/drinduka383/agu/internal/epub"
	"github.com/drinduka383/agu/internal/model"
	"github.com/drinduka383/agu/internal/state"
)

func TestComposeDedupeAndOfflineReplay(t *testing.T) {
	now := time.Date(2026, 12, 10, 6, 0, 0, 0, time.UTC)
	pub := now.Add(-2 * time.Hour)
	cfg := config.AguConfig{
		ProfileName: "test",
		Edition: config.EditionSettings{
			Title:           "agu",
			Timezone:        "Europe/Belgrade",
			Language:        "en",
			Languages:       []string{"en", "sq"},
			MinimumMinutes:  5,
			TargetMinutes:   10,
			MaximumMinutes:  14,
			MaxPerFeed:      3,
			MaxPerSection:   5,
			CoverStyle:      "aperture",
			FontScale:       1.0,
			OutputDir:       t.TempDir(),
			StateDB:         filepath.Join(t.TempDir(), "agu.sqlite3"),
		},
		Profile: config.ReaderProfile{
			City:              "Prishtina",
			CountryRegion:     "Kosovo",
			Languages:         []string{"en", "sq"},
			SpecificInterests: map[string]int{"biorobotics": 5},
			BroadInterests:    map[string]int{"politics_government": 0, "science": 3},
			Exclusions:        []string{"sport"},
			LocalInformation: config.LocalInformationPreferences{
				Appetite:         2,
				Policy:           "useful_local",
				UsefulCategories: []string{"university", "civic_infrastructure"},
			},
		},
	}

	cands := []UnifiedCandidate{
		{
			StoryKey:       "feed:f1:1",
			Provider:       "feed:f1",
			ProviderKind:   "feed",
			SourceID:       "f1",
			SourceName:     "IEEE",
			Section:        "Robotics",
			Title:          "Soft Robotics Hand Uses Tendon Actuation",
			Language:       "en",
			CanonicalURL:   "https://example.org/hand",
			SourceURLs:     []string{"https://example.org/hand"},
			PublishedAt:    &pub,
			BodyXHTML:      "<p>Researchers built a bio-inspired soft robotics tendon hand for rehabilitation robotics with 94% grasp reliability across 200 clinical trials.</p>",
			PlainText:      "Researchers built a bio-inspired soft robotics tendon hand for rehabilitation robotics with 94% grasp reliability across 200 clinical trials.",
			ReadingSeconds: 120,
			EffectiveWords: 160,
			BasePriority:   2,
		},
		{
			// Duplicate of story 1 by URL — should merge cleanly!
			StoryKey:       "kagi:dup1",
			Provider:       "kagi-news",
			ProviderKind:   "kagi",
			SourceID:       "kagi-news",
			SourceName:     "Kagi brief",
			Section:        "Tech",
			Title:          "Soft Robotics Hand Uses Tendon Actuation",
			Language:       "en",
			CanonicalURL:   "https://www.example.org/hand?utm_source=kagi",
			SourceURLs:     []string{"https://www.example.org/hand?utm_source=kagi"},
			PublishedAt:    &pub,
			BodyXHTML:      "<p>Short summary.</p>",
			PlainText:      "Short summary.",
			ReadingSeconds: 45,
			EffectiveWords: 20,
		},
		{
			// Excluded term ("sports") — must be filtered out!
			StoryKey:       "feed:f1:2",
			Provider:       "feed:f1",
			ProviderKind:   "feed",
			SourceID:       "f1",
			SourceName:     "Wire",
			Section:        "News",
			Title:          "Local Sports League Championship",
			Language:       "en",
			CanonicalURL:   "https://example.org/sports",
			BodyXHTML:      "<p>Championship sports match tonight.</p>",
			PlainText:      "Championship sports match tonight.",
			ReadingSeconds: 60,
			EffectiveWords: 50,
		},
	}

	ed, ledger, _, mergeNotes, used := ComposeUnified(cands, cfg, state.ContinuitySnapshot{Schema: 2, Stories: map[string]state.PriorStory{}}, now, "2026-12-10")
	if len(mergeNotes) != 1 {
		t.Fatalf("expected 1 merged duplicate, got %d", len(mergeNotes))
	}
	if len(ed.Items) != 1 || len(ledger) != 1 || used != 120 {
		t.Fatalf("expected 1 selected story (120s), got items=%d used=%d", len(ed.Items), used)
	}

	// Build a minimal v2 snapshot on disk and test ReplayEdition end-to-end
	snapDir := filepath.Join(t.TempDir(), "snapshot")
	if err := os.MkdirAll(snapDir, 0o755); err != nil {
		t.Fatal(err)
	}
	stPath := filepath.Join(snapDir, "state-input.json")
	_ = writeJSONAtomic(stPath, state.ContinuitySnapshot{Schema: 2, Stories: map[string]state.PriorStory{}})
	fPath := filepath.Join(snapDir, "feeds.json")
	_ = writeJSONAtomic(fPath, feedsPayload{
		CapturedAt: now.Format(time.RFC3339),
		FeedHealth: []map[string]any{},
		Items: []serializedItem{{
			Key:                     "k1",
			SourceID:                "f1",
			SourceName:              "Prishtina Insight",
			CanonicalURL:            "https://prishtinainsight.com/lab",
			Title:                   "Prishtina University Opens Soft Robotics Laboratory",
			PublishedAt:             pub.Format(time.RFC3339),
			FirstSeenAt:             now.Format(time.RFC3339),
			BodyXHTML:               "<p>The university campus in Prishtina opened a soft robotics and rehabilitation robotics research laboratory for engineering students with modern motion capture equipment and testing benches.</p>",
			HasFullFeedContent:      true,
			EstimatedReadingMinutes: 2,
			Section:                 "Local",
			Language:                "en",
		}},
	})
	stB, _ := os.ReadFile(stPath)
	fB, _ := os.ReadFile(fPath)
	_ = writeJSONAtomic(filepath.Join(snapDir, "manifest.json"), snapshotManifest{
		Schema:           SnapshotSchema,
		Kind:             SnapshotKind,
		CreatedAt:        now.Format(time.RFC3339),
		Timezone:         "Europe/Belgrade",
		StateInputFile:   "state-input.json",
		StateInputSHA256: sha256Hex(stB),
		FeedsFile:        "feeds.json",
		FeedsSHA256:      sha256Hex(fB),
		ResearchErrors:   []string{},
	})

	outEPUB := filepath.Join(t.TempDir(), "replay.epub")
	rep, err := ReplayEdition(cfg, snapDir, outEPUB)
	if err != nil {
		t.Fatalf("ReplayEdition failed: %v", err)
	}
	if rep["story_count"].(int) != 1 {
		t.Fatalf("expected 1 story in replay, got %+v", rep)
	}
	if err := epub.ValidateEPUB(outEPUB); err != nil {
		t.Fatalf("replayed EPUB invalid: %v", err)
	}
}

func TestBuildEditionIfMissingSkipsExistingDate(t *testing.T) {
	tmp := t.TempDir()
	dbPath := filepath.Join(tmp, "agu.sqlite3")
	st, err := state.Open(dbPath)
	if err != nil {
		t.Fatalf("state.Open: %v", err)
	}
	now := time.Date(2026, 12, 12, 6, 0, 0, 0, time.UTC)
	if err := st.RecordEdition("urn:sha256:existing", "2026-12-12", now, "agu", filepath.Join(tmp, "agu-2026-12-12.epub"), "abc123", tmp, 600, nil, "", ""); err != nil {
		t.Fatalf("RecordEdition: %v", err)
	}
	st.Close()

	cfg := config.AguConfig{
		ProfileName: "default",
		Edition: config.EditionSettings{
			Title:     "agu",
			Timezone:  "Europe/Belgrade",
			OutputDir: tmp,
			StateDB:   dbPath,
		},
	}
	rep, err := BuildEdition(t.Context(), cfg, BuildOptions{
		AsOf:      &now,
		IfMissing: true,
	})
	if err != nil {
		t.Fatalf("BuildEdition(--if-missing) failed: %v", err)
	}
	if skipped, _ := rep["skipped"].(bool); !skipped {
		t.Fatalf("expected skipped=true, got %+v", rep)
	}
	if rep["edition_id"] != "urn:sha256:existing" {
		t.Fatalf("unexpected skipped report: %+v", rep)
	}
}

func TestApplyFetchedCandidateImagesUpdatesCost(t *testing.T) {
	cands := []UnifiedCandidate{{
		StoryKey:               "feed:demo:item1",
		ProviderKind:           "feed",
		SourceName:             "Demo",
		Title:                  "Example headline",
		PublicationDateDisplay: "13 December 2026",
		PlainText:              "Short article body text for testing.",
		ReadingSeconds:         5,
	}}
	img := &model.ArticleImage{
		Data:      []byte{0xff, 0xd8, 0xff, 0xd9},
		MediaType: "image/jpeg",
		Caption:   "A lengthy descriptive photograph caption containing many extra words so reading time increases measurably.",
	}
	if !applyFetchedCandidateImages(cands, map[string]*model.ArticleImage{"feed:demo:item1": img}) {
		t.Fatal("expected a changed reading cost")
	}
	if cands[0].Image == nil || len(cands[0].Image.Data) == 0 {
		t.Fatal("expected image attached to candidate")
	}
	if cands[0].ReadingSeconds <= 5 {
		t.Fatalf("expected ReadingSeconds updated for caption, got %d", cands[0].ReadingSeconds)
	}
	cands[0].Image = nil
	if applyFetchedCandidateImages(cands, map[string]*model.ArticleImage{cands[0].StoryKey: img}) || cands[0].Image != img {
		t.Fatal("an image with the same caption cost should attach without reselection")
	}
}
