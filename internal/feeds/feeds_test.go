package feeds

import (
	"encoding/xml"
	"strings"
	"testing"
	"time"

	"github.com/drinduka383/agu/internal/config"
)

func TestCleanToXHTMLValidXMLAndBoilerplate(t *testing.T) {
	raw := `<h1>Headline</h1>
<p>First paragraph with <a href="https://example.org/ref">reference</a> and <script>alert(1)</script>clean prose.</p>
<pre>line 1<br>line 2 &amp; more</pre>
<p>Subscribe to our daily newsletter.</p>
<p>The post Example appeared first on <a href="https://a.example">A</a> and <a href="https://b.example">B</a>.</p>`
	cleaned := CleanToXHTML(raw, "https://example.org/story")
	if strings.Contains(cleaned, "script") || strings.Contains(cleaned, "newsletter") || strings.Contains(cleaned, "appeared first") {
		t.Fatalf("expected boilerplate and script stripped, got:\n%s", cleaned)
	}
	if !strings.Contains(cleaned, "<h3>Headline</h3>") {
		t.Fatalf("expected h1 shifted to h3, got:\n%s", cleaned)
	}
	if !strings.Contains(cleaned, "<pre><code>line 1\nline 2 &amp; more</code></pre>") {
		t.Fatalf("expected normalized pre/code block, got:\n%s", cleaned)
	}
	// Verify output parses cleanly as strict XML 1.0!
	wrapped := "<div>" + cleaned + "</div>"
	if err := xml.Unmarshal([]byte(wrapped), new(any)); err != nil {
		t.Fatalf("CleanToXHTML did not produce valid XML 1.0: %v\n%s", err, wrapped)
	}
}

func TestParseFeedBytesAndItemKey(t *testing.T) {
	rss := `<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/">
  <channel>
    <title>Test Wire</title>
    <link>https://example.org/</link>
    <item>
      <guid>story-42</guid>
      <title>Prishtina Transit Plan</title>
      <link>https://example.org/transit?a=1#frag</link>
      <pubDate>Thu, 10 Dec 2026 07:30:00 GMT</pubDate>
      <description>&lt;p&gt;New municipal buses start service Monday.&lt;/p&gt;</description>
      <media:content url="https://example.org/bus.jpg" type="image/jpeg" width="800" height="500"/>
    </item>
  </channel>
</rss>`
	feed := config.FeedConfig{
		ID:       "local-wire",
		Name:     "Test Wire",
		URL:      "https://example.org/feed.xml",
		Priority: 2,
		Section:  "Local",
		Language: "sq",
	}
	items, err := ParseFeedBytes(feed, []byte(rss), time.Date(2026, 12, 10, 8, 0, 0, 0, time.UTC))
	if err != nil {
		t.Fatalf("ParseFeedBytes failed: %v", err)
	}
	if len(items) != 1 {
		t.Fatalf("expected 1 item, got %d", len(items))
	}
	it := items[0]
	if it.CanonicalURL != "https://example.org/transit?a=1" {
		t.Fatalf("unexpected canonical URL: %q", it.CanonicalURL)
	}
	if it.Image == nil || it.Image.SourceURL != "https://example.org/bus.jpg" {
		t.Fatalf("expected media:content image, got %+v", it.Image)
	}
	if it.Key == "" || len(it.Key) != 64 {
		t.Fatalf("expected 64-char sha256 key, got %q", it.Key)
	}
}
