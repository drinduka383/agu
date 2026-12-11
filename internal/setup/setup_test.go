package setup

import (
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"path/filepath"
	"strings"
	"testing"
)

func TestSetupServerSecurityAndEndpoints(t *testing.T) {
	cfgPath := filepath.Join(t.TempDir(), "agu.toml")

	// Must refuse non-loopback bind
	if _, err := NewServer(cfgPath, "0.0.0.0", 0, false); err == nil {
		t.Fatal("expected non-loopback bind rejected")
	}

	srv, err := NewServer(cfgPath, "127.0.0.1", 0, false)
	if err != nil {
		t.Fatalf("NewServer failed: %v", err)
	}
	go func() { _ = srv.Serve() }()
	defer srv.Close()

	// GET / serves embedded HTML with bootstrap JSON
	resp, err := http.Get(srv.URL)
	if err != nil {
		t.Fatalf("GET / failed: %v", err)
	}
	body, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	if resp.StatusCode != 200 || !strings.Contains(string(body), srv.CSRFToken) {
		t.Fatalf("expected 200 with embedded CSRF token, got %d", resp.StatusCode)
	}

	// GET /assets/setup.js succeeds
	resp, err = http.Get(srv.URL + "assets/setup.js")
	if err != nil || resp.StatusCode != 200 {
		t.Fatalf("expected 200 for setup.js, got %v %v", resp, err)
	}
	resp.Body.Close()

	// POST without CSRF is rejected with 403
	resp, err = http.Post(srv.URL+"api/validate", "application/json", strings.NewReader("{}"))
	if err != nil || resp.StatusCode != 403 {
		t.Fatalf("expected 403 without CSRF, got %v %v", resp, err)
	}
	resp.Body.Close()

	// GET /api/host/status returns OS + Tailscale/Kobo device probe
	resp, err = http.Get(srv.URL + "api/host/status")
	if err != nil || resp.StatusCode != 200 {
		t.Fatalf("GET /api/host/status failed: %v %v", resp, err)
	}
	var statusObj map[string]any
	_ = json.NewDecoder(resp.Body).Decode(&statusObj)
	resp.Body.Close()
	if ok, _ := statusObj["ok"].(bool); !ok {
		t.Fatalf("unexpected /api/host/status payload: %+v", statusObj)
	}

	// POST /api/save with CSRF validates and saves agu.toml
	stResp, _ := http.Get(srv.URL + "api/state")
	var stEnv struct {
		State map[string]any `json:"state"`
	}
	_ = json.NewDecoder(stResp.Body).Decode(&stEnv)
	stResp.Body.Close()
	payload, _ := json.Marshal(stEnv.State)
	req, _ := http.NewRequest(http.MethodPost, srv.URL+"api/save", bytes.NewReader(payload))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Agu-Csrf", srv.CSRFToken)
	resp, err = http.DefaultClient.Do(req)
	if err != nil || resp.StatusCode != 200 {
		t.Fatalf("POST /api/save failed: %v %v", resp, err)
	}
	resp.Body.Close()
}
