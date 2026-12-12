package host

import (
	"fmt"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"strings"
	"time"

	"github.com/drinduka383/agu/internal/config"
	"github.com/drinduka383/agu/internal/kobo"
	"github.com/drinduka383/agu/internal/state"
)

var morningTimeRE = regexp.MustCompile(`^([01]\d|2[0-3]):([0-5]\d)$`)

type DoctorCheck struct {
	Name   string `json:"name"`
	Status string `json:"status"` // "ok", "warn", "fail"
	Detail string `json:"detail"`
}

type DoctorReport struct {
	OK     bool          `json:"ok"`
	Checks []DoctorCheck `json:"checks"`
}

// RunDoctor performs offline health checks on the runtime, config, SQLite state, and Kobo store.
func RunDoctor(configPath string) DoctorReport {
	var checks []DoctorCheck
	checks = append(checks, DoctorCheck{
		Name:   "runtime",
		Status: "ok",
		Detail: fmt.Sprintf("agu Go binary (%s %s/%s, pure-Go SQLite + embedded Inter fonts + tsnet)", runtime.Version(), runtime.GOOS, runtime.GOARCH),
	})

	var cfg *config.AguConfig
	if configPath != "" {
		st, err := os.Stat(configPath)
		if err != nil || st.IsDir() {
			checks = append(checks, DoctorCheck{
				Name:   "config",
				Status: "fail",
				Detail: fmt.Sprintf("config file not found: %s (run `agu init --output %s` or `agu setup`)", configPath, configPath),
			})
		} else {
			loaded, err := config.LoadAguConfig(configPath)
			if err != nil {
				checks = append(checks, DoctorCheck{Name: "config", Status: "fail", Detail: err.Error()})
			} else {
				cfg = &loaded
				if _, err := time.LoadLocation(loaded.Edition.Timezone); err != nil {
					checks = append(checks, DoctorCheck{Name: "config", Status: "warn", Detail: "timezone data unavailable locally for " + loaded.Edition.Timezone})
				} else {
					var provs []string
					if len(loaded.Feeds) > 0 {
						provs = append(provs, "feeds")
					}
					if loaded.Kagi.Enabled {
						provs = append(provs, "kagi")
					}
					if loaded.Research.Enabled {
						provs = append(provs, "research")
					}
					checks = append(checks, DoctorCheck{
						Name:   "config",
						Status: "ok",
						Detail: fmt.Sprintf("%d direct feed(s), providers=%s, languages=%s, tz=%s",
							len(loaded.Feeds), strings.Join(provs, ","), strings.Join(loaded.Edition.Languages, ","), loaded.Edition.Timezone),
					})
				}
			}
		}
	}

	if cfg != nil {
		dbPath := cfg.Edition.StateDB
		if _, err := os.Stat(dbPath); os.IsNotExist(err) {
			checks = append(checks, DoctorCheck{
				Name:   "state_db",
				Status: "ok",
				Detail: fmt.Sprintf("not yet initialized (will be created at %s on first build)", dbPath),
			})
		} else {
			st, err := state.Open(dbPath)
			if err != nil {
				checks = append(checks, DoctorCheck{Name: "state_db", Status: "fail", Detail: err.Error()})
			} else {
				summary, err := st.StatusSummary(1)
				st.Close()
				if err != nil {
					checks = append(checks, DoctorCheck{Name: "state_db", Status: "fail", Detail: err.Error()})
				} else {
					var failing []string
					if fl, ok := summary["feeds"].([]map[string]any); ok {
						for _, f := range fl {
							if f["last_error"] != nil {
								failing = append(failing, fmt.Sprint(f["feed_id"]))
							}
						}
					}
					detail := fmt.Sprintf("%d edition(s), %d continuity record(s)", summary["edition_count"], summary["published_story_count"])
					status := "ok"
					if len(failing) > 0 {
						status = "warn"
						detail += "; last-run feed errors: " + strings.Join(failing, ", ")
					}
					checks = append(checks, DoctorCheck{Name: "state_db", Status: status, Detail: detail})
				}
			}
		}

		if cfg.KoboStateDir != "" {
			kDir := cfg.KoboStateDir
			if _, err := os.Stat(filepath.Join(kDir, "kobo-sync.sqlite3")); os.IsNotExist(err) {
				checks = append(checks, DoctorCheck{
					Name:   "kobo_store",
					Status: "warn",
					Detail: fmt.Sprintf("configured at %s but not initialized (run `agu kobo init --store %s`)", kDir, kDir),
				})
			} else {
				store, err := kobo.OpenStore(kDir)
				if err != nil {
					checks = append(checks, DoctorCheck{Name: "kobo_store", Status: "fail", Detail: err.Error()})
				} else {
					_, tokErr := store.ReadToken()
					eds, _ := store.ListEditions(false)
					store.Close()
					if tokErr != nil {
						checks = append(checks, DoctorCheck{
							Name:   "kobo_store",
							Status: "warn",
							Detail: fmt.Sprintf("%d active edition(s) at %s (run `agu kobo init` to generate token)", len(eds), kDir),
						})
					} else {
						checks = append(checks, DoctorCheck{
							Name:   "shelf_store",
							Status: "ok",
							Detail: fmt.Sprintf("%d active edition(s) at %s (OPDS 1.2 + web shelf + Kobo Sync)", len(eds), kDir),
						})
					}
				}
			}
		}

		if cfg.Email.Enabled {
			envName := cfg.Email.PasswordEnv
			if envName == "" {
				envName = "AGU_SMTP_PASSWORD"
			}
			if cfg.Email.SMTPHost == "" || cfg.Email.From == "" || cfg.Email.To == "" {
				checks = append(checks, DoctorCheck{
					Name:   "email_delivery",
					Status: "fail",
					Detail: "delivery.email enabled but smtp_host, from, or to is empty",
				})
			} else if cfg.Email.Username != "" && os.Getenv(envName) == "" {
				checks = append(checks, DoctorCheck{
					Name:   "email_delivery",
					Status: "warn",
					Detail: fmt.Sprintf("%s:%d -> %s (set %s in environment before running `agu build`)", cfg.Email.SMTPHost, cfg.Email.SMTPPort, cfg.Email.To, envName),
				})
			} else {
				checks = append(checks, DoctorCheck{
					Name:   "email_delivery",
					Status: "ok",
					Detail: fmt.Sprintf("%s:%d -> %s (credentials via %s)", cfg.Email.SMTPHost, cfg.Email.SMTPPort, cfg.Email.To, envName),
				})
			}
		}

		if cfg.Folder.Enabled {
			if st, err := os.Stat(cfg.Folder.Path); err == nil && st.IsDir() {
				checks = append(checks, DoctorCheck{
					Name:   "folder_delivery",
					Status: "ok",
					Detail: fmt.Sprintf("exporting to %s", cfg.Folder.Path),
				})
			} else {
				checks = append(checks, DoctorCheck{
					Name:   "folder_delivery",
					Status: "ok",
					Detail: fmt.Sprintf("will create export folder %s on first build", cfg.Folder.Path),
				})
			}
		}
	}

	jar := os.Getenv("EPUBCHECK_JAR")
	hasEC := false
	if jar != "" {
		if st, err := os.Stat(jar); err == nil && !st.IsDir() {
			if _, err := exec.LookPath("java"); err == nil {
				hasEC = true
			}
		}
	}
	if !hasEC {
		if _, err := exec.LookPath("epubcheck"); err == nil {
			hasEC = true
		}
	}
	if hasEC {
		checks = append(checks, DoctorCheck{Name: "epubcheck", Status: "ok", Detail: "external EPUBCheck available"})
	} else {
		checks = append(checks, DoctorCheck{Name: "epubcheck", Status: "warn", Detail: "optional EPUBCheck not configured (built-in structural EPUB validator is still active)"})
	}

	allOK := true
	for _, c := range checks {
		if c.Status == "fail" {
			allOK = false
			break
		}
	}
	return DoctorReport{OK: allOK, Checks: checks}
}

func systemdQuote(v string) (string, error) {
	if strings.ContainsAny(v, "\r\n\x00") {
		return "", fmt.Errorf("deployment paths and arguments must not contain newlines")
	}
	esc := strings.ReplaceAll(strings.ReplaceAll(v, `\`, `\\`), `"`, `\"`)
	if strings.ContainsAny(v, " \t$%\"") {
		return `"` + esc + `"`, nil
	}
	return esc, nil
}

// GeneratePiDeploy writes systemd user units, Caddy snippet, and INSTALL.md for Linux/Pi.
func GeneratePiDeploy(outputDir, configPath, koboStore, publicURL, aguBin, morningTime string, port int) (map[string]any, error) {
	origin, err := kobo.NormalizePublicURL(publicURL)
	if err != nil {
		return nil, err
	}
	u, _ := url.Parse(origin)
	if u.Scheme != "https" {
		return nil, fmt.Errorf("public_url must use https:// so stock Kobo firmware trusts it cleanly")
	}
	h := strings.ToLower(u.Hostname())
	if h == "localhost" || h == "127.0.0.1" || h == "::1" {
		return nil, fmt.Errorf("public_url cannot be localhost; use your Tailscale Funnel or Pi domain")
	}
	if morningTime == "" {
		morningTime = "06:30"
	}
	if !morningTimeRE.MatchString(morningTime) {
		return nil, fmt.Errorf("morning_time must use 24-hour HH:MM format, e.g. 06:30")
	}
	if port < 1024 || port > 65535 {
		return nil, fmt.Errorf("port must be an integer between 1024 and 65535")
	}
	if aguBin == "" {
		aguBin = "%h/.local/bin/agu"
	}
	qBin, err := systemdQuote(aguBin)
	if err != nil {
		return nil, err
	}
	qCfg, err := systemdQuote(configPath)
	if err != nil {
		return nil, err
	}
	qStore, err := systemdQuote(koboStore)
	if err != nil {
		return nil, err
	}
	qURL, err := systemdQuote(origin)
	if err != nil {
		return nil, err
	}

	koboService := fmt.Sprintf(`[Unit]
Description=agu self-hosted Kobo Sync & OPDS server
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=%s kobo serve --store %s --host 127.0.0.1 --port %d --public-url %s
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=default.target
`, qBin, qStore, port, qURL)

	morningService := fmt.Sprintf(`[Unit]
Description=Build and publish daily agu morning edition
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
Nice=15
Environment=GOMAXPROCS=1
ExecStart=%s build --if-missing --config %s --publish-kobo %s
NoNewPrivileges=true
PrivateTmp=true
`, qBin, qCfg, qStore)

	morningTimer := fmt.Sprintf(`[Unit]
Description=Daily agu morning edition timer

[Timer]
OnCalendar=*-*-* %s:00
RandomizedDelaySec=2min
Persistent=true

[Install]
WantedBy=timers.target
`, morningTime)

	caddySnippet := fmt.Sprintf(`# Optional: paste into /etc/caddy/Caddyfile if using your own domain
# (or run 'agu host --mode domain --domain %s' for zero-Caddy auto-HTTPS):
%s {
    handle /kobo/* {
        reverse_proxy 127.0.0.1:%d
    }
    handle /shelf/* {
        reverse_proxy 127.0.0.1:%d
    }
    handle /opds/* {
        reverse_proxy 127.0.0.1:%d
    }
    handle /ping {
        reverse_proxy 127.0.0.1:%d
    }
}
`, h, h, port, port, port, port)

	installMD := fmt.Sprintf(`# Raspberry Pi / Linux Setup for agu

Generated for `+"`%s`"+` (loopback port `+"`%d`"+`, daily build at `+"`%s`"+`).

## 1. Initialize your Kobo Sync store (once)

`+"```bash"+`
%s kobo init --store %s
`+"```"+`

## 2. Install and enable the user systemd units

`+"```bash"+`
mkdir -p ~/.config/systemd/user
cp agu-kobo.service agu-morning.service agu-morning.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now agu-kobo.service agu-morning.timer
loginctl enable-linger "$USER"
`+"```"+`

## 3. Expose over trusted HTTPS (pick one)

- **Option A — Built-in zero-setup Tailscale Funnel (no tailscaled needed):**
  `+"`%s host --store %s --mode tsnet`"+`
- **Option B — Existing system Tailscale Funnel:**
  `+"`tailscale funnel --bg %d`"+`
- **Option C — Built-in Let's Encrypt on your own domain:**
  `+"`%s host --store %s --mode domain --domain %s`"+`
`, origin, port, morningTime, aguBin, koboStore, aguBin, koboStore, port, aguBin, koboStore, h)

	absOut, err := filepath.Abs(outputDir)
	if err != nil {
		return nil, err
	}
	if err := os.MkdirAll(absOut, 0o755); err != nil {
		return nil, err
	}
	files := map[string]string{
		"agu-kobo.service":    koboService,
		"agu-morning.service": morningService,
		"agu-morning.timer":   morningTimer,
		"Caddyfile.snippet":   caddySnippet,
		"INSTALL.md":          installMD,
	}
	var written []string
	for name, body := range files {
		p := filepath.Join(absOut, name)
		if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
			return nil, err
		}
		written = append(written, p)
	}
	return map[string]any{
		"output_dir":   absOut,
		"public_url":   origin,
		"port":         port,
		"morning_time": morningTime,
		"files":        written,
	}, nil
}
