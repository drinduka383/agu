// Package deliver provides device-neutral e-reader delivery channels alongside
// the built-in wireless shelf/OPDS/Kobo server:
//   - Email delivery (SMTP/TLS) for stock Kindle (@kindle.com) and PocketBook (@pbsync.com)
//   - Atomic folder export for Syncthing, Dropbox, Nextcloud, BooxDrop, and microSD/Xteink readers
//   - Live OPDS 1.2 endpoint verification for KOReader, PocketBook, Boox, and mobile readers
package deliver

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/tls"
	"encoding/base64"
	"encoding/hex"
	"encoding/xml"
	"errors"
	"fmt"
	"io"
	"mime"
	"net"
	"net/http"
	"net/mail"
	"net/smtp"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"time"

	"github.com/drinduka383/agu/internal/config"
	"github.com/drinduka383/agu/internal/epub"
	"github.com/drinduka383/agu/internal/kobo"
)

const maxAttachmentBytes = 48 * 1024 * 1024 // Kindle/PocketBook accept up to 50 MB

var exportedEPUBRE = regexp.MustCompile(`^agu-\d{4}-\d{2}-\d{2}\.epub$`)

// EmailReceipt summarizes a completed email delivery without exposing credentials.
type EmailReceipt struct {
	Sent        bool   `json:"sent"`
	To          string `json:"to"`
	SMTPHost    string `json:"smtp_host"`
	SMTPPort    int    `json:"smtp_port"`
	Filename    string `json:"filename"`
	SizeBytes   int    `json:"size_bytes"`
	IssueDate   string `json:"issue_date"`
}

// FolderReceipt summarizes an atomic folder export for Syncthing/Dropbox/SD readers.
type FolderReceipt struct {
	Exported    bool     `json:"exported"`
	Folder      string   `json:"folder"`
	EditionFile string   `json:"edition_file"`
	LatestFile  string   `json:"latest_file"`
	SizeBytes   int      `json:"size_bytes"`
	Pruned      []string `json:"pruned,omitempty"`
}

// OPDSCheckResult reports live verification of an OPDS 1.2 catalog endpoint.
type OPDSCheckResult struct {
	OK          bool   `json:"ok"`
	StatusCode  int    `json:"status_code,omitempty"`
	Title       string `json:"title,omitempty"`
	EntryCount  int    `json:"entry_count"`
	LatencyMS   int64  `json:"latency_ms,omitempty"`
	Detail      string `json:"detail"`
}

func cleanHeaderValue(s string) (string, error) {
	if strings.ContainsAny(s, "\r\n") {
		return "", errors.New("email header value must not contain newlines")
	}
	return strings.TrimSpace(s), nil
}

func validateAddress(raw, label string) (string, error) {
	cleaned, err := cleanHeaderValue(raw)
	if err != nil || cleaned == "" {
		return "", fmt.Errorf("%s email address is required", label)
	}
	addr, err := mail.ParseAddress(cleaned)
	if err != nil || !strings.Contains(addr.Address, "@") {
		return "", fmt.Errorf("invalid %s email address: %q", label, cleaned)
	}
	return addr.Address, nil
}

func randomBoundary() string {
	b := make([]byte, 12)
	_, _ = rand.Read(b)
	return "agu-" + hex.EncodeToString(b)
}

// BuildMIMEMessage constructs an RFC 5322 multipart/mixed email with an EPUB attachment.
func BuildMIMEMessage(fromAddr, toAddr, subject, bodyText, filename string, epubBytes []byte) ([]byte, error) {
	from, err := validateAddress(fromAddr, "from")
	if err != nil {
		return nil, err
	}
	to, err := validateAddress(toAddr, "to")
	if err != nil {
		return nil, err
	}
	subj, err := cleanHeaderValue(subject)
	if err != nil {
		return nil, err
	}
	fname := filepath.Base(strings.TrimSpace(filename))
	if fname == "" || fname == "." || fname == "/" || strings.ContainsAny(fname, "\r\n\"\\") {
		fname = "agu-edition.epub"
	}
	if len(epubBytes) == 0 {
		return nil, errors.New("EPUB attachment is empty")
	}
	if len(epubBytes) > maxAttachmentBytes {
		return nil, fmt.Errorf("EPUB attachment exceeds %d MB limit", maxAttachmentBytes/(1024*1024))
	}

	boundary := randomBoundary()
	var buf bytes.Buffer
	fmt.Fprintf(&buf, "From: %s\r\n", from)
	fmt.Fprintf(&buf, "To: %s\r\n", to)
	fmt.Fprintf(&buf, "Subject: %s\r\n", mime.QEncoding.Encode("utf-8", subj))
	fmt.Fprintf(&buf, "Date: %s\r\n", time.Now().UTC().Format(time.RFC1123Z))
	fmt.Fprintf(&buf, "MIME-Version: 1.0\r\n")
	fmt.Fprintf(&buf, "Content-Type: multipart/mixed; boundary=%q\r\n\r\n", boundary)

	// Plain-text part
	fmt.Fprintf(&buf, "--%s\r\n", boundary)
	buf.WriteString("Content-Type: text/plain; charset=utf-8\r\n")
	buf.WriteString("Content-Transfer-Encoding: 7bit\r\n\r\n")
	buf.WriteString(strings.ReplaceAll(bodyText, "\n", "\r\n"))
	buf.WriteString("\r\n\r\n")

	// EPUB attachment part (76-char RFC 2045 base64 lines)
	fmt.Fprintf(&buf, "--%s\r\n", boundary)
	fmt.Fprintf(&buf, "Content-Type: application/epub+zip; name=%q\r\n", fname)
	buf.WriteString("Content-Transfer-Encoding: base64\r\n")
	fmt.Fprintf(&buf, "Content-Disposition: attachment; filename=%q\r\n\r\n", fname)

	encoded := base64.StdEncoding.EncodeToString(epubBytes)
	for i := 0; i < len(encoded); i += 76 {
		end := i + 76
		if end > len(encoded) {
			end = len(encoded)
		}
		buf.WriteString(encoded[i:end])
		buf.WriteString("\r\n")
	}
	fmt.Fprintf(&buf, "--%s--\r\n", boundary)
	return buf.Bytes(), nil
}

func isLoopbackHost(host string) bool {
	h := strings.ToLower(strings.TrimSpace(host))
	if h == "localhost" || h == "127.0.0.1" || h == "::1" {
		return true
	}
	if ip := net.ParseIP(h); ip != nil && ip.IsLoopback() {
		return true
	}
	return false
}

// SendEmail sends an EPUB file over SMTP/TLS to an e-reader address (e.g. @kindle.com or @pbsync.com).
func SendEmail(cfg config.EmailDeliveryConfig, epubPath, issueDate, title, passwordOverride string) (EmailReceipt, error) {
	host := strings.TrimSpace(cfg.SMTPHost)
	if host == "" {
		return EmailReceipt{}, errors.New("delivery.email.smtp_host is required")
	}
	port := cfg.SMTPPort
	if port <= 0 {
		port = 587
	}
	if port > 65535 {
		return EmailReceipt{}, fmt.Errorf("invalid smtp_port: %d", port)
	}
	fromAddr, err := validateAddress(cfg.From, "from")
	if err != nil {
		return EmailReceipt{}, err
	}
	toAddr, err := validateAddress(cfg.To, "to")
	if err != nil {
		return EmailReceipt{}, err
	}

	epubBytes, err := os.ReadFile(epubPath)
	if err != nil {
		return EmailReceipt{}, fmt.Errorf("read EPUB for email delivery: %w", err)
	}
	if issueDate == "" {
		issueDate = time.Now().UTC().Format("2006-01-02")
	}
	if strings.TrimSpace(title) == "" {
		title = "agu"
	}
	filename := fmt.Sprintf("agu-%s.epub", issueDate)
	subject := fmt.Sprintf("%s — %s", title, epub.FormatDisplayDate(issueDate))
	body := fmt.Sprintf("Your %s morning edition for %s is attached.", title, epub.FormatDisplayDate(issueDate))

	msg, err := BuildMIMEMessage(fromAddr, toAddr, subject, body, filename, epubBytes)
	if err != nil {
		return EmailReceipt{}, err
	}

	password := passwordOverride
	if password == "" {
		envName := strings.TrimSpace(cfg.PasswordEnv)
		if envName == "" {
			envName = "AGU_SMTP_PASSWORD"
		}
		password = os.Getenv(envName)
	}
	username := strings.TrimSpace(cfg.Username)
	if username != "" && password == "" && !isLoopbackHost(host) {
		envName := strings.TrimSpace(cfg.PasswordEnv)
		if envName == "" {
			envName = "AGU_SMTP_PASSWORD"
		}
		return EmailReceipt{}, fmt.Errorf("SMTP password not set in environment variable %s", envName)
	}

	addr := net.JoinHostPort(host, fmt.Sprintf("%d", port))
	dialer := &net.Dialer{Timeout: 20 * time.Second}
	tlsCfg := &tls.Config{ServerName: host, MinVersion: tls.VersionTLS12}

	var client *smtp.Client
	if port == 465 {
		conn, err := tls.DialWithDialer(dialer, "tcp", addr, tlsCfg)
		if err != nil {
			return EmailReceipt{}, fmt.Errorf("SMTP TLS connect failed: %s", redactPassword(err.Error(), password))
		}
		_ = conn.SetDeadline(time.Now().Add(45 * time.Second))
		client, err = smtp.NewClient(conn, host)
		if err != nil {
			_ = conn.Close()
			return EmailReceipt{}, fmt.Errorf("SMTP handshake failed: %s", redactPassword(err.Error(), password))
		}
	} else {
		conn, err := dialer.Dial("tcp", addr)
		if err != nil {
			return EmailReceipt{}, fmt.Errorf("SMTP connect failed: %s", redactPassword(err.Error(), password))
		}
		_ = conn.SetDeadline(time.Now().Add(45 * time.Second))
		client, err = smtp.NewClient(conn, host)
		if err != nil {
			_ = conn.Close()
			return EmailReceipt{}, fmt.Errorf("SMTP handshake failed: %s", redactPassword(err.Error(), password))
		}
		if ok, _ := client.Extension("STARTTLS"); ok {
			if err := client.StartTLS(tlsCfg); err != nil {
				_ = client.Close()
				return EmailReceipt{}, fmt.Errorf("SMTP STARTTLS failed: %s", redactPassword(err.Error(), password))
			}
		} else if !isLoopbackHost(host) {
			_ = client.Close()
			return EmailReceipt{}, errors.New("SMTP server does not support STARTTLS (refusing unencrypted send)")
		}
	}
	defer func() { _ = client.Close() }()

	if username != "" || password != "" {
		auth := smtp.PlainAuth("", username, password, host)
		if err := client.Auth(auth); err != nil {
			return EmailReceipt{}, fmt.Errorf("SMTP authentication failed: %s", redactPassword(err.Error(), password))
		}
	}
	if err := client.Mail(fromAddr); err != nil {
		return EmailReceipt{}, fmt.Errorf("SMTP MAIL FROM failed: %s", redactPassword(err.Error(), password))
	}
	if err := client.Rcpt(toAddr); err != nil {
		return EmailReceipt{}, fmt.Errorf("SMTP RCPT TO failed: %s", redactPassword(err.Error(), password))
	}
	wc, err := client.Data()
	if err != nil {
		return EmailReceipt{}, fmt.Errorf("SMTP DATA failed: %s", redactPassword(err.Error(), password))
	}
	if _, err := wc.Write(msg); err != nil {
		_ = wc.Close()
		return EmailReceipt{}, fmt.Errorf("SMTP write failed: %s", redactPassword(err.Error(), password))
	}
	if err := wc.Close(); err != nil {
		return EmailReceipt{}, fmt.Errorf("SMTP finalize failed: %s", redactPassword(err.Error(), password))
	}
	_ = client.Quit()

	return EmailReceipt{
		Sent:      true,
		To:        toAddr,
		SMTPHost:  host,
		SMTPPort:  port,
		Filename:  filename,
		SizeBytes: len(epubBytes),
		IssueDate: issueDate,
	}, nil
}

func redactPassword(s, secret string) string {
	out := kobo.RedactSecrets(s)
	if secret != "" {
		out = strings.ReplaceAll(out, secret, "[REDACTED]")
	}
	return out
}

// ExportToFolder atomically copies the EPUB into a synced folder (Syncthing, Dropbox,
// Nextcloud, BooxDrop, or a mounted microSD/USB e-reader directory) as both
// agu-YYYY-MM-DD.epub and agu-latest.epub, with optional rolling retention.
func ExportToFolder(cfg config.FolderDeliveryConfig, epubPath, issueDate string) (FolderReceipt, error) {
	dir := strings.TrimSpace(cfg.Path)
	if dir == "" {
		return FolderReceipt{}, errors.New("delivery.folder.path is required")
	}
	absDir, err := filepath.Abs(dir)
	if err != nil {
		return FolderReceipt{}, err
	}
	data, err := os.ReadFile(epubPath)
	if err != nil {
		return FolderReceipt{}, err
	}
	if err := os.MkdirAll(absDir, 0o755); err != nil {
		return FolderReceipt{}, err
	}
	if issueDate == "" {
		issueDate = time.Now().UTC().Format("2006-01-02")
	}
	datedName := fmt.Sprintf("agu-%s.epub", issueDate)
	datedPath := filepath.Join(absDir, datedName)
	latestPath := filepath.Join(absDir, "agu-latest.epub")

	if err := config.AtomicWriteFile(datedPath, data, 0o644); err != nil {
		return FolderReceipt{}, err
	}
	if err := config.AtomicWriteFile(latestPath, data, 0o644); err != nil {
		return FolderReceipt{}, err
	}

	var pruned []string
	if cfg.KeepLatest > 0 {
		entries, err := os.ReadDir(absDir)
		if err == nil {
			var dated []string
			for _, e := range entries {
				if !e.IsDir() && exportedEPUBRE.MatchString(e.Name()) {
					dated = append(dated, e.Name())
				}
			}
			sort.Sort(sort.Reverse(sort.StringSlice(dated)))
			for i := cfg.KeepLatest; i < len(dated); i++ {
				if os.Remove(filepath.Join(absDir, dated[i])) == nil {
					pruned = append(pruned, dated[i])
				}
			}
		}
	}

	return FolderReceipt{
		Exported:    true,
		Folder:      absDir,
		EditionFile: datedPath,
		LatestFile:  latestPath,
		SizeBytes:   len(data),
		Pruned:      pruned,
	}, nil
}

// VerifyOPDS fetches and validates an OPDS 1.2 Atom catalog URL (used by KOReader,
// PocketBook, Boox, and mobile readers) without leaking bearer tokens.
func VerifyOPDS(ctx context.Context, opdsURL string) OPDSCheckResult {
	start := time.Now()
	client := &http.Client{Timeout: 12 * time.Second}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, opdsURL, nil)
	if err != nil {
		return OPDSCheckResult{OK: false, Detail: kobo.RedactSecrets(err.Error())}
	}
	req.Header.Set("Accept", "application/atom+xml, application/xml")
	resp, err := client.Do(req)
	if err != nil {
		return OPDSCheckResult{OK: false, Detail: kobo.RedactSecrets(err.Error())}
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(resp.Body, 2*1024*1024))
	ms := time.Since(start).Milliseconds()
	if err != nil {
		return OPDSCheckResult{OK: false, StatusCode: resp.StatusCode, LatencyMS: ms, Detail: kobo.RedactSecrets(err.Error())}
	}
	if resp.StatusCode != 200 {
		return OPDSCheckResult{
			OK:         false,
			StatusCode: resp.StatusCode,
			LatencyMS:  ms,
			Detail:     fmt.Sprintf("OPDS endpoint returned HTTP %d", resp.StatusCode),
		}
	}
	var feed struct {
		XMLName xml.Name `xml:"feed"`
		Title   string   `xml:"title"`
		Entries []struct {
			Title string `xml:"title"`
			Links []struct {
				Rel  string `xml:"rel,attr"`
				Type string `xml:"type,attr"`
				Href string `xml:"href,attr"`
			} `xml:"link"`
		} `xml:"entry"`
	}
	if err := xml.Unmarshal(raw, &feed); err != nil || feed.XMLName.Local != "feed" {
		return OPDSCheckResult{
			OK:         false,
			StatusCode: resp.StatusCode,
			LatencyMS:  ms,
			Detail:     "response is not a valid OPDS 1.2 Atom <feed>",
		}
	}
	return OPDSCheckResult{
		OK:         true,
		StatusCode: 200,
		Title:      strings.TrimSpace(feed.Title),
		EntryCount: len(feed.Entries),
		LatencyMS:  ms,
		Detail:     fmt.Sprintf("valid OPDS 1.2 catalog (%d edition(s), %d ms)", len(feed.Entries), ms),
	}
}
