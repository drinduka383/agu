package host

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
)

// ServiceInstallOptions configures cross-platform background service + daily morning schedule installation.
type ServiceInstallOptions struct {
	AguBin      string // defaults to os.Executable()
	ConfigPath  string
	KoboStore   string
	Mode        string // "tsnet" (default), "system-tailscale", "domain"
	PublicURL   string // required for system-tailscale
	Domain      string // required for domain
	Hostname    string // tsnet hostname (default "agu")
	MorningTime string // HH:MM (default "06:30")
	Port        int    // loopback port for system-tailscale (default 8787)
}

type ServiceInstallResult struct {
	OS      string   `json:"os"`
	Manager string   `json:"manager"`
	Files   []string `json:"files,omitempty"`
	Tasks   []string `json:"tasks,omitempty"`
	Detail  string   `json:"detail"`
}

// InstallBackgroundService installs user-level background services (no root/admin needed)
// for both the always-on sync server and the daily morning edition builder on Linux, macOS, or Windows.
func InstallBackgroundService(opts ServiceInstallOptions) (ServiceInstallResult, error) {
	bin := opts.AguBin
	if bin == "" {
		exe, err := os.Executable()
		if err != nil {
			return ServiceInstallResult{}, err
		}
		bin = exe
	}
	absBin, _ := filepath.Abs(bin)
	absCfg, _ := filepath.Abs(opts.ConfigPath)
	absStore, _ := filepath.Abs(opts.KoboStore)
	if opts.MorningTime == "" {
		opts.MorningTime = "06:30"
	}
	if !morningTimeRE.MatchString(opts.MorningTime) {
		return ServiceInstallResult{}, fmt.Errorf("morning_time must use 24-hour HH:MM format")
	}
	if opts.Mode == "" {
		opts.Mode = "tsnet"
	}
	if opts.Hostname == "" {
		opts.Hostname = "agu"
	}
	if opts.Port == 0 {
		opts.Port = 8787
	}

	hostArgs := []string{"host", "--store", absStore, "--mode", opts.Mode}
	switch opts.Mode {
	case "tsnet":
		hostArgs = append(hostArgs, "--hostname", opts.Hostname)
	case "system-tailscale":
		hostArgs = append(hostArgs, "--port", strconv.Itoa(opts.Port))
		if opts.PublicURL != "" {
			hostArgs = append(hostArgs, "--public-url", opts.PublicURL)
		}
	case "domain":
		if opts.Domain == "" {
			return ServiceInstallResult{}, fmt.Errorf("domain mode requires --domain")
		}
		hostArgs = append(hostArgs, "--domain", opts.Domain)
	default:
		return ServiceInstallResult{}, fmt.Errorf("unsupported host mode: %s", opts.Mode)
	}
	buildArgs := []string{"build", "--if-missing", "--config", absCfg, "--publish-kobo", absStore}

	switch runtime.GOOS {
	case "linux":
		return installSystemdUser(absBin, hostArgs, buildArgs, opts.MorningTime)
	case "darwin":
		return installLaunchd(absBin, hostArgs, buildArgs, opts.MorningTime)
	case "windows":
		return installWindowsTasks(absBin, hostArgs, buildArgs, opts.MorningTime)
	default:
		return ServiceInstallResult{}, fmt.Errorf("unsupported OS for background service install: %s", runtime.GOOS)
	}
}

func joinQuotedSystemd(bin string, args []string) (string, error) {
	parts := make([]string, 0, len(args)+1)
	qb, err := systemdQuote(bin)
	if err != nil {
		return "", err
	}
	parts = append(parts, qb)
	for _, a := range args {
		qa, err := systemdQuote(a)
		if err != nil {
			return "", err
		}
		parts = append(parts, qa)
	}
	return strings.Join(parts, " "), nil
}

func installSystemdUser(bin string, hostArgs, buildArgs []string, morningTime string) (ServiceInstallResult, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return ServiceInstallResult{}, err
	}
	unitDir := filepath.Join(home, ".config", "systemd", "user")
	if err := os.MkdirAll(unitDir, 0o755); err != nil {
		return ServiceInstallResult{}, err
	}
	hostCmd, err := joinQuotedSystemd(bin, hostArgs)
	if err != nil {
		return ServiceInstallResult{}, err
	}
	buildCmd, err := joinQuotedSystemd(bin, buildArgs)
	if err != nil {
		return ServiceInstallResult{}, err
	}

	koboUnit := fmt.Sprintf(`[Unit]
Description=agu self-hosted Kobo Sync & OPDS server
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=%s
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=default.target
`, hostCmd)

	morningUnit := fmt.Sprintf(`[Unit]
Description=Build and publish daily agu morning edition
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=%s
NoNewPrivileges=true
PrivateTmp=true
`, buildCmd)

	timerUnit := fmt.Sprintf(`[Unit]
Description=Daily agu morning edition timer

[Timer]
OnCalendar=*-*-* %s:00
RandomizedDelaySec=2min
Persistent=true

[Install]
WantedBy=timers.target
`, morningTime)

	f1 := filepath.Join(unitDir, "agu-kobo.service")
	f2 := filepath.Join(unitDir, "agu-morning.service")
	f3 := filepath.Join(unitDir, "agu-morning.timer")
	for p, body := range map[string]string{f1: koboUnit, f2: morningUnit, f3: timerUnit} {
		if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
			return ServiceInstallResult{}, err
		}
	}

	detail := "installed systemd user units"
	if _, err := exec.LookPath("systemctl"); err == nil {
		_ = exec.Command("systemctl", "--user", "daemon-reload").Run()
		if err := exec.Command("systemctl", "--user", "enable", "--now", "agu-kobo.service", "agu-morning.timer").Run(); err == nil {
			detail = "enabled & started agu-kobo.service and agu-morning.timer via systemd --user"
		}
	}
	if _, err := exec.LookPath("loginctl"); err == nil {
		if u := os.Getenv("USER"); u != "" {
			_ = exec.Command("loginctl", "enable-linger", u).Run()
		}
	}
	return ServiceInstallResult{
		OS:      "linux",
		Manager: "systemd --user",
		Files:   []string{f1, f2, f3},
		Detail:  detail,
	}, nil
}

func plistArray(bin string, args []string) string {
	var b strings.Builder
	b.WriteString("    <string>" + xmlEscPlist(bin) + "</string>\n")
	for _, a := range args {
		b.WriteString("    <string>" + xmlEscPlist(a) + "</string>\n")
	}
	return b.String()
}

func xmlEscPlist(s string) string {
	r := strings.NewReplacer("&", "&amp;", "<", "&lt;", ">", "&gt;")
	return r.Replace(s)
}

func installLaunchd(bin string, hostArgs, buildArgs []string, morningTime string) (ServiceInstallResult, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return ServiceInstallResult{}, err
	}
	agentsDir := filepath.Join(home, "Library", "LaunchAgents")
	logDir := filepath.Join(home, "Library", "Logs", "agu")
	if err := os.MkdirAll(agentsDir, 0o755); err != nil {
		return ServiceInstallResult{}, err
	}
	_ = os.MkdirAll(logDir, 0o755)
	parts := strings.Split(morningTime, ":")
	hour, _ := strconv.Atoi(parts[0])
	minute, _ := strconv.Atoi(parts[1])

	hostPlist := fmt.Sprintf(`<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>io.agu.kobo</string>
  <key>ProgramArguments</key>
  <array>
%s  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardErrorPath</key><string>%s</string>
</dict>
</plist>
`, plistArray(bin, hostArgs), xmlEscPlist(filepath.Join(logDir, "kobo.err.log")))

	morningPlist := fmt.Sprintf(`<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>io.agu.morning</string>
  <key>ProgramArguments</key>
  <array>
%s  </array>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key><integer>%d</integer>
    <key>Minute</key><integer>%d</integer>
  </dict>
  <key>StandardErrorPath</key><string>%s</string>
</dict>
</plist>
`, plistArray(bin, buildArgs), hour, minute, xmlEscPlist(filepath.Join(logDir, "morning.err.log")))

	p1 := filepath.Join(agentsDir, "io.agu.kobo.plist")
	p2 := filepath.Join(agentsDir, "io.agu.morning.plist")
	if err := os.WriteFile(p1, []byte(hostPlist), 0o644); err != nil {
		return ServiceInstallResult{}, err
	}
	if err := os.WriteFile(p2, []byte(morningPlist), 0o644); err != nil {
		return ServiceInstallResult{}, err
	}
	if _, err := exec.LookPath("launchctl"); err == nil {
		_ = exec.Command("launchctl", "unload", p1).Run()
		_ = exec.Command("launchctl", "load", "-w", p1).Run()
		_ = exec.Command("launchctl", "unload", p2).Run()
		_ = exec.Command("launchctl", "load", "-w", p2).Run()
	}
	return ServiceInstallResult{
		OS:      "darwin",
		Manager: "launchd",
		Files:   []string{p1, p2},
		Detail:  "installed and loaded io.agu.kobo and io.agu.morning LaunchAgents",
	}, nil
}

func quoteWinArg(s string) string {
	if strings.ContainsAny(s, " \t\"") {
		return `"` + strings.ReplaceAll(s, `"`, `\"`) + `"`
	}
	return s
}

func installWindowsTasks(bin string, hostArgs, buildArgs []string, morningTime string) (ServiceInstallResult, error) {
	buildCmdLine := func(args []string) string {
		parts := []string{quoteWinArg(bin)}
		for _, a := range args {
			parts = append(parts, quoteWinArg(a))
		}
		return strings.Join(parts, " ")
	}
	hostTR := buildCmdLine(hostArgs)
	buildTR := buildCmdLine(buildArgs)

	out1, err1 := exec.Command("schtasks", "/Create", "/F", "/SC", "ONLOGON", "/TN", "agu-kobo", "/TR", hostTR).CombinedOutput()
	if err1 != nil {
		return ServiceInstallResult{}, fmt.Errorf("failed registering agu-kobo task: %s", strings.TrimSpace(string(out1)))
	}
	out2, err2 := exec.Command("schtasks", "/Create", "/F", "/SC", "DAILY", "/ST", morningTime, "/TN", "agu-morning", "/TR", buildTR).CombinedOutput()
	if err2 != nil {
		return ServiceInstallResult{}, fmt.Errorf("failed registering agu-morning task: %s", strings.TrimSpace(string(out2)))
	}
	return ServiceInstallResult{
		OS:      "windows",
		Manager: "Task Scheduler",
		Tasks:   []string{"agu-kobo", "agu-morning"},
		Detail:  fmt.Sprintf("registered Windows Scheduled Tasks agu-kobo (on logon) and agu-morning (daily at %s)", morningTime),
	}, nil
}
