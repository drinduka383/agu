package kobo

import (
	"bytes"
	"container/list"
	"crypto/subtle"
	"encoding/json"
	"fmt"
	stdhtml "html"
	"io"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/google/uuid"

	"github.com/drinduka383/agu/internal/epub"
)

const (
	defaultKoboStoreOrigin = "https://storeapi.kobo.com"
	defaultKoboCDNOrigin   = "https://cdn.kobo.com"
	dummyCategoryID        = "00000000-0000-0000-0000-000000000001"
	maxReqBodyBytes        = 2_000_000
)

var (
	downloadRouteRE  = regexp.MustCompile(`^/v1/download/([0-9a-f-]+?)(\.kepub\.epub|\.epub)?$`)
	metadataRouteRE  = regexp.MustCompile(`^/v1/library/([^/]+)/metadata$`)
	stateRouteRE     = regexp.MustCompile(`^/v1/library/([^/]+)/state$`)
	deleteBookRE     = regexp.MustCompile(`^/v1/library/([^/]+)$`)
	thumbRouteRE     = regexp.MustCompile(`^/v1/books/([^/]+)/thumbnail/(\d+)/(\d+)/(.+/image\.jpg)$`)
	tagItemsRouteRE  = regexp.MustCompile(`(?i)^/v1/library/tags/([^/]+)/items(/delete)?$`)
	deleteTagRouteRE = regexp.MustCompile(`(?i)^/v1/library/tags/([^/]+)$`)
)

var (
	forwardReqHeaders = map[string]bool{
		"authorization": true, "user-agent": true, "accept": true, "accept-language": true, "content-type": true,
	}
	hopByHopHeaders = map[string]bool{
		"connection": true, "keep-alive": true, "proxy-authenticate": true, "proxy-authorization": true,
		"te": true, "trailers": true, "transfer-encoding": true, "upgrade": true,
		"content-encoding": true, "content-length": true,
	}
)

func fallbackResources() map[string]any {
	return map[string]any{
		"account_page":               "https://www.kobo.com/account/settings",
		"add_device":                 defaultKoboStoreOrigin + "/v1/user/add-device",
		"add_entitlement":            defaultKoboStoreOrigin + "/v1/library/{RevisionIds}",
		"affiliaterequest":           defaultKoboStoreOrigin + "/v1/affiliate",
		"assets":                     defaultKoboStoreOrigin + "/v1/assets",
		"delete_entitlement":         defaultKoboStoreOrigin + "/v1/library/{Ids}",
		"delete_tag":                 defaultKoboStoreOrigin + "/v1/library/tags/{TagId}",
		"delete_tag_items":           defaultKoboStoreOrigin + "/v1/library/tags/{TagId}/items/delete",
		"device_auth":                defaultKoboStoreOrigin + "/v1/auth/device",
		"device_refresh":             defaultKoboStoreOrigin + "/v1/auth/refresh",
		"dictionary_host":            "https://ereaderfiles.kobo.com",
		"discovery_host":             "https://discovery.kobobooks.com",
		"eula_page":                  "https://www.kobo.com/termsofuse?style=onestore",
		"exchange_auth":              defaultKoboStoreOrigin + "/v1/auth/exchange",
		"get_download_keys":          defaultKoboStoreOrigin + "/v1/library/downloadkeys",
		"get_download_link":          defaultKoboStoreOrigin + "/v1/library/downloadlink",
		"get_tests_request":          defaultKoboStoreOrigin + "/v1/analytics/gettests",
		"help_page":                  "https://www.kobo.com/help",
		"image_host":                 "//cdn.kobo.com/book-images/",
		"image_url_quality_template": "https://cdn.kobo.com/book-images/{ImageId}/{Width}/{Height}/{Quality}/{IsGreyscale}/image.jpg",
		"image_url_template":         "https://cdn.kobo.com/book-images/{ImageId}/{Width}/{Height}/false/image.jpg",
		"library_book":               defaultKoboStoreOrigin + "/v1/user/library/books/{LibraryItemId}",
		"library_items":              defaultKoboStoreOrigin + "/v1/user/library",
		"library_metadata":           defaultKoboStoreOrigin + "/v1/library/{Ids}/metadata",
		"library_search":             defaultKoboStoreOrigin + "/v1/library/search",
		"library_sync":               defaultKoboStoreOrigin + "/v1/library/sync",
		"oauth_host":                 "https://oauth.kobo.com",
		"post_analytics_event":       defaultKoboStoreOrigin + "/v1/analytics/event",
		"privacy_page":               "https://www.kobo.com/privacypolicy?style=onestore",
		"reading_services_host":      "https://readingservices.kobo.com",
		"reading_state":              defaultKoboStoreOrigin + "/v1/library/{Ids}/state",
		"sign_in_page":               "https://auth.kobobooks.com/ActivateOnWeb",
		"store_home":                 "www.kobo.com/{region}/{language}",
		"store_host":                 "www.kobo.com",
		"tag_items":                  defaultKoboStoreOrigin + "/v1/library/tags/{TagId}/Items",
		"tags":                       defaultKoboStoreOrigin + "/v1/library/tags",
		"use_one_store":              "True",
		"user_profile":               defaultKoboStoreOrigin + "/v1/user/profile",
		"user_wishlist":              defaultKoboStoreOrigin + "/v1/user/wishlist",
		"userguide_host":             "https://ereaderfiles.kobo.com",
	}
}

// ServerOptions configures the Kobo Sync + OPDS + /shelf HTTP handler.
type ServerOptions struct {
	PublicURL       string
	ProxyStore      bool
	KoboStoreOrigin string
	KoboCDNOrigin   string
	CoverStyle      string
	KePub           bool
	LogWriter       io.Writer
}

type lruCache struct {
	mu      sync.Mutex
	maxSize int
	order   *list.List
	items   map[string]*list.Element
}

type lruEntry struct {
	key string
	val []byte
}

func newLRU(maxSize int) *lruCache {
	return &lruCache{maxSize: maxSize, order: list.New(), items: map[string]*list.Element{}}
}

func (c *lruCache) getOrCompute(key string, fn func() ([]byte, error)) ([]byte, error) {
	c.mu.Lock()
	if el, ok := c.items[key]; ok {
		c.order.MoveToFront(el)
		val := el.Value.(*lruEntry).val
		c.mu.Unlock()
		return val, nil
	}
	c.mu.Unlock()

	val, err := fn()
	if err != nil {
		return nil, err
	}
	c.mu.Lock()
	if el, ok := c.items[key]; ok {
		el.Value.(*lruEntry).val = val
		c.order.MoveToFront(el)
	} else {
		el := c.order.PushFront(&lruEntry{key: key, val: val})
		c.items[key] = el
		for c.order.Len() > c.maxSize {
			back := c.order.Back()
			if back == nil {
				break
			}
			c.order.Remove(back)
			delete(c.items, back.Value.(*lruEntry).key)
		}
	}
	c.mu.Unlock()
	return val, nil
}

// NewHandler creates the complete HTTP handler for Kobo Nickel Sync, /shelf, /opds.xml, and /ping.
func NewHandler(store *Store, opts ServerOptions) (http.Handler, error) {
	token, err := store.EnsureToken()
	if err != nil {
		return nil, err
	}
	fixedPublic := ""
	if strings.TrimSpace(opts.PublicURL) != "" {
		u, err := NormalizePublicURL(opts.PublicURL)
		if err != nil {
			return nil, err
		}
		fixedPublic = u
	}
	upstreamStore := strings.TrimRight(opts.KoboStoreOrigin, "/")
	if upstreamStore == "" {
		upstreamStore = defaultKoboStoreOrigin
	}
	upstreamCDN := strings.TrimRight(opts.KoboCDNOrigin, "/")
	if upstreamCDN == "" {
		upstreamCDN = defaultKoboCDNOrigin
	}
	coverStyle := opts.CoverStyle
	if coverStyle == "" {
		coverStyle = "aperture"
	}
	prefix := "/kobo/" + token
	coverCache := newLRU(48)
	kepubCache := newLRU(16)
	proxyClient := &http.Client{
		Timeout: 25 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error {
			return http.ErrUseLastResponse
		},
	}

	logEvent := func(event string, fields map[string]any) {
		if opts.LogWriter == nil {
			return
		}
		rec := map[string]any{"time": isoUTC(), "event": event}
		for k, v := range fields {
			rec[k] = v
		}
		raw, _ := json.Marshal(rec)
		_, _ = io.WriteString(opts.LogWriter, RedactSecrets(string(raw))+"\n")
	}

	safeEPUBPath := func(ed PublishedEdition) string {
		p, err := store.EPUBFile(ed)
		if err != nil {
			return ""
		}
		return p
	}

	cachedKePub := func(ed PublishedEdition) ([]byte, error) {
		return kepubCache.getOrCompute(ed.BookID+"|"+ed.SHA256, func() ([]byte, error) {
			p, err := store.EPUBFile(ed)
			if err != nil {
				return nil, err
			}
			raw, err := os.ReadFile(p)
			if err != nil {
				return nil, err
			}
			return epub.EPUBToKePubBytes(raw)
		})
	}

	cachedCover := func(ed PublishedEdition, w, h int) ([]byte, error) {
		key := fmt.Sprintf("%s|%s|%d|%d|%s", ed.BookID, ed.SHA256, w, h, coverStyle)
		return coverCache.getOrCompute(key, func() ([]byte, error) {
			shelfTitle := dedupeShelfTitle(ed.Title, ed.Author, ed.IssueDate)
			info := epub.ExtractCoverInfo(safeEPUBPath(ed), ed.IssueDate, shelfTitle, ed.Language)
			return epub.RenderCoverJPEG(info, w, h, coverStyle), nil
		})
	}

	metadataFor := func(ed PublishedEdition, koboBase string) map[string]any {
		shelfTitle := dedupeShelfTitle(ed.Title, ed.Author, ed.IssueDate)
		p := safeEPUBPath(ed)
		info := epub.ExtractCoverInfo(p, ed.IssueDate, shelfTitle, ed.Language)
		var dlEntry map[string]any
		if opts.KePub && p != "" {
			if kb, err := cachedKePub(ed); err == nil {
				dlEntry = map[string]any{
					"DrmType": "None", "Format": "KEPUB", "Platform": "Generic",
					"Size": len(kb), "Url": fmt.Sprintf("%s/v1/download/%s.kepub.epub", koboBase, ed.BookID),
				}
			}
		}
		if dlEntry == nil {
			dlEntry = map[string]any{
				"DrmType": "None", "Format": "EPUB3", "Platform": "Generic",
				"Size": ed.SizeBytes, "Url": fmt.Sprintf("%s/v1/download/%s.epub", koboBase, ed.BookID),
			}
		}
		return map[string]any{
			"Categories":             []string{dummyCategoryID},
			"ContributorRoles":       []map[string]any{{"Name": ed.Author}},
			"Contributors":           []string{ed.Author},
			"CoverImageId":           ed.BookID,
			"CrossRevisionId":        ed.BookID,
			"CurrentDisplayPrice":    map[string]any{"CurrencyCode": "USD", "TotalAmount": 0},
			"CurrentLoveDisplayPrice": map[string]any{"TotalAmount": 0},
			"Description":            epub.FormatDescription(info),
			"DownloadUrls":           []map[string]any{dlEntry},
			"EntitlementId":          ed.BookID,
			"ExternalIds":            []any{},
			"Genre":                  dummyCategoryID,
			"IsEligibleForKoboLove":  false,
			"IsInternetArchive":      false,
			"IsPreOrder":             false,
			"IsSocialEnabled":        false,
			"Language":               ed.Language,
			"PhoneticPronunciations": map[string]any{},
			"PublicationDate":        ed.IssueDate + "T00:00:00Z",
			"Publisher":              map[string]any{"Imprint": "", "Name": "agu"},
			"RevisionId":             ed.BookID,
			"Title":                  shelfTitle,
			"WorkId":                 ed.BookID,
		}
	}

	originOf := func(r *http.Request) string {
		if fixedPublic != "" {
			return fixedPublic
		}
		proto := strings.ToLower(strings.TrimSpace(strings.Split(r.Header.Get("X-Forwarded-Proto"), ",")[0]))
		if proto != "http" && proto != "https" {
			if r.TLS != nil {
				proto = "https"
			} else {
				proto = "http"
			}
		}
		hostHdr := strings.TrimSpace(strings.Split(r.Header.Get("X-Forwarded-Host"), ",")[0])
		if hostHdr == "" {
			hostHdr = strings.TrimSpace(r.Host)
		}
		if hostHdr == "" {
			return "http://127.0.0.1:8787"
		}
		return proto + "://" + hostHdr
	}

	writeBytes := func(w http.ResponseWriter, status int, body []byte, contentType string, extra map[string]string, headOnly bool) {
		w.Header().Set("Content-Type", contentType)
		w.Header().Set("Content-Length", strconv.Itoa(len(body)))
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("X-Content-Type-Options", "nosniff")
		for k, v := range extra {
			w.Header().Set(k, v)
		}
		w.WriteHeader(status)
		if !headOnly && len(body) > 0 {
			_, _ = w.Write(body)
		}
	}

	writeJSON := func(w http.ResponseWriter, status int, payload any, extra map[string]string, headOnly bool) {
		raw, _ := json.Marshal(payload)
		writeBytes(w, status, raw, "application/json; charset=utf-8", extra, headOnly)
	}

	proxyUpstream := func(r *http.Request, method, relPath, query string, body []byte, origin, rawKoboTok string) (*http.Response, []byte, error) {
		base := origin
		if base == "" {
			base = upstreamStore
		}
		target := base + relPath
		if query != "" {
			target += "?" + query
		}
		var bodyReader io.Reader
		if len(body) > 0 {
			bodyReader = bytes.NewReader(body)
		}
		req, err := http.NewRequestWithContext(r.Context(), method, target, bodyReader)
		if err != nil {
			return nil, nil, err
		}
		for k, vals := range r.Header {
			lk := strings.ToLower(k)
			if lk == "x-kobo-synctoken" {
				continue
			}
			if forwardReqHeaders[lk] || strings.HasPrefix(lk, "x-kobo-") {
				for _, v := range vals {
					req.Header.Add(k, v)
				}
			}
		}
		if rawKoboTok != "" {
			req.Header.Set("x-kobo-synctoken", rawKoboTok)
		}
		resp, err := proxyClient.Do(req)
		if err != nil {
			return nil, nil, err
		}
		defer resp.Body.Close()
		respBody, err := io.ReadAll(io.LimitReader(resp.Body, 10_000_000))
		return resp, respBody, err
	}

	proxyAndRelay := func(w http.ResponseWriter, r *http.Request, method, relPath, query string, body []byte, origin string, headOnly bool) {
		resp, respBody, err := proxyUpstream(r, method, relPath, query, body, origin, "")
		if err != nil {
			logEvent("proxy_error", map[string]any{"method": method})
			writeJSON(w, 502, map[string]any{"error": "upstream Kobo service unavailable"}, nil, headOnly)
			return
		}
		logEvent("proxy", map[string]any{"method": method, "status": resp.StatusCode})
		extra := map[string]string{}
		for k, vals := range resp.Header {
			lk := strings.ToLower(k)
			if hopByHopHeaders[lk] || lk == "content-type" || len(vals) == 0 {
				continue
			}
			if strings.HasPrefix(lk, "x-kobo-") || lk == "location" || lk == "etag" || lk == "last-modified" {
				extra[k] = vals[0]
			}
		}
		ct := resp.Header.Get("Content-Type")
		if ct == "" {
			ct = "application/json; charset=utf-8"
		}
		writeBytes(w, resp.StatusCode, respBody, ct, extra, headOnly)
	}

	proxyOr404 := func(w http.ResponseWriter, r *http.Request, method, relPath, query string, body []byte, headOnly bool) {
		if opts.ProxyStore {
			proxyAndRelay(w, r, method, relPath, query, body, "", headOnly)
		} else {
			writeJSON(w, 404, map[string]any{"error": "not found"}, nil, headOnly)
		}
	}

	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		rawPath := r.URL.Path
		query := r.URL.RawQuery
		method := r.Method
		headOnly := method == http.MethodHead

		if rawPath == "/ping" && (method == http.MethodGet || method == http.MethodHead) {
			writeBytes(w, 200, []byte("pong"), "text/plain; charset=utf-8", nil, headOnly)
			return
		}
		var routeNamespace, rest string
		switch {
		case strings.HasPrefix(rawPath, "/kobo/"):
			routeNamespace = "kobo"
			rest = rawPath[len("/kobo/"):]
		case strings.HasPrefix(rawPath, "/shelf/"):
			routeNamespace = "shelf"
			rest = rawPath[len("/shelf/"):]
		case strings.HasPrefix(rawPath, "/opds/"):
			routeNamespace = "opds"
			rest = rawPath[len("/opds/"):]
		default:
			writeJSON(w, 404, map[string]any{"error": "not found"}, nil, headOnly)
			return
		}
		pathToken, sub, hasSlash := strings.Cut(rest, "/")
		if subtle.ConstantTimeCompare([]byte(pathToken), []byte(token)) != 1 {
			logEvent("auth_denied", map[string]any{"method": method})
			writeJSON(w, 401, map[string]any{"error": "unauthorized"}, nil, headOnly)
			return
		}
		if routeNamespace == "shelf" && !hasSlash && (method == http.MethodGet || method == http.MethodHead) {
			http.Redirect(w, r, "/shelf/"+token+"/", http.StatusTemporaryRedirect)
			return
		}
		relPath := "/" + sub
		if routeNamespace == "shelf" && (relPath == "/" || relPath == "") {
			relPath = "/shelf"
		}
		if routeNamespace == "opds" && (relPath == "/" || relPath == "") {
			relPath = "/opds.xml"
		}
		basePrefix := prefix // "/kobo/" + token
		if routeNamespace == "shelf" || routeNamespace == "opds" {
			basePrefix = "/shelf/" + token
		}
		koboBase := originOf(r) + basePrefix

		var body []byte
		if method == http.MethodPost || method == http.MethodPut || method == http.MethodPatch {
			limited := io.LimitReader(r.Body, maxReqBodyBytes+1)
			b, err := io.ReadAll(limited)
			if err != nil {
				writeJSON(w, 400, map[string]any{"error": "failed reading request body"}, nil, false)
				return
			}
			if len(b) > maxReqBodyBytes {
				writeJSON(w, 413, map[string]any{"error": "request body too large"}, nil, false)
				return
			}
			body = b
		}

		// 1. Private web shelf UI (Save/Unsave/Delete/Restore + direct EPUB download + OPDS link)
		if (relPath == "/shelf" || relPath == "/shelf/") && (method == http.MethodGet || method == http.MethodHead || method == http.MethodPost) {
			notice := r.URL.Query().Get("msg")
			if method == http.MethodPost {
				form, _ := url.ParseQuery(string(body))
				action := strings.ToLower(strings.TrimSpace(form.Get("action")))
				bid := strings.TrimSpace(form.Get("book_id"))
				switch action {
				case "keep", "unkeep":
					if ed, _ := store.SetPinned(bid, action == "keep"); ed != nil {
						verb := "Saved"
						if action == "unkeep" {
							verb = "Unsaved"
						}
						notice = fmt.Sprintf("%s %s.", verb, ed.Title)
					} else {
						notice = "Edition not found."
					}
					logEvent("shelf_"+action, map[string]any{"book_id": bid})
				case "delete":
					if store.MarkRemoved(bid) {
						notice = "Deleted edition (will clear on next Kobo Sync)."
					} else {
						notice = "Edition not found."
					}
					logEvent("shelf_delete", map[string]any{"book_id": bid})
				case "restore":
					if ed, _ := store.Restore(bid, true); ed != nil {
						notice = fmt.Sprintf("Restored & saved %s.", ed.Title)
					} else {
						notice = "Archive copy unavailable."
					}
					logEvent("shelf_restore", map[string]any{"book_id": bid})
				}
			}
			formAction := "shelf"
			if routeNamespace == "shelf" {
				formAction = "."
			}
			writeBytes(w, 200, renderShelfHTML(store, notice, formAction), "text/html; charset=utf-8", nil, headOnly)
			return
		}

		// 2. OPDS 1.2 Atom catalog (e-reader agnostic: KOReader, PocketBook, Boox, Thorium, mobile)
		if (relPath == "/opds.xml" || relPath == "/opds") && (method == http.MethodGet || method == http.MethodHead) {
			writeBytes(w, 200, renderOPDSFeed(store, koboBase), "application/atom+xml;profile=opds-catalog;kind=acquisition;charset=utf-8", nil, headOnly)
			logEvent("opds_catalog", map[string]any{"status": 200})
			return
		}

		// 3. Kobo Initialization
		if relPath == "/v1/initialization" && (method == http.MethodGet || method == http.MethodHead) {
			resources := fallbackResources()
			if opts.ProxyStore {
				if resp, rb, err := proxyUpstream(r, http.MethodGet, "/v1/initialization", query, nil, "", ""); err == nil && resp.StatusCode == 200 {
					var obj map[string]any
					if json.Unmarshal(rb, &obj) == nil {
						if rMap, ok := obj["Resources"].(map[string]any); ok {
							resources = rMap
						}
					}
				} else {
					logEvent("initialization_proxy_fallback", nil)
				}
			}
			resources["library_sync"] = koboBase + "/v1/library/sync"
			resources["library_metadata"] = koboBase + "/v1/library/{Ids}/metadata"
			resources["reading_state"] = koboBase + "/v1/library/{Ids}/state"
			resources["delete_entitlement"] = koboBase + "/v1/library/{Ids}"
			resources["tags"] = koboBase + "/v1/library/tags"
			resources["tag_items"] = koboBase + "/v1/library/tags/{TagId}/Items"
			resources["delete_tag"] = koboBase + "/v1/library/tags/{TagId}"
			resources["delete_tag_items"] = koboBase + "/v1/library/tags/{TagId}/items/delete"
			resources["image_host"] = originOf(r)
			resources["image_url_template"] = koboBase + "/v1/books/{ImageId}/thumbnail/{Width}/{Height}/false/image.jpg"
			resources["image_url_quality_template"] = koboBase + "/v1/books/{ImageId}/thumbnail/{Width}/{Height}/{Quality}/{IsGreyscale}/image.jpg"
			logEvent("initialization", map[string]any{"status": 200})
			writeJSON(w, 200, map[string]any{"Resources": resources}, map[string]string{"x-kobo-apitoken": "e30="}, headOnly)
			return
		}

		// 4. Kobo Incremental Library Sync
		if relPath == "/v1/library/sync" && (method == http.MethodGet || method == http.MethodHead) {
			incoming := DecodeSyncToken(r.Header.Get("x-kobo-synctoken"))
			eds, hasMoreLocal, err := store.ChangesSince(incoming.Seq, syncPageLimit)
			if err != nil {
				writeJSON(w, 500, map[string]any{"error": "store error"}, nil, headOnly)
				return
			}
			items := make([]any, 0, len(eds))
			nextSeq := incoming.Seq
			syncNow := time.Now().UTC()
			activeTotal := 0
			for _, ed := range eds {
				if !ed.Removed {
					activeTotal++
				}
			}
			activeIdx := 0
			for _, ed := range eds {
				if ed.Seq > nextSeq {
					nextSeq = ed.Seq
				}
				if ed.Removed {
					items = append(items, map[string]any{
						"ChangedEntitlement": map[string]any{
							"BookEntitlement": bookEntitlement(ed, ""),
							"BookMetadata":    removedMetadata(ed),
						},
					})
				} else {
					deliveredAt := syncNow.Add(-time.Duration(activeTotal-1-activeIdx) * time.Second).Format("2006-01-02T15:04:05Z")
					activeIdx++
					items = append(items, map[string]any{
						"NewEntitlement": map[string]any{
							"BookEntitlement": bookEntitlement(ed, deliveredAt),
							"BookMetadata":    metadataFor(ed, koboBase),
							"ReadingState":    store.GetReadingStateAt(ed, deliveredAt),
						},
					})
				}
			}
			nextKobo := incoming.Kobo
			shouldContinue := hasMoreLocal
			if !hasMoreLocal && opts.ProxyStore {
				if resp, rb, err := proxyUpstream(r, http.MethodGet, "/v1/library/sync", query, nil, "", incoming.Kobo); err == nil && resp.StatusCode == 200 {
					var upItems []any
					if json.Unmarshal(rb, &upItems) == nil {
						items = append(items, upItems...)
					}
					if tok := resp.Header.Get("x-kobo-synctoken"); tok != "" {
						nextKobo = tok
					}
					if strings.EqualFold(resp.Header.Get("x-kobo-sync"), "continue") {
						shouldContinue = true
					}
				} else {
					logEvent("sync_proxy_fallback", map[string]any{"local_items": len(items)})
				}
			}
			if !hasMoreLocal {
				if latest := store.LatestSeq(); latest > nextSeq {
					nextSeq = latest
				}
			}
			hdrs := map[string]string{
				"x-kobo-synctoken": SyncToken{Seq: nextSeq, Kobo: nextKobo}.Encode(),
			}
			if shouldContinue {
				hdrs["x-kobo-sync"] = "continue"
			}
			logEvent("library_sync", map[string]any{"local_items": len(eds), "total_items": len(items), "continue_sync": shouldContinue})
			writeJSON(w, 200, items, hdrs, headOnly)
			return
		}

		// 5. Latest EPUB direct download
		if relPath == "/latest.epub" && (method == http.MethodGet || method == http.MethodHead) {
			eds, _ := store.ListEditions(false)
			if len(eds) == 0 {
				writeJSON(w, 404, map[string]any{"error": "no editions published"}, nil, headOnly)
				return
			}
			latest := eds[0]
			p, err := store.EPUBFile(latest)
			if err != nil {
				writeJSON(w, 404, map[string]any{"error": "stored EPUB missing"}, nil, headOnly)
				return
			}
			serveEPUBFile(w, p, fmt.Sprintf("agu-%s.epub", latest.IssueDate), headOnly)
			logEvent("download_latest", map[string]any{"book_id": latest.BookID})
			return
		}

		// 6. Book download (KePub or standard EPUB3)
		if (method == http.MethodGet || method == http.MethodHead) && downloadRouteRE.MatchString(relPath) {
			m := downloadRouteRE.FindStringSubmatch(relPath)
			bookID, ext := m[1], m[2]
			ed, _ := store.GetEdition(bookID)
			if ed == nil {
				writeJSON(w, 404, map[string]any{"error": "edition not found"}, nil, headOnly)
				return
			}
			if ext == ".kepub.epub" {
				data, err := cachedKePub(*ed)
				if err != nil {
					writeJSON(w, 500, map[string]any{"error": "kepub conversion failed"}, nil, headOnly)
					return
				}
				writeBytes(w, 200, data, "application/epub+zip", map[string]string{
					"Content-Disposition": fmt.Sprintf(`attachment; filename="agu-%s.kepub.epub"`, ed.IssueDate),
				}, headOnly)
				logEvent("book_download", map[string]any{"book_id": bookID, "format": "KEPUB", "size_bytes": len(data)})
				return
			}
			p, err := store.EPUBFile(*ed)
			if err != nil {
				writeJSON(w, 404, map[string]any{"error": "stored EPUB missing"}, nil, headOnly)
				return
			}
			serveEPUBFile(w, p, fmt.Sprintf("agu-%s.epub", ed.IssueDate), headOnly)
			logEvent("book_download", map[string]any{"book_id": bookID, "format": "EPUB3", "size_bytes": ed.SizeBytes})
			return
		}

		// 7. Book metadata
		if (method == http.MethodGet || method == http.MethodHead) && metadataRouteRE.MatchString(relPath) {
			bookID := metadataRouteRE.FindStringSubmatch(relPath)[1]
			if ed, _ := store.GetEdition(bookID); ed != nil {
				writeJSON(w, 200, []any{metadataFor(*ed, koboBase)}, nil, headOnly)
				logEvent("book_metadata", map[string]any{"book_id": bookID})
				return
			}
			proxyOr404(w, r, method, relPath, query, body, headOnly)
			return
		}

		// 8. Kobo Collections / Tags (adding to any collection auto-pins edition!)
		if method == http.MethodPost && strings.EqualFold(relPath, "/v1/library/tags") {
			payload := parseJSONMap(body)
			bookIDs := extractTagBookIDs(payload)
			var localIDs, foreignIDs []string
			for _, bid := range bookIDs {
				if ed, _ := store.GetEdition(bid); ed != nil {
					localIDs = append(localIDs, bid)
				} else {
					foreignIDs = append(foreignIDs, bid)
				}
			}
			if len(localIDs) > 0 || !opts.ProxyStore {
				name, _ := payload["Name"].(string)
				tagID, pinned := store.CreateTag(name, localIDs)
				logEvent("tag_created", map[string]any{"tag_id": tagID, "pinned_count": len(pinned)})
				if len(foreignIDs) > 0 && opts.ProxyStore {
					proxyAndRelay(w, r, method, relPath, query, body, "", headOnly)
				} else {
					writeJSON(w, 201, tagID, nil, false)
				}
			} else {
				proxyAndRelay(w, r, method, relPath, query, body, "", headOnly)
			}
			return
		}
		if method == http.MethodPost && tagItemsRouteRE.MatchString(relPath) {
			m := tagItemsRouteRE.FindStringSubmatch(relPath)
			tagID, isDel := m[1], m[2] != ""
			bookIDs := extractTagBookIDs(parseJSONMap(body))
			var localIDs, foreignIDs []string
			for _, bid := range bookIDs {
				if ed, _ := store.GetEdition(bid); ed != nil {
					localIDs = append(localIDs, bid)
				} else {
					foreignIDs = append(foreignIDs, bid)
				}
			}
			status := 201
			if isDel {
				status = 200
			}
			if len(localIDs) > 0 {
				if isDel {
					store.RemoveTagItems(tagID, localIDs)
					logEvent("tag_items_removed", map[string]any{"tag_id": tagID, "count": len(localIDs)})
				} else {
					store.AddTagItems(tagID, localIDs)
					logEvent("tag_items_added", map[string]any{"tag_id": tagID, "count": len(localIDs)})
				}
				if len(foreignIDs) > 0 && opts.ProxyStore {
					proxyAndRelay(w, r, method, relPath, query, body, "", headOnly)
				} else {
					writeBytes(w, status, nil, "application/json; charset=utf-8", nil, false)
				}
			} else if opts.ProxyStore {
				proxyAndRelay(w, r, method, relPath, query, body, "", headOnly)
			} else {
				writeBytes(w, status, nil, "application/json; charset=utf-8", nil, false)
			}
			return
		}
		if method == http.MethodDelete && deleteTagRouteRE.MatchString(relPath) {
			tagID := deleteTagRouteRE.FindStringSubmatch(relPath)[1]
			hadLocal, removed := store.DeleteTag(tagID)
			if hadLocal {
				logEvent("tag_deleted", map[string]any{"tag_id": tagID, "unpinned_count": removed})
				writeBytes(w, 200, nil, "application/json; charset=utf-8", nil, false)
			} else {
				if removed > 0 {
					logEvent("tag_items_removed", map[string]any{"tag_id": tagID, "count": removed})
				}
				if opts.ProxyStore {
					proxyAndRelay(w, r, method, relPath, query, body, "", headOnly)
				} else {
					writeBytes(w, 200, nil, "application/json; charset=utf-8", nil, false)
				}
			}
			return
		}

		// 9. Reading state GET / PUT
		if stateRouteRE.MatchString(relPath) {
			bookID := stateRouteRE.FindStringSubmatch(relPath)[1]
			if ed, _ := store.GetEdition(bookID); ed != nil {
				if method == http.MethodGet || method == http.MethodHead {
					writeJSON(w, 200, []any{store.GetReadingState(*ed)}, nil, headOnly)
					return
				}
				if method == http.MethodPut {
					var payload map[string]any
					if len(body) > 0 && json.Unmarshal(body, &payload) != nil {
						writeJSON(w, 400, map[string]any{"error": "invalid JSON"}, nil, false)
						return
					}
					if states, ok := payload["ReadingStates"].([]any); ok && len(states) > 0 {
						if st0, ok := states[0].(map[string]any); ok {
							_ = store.SaveReadingState(bookID, st0)
						}
					}
					writeJSON(w, 200, map[string]any{
						"RequestResult": "Success",
						"UpdateResults": []map[string]any{{
							"EntitlementId":         bookID,
							"CurrentBookmarkResult": map[string]any{"Result": "Success"},
							"StatisticsResult":      map[string]any{"Result": "Success"},
							"StatusInfoResult":      map[string]any{"Result": "Success"},
						}},
					}, nil, false)
					logEvent("reading_state_updated", map[string]any{"book_id": bookID})
					return
				}
			}
			proxyOr404(w, r, method, relPath, query, body, headOnly)
			return
		}

		// 10. Remove book from Kobo
		if method == http.MethodDelete && deleteBookRE.MatchString(relPath) {
			bookID := deleteBookRE.FindStringSubmatch(relPath)[1]
			if store.MarkRemoved(bookID) {
				writeBytes(w, 204, nil, "application/json; charset=utf-8", nil, false)
				logEvent("book_removed", map[string]any{"book_id": bookID})
				return
			}
			proxyOr404(w, r, method, relPath, query, body, headOnly)
			return
		}

		// 11. Cover thumbnail JPEG
		if (method == http.MethodGet || method == http.MethodHead) && thumbRouteRE.MatchString(relPath) {
			m := thumbRouteRE.FindStringSubmatch(relPath)
			bookID, wStr, hStr, tail := m[1], m[2], m[3], m[4]
			if ed, _ := store.GetEdition(bookID); ed != nil {
				cw, _ := strconv.Atoi(wStr)
				ch, _ := strconv.Atoi(hStr)
				jpg, err := cachedCover(*ed, cw, ch)
				if err != nil {
					writeJSON(w, 500, map[string]any{"error": "cover render failed"}, nil, headOnly)
					return
				}
				writeBytes(w, 200, jpg, "image/jpeg", nil, headOnly)
				return
			}
			if opts.ProxyStore {
				proxyAndRelay(w, r, http.MethodGet, fmt.Sprintf("/book-images/%s/%s/%s/%s", bookID, wStr, hStr, tail), "", nil, upstreamCDN, headOnly)
			} else {
				writeJSON(w, 404, map[string]any{"error": "thumbnail not found"}, nil, headOnly)
			}
			return
		}

		// 12. Fallback pass-through proxy or offline stubs
		if opts.ProxyStore {
			proxyAndRelay(w, r, method, relPath, query, body, "", headOnly)
			return
		}
		if relPath == "/v1/auth/device" && method == http.MethodPost {
			reqObj := parseJSONMap(body)
			uk, _ := reqObj["UserKey"].(string)
			writeJSON(w, 200, map[string]any{
				"AccessToken": randomHex(16), "RefreshToken": randomHex(16),
				"TokenType": "Bearer", "TrackingId": uuid.NewString(), "UserKey": uk,
			}, nil, false)
			return
		}
		if relPath == "/v1/analytics/gettests" {
			writeJSON(w, 200, map[string]any{"Result": "Success", "TestKey": r.Header.Get("x-kobo-userkey"), "Tests": map[string]any{}}, nil, headOnly)
			return
		}
		writeJSON(w, 404, map[string]any{"error": "route not handled in offline mode"}, nil, headOnly)
	}), nil
}

func serveEPUBFile(w http.ResponseWriter, filePath, downloadName string, headOnly bool) {
	f, err := os.Open(filePath)
	if err != nil {
		http.Error(w, "file not found", http.StatusNotFound)
		return
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil {
		http.Error(w, "file stat failed", http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "application/epub+zip")
	w.Header().Set("Content-Length", strconv.FormatInt(st.Size(), 10))
	w.Header().Set("Content-Disposition", fmt.Sprintf(`attachment; filename="%s"`, downloadName))
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.WriteHeader(http.StatusOK)
	if !headOnly {
		_, _ = io.Copy(w, f)
	}
}

func bookEntitlement(ed PublishedEdition, deliveredAt string) map[string]any {
	created := ed.PublishedAt
	modified := ed.ModifiedAt
	if deliveredAt != "" && deliveredAt > created {
		created = deliveredAt
		if deliveredAt > modified {
			modified = deliveredAt
		}
	}
	return map[string]any{
		"Accessibility":       "Full",
		"ActivePeriod":        map[string]any{"From": created},
		"Created":             created,
		"CrossRevisionId":     ed.BookID,
		"Id":                  ed.BookID,
		"IsHiddenFromArchive": false,
		"IsLocked":            false,
		"IsRemoved":           ed.Removed,
		"LastModified":        modified,
		"OriginCategory":      "Imported",
		"RevisionId":          ed.BookID,
		"Status":              "Active",
	}
}

func removedMetadata(ed PublishedEdition) map[string]any {
	return map[string]any{
		"CoverImageId":    ed.BookID,
		"CrossRevisionId": ed.BookID,
		"EntitlementId":   ed.BookID,
		"RevisionId":      ed.BookID,
		"Title":           ed.Title,
		"WorkId":          ed.BookID,
	}
}

func parseJSONMap(raw []byte) map[string]any {
	var out map[string]any
	if len(raw) > 0 && json.Unmarshal(raw, &out) == nil && out != nil {
		return out
	}
	return map[string]any{}
}

func extractTagBookIDs(payload map[string]any) []string {
	rawItems := payload["Items"]
	if rawItems == nil {
		rawItems = payload["items"]
	}
	arr, ok := rawItems.([]any)
	if !ok {
		return nil
	}
	var ids []string
	for _, entry := range arr {
		m, ok := entry.(map[string]any)
		if !ok {
			continue
		}
		for _, k := range []string{"RevisionId", "revisionId", "EntityId", "entityId"} {
			if s, ok := m[k].(string); ok && strings.TrimSpace(s) != "" {
				ids = append(ids, strings.TrimSpace(s))
				break
			}
		}
	}
	return ids
}

// renderOPDSFeed generates a standards-compliant OPDS 1.2 Atom acquisition catalog
// so KOReader, PocketBook, Boox, Thorium, and mobile readers can pull editions natively.
func renderOPDSFeed(store *Store, koboBase string) []byte {
	eds, _ := store.ListEditions(false)
	updated := isoUTC()
	if len(eds) > 0 && eds[0].ModifiedAt != "" {
		updated = eds[0].ModifiedAt
	}
	var b strings.Builder
	b.WriteString(`<?xml version="1.0" encoding="UTF-8"?>` + "\n")
	b.WriteString(`<feed xmlns="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/terms/" xmlns:opds="http://opds-spec.org/2010/catalog">` + "\n")
	b.WriteString(`  <id>urn:agu:opds:editions</id>` + "\n")
	b.WriteString(`  <title>agu — Morning Editions</title>` + "\n")
	fmt.Fprintf(&b, "  <updated>%s</updated>\n", stdhtml.EscapeString(updated))
	fmt.Fprintf(&b, `  <link rel="self" href="%s/opds.xml" type="application/atom+xml;profile=opds-catalog;kind=acquisition"/>`+"\n", stdhtml.EscapeString(koboBase))
	fmt.Fprintf(&b, `  <link rel="start" href="%s/opds.xml" type="application/atom+xml;profile=opds-catalog;kind=acquisition"/>`+"\n", stdhtml.EscapeString(koboBase))
	for _, ed := range eds {
		p, _ := store.EPUBFile(ed)
		shelfTitle := dedupeShelfTitle(ed.Title, ed.Author, ed.IssueDate)
		info := epub.ExtractCoverInfo(p, ed.IssueDate, shelfTitle, ed.Language)
		b.WriteString("  <entry>\n")
		fmt.Fprintf(&b, "    <id>urn:uuid:%s</id>\n", stdhtml.EscapeString(ed.BookID))
		fmt.Fprintf(&b, "    <title>%s</title>\n", stdhtml.EscapeString(shelfTitle))
		fmt.Fprintf(&b, "    <author><name>%s</name></author>\n", stdhtml.EscapeString(ed.Author))
		fmt.Fprintf(&b, "    <updated>%s</updated>\n", stdhtml.EscapeString(ed.ModifiedAt))
		fmt.Fprintf(&b, "    <dc:language>%s</dc:language>\n", stdhtml.EscapeString(ed.Language))
		fmt.Fprintf(&b, "    <dc:issued>%s</dc:issued>\n", stdhtml.EscapeString(ed.IssueDate))
		fmt.Fprintf(&b, "    <summary type=\"text\">%s</summary>\n", stdhtml.EscapeString(epub.FormatDescription(info)))
		fmt.Fprintf(&b, `    <link rel="http://opds-spec.org/image" href="%s/v1/books/%s/thumbnail/600/810/false/image.jpg" type="image/jpeg"/>`+"\n", stdhtml.EscapeString(koboBase), stdhtml.EscapeString(ed.BookID))
		fmt.Fprintf(&b, `    <link rel="http://opds-spec.org/image/thumbnail" href="%s/v1/books/%s/thumbnail/300/405/false/image.jpg" type="image/jpeg"/>`+"\n", stdhtml.EscapeString(koboBase), stdhtml.EscapeString(ed.BookID))
		fmt.Fprintf(&b, `    <link rel="http://opds-spec.org/acquisition" href="%s/v1/download/%s.epub" type="application/epub+zip" length="%d"/>`+"\n", stdhtml.EscapeString(koboBase), stdhtml.EscapeString(ed.BookID), ed.SizeBytes)
		b.WriteString("  </entry>\n")
	}
	b.WriteString("</feed>\n")
	return []byte(b.String())
}

func renderShelfHTML(store *Store, notice, formAction string) []byte {
	allEds, _ := store.ListEditions(true)
	var active, removed []PublishedEdition
	seenRem := map[string]bool{}
	for _, ed := range allEds {
		if !ed.Removed {
			active = append(active, ed)
		} else {
			k := ed.IssueDate + "|" + ed.SHA256
			if !seenRem[k] {
				if _, err := store.EPUBFile(ed); err == nil {
					seenRem[k] = true
					removed = append(removed, ed)
				}
			}
		}
	}

	rowHTML := func(ed PublishedEdition, isRemoved bool) string {
		p, _ := store.EPUBFile(ed)
		info := epub.ExtractCoverInfo(p, ed.IssueDate, ed.Title, ed.Language)
		kb := (ed.SizeBytes + 512) / 1024
		if kb < 1 {
			kb = 1
		}
		meta := []string{fmt.Sprintf("%d KB", kb)}
		if info.ReadingMinutes > 0 {
			meta = append(meta, fmt.Sprintf("~%d min", info.ReadingMinutes))
		}
		if info.StoryCount > 0 {
			meta = append(meta, fmt.Sprintf("%d stories", info.StoryCount))
		}
		badge := ""
		if ed.Pinned && !isRemoved {
			badge = ` <span class="badge">Saved</span>`
		}
		lead := ""
		if info.LeadHeadline != "" {
			lead = fmt.Sprintf(`<div class="lead">%s</div>`, stdhtml.EscapeString(info.LeadHeadline))
		}
		bid := stdhtml.EscapeString(ed.BookID)
		var buttons string
		if isRemoved {
			buttons = `<button type="submit" name="action" value="restore">Restore &amp; Save</button>`
		} else {
			pinVal, pinLbl := "keep", "Save"
			if ed.Pinned {
				pinVal, pinLbl = "unkeep", "Unsave"
			}
			buttons = fmt.Sprintf(
				`<a class="btn" href="v1/download/%s.epub">EPUB</a> `+
					`<button type="submit" name="action" value="%s">%s</button> `+
					`<button type="submit" name="action" value="delete" class="danger">Delete</button>`,
				bid, pinVal, pinLbl,
			)
		}
		return fmt.Sprintf(
			`<li><div class="row"><div><strong>%s</strong>%s<div class="meta">%s · %s</div>%s</div>`+
				`<div class="actions"><form method="post" action="%s"><input type="hidden" name="book_id" value="%s"/>%s</form></div></div></li>`,
			stdhtml.EscapeString(ed.Title), badge, stdhtml.EscapeString(ed.IssueDate),
			stdhtml.EscapeString(strings.Join(meta, " · ")), lead, stdhtml.EscapeString(formAction), bid, buttons,
		)
	}

	var activeBuf strings.Builder
	for _, ed := range active {
		activeBuf.WriteString(rowHTML(ed, false))
	}
	if len(active) == 0 {
		activeBuf.WriteString("<li>No active editions on shelf.</li>")
	}
	removedSec := ""
	if len(removed) > 0 {
		shown := removed
		if len(shown) > 20 {
			shown = shown[:20]
		}
		var rb strings.Builder
		for _, ed := range shown {
			rb.WriteString(rowHTML(ed, true))
		}
		removedSec = fmt.Sprintf(`<details><summary>Archived / removed (%d)</summary><ul>%s</ul></details>`, len(shown), rb.String())
	}
	banner := ""
	if notice != "" {
		banner = fmt.Sprintf(`<p class="notice">%s</p>`, stdhtml.EscapeString(notice))
	}
	return []byte(`<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"/>` +
		`<meta name="viewport" content="width=device-width, initial-scale=1"/><title>agu shelf</title><style>` +
		`body{font-family:system-ui,-apple-system,sans-serif;max-width:680px;margin:24px auto;padding:0 16px;color:#111;background:#fff;line-height:1.45}` +
		`h1{font-size:1.5rem;margin:0 0 4px}.sub{color:#555;font-size:.9rem;margin:0 0 18px}` +
		`.notice{padding:8px 12px;border:1px solid #111;margin:0 0 16px;font-size:.9rem}` +
		`ul{list-style:none;padding:0;margin:0}li{border-top:1px solid #ddd;padding:12px 0}` +
		`.row{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}` +
		`.meta{font-size:.85rem;color:#555;margin-top:2px}.lead{font-size:.85rem;color:#333;margin-top:4px}` +
		`.badge{display:inline-block;font-size:.75rem;border:1px solid #111;padding:1px 6px;margin-left:6px;vertical-align:middle}` +
		`.actions{flex-shrink:0;white-space:nowrap}` +
		`button,.btn{display:inline-block;background:#fff;color:#111;border:1px solid #111;padding:5px 10px;font-size:.85rem;cursor:pointer;text-decoration:none;margin-left:2px}` +
		`button.danger{border-color:#777;color:#555}details{margin-top:24px}summary{cursor:pointer;color:#444;font-size:.9rem}` +
		`.opds{font-size:.85rem;margin:0 0 14px;color:#444}.opds a{color:#111}</style></head><body><h1>agu shelf</h1>` +
		`<p class="sub">Saved editions are never auto-pruned. Download any EPUB directly, subscribe via OPDS 1.2 (KOReader, PocketBook, Boox), ` +
		`or sync automatically with Kobo (adding an edition to any Kobo Collection also saves it).</p>` +
		`<p class="opds">E-reader endpoints: <a href="opds.xml">OPDS 1.2 catalog</a> · <a href="latest.epub">Latest EPUB</a></p>` +
		banner + `<ul>` + activeBuf.String() + `</ul>` + removedSec + `</body></html>`)
}
