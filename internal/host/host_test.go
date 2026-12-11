package host

import (
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestPairKoboConfBackupFirst(t *testing.T) {
	dir := t.TempDir()
	confPath := filepath.Join(dir, "Kobo eReader.conf")
	orig := "[ApplicationPreferences]\nCurrentLocale=en_US\n\n[OneStoreServices]\napi_endpoint=https://storeapi.kobo.com\nimage_host=https://cdn.kobo.com\nother_key=keep_me\n\n[Reading]\nFontSize=24\n"
	if err := os.WriteFile(confPath, []byte(orig), 0o600); err != nil {
		t.Fatal(err)
	}

	// Must refuse without explicit confirm=true
	if _, err := PairKoboConf(confPath, "https://agu.ts.net/kobo/abc", "https://agu.ts.net", false); err == nil {
		t.Fatal("expected PairKoboConf to refuse when confirm=false")
	}

	backup, err := PairKoboConf(confPath, "https://agu.ts.net/kobo/abc", "https://agu.ts.net", true)
	if err != nil {
		t.Fatalf("PairKoboConf failed: %v", err)
	}
	// Mandatory backup must exist and match original verbatim
	bakBytes, err := os.ReadFile(backup)
	if err != nil || string(bakBytes) != orig {
		t.Fatalf("backup missing or mismatched: err=%v", err)
	}
	updated, err := os.ReadFile(confPath)
	if err != nil {
		t.Fatal(err)
	}
	s := string(updated)
	if !strings.Contains(s, "api_endpoint=https://agu.ts.net/kobo/abc") ||
		!strings.Contains(s, "image_host=https://agu.ts.net") ||
		!strings.Contains(s, "other_key=keep_me") ||
		!strings.Contains(s, "FontSize=24") {
		t.Fatalf("unexpected merged Kobo eReader.conf:\n%s", s)
	}
}

func TestVerifyPublicPingAndDoctor(t *testing.T) {
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/ping" {
			_, _ = w.Write([]byte("pong"))
			return
		}
		http.NotFound(w, r)
	}))
	defer ts.Close()

	res := VerifyPublicPing(context.Background(), ts.URL)
	if !res.OK || res.StatusCode != 200 {
		t.Fatalf("expected ping OK, got %+v", res)
	}

	doc := RunDoctor(filepath.Join("..", "..", "config", "agu.example.toml"))
	if !doc.OK {
		t.Fatalf("expected RunDoctor OK on agu.example.toml, got %+v", doc)
	}

	outDir := filepath.Join(t.TempDir(), "deploy")
	rep, err := GeneratePiDeploy(outDir, "/home/pi/agu/agu.toml", "/home/pi/kobo", "https://pi.tailnet.ts.net", "", "06:30", 8787)
	if err != nil || len(rep["files"].([]string)) != 5 {
		t.Fatalf("GeneratePiDeploy failed: err=%v rep=%+v", err, rep)
	}
}
