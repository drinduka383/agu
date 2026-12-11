// Command agu is a self-hosted, finite, multilingual morning edition generator
// and native e-reader sync server (Kobo Sync + OPDS 1.2 + embedded Tailscale Funnel).
package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"runtime"
	"strings"
	"syscall"
	"time"
	_ "time/tzdata"

	"github.com/drinduka383/agu/internal/config"
	"github.com/drinduka383/agu/internal/host"
	"github.com/drinduka383/agu/internal/kobo"
	"github.com/drinduka383/agu/internal/pipeline"
	"github.com/drinduka383/agu/internal/setup"
	"github.com/drinduka383/agu/internal/state"
	"github.com/drinduka383/agu/internal/text"
)

var version = "dev"

func main() {
	os.Exit(run(os.Args[1:]))
}

func run(args []string) int {
	// Zero-argument invocation (e.g. double-clicking agu.exe) opens the local setup studio.
	if len(args) == 0 {
		return cmdSetup(nil)
	}
	cmd := args[0]
	rest := args[1:]
	switch cmd {
	case "-h", "--help", "help":
		printUsage()
		return 0
	case "-v", "--version", "version":
		fmt.Printf("agu %s (%s/%s)\n", version, runtime.GOOS, runtime.GOARCH)
		return 0
	case "setup":
		return cmdSetup(rest)
	case "init":
		return cmdInit(rest)
	case "host":
		return cmdHost(rest)
	case "build":
		return cmdBuild(rest)
	case "replay":
		return cmdReplay(rest)
	case "status":
		return cmdStatus(rest)
	case "doctor":
		return cmdDoctor(rest)
	case "feeds":
		return cmdFeeds(rest)
	case "kobo":
		return cmdKobo(rest)
	case "setup-pi":
		return cmdSetupPi(rest)
	case "import-history":
		return cmdImportHistory(rest)
	default:
		fmt.Fprintf(os.Stderr, "unknown command: %s\n\n", cmd)
		printUsage()
		return 2
	}
}

func printUsage() {
	fmt.Print(`agu — finite, multilingual, self-hosted morning edition for e-readers

Usage:
  agu                     Launch local settings & hosting studio in your browser
  agu setup               Create or edit agu.toml, pair Kobo/OPDS, configure hosting
  agu host                Run always-on HTTPS sync server (built-in Tailscale Funnel, system Tailscale, or own domain)
  agu build               Fetch enabled sources and build today's EPUB edition
  agu replay <snapshot>   Deterministically rebuild an EPUB offline from a snapshot
  agu status              Inspect recent editions, continuity records, and feed health
  agu doctor              Run offline health checks on config, SQLite state, and Kobo store
  agu feeds <subcommand>  Manage direct RSS/Atom feeds (list, add, import OPML)
  agu kobo <subcommand>   Manage local Kobo Sync & OPDS store (init, publish, list, prune, serve, ...)
  agu init                Write a starter agu.toml (or pass --web for browser setup)
  agu setup-pi            Generate Raspberry Pi / Linux systemd unit files
  agu import-history      Import legacy schema-1 history.json into SQLite state
  agu version             Print version and platform
`)
}

func printJSON(v any) {
	b, _ := json.MarshalIndent(v, "", "  ")
	fmt.Println(string(b))
}

func fail(cmd string, err error) int {
	fmt.Fprintf(os.Stderr, "agu %s failed: %s\n", cmd, kobo.RedactSecrets(err.Error()))
	return 1
}

func runSignalContext() (context.Context, context.CancelFunc) {
	return signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
}

func koboPublisher(storeDir, epubPath, profileSlug, issueDate string, keepLatest int) (map[string]any, error) {
	store, err := kobo.OpenStore(storeDir)
	if err != nil {
		return nil, err
	}
	defer store.Close()
	pub, err := store.Publish(epubPath, profileSlug, issueDate, "", "agu")
	if err != nil {
		return nil, err
	}
	prunedCnt := 0
	if keepLatest > 0 {
		if pruned, err := store.Prune(keepLatest, profileSlug, false); err == nil {
			prunedCnt = len(pruned)
		}
	}
	absDir, _ := filepath.Abs(storeDir)
	return map[string]any{
		"state_dir":    absDir,
		"book_id":      pub.BookID,
		"title":        pub.Title,
		"pruned_count": prunedCnt,
	}, nil
}

func cmdSetup(args []string) int {
	fs := flag.NewFlagSet("setup", flag.ContinueOnError)
	cfgPath := fs.String("config", "agu.toml", "path to agu.toml to create or edit")
	fresh := fs.Bool("fresh", false, "start from zero with nothing pre-selected")
	port := fs.Int("port", 0, "loopback port (default: random free port)")
	noOpen := fs.Bool("no-open", false, "do not auto-open browser")
	if err := fs.Parse(args); err != nil {
		return 2
	}
	srv, err := setup.NewServer(*cfgPath, "127.0.0.1", *port, *fresh)
	if err != nil {
		return fail("setup", err)
	}
	mode := "settings"
	if *fresh {
		mode = "fresh"
	}
	fmt.Printf("agu setup (%s) listening at %s (loopback only; Ctrl-C or Stop server to exit)\n", mode, srv.URL)
	if !*noOpen {
		setup.OpenBrowser(srv.URL)
	}
	ctx, stop := runSignalContext()
	defer stop()
	go func() {
		<-ctx.Done()
		_ = srv.Close()
	}()
	if err := srv.Serve(); err != nil {
		return fail("setup", err)
	}
	return 0
}

func cmdInit(args []string) int {
	fs := flag.NewFlagSet("init", flag.ContinueOnError)
	output := fs.String("output", "agu.toml", "output agu.toml path")
	force := fs.Bool("force", false, "overwrite an existing file")
	web := fs.Bool("web", false, "launch localhost setup studio")
	fresh := fs.Bool("fresh", false, "start from zero (--web)")
	port := fs.Int("port", 0, "loopback port (--web)")
	noOpen := fs.Bool("no-open", false, "do not auto-open browser (--web)")
	if err := fs.Parse(args); err != nil {
		return 2
	}
	if *web {
		sub := []string{"--config", *output, "--port", fmt.Sprintf("%d", *port)}
		if *fresh {
			sub = append(sub, "--fresh")
		}
		if *noOpen {
			sub = append(sub, "--no-open")
		}
		return cmdSetup(sub)
	}
	if _, err := os.Stat(*output); err == nil && !*force {
		return fail("init", fmt.Errorf("%s already exists (pass --force to overwrite)", *output))
	}
	starter, err := config.RenderAguTOML(config.DefaultFormState())
	if err != nil {
		return fail("init", err)
	}
	if err := config.AtomicWriteFile(*output, []byte(starter), 0o644); err != nil {
		return fail("init", err)
	}
	abs, _ := filepath.Abs(*output)
	printJSON(map[string]any{"written": abs})
	return 0
}

func cmdHost(args []string) int {
	fs := flag.NewFlagSet("host", flag.ContinueOnError)
	storeDir := fs.String("store", "var/kobo", "path to Kobo Sync & OPDS store directory")
	mode := fs.String("mode", "tsnet", "hosting mode: tsnet (built-in Tailscale Funnel), system-tailscale, or domain")
	hostname := fs.String("hostname", "agu", "node hostname for built-in Tailscale Funnel")
	publicURL := fs.String("public-url", "", "external HTTPS origin (for system-tailscale mode)")
	domain := fs.String("domain", "", "custom domain name for built-in Let's Encrypt HTTPS (domain mode)")
	port := fs.Int("port", 8787, "local loopback port (system-tailscale mode)")
	noProxy := fs.Bool("no-proxy", false, "disable storeapi.kobo.com pass-through proxy")
	noKePub := fs.Bool("no-kepub", false, "serve standard EPUB3 instead of KePub")
	coverStyle := fs.String("cover-style", "aperture", "cover style: aperture")
	installSvc := fs.Bool("install-service", false, "install OS background service & daily morning schedule instead of running in foreground")
	cfgPath := fs.String("config", "agu.toml", "config path (used with --install-service)")
	morningTime := fs.String("morning-time", "06:30", "daily morning build HH:MM (used with --install-service)")
	if err := fs.Parse(args); err != nil {
		return 2
	}

	if *installSvc {
		res, err := host.InstallBackgroundService(host.ServiceInstallOptions{
			ConfigPath:  *cfgPath,
			KoboStore:   *storeDir,
			Mode:        *mode,
			PublicURL:   *publicURL,
			Domain:      *domain,
			Hostname:    *hostname,
			MorningTime: *morningTime,
			Port:        *port,
		})
		if err != nil {
			return fail("host", err)
		}
		printJSON(res)
		return 0
	}

	store, err := kobo.OpenStore(*storeDir)
	if err != nil {
		return fail("host", err)
	}
	defer store.Close()
	if _, err := store.EnsureToken(); err != nil {
		return fail("host", err)
	}

	handler, err := kobo.NewHandler(store, kobo.ServerOptions{
		PublicURL:  *publicURL,
		ProxyStore: !*noProxy,
		KePub:      !*noKePub,
		CoverStyle: *coverStyle,
		LogWriter:  os.Stderr,
	})
	if err != nil {
		return fail("host", err)
	}

	ctx, stop := runSignalContext()
	defer stop()

	switch strings.ToLower(*mode) {
	case "tsnet":
		funnel := host.NewEmbeddedFunnel(*hostname, filepath.Join(store.Root, "tsnet"))
		fmt.Printf("agu host starting built-in Tailscale Funnel (node=%s; bearer tokens are never logged)\n", *hostname)
		err := funnel.RunBlocking(ctx, handler, func(st host.FunnelStatus) {
			if st.State == "needs_login" && st.AuthURL != "" {
				fmt.Printf("Sign in to Tailscale to activate HTTPS Funnel:\n  %s\n", st.AuthURL)
			} else if st.State == "running" && st.PublicURL != "" {
				fmt.Printf("agu sync server live at %s (Kobo Sync + OPDS + /shelf)\n", st.PublicURL)
			}
		})
		if err != nil {
			return fail("host", err)
		}
		return 0

	case "domain":
		if strings.TrimSpace(*domain) == "" {
			return fail("host", errors.New("--domain is required for domain mode"))
		}
		fmt.Printf("agu host serving %s with automatic Let's Encrypt HTTPS\n", *domain)
		if err := host.ServeCertMagic(*domain, store.Root, handler); err != nil {
			return fail("host", err)
		}
		return 0

	case "system-tailscale":
		if *publicURL == "" {
			if pub, err := host.EnableSystemTailscaleFunnel(ctx, *port); err == nil && pub != "" {
				fmt.Printf("system Tailscale Funnel active at %s -> 127.0.0.1:%d\n", pub, *port)
			}
		}
		addr := fmt.Sprintf("127.0.0.1:%d", *port)
		srv := &http.Server{Addr: addr, Handler: handler, ReadHeaderTimeout: 15 * time.Second}
		go func() {
			<-ctx.Done()
			sctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
			_ = srv.Shutdown(sctx)
			cancel()
		}()
		fmt.Printf("agu host listening on %s (bearer tokens are never logged)\n", addr)
		if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			return fail("host", err)
		}
		return 0

	default:
		return fail("host", fmt.Errorf("unsupported --mode %q (expected tsnet, system-tailscale, or domain)", *mode))
	}
}

func parseAsOf(raw string) (*time.Time, error) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return nil, nil
	}
	if len(raw) == 10 {
		t, err := time.ParseInLocation("2006-01-02", raw, time.Local)
		if err != nil {
			return nil, err
		}
		endOfDay := time.Date(t.Year(), t.Month(), t.Day(), 23, 59, 59, 0, time.Local).UTC()
		return &endOfDay, nil
	}
	for _, layout := range []string{time.RFC3339Nano, time.RFC3339} {
		if t, err := time.Parse(layout, raw); err == nil {
			u := t.UTC()
			return &u, nil
		}
	}
	return nil, errors.New("--as-of must be YYYY-MM-DD or timezone-aware RFC3339 datetime")
}

func cmdBuild(args []string) int {
	fs := flag.NewFlagSet("build", flag.ContinueOnError)
	cfgPath := fs.String("config", "agu.toml", "path to agu.toml")
	asOfStr := fs.String("as-of", "", "override build timestamp (YYYY-MM-DD or RFC3339)")
	output := fs.String("output", "", "override output EPUB path")
	snapshot := fs.String("snapshot", "", "override snapshot directory path")
	review := fs.Bool("review", false, "build without updating SQLite continuity or Kobo")
	publishKobo := fs.String("publish-kobo", "", "publish EPUB into a Kobo store dir")
	noKobo := fs.Bool("no-kobo", false, "skip [kobo] auto-publish")
	_ = fs.String("log-level", "WARNING", "log level (kept for CLI parity)")
	if err := fs.Parse(args); err != nil {
		return 2
	}
	asOf, err := parseAsOf(*asOfStr)
	if err != nil {
		return fail("build", err)
	}
	cfg, err := config.LoadAguConfig(*cfgPath)
	if err != nil {
		return fail("build", err)
	}
	ctx, stop := runSignalContext()
	defer stop()
	rep, err := pipeline.BuildEdition(ctx, cfg, pipeline.BuildOptions{
		AsOf:        asOf,
		OutputPath:  *output,
		SnapshotDir: *snapshot,
		Review:      *review,
		PublishKobo: *publishKobo,
		NoKobo:      *noKobo,
		Publisher:   koboPublisher,
	})
	if err != nil {
		return fail("build", err)
	}
	summary := map[string]any{}
	for _, k := range []string{"epub_path", "issue_date", "story_count", "reading_seconds", "languages", "providers", "fresh_since_kagi_count", "state_written", "kobo"} {
		summary[k] = rep[k]
	}
	printJSON(summary)
	return 0
}

func cmdReplay(args []string) int {
	// Support both `agu replay <snapshot> --config ...` and `agu replay --config ... <snapshot>`
	var snapArg string
	var flagArgs []string
	for i := 0; i < len(args); i++ {
		if strings.HasPrefix(args[i], "-") {
			flagArgs = append(flagArgs, args[i])
			if !strings.Contains(args[i], "=") && i+1 < len(args) {
				i++
				flagArgs = append(flagArgs, args[i])
			}
		} else if snapArg == "" {
			snapArg = args[i]
		}
	}
	fs := flag.NewFlagSet("replay", flag.ContinueOnError)
	cfgPath := fs.String("config", "agu.toml", "path to agu.toml")
	output := fs.String("output", "", "override output EPUB path")
	if err := fs.Parse(flagArgs); err != nil {
		return 2
	}
	if snapArg == "" {
		return fail("replay", errors.New("snapshot directory argument is required"))
	}
	cfg, err := config.LoadAguConfig(*cfgPath)
	if err != nil {
		return fail("replay", err)
	}
	rep, err := pipeline.ReplayEdition(cfg, snapArg, *output)
	if err != nil {
		return fail("replay", err)
	}
	summary := map[string]any{}
	for _, k := range []string{"epub_path", "epub_sha256", "issue_date", "story_count", "reading_seconds", "languages", "providers"} {
		summary[k] = rep[k]
	}
	printJSON(summary)
	return 0
}

func cmdStatus(args []string) int {
	fs := flag.NewFlagSet("status", flag.ContinueOnError)
	cfgPath := fs.String("config", "agu.toml", "path to agu.toml")
	limit := fs.Int("limit", 10, "max recent editions")
	if err := fs.Parse(args); err != nil {
		return 2
	}
	cfg, err := config.LoadAguConfig(*cfgPath)
	if err != nil {
		return fail("status", err)
	}
	st, err := state.Open(cfg.Edition.StateDB)
	if err != nil {
		return fail("status", err)
	}
	defer st.Close()
	summary, err := st.StatusSummary(*limit)
	if err != nil {
		return fail("status", err)
	}
	printJSON(summary)
	return 0
}

func cmdDoctor(args []string) int {
	fs := flag.NewFlagSet("doctor", flag.ContinueOnError)
	cfgPath := fs.String("config", "agu.toml", "path to agu.toml")
	if err := fs.Parse(args); err != nil {
		return 2
	}
	rep := host.RunDoctor(*cfgPath)
	printJSON(rep)
	if !rep.OK {
		return 1
	}
	return 0
}

func cmdImportHistory(args []string) int {
	var histPath string
	var flagArgs []string
	for i := 0; i < len(args); i++ {
		if strings.HasPrefix(args[i], "-") {
			flagArgs = append(flagArgs, args[i])
			if !strings.Contains(args[i], "=") && i+1 < len(args) {
				i++
				flagArgs = append(flagArgs, args[i])
			}
		} else if histPath == "" {
			histPath = args[i]
		}
	}
	fs := flag.NewFlagSet("import-history", flag.ContinueOnError)
	cfgPath := fs.String("config", "agu.toml", "path to agu.toml")
	if err := fs.Parse(flagArgs); err != nil {
		return 2
	}
	if histPath == "" {
		return fail("import-history", errors.New("history.json path is required"))
	}
	cfg, err := config.LoadAguConfig(*cfgPath)
	if err != nil {
		return fail("import-history", err)
	}
	st, err := state.Open(cfg.Edition.StateDB)
	if err != nil {
		return fail("import-history", err)
	}
	defer st.Close()
	n, err := st.ImportLegacyHistory(histPath)
	if err != nil {
		return fail("import-history", err)
	}
	printJSON(map[string]any{"imported": n, "state_db": st.Path})
	return 0
}

func cmdFeeds(args []string) int {
	if len(args) == 0 {
		fmt.Fprintln(os.Stderr, "Usage: agu feeds <list|add|import> ...")
		return 2
	}
	sub, rest := args[0], args[1:]
	switch sub {
	case "list":
		fs := flag.NewFlagSet("feeds list", flag.ContinueOnError)
		cfgPath := fs.String("config", "agu.toml", "path to agu.toml")
		if err := fs.Parse(rest); err != nil {
			return 2
		}
		cfg, err := config.LoadAguConfig(*cfgPath)
		if err != nil {
			return fail("feeds", err)
		}
		printJSON(cfg.Feeds)
		return 0

	case "add":
		var feedURL string
		var flagArgs []string
		for i := 0; i < len(rest); i++ {
			if strings.HasPrefix(rest[i], "-") {
				flagArgs = append(flagArgs, rest[i])
				if !strings.Contains(rest[i], "=") && rest[i] != "--extract" && i+1 < len(rest) {
					i++
					flagArgs = append(flagArgs, rest[i])
				}
			} else if feedURL == "" {
				feedURL = rest[i]
			}
		}
		fs := flag.NewFlagSet("feeds add", flag.ContinueOnError)
		name := fs.String("name", "", "feed name")
		fid := fs.String("id", "", "feed id")
		lang := fs.String("language", "", "BCP-47 language tag")
		sec := fs.String("section", "", "section label")
		pri := fs.Int("priority", 1, "priority 0-3")
		extract := fs.Bool("extract", false, "extract linked article pages")
		cfgPath := fs.String("config", "agu.toml", "path to agu.toml")
		if err := fs.Parse(flagArgs); err != nil {
			return 2
		}
		if feedURL == "" || strings.TrimSpace(*name) == "" {
			return fail("feeds", errors.New("feed URL and --name are required"))
		}
		normLang := ""
		if *lang != "" {
			l, ok := text.NormalizeLanguageTag(*lang)
			if !ok {
				return fail("feeds", fmt.Errorf("invalid language tag: %q", *lang))
			}
			normLang = l
		}
		idVal := *fid
		if idVal == "" {
			idVal = config.SlugifyFeedID(*name, feedURL)
		}
		res, err := config.AppendFeedsToConfig(*cfgPath, []config.FeedConfig{{
			ID:                 idVal,
			Name:               strings.TrimSpace(*name),
			URL:                strings.TrimSpace(feedURL),
			Priority:           *pri,
			ExtractLinkedPages: *extract,
			Language:           normLang,
			Section:            strings.TrimSpace(*sec),
		}}, false)
		if err != nil {
			return fail("feeds", err)
		}
		printJSON(res)
		return 0

	case "import":
		var opmlPath string
		var flagArgs []string
		for i := 0; i < len(rest); i++ {
			if strings.HasPrefix(rest[i], "-") {
				flagArgs = append(flagArgs, rest[i])
				if !strings.Contains(rest[i], "=") && rest[i] != "--extract" && rest[i] != "--dry-run" && i+1 < len(rest) {
					i++
					flagArgs = append(flagArgs, rest[i])
				}
			} else if opmlPath == "" {
				opmlPath = rest[i]
			}
		}
		fs := flag.NewFlagSet("feeds import", flag.ContinueOnError)
		cfgPath := fs.String("config", "agu.toml", "path to agu.toml")
		lang := fs.String("language", "", "default language")
		sec := fs.String("section", "", "override section")
		extract := fs.Bool("extract", false, "extract linked pages")
		dryRun := fs.Bool("dry-run", false, "preview without modifying config")
		if err := fs.Parse(flagArgs); err != nil {
			return 2
		}
		if opmlPath == "" {
			return fail("feeds", errors.New("OPML file path is required"))
		}
		raw, err := os.ReadFile(opmlPath)
		if err != nil {
			return fail("feeds", err)
		}
		parsed, err := config.ParseOPMLBytes(raw, *lang, *sec, *extract)
		if err != nil {
			return fail("feeds", err)
		}
		res, err := config.AppendFeedsToConfig(*cfgPath, parsed, *dryRun)
		if err != nil {
			return fail("feeds", err)
		}
		printJSON(res)
		return 0

	default:
		return fail("feeds", fmt.Errorf("unknown feeds subcommand: %s", sub))
	}
}

func cmdSetupPi(args []string) int {
	fs := flag.NewFlagSet("setup-pi", flag.ContinueOnError)
	outDir := fs.String("out", "", "output directory")
	cfgPath := fs.String("config", "", "path to agu.toml on the Pi")
	koboStore := fs.String("kobo-store", "", "path to Kobo store dir on the Pi")
	pubURL := fs.String("public-url", "", "trusted HTTPS origin")
	aguBin := fs.String("agu-bin", "%h/.local/bin/agu", "path to agu binary on the Pi")
	morning := fs.String("morning-time", "06:30", "daily morning build time HH:MM")
	port := fs.Int("port", 8787, "loopback HTTP port")
	if err := fs.Parse(args); err != nil {
		return 2
	}
	if *outDir == "" || *cfgPath == "" || *koboStore == "" || *pubURL == "" {
		return fail("setup-pi", errors.New("--out, --config, --kobo-store, and --public-url are required"))
	}
	rep, err := host.GeneratePiDeploy(*outDir, *cfgPath, *koboStore, *pubURL, *aguBin, *morning, *port)
	if err != nil {
		return fail("setup-pi", err)
	}
	printJSON(rep)
	return 0
}

func cmdKobo(args []string) int {
	if len(args) == 0 || args[0] == "-h" || args[0] == "--help" {
		fmt.Println("Usage: agu kobo <init|publish|list|prune|remove|keep|unkeep|restore|serve|kobo-config> --store <dir> ...")
		return 0
	}
	sub, rest := args[0], args[1:]
	fs := flag.NewFlagSet("kobo "+sub, flag.ContinueOnError)
	storeDir := fs.String("store", "", "path to Kobo sync store directory")
	fs.StringVar(storeDir, "state-dir", "", "alias for --store")

	// Extract any single positional target (for keep/unkeep/restore)
	var posTarget string
	var flagArgs []string
	boolFlags := map[string]bool{"--all": true, "--delete-files": true, "--no-pin": true, "--no-proxy": true, "--no-kepub": true, "--allow-lan-http": true}
	for i := 0; i < len(rest); i++ {
		if strings.HasPrefix(rest[i], "-") {
			flagArgs = append(flagArgs, rest[i])
			if !strings.Contains(rest[i], "=") && !boolFlags[rest[i]] && i+1 < len(rest) {
				i++
				flagArgs = append(flagArgs, rest[i])
			}
		} else if posTarget == "" {
			posTarget = rest[i]
		}
	}

	epubPath := fs.String("epub", "", "EPUB file path")
	profile := fs.String("profile", "default", "profile slug")
	day := fs.String("date", "", "issue date YYYY-MM-DD")
	title := fs.String("title", "", "override edition title")
	includeRem := fs.Bool("all", false, "include archived/removed editions")
	keepN := fs.Int("keep", 14, "number of recent unpinned editions to keep")
	delFiles := fs.Bool("delete-files", false, "also delete pruned EPUB files from disk")
	bookID := fs.String("book-id", "", "book_id, prefix, or YYYY-MM-DD")
	noPin := fs.Bool("no-pin", false, "restore without pinning")
	bindHost := fs.String("host", "127.0.0.1", "bind host")
	port := fs.Int("port", 8787, "HTTP port")
	pubURL := fs.String("public-url", "", "external HTTPS origin")
	noProxy := fs.Bool("no-proxy", false, "disable storeapi.kobo.com proxy")
	noKePub := fs.Bool("no-kepub", false, "serve EPUB3 instead of KePub")
	allowLAN := fs.Bool("allow-lan-http", false, "allow non-loopback HTTP bind")
	coverStyle := fs.String("cover-style", "aperture", "cover style")
	output := fs.String("output", "", "output file path")

	if err := fs.Parse(flagArgs); err != nil {
		return 2
	}
	if *storeDir == "" {
		return fail("kobo", errors.New("--store is required"))
	}
	store, err := kobo.OpenStore(*storeDir)
	if err != nil {
		return fail("kobo", err)
	}
	defer store.Close()

	switch sub {
	case "init":
		if _, err := store.EnsureToken(); err != nil {
			return fail("kobo", err)
		}
		fmt.Printf("Initialized agu Kobo sync store at %s (token saved privately at %s)\n", store.Root, store.TokenPath)
		return 0

	case "publish":
		ed, err := store.Publish(*epubPath, *profile, *day, *title, "agu")
		if err != nil {
			return fail("kobo", err)
		}
		printJSON(map[string]any{"book_id": ed.BookID, "title": ed.Title, "issue_date": ed.IssueDate, "size_bytes": ed.SizeBytes, "sha256": ed.SHA256})
		return 0

	case "list":
		eds, err := store.ListEditions(*includeRem)
		if err != nil {
			return fail("kobo", err)
		}
		printJSON(eds)
		return 0

	case "prune":
		profArg := *profile
		if profArg == "default" {
			// Check whether --profile was explicitly set
			explicit := false
			fs.Visit(func(f *flag.Flag) {
				if f.Name == "profile" {
					explicit = true
				}
			})
			if !explicit {
				profArg = ""
			}
		}
		pruned, err := store.Prune(*keepN, profArg, *delFiles)
		if err != nil {
			return fail("kobo", err)
		}
		ids := make([]string, 0, len(pruned))
		for _, p := range pruned {
			ids = append(ids, p.BookID)
		}
		printJSON(map[string]any{"kept_limit": *keepN, "pruned_count": len(pruned), "pruned_book_ids": ids})
		return 0

	case "remove":
		target := *bookID
		if target == "" {
			target = posTarget
		}
		ed, err := store.ResolveEdition(target, false)
		if err != nil || ed == nil || !store.MarkRemoved(ed.BookID) {
			return fail("kobo", fmt.Errorf("edition not found: %s", target))
		}
		printJSON(map[string]any{"removed": true, "book_id": ed.BookID, "issue_date": ed.IssueDate})
		return 0

	case "keep", "unkeep":
		pin := sub == "keep"
		ed, err := store.SetPinned(posTarget, pin)
		if err != nil || ed == nil {
			return fail("kobo", fmt.Errorf("edition not found: %s", posTarget))
		}
		printJSON(map[string]any{"pinned": pin, "book_id": ed.BookID, "issue_date": ed.IssueDate})
		return 0

	case "restore":
		ed, err := store.Restore(posTarget, !*noPin)
		if err != nil || ed == nil {
			return fail("kobo", fmt.Errorf("archived edition not found or EPUB copy missing: %s", posTarget))
		}
		printJSON(map[string]any{"restored": true, "pinned": ed.Pinned, "book_id": ed.BookID, "issue_date": ed.IssueDate, "seq": ed.Seq})
		return 0

	case "kobo-config":
		out, err := kobo.WriteKoboConfigSnippet(store, *pubURL, *output)
		if err != nil {
			return fail("kobo", err)
		}
		fmt.Printf("Saved private Kobo config snippet to %s (no device files were modified)\n", out)
		return 0

	case "serve":
		h := strings.ToLower(strings.TrimSpace(*bindHost))
		if h != "127.0.0.1" && h != "localhost" && h != "::1" && !*allowLAN {
			return fail("kobo", errors.New("non-loopback bind requires --allow-lan-http; prefer 127.0.0.1 behind Tailscale Funnel or `agu host`"))
		}
		handler, err := kobo.NewHandler(store, kobo.ServerOptions{
			PublicURL:  *pubURL,
			ProxyStore: !*noProxy,
			KePub:      !*noKePub,
			CoverStyle: *coverStyle,
			LogWriter:  os.Stderr,
		})
		if err != nil {
			return fail("kobo", err)
		}
		addr := fmt.Sprintf("%s:%d", *bindHost, *port)
		srv := &http.Server{Addr: addr, Handler: handler, ReadHeaderTimeout: 15 * time.Second}
		ctx, stop := runSignalContext()
		defer stop()
		go func() {
			<-ctx.Done()
			sctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
			_ = srv.Shutdown(sctx)
			cancel()
		}()
		proxyStr := "on"
		if *noProxy {
			proxyStr = "off"
		}
		fmt.Printf("agu kobo listening on %s (proxy_store=%s; bearer tokens are never logged)\n", addr, proxyStr)
		if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			return fail("kobo", err)
		}
		return 0

	default:
		return fail("kobo", fmt.Errorf("unknown kobo subcommand: %s", sub))
	}
}
