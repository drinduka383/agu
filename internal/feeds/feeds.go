package feeds

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	stdhtml "html"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/mmcdole/gofeed"

	"github.com/drinduka383/agu/internal/config"
	"github.com/drinduka383/agu/internal/images"
	"github.com/drinduka383/agu/internal/model"
	"github.com/drinduka383/agu/internal/netguard"
	"github.com/drinduka383/agu/internal/text"
)

// SourceState caches conditional GET headers and raw feed bytes per feed ID.
type SourceState struct {
	URL          string
	ETag         string
	LastModified string
	Body         []byte
}

// FeedResult represents the outcome of fetching and parsing one RSS/Atom feed.
type FeedResult struct {
	Feed         config.FeedConfig
	Items        []model.Item
	ETag         string
	LastModified string
	Body         []byte
	NotModified  bool
	Error        string
}

// FetchFeeds fetches all configured feeds concurrently with bounded concurrency
// and conditional GET support.
func FetchFeeds(
	ctx context.Context,
	client *http.Client,
	feedList []config.FeedConfig,
	states map[string]SourceState,
	ed config.EditionSettings,
	now time.Time,
) []FeedResult {
	results := make([]FeedResult, len(feedList))
	if len(feedList) == 0 {
		return results
	}
	conc := ed.Concurrency
	if conc <= 0 {
		conc = 6
	}
	sem := make(chan struct{}, conc)
	var wg sync.WaitGroup
	for i, f := range feedList {
		wg.Add(1)
		var st *SourceState
		if s, ok := states[f.ID]; ok {
			sc := s
			st = &sc
		}
		go func(idx int, fc config.FeedConfig, state *SourceState) {
			defer wg.Done()
			select {
			case sem <- struct{}{}:
				defer func() { <-sem }()
			case <-ctx.Done():
				results[idx] = FeedResult{Feed: fc, Error: ctx.Err().Error()}
				return
			}
			results[idx] = fetchOneFeed(ctx, client, fc, state, ed, now)
		}(i, f, st)
	}
	wg.Wait()
	return results
}

func fetchOneFeed(
	ctx context.Context,
	client *http.Client,
	feed config.FeedConfig,
	state *SourceState,
	ed config.EditionSettings,
	now time.Time,
) FeedResult {
	if state != nil && state.URL != feed.URL {
		state = nil
	}
	headers := map[string]string{
		"User-Agent": "agu/0.1 (+local personal reader)",
	}
	if state != nil && state.ETag != "" {
		headers["If-None-Match"] = state.ETag
	}
	if state != nil && state.LastModified != "" {
		headers["If-Modified-Since"] = state.LastModified
	}
	body, respHdr, status, err := netguard.FetchBytes(ctx, client, feed.URL, netguard.FetchOptions{
		MaxBytes:        ed.MaxResponseBytes,
		FollowRedirects: true,
		Headers:         headers,
	})
	if err != nil {
		return FeedResult{Feed: feed, Error: netguard.SafeError(err)}
	}
	notModified := status == http.StatusNotModified
	if notModified {
		if state != nil && len(state.Body) > 0 {
			body = state.Body
		} else {
			body, respHdr, status, err = netguard.FetchBytes(ctx, client, feed.URL, netguard.FetchOptions{
				MaxBytes:        ed.MaxResponseBytes,
				FollowRedirects: true,
				UserAgent:       "agu/0.1 (+local personal reader)",
			})
			if err != nil {
				return FeedResult{Feed: feed, Error: netguard.SafeError(err)}
			}
			notModified = status == http.StatusNotModified
		}
	}
	items, err := ParseFeedBytes(feed, body, now)
	if err != nil {
		return FeedResult{Feed: feed, Error: netguard.SafeError(err)}
	}
	etag := respHdr.Get("ETag")
	if etag == "" && state != nil {
		etag = state.ETag
	}
	lastMod := respHdr.Get("Last-Modified")
	if lastMod == "" && state != nil {
		lastMod = state.LastModified
	}
	return FeedResult{
		Feed:         feed,
		Items:        items,
		ETag:         etag,
		LastModified: lastMod,
		Body:         body,
		NotModified:  notModified,
	}
}

// ParseFeedBytes parses raw RSS/Atom/JSON Feed bytes into canonical model.Items.
func ParseFeedBytes(feed config.FeedConfig, body []byte, now time.Time) ([]model.Item, error) {
	if len(bytes.TrimSpace(body)) == 0 {
		return nil, errors.New("empty feed response")
	}
	fp := gofeed.NewParser()
	parsed, err := fp.Parse(bytes.NewReader(body))
	if err != nil {
		return nil, fmt.Errorf("feed parse failed: %w", err)
	}
	items := make([]model.Item, 0, len(parsed.Items))
	for _, entry := range parsed.Items {
		it, err := entryToItem(feed, entry, now)
		if err != nil {
			continue
		}
		items = append(items, it)
	}
	return items, nil
}

func entryToItem(feed config.FeedConfig, entry *gofeed.Item, now time.Time) (model.Item, error) {
	var canonicalURL string
	if raw := strings.TrimSpace(entry.Link); raw != "" {
		u, err := NormalizeURL(raw)
		if err != nil {
			return model.Item{}, err
		}
		canonicalURL = u
	}
	sourceItemID := strings.TrimSpace(entry.GUID)
	var published *time.Time
	if entry.PublishedParsed != nil {
		t := entry.PublishedParsed.UTC()
		published = &t
	} else if entry.UpdatedParsed != nil {
		t := entry.UpdatedParsed.UTC()
		published = &t
	}
	title := plainText(entry.Title)
	if title == "" {
		title = "Untitled"
	}
	author := ""
	if entry.Author != nil && strings.TrimSpace(entry.Author.Name) != "" {
		author = plainText(entry.Author.Name)
	} else if len(entry.Authors) > 0 && entry.Authors[0] != nil {
		author = plainText(entry.Authors[0].Name)
	}
	rawContent := strings.TrimSpace(entry.Content)
	summary := strings.TrimSpace(entry.Description)
	sourceHTML := rawContent
	if sourceHTML == "" {
		sourceHTML = summary
	}
	bodyXHTML := CleanToXHTML(sourceHTML, canonicalURL)
	img := selectFeedImage(entry, canonicalURL, feed.URL, feed.TrustedImageHosts)
	if img == nil {
		img = images.SelectImage(sourceHTML, canonicalURL, feed.URL, feed.TrustedImageHosts)
	}
	return model.Item{
		Key:                     ItemKey(feed.ID, sourceItemID, canonicalURL, title, published),
		SourceID:                feed.ID,
		SourceName:              feed.Name,
		SourcePriority:          feed.Priority,
		SourceItemID:            sourceItemID,
		CanonicalURL:            canonicalURL,
		Title:                   title,
		Author:                  author,
		PublishedAt:             published,
		FirstSeenAt:             now.UTC(),
		BodyXHTML:               bodyXHTML,
		HasFullFeedContent:      rawContent != "",
		EstimatedReadingMinutes: text.EstimateReadingMinutes(bodyXHTML, 200, 450),
		Image:                   img,
		Section:                 feed.Section,
		Language:                feed.Language,
	}, nil
}

// NormalizeURL canonicalizes an article HTTP(S) URL, stripping default ports and fragments.
func NormalizeURL(raw string) (string, error) {
	u, err := url.Parse(strings.TrimSpace(raw))
	if err != nil {
		return "", err
	}
	scheme := strings.ToLower(u.Scheme)
	host := strings.ToLower(u.Hostname())
	if (scheme != "http" && scheme != "https") || host == "" {
		return "", errors.New("article URL must use http or https and include a host")
	}
	port := u.Port()
	if strings.Contains(host, ":") {
		host = "[" + host + "]"
	}
	if port != "" && !((scheme == "http" && port == "80") || (scheme == "https" && port == "443")) {
		host = host + ":" + port
	}
	path := u.EscapedPath()
	if path == "" {
		path = "/"
	}
	out := &url.URL{
		Scheme:   scheme,
		Host:     host,
		RawPath:  path,
		Path:     path,
		RawQuery: u.RawQuery,
	}
	// Preserve pre-escaped path cleanly
	if unesc, err := url.PathUnescape(path); err == nil {
		out.Path = unesc
	}
	return out.String(), nil
}

// ItemKey computes the exact SHA-256 identity key used across SQLite state and snapshots.
func ItemKey(sourceID, sourceItemID, canonicalURL, title string, publishedAt *time.Time) string {
	var identity string
	switch {
	case strings.TrimSpace(sourceItemID) != "":
		identity = "guid\x00" + sourceID + "\x00" + strings.TrimSpace(sourceItemID)
	case canonicalURL != "":
		identity = "url\x00" + canonicalURL
	default:
		day := "undated"
		if publishedAt != nil {
			day = publishedAt.UTC().Format("2006-01-02")
		}
		normTitle := strings.Join(strings.Fields(strings.ToLower(title)), " ")
		identity = "fallback\x00" + sourceID + "\x00" + day + "\x00" + normTitle
	}
	sum := sha256.Sum256([]byte(identity))
	return hex.EncodeToString(sum[:])
}

func selectFeedImage(entry *gofeed.Item, articleURL, feedURL string, trustedHosts []string) *model.ArticleImage {
	if articleURL == "" || entry == nil {
		return nil
	}
	supported := map[string]bool{
		"image/jpeg": true, "image/jpg": true, "image/png": true, "image/webp": true,
	}
	checkSize := func(wStr, hStr string) bool {
		w, errW := strconv.Atoi(strings.TrimSpace(wStr))
		h, errH := strconv.Atoi(strings.TrimSpace(hStr))
		if errW != nil || errH != nil {
			return true
		}
		if w <= 0 || h <= 0 {
			return false
		}
		mn, mx := w, h
		if h < mn {
			mn, mx = h, w
		}
		return mn >= 240 && float64(mx)/float64(mn) <= 3.5
	}

	var title, desc, credit string
	if mediaExt, ok := entry.Extensions["media"]; ok {
		if ts := mediaExt["title"]; len(ts) > 0 {
			title = strings.Join(strings.Fields(ts[0].Value), " ")
		}
		if ds := mediaExt["description"]; len(ds) > 0 {
			desc = strings.Join(strings.Fields(ds[0].Value), " ")
		}
		if cs := mediaExt["credit"]; len(cs) > 0 {
			credit = strings.Join(strings.Fields(cs[0].Value), " ")
		}
	}
	caption := desc
	if caption == "" {
		caption = title
	}
	if credit != "" && !strings.Contains(strings.ToLower(caption), strings.ToLower(credit)) {
		caption = strings.TrimSpace(caption + "\nCredit: " + credit)
	}
	alt := title
	if alt == "" && desc != "" {
		alt = strings.Split(desc, "\n")[0]
	}

	tryCandidate := func(src, mime, medium, wStr, hStr string) *model.ArticleImage {
		if src == "" {
			return nil
		}
		u := images.TrustedImageURL(src, articleURL, feedURL, trustedHosts)
		if u == "" {
			return nil
		}
		mime = strings.ToLower(strings.TrimSpace(strings.Split(mime, ";")[0]))
		if mime != "" && !supported[mime] {
			return nil
		}
		medium = strings.ToLower(strings.TrimSpace(medium))
		if medium != "" && medium != "image" {
			return nil
		}
		if !checkSize(wStr, hStr) {
			return nil
		}
		return &model.ArticleImage{SourceURL: u, Alt: alt, Caption: caption}
	}

	if mediaExt, ok := entry.Extensions["media"]; ok {
		for _, tag := range []string{"content", "thumbnail"} {
			for _, ext := range mediaExt[tag] {
				if img := tryCandidate(ext.Attrs["url"], ext.Attrs["type"], ext.Attrs["medium"], ext.Attrs["width"], ext.Attrs["height"]); img != nil {
					return img
				}
			}
		}
	}
	for _, enc := range entry.Enclosures {
		if enc == nil {
			continue
		}
		if img := tryCandidate(enc.URL, enc.Type, "", "", ""); img != nil {
			return img
		}
	}
	if entry.Image != nil {
		if img := tryCandidate(entry.Image.URL, "", "image", "", ""); img != nil {
			return img
		}
	}
	return nil
}

func plainText(s string) string {
	return strings.Join(strings.Fields(stdhtml.UnescapeString(tagStripRE.ReplaceAllString(s, " "))), " ")
}
