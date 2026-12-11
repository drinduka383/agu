// Package host provides zero-setup self-hosting (embedded tsnet Funnel, system
// Tailscale auto-detection, embedded certmagic HTTPS), safe backup-first Kobo
// USB pairing, cross-platform OS background service installation, and offline
// diagnostics (`agu doctor` / `agu setup-pi`).
package host

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"strings"
	"sync"
	"time"

	"github.com/caddyserver/certmagic"
	"tailscale.com/tsnet"

	"github.com/drinduka383/agu/internal/kobo"
)

var (
	authURLRE  = regexp.MustCompile(`https://login\.tailscale\.com/\S+`)
	tsDomainRE = regexp.MustCompile(`(?i)[a-z0-9-]+\.[a-z0-9-]+\.ts\.net`)
)

// SystemTailscaleInfo describes whether system tailscale CLI/daemon is already present.
type SystemTailscaleInfo struct {
	Installed    bool   `json:"installed"`
	LoggedIn     bool   `json:"logged_in"`
	DNSName      string `json:"dns_name,omitempty"`
	FunnelActive bool   `json:"funnel_active"`
	PublicURL    string `json:"public_url,omitempty"`
	Detail       string `json:"detail,omitempty"`
}

// DetectSystemTailscale checks for an existing host Tailscale installation without modifying it.
func DetectSystemTailscale(ctx context.Context) SystemTailscaleInfo {
	bin, err := exec.LookPath("tailscale")
	if err != nil {
		return SystemTailscaleInfo{Installed: false, Detail: "tailscale CLI not found on PATH (embedded Tailscale mode available)"}
	}
	tctx, cancel := context.WithTimeout(ctx, 4*time.Second)
	defer cancel()
	out, err := exec.CommandContext(tctx, bin, "status", "--json").Output()
	if err != nil {
		return SystemTailscaleInfo{Installed: true, LoggedIn: false, Detail: "tailscale installed but daemon not running or not logged in"}
	}
	var st struct {
		BackendState string `json:"BackendState"`
		Self         *struct {
			DNSName string `json:"DNSName"`
		} `json:"Self"`
	}
	if json.Unmarshal(out, &st) != nil {
		return SystemTailscaleInfo{Installed: true, Detail: "could not parse tailscale status"}
	}
	loggedIn := st.BackendState == "Running"
	dns := ""
	if st.Self != nil {
		dns = strings.TrimRight(st.Self.DNSName, ".")
	}
	info := SystemTailscaleInfo{
		Installed: true,
		LoggedIn:  loggedIn,
		DNSName:   dns,
	}
	if loggedIn && dns != "" {
		info.PublicURL = "https://" + dns
		fctx, fcancel := context.WithTimeout(ctx, 3*time.Second)
		defer fcancel()
		if fOut, err := exec.CommandContext(fctx, bin, "funnel", "status").Output(); err == nil {
			s := string(fOut)
			if strings.Contains(s, "Funnel on") || strings.Contains(s, "https://"+dns) {
				info.FunnelActive = true
			}
		}
		info.Detail = fmt.Sprintf("connected as %s", dns)
	} else {
		info.Detail = "tailscale state: " + st.BackendState
	}
	return info
}

// EnableSystemTailscaleFunnel runs `tailscale funnel --bg <port>` on hosts with system Tailscale.
func EnableSystemTailscaleFunnel(ctx context.Context, port int) (string, error) {
	bin, err := exec.LookPath("tailscale")
	if err != nil {
		return "", errors.New("system tailscale CLI not found")
	}
	tctx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	out, err := exec.CommandContext(tctx, bin, "funnel", "--bg", fmt.Sprintf("%d", port)).CombinedOutput()
	if err != nil {
		return "", fmt.Errorf("tailscale funnel failed: %s", strings.TrimSpace(string(out)))
	}
	info := DetectSystemTailscale(ctx)
	if info.PublicURL != "" {
		return info.PublicURL, nil
	}
	if m := tsDomainRE.FindString(string(out)); m != "" {
		return "https://" + m, nil
	}
	return "", nil
}

// EmbeddedFunnel manages an in-process tailscale.com/tsnet Funnel server with zero
// external Tailscale installation and no admin/root privileges required.
type EmbeddedFunnel struct {
	mu          sync.Mutex
	server      *tsnet.Server
	httpServer  *http.Server
	listener    net.Listener
	hostname    string
	stateDir    string
	state       string // "idle", "starting", "needs_login", "running", "error"
	authURL     string
	publicURL   string
	lastError   string
	cancelFunc  context.CancelFunc
}

type FunnelStatus struct {
	State     string `json:"state"`
	Hostname  string `json:"hostname"`
	AuthURL   string `json:"auth_url,omitempty"`
	PublicURL string `json:"public_url,omitempty"`
	Error     string `json:"error,omitempty"`
}

// NewEmbeddedFunnel prepares an embedded tsnet Funnel manager rooted under stateDir.
func NewEmbeddedFunnel(hostname, stateDir string) *EmbeddedFunnel {
	if strings.TrimSpace(hostname) == "" {
		hostname = "agu"
	}
	return &EmbeddedFunnel{
		hostname: hostname,
		stateDir: stateDir,
		state:    "idle",
	}
}

func (f *EmbeddedFunnel) Status() FunnelStatus {
	f.mu.Lock()
	defer f.mu.Unlock()
	return FunnelStatus{
		State:     f.state,
		Hostname:  f.hostname,
		AuthURL:   f.authURL,
		PublicURL: f.publicURL,
		Error:     f.lastError,
	}
}

// StartAsync launches embedded tsnet Funnel in the background, updating Status() as
// AuthURL appears and once the public https://<hostname>.<tailnet>.ts.net URL is live.
func (f *EmbeddedFunnel) StartAsync(parentCtx context.Context, handler http.Handler, onStatus func(FunnelStatus)) error {
	f.mu.Lock()
	if f.state == "starting" || f.state == "needs_login" || f.state == "running" {
		f.mu.Unlock()
		return nil
	}
	ctx, cancel := context.WithCancel(parentCtx)
	f.cancelFunc = cancel
	f.state = "starting"
	f.authURL = ""
	f.publicURL = ""
	f.lastError = ""
	f.mu.Unlock()

	if err := os.MkdirAll(f.stateDir, 0o700); err != nil {
		f.setError(err, onStatus)
		return err
	}

	s := &tsnet.Server{
		Hostname: f.hostname,
		Dir:      f.stateDir,
		Logf:     func(string, ...any) {}, // keep stderr calm; never leak bearer paths
		UserLogf: func(format string, args ...any) {
			msg := fmt.Sprintf(format, args...)
			if m := authURLRE.FindString(msg); m != "" {
				f.mu.Lock()
				f.authURL = m
				if f.state != "running" {
					f.state = "needs_login"
				}
				st := FunnelStatus{State: f.state, Hostname: f.hostname, AuthURL: f.authURL, PublicURL: f.publicURL}
				f.mu.Unlock()
				if onStatus != nil {
					onStatus(st)
				}
			}
		},
	}

	f.mu.Lock()
	f.server = s
	f.mu.Unlock()

	go func() {
		status, err := s.Up(ctx)
		if err != nil {
			f.setError(err, onStatus)
			_ = s.Close()
			return
		}
		domain := ""
		if domains := s.CertDomains(); len(domains) > 0 {
			domain = strings.TrimRight(domains[0], ".")
		} else if status != nil && status.Self != nil {
			domain = strings.TrimRight(status.Self.DNSName, ".")
		}
		ln, err := s.ListenFunnel("tcp", ":443")
		if err != nil {
			f.setError(fmt.Errorf("could not open Tailscale Funnel (ensure Funnel is enabled once in Tailscale Admin -> DNS/Access): %w", err), onStatus)
			_ = s.Close()
			return
		}
		pubURL := ""
		if domain != "" {
			pubURL = "https://" + domain
		}
		srv := &http.Server{
			Handler:           handler,
			ReadHeaderTimeout: 15 * time.Second,
			ReadTimeout:       30 * time.Second,
			WriteTimeout:      60 * time.Second,
		}
		f.mu.Lock()
		f.listener = ln
		f.httpServer = srv
		f.publicURL = pubURL
		f.authURL = ""
		f.state = "running"
		st := FunnelStatus{State: f.state, Hostname: f.hostname, PublicURL: f.publicURL}
		f.mu.Unlock()
		if onStatus != nil {
			onStatus(st)
		}

		if err := srv.Serve(ln); err != nil && !errors.Is(err, http.ErrServerClosed) && ctx.Err() == nil {
			f.setError(err, onStatus)
		}
	}()
	return nil
}

// RunBlocking starts embedded tsnet Funnel and blocks until ctx is cancelled or the server stops.
func (f *EmbeddedFunnel) RunBlocking(ctx context.Context, handler http.Handler, onStatus func(FunnelStatus)) error {
	done := make(chan FunnelStatus, 1)
	err := f.StartAsync(ctx, handler, func(st FunnelStatus) {
		if onStatus != nil {
			onStatus(st)
		}
		if st.State == "error" {
			select {
			case done <- st:
			default:
			}
		}
	})
	if err != nil {
		return err
	}
	select {
	case <-ctx.Done():
		_ = f.Stop()
		return nil
	case st := <-done:
		_ = f.Stop()
		return errors.New(st.Error)
	}
}

func (f *EmbeddedFunnel) Stop() error {
	f.mu.Lock()
	cancel := f.cancelFunc
	srv := f.httpServer
	ln := f.listener
	ts := f.server
	f.state = "idle"
	f.httpServer = nil
	f.listener = nil
	f.server = nil
	f.mu.Unlock()

	if cancel != nil {
		cancel()
	}
	if srv != nil {
		sctx, scancel := context.WithTimeout(context.Background(), 3*time.Second)
		_ = srv.Shutdown(sctx)
		scancel()
	}
	if ln != nil {
		_ = ln.Close()
	}
	if ts != nil {
		return ts.Close()
	}
	return nil
}

func (f *EmbeddedFunnel) setError(err error, onStatus func(FunnelStatus)) {
	f.mu.Lock()
	f.state = "error"
	f.lastError = kobo.RedactSecrets(err.Error())
	st := FunnelStatus{State: f.state, Hostname: f.hostname, Error: f.lastError}
	f.mu.Unlock()
	if onStatus != nil {
		onStatus(st)
	}
}

// ServeCertMagic serves the Kobo/OPDS handler directly over automatic Let's Encrypt HTTPS
// for users who bring their own custom domain (zero external Caddy required).
func ServeCertMagic(domain string, storeDir string, handler http.Handler) error {
	clean := strings.TrimSpace(strings.ToLower(domain))
	if clean == "" || strings.Contains(clean, "/") || strings.Contains(clean, ":") {
		return errors.New("domain must be a bare hostname such as agu.example.com")
	}
	certDir := filepath.Join(storeDir, "certs")
	if err := os.MkdirAll(certDir, 0o700); err != nil {
		return err
	}
	certmagic.Default.Storage = &certmagic.FileStorage{Path: certDir}
	return certmagic.HTTPS([]string{clean}, handler)
}

// PingResult reports the live HTTPS reachability check on <publicURL>/ping.
type PingResult struct {
	OK         bool   `json:"ok"`
	URL        string `json:"url"`
	StatusCode int    `json:"status_code,omitempty"`
	LatencyMS  int64  `json:"latency_ms,omitempty"`
	Detail     string `json:"detail"`
}

// VerifyPublicPing checks GET <publicURL>/ping and confirms HTTP 200 "pong".
func VerifyPublicPing(ctx context.Context, publicURL string) PingResult {
	norm, err := kobo.NormalizePublicURL(publicURL)
	if err != nil {
		return PingResult{OK: false, URL: publicURL, Detail: err.Error()}
	}
	target := norm + "/ping"
	start := time.Now()
	client := &http.Client{Timeout: 10 * time.Second}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, target, nil)
	if err != nil {
		return PingResult{OK: false, URL: target, Detail: err.Error()}
	}
	resp, err := client.Do(req)
	if err != nil {
		return PingResult{OK: false, URL: target, Detail: kobo.RedactSecrets(err.Error())}
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(io.LimitReader(resp.Body, 64))
	ms := time.Since(start).Milliseconds()
	if resp.StatusCode == 200 && strings.TrimSpace(string(body)) == "pong" {
		return PingResult{OK: true, URL: target, StatusCode: 200, LatencyMS: ms, Detail: fmt.Sprintf("HTTPS reachable (%d ms)", ms)}
	}
	return PingResult{
		OK:         false,
		URL:        target,
		StatusCode: resp.StatusCode,
		LatencyMS:  ms,
		Detail:     fmt.Sprintf("expected 200 pong, got HTTP %d (%q)", resp.StatusCode, strings.TrimSpace(string(body))),
	}
}

// KoboDevice represents a USB-mounted Kobo e-reader detected on the host machine.
type KoboDevice struct {
	MountRoot      string `json:"mount_root"`
	ConfigPath     string `json:"config_path"`
	AlreadyPaired  bool   `json:"already_paired"`
	CurrentHost    string `json:"current_host,omitempty"`
}

// DetectKoboVolumes scans standard OS removable mount roots for `.kobo/Kobo/Kobo eReader.conf`.
func DetectKoboVolumes() []KoboDevice {
	var roots []string
	switch runtime.GOOS {
	case "windows":
		for drive := 'D'; drive <= 'Z'; drive++ {
			roots = append(roots, fmt.Sprintf("%c:\\", drive))
		}
	case "darwin":
		if entries, err := os.ReadDir("/Volumes"); err == nil {
			for _, e := range entries {
				roots = append(roots, filepath.Join("/Volumes", e.Name()))
			}
		}
	default:
		for _, base := range []string{"/media", "/run/media", "/mnt"} {
			if entries, err := os.ReadDir(base); err == nil {
				for _, e := range entries {
					p := filepath.Join(base, e.Name())
					roots = append(roots, p)
					if sub, err := os.ReadDir(p); err == nil {
						for _, se := range sub {
							roots = append(roots, filepath.Join(p, se.Name()))
						}
					}
				}
			}
		}
	}

	var found []KoboDevice
	seen := map[string]bool{}
	for _, root := range roots {
		conf := filepath.Join(root, ".kobo", "Kobo", "Kobo eReader.conf")
		abs, err := filepath.Abs(conf)
		if err != nil || seen[abs] {
			continue
		}
		st, err := os.Stat(abs)
		if err != nil || st.IsDir() {
			continue
		}
		seen[abs] = true
		dev := KoboDevice{MountRoot: root, ConfigPath: abs}
		if raw, err := os.ReadFile(abs); err == nil {
			for _, line := range strings.Split(string(raw), "\n") {
				t := strings.TrimSpace(line)
				if strings.HasPrefix(t, "api_endpoint=") {
					val := strings.TrimSpace(strings.TrimPrefix(t, "api_endpoint="))
					if strings.Contains(val, "/kobo/") {
						dev.AlreadyPaired = true
					}
					if u, err := url.Parse(val); err == nil {
						dev.CurrentHost = u.Host
					}
				}
			}
		}
		found = append(found, dev)
	}
	return found
}

// PairKoboConf safely updates ONLY api_endpoint and image_host inside [OneStoreServices]
// in a Kobo eReader.conf file, requiring explicit confirm=true and always saving a
// timestamped backup file first. Never touches any other section or key.
func PairKoboConf(confPath, apiEndpoint, imageHost string, confirm bool) (backupPath string, err error) {
	if !confirm {
		return "", errors.New("explicit user confirmation is required before modifying Kobo eReader.conf")
	}
	if strings.TrimSpace(confPath) == "" || strings.TrimSpace(apiEndpoint) == "" || strings.TrimSpace(imageHost) == "" {
		return "", errors.New("confPath, apiEndpoint, and imageHost are required")
	}
	if !strings.HasSuffix(strings.ToLower(filepath.Base(confPath)), "kobo ereader.conf") {
		return "", errors.New("target file must be Kobo eReader.conf")
	}
	raw, err := os.ReadFile(confPath)
	if err != nil {
		return "", err
	}

	// Mandatory timestamped backup BEFORE any modification.
	stamp := time.Now().UTC().Format("20060102-150405")
	backupPath = fmt.Sprintf("%s.agu-backup-%s.bak", confPath, stamp)
	if err := os.WriteFile(backupPath, raw, 0o600); err != nil {
		return "", fmt.Errorf("failed creating mandatory backup: %w", err)
	}

	updated := mergeOneStoreServices(string(raw), apiEndpoint, imageHost)
	tmpPath := confPath + ".agu.tmp"
	if err := os.WriteFile(tmpPath, []byte(updated), 0o600); err != nil {
		return backupPath, err
	}
	if err := os.Rename(tmpPath, confPath); err != nil {
		_ = os.Remove(tmpPath)
		return backupPath, err
	}
	return backupPath, nil
}

func mergeOneStoreServices(content, apiEndpoint, imageHost string) string {
	lineEnding := "\n"
	if strings.Contains(content, "\r\n") {
		lineEnding = "\r\n"
	}
	lines := strings.Split(strings.ReplaceAll(content, "\r\n", "\n"), "\n")
	var out []string
	inSection := false
	seenSection := false
	wroteAPI := false
	wroteImg := false

	flushMissing := func() {
		if !wroteAPI {
			out = append(out, "api_endpoint="+apiEndpoint)
			wroteAPI = true
		}
		if !wroteImg {
			out = append(out, "image_host="+imageHost)
			wroteImg = true
		}
	}

	for _, line := range lines {
		trim := strings.TrimSpace(line)
		if strings.HasPrefix(trim, "[") && strings.HasSuffix(trim, "]") {
			if inSection {
				flushMissing()
				inSection = false
			}
			if strings.EqualFold(trim, "[OneStoreServices]") {
				inSection = true
				seenSection = true
			}
			out = append(out, line)
			continue
		}
		if inSection {
			low := strings.ToLower(trim)
			if strings.HasPrefix(low, "api_endpoint=") || strings.HasPrefix(low, "api_endpoint ") {
				out = append(out, "api_endpoint="+apiEndpoint)
				wroteAPI = true
				continue
			}
			if strings.HasPrefix(low, "image_host=") || strings.HasPrefix(low, "image_host ") {
				out = append(out, "image_host="+imageHost)
				wroteImg = true
				continue
			}
		}
		out = append(out, line)
	}
	if inSection {
		flushMissing()
	}
	if !seenSection {
		if len(out) > 0 && strings.TrimSpace(out[len(out)-1]) != "" {
			out = append(out, "")
		}
		out = append(out, "[OneStoreServices]", "api_endpoint="+apiEndpoint, "image_host="+imageHost)
	}
	return strings.Join(out, lineEnding)
}
