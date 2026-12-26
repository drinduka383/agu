// Package text provides multilingual (Latin, Albanian, CJK, mixed-script)
// reading-time estimation, script detection, continuity claims, URL dedupe
// normalization, and word-boundary exclusion matching.
package text

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"html"
	"math"
	"net/url"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf8"

	"golang.org/x/text/unicode/norm"
)

var (
	tagRE       = regexp.MustCompile(`<[^>]+>`)
	wsRE        = regexp.MustCompile(`\s+`)
	bcp47RE     = regexp.MustCompile(`^[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*$`)
	latinTokRE  = regexp.MustCompile(`[a-z0-9]+(?:[./-][a-z0-9]+)*`)
	faqRE       = regexp.MustCompile(`(?i)\b(?:quick answers|frequently asked questions|faq|q\s*&\s*a)\b`)
	questionRE  = regexp.MustCompile(`(?i)^(?:what|who|how|why|when|where|which)\b`)
	bgRE        = regexp.MustCompile(`(?i)^(?:about(?: the company)?|background|overview|history|company profile|the company was founded|founded in|the company is based|the team consists|according to its website|this article)\b`)
	captionRE   = regexp.MustCompile(`(?i)(?:^(?:photo|image|caption|credit|courtesy|figure)\b|\((?:left|right|center|middle|from left|from right)\))`)
	terminalRE  = regexp.MustCompile(`[.!?]["'»”’\)\]]*$`)
	multiTermRE = regexp.MustCompile(`[.!?。！？]["'»”’」』\)\]]*$`)
	numericRE   = regexp.MustCompile(`\d+(?:[.,]\d+)?(?:\s*%|°[CF]?|\b)`)
)

var albanianMarkers = map[string]struct{}{
	"është": {}, "eshte": {}, "për": {}, "në": {}, "të": {}, "dhe": {}, "nga": {}, "që": {}, "një": {},
	"janë": {}, "jane": {}, "duke": {}, "nuk": {}, "por": {}, "edhe": {}, "pas": {}, "para": {},
	"kosovë": {}, "kosova": {}, "kosovës": {}, "prishtinë": {}, "prishtina": {}, "prishtinës": {},
	"shqipëri": {}, "shqipëria": {}, "shqipërisë": {}, "qeveria": {}, "kuvendi": {},
}

var trackingParams = map[string]struct{}{
	"fbclid": {}, "gclid": {}, "yclid": {}, "mc_cid": {}, "mc_eid": {},
	"igshid": {}, "si": {}, "ref": {}, "ref_src": {},
}

var stopwords = func() map[string]struct{} {
	words := strings.Fields(
		"a an and are as at be been being by can could did do does for from had has have he her his " +
			"how in into is it its may more most of on or our said she that the their them then there " +
			"these they this to was we were what when where which who will with would you according " +
			"also today currently " +
			"dhe per nga nje pas pasi por ose edhe nuk prej deri para sipas mbi nen tek jane eshte ishin ishte kane kishte duke",
	)
	m := make(map[string]struct{}, len(words))
	for _, w := range words {
		m[w] = struct{}{}
	}
	return m
}()

var tokenAliases = map[string]string{
	"announced": "announce", "announces": "announce", "announcing": "announce",
	"adopted": "adopt", "adopts": "adopt", "adopting": "adopt",
	"approved": "approve", "approves": "approve", "approving": "approve",
	"rejected": "reject", "rejects": "reject", "rejecting": "reject",
	"released": "release", "releases": "release", "releasing": "release",
	"deployed": "deploy", "deploys": "deploy", "deploying": "deploy",
	"integrated": "integrate", "integrates": "integrate", "integrating": "integrate",
	"connected": "connect", "connects": "connect", "connecting": "connect",
	"planned": "plan", "plans": "plan", "planning": "plan",
	"delayed": "delay", "delays": "delay", "cancelled": "cancel", "canceled": "cancel",
	"completed": "complete", "completes": "complete", "ongoing": "ongo",
}

var noiseSentences = map[string]struct{}{
	"advertisement": {}, "skip to main content": {}, "news & analysis": {}, "products": {},
	"design": {}, "tools": {}, "about us": {}, "aspencore network": {}, "contact us": {},
	"subscribe": {}, "sign in": {}, "menu": {},
}

var claimPatterns = []struct {
	kind string
	re   *regexp.Regexp
}{
	{"release", regexp.MustCompile(`(?i)\b(?:announc\w*|adopt\w*|launch\w*|releas\w*|introduc\w*|unveil\w*|deploy\w*|integrat\w*|connect\w*|partner\w*|acquir\w*|ship\w*)\b`)},
	{"result", regexp.MustCompile(`(?i)\b(?:find\w*|show\w*|demonstrat\w*|achiev\w*|result\w*|perform\w*|outperform\w*|measur\w*|benchmark\w*|improv\w*|reduc\w*|increas\w*|decreas\w*|accelerat\w*)\b`)},
	{"decision", regexp.MustCompile(`(?i)\b(?:decid\w*|approv\w*|reject\w*|vot\w*|elect\w*|select\w*|sett\w*|sign\w*|agre\w*)\b`)},
	{"status", regexp.MustCompile(`(?i)\b(?:availab\w*|delay\w*|cancel\w*|complet\w*|ongo\w*|pending|approv\w*|reject\w*|deplo\w*|releas\w*|open|clos\w*|underway|planned)\b`)},
	{"consequence", regexp.MustCompile(`(?i)\b(?:enabl\w*|allow\w*|lead\w*|result\w*|caus\w*|impact\w*|consequence\w*|mean\w*|because|therefore|lower\w*|higher\w*|faster|slower|risk\w*|cost\w*|benefit\w*)\b`)},
	{"specification", regexp.MustCompile(`(?i)\b(?:up to|at least|specification\w*|specs?\b|\d+(?:\.\d+)?\s*(?:x|%|percent|ghz|mhz|khz|gb|tb|mb|kb|nm|bit|bits|week\w*|month\w*|year\w*|million|billion))`)},
	{"date", regexp.MustCompile(`(?i)\b(?:19|20)\d{2}\b|\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b`)},
}

var claimAnchors = map[string]struct{}{
	"approve": {}, "reject": {}, "pending": {}, "delay": {}, "cancel": {}, "complete": {},
	"ongo": {}, "available": {}, "deploy": {}, "release": {}, "adopt": {}, "launch": {},
	"plan": {}, "open": {}, "close": {}, "underway": {},
}

// Claim represents a normalized factual claim used for cross-day update detection.
type Claim struct {
	Kind   string   `json:"kind"`
	Tokens []string `json:"tokens"`
	Text   string   `json:"text"`
}

func isHan(r rune) bool {
	return (r >= 0x3400 && r <= 0x4dbf) || (r >= 0x4e00 && r <= 0x9fff) || (r >= 0xf900 && r <= 0xfaff)
}

func isKana(r rune) bool { return r >= 0x3040 && r <= 0x30ff }

func isHangul(r rune) bool { return r >= 0xac00 && r <= 0xd7af }

func IsCJK(r rune) bool { return isHan(r) || isKana(r) || isHangul(r) }

func isWordRune(r rune) bool { return unicode.IsLetter(r) || unicode.IsDigit(r) || r == '_' }

// PlainText strips HTML tags, unescapes entities, and collapses whitespace.
func PlainText(value string) string {
	if value == "" {
		return ""
	}
	stripped := tagRE.ReplaceAllString(value, " ")
	unescaped := html.UnescapeString(stripped)
	return strings.TrimSpace(wsRE.ReplaceAllString(unescaped, " "))
}

// ScriptCounts returns (nonCJKWordCount, cjkCharCount) for plain or HTML text.
func ScriptCounts(s string) (int, int) {
	cleaned := PlainText(s)
	if cleaned == "" {
		return 0, 0
	}
	cjk := 0
	var nonCJK strings.Builder
	nonCJK.Grow(len(cleaned))
	for _, r := range cleaned {
		if IsCJK(r) {
			cjk++
			nonCJK.WriteByte(' ')
		} else {
			nonCJK.WriteRune(r)
		}
	}
	words := countUnicodeWords(nonCJK.String())
	return words, cjk
}

func countUnicodeWords(s string) int {
	count := 0
	inWord := false
	for _, r := range s {
		if isWordRune(r) {
			if !inWord {
				count++
				inWord = true
			}
		} else if r == '\'' || r == '-' {
			// Keep apostrophes/hyphens inside words if already in a word.
			continue
		} else {
			inWord = false
		}
	}
	return count
}

// EffectiveWordCount returns Latin/Unicode words plus CJK character word-equivalents.
func EffectiveWordCount(s string) int {
	words, cjk := ScriptCounts(s)
	if cjk == 0 {
		return words
	}
	return words + int(math.Ceil(float64(cjk)*200.0/450.0))
}

// EstimateReadingSeconds estimates reading duration accurately across Latin and CJK scripts.
func EstimateReadingSeconds(s string, wordsPerMinute, cjkCharsPerMinute int) int {
	if wordsPerMinute <= 0 {
		wordsPerMinute = 200
	}
	if cjkCharsPerMinute <= 0 {
		cjkCharsPerMinute = 450
	}
	words, cjk := ScriptCounts(s)
	if cjk == 0 {
		secs := int(math.Ceil(float64(words) * 60.0 / float64(wordsPerMinute)))
		if secs < 1 {
			return 1
		}
		return secs
	}
	secs := (float64(words)*60.0)/float64(wordsPerMinute) + (float64(cjk)*60.0)/float64(cjkCharsPerMinute)
	out := int(math.Ceil(secs))
	if out < 1 {
		return 1
	}
	return out
}

// EstimateReadingMinutes estimates reading duration in whole minutes (minimum 1).
func EstimateReadingMinutes(bodyXHTML string, wordsPerMinute, cjkCharsPerMinute int) int {
	if wordsPerMinute <= 0 {
		wordsPerMinute = 220
	}
	if cjkCharsPerMinute <= 0 {
		cjkCharsPerMinute = 450
	}
	words, cjk := ScriptCounts(bodyXHTML)
	if cjk == 0 {
		m := (words + wordsPerMinute - 1) / wordsPerMinute
		if m < 1 {
			return 1
		}
		return m
	}
	m := int(math.Ceil(float64(words)/float64(wordsPerMinute) + float64(cjk)/float64(cjkCharsPerMinute)))
	if m < 1 {
		return 1
	}
	return m
}

// NormalizeLanguageTag validates and normalizes a BCP-47 tag (e.g. "zh_hans" -> "zh-Hans").
func NormalizeLanguageTag(value string) (string, bool) {
	cleaned := strings.ReplaceAll(strings.TrimSpace(value), "_", "-")
	if cleaned == "" || !bcp47RE.MatchString(cleaned) {
		return "", false
	}
	parts := strings.Split(cleaned, "-")
	out := make([]string, len(parts))
	out[0] = strings.ToLower(parts[0])
	for i := 1; i < len(parts); i++ {
		p := parts[i]
		isAlpha := true
		for _, r := range p {
			if !((r >= 'a' && r <= 'z') || (r >= 'A' && r <= 'Z')) {
				isAlpha = false
				break
			}
		}
		switch {
		case len(p) == 4 && isAlpha:
			out[i] = strings.ToUpper(p[:1]) + strings.ToLower(p[1:])
		case len(p) == 2 && isAlpha:
			out[i] = strings.ToUpper(p)
		default:
			out[i] = strings.ToLower(p)
		}
	}
	return strings.Join(out, "-"), true
}

// BaseLang returns the primary lowercase language subtag (e.g. "zh-Hans" -> "zh").
func BaseLang(tag string) string {
	if tag == "" {
		return "en"
	}
	base, _, _ := strings.Cut(tag, "-")
	return strings.ToLower(base)
}

// DetectScriptLanguage deterministically detects script or Albanian for untagged entries.
func DetectScriptLanguage(s, fallback string) string {
	fb, ok := NormalizeLanguageTag(fallback)
	if !ok {
		fb = "en"
	}
	cleaned := PlainText(s)
	total, kana, hangul, han, cyrillic, arabic := 0, 0, 0, 0, 0, 0
	hasSerbian := false
	for _, r := range cleaned {
		if unicode.IsLetter(r) {
			total++
		}
		switch {
		case isKana(r):
			kana++
		case isHangul(r):
			hangul++
		case isHan(r):
			han++
		case r >= 0x0400 && r <= 0x04ff:
			cyrillic++
			lr := unicode.ToLower(r)
			if strings.ContainsRune("ђјљњћџ", lr) {
				hasSerbian = true
			}
		case r >= 0x0600 && r <= 0x06ff:
			arabic++
		}
	}
	if total < 6 {
		return fb
	}
	ft := float64(total)
	switch {
	case float64(kana)/ft >= 0.15:
		return "ja"
	case float64(hangul)/ft >= 0.20:
		return "ko"
	case float64(han)/ft >= 0.15:
		return "zh"
	case float64(cyrillic)/ft >= 0.30:
		if hasSerbian {
			return "sr"
		}
		return "ru"
	case float64(arabic)/ft >= 0.30:
		return "ar"
	}
	lowered := strings.ToLower(cleaned)
	wordSet := extractLowerWordSet(lowered)
	sqHits := 0
	for w := range wordSet {
		if _, exists := albanianMarkers[w]; exists {
			sqHits++
		}
	}
	diacritics := strings.Count(lowered, "ë") + strings.Count(lowered, "ç")
	if sqHits >= 3 || (sqHits >= 2 && diacritics >= 2) {
		return "sq"
	}
	return fb
}

func extractLowerWordSet(s string) map[string]struct{} {
	out := make(map[string]struct{})
	var cur strings.Builder
	flush := func() {
		if cur.Len() > 0 {
			out[cur.String()] = struct{}{}
			cur.Reset()
		}
	}
	for _, r := range s {
		if isWordRune(r) || r == '\'' || r == '-' {
			cur.WriteRune(r)
		} else {
			flush()
		}
	}
	flush()
	return out
}

// MatchesExclusionTerm performs word-boundary matching (with optional trailing 's')
// for Latin scripts and substring matching for CJK terms.
func MatchesExclusionTerm(term, content string) bool {
	folded := strings.ToLower(strings.TrimSpace(term))
	if folded == "" || content == "" {
		return false
	}
	return MatchesExclusionTermFolded(folded, strings.ToLower(content))
}

// MatchesExclusionTermFolded matches a pre-lowercased exclusion term against pre-lowercased content.
func MatchesExclusionTermFolded(foldedTerm, foldedContent string) bool {
	if foldedTerm == "" || foldedContent == "" {
		return false
	}
	for _, r := range foldedTerm {
		if IsCJK(r) {
			return strings.Contains(foldedContent, foldedTerm)
		}
	}
	return hasBoundaryTerm(foldedContent, foldedTerm, true)
}

// HasWordBoundaryTerm checks if foldedTerm appears in foldedHaystack with non-word boundaries.
func HasWordBoundaryTerm(foldedHaystack, foldedTerm string) bool {
	return hasBoundaryTerm(foldedHaystack, foldedTerm, false)
}

func hasBoundaryTerm(haystack, term string, allowPluralS bool) bool {
	if term == "" || haystack == "" {
		return false
	}
	start := 0
	for {
		idx := strings.Index(haystack[start:], term)
		if idx < 0 {
			return false
		}
		pos := start + idx
		end := pos + len(term)
		leftOK := true
		if pos > 0 {
			r, _ := decodeLastRune(haystack[:pos])
			leftOK = !isWordRune(r)
		}
		if leftOK {
			if end == len(haystack) {
				return true
			}
			nextR, nextSize := decodeFirstRune(haystack[end:])
			if !isWordRune(nextR) {
				return true
			}
			if allowPluralS && nextR == 's' {
				afterS := end + nextSize
				if afterS == len(haystack) {
					return true
				}
				r2, _ := decodeFirstRune(haystack[afterS:])
				if !isWordRune(r2) {
					return true
				}
			}
		}
		start = pos + 1
		if start >= len(haystack) {
			return false
		}
	}
}

func decodeFirstRune(s string) (rune, int) {
	return utf8.DecodeRuneInString(s)
}

func decodeLastRune(s string) (rune, int) {
	return utf8.DecodeLastRuneInString(s)
}

// DedupeURLKey normalizes an HTTP(S) URL by stripping www., trailing slash,
// fragment, and tracking query parameters for cross-provider deduplication.
func DedupeURLKey(raw string) string {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return ""
	}
	u, err := url.Parse(trimmed)
	if err != nil {
		return ""
	}
	scheme := strings.ToLower(u.Scheme)
	if scheme != "http" && scheme != "https" {
		return ""
	}
	host := strings.TrimPrefix(strings.TrimRight(strings.ToLower(u.Hostname()), "."), "www.")
	if host == "" {
		return ""
	}
	path := strings.TrimRight(u.Path, "/")
	if path == "" {
		path = "/"
	}
	rawQuery := u.Query()
	kept := url.Values{}
	for k, vals := range rawQuery {
		lk := strings.ToLower(k)
		if strings.HasPrefix(lk, "utm_") {
			continue
		}
		if _, drop := trackingParams[lk]; drop {
			continue
		}
		for _, v := range vals {
			if v != "" {
				kept.Add(k, v)
			}
		}
	}
	out := &url.URL{
		Scheme:   "https",
		Host:     host,
		Path:     path,
		RawQuery: kept.Encode(),
	}
	return out.String()
}

// CanonicalSourceURL validates an HTTP(S) URL and strips default ports and fragments.
func CanonicalSourceURL(raw string) string {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return ""
	}
	u, err := url.Parse(trimmed)
	if err != nil {
		return ""
	}
	scheme := strings.ToLower(u.Scheme)
	if (scheme != "http" && scheme != "https") || u.Hostname() == "" || u.User != nil {
		return ""
	}
	host := strings.TrimRight(strings.ToLower(u.Hostname()), ".")
	port := u.Port()
	netloc := host
	if strings.Contains(host, ":") {
		netloc = "[" + host + "]"
	}
	if port != "" && !((scheme == "http" && port == "80") || (scheme == "https" && port == "443")) {
		netloc += ":" + port
	}
	path := strings.TrimRight(u.Path, "/")
	if path == "" {
		path = "/"
	}
	return (&url.URL{
		Scheme:   scheme,
		Host:     netloc,
		Path:     path,
		RawQuery: u.RawQuery,
	}).String()
}

func canonicalToken(tok string) string {
	if mapped, ok := tokenAliases[tok]; ok {
		tok = mapped
	}
	switch {
	case strings.HasSuffix(tok, "ies") && len(tok) > 4:
		tok = tok[:len(tok)-3] + "y"
	case strings.HasSuffix(tok, "ing") && len(tok) > 5:
		tok = tok[:len(tok)-3]
	case strings.HasSuffix(tok, "ed") && len(tok) > 4:
		tok = tok[:len(tok)-2]
	case strings.HasSuffix(tok, "s") && !strings.HasSuffix(tok, "ss") && len(tok) > 4:
		tok = tok[:len(tok)-1]
	}
	if mapped, ok := tokenAliases[tok]; ok {
		return mapped
	}
	return tok
}

func foldLatin(s string) string {
	decomposed := norm.NFKD.String(s)
	var b strings.Builder
	b.Grow(len(decomposed))
	for _, r := range decomposed {
		if !unicode.Is(unicode.Mn, r) {
			b.WriteRune(r)
		}
	}
	return b.String()
}

func cjkBigrams(s string) []string {
	var out []string
	var run []rune
	flush := func() {
		if len(run) == 1 {
			out = append(out, string(run[0]))
		} else if len(run) > 1 {
			for i := 0; i < len(run)-1; i++ {
				out = append(out, string(run[i:i+2]))
			}
		}
		run = run[:0]
	}
	for _, r := range s {
		if IsCJK(r) {
			run = append(run, r)
		} else {
			flush()
		}
	}
	flush()
	return out
}

func isASCII(s string) bool {
	for i := 0; i < len(s); i++ {
		if s[i] >= 0x80 {
			return false
		}
	}
	return true
}

// NormalizedTokens extracts sorted canonical Latin + CJK bigram tokens for continuity & dedupe.
func NormalizedTokens(s string) []string {
	set := make(map[string]struct{})
	if isASCII(s) {
		for _, raw := range latinTokRE.FindAllString(strings.ToLower(s), -1) {
			tok := canonicalToken(raw)
			if len(tok) > 2 {
				if _, stop := stopwords[tok]; !stop {
					set[tok] = struct{}{}
				}
			}
		}
	} else {
		nfkc := strings.ToLower(norm.NFKC.String(s))
		folded := foldLatin(nfkc)
		for _, raw := range latinTokRE.FindAllString(folded, -1) {
			tok := canonicalToken(raw)
			if len(tok) > 2 {
				if _, stop := stopwords[tok]; !stop {
					set[tok] = struct{}{}
				}
			}
		}
		for _, bg := range cjkBigrams(nfkc) {
			set[bg] = struct{}{}
		}
	}
	out := make([]string, 0, len(set))
	for k := range set {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

// TitleTokens returns a set of multilingual normalized tokens for headline deduplication.
func TitleTokens(s string) map[string]struct{} {
	toks := NormalizedTokens(s)
	out := make(map[string]struct{}, len(toks))
	for _, t := range toks {
		out[t] = struct{}{}
	}
	return out
}

// TokenJaccard computes Jaccard similarity between two token sets.
func TokenJaccard(left, right map[string]struct{}) float64 {
	if len(left) == 0 || len(right) == 0 {
		return 0
	}
	inter := 0
	for k := range left {
		if _, ok := right[k]; ok {
			inter++
		}
	}
	union := len(left) + len(right) - inter
	if union == 0 {
		return 0
	}
	return float64(inter) / float64(union)
}

func splitSentences(s string, multilingual bool) []string {
	var parts []string
	var cur strings.Builder
	flush := func() {
		t := strings.TrimSpace(cur.String())
		if t != "" {
			parts = append(parts, t)
		}
		cur.Reset()
	}
	runes := []rune(s)
	for i := 0; i < len(runes); i++ {
		r := runes[i]
		if r == '\n' {
			flush()
			continue
		}
		cur.WriteRune(r)
		if (r == '.' || r == '!' || r == '?') && i+1 < len(runes) && unicode.IsSpace(runes[i+1]) {
			flush()
		} else if multilingual && (r == '。' || r == '！' || r == '？') {
			flush()
		}
	}
	flush()
	return parts
}

func sortClaims(m map[string]Claim) []Claim {
	out := make([]Claim, 0, len(m))
	for _, c := range m {
		out = append(out, c)
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].Kind != out[j].Kind {
			return out[i].Kind < out[j].Kind
		}
		return strings.Join(out[i].Tokens, "\x00") < strings.Join(out[j].Tokens, "\x00")
	})
	return out
}

// MaterialUpdateClaims extracts conservative, order-independent English event claims.
func MaterialUpdateClaims(s string) []Claim {
	claims := make(map[string]Claim)
	for _, part := range splitSentences(s, false) {
		normPart := part
		if !isASCII(part) {
			normPart = norm.NFKC.String(part)
		}
		normalized := strings.Join(strings.Fields(normPart), " ")
		lowered := strings.ToLower(normalized)
		if faqRE.MatchString(normalized) || questionRE.MatchString(normalized) {
			break
		}
		if normalized == "" || bgRE.MatchString(normalized) || captionRE.MatchString(normalized) ||
			!terminalRE.MatchString(normalized) ||
			strings.HasPrefix(lowered, "skip to ") || strings.HasPrefix(lowered, "news the ") ||
			strings.HasPrefix(lowered, "the trusted news ") {
			continue
		}
		if _, noisy := noiseSentences[lowered]; noisy {
			continue
		}
		var kinds []string
		for _, kp := range claimPatterns {
			if kp.re.MatchString(normalized) {
				kinds = append(kinds, kp.kind)
			}
		}
		if len(kinds) == 0 {
			continue
		}
		toks := NormalizedTokens(normalized)
		if len(toks) < 3 {
			continue
		}
		kind := strings.Join(kinds, "+")
		key := kind + "|" + strings.Join(toks, " ")
		if _, exists := claims[key]; !exists {
			claims[key] = Claim{Kind: kind, Tokens: toks, Text: normalized}
		}
	}
	return sortClaims(claims)
}

// MultilingualUpdateClaims extracts factual update claims across English, Albanian, CJK, etc.
func MultilingualUpdateClaims(s, language string) []Claim {
	if BaseLang(language) == "en" {
		return MaterialUpdateClaims(s)
	}
	claims := make(map[string]Claim)
	for _, part := range splitSentences(s, true) {
		normPart := part
		if !isASCII(part) {
			normPart = norm.NFKC.String(part)
		}
		normalized := strings.Join(strings.Fields(normPart), " ")
		if normalized == "" || strings.HasSuffix(normalized, "?") || strings.HasSuffix(normalized, "？") {
			continue
		}
		lowered := strings.ToLower(normalized)
		if _, noisy := noiseSentences[lowered]; noisy || captionRE.MatchString(normalized) || !multiTermRE.MatchString(normalized) {
			continue
		}
		toks := NormalizedTokens(normalized)
		if len(toks) < 4 {
			continue
		}
		kind := "statement"
		if numericRE.MatchString(normalized) {
			kind = "quantitative"
		}
		key := kind + "|" + strings.Join(toks, " ")
		if _, exists := claims[key]; !exists {
			claims[key] = Claim{Kind: kind, Tokens: toks, Text: normalized}
		}
	}
	return sortClaims(claims)
}

// UpdateFingerprint computes a deterministic SHA-256 fingerprint of extracted claims.
func UpdateFingerprint(claims []Claim) string {
	type slim struct {
		Kind   string   `json:"kind"`
		Tokens []string `json:"tokens"`
	}
	items := make([]slim, len(claims))
	for i, c := range claims {
		items[i] = slim{Kind: c.Kind, Tokens: c.Tokens}
	}
	raw, _ := json.Marshal(struct {
		Claims  []slim `json:"claims"`
		Version int    `json:"version"`
	}{Claims: items, Version: 1})
	sum := sha256.Sum256(raw)
	return hex.EncodeToString(sum[:])
}

func claimAnchorSet(c Claim) map[string]struct{} {
	out := make(map[string]struct{})
	for _, tok := range c.Tokens {
		if _, ok := claimAnchors[tok]; ok {
			out[tok] = struct{}{}
			continue
		}
		for _, r := range tok {
			if r >= '0' && r <= '9' {
				out[tok] = struct{}{}
				break
			}
		}
	}
	return out
}

func tokenOverlap(a, b []string) int {
	set := make(map[string]struct{}, len(b))
	for _, t := range b {
		set[t] = struct{}{}
	}
	n := 0
	for _, t := range a {
		if _, ok := set[t]; ok {
			n++
		}
	}
	return n
}

func claimsMatch(cur, prev Claim) bool {
	overlap := tokenOverlap(cur.Tokens, prev.Tokens)
	if overlap < 3 {
		return false
	}
	minLen := len(cur.Tokens)
	if len(prev.Tokens) < minLen {
		minLen = len(prev.Tokens)
	}
	union := len(cur.Tokens) + len(prev.Tokens) - overlap
	return float64(overlap)/float64(minLen) >= 0.7 && float64(overlap)/float64(union) >= 0.45
}

// NewUpdateClaims returns claims in current that represent material new facts vs previous.
func NewUpdateClaims(current, previous []Claim) []Claim {
	var out []Claim
	for _, c := range current {
		bestIdx := -1
		bestOverlap := -1
		for i, old := range previous {
			if claimsMatch(c, old) {
				if ov := tokenOverlap(c.Tokens, old.Tokens); ov > bestOverlap {
					bestOverlap = ov
					bestIdx = i
				}
			}
		}
		if bestIdx < 0 {
			out = append(out, c)
			continue
		}
		curAnchors := claimAnchorSet(c)
		oldAnchors := claimAnchorSet(previous[bestIdx])
		hasNewAnchor := false
		for a := range curAnchors {
			if _, ok := oldAnchors[a]; !ok {
				hasNewAnchor = true
				break
			}
		}
		if hasNewAnchor {
			out = append(out, c)
		}
	}
	return out
}

// MergeUpdateClaims merges previous and new claims deterministically without duplicates.
func MergeUpdateClaims(previous, incoming []Claim) []Claim {
	merged := make(map[string]Claim, len(previous)+len(incoming))
	for _, c := range previous {
		key := c.Kind + "|" + strings.Join(c.Tokens, " ")
		if _, ok := merged[key]; !ok {
			merged[key] = c
		}
	}
	for _, c := range incoming {
		key := c.Kind + "|" + strings.Join(c.Tokens, " ")
		if _, ok := merged[key]; !ok {
			merged[key] = c
		}
	}
	return sortClaims(merged)
}

// ParseIntSafe parses an integer string strictly without whitespace/signs tricks.
func ParseIntSafe(s string) (int, bool) {
	v, err := strconv.Atoi(strings.TrimSpace(s))
	return v, err == nil
}
