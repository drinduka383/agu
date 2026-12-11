package netguard

import "testing"

func TestSSRFGuards(t *testing.T) {
	blocked := []string{
		"http://127.0.0.1/feed.xml",
		"http://127.1/feed.xml",
		"http://0x7f000001/feed.xml",
		"http://2130706433/feed.xml",
		"http://0177.0.0.1/feed.xml",
		"http://localhost/feed.xml",
		"http://pi.local/feed.xml",
		"http://10.0.0.1/feed.xml",
		"http://192.168.1.5/feed.xml",
		"http://100.64.0.1/feed.xml",
		"http://169.254.169.254/latest/meta-data/",
		"http://[::1]/feed.xml",
		"http://[::ffff:127.0.0.1]/feed.xml",
		"http://[64:ff9b::10.0.0.1]/feed.xml",
		"ftp://example.org/file",
		"https://user:pass@example.org/feed.xml",
	}
	for _, u := range blocked {
		if _, err := ValidatePublicURL(u, false, false); err == nil {
			t.Errorf("expected SSRF rejection for %s", u)
		}
	}
	allowed := []string{
		"https://feeds.bbci.co.uk/news/world/rss.xml",
		"https://93.184.216.34/feed.xml",
	}
	for _, u := range allowed {
		if _, err := ValidatePublicURL(u, false, false); err != nil {
			t.Errorf("expected public URL %s to pass, got %v", u, err)
		}
	}
}
