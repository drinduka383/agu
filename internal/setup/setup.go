// Package setup implements agu's loopback-only local settings studio (`agu setup`),
// serving the embedded shadcn/ui web app with CSRF + same-origin protection,
// configuration validation/saving, OPML import, and zero-setup hosting & Kobo pairing APIs.
package setup

import (
	"context"
	"crypto/rand"
	"crypto/subtle"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"time"

	"github.com/drinduka383/agu/internal/assets"
	"github.com/drinduka383/agu/internal/config"
	"github.com/drinduka383/agu/internal/deliver"
	"github.com/drinduka383/agu/internal/epub"
	"github.com/drinduka383/agu/internal/host"
	"github.com/drinduka383/agu/internal/kobo"
	"github.com/drinduka383/agu/internal/model"
)

const maxSetupBodyBytes = 1_000_000

var loopbackHosts = map[string]bool{
	"127.0.0.1": true,
	"localhost": true,
	"::1":       true,
}

type Server struct {
	HTTPServer *http.Server
	Listener   net.Listener
	URL        string
	CSRFToken  string
	funnelMu   sync.Mutex
	funnel     *host.EmbeddedFunnel
	funnelDir  string
	cancelAll  context.CancelFunc
}

func randomCSRF() string {
	b := make([]byte, 24)
	_, _ = rand.Read(b)
	return base64.RawURLEncoding.EncodeToString(b)
}

func isLoopback(h string) bool {
	return loopbackHosts[strings.ToLower(strings.TrimSpace(h))]
}

func renderSetupHTML(bootstrap map[string]any) ([]byte, error) {
	tmplBytes, err := assets.SetupFS.ReadFile("setup/index.html")
	if err != nil {
		return nil, err
	}
	bootJSON, err := json.Marshal(bootstrap)
	if err != nil {
		return nil, err
	}
	safeJSON := strings.ReplaceAll(string(bootJSON), "</", `<\/`)
	htmlStr := string(tmplBytes)
	htmlStr = strings.Replace(htmlStr, "<!--AGU_CSS-->", `<link rel="stylesheet" href="/assets/setup.css"/>`, 1)
	htmlStr = strings.Replace(htmlStr, "<!--AGU_BOOTSTRAP-->", safeJSON, 1)
	htmlStr = strings.Replace(htmlStr, "<!--AGU_JS-->", `<script src="/assets/setup.js" defer></script>`, 1)
	return []byte(htmlStr), nil
}

// NewServer creates and binds a loopback-only setup studio HTTP server.
func NewServer(configPath, bindHost string, port int, fresh bool) (*Server, error) {
	if bindHost == "" {
		bindHost = "127.0.0.1"
	}
	if !isLoopback(bindHost) {
		return nil, errors.New("agu setup only binds to loopback (127.0.0.1 / localhost / ::1)")
	}
	absTarget, err := filepath.Abs(configPath)
	if err != nil {
		return nil, err
	}
	csrf := randomCSRF()
	addr := net.JoinHostPort(bindHost, fmt.Sprintf("%d", port))
	ln, err := net.Listen("tcp", addr)
	if err != nil {
		return nil, err
	}
	actualPort := ln.Addr().(*net.TCPAddr).Port
	displayHost := bindHost
	if strings.Contains(displayHost, ":") {
		displayHost = "[" + displayHost + "]"
	}
	serverURL := fmt.Sprintf("http://%s:%d/", displayHost, actualPort)

	rootCtx, cancelAll := context.WithCancel(context.Background())
	srv := &Server{
		Listener:  ln,
		URL:       serverURL,
		CSRFToken: csrf,
		cancelAll: cancelAll,
	}

	resolveKoboDir := func(rawDir string) string {
		d := strings.TrimSpace(rawDir)
		if d == "" {
			d = "var/kobo"
		}
		if filepath.IsAbs(d) {
			return filepath.Clean(d)
		}
		return filepath.Clean(filepath.Join(filepath.Dir(absTarget), d))
	}

	stateEnvelope := func(includeCSRF bool) map[string]any {
		fs, exists, _ := config.LoadFormState(absTarget, fresh)
		env := map[string]any{
			"target_path": absTarget,
			"target_name": filepath.Base(absTarget),
			"exists":      exists,
			"fresh":       fresh,
			"state":       fs,
			"schema":      config.SchemaPayload(),
		}
		if includeCSRF {
			env["csrf"] = csrf
		} else {
			env["ok"] = true
		}
		return env
	}

	writeResp := func(w http.ResponseWriter, status int, body []byte, contentType string) {
		w.Header().Set("Content-Type", contentType)
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("Content-Security-Policy",
			"default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "+
				"font-src 'self'; connect-src 'self'; frame-ancestors 'none'")
		w.WriteHeader(status)
		_, _ = w.Write(body)
	}

	writeJSON := func(w http.ResponseWriter, status int, payload any) {
		raw, _ := json.Marshal(payload)
		writeResp(w, status, raw, "application/json; charset=utf-8")
	}

	checkPostSecurity := func(w http.ResponseWriter, r *http.Request) bool {
		provided := strings.TrimSpace(r.Header.Get("X-Agu-Csrf"))
		if subtle.ConstantTimeCompare([]byte(provided), []byte(csrf)) != 1 {
			writeJSON(w, 403, map[string]any{"ok": false, "error": "missing or invalid CSRF token"})
			return false
		}
		origin := strings.TrimSpace(r.Header.Get("Origin"))
		if origin != "" {
			allowed := map[string]bool{
				fmt.Sprintf("http://127.0.0.1:%d", actualPort): true,
				fmt.Sprintf("http://localhost:%d", actualPort): true,
				fmt.Sprintf("http://[::1]:%d", actualPort):     true,
			}
			if !allowed[origin] {
				writeJSON(w, 403, map[string]any{"ok": false, "error": "cross-origin POST denied"})
				return false
			}
		}
		return true
	}

	readBody := func(w http.ResponseWriter, r *http.Request) ([]byte, bool) {
		raw, err := io.ReadAll(io.LimitReader(r.Body, maxSetupBodyBytes+1))
		if err != nil {
			writeJSON(w, 400, map[string]any{"ok": false, "error": "failed reading request"})
			return nil, false
		}
		if len(raw) > maxSetupBodyBytes {
			writeJSON(w, 413, map[string]any{"ok": false, "error": "request body too large"})
			return nil, false
		}
		if len(raw) == 0 {
			return []byte("{}"), true
		}
		return raw, true
	}

	mux := http.NewServeMux()
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		p := r.URL.Path
		if r.Method == http.MethodGet {
			switch {
			case p == "/" || p == "/index.html":
				doc, err := renderSetupHTML(stateEnvelope(true))
				if err != nil {
					writeJSON(w, 500, map[string]any{"ok": false, "error": err.Error()})
					return
				}
				writeResp(w, 200, doc, "text/html; charset=utf-8")
			case strings.HasPrefix(p, "/assets/"):
				name := strings.TrimPrefix(p, "/assets/")
				if strings.Contains(name, "..") || strings.Contains(name, "/") {
					writeJSON(w, 404, map[string]any{"ok": false, "error": "not found"})
					return
				}
				data, err := assets.SetupFS.ReadFile("setup/" + name)
				if err != nil {
					writeJSON(w, 404, map[string]any{"ok": false, "error": "not found"})
					return
				}
				ct := "application/octet-stream"
				switch {
				case strings.HasSuffix(name, ".css"):
					ct = "text/css; charset=utf-8"
				case strings.HasSuffix(name, ".js"):
					ct = "application/javascript; charset=utf-8"
				case strings.HasSuffix(name, ".woff2"):
					ct = "font/woff2"
				}
				writeResp(w, 200, data, ct)
			case p == "/api/state":
				writeJSON(w, 200, stateEnvelope(false))
			case p == "/api/host/status":
				sysTS := host.DetectSystemTailscale(r.Context())
				var fStat host.FunnelStatus
				srv.funnelMu.Lock()
				if srv.funnel != nil {
					fStat = srv.funnel.Status()
				} else {
					fStat = host.FunnelStatus{State: "idle", Hostname: "agu"}
				}
				srv.funnelMu.Unlock()
				writeJSON(w, 200, map[string]any{
					"ok":               true,
					"os":               runtime.GOOS,
					"arch":             runtime.GOARCH,
					"system_tailscale": sysTS,
					"embedded_funnel":  fStat,
					"kobo_devices":     host.DetectKoboVolumes(),
				})
			default:
				writeJSON(w, 404, map[string]any{"ok": false, "error": "not found"})
			}
			return
		}

		if r.Method != http.MethodPost {
			writeJSON(w, 405, map[string]any{"ok": false, "error": "method not allowed"})
			return
		}
		if !checkPostSecurity(w, r) {
			return
		}
		raw, ok := readBody(w, r)
		if !ok {
			return
		}

		switch p {
		case "/api/validate":
			var fs config.FormState
			if err := json.Unmarshal(raw, &fs); err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": "invalid JSON payload"})
				return
			}
			rendered, _ := config.RenderAguTOML(fs)
			tomlText, cfg, err := config.ValidateFormState(fs, filepath.Dir(absTarget))
			if err != nil {
				writeJSON(w, 200, map[string]any{"ok": false, "error": err.Error(), "toml": rendered})
				return
			}
			writeJSON(w, 200, map[string]any{
				"ok":   true,
				"toml": tomlText,
				"summary": map[string]any{
					"title":            cfg.Edition.Title,
					"languages":        cfg.Edition.Languages,
					"feed_count":       len(cfg.Feeds),
					"kagi_enabled":     cfg.Kagi.Enabled,
					"research_enabled": cfg.Research.Enabled,
					"kobo_enabled":     cfg.KoboStateDir != "",
				},
			})

		case "/api/save":
			var fs config.FormState
			if err := json.Unmarshal(raw, &fs); err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": "invalid JSON payload"})
				return
			}
			res, err := config.SaveAguTOML(absTarget, fs)
			if err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			writeJSON(w, 200, res)

		case "/api/parse-opml":
			var req struct {
				OPML            string `json:"opml"`
				DefaultLanguage string `json:"default_language"`
			}
			if err := json.Unmarshal(raw, &req); err != nil || strings.TrimSpace(req.OPML) == "" {
				writeJSON(w, 400, map[string]any{"ok": false, "error": "OPML content is empty"})
				return
			}
			feedsList, err := config.ParseOPMLBytes([]byte(req.OPML), req.DefaultLanguage, "", false)
			if err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			writeJSON(w, 200, map[string]any{"ok": true, "feeds": feedsList})

		case "/api/host/funnel-start":
			var req struct {
				StateDir string `json:"state_dir"`
				Hostname string `json:"hostname"`
			}
			_ = json.Unmarshal(raw, &req)
			koboDir := resolveKoboDir(req.StateDir)
			store, err := kobo.OpenStore(koboDir)
			if err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			handler, err := kobo.NewHandler(store, kobo.ServerOptions{
				ProxyStore: true,
				KePub:      true,
				CoverStyle: "aperture",
			})
			if err != nil {
				store.Close()
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			srv.funnelMu.Lock()
			if srv.funnel == nil || srv.funnelDir != koboDir {
				if srv.funnel != nil {
					_ = srv.funnel.Stop()
				}
				srv.funnel = host.NewEmbeddedFunnel(req.Hostname, filepath.Join(koboDir, "tsnet"))
				srv.funnelDir = koboDir
			}
			f := srv.funnel
			srv.funnelMu.Unlock()
			if err := f.StartAsync(rootCtx, handler, nil); err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			writeJSON(w, 200, map[string]any{"ok": true, "embedded_funnel": f.Status()})

		case "/api/host/funnel-stop":
			srv.funnelMu.Lock()
			f := srv.funnel
			srv.funnel = nil
			srv.funnelMu.Unlock()
			if f != nil {
				_ = f.Stop()
			}
			writeJSON(w, 200, map[string]any{"ok": true})

		case "/api/host/system-funnel":
			var req struct {
				Port int `json:"port"`
			}
			_ = json.Unmarshal(raw, &req)
			if req.Port == 0 {
				req.Port = 8787
			}
			pubURL, err := host.EnableSystemTailscaleFunnel(r.Context(), req.Port)
			if err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			writeJSON(w, 200, map[string]any{"ok": true, "public_url": pubURL})

		case "/api/host/ping":
			var req struct {
				PublicURL string `json:"public_url"`
			}
			if err := json.Unmarshal(raw, &req); err != nil || strings.TrimSpace(req.PublicURL) == "" {
				writeJSON(w, 400, map[string]any{"ok": false, "error": "public_url is required"})
				return
			}
			res := host.VerifyPublicPing(r.Context(), req.PublicURL)
			writeJSON(w, 200, res)

		case "/api/host/kobo-snippet", "/api/host/reader-links":
			var req struct {
				StateDir  string `json:"state_dir"`
				PublicURL string `json:"public_url"`
			}
			if err := json.Unmarshal(raw, &req); err != nil || strings.TrimSpace(req.PublicURL) == "" {
				writeJSON(w, 400, map[string]any{"ok": false, "error": "public_url is required"})
				return
			}
			origin, err := kobo.NormalizePublicURL(req.PublicURL)
			if err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			store, err := kobo.OpenStore(resolveKoboDir(req.StateDir))
			if err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			defer store.Close()
			tok, err := store.EnsureToken()
			if err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			apiEndpoint, snippet, err := kobo.KoboSnippetText(store, origin)
			if err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			shelfBase := origin + "/shelf/" + tok
			writeJSON(w, 200, map[string]any{
				"ok":              true,
				"snippet":         snippet,
				"api_endpoint":    apiEndpoint,
				"opds_url":        shelfBase + "/opds.xml",
				"shelf_url":       shelfBase + "/",
				"latest_epub_url": shelfBase + "/latest.epub",
			})

		case "/api/deliver/verify-opds":
			var req struct {
				StateDir  string `json:"state_dir"`
				PublicURL string `json:"public_url"`
			}
			if err := json.Unmarshal(raw, &req); err != nil || strings.TrimSpace(req.PublicURL) == "" {
				writeJSON(w, 400, map[string]any{"ok": false, "error": "public_url is required"})
				return
			}
			origin, err := kobo.NormalizePublicURL(req.PublicURL)
			if err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			store, err := kobo.OpenStore(resolveKoboDir(req.StateDir))
			if err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			defer store.Close()
			tok, err := store.EnsureToken()
			if err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			res := deliver.VerifyOPDS(r.Context(), origin+"/shelf/"+tok+"/opds.xml")
			writeJSON(w, 200, res)

		case "/api/deliver/test-email":
			var req struct {
				SMTPHost    string `json:"smtp_host"`
				SMTPPort    int    `json:"smtp_port"`
				Username    string `json:"username"`
				PasswordEnv string `json:"password_env"`
				Password    string `json:"password"` // optional one-time test password, never stored
				From        string `json:"from"`
				To          string `json:"to"`
			}
			if err := json.Unmarshal(raw, &req); err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": "invalid JSON payload"})
				return
			}
			tmpDir, err := os.MkdirTemp("", "agu-email-test-*")
			if err != nil {
				writeJSON(w, 500, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			defer os.RemoveAll(tmpDir)
			now := time.Now().UTC()
			today := now.Format("2006-01-02")
			samplePath := filepath.Join(tmpDir, "agu-test.epub")
			sampleEd := model.Edition{
				ID:                 "urn:uuid:00000000-0000-4000-8000-000000000001",
				GeneratedAt:        now,
				PublicationDate:    today,
				ReadingTimeSeconds: 60,
				Items: []model.Item{{
					Key:                     "agu-test-1",
					SourceID:                "agu",
					SourceName:              "agu",
					Title:                   "Email delivery test",
					FirstSeenAt:             now,
					BodyXHTML:               "<p>Your e-reader email delivery is configured and working. Future morning editions will arrive automatically.</p>",
					EstimatedReadingMinutes: 1,
					Section:                 "Verification",
					Language:                "en",
				}},
			}
			if _, err := epub.BuildEPUB(sampleEd, config.EditionSettings{
				Title: "agu", Language: "en", CoverStyle: "", FontScale: 1.0,
			}, samplePath); err != nil {
				writeJSON(w, 500, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			rec, err := deliver.SendEmail(config.EmailDeliveryConfig{
				Enabled:     true,
				SMTPHost:    req.SMTPHost,
				SMTPPort:    req.SMTPPort,
				Username:    req.Username,
				PasswordEnv: req.PasswordEnv,
				From:        req.From,
				To:          req.To,
			}, samplePath, today, "agu (Test)", req.Password)
			if err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			writeJSON(w, 200, map[string]any{"ok": true, "receipt": rec})

		case "/api/host/pair-kobo":
			var req struct {
				ConfigPath string `json:"config_path"`
				StateDir   string `json:"state_dir"`
				PublicURL  string `json:"public_url"`
				Confirm    bool   `json:"confirm"`
			}
			if err := json.Unmarshal(raw, &req); err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": "invalid JSON payload"})
				return
			}
			if !req.Confirm {
				writeJSON(w, 400, map[string]any{"ok": false, "error": "explicit confirmation required before editing Kobo eReader.conf"})
				return
			}
			origin, err := kobo.NormalizePublicURL(req.PublicURL)
			if err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			store, err := kobo.OpenStore(resolveKoboDir(req.StateDir))
			if err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			defer store.Close()
			apiEndpoint, _, err := kobo.KoboSnippetText(store, origin)
			if err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			backupPath, err := host.PairKoboConf(req.ConfigPath, apiEndpoint, origin, req.Confirm)
			if err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			writeJSON(w, 200, map[string]any{"ok": true, "backup_path": backupPath, "config_path": req.ConfigPath})

		case "/api/host/install-service":
			var req struct {
				StateDir    string `json:"state_dir"`
				Mode        string `json:"mode"`
				PublicURL   string `json:"public_url"`
				Domain      string `json:"domain"`
				Hostname    string `json:"hostname"`
				MorningTime string `json:"morning_time"`
				Port        int    `json:"port"`
			}
			_ = json.Unmarshal(raw, &req)
			res, err := host.InstallBackgroundService(host.ServiceInstallOptions{
				ConfigPath:  absTarget,
				KoboStore:   resolveKoboDir(req.StateDir),
				Mode:        req.Mode,
				PublicURL:   req.PublicURL,
				Domain:      req.Domain,
				Hostname:    req.Hostname,
				MorningTime: req.MorningTime,
				Port:        req.Port,
			})
			if err != nil {
				writeJSON(w, 400, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			writeJSON(w, 200, map[string]any{"ok": true, "result": res})

		case "/api/shutdown":
			writeJSON(w, 200, map[string]any{"ok": true})
			go func() {
				time.Sleep(100 * time.Millisecond)
				_ = srv.Close()
			}()

		default:
			writeJSON(w, 404, map[string]any{"ok": false, "error": "not found"})
		}
	})

	srv.HTTPServer = &http.Server{
		Handler:           mux,
		ReadHeaderTimeout: 15 * time.Second,
		ReadTimeout:       30 * time.Second,
		WriteTimeout:      30 * time.Second,
	}
	return srv, nil
}

// Serve serves requests until Close is called.
func (s *Server) Serve() error {
	err := s.HTTPServer.Serve(s.Listener)
	if errors.Is(err, http.ErrServerClosed) {
		return nil
	}
	return err
}

// Close shuts down the setup HTTP server and any active embedded Funnel.
func (s *Server) Close() error {
	s.funnelMu.Lock()
	f := s.funnel
	s.funnel = nil
	s.funnelMu.Unlock()
	if f != nil {
		_ = f.Stop()
	}
	if s.cancelAll != nil {
		s.cancelAll()
	}
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	return s.HTTPServer.Shutdown(ctx)
}

// OpenBrowser opens url in the user's default OS web browser.
func OpenBrowser(u string) {
	var cmd *exec.Cmd
	switch runtime.GOOS {
	case "windows":
		cmd = exec.Command("rundll32", "url.dll,FileProtocolHandler", u)
	case "darwin":
		cmd = exec.Command("open", u)
	default:
		cmd = exec.Command("xdg-open", u)
	}
	_ = cmd.Start()
}
