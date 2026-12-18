// Package render provides structured Story XHTML rendering, LaTeX inline math
// formatting, calm morning prose normalization, editorial information value,
// and profile relevance scoring.
package render

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	stdhtml "html"
	"math"
	"net/url"
	"regexp"
	"sort"
	"strings"
	"time"
	"unicode"

	"golang.org/x/net/html"
	"golang.org/x/net/html/atom"

	"github.com/drinduka383/agu/internal/config"
	"github.com/drinduka383/agu/internal/discovery"
	"github.com/drinduka383/agu/internal/kagi"
	"github.com/drinduka383/agu/internal/model"
	"github.com/drinduka383/agu/internal/text"
)

const (
	navigationTitleLimit = 56
	codeNoteText         = "This article includes a code example in the original source."
)

var (
	navTrailingWords = map[string]bool{
		"a": true, "an": true, "and": true, "as": true, "at": true, "by": true,
		"for": true, "from": true, "in": true, "of": true, "on": true, "or": true,
		"the": true, "to": true, "via": true, "with": true,
	}
	latexFormatting = map[string]string{
		"emph": "em", "textit": "em", "textbf": "strong", "texttt": "code",
	}
	greekSymbols = map[string]string{
		"alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε",
		"varepsilon": "ϵ", "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ",
		"iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ",
		"pi": "π", "varpi": "ϖ", "rho": "ρ", "varrho": "ϱ", "sigma": "σ",
		"varsigma": "ς", "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "ϕ",
		"chi": "χ", "psi": "ψ", "omega": "ω", "Gamma": "Γ", "Delta": "Δ",
		"Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ",
		"Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
	}
	mathSymbols = map[string]string{
		"%": "%", "times": "×", "cdot": "·", "pm": "±", "leq": "≤",
		"geq": "≥", "neq": "≠", "approx": "≈", "infty": "∞", "to": "→",
	}
	mathOpSymbols = map[string]bool{"×": true, "·": true, "±": true, "≤": true, "≥": true, "≠": true, "≈": true, "→": true}
	sourceLabels  = map[string]string{
		"prishtinainsight.com": "Prishtina Insight",
		"telegrafi.com":        "Telegrafi",
		"rferl.org":            "RFE/RL",
		"evropaelire.org":      "Radio Evropa e Lirë",
		"kallxo.com":           "KALLXO.com",
		"science.nasa.gov":     "NASA",
		"phys.org":             "Phys.org",
		"theverge.com":         "The Verge",
	}
	abstractProviders = map[string]bool{
		"arxiv": true, "pubmed": true, "openalex": true, "eric": true, "plos": true,
	}
	emphasisTags = map[string]bool{"strong": true, "b": true, "em": true, "i": true}
	strongTags   = map[string]bool{"strong": true, "b": true}
	italicTags   = map[string]bool{"em": true, "i": true}
	headingTags  = map[string]bool{"h1": true, "h2": true, "h3": true, "h4": true, "h5": true, "h6": true}
	proseBlocks  = map[string]bool{"h1": true, "h2": true, "h3": true, "h4": true, "h5": true, "h6": true, "p": true, "li": true, "blockquote": true}

	doiRE             = regexp.MustCompile(`(?i)10\.\d{4,9}/[^\s<>"']+`)
	danglingCiteRE    = regexp.MustCompile(`\s*\[[A-Za-z0-9][A-Za-z0-9.\-]*\.[A-Za-z]{2,}#\d+\]`)
	weirdSpaceRE      = regexp.MustCompile("[\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000\ufeff]+")
	zeroWidthRE       = regexp.MustCompile("[\u200b\u200c\u200d\u2060]+")
	aiMechanismRE     = regexp.MustCompile(`(?i)\b(?:agentic|algorithm|architecture|benchmark|compiler|dataset|diffusion|distillation|embodied|fine[- ]tun(?:e|ed|ing)|gpu|inference|interpretability|latency|lora|machine learning|model training|model weights|multimodal|neural network|npu|open[- ]weight|parameter|pretrain(?:ed|ing)?|quantiz(?:ation|ed)|reasoning model|rlhf|robot learning|tokenizer|tpu|transformer|vram)\b`)
	quantitativeRE    = regexp.MustCompile(`(?i)\b\d[\d,.]*(?:%|°[CF]?|\s*(?:ms|s|hz|khz|mhz|ghz|mm|cm|m|kg|nm|gb|tb))?\b`)
	pointLabelRE      = regexp.MustCompile(`(?s)^([A-Za-z0-9][A-Za-z0-9 .%/-]{1,36}):\s+(.+)$`)
	wsRE              = regexp.MustCompile(`[ \t\r\n]+`)
	punctBeforeRE     = regexp.MustCompile(` +([,;:!?%])`)
	openBracketRE     = regexp.MustCompile(`([(\[{«]) +`)
	closeBracketRE    = regexp.MustCompile(` +([)\]}»])`)
	curlyQuoteRE      = regexp.MustCompile(`“ +([^”]+?) *”`)
	latexCmdRE        = regexp.MustCompile(`^\\([A-Za-z]+|.)`)
	latexFmtRE        = regexp.MustCompile(`^\\(emph|textit|textbf|texttt)\{`)
	quickWordRE       = regexp.MustCompile(`[\p{L}\p{N}_]{3,}`)
	ccBy4RE           = regexp.MustCompile(`(?i)\b(?:creative commons attribution|cc by) 4\.0\b`)
	ccRestrictRE      = regexp.MustCompile(`(?i)\b(?:nc|nd|sa)\b`)
	codeIntroRE       = regexp.MustCompile(`(?i)^(?:the following code|here is (?:a |the )?code example)\b`)
	moreInfoPromptRE  = regexp.MustCompile(`(?i)For (?:more|additional) information\b[^.!?]*, visit:\s*$`)
	registerLabelRE   = regexp.MustCompile(`(?i)\b(?:form|register|registration|rsvp)\b`)
	registerContextRE = regexp.MustCompile(`(?i)\b(?:register|registration|rsvp)\b`)
)

// HasAIMechanism requires a technical AI mechanism in the headline or >=2 distinct mechanisms in body.
func HasAIMechanism(body, title string) bool {
	if title != "" && aiMechanismRE.MatchString(title) {
		return true
	}
	seen := map[string]bool{}
	for _, m := range aiMechanismRE.FindAllString(body, -1) {
		seen[strings.ToLower(m)] = true
		if len(seen) >= 2 {
			return true
		}
	}
	return false
}

// NavigationTitle creates a faithful, word-safe TOC label for long headlines.
func NavigationTitle(title string) string {
	runes := []rune(title)
	if len(runes) <= navigationTitleLimit {
		return ""
	}
	val := strings.TrimRight(title, ".")
	fields := strings.Fields(val)
	firstWord := val
	if len(fields) > 0 {
		firstWord = fields[0]
	}
	if len([]rune(firstWord)) >= navigationTitleLimit {
		return firstWord + "…"
	}
	prefix := string([]rune(val)[:navigationTitleLimit-1])
	if idx := strings.LastIndexByte(prefix, ' '); idx > 0 {
		prefix = prefix[:idx]
	}
	clipped := strings.TrimRight(prefix, " ,:;—-")
	for clipped != "" {
		parts := strings.Fields(clipped)
		if len(parts) == 0 || !navTrailingWords[strings.ToLower(parts[len(parts)-1])] {
			break
		}
		if idx := strings.LastIndexByte(clipped, ' '); idx > 0 {
			clipped = strings.TrimRight(clipped[:idx], " ,:;—-")
		} else {
			clipped = ""
		}
	}
	if clipped == "" {
		return firstWord + "…"
	}
	return clipped + "…"
}

func closingBrace(s string, start int) int {
	depth := 0
	for i := start; i < len(s); {
		if s[i] == '\\' {
			i += 2
			continue
		}
		if s[i] == '{' {
			depth++
		} else if s[i] == '}' {
			depth--
			if depth == 0 {
				return i
			}
		}
		i++
	}
	return -1
}

func mathAtom(s string, start int) (string, int, bool) {
	if start >= len(s) {
		return "", start, false
	}
	if s[start] == '\\' {
		m := latexCmdRE.FindStringSubmatchIndex(s[start:])
		if m == nil {
			return "", start, false
		}
		cmd := s[start+m[2] : start+m[3]]
		sym, ok := greekSymbols[cmd]
		if !ok {
			sym, ok = mathSymbols[cmd]
		}
		if !ok {
			return "", start, false
		}
		return xmlEscape(sym), start + m[1], true
	}
	if s[start] == '{' {
		end := closingBrace(s, start)
		if end < 0 {
			return "", start, false
		}
		rendered, ok := simpleMathXHTML(s[start+1 : end])
		if !ok {
			return "", start, false
		}
		return rendered, end + 1, true
	}
	r := rune(s[start])
	if unicode.IsLetter(r) || unicode.IsDigit(r) {
		end := start + 1
		for end < len(s) && (unicode.IsLetter(rune(s[end])) || unicode.IsDigit(rune(s[end]))) {
			end++
		}
		return xmlEscape(s[start:end]), end, true
	}
	return "", start, false
}

func simpleMathXHTML(s string) (string, bool) {
	var out strings.Builder
	i := 0
	hasBase := false
	prevVal := false
	for i < len(s) {
		ch := s[i]
		if ch == ' ' || ch == '\t' || ch == '\n' || ch == '\r' {
			next := i + 1
			for next < len(s) && (s[next] == ' ' || s[next] == '\t' || s[next] == '\n' || s[next] == '\r') {
				next++
			}
			if prevVal && next < len(s) {
				nextOp := false
				if s[next] == '\\' {
					if m := latexCmdRE.FindStringSubmatchIndex(s[next:]); m != nil {
						cmd := s[next+m[2] : next+m[3]]
						if sym, ok := mathSymbols[cmd]; ok && mathOpSymbols[sym] {
							nextOp = true
						}
					}
				}
				if !nextOp && (unicode.IsLetter(rune(s[next])) || unicode.IsDigit(rune(s[next])) || strings.ContainsRune(`\([{`, rune(s[next]))) {
					return "", false
				}
			}
			out.WriteByte(' ')
			i++
			continue
		}
		if ch == '_' || ch == '^' {
			atomStr, next, ok := mathAtom(s, i+1)
			if !ok || (ch == '_' && !hasBase) {
				return "", false
			}
			tag := "sup"
			if ch == '_' {
				tag = "sub"
			}
			out.WriteString("<" + tag + ">" + atomStr + "</" + tag + ">")
			i = next
			hasBase = true
			prevVal = true
			continue
		}
		if strings.ContainsRune("()[]{}.,=+-*/|", rune(ch)) {
			out.WriteString(xmlEscape(string(ch)))
			i++
			hasBase = strings.ContainsRune(")]}.", rune(ch))
			prevVal = strings.ContainsRune(")]}", rune(ch))
			continue
		}
		atomStr, next, ok := mathAtom(s, i)
		if !ok {
			return "", false
		}
		out.WriteString(atomStr)
		i = next
		hasBase = true
		prevVal = !mathOpSymbols[atomStr]
	}
	return out.String(), true
}

func looksLikeLatexMath(expr string) bool {
	trimmed := strings.TrimSpace(expr)
	if trimmed == "" || strings.ContainsRune("+-*/,;:", rune(trimmed[len(trimmed)-1])) {
		return false
	}
	if strings.ContainsAny(trimmed, `\_^=`) {
		return true
	}
	for _, r := range trimmed {
		if unicode.IsLetter(r) {
			return true
		}
	}
	return false
}

// LatexInlineXHTML converts safe inline LaTeX math and text commands to clean XHTML.
func LatexInlineXHTML(s string) string {
	if !strings.ContainsAny(s, `\$`) {
		return xmlEscape(s)
	}
	var out strings.Builder
	i := 0
	for i < len(s) {
		pos := strings.IndexAny(s[i:], `\$`)
		if pos < 0 {
			out.WriteString(xmlEscape(s[i:]))
			break
		}
		if pos > 0 {
			out.WriteString(xmlEscape(s[i : i+pos]))
		}
		i += pos
		if strings.HasPrefix(s[i:], `\%`) {
			out.WriteByte('%')
			i += 2
			continue
		}
		if s[i] == '\\' {
			if m := latexFmtRE.FindStringSubmatchIndex(s[i:]); m != nil {
				cmd := s[i+m[2] : i+m[3]]
				groupStart := i + m[1] - 1
				groupEnd := closingBrace(s, groupStart)
				if groupEnd >= 0 {
					tag := latexFormatting[cmd]
					out.WriteString("<" + tag + ">" + LatexInlineXHTML(s[groupStart+1:groupEnd]) + "</" + tag + ">")
					i = groupEnd + 1
					continue
				}
			}
		}
		if s[i] == '$' {
			endRel := strings.IndexByte(s[i+1:], '$')
			if endRel >= 0 {
				end := i + 1 + endRel
				expr := s[i+1 : end]
				if looksLikeLatexMath(expr) {
					if rendered, ok := simpleMathXHTML(expr); ok {
						out.WriteString(rendered)
						i = end + 1
						continue
					}
					if strings.ContainsAny(expr, `\_^`) {
						out.WriteString(`<code class="math-fallback">` + xmlEscape(s[i:end+1]) + `</code>`)
						i = end + 1
						continue
					}
				}
			}
		}
		out.WriteString(xmlEscape(string(s[i])))
		i++
	}
	return out.String()
}

func sourceLabel(it model.Item) string {
	host := ""
	if u, err := url.Parse(it.CanonicalURL); err == nil {
		host = strings.TrimPrefix(strings.ToLower(u.Hostname()), "www.")
	}
	if lbl, ok := sourceLabels[host]; ok {
		return lbl
	}
	if it.SourceName != "" {
		return it.SourceName
	}
	if host != "" {
		return host
	}
	return "Source"
}

func uniqueStorySources(story model.Story) []model.Item {
	var out []model.Item
	seen := map[string]bool{}
	for _, it := range story.SourceItems {
		if it.CanonicalURL == "" {
			continue
		}
		host := ""
		if u, err := url.Parse(it.CanonicalURL); err == nil {
			host = strings.TrimPrefix(strings.ToLower(u.Hostname()), "www.")
		}
		if seen[host] {
			continue
		}
		seen[host] = true
		out = append(out, it)
	}
	return out
}

// StorySourceLabel returns the reader-facing provenance label.
func StorySourceLabel(story model.Story, providerKind string) string {
	provider := providerKind
	if len(story.Provenance) > 0 && story.Provenance[0].SourceSystem != "" {
		provider = story.Provenance[0].SourceSystem
	}
	unique := uniqueStorySources(story)
	lead := provider
	if len(unique) > 0 {
		lead = sourceLabel(unique[0])
	} else if len(story.SourceItems) > 0 {
		lead = sourceLabel(story.SourceItems[0])
	}
	if providerKind == "kagi" {
		extra := len(unique) - 1
		if lead != "" && !strings.EqualFold(lead, "kagi") {
			if extra > 0 {
				return fmt.Sprintf("Kagi brief · %s (+%d)", lead, extra)
			}
			return "Kagi brief · " + lead
		}
		return "Kagi brief"
	}
	if providerKind == "research" && abstractProviders[strings.ToLower(provider)] {
		if !strings.Contains(strings.ToLower(lead), "abstract") {
			return lead + " abstract"
		}
	}
	return lead
}

func cleanProseText(s string) string {
	s = zeroWidthRE.ReplaceAllString(s, "")
	s = weirdSpaceRE.ReplaceAllString(s, " ")
	s = wsRE.ReplaceAllString(s, " ")
	s = punctBeforeRE.ReplaceAllString(s, "$1")
	// Remove spaces before period unless followed by digit or another dot (RE2-safe loop).
	for {
		idx := strings.Index(s, " .")
		if idx < 0 {
			break
		}
		nextIdx := idx + 2
		if nextIdx < len(s) && (s[nextIdx] == '.' || (s[nextIdx] >= '0' && s[nextIdx] <= '9')) {
			break
		}
		s = s[:idx] + "." + s[nextIdx:]
	}
	s = openBracketRE.ReplaceAllString(s, "$1")
	s = closeBracketRE.ReplaceAllString(s, "$1")
	s = curlyQuoteRE.ReplaceAllStringFunc(s, func(m string) string {
		sub := curlyQuoteRE.FindStringSubmatch(m)
		return "“" + strings.TrimSpace(sub[1]) + "”"
	})
	return s
}

func cleanBlockString(raw string) string {
	return strings.TrimSpace(cleanProseText(danglingCiteRE.ReplaceAllString(raw, "")))
}

func quickTokens(s string) map[string]struct{} {
	toks := map[string]struct{}{}
	for _, w := range quickWordRE.FindAllString(strings.ToLower(s), -1) {
		toks[w] = struct{}{}
	}
	return toks
}

func overlapsExisting(toks map[string]struct{}, seen []map[string]struct{}) bool {
	if len(toks) < 4 {
		return false
	}
	for _, prior := range seen {
		if len(prior) < 4 {
			continue
		}
		shared := 0
		for t := range toks {
			if _, ok := prior[t]; ok {
				shared++
			}
		}
		if float64(shared)/float64(len(toks)) >= 0.85 {
			return true
		}
	}
	return false
}

func renderPointXHTML(block model.StoryContentBlock) string {
	cleaned := cleanBlockString(block.Text)
	if m := pointLabelRE.FindStringSubmatch(cleaned); len(m) == 3 {
		lbl, rest := strings.TrimSpace(m[1]), strings.TrimSpace(m[2])
		if !strings.EqualFold(lbl, "http") && !strings.EqualFold(lbl, "https") && len(strings.Fields(lbl)) <= 4 {
			return "<strong>" + LatexInlineXHTML(lbl) + ":</strong> " + LatexInlineXHTML(rest)
		}
	}
	return LatexInlineXHTML(cleaned)
}

func plosAttribution(story model.Story) string {
	for _, prov := range story.Provenance {
		if prov.SourceSystem != "plos" {
			continue
		}
		journal := prov.RecordMetadata["journal_name"]
		if journal == "" {
			journal = "PLOS"
		}
		doi := prov.RecordMetadata["doi"]
		licName := prov.RecordMetadata["license_identity"]
		if licName == "" {
			licName = "CC BY 4.0"
		}
		licURL := prov.RecordMetadata["license_url"]
		if licURL == "" {
			licURL = "https://creativecommons.org/licenses/by/4.0/"
		}
		doiPart := ""
		if doi != "" {
			doiPart = " · DOI: " + xmlEscape(doi)
		}
		return fmt.Sprintf(`<p class="meta">Source: %s%s · <a href="%s">%s</a></p>`, xmlEscape(journal), doiPart, xmlEscapeAttr(licURL), xmlEscape(licName))
	}
	return ""
}

// RenderStoryXHTML renders a structured Story with lead summary, deduplicated scannable points, and provenance.
func RenderStoryXHTML(story model.Story) (string, error) {
	sources := make(map[string]model.Item, len(story.SourceItems))
	for _, it := range story.SourceItems {
		sources[it.Key] = it
	}
	var blocks []model.StoryContentBlock
	for _, b := range story.ContentBlocks {
		if b.Kind != "sources" && strings.TrimSpace(b.Text) != "" {
			for _, c := range b.Citations {
				if it, ok := sources[c.SourceItemKey]; !ok || it.CanonicalURL == "" {
					return "", fmt.Errorf("citation refers to missing source Item: %s", c.SourceItemKey)
				}
			}
			blocks = append(blocks, b)
		}
	}

	var out strings.Builder
	var seenSets []map[string]struct{}
	for _, b := range blocks {
		if b.Kind == "summary" {
			rendered := LatexInlineXHTML(cleanBlockString(b.Text))
			lbl := ""
			if b.Heading != "" {
				lbl = "<strong>" + xmlEscape(b.Heading) + ":</strong> "
			}
			out.WriteString(`<p class="summary">` + lbl + rendered + `</p>`)
			seenSets = append(seenSets, quickTokens(b.Text))
		}
	}

	novelBlocks := func(kind string) []model.StoryContentBlock {
		var kept []model.StoryContentBlock
		for _, b := range blocks {
			if b.Kind != kind {
				continue
			}
			toks := quickTokens(b.Text)
			if overlapsExisting(toks, seenSets) {
				continue
			}
			seenSets = append(seenSets, toks)
			kept = append(kept, b)
		}
		return kept
	}

	if tech := novelBlocks("technical_detail"); len(tech) > 0 {
		out.WriteString(`<section><h3 class="editorial-label">Technical details</h3><ul>`)
		for _, b := range tech {
			out.WriteString("<li>" + renderPointXHTML(b) + "</li>")
		}
		out.WriteString(`</ul></section>`)
	}
	if sci := novelBlocks("scientific_detail"); len(sci) > 0 {
		out.WriteString(`<section><h3 class="editorial-label">Scientific significance</h3><ul>`)
		for _, b := range sci {
			out.WriteString("<li>" + renderPointXHTML(b) + "</li>")
		}
		out.WriteString(`</ul></section>`)
	}
	if talk := novelBlocks("talking_point"); len(talk) > 0 {
		out.WriteString(`<ul class="key-facts">`)
		for _, b := range talk {
			out.WriteString("<li>" + renderPointXHTML(b) + "</li>")
		}
		out.WriteString(`</ul>`)
	}
	for _, b := range blocks {
		if b.Kind == "quote" {
			out.WriteString("<blockquote><p>" + LatexInlineXHTML(cleanBlockString(b.Text)) + "</p></blockquote>")
		}
	}
	var timeline []model.StoryContentBlock
	for _, b := range blocks {
		if b.Kind == "timeline" {
			timeline = append(timeline, b)
		}
	}
	if len(timeline) > 0 {
		out.WriteString(`<section class="timeline"><h3 class="editorial-label">Timeline</h3><ol>`)
		for _, b := range timeline {
			when := ""
			if b.DisplayDate != "" {
				dtAttr := ""
				if b.ISODate != "" {
					dtAttr = ` datetime="` + xmlEscapeAttr(b.ISODate) + `"`
				}
				when = "<time" + dtAttr + ">" + xmlEscape(b.DisplayDate) + "</time> — "
			}
			out.WriteString("<li>" + when + LatexInlineXHTML(cleanBlockString(b.Text)) + "</li>")
		}
		out.WriteString(`</ol></section>`)
	}
	var persp []model.StoryContentBlock
	for _, b := range blocks {
		if b.Kind == "perspective" {
			persp = append(persp, b)
		}
	}
	if len(persp) > 0 {
		out.WriteString(`<section><h3 class="editorial-label">Perspectives</h3>`)
		for _, b := range persp {
			out.WriteString("<p>" + renderPointXHTML(b) + "</p>")
		}
		out.WriteString(`</section>`)
	}
	for _, b := range blocks {
		if b.Kind == "background" || b.Kind == "context" {
			head := b.Heading
			if head == "" {
				if b.Kind == "background" {
					head = "Background"
				} else {
					head = "Context"
				}
			}
			headHTML := ""
			if head != "" && !strings.EqualFold(head, "correction") {
				headHTML = `<h3 class="editorial-label">` + xmlEscape(head) + `</h3>`
			}
			out.WriteString("<section>" + headHTML + "<p>" + LatexInlineXHTML(cleanBlockString(b.Text)) + "</p></section>")
		}
	}
	if attr := plosAttribution(story); attr != "" {
		out.WriteString(attr)
	}
	if uniq := uniqueStorySources(story); len(uniq) > 0 {
		shown := uniq
		if len(shown) > 3 {
			shown = shown[:3]
		}
		var links []string
		for _, it := range shown {
			links = append(links, fmt.Sprintf(`<a href="%s">%s</a>`, xmlEscapeAttr(it.CanonicalURL), xmlEscape(sourceLabel(it))))
		}
		line := "Sources: " + strings.Join(links, " · ")
		if rem := len(uniq) - len(shown); rem > 0 {
			line += fmt.Sprintf(" · +%d more", rem)
		}
		out.WriteString(`<p class="sources">` + line + `</p>`)
	}
	return out.String(), nil
}

// RenderedStoryCost computes exact CJK-aware reading seconds and rendered XHTML for a Story.
func RenderedStoryCost(story model.Story, sourceNameOverride string) (int, string, error) {
	body, err := RenderStoryXHTML(story)
	if err != nil {
		return 0, "", err
	}
	byline := sourceNameOverride
	if byline == "" && len(story.SourceItems) > 0 {
		byline = story.SourceItems[0].SourceName
	}
	var img *model.ArticleImage
	for i := range story.ImageCandidates {
		if len(story.ImageCandidates[i].Data) > 0 {
			img = &story.ImageCandidates[i]
			break
		}
	}
	caption, credit := "", ""
	if img != nil {
		caption = img.Caption
		if img.Credit != "" {
			credit = "Credit " + img.Credit
		}
	}
	tail := " Read original"
	if strings.Contains(body, `<p class="sources">`) {
		tail = ""
	}
	full := fmt.Sprintf("%s %s %s %s %s%s", story.Title, byline, text.PlainText(body), caption, credit, tail)
	return text.EstimateReadingSeconds(full, 200, 450), body, nil
}

// InfoValue summarizes factual density for one Story.
type InfoValue struct {
	Level                           string
	EffectiveWords                  int
	HasTechnicalOrScientificDetails bool
	QuantitativeClaimCount          int
}

func EditorialInformationValue(story model.Story) InfoValue {
	var parts []string
	hasDetails := false
	blockCount := 0
	for _, b := range story.ContentBlocks {
		if b.Kind == "sources" || strings.TrimSpace(b.Text) == "" {
			continue
		}
		blockCount++
		parts = append(parts, b.Text)
		if b.Kind == "technical_detail" || b.Kind == "scientific_detail" {
			hasDetails = true
		}
	}
	joined := strings.Join(parts, " ")
	words := text.EffectiveWordCount(joined)
	quant := len(quantitativeRE.FindAllString(joined, -1))
	directResearch := false
	for _, p := range story.Provenance {
		if abstractProviders[p.SourceSystem] {
			directResearch = true
			break
		}
	}
	level := "limited"
	if (hasDetails && (quant >= 1 || words >= 45)) || (directResearch && words >= 60) {
		level = "substantial"
	} else if hasDetails || quant >= 1 || blockCount >= 2 || words >= 35 {
		level = "supported"
	}
	return InfoValue{
		Level:                           level,
		EffectiveWords:                  words,
		HasTechnicalOrScientificDetails: hasDetails,
		QuantitativeClaimCount:          quant,
	}
}

type InterestMatch struct {
	Interest        string
	Level           string
	Weight          int
	FitContribution float64
}

type RelevanceResult struct {
	Passed           bool
	Score            float64
	MatchedInterests []InterestMatch
	LocalQualifies   bool
	LocalContribution float64
	Reason           string
}

// ProfileRelevance scores a Story against a ReaderProfile.
func ProfileRelevance(story model.Story, profile config.ReaderProfile) RelevanceResult {
	var parts []string
	parts = append(parts, story.Title)
	for _, b := range story.ContentBlocks {
		if b.Kind != "sources" {
			parts = append(parts, b.Text)
		}
	}
	fullText := strings.Join(parts, " ")
	textIdx := discovery.NewTextIndex(fullText)
	titleIdx := discovery.NewTextIndex(story.Title)
	storyTopics := map[string]bool{}
	for _, t := range story.Topics {
		storyTopics[t] = true
	}

	specTable := profile.SpecificInterests
	if len(specTable) == 0 {
		specTable = profile.Interests
	}
	var matched []InterestMatch
	evalTable := func(level string, table map[string]int, mult float64) {
		for topic, weight := range table {
			if weight <= 0 {
				continue
			}
			vocab := discovery.Terms(topic)
			hit := discovery.ProfileTopicMatches(fullText, topic, story.Title, &textIdx, &titleIdx) ||
				(storyTopics[topic] && (len(story.ContentBlocks) == 0 || discovery.HasTermIndexed(textIdx, vocab)))
			if hit {
				if ctxTerms := profile.ContextualInterests[topic]; len(ctxTerms) > 0 && !discovery.HasTermIndexed(textIdx, ctxTerms) {
					hit = false
				}
			}
			if !hit {
				continue
			}
			if topic == "artificial_intelligence" && !HasAIMechanism(fullText, story.Title) {
				continue
			}
			titleBonus := 0.9
			if discovery.HasTermIndexed(titleIdx, vocab) {
				titleBonus = 1.35
			}
			contrib := math.Round(float64(weight)*mult*titleBonus*1000) / 1000
			matched = append(matched, InterestMatch{
				Interest:        topic,
				Level:           level,
				Weight:          weight,
				FitContribution: contrib,
			})
		}
	}
	evalTable("specific", specTable, 1.0)
	evalTable("broad", profile.BroadInterests, 0.45)

	var places []string
	if profile.City != "" {
		places = append(places, profile.City)
	}
	if profile.CountryRegion != "" {
		places = append(places, profile.CountryRegion)
	}
	places = append(places, profile.NearbyRegions...)
	localHit := len(places) > 0 &&
		profile.LocalInformation.Policy != "none" &&
		profile.LocalInformation.Appetite > 0 &&
		discovery.HasTermIndexed(textIdx, places)
	localScore := 0.0
	if localHit {
		localScore = math.Round(1.05*float64(profile.LocalInformation.Appetite)*1000) / 1000
	}

	sort.Slice(matched, func(i, j int) bool {
		if matched[i].FitContribution != matched[j].FitContribution {
			return matched[i].FitContribution > matched[j].FitContribution
		}
		return matched[i].Interest < matched[j].Interest
	})
	topScore := 0.0
	for i := 0; i < len(matched) && i < 3; i++ {
		w := 1.0
		if i == 1 {
			w = 0.5
		} else if i == 2 {
			w = 0.25
		}
		topScore += matched[i].FitContribution * w
	}
	totalScore := math.Round((topScore+localScore)*1000) / 1000
	passed := len(matched) > 0 || localHit
	reason := "no configured profile interest matched"
	if len(matched) > 0 {
		var names []string
		for i := 0; i < len(matched) && i < 3; i++ {
			names = append(names, matched[i].Interest)
		}
		reason = "matches profile interest(s): " + strings.Join(names, ", ")
	} else if localHit {
		reason = "matches configured local area"
	}
	return RelevanceResult{
		Passed:            passed,
		Score:             totalScore,
		MatchedInterests:  matched,
		LocalQualifies:    localHit,
		LocalContribution: localScore,
		Reason:            reason,
	}
}

// SourceTextIsReusable returns true for explicitly open-licensed provider metadata/abstracts.
func SourceTextIsReusable(provider string, meta map[string]string) bool {
	p := strings.ToLower(provider)
	if p == "arxiv" || p == "openalex" {
		return true
	}
	if meta["license_status"] == "record_metadata" {
		id := strings.ToLower(meta["license_identity"])
		u := strings.ToLower(meta["license_url"])
		if strings.Contains(u, "creativecommons.org/licenses/by/4.0") {
			return true
		}
		return ccBy4RE.MatchString(id) && !ccRestrictRE.MatchString(id)
	}
	return false
}

func parseTS(val string) *time.Time {
	if strings.TrimSpace(val) == "" {
		return nil
	}
	for _, layout := range []string{time.RFC3339Nano, time.RFC3339, "2006-01-02T15:04:05", "2006-01-02"} {
		if t, err := time.Parse(layout, strings.TrimSpace(val)); err == nil {
			u := t.UTC()
			return &u
		}
	}
	return nil
}

func dateDisplay(val, precision string) string {
	if val == "" || precision == "unknown" {
		return ""
	}
	if precision == "year" && len(val) >= 4 {
		return val[:4]
	}
	if precision == "month" {
		if t, err := time.Parse("2006-01", val); err == nil {
			return t.Format("January 2006")
		}
		return ""
	}
	if t := parseTS(val); t != nil {
		return fmt.Sprintf("%d %s %d", t.Day(), t.Month().String(), t.Year())
	}
	return ""
}

// StoryFromSignal converts a discovery Signal into a canonical model.Story.
func StoryFromSignal(sig discovery.Signal, capturedAt time.Time) (model.Story, error) {
	srcLow := strings.ToLower(sig.Source)
	provider := "rss"
	switch {
	case strings.Contains(srcLow, "arxiv"):
		provider = "arxiv"
	case strings.Contains(srcLow, "openalex"):
		provider = "openalex"
	case strings.Contains(srcLow, "pubmed"):
		provider = "pubmed"
	case srcLow == "eric":
		provider = "eric"
	case strings.Contains(srcLow, "plos"):
		provider = "plos"
	case strings.Contains(srcLow, "github") || sig.Kind == "release notes":
		provider = "github"
	}
	u := kagi.CanonicalSourceURL(sig.URL)
	if u == "" || sig.Identity == "" || strings.TrimSpace(sig.Title) == "" {
		return model.Story{}, errors.New("discovery signal needs a stable identity, title, and HTTP URL")
	}
	var pubAt *time.Time
	if sig.DatePrecision == "day" || sig.DatePrecision == "second" {
		pubAt = parseTS(sig.Published)
	}
	disp := dateDisplay(sig.Published, sig.DatePrecision)
	sum := sha256.Sum256([]byte(provider + "\n" + sig.Identity))
	digest := hex.EncodeToString(sum[:])

	srcName := sig.PublisherName
	if srcName == "" {
		srcName = sig.Source
	}
	it := model.Item{
		Key:                     provider + ":" + digest,
		SourceID:                provider,
		SourceName:              srcName,
		SourceItemID:            sig.Identity,
		CanonicalURL:            u,
		Title:                   strings.TrimSpace(sig.Title),
		Author:                  sig.Author,
		PublishedAt:             pubAt,
		FirstSeenAt:             capturedAt.UTC(),
		EstimatedReadingMinutes: 1,
		Section:                 sig.Topic,
		PublicationDateDisplay:  disp,
		Language:                sig.Language,
	}
	meta := map[string]string{
		"date_precision":           sig.DatePrecision,
		"publication_date_raw":     sig.Published,
		"publication_date_display": disp,
		"record_type":              sig.Kind,
		"license_status":           "not_established",
	}
	if provider == "arxiv" || provider == "openalex" {
		meta["license_identity"] = "CC0 1.0"
		meta["license_url"] = "https://creativecommons.org/publicdomain/zero/1.0/"
		meta["license_status"] = "provider_metadata_terms"
	}
	if m := doiRE.FindString(sig.Identity); m != "" {
		meta["doi"] = strings.ToLower(strings.TrimRight(m, ".,;:"))
	}
	var blocks []model.StoryContentBlock
	if strings.TrimSpace(sig.Text) != "" {
		blocks = []model.StoryContentBlock{{Kind: "summary", Text: strings.TrimSpace(sig.Text)}}
	}
	capCopy := capturedAt.UTC()
	prov := model.StoryProvenance{
		SourceSystem:   provider,
		RecordID:       sig.Identity,
		GroupID:        sig.Topic,
		GroupLabel:     strings.Title(strings.ReplaceAll(sig.Topic, "_", " ")),
		ProviderURL:    u,
		CapturedAt:     &capCopy,
		RecordType:     sig.Kind,
		RecordMetadata: meta,
	}
	scope := "global"
	var locs []string
	if sig.Local {
		scope = "local"
		locs = []string{sig.Topic}
	}
	conf := 1
	if len(blocks) > 0 {
		conf = 2
	}
	return model.Story{
		ID:               "agu:" + provider + ":" + digest,
		Title:            strings.TrimSpace(sig.Title),
		SourceItems:      []model.Item{it},
		Topics:           []string{sig.Topic},
		Locations:        locs,
		Scope:            scope,
		PublicImportance: 1,
		Confidence:       conf,
		ContentBlocks:    blocks,
		Provenance:       []model.StoryProvenance{prov},
		Language:         sig.Language,
	}, nil
}

// MorningItem normalizes direct-feed article XHTML for calm morning e-ink reading.
func MorningItem(item model.Item) model.Item {
	root := &html.Node{Type: html.ElementNode, DataAtom: atom.Div, Data: "div"}
	nodes, err := html.ParseFragment(strings.NewReader(item.BodyXHTML), root)
	if err != nil {
		return item
	}
	for _, n := range nodes {
		root.AppendChild(n)
	}

	// Drop over-emphasized paragraphs (>60% bold/italic on >=24 words) and long emphasis runs.
	walkDesc(root, func(n *html.Node) {
		if n.Type == html.ElementNode && (n.Data == "p" || n.Data == "li") {
			words := len(strings.Fields(nodePlainText(n)))
			if words >= 24 {
				emphWords := 0
				var allEmph []*html.Node
				collectEmph(n, false, &allEmph, &emphWords)
				if float64(emphWords) > float64(words)*0.6 {
					for _, e := range allEmph {
						unwrap(e)
					}
				}
			}
		}
	})
	var longEmph []*html.Node
	walkDesc(root, func(n *html.Node) {
		if n.Type == html.ElementNode && emphasisTags[n.Data] && !hasAncestor(n, headingTags) {
			if len(strings.Fields(nodePlainText(n))) >= 24 {
				longEmph = append(longEmph, n)
			}
		}
	})
	for _, e := range longEmph {
		unwrap(e)
	}

	// Replace code blocks with a single calm note.
	noted := false
	var pres []*html.Node
	walkDesc(root, func(n *html.Node) {
		if n.Type == html.ElementNode && n.Data == "pre" {
			pres = append(pres, n)
		}
	})
	for _, code := range pres {
		if code.Parent == nil {
			continue
		}
		target := code
		if fig := findAncestor(code, "figure"); fig != nil {
			if strings.TrimSpace(textExcluding(fig, map[string]bool{"pre": true, "figcaption": true})) == "" {
				target = fig
			}
		}
		if target.Parent == nil {
			continue
		}
		if prev := prevElementSibling(target); prev != nil && prev.Data == "p" {
			ptxt := strings.TrimSpace(nodePlainText(prev))
			if len(strings.Fields(ptxt)) <= 60 && codeIntroRE.MatchString(ptxt) {
				prev.Parent.RemoveChild(prev)
			}
		}
		if !noted {
			note := &html.Node{
				Type:     html.ElementNode,
				DataAtom: atom.P,
				Data:     "p",
				Attr:     []html.Attribute{{Key: "class", Val: "code-note"}},
			}
			note.AppendChild(&html.Node{Type: html.TextNode, Data: codeNoteText})
			target.Parent.InsertBefore(note, target)
			noted = true
		}
		target.Parent.RemoveChild(target)
	}

	// Unwrap or strip redundant inline links for calm e-ink reading.
	var links []*html.Node
	walkDesc(root, func(n *html.Node) {
		if n.Type == html.ElementNode && n.Data == "a" {
			links = append(links, n)
		}
	})
	for _, link := range links {
		if link.Parent == nil {
			continue
		}
		label := strings.Join(strings.Fields(nodePlainText(link)), " ")
		lowLabel := strings.ToLower(label)
		parent := link.Parent
		href := getAttr(link, "href")
		inHeading := hasAncestor(link, headingTags)
		standalone := (parent.Data == "p" || parent.Data == "div" || headingTags[parent.Data]) &&
			strings.TrimSpace(nodePlainText(parent)) == label
		switch {
		case lowLabel == "#" || lowLabel == "¶" || lowLabel == "permalink":
			parent.RemoveChild(link)
		case standalone && (lowLabel == "back to top" || lowLabel == "read more" || lowLabel == "continue reading" || lowLabel == "next" || lowLabel == "previous"):
			if parent.Parent != nil {
				parent.Parent.RemoveChild(parent)
			}
		case !inHeading && ((strings.HasPrefix(href, "mailto:") && strings.Contains(label, "@")) ||
			(registerLabelRE.MatchString(label) && registerContextRE.MatchString(nodePlainText(parent)))):
			// Keep actionable registration/email link.
		default:
			if lowLabel == "here" || lowLabel == "this link" {
				for c := link.FirstChild; c != nil; {
					next := c.NextSibling
					link.RemoveChild(c)
					c = next
				}
				link.AppendChild(&html.Node{Type: html.TextNode, Data: "in the original source"})
			}
			unwrap(link)
		}
	}

	normalizeProseTypography(root)
	pruneEmptyNodes(root)

	// Drop duplicate leading headline matching item.Title.
	normTitle := strings.ToLower(strings.Join(strings.Fields(item.Title), " "))
	if normTitle != "" {
		seen := 0
		for c := root.FirstChild; c != nil && seen < 2; c = c.NextSibling {
			if c.Type != html.ElementNode {
				continue
			}
			seen++
			if headingTags[c.Data] && strings.ToLower(strings.Join(strings.Fields(nodePlainText(c)), " ")) == normTitle {
				root.RemoveChild(c)
				break
			}
		}
	}

	var buf bytes.Buffer
	for c := root.FirstChild; c != nil; c = c.NextSibling {
		writeXML(&buf, c)
	}
	body := strings.TrimSpace(buf.String())
	caption := ""
	if item.Image != nil && len(item.Image.Data) > 0 {
		caption = item.Image.Caption
	}
	out := item
	out.BodyXHTML = body
	out.EstimatedReadingMinutes = text.EstimateReadingMinutes(body+" "+caption, 200, 450)
	return out
}

func normalizeProseTypography(root *html.Node) {
	// Clean empty spans, nested duplicate emphasis, and clean prose text nodes outside code.
	var post func(*html.Node)
	post = func(n *html.Node) {
		for c := n.FirstChild; c != nil; {
			next := c.NextSibling
			if c.Type == html.ElementNode {
				post(c)
				if !insideCode(c) {
					if c.Data == "span" && len(c.Attr) == 0 {
						unwrap(c)
					} else if emphasisTags[c.Data] {
						grp := italicTags
						if strongTags[c.Data] {
							grp = strongTags
						}
						if hasAncestor(c, grp) {
							unwrap(c)
						}
					}
				}
			} else if c.Type == html.TextNode && !insideCode(n) {
				c.Data = cleanProseText(c.Data)
			}
			c = next
		}
	}
	post(root)
}

func pruneEmptyNodes(n *html.Node) {
	for c := n.FirstChild; c != nil; {
		next := c.NextSibling
		if c.Type == html.ElementNode {
			pruneEmptyNodes(c)
			if c.Data != "br" && c.Data != "hr" && c.FirstChild == nil {
				n.RemoveChild(c)
			}
		}
		c = next
	}
}

func insideCode(n *html.Node) bool {
	for cur := n; cur != nil; cur = cur.Parent {
		if cur.Type == html.ElementNode && (cur.Data == "pre" || cur.Data == "code" || cur.Data == "kbd" || cur.Data == "samp") {
			return true
		}
	}
	return false
}

func hasAncestor(n *html.Node, set map[string]bool) bool {
	for cur := n.Parent; cur != nil; cur = cur.Parent {
		if cur.Type == html.ElementNode && set[cur.Data] {
			return true
		}
	}
	return false
}

func findAncestor(n *html.Node, tag string) *html.Node {
	for cur := n.Parent; cur != nil; cur = cur.Parent {
		if cur.Type == html.ElementNode && cur.Data == tag {
			return cur
		}
	}
	return nil
}

func prevElementSibling(n *html.Node) *html.Node {
	for cur := n.PrevSibling; cur != nil; cur = cur.PrevSibling {
		if cur.Type == html.ElementNode {
			return cur
		}
	}
	return nil
}

func collectEmph(n *html.Node, inOuter bool, out *[]*html.Node, words *int) {
	for c := n.FirstChild; c != nil; c = c.NextSibling {
		if c.Type == html.ElementNode && emphasisTags[c.Data] {
			*out = append(*out, c)
			if !inOuter {
				*words += len(strings.Fields(nodePlainText(c)))
			}
			collectEmph(c, true, out, words)
		} else {
			collectEmph(c, inOuter, out, words)
		}
	}
}

func unwrap(n *html.Node) {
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

func walkDesc(n *html.Node, fn func(*html.Node)) {
	for c := n.FirstChild; c != nil; {
		next := c.NextSibling
		fn(c)
		if c.Parent != nil {
			walkDesc(c, fn)
		}
		c = next
	}
}

func nodePlainText(n *html.Node) string {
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

func textExcluding(n *html.Node, skip map[string]bool) string {
	var b strings.Builder
	var walk func(*html.Node)
	walk = func(cur *html.Node) {
		if cur.Type == html.ElementNode && skip[cur.Data] {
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

func getAttr(n *html.Node, key string) string {
	for _, a := range n.Attr {
		if strings.EqualFold(a.Key, key) {
			return a.Val
		}
	}
	return ""
}

func writeXML(buf *bytes.Buffer, n *html.Node) {
	switch n.Type {
	case html.TextNode:
		buf.WriteString(xmlEscape(n.Data))
	case html.ElementNode:
		buf.WriteByte('<')
		buf.WriteString(n.Data)
		for _, a := range n.Attr {
			buf.WriteByte(' ')
			buf.WriteString(a.Key)
			buf.WriteString(`="`)
			buf.WriteString(xmlEscapeAttr(a.Val))
			buf.WriteByte('"')
		}
		if n.Data == "br" || n.Data == "hr" {
			buf.WriteString("/>")
			return
		}
		buf.WriteByte('>')
		for c := n.FirstChild; c != nil; c = c.NextSibling {
			writeXML(buf, c)
		}
		buf.WriteString("</")
		buf.WriteString(n.Data)
		buf.WriteByte('>')
	}
}

func xmlEscape(s string) string {
	var b strings.Builder
	for _, r := range s {
		switch r {
		case '&':
			b.WriteString("&amp;")
		case '<':
			b.WriteString("&lt;")
		case '>':
			b.WriteString("&gt;")
		default:
			b.WriteRune(r)
		}
	}
	return b.String()
}

func xmlEscapeAttr(s string) string {
	return stdhtml.EscapeString(s)
}
