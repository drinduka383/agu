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

func TestLocalUsefulTitleOutranksBodyOnlyAndPartisan(t *testing.T) {
	now := time.Date(2026, 12, 18, 6, 0, 0, 0, time.UTC)
	pub := now.Add(-3 * time.Hour)
	profile := config.ReaderProfile{
		City:              "Prishtina",
		CountryRegion:     "Kosovo",
		NearbyRegions:     []string{"Kosova", "Prishtinë"},
		Languages:         []string{"en", "sq"},
		BroadInterests:    map[string]int{"politics_government": 0, "science": 3},
		SpecificInterests: map[string]int{"robotics": 3},
		LocalInformation: config.LocalInformationPreferences{
			Appetite:         3,
			Policy:           "ordinary",
			UsefulCategories: []string{"civic_infrastructure", "public_services", "local_economy"},
		},
	}

	usefulTitle := UnifiedCandidate{
		StoryKey:       "feed:rel:budget",
		Provider:       "feed:rel",
		ProviderKind:   "feed",
		SourceID:       "rel",
		Section:        "Local",
		Title:          "Deputetët miratojnë buxhetin e Kosovës për vitin 2027",
		Language:       "sq",
		PublishedAt:    &pub,
		PlainText:      "Buxheti i vitit 2027 përfshin investime në energji dhe infrastrukturë publike në Kosovë.",
		EffectiveWords: 220,
		BasePriority:   3,
		IsLocal:        true,
	}
	incidentalBody := UnifiedCandidate{
		StoryKey:       "feed:wire:accident",
		Provider:       "feed:wire",
		ProviderKind:   "feed",
		SourceID:       "wire",
		Section:        "Local",
		Title:          "Një aksident trafiku në rrugën magjistrale",
		Language:       "sq",
		PublishedAt:    &pub,
		PlainText:      "Personi i lënduar në Kosovë u dërgua në spital për trajtim mjekësor.",
		EffectiveWords: 220,
		BasePriority:   3,
		IsLocal:        true,
	}
	partisanOnly := UnifiedCandidate{
		StoryKey:       "feed:rel:partisan",
		Provider:       "feed:rel",
		ProviderKind:   "feed",
		SourceID:       "rel",
		Section:        "Local",
		Title:          "Opozita akuzon kryeministrin në Kuvendi për deklarata politike",
		Language:       "sq",
		PublishedAt:    &pub,
		PlainText:      "Përplasje verbale mes partive në Kosovë.",
		EffectiveWords: 220,
		BasePriority:   3,
		IsLocal:        true,
	}
	kagiOutage := UnifiedCandidate{
		StoryKey:     "kagi:outage",
		Provider:     "kagi-news",
		ProviderKind: "kagi",
		SourceID:     "kagi-news",
		Section:      "Local",
		Title:        "KEDS plans power outages in four regions of Kosovo",
		Language:     "en",
		PublishedAt:  &pub,
		PlainText:    "Planned grid maintenance will cause power outages across Kosovo.",
		BasePriority: 1.5,
		IsLocal:      true,
		RawStory: &model.Story{
			ID:       "kagi:outage",
			Title:    "KEDS plans power outages in four regions of Kosovo",
			Language: "en",
			Scope:    "local",
			ContentBlocks: []model.StoryContentBlock{
				{Kind: "summary", Text: "Planned grid maintenance will cause power outages across four regions of Kosovo affecting 12000 households."},
				{Kind: "talking_point", Text: "Substation upgrades run from 09:00 to 14:00."},
			},
			SourceItems: []model.Item{{Key: "s1", SourceName: "KALLXO"}, {Key: "s2", SourceName: "REL"}},
		},
	}

	ok1, scUseful, _, _ := scoreCandidate(usefulTitle, profile, now)
	ok2, scIncidental, _, _ := scoreCandidate(incidentalBody, profile, now)
	ok3, scPartisan, _, _ := scoreCandidate(partisanOnly, profile, now)
	ok4, scKagi, _, _ := scoreCandidate(kagiOutage, profile, now)
	if !ok1 || !ok2 || !ok3 || !ok4 {
		t.Fatalf("expected all local candidates admitted: %v %v %v %v", ok1, ok2, ok3, ok4)
	}
	if scUseful <= scIncidental+0.9 {
		t.Fatalf("expected title-useful local (%.3f) to clearly outrank body-only incidental (%.3f)", scUseful, scIncidental)
	}
	if scIncidental <= scPartisan+1.5 {
		t.Fatalf("expected partisan-only headline (%.3f) penalized well below incidental (%.3f)", scPartisan, scIncidental)
	}
	if scUseful < 10.0 {
		t.Fatalf("expected strong local useful story to compete with English specific interests (>=10.0), got %.3f", scUseful)
	}
	if scKagi < 9.5 {
		t.Fatalf("expected Kagi local infrastructure brief to compete fairly (>=9.5), got %.3f", scKagi)
	}
}

func TestFeedFiltersPodcastEpisodesAndLinkListDumps(t *testing.T) {
	now := time.Date(2026, 12, 19, 6, 0, 0, 0, time.UTC)
	pub := now.Add(-2 * time.Hour)
	profile := config.ReaderProfile{
		Languages:         []string{"en"},
		SpecificInterests: map[string]int{"open_source": 3, "semiconductors": 3},
	}

	podcast := UnifiedCandidate{
		StoryKey:       "feed:hackaday:pod399",
		Provider:       "feed:hackaday",
		ProviderKind:   "feed",
		Title:          "Hackaday Podcast Episode 399: SDRs Aplenty and Random Rants",
		Language:       "en",
		PublishedAt:    &pub,
		BodyXHTML:      "<p>Another episode today looking at open-source firmware and SDR hacks.</p>",
		PlainText:      "Another episode today looking at open-source firmware and SDR hacks.",
		EffectiveWords: 120,
		BasePriority:   2,
	}
	if ok, _, reason, _ := scoreCandidate(podcast, profile, now); ok || reason != "audio_podcast_episode" {
		t.Fatalf("expected podcast episode rejected, got ok=%v reason=%q", ok, reason)
	}

	var sb string
	sb = "<p>Quick intro to the week.</p><ul>"
	for i := 0; i < 20; i++ {
		sb += "<li>Item link summary for chip industry news</li>"
	}
	sb += "</ul>"
	linkDump := UnifiedCandidate{
		StoryKey:       "feed:semi:week",
		Provider:       "feed:semiengineering",
		ProviderKind:   "feed",
		Title:          "Chip Industry Week In Review",
		Language:       "en",
		PublishedAt:    &pub,
		BodyXHTML:      sb,
		PlainText:      "Quick intro to the week and semiconductor chip design news across twenty links.",
		EffectiveWords: 180,
		BasePriority:   2,
	}
	if ok, _, reason, _ := scoreCandidate(linkDump, profile, now); ok || reason != "link_list_or_show_notes" {
		t.Fatalf("expected link-list roundup rejected, got ok=%v reason=%q", ok, reason)
	}

	proseWithBullets := UnifiedCandidate{
		StoryKey:       "feed:semi:real",
		Provider:       "feed:semiengineering",
		ProviderKind:   "feed",
		Title:          "New EUV Lithography Inspection Architecture",
		Language:       "en",
		PublishedAt:    &pub,
		BodyXHTML:      "<p>P1</p><p>P2</p><p>P3</p><p>P4</p><p>P5</p><p>P6</p><p>P7</p><p>P8</p><p>P9</p><p>P10</p><ul><li>Bullet A</li><li>Bullet B</li><li>Bullet C</li><li>Bullet D</li></ul>",
		PlainText:      "Researchers detailed a new semiconductor EUV lithography and wafer inspection chip design architecture.",
		EffectiveWords: 220,
		BasePriority:   2,
	}
	if ok, _, reason, _ := scoreCandidate(proseWithBullets, profile, now); !ok {
		t.Fatalf("expected normal article with short bullet list admitted, got reason=%q", reason)
	}
}

func TestDeduplicateMergesCrossOutletRewriteByLeadOverlap(t *testing.T) {
	now := time.Date(2026, 12, 25, 6, 0, 0, 0, time.UTC)
	pubA := now.Add(-3 * time.Hour)
	pubB := now.Add(-2 * time.Hour)

	cands := []UnifiedCandidate{
		{
			StoryKey:       "feed:rel:kgjk",
			Provider:       "feed:evropa-e-lire",
			ProviderKind:   "feed",
			SourceID:       "evropa-e-lire",
			Language:       "sq",
			CanonicalURL:   "https://www.evropaelire.org/a/kosova-konkurs-gjyqtare/1.html",
			PublishedAt:    &pubA,
			Title:          "KGJK hap konkurs për gjyqtarë serbë, gati katër vjet pas dorëheqjes së tyre",
			PlainText:      "Këshilli Gjyqësor i Kosovës ka shpallur konkurs për rekrutimin e pesë gjyqtarëve nga komuniteti serb në Divizionin e Gjykatës së Apelit në Mitrovicë. Konkursi është i hapur deri më 15 janar 2027 dhe synon plotësimin e vendeve vakante pas dorëheqjeve kolektive në veri të Kosovës në nëntor 2022.",
			EffectiveWords: 500,
			BasePriority:   3,
		},
		{
			StoryKey:       "feed:kallxo:kgjk",
			Provider:       "feed:kallxo",
			ProviderKind:   "feed",
			SourceID:       "kallxo",
			Language:       "sq",
			CanonicalURL:   "https://kallxo.com/lajm/kgjk-shpall-konkurs-pese-gjyqtare-mitrovice",
			PublishedAt:    &pubB,
			Title:          "KGJK shpall konkurs për pesë gjyqtarë nga komuniteti serb në Divizionin e Gjykatës së Apelit në Mitrovicë",
			PlainText:      "Këshilli Gjyqësor i Kosovës njofton se ka hapur konkurs për rekrutimin e pesë gjyqtarëve nga komuniteti serb në Divizionin e Gjykatës së Apelit në Mitrovicë. Afati për aplikim zgjat deri më 15 janar 2027 për plotësimin e vendeve vakante pas dorëheqjeve kolektive në veri të Kosovës.",
			EffectiveWords: 420,
			BasePriority:   3,
		},
		// Unrelated series articles sharing 4 headline tokens (overlap 4/7 = 0.57 < 0.75)
		// enter the second-stage lead check and must NOT falsely merge!
		{
			StoryKey:       "feed:core77:kitchen",
			Provider:       "feed:core77",
			ProviderKind:   "feed",
			SourceID:       "core77",
			Language:       "en",
			CanonicalURL:   "https://core77.com/kitchen-2026",
			PublishedAt:    &pubA,
			Title:          "Best Kitchen and Food Related Designs Spotted in 2026",
			PlainText:      "Ceramic espresso drippers, induction cookware, forged chef knives, modular pantry jars, and tabletop composting bins stood out across studio kitchens this year.",
			EffectiveWords: 220,
			BasePriority:   2,
		},
		{
			StoryKey:       "feed:core77:student",
			Provider:       "feed:core77",
			ProviderKind:   "feed",
			SourceID:       "core77",
			Language:       "en",
			CanonicalURL:   "https://core77.com/student-2026",
			PublishedAt:    &pubB,
			Title:          "Best Industrial Design Student Projects Spotted in 2026",
			PlainText:      "Folding cargo bicycles, ultra-light commuter wheelchairs, magnesium suspension forks, hub-motor microcars, and urban tram interiors led university exhibition showcases worldwide.",
			EffectiveWords: 220,
			BasePriority:   2,
		},
	}

	merged, notes := DeduplicateCandidates(cands, []string{"en", "sq"})
	if len(merged) != 3 || len(notes) != 1 {
		t.Fatalf("expected 3 unique candidates and 1 merge note, got merged=%d notes=%+v", len(merged), notes)
	}
	if merged[0].StoryKey != "feed:rel:kgjk" {
		t.Fatalf("expected richer REL story to win KGJK merge, got %q", merged[0].StoryKey)
	}

	// Verify corpus-DF stopword filtering works in another non-English language (e.g. German)
	// with zero hardcoded German stopwords: ubiquitous corpus filler words ("heute", "wurde",
	// "durch", "nicht", "sagte") appearing in >45% of German items must NOT cause false merges.
	deFiller := "heute wurde durch nicht sagte berichtete weiter bleiben "
	deCands := []UnifiedCandidate{
		{
			StoryKey: "de:1", Provider: "feed:a", ProviderKind: "feed", SourceID: "a", Language: "de", PublishedAt: &pubA, EffectiveWords: 200,
			Title:     "Berlin startet neues Programm für Schulen im Winter 2026",
			PlainText: deFiller + "Grundschulen erhalten moderne Heizungen Photovoltaik Sensoren Klassenzimmer Sanierung Finanzierung Bezirk Mitte Lehrkräfte Eltern.",
		},
		{
			StoryKey: "de:2", Provider: "feed:b", ProviderKind: "feed", SourceID: "b", Language: "de", PublishedAt: &pubB, EffectiveWords: 200,
			Title:     "Berlin beendet altes Programm für Brücken im Winter 2026",
			PlainText: deFiller + "Autobahnbrücke Stahlträger Baustelle Sperrung Umleitung Güterverkehr Pendler Straßenbau Betonpfeiler Inspektion.",
		},
	}
	bgTitles := []string{
		"München erweitert Straßenbahnnetz im Süden",
		"Hamburg meldet starken Umschlag im Hafen",
		"Köln restauriert historisches Rathaus",
		"Stuttgart testet leise Elektrobusse",
		"Leipzig plant große Herbstmesse",
	}
	for idx, bt := range bgTitles {
		deCands = append(deCands, UnifiedCandidate{
			StoryKey: "de:" + string(rune('3'+idx)), Provider: "feed:c", ProviderKind: "feed", SourceID: "c", Language: "de", PublishedAt: &pubA, EffectiveWords: 200,
			Title:     bt,
			PlainText: deFiller + bt + " forschung kultur wirtschaft energie.",
		})
	}
	deMerged, deNotes := DeduplicateCandidates(deCands, []string{"de"})
	if len(deMerged) != len(deCands) || len(deNotes) != 0 {
		t.Fatalf("expected corpus-DF to prevent false German merge, got merged=%d notes=%+v", len(deMerged), deNotes)
	}
}
