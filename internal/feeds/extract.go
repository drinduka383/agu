// Package feeds fetches RSS/Atom feeds concurrently, extracts linked articles,
// and sanitizes article HTML into valid XHTML 1.0 fragments for EPUB 3.3.
package feeds

import (
	"bytes"
	"context"
	stdhtml "html"
	"net/http"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"sync"

	readability "codeberg.org/readeck/go-readability/v2"
	"golang.org/x/net/html"
	"golang.org/x/net/html/atom"

	"github.com/drinduka383/agu/internal/config"
	"github.com/drinduka383/agu/internal/images"
	"github.com/drinduka383/agu/internal/model"
	"github.com/drinduka383/agu/internal/netguard"
	"github.com/drinduka383/agu/internal/text"
)

var (
	htmlTagLikeRE   = regexp.MustCompile(`<[a-zA-Z!/]`)
	tagStripRE      = regexp.MustCompile(`<[^>]+>`)
	hrefBadCharRE   = regexp.MustCompile(`[\x00-\x20\x7f]`)
	ordinalRE       = regexp.MustCompile(`^-?[0-9]{1,9}$`)
	newsletterRE    = regexp.MustCompile(`(?i)^(?:subscribe to|sign up for) (?:our |the )?(?:daily |weekly )?newsletter[.!]?$`)
	syndicationRE   = regexp.MustCompile(`^The post .+ appeared first on .+\.$`)
	sentenceEndRE   = regexp.MustCompile(`[.!?](?:\s|$)`)
	anyPunctRE      = regexp.MustCompile(`[.!?]`)
	emailRE         = regexp.MustCompile(`[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}`)
	phoneRE         = regexp.MustCompile(`\b\d{3}[-. )]+\d{3}[-. ]+\d{4}\b`)
)

var (
	headingsSet = map[string]bool{"h1": true, "h2": true, "h3": true, "h4": true, "h5": true, "h6": true}
	blocksSet   = map[string]bool{
		"h1": true, "h2": true, "h3": true, "h4": true, "h5": true, "h6": true,
		"p": true, "div": true, "li": true, "blockquote": true, "pre": true, "figure": true,
	}
	allowedSet = map[string]bool{
		"h1": true, "h2": true, "h3": true, "h4": true, "h5": true, "h6": true,
		"p": true, "div": true, "li": true, "blockquote": true, "pre": true, "figure": true,
		"ul": true, "ol": true, "figcaption": true, "br": true, "hr": true,
		"a": true, "em": true, "strong": true, "b": true, "i": true, "u": true,
		"s": true, "sub": true, "sup": true, "code": true, "kbd": true, "samp": true,
		"span": true, "cite": true,
	}
	skipSet = map[string]bool{
		"script": true, "style": true, "noscript": true, "svg": true, "math": true,
		"iframe": true, "object": true, "embed": true, "template": true, "form": true,
		"input": true, "button": true, "select": true, "textarea": true, "nav": true,
		"head": true, "img": true, "picture": true, "video": true, "audio": true,
		"canvas": true, "source": true, "track": true,
	}
	skipClasses = map[string]bool{
		"wp-caption-text": true, "image-caption": true, "figure-caption": true, "social-icons": true,
		"sr-only": true, "visually-hidden": true, "screen-reader-text": true,
		"social-share": true, "share-buttons": true, "embed-modal": true,
		"videojs-wrapper": true, "c-vjs-overlay": true, "c-lightbox__intro-source": true,
		"img-desc-clamp-crtl": true, "fredContent--embed": true, "fredContent__slider": true,
		"swipe-slide": true,
	}
	skipRoles = map[string]bool{
		"navigation": true, "button": true, "dialog": true, "form": true,
		"tooltip": true, "menubar": true, "toolbar": true, "search": true,
	}
)

// StripInvalidXML removes codepoints illegal in XML 1.0.
func StripInvalidXML(s string) string {
	return strings.Map(func(r rune) rune {
		if r == 0x09 || r == 0x0A || r == 0x0D ||
			(r >= 0x20 && r <= 0xD7FF) ||
			(r >= 0xE000 && r <= 0xFFFD) ||
			(r >= 0x10000 && r <= 0x10FFFF) {
			return r
		}
		return -1
	}, s)
}

// XHTMLText extracts normalized plain text from an XHTML/HTML snippet.
func XHTMLText(s string) string {
	plain := stdhtml.UnescapeString(tagStripRE.ReplaceAllString(s, " "))
	return strings.Join(strings.Fields(plain), " ")
}

// TextToXHTML converts plain lines into <p> elements.
func TextToXHTML(s string) string {
	lines := strings.Split(strings.ReplaceAll(s, "\r\n", "\n"), "\n")
	var paras []string
	for _, line := range lines {
		clean := strings.Join(strings.Fields(line), " ")
		if clean != "" {
			paras = append(paras, clean)
		}
	}
	if len(paras) == 0 {
		paras = []string{"No readable article text was provided by this feed."}
	}
	var b strings.Builder
	for i, p := range paras {
		if i > 0 {
			b.WriteByte('\n')
		}
		b.WriteString("<p>")
		writeXMLEscaped(&b, p)
		b.WriteString("</p>")
	}
	return b.String()
}

// CleanToXHTML sanitizes arbitrary HTML or plain text into an allowlisted,
// well-formed XML 1.0 XHTML fragment safe for EPUB 3.3.
func CleanToXHTML(raw, baseURL string) string {
	if strings.TrimSpace(raw) == "" {
		return "<p>No article text was provided by this feed.</p>"
	}
	val := StripInvalidXML(raw)
	if !htmlTagLikeRE.MatchString(val) {
		val = TextToXHTML(val)
	}
	root := &html.Node{Type: html.ElementNode, DataAtom: atom.Div, Data: "div"}
	nodes, err := html.ParseFragment(strings.NewReader(val), root)
	if err != nil {
		return TextToXHTML(XHTMLText(val))
	}
	for _, n := range nodes {
		root.AppendChild(n)
	}
	removeComments(root)
	removeUnwanted(root)
	stripInvalidTextNodes(root)

	minHeading := 7
	walkElements(root, func(n *html.Node) {
		if headingsSet[n.Data] {
			if lvl, err := strconv.Atoi(n.Data[1:]); err == nil && lvl < minHeading {
				minHeading = lvl
			}
		}
	})
	headingOffset := 0
	if minHeading <= 6 {
		headingOffset = 3 - minHeading
	}

	sanitizeTree(root, baseURL, headingOffset)
	normalizePreBlocks(root)
	pruneEmpty(root)
	collapseRepeatedWidgetBlocks(root)
	trimTrailingBoilerplate(root)
	pruneEmpty(root)

	var out bytes.Buffer
	for c := root.FirstChild; c != nil; c = c.NextSibling {
		if c.Type == html.TextNode && strings.TrimSpace(c.Data) == "" {
			continue
		}
		writeXMLNode(&out, c)
		if c.Type == html.ElementNode && (blocksSet[c.Data] || c.Data == "ol" || c.Data == "ul") {
			out.WriteByte('\n')
		}
	}
	res := strings.TrimSpace(out.String())
	if XHTMLText(res) == "" {
		return "<p>No readable article text was provided by this feed.</p>"
	}
	return res
}

// ArticleToXHTML extracts the main readable article from a full HTML page.
func ArticleToXHTML(pageBytes []byte, baseURL string) string {
	if len(pageBytes) == 0 {
		return ""
	}
	parsedURL, err := url.Parse(baseURL)
	if err != nil {
		return ""
	}
	// Pre-strip noisy non-article nodes before readability runs.
	doc, err := html.Parse(bytes.NewReader(pageBytes))
	if err != nil {
		return ""
	}
	removeUnwantedForReadability(doc)
	var cleaned bytes.Buffer
	if err := html.Render(&cleaned, doc); err != nil {
		return ""
	}
	article, err := readability.FromReader(&cleaned, parsedURL)
	if err != nil {
		return ""
	}
	var contentBuf bytes.Buffer
	if err := article.RenderHTML(&contentBuf); err != nil {
		return ""
	}
	contentHTML := strings.TrimSpace(contentBuf.String())
	if contentHTML == "" {
		return ""
	}
	return CleanToXHTML(contentHTML, baseURL)
}

// ExtractLinkedPages concurrently fetches and extracts full text for direct-feed items
// whose feed enables extract_linked_pages and only provided short summaries.
func ExtractLinkedPages(
	ctx context.Context,
	client *http.Client,
	items []model.Item,
	feeds map[string]config.FeedConfig,
	ed config.EditionSettings,
) ([]model.Item, int) {
	if len(items) == 0 {
		return nil, 0
	}
	out := make([]model.Item, len(items))
	copy(out, items)
	conc := ed.Concurrency
	if conc <= 0 {
		conc = 6
	}
	sem := make(chan struct{}, conc)
	var wg sync.WaitGroup
	var mu sync.Mutex
	failures := 0

	for i := range out {
		it := out[i]
		feed, ok := feeds[it.SourceID]
		if !ok || !feed.ExtractLinkedPages || it.CanonicalURL == "" {
			continue
		}
		existingLen := len(XHTMLText(it.BodyXHTML))
		if it.HasFullFeedContent || existingLen >= 1200 {
			continue
		}
		wg.Add(1)
		go func(idx int, item model.Item, f config.FeedConfig, prevLen int) {
			defer wg.Done()
			select {
			case sem <- struct{}{}:
				defer func() { <-sem }()
			case <-ctx.Done():
				return
			}
			body, _, _, err := netguard.FetchBytes(ctx, client, item.CanonicalURL, netguard.FetchOptions{
				MaxBytes:        ed.MaxResponseBytes,
				FollowRedirects: true,
				UserAgent:       "agu/0.1 (+local personal reader)",
			})
			if err != nil {
				mu.Lock()
				failures++
				mu.Unlock()
				return
			}
			xhtml := ArticleToXHTML(body, item.CanonicalURL)
			extractedLen := len(XHTMLText(xhtml))
			if xhtml == "" || extractedLen < 80 || (prevLen >= 120 && extractedLen <= prevLen) {
				mu.Lock()
				failures++
				mu.Unlock()
				return
			}
			item.BodyXHTML = xhtml
			item.EstimatedReadingMinutes = text.EstimateReadingMinutes(xhtml, 200, 450)
			if item.Image == nil {
				item.Image = images.SelectImage(string(body), item.CanonicalURL, f.URL, f.TrustedImageHosts)
			}
			out[idx] = item
		}(i, it, feed, existingLen)
	}
	wg.Wait()
	return out, failures
}

func removeComments(n *html.Node) {
	for c := n.FirstChild; c != nil; {
		next := c.NextSibling
		if c.Type == html.CommentNode {
			n.RemoveChild(c)
		} else {
			removeComments(c)
		}
		c = next
	}
}

func removeUnwantedForReadability(n *html.Node) {
	for c := n.FirstChild; c != nil; {
		next := c.NextSibling
		if c.Type == html.ElementNode {
			role := strings.ToLower(attrVal(c, "role"))
			drop := c.Data == "script" || c.Data == "style" || c.Data == "noscript" ||
				c.Data == "iframe" || c.Data == "form" || c.Data == "nav" ||
				hasAttr(c, "hidden") || strings.EqualFold(attrVal(c, "aria-hidden"), "true") ||
				skipRoles[role] || hasAnyClass(c, skipClasses)
			if drop {
				n.RemoveChild(c)
				c = next
				continue
			}
		}
		removeUnwantedForReadability(c)
		c = next
	}
}

func removeUnwanted(root *html.Node) {
	var walk func(*html.Node)
	walk = func(n *html.Node) {
		for c := n.FirstChild; c != nil; {
			next := c.NextSibling
			if c.Type == html.ElementNode {
				role := strings.ToLower(attrVal(c, "role"))
				if skipSet[c.Data] || hasAttr(c, "hidden") ||
					strings.EqualFold(attrVal(c, "aria-hidden"), "true") ||
					skipRoles[role] || hasAnyClass(c, skipClasses) {
					n.RemoveChild(c)
					c = next
					continue
				}
			}
			walk(c)
			c = next
		}
	}
	walk(root)

	// Drop figures with no non-figcaption text; drop orphan figcaptions.
	var fixFigs func(*html.Node)
	fixFigs = func(n *html.Node) {
		for c := n.FirstChild; c != nil; {
			next := c.NextSibling
			if c.Type == html.ElementNode {
				if c.Data == "figure" {
					if strings.TrimSpace(textOutsideTag(c, "figcaption")) == "" {
						n.RemoveChild(c)
						c = next
						continue
					}
				} else if c.Data == "figcaption" && (c.Parent == nil || c.Parent.Data != "figure") {
					n.RemoveChild(c)
					c = next
					continue
				}
			}
			fixFigs(c)
			c = next
		}
	}
	fixFigs(root)
}

func stripInvalidTextNodes(n *html.Node) {
	if n.Type == html.TextNode {
		n.Data = StripInvalidXML(n.Data)
	}
	for c := n.FirstChild; c != nil; c = c.NextSibling {
		stripInvalidTextNodes(c)
	}
}

func walkElements(n *html.Node, fn func(*html.Node)) {
	for c := n.FirstChild; c != nil; c = c.NextSibling {
		if c.Type == html.ElementNode {
			fn(c)
		}
		walkElements(c, fn)
	}
}

func sanitizeTree(parent *html.Node, baseURL string, headingOffset int) {
	for c := parent.FirstChild; c != nil; {
		next := c.NextSibling
		if c.Type != html.ElementNode {
			c = next
			continue
		}
		// Recurse children first so unwrap preserves sanitized descendants.
		sanitizeTree(c, baseURL, headingOffset)

		tag := c.Data
		href := ""
		if tag == "a" {
			href = safeHref(attrVal(c, "href"), baseURL)
		}
		ordinal := ""
		if tag == "ol" {
			ordinal = attrVal(c, "start")
		} else if tag == "li" {
			ordinal = attrVal(c, "value")
		}
		reversed := tag == "ol" && hasAttr(c, "reversed")
		c.Attr = nil

		if !allowedSet[tag] {
			unwrapNode(c)
			c = next
			continue
		}
		switch {
		case tag == "a":
			if href != "" {
				c.Attr = []html.Attribute{{Key: "href", Val: href}}
			} else {
				unwrapNode(c)
			}
		case headingsSet[tag]:
			lvl, _ := strconv.Atoi(tag[1:])
			newLvl := lvl + headingOffset
			if newLvl < 1 {
				newLvl = 1
			}
			if newLvl > 6 {
				newLvl = 6
			}
			c.Data = "h" + strconv.Itoa(newLvl)
		case tag == "ol" || tag == "li":
			if ordinalRE.MatchString(ordinal) {
				key := "value"
				if tag == "ol" {
					key = "start"
				}
				c.Attr = append(c.Attr, html.Attribute{Key: key, Val: ordinal})
			}
			if reversed {
				c.Attr = append(c.Attr, html.Attribute{Key: "reversed", Val: "reversed"})
			}
		}
		c = next
	}
}

func unwrapNode(n *html.Node) {
	p := n.Parent
	if p == nil {
		return
	}
	for c := n.FirstChild; c != nil; {
		next := c.NextSibling
		n.RemoveChild(c)
		p.InsertBefore(c, n)
		c = next
	}
	p.RemoveChild(n)
}

func normalizePreBlocks(n *html.Node) {
	for c := n.FirstChild; c != nil; c = c.NextSibling {
		if c.Type == html.ElementNode && c.Data == "pre" {
			var b strings.Builder
			collectPreText(c, &b)
			for ch := c.FirstChild; ch != nil; {
				next := ch.NextSibling
				c.RemoveChild(ch)
				ch = next
			}
			code := &html.Node{Type: html.ElementNode, Data: "code", DataAtom: atom.Code}
			code.AppendChild(&html.Node{Type: html.TextNode, Data: b.String()})
			c.AppendChild(code)
			continue
		}
		normalizePreBlocks(c)
	}
}

func collectPreText(n *html.Node, b *strings.Builder) {
	for c := n.FirstChild; c != nil; c = c.NextSibling {
		if c.Type == html.TextNode {
			b.WriteString(c.Data)
		} else if c.Type == html.ElementNode && c.Data == "br" {
			b.WriteByte('\n')
		} else {
			collectPreText(c, b)
		}
	}
}

func pruneEmpty(n *html.Node) {
	for c := n.FirstChild; c != nil; {
		next := c.NextSibling
		if c.Type == html.ElementNode {
			pruneEmpty(c)
			if c.Data != "br" && c.Data != "hr" && c.FirstChild == nil {
				n.RemoveChild(c)
			} else if c.Data != "br" && c.Data != "hr" && !hasElementDescendant(c) && strings.TrimSpace(plainNodeText(c)) == "" {
				n.RemoveChild(c)
			}
		}
		c = next
	}
}

func collapseRepeatedWidgetBlocks(root *html.Node) {
	var blocks []*html.Node
	var walk func(*html.Node, bool)
	walk = func(n *html.Node, protected bool) {
		for c := n.FirstChild; c != nil; c = c.NextSibling {
			if c.Type != html.ElementNode {
				continue
			}
			prot := protected || c.Data == "pre" || c.Data == "blockquote" || c.Data == "figure"
			if !prot && (c.Data == "p" || c.Data == "div" || c.Data == "li") && !hasBlockDescendant(c) {
				blocks = append(blocks, c)
			} else {
				walk(c, prot)
			}
		}
	}
	walk(root, false)
	if len(blocks) < 3 {
		return
	}
	counts := map[string]int{}
	norms := make([]string, len(blocks))
	for i, b := range blocks {
		norm := strings.ToLower(strings.Join(strings.Fields(plainNodeText(b)), " "))
		norms[i] = norm
		if len(norm) >= 12 {
			counts[norm]++
		}
	}
	seen := map[string]bool{}
	for i, b := range blocks {
		norm := norms[i]
		if counts[norm] < 3 {
			continue
		}
		if len(strings.Fields(norm)) <= 8 {
			if b.Parent != nil {
				b.Parent.RemoveChild(b)
			}
			continue
		}
		if seen[norm] {
			if b.Parent != nil {
				b.Parent.RemoveChild(b)
			}
			continue
		}
		seen[norm] = true
	}
}

func trimTrailingBoilerplate(root *html.Node) {
	leafBlocks := func() []*html.Node {
		var out []*html.Node
		var walk func(*html.Node)
		walk = func(n *html.Node) {
			for c := n.FirstChild; c != nil; c = c.NextSibling {
				if c.Type == html.ElementNode && blocksSet[c.Data] && !hasBlockDescendant(c) {
					out = append(out, c)
				} else {
					walk(c)
				}
			}
		}
		walk(root)
		return out
	}
	protected := func(n *html.Node) bool {
		for cur := n; cur != nil; cur = cur.Parent {
			if cur.Type == html.ElementNode && (cur.Data == "pre" || cur.Data == "blockquote" || cur.Data == "figure") {
				return true
			}
		}
		return false
	}
	blocks := leafBlocks()

	// Newsletter & syndication suffixes
	for len(blocks) > 0 {
		last := blocks[len(blocks)-1]
		val := strings.Join(strings.Fields(plainNodeText(last)), " ")
		low := strings.ToLower(val)
		newsletter := newsletterRE.MatchString(val) ||
			(strings.HasPrefix(low, "to receive ") &&
				strings.Contains(low, "email") &&
				strings.Contains(low, "subscribe") &&
				strings.Contains(low, "unsubscribe") &&
				strings.Count(low, "in the subject line") == 2)
		syndication := syndicationRE.MatchString(val) && countTag(last, "a") >= 2
		if protected(last) || len(val) > 500 || (!newsletter && !syndication) {
			break
		}
		if last.Parent != nil {
			last.Parent.RemoveChild(last)
		}
		blocks = blocks[:len(blocks)-1]
	}

	// Trailing Share / Details metadata blocks
	labels := map[string]bool{
		"share": true, "share this article": true, "share this story": true,
		"details": true, "article details": true, "last updated": true,
		"location": true, "related terms": true, "tags": true, "categories": true,
	}
	starters := map[string]bool{
		"share": true, "share this article": true, "share this story": true,
		"details": true, "article details": true,
	}
	var suffix []int
	for i := len(blocks) - 1; i >= 0; i-- {
		val := strings.ToLower(strings.Join(strings.Fields(plainNodeText(blocks[i])), " "))
		if len(val) > 80 || len(strings.Fields(val)) > 10 || anyPunctRE.MatchString(val) || protected(blocks[i]) {
			break
		}
		suffix = append(suffix, i)
	}
	for k := len(suffix) - 1; k >= 0; k-- {
		idx := suffix[k]
		head := strings.ToLower(strings.Join(strings.Fields(plainNodeText(blocks[idx])), " "))
		if !starters[head] {
			continue
		}
		matched := map[string]bool{}
		for _, n := range blocks[idx:] {
			t := strings.ToLower(strings.Join(strings.Fields(plainNodeText(n)), " "))
			if labels[t] {
				matched[t] = true
			}
		}
		if len(matched) >= 3 {
			for _, n := range blocks[idx:] {
				if n.Parent != nil {
					n.Parent.RemoveChild(n)
				}
			}
			blocks = blocks[:idx]
			break
		}
	}

	// Press / Media contact footer
	contactHeads := map[string]bool{
		"-end-": true, "###": true, "media contact": true, "media contacts": true,
		"press contact": true, "press contacts": true,
	}
	for idx, n := range blocks {
		head := strings.ToLower(strings.Join(strings.Fields(plainNodeText(n)), " "))
		if protected(n) || !contactHeads[head] {
			continue
		}
		tail := blocks[idx+1:]
		if len(tail) < 1 || len(tail) > 6 {
			continue
		}
		ok := true
		var parts []string
		for _, tn := range tail {
			t := strings.Join(strings.Fields(plainNodeText(tn)), " ")
			if protected(tn) || len(t) > 300 {
				ok = false
				break
			}
			for _, seg := range textSegments(tn) {
				s := strings.TrimSpace(seg)
				if len(s) > 100 || sentenceEndRE.MatchString(s) {
					ok = false
					break
				}
			}
			if !ok {
				break
			}
			parts = append(parts, t)
		}
		contact := strings.Join(parts, " ")
		if ok && emailRE.MatchString(contact) && phoneRE.MatchString(contact) {
			for _, rem := range blocks[idx:] {
				if rem.Parent != nil {
					rem.Parent.RemoveChild(rem)
				}
			}
			break
		}
	}
}

func safeHref(raw, baseURL string) string {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" || hrefBadCharRE.MatchString(trimmed) || StripInvalidXML(trimmed) != trimmed {
		return ""
	}
	var u *url.URL
	var err error
	if baseURL != "" {
		if base, berr := url.Parse(baseURL); berr == nil {
			u, err = base.Parse(trimmed)
		} else {
			u, err = url.Parse(trimmed)
		}
	} else {
		u, err = url.Parse(trimmed)
	}
	if err != nil || u == nil {
		return ""
	}
	scheme := strings.ToLower(u.Scheme)
	if scheme == "mailto" && u.Opaque != "" && u.Host == "" {
		return u.String()
	}
	if (scheme == "http" || scheme == "https") && u.Hostname() != "" && u.User == nil {
		if p := u.Port(); p != "" {
			if _, err := strconv.Atoi(p); err != nil {
				return ""
			}
		}
		return u.String()
	}
	return ""
}

func writeXMLNode(buf *bytes.Buffer, n *html.Node) {
	switch n.Type {
	case html.TextNode:
		writeXMLEscaped(buf, n.Data)
	case html.ElementNode:
		buf.WriteByte('<')
		buf.WriteString(n.Data)
		for _, a := range n.Attr {
			buf.WriteByte(' ')
			buf.WriteString(a.Key)
			buf.WriteString(`="`)
			writeXMLEscapedAttr(buf, a.Val)
			buf.WriteByte('"')
		}
		if n.Data == "br" || n.Data == "hr" {
			buf.WriteString("/>")
			return
		}
		buf.WriteByte('>')
		for c := n.FirstChild; c != nil; c = c.NextSibling {
			writeXMLNode(buf, c)
		}
		buf.WriteString("</")
		buf.WriteString(n.Data)
		buf.WriteByte('>')
	}
}

func writeXMLEscaped(w interface{ WriteString(string) (int, error) }, s string) {
	for _, r := range s {
		switch r {
		case '&':
			_, _ = w.WriteString("&amp;")
		case '<':
			_, _ = w.WriteString("&lt;")
		case '>':
			_, _ = w.WriteString("&gt;")
		default:
			_, _ = w.WriteString(string(r))
		}
	}
}

func writeXMLEscapedAttr(buf *bytes.Buffer, s string) {
	for _, r := range s {
		switch r {
		case '&':
			buf.WriteString("&amp;")
		case '<':
			buf.WriteString("&lt;")
		case '>':
			buf.WriteString("&gt;")
		case '"':
			buf.WriteString("&quot;")
		default:
			buf.WriteRune(r)
		}
	}
}

func attrVal(n *html.Node, key string) string {
	for _, a := range n.Attr {
		if strings.EqualFold(a.Key, key) {
			return a.Val
		}
	}
	return ""
}

func hasAttr(n *html.Node, key string) bool {
	for _, a := range n.Attr {
		if strings.EqualFold(a.Key, key) {
			return true
		}
	}
	return false
}

func hasAnyClass(n *html.Node, set map[string]bool) bool {
	for _, cls := range strings.Fields(attrVal(n, "class")) {
		if set[cls] {
			return true
		}
	}
	return false
}

func textOutsideTag(n *html.Node, skipTag string) string {
	var b strings.Builder
	var walk func(*html.Node)
	walk = func(cur *html.Node) {
		if cur.Type == html.ElementNode && cur.Data == skipTag {
			return
		}
		if cur.Type == html.TextNode {
			b.WriteString(cur.Data)
		}
		for c := cur.FirstChild; c != nil; c = c.NextSibling {
			walk(c)
		}
	}
	walk(n)
	return b.String()
}

func plainNodeText(n *html.Node) string {
	var b strings.Builder
	var walk func(*html.Node)
	walk = func(cur *html.Node) {
		if cur.Type == html.TextNode {
			b.WriteString(cur.Data)
		}
		for c := cur.FirstChild; c != nil; c = c.NextSibling {
			walk(c)
		}
	}
	walk(n)
	return b.String()
}

func textSegments(n *html.Node) []string {
	var out []string
	var walk func(*html.Node)
	walk = func(cur *html.Node) {
		if cur.Type == html.TextNode {
			out = append(out, cur.Data)
		}
		for c := cur.FirstChild; c != nil; c = c.NextSibling {
			walk(c)
		}
	}
	walk(n)
	return out
}

func hasElementDescendant(n *html.Node) bool {
	for c := n.FirstChild; c != nil; c = c.NextSibling {
		if c.Type == html.ElementNode {
			return true
		}
	}
	return false
}

func hasBlockDescendant(n *html.Node) bool {
	for c := n.FirstChild; c != nil; c = c.NextSibling {
		if c.Type == html.ElementNode && blocksSet[c.Data] {
			return true
		}
		if hasBlockDescendant(c) {
			return true
		}
	}
	return false
}

func countTag(n *html.Node, tag string) int {
	cnt := 0
	walkElements(n, func(el *html.Node) {
		if el.Data == tag {
			cnt++
		}
	})
	return cnt
}
