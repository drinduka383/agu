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

func TestCleanToXHTMLStripsWidgetsAndRepeatedGalleryBlocks(t *testing.T) {
	raw := `<p>Opening paragraph about winter electricity imports.</p>
<div class="videojs-wrapper"><div class="c-vjs-overlay"><div role="tooltip">Embed code copied</div></div></div>
<div class="fredContent__slider"><div class="swipe-slide"><p>Slide duplicate text</p></div></div>
<span class="sr-only">Show more</span>
<div role="dialog"><p>Share this video</p></div>
<p>Repeated gallery caption introducing the winter power grid outage schedule in detail.</p>
<p>Repeated gallery caption introducing the winter power grid outage schedule in detail.</p>
<p>Repeated gallery caption introducing the winter power grid outage schedule in detail.</p>
<p>Show more Show less</p>
<p>Show more Show less</p>
<p>Show more Show less</p>
<blockquote><p>Protected refrain line.</p><p>Protected refrain line.</p><p>Protected refrain line.</p></blockquote>
<p>Closing editorial analysis paragraph.</p>`

	cleaned := CleanToXHTML(raw, "https://example.org/energy")
	for _, unwanted := range []string{"Embed code copied", "Slide duplicate text", "Share this video", "Show more Show less"} {
		if strings.Contains(cleaned, unwanted) {
			t.Fatalf("expected widget/chrome %q stripped, got:\n%s", unwanted, cleaned)
		}
	}
	if strings.Count(cleaned, "Repeated gallery caption introducing") != 1 {
		t.Fatalf("expected repeated gallery caption collapsed to 1 copy, got:\n%s", cleaned)
	}
	if strings.Count(cleaned, "Protected refrain line.") != 3 {
		t.Fatalf("expected blockquote content preserved untouched, got:\n%s", cleaned)
	}
	if !strings.Contains(cleaned, "Opening paragraph") || !strings.Contains(cleaned, "Closing editorial analysis") {
		t.Fatalf("expected core article prose preserved, got:\n%s", cleaned)
	}
	if err := xml.Unmarshal([]byte("<div>"+cleaned+"</div>"), new(any)); err != nil {
		t.Fatalf("output is not valid XML 1.0: %v\n%s", err, cleaned)
	}
}
