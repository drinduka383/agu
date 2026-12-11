package deliver

import (
	"bufio"
	"bytes"
	"context"
	"encoding/base64"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/drinduka383/agu/internal/config"
)

func TestBuildMIMEMessageAndHeaderGuard(t *testing.T) {
	payload := []byte("PK\x03\x04fake-epub-content-for-test")
	msg, err := BuildMIMEMessage(
		"sender@example.com",
		"reader@kindle.com",
		"agu — 11 December 2026",
		"Morning edition attached.",
		"agu-2026-12-11.epub",
		payload,
	)
	if err != nil {
		t.Fatalf("BuildMIMEMessage failed: %v", err)
	}
	s := string(msg)
	if !strings.Contains(s, "From: sender@example.com\r\n") || !strings.Contains(s, "To: reader@kindle.com\r\n") {
		t.Fatalf("missing From/To headers:\n%s", s)
	}
	if !strings.Contains(s, "Content-Type: application/epub+zip; name=\"agu-2026-12-11.epub\"") {
		t.Fatalf("missing EPUB MIME attachment header")
	}
	b64 := base64.StdEncoding.EncodeToString(payload)
	if !strings.Contains(s, b64) {
		t.Fatalf("expected base64 payload in MIME body")
	}

	if _, err := BuildMIMEMessage("sender@example.com", "bad\r\nBcc: evil@x.com", "subj", "body", "a.epub", payload); err == nil {
		t.Fatal("expected CRLF header injection to be rejected")
	}
}

func TestSendEmailMockSMTP(t *testing.T) {
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("listen: %v", err)
	}
	defer ln.Close()

	var received bytes.Buffer
	done := make(chan struct{})
	go func() {
		defer close(done)
		conn, err := ln.Accept()
		if err != nil {
			return
		}
		defer conn.Close()
		rw := bufio.NewReadWriter(bufio.NewReader(conn), bufio.NewWriter(conn))
		write := func(line string) {
			_, _ = rw.WriteString(line + "\r\n")
			_ = rw.Flush()
		}
		write("220 localhost ESMTP test")
		inData := false
		for {
			line, err := rw.ReadString('\n')
			if err != nil {
				return
			}
			trimmed := strings.TrimRight(line, "\r\n")
			if inData {
				if trimmed == "." {
					inData = false
					write("250 OK queued")
					continue
				}
				received.WriteString(line)
				continue
			}
			upper := strings.ToUpper(trimmed)
			switch {
			case strings.HasPrefix(upper, "EHLO"), strings.HasPrefix(upper, "HELO"):
				write("250-localhost")
				write("250 OK")
			case strings.HasPrefix(upper, "MAIL FROM:"):
				write("250 OK")
			case strings.HasPrefix(upper, "RCPT TO:"):
				write("250 OK")
			case upper == "DATA":
				inData = true
				write("354 End data with <CR><LF>.<CR><LF>")
			case upper == "QUIT":
				write("221 Bye")
				return
			default:
				write("250 OK")
			}
		}
	}()

	tmp := t.TempDir()
	epubPath := filepath.Join(tmp, "agu-2026-12-11.epub")
	if err := os.WriteFile(epubPath, []byte("PK\x03\x04test-epub"), 0o644); err != nil {
		t.Fatal(err)
	}
	_, portStr, _ := net.SplitHostPort(ln.Addr().String())
	var port int
	for _, c := range portStr {
		port = port*10 + int(c-'0')
	}

	rec, err := SendEmail(config.EmailDeliveryConfig{
		Enabled:  true,
		SMTPHost: "127.0.0.1",
		SMTPPort: port,
		From:     "agu@example.com",
		To:       "reader@pbsync.com",
	}, epubPath, "2026-12-11", "agu", "")
	if err != nil {
		t.Fatalf("SendEmail failed: %v", err)
	}
	<-done
	if !rec.Sent || rec.To != "reader@pbsync.com" || rec.Filename != "agu-2026-12-11.epub" {
		t.Fatalf("unexpected receipt: %+v", rec)
	}
	if !strings.Contains(received.String(), "application/epub+zip") {
		t.Fatalf("expected MIME EPUB attachment in SMTP payload")
	}
}

func TestExportToFolderAndPrune(t *testing.T) {
	tmp := t.TempDir()
	outDir := filepath.Join(tmp, "sync-folder")
	src := filepath.Join(tmp, "edition.epub")
	if err := os.WriteFile(src, []byte("epub-v1"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(outDir, 0o755); err != nil {
		t.Fatal(err)
	}
	// Pre-populate 2 older issues + 1 unrelated book that must never be touched
	_ = os.WriteFile(filepath.Join(outDir, "agu-2026-12-08.epub"), []byte("old1"), 0o644)
	_ = os.WriteFile(filepath.Join(outDir, "agu-2026-12-09.epub"), []byte("old2"), 0o644)
	_ = os.WriteFile(filepath.Join(outDir, "my-novel.epub"), []byte("keep-me"), 0o644)

	rec, err := ExportToFolder(config.FolderDeliveryConfig{
		Enabled:    true,
		Path:       outDir,
		KeepLatest: 2,
	}, src, "2026-12-11")
	if err != nil {
		t.Fatalf("ExportToFolder failed: %v", err)
	}
	if !rec.Exported || len(rec.Pruned) != 1 || rec.Pruned[0] != "agu-2026-12-08.epub" {
		t.Fatalf("unexpected export receipt: %+v", rec)
	}
	if _, err := os.Stat(filepath.Join(outDir, "agu-latest.epub")); err != nil {
		t.Fatalf("agu-latest.epub missing: %v", err)
	}
	if _, err := os.Stat(filepath.Join(outDir, "my-novel.epub")); err != nil {
		t.Fatalf("unrelated book was removed: %v", err)
	}
}

func TestVerifyOPDS(t *testing.T) {
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/atom+xml;profile=opds-catalog;kind=acquisition;charset=utf-8")
		_, _ = w.Write([]byte(`<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom"><title>agu</title><entry><title>11 December 2026</title></entry></feed>`))
	}))
	defer ts.Close()

	res := VerifyOPDS(context.Background(), ts.URL+"/shelf/secret123/opds.xml")
	if !res.OK || res.EntryCount != 1 || res.Title != "agu" {
		t.Fatalf("unexpected OPDS check result: %+v", res)
	}
}
