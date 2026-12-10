package config

import (
	"path/filepath"
	"testing"
)

func TestRealRepositoryConfigsLoadCleanly(t *testing.T) {
	cfg, err := LoadAguConfig(filepath.Join("..", "..", "config", "agu.example.toml"))
	if err != nil {
		t.Fatalf("LoadAguConfig(agu.example.toml) failed: %v", err)
	}
	if cfg.Edition.Title == "" || len(cfg.Feeds) != 2 {
		t.Fatalf("unexpected example config: %+v", cfg.Edition)
	}

	prof, err := LoadReaderProfile(filepath.Join("..", "..", "config", "alpha-prishtina.toml"))
	if err != nil {
		t.Fatalf("LoadReaderProfile(alpha-prishtina.toml) failed: %v", err)
	}
	if prof.City != "Prishtina" || len(prof.SpecificInterests) < 40 {
		t.Fatalf("unexpected alpha-prishtina profile: city=%q specific=%d", prof.City, len(prof.SpecificInterests))
	}
}

func TestFormStateRoundTripAndOPML(t *testing.T) {
	tmp := t.TempDir()
	target := filepath.Join(tmp, "agu.toml")
	state := DefaultFormState()
	state.Edition.Title = "Morning Paper"
	state.Edition.Languages = []string{"en", "sq", "ja"}
	state.Profile.City = "Kyoto"
	state.Kobo = KoboForm{Enabled: true, StateDir: "var/kobo", KeepLatest: 21}

	saved, err := SaveAguTOML(target, state)
	if err != nil {
		t.Fatalf("SaveAguTOML failed: %v", err)
	}
	if saved["ok"] != true {
		t.Fatalf("expected ok=true, got %v", saved)
	}
	hydrated, exists, err := LoadFormState(target, false)
	if err != nil || !exists {
		t.Fatalf("LoadFormState failed: exists=%v err=%v", exists, err)
	}
	if hydrated.Edition.Title != "Morning Paper" || hydrated.Profile.City != "Kyoto" || !hydrated.Kobo.Enabled || hydrated.Kobo.KeepLatest != 21 {
		t.Fatalf("roundtrip mismatch: %+v", hydrated)
	}

	opml := []byte(`<?xml version="1.0"?><opml version="2.0"><body><outline text="Science"><outline text="Quanta" xmlUrl="https://www.quantamagazine.org/feed/"/><outline text="Bad" xmlUrl="http://127.0.0.1/private.xml"/></outline></body></opml>`)
	feeds, err := ParseOPMLBytes(opml, "en", "", false)
	if err != nil || len(feeds) != 1 || feeds[0].Section != "Science" {
		t.Fatalf("unexpected OPML parse: feeds=%+v err=%v", feeds, err)
	}
}
