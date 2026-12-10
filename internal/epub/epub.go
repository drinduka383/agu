package epub

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/xml"
	"errors"
	"fmt"
	stdhtml "html"
	"io"
	"math"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"time"

	"github.com/drinduka383/agu/internal/config"
	"github.com/drinduka383/agu/internal/images"
	"github.com/drinduka383/agu/internal/model"
	"github.com/drinduka383/agu/internal/text"
)

const (
	publicationTitle = "agu"
	coverWidth       = 1072
	coverHeight      = 1448
)

var (
	slugRE         = regexp.MustCompile(`[^a-z0-9]+`)
	languageLabels = map[string]string{
		"sq": "Shqip", "en": "English", "zh": "中文", "ja": "日本語", "ko": "한국어",
		"de": "Deutsch", "fr": "Français", "es": "Español", "it": "Italiano",
		"pt": "Português", "sr": "Srpski", "hr": "Hrvatski", "bs": "Bosanski", "tr": "Türkçe",
	}
)

// Note: NEVER add break-inside: avoid or page-break-inside: avoid (causes Kobo pagination gaps).
const baseCSS = `body { font-family: serif; color: #000000; line-height: 1.5; margin: 0; padding: 0; }
main { display: block; margin: 0; padding: 0; }
.title-box { margin: 5.2% 9.5% 0 9.5%; }
.contents-page { margin: 3% 2% 0 2%; }
.story-page { margin: 2% 2% 0 2%; }
body > .issue-date { margin: 3% 2% 0.6em; }
body > nav { margin: 0 2%; }
h1, h2 { font-family: sans-serif; line-height: 1.2; color: #000000; }
h1, h2, h3, h4 { break-after: avoid; page-break-after: avoid; }
h1 { margin-top: 0; }
article { margin: 0 0 1.8em; }
article + article { border-top: 1px solid #000000; padding-top: 1.4em; }
#story-top { height: 0; margin: 0; padding: 0; }
article p { margin: 0 0 0.75em; }
article h3, article h4 { font-family: inherit; font-size: 1em; font-weight: 700; line-height: 1.3; margin: 1.1em 0 0.35em; }
.meta { font-size: 0.85em; font-style: italic; color: #000000; }
.issue-date { font-style: italic; color: #000000; margin: 0 0 0.55em; }
.section-label { font-weight: 700; color: #000000; }
.editorial-label { font-family: inherit; font-size: 1em; font-weight: 700; line-height: 1.25; margin: 0.7em 0 0.2em; }
.editorial-label + ul, .editorial-label + ol { margin-top: 0.15em; }
article ul, article ol { margin: 0.35em 0 0.8em; padding-left: 1.25em; }
article li { margin-bottom: 0.35em; }
.key-facts { margin: 0.35em 0 0.8em; }
.timeline ol { padding-left: 1.35em; }
.source-link, .code-note { font-size: 0.9em; }
.sources { font-size: 0.85em; margin-top: 0.6em; }
figure { margin: 1em 0; }
figure img { display: block; max-width: 100%; height: auto; margin: 0 auto; }
figcaption { font-size: 0.85em; margin-top: 0.4em; }
figcaption small { display: block; font-size: 0.85em; }
pre { font-size: 0.85em; line-height: 1.2; white-space: pre-wrap; overflow-wrap: break-word; margin: 0.6em 0; }
code, kbd, samp { font-family: monospace; }
blockquote { margin: 0.9em 1em; padding-left: 0.85em; border-left: 2px solid #000000; font-style: italic; }
nav ol { padding-left: 1.2em; margin: 0.25em 0; }
nav > ol { list-style: none; padding-left: 0; }
nav > ol > li { margin-bottom: 0.5em; }
a, a:link, a:visited, a:hover, a:active { color: #000000 !important; border-bottom: none !important; text-decoration: none !important; }
a span, .toc-title { color: #000000 !important; }
article a { text-decoration: underline !important; text-underline-offset: 0.14em; }
.contents h1 { margin: 0 0 0.65em; }
.contents-sections { list-style: none; padding-left: 0; margin: 0; }
.contents-sections > li { margin-bottom: 0.75em; }
.contents-items { padding-left: 1.15em; margin: 0.25em 0 0; }
.contents-items > li { margin-bottom: 0.5em; }
.toc-link { font-weight: 400; }
.toc-meta { font-size: 0.85em; font-style: italic; color: #000000; }`

func stylesheet(fontScale float64, hasCover bool) string {
	css := baseCSS
	if hasCover {
		css = strings.Replace(css, ".title-box { margin: 5.2% 9.5% 0 9.5%; }", ".title-box { margin: 3% 2% 0 2%; }", 1)
	}
	if fontScale <= 0 || math.Abs(fontScale-1.0) < 1e-6 {
		return css
	}
	scale := fmt.Sprintf("%.3g", fontScale)
	return css + "\n" +
		"main { font-size: " + scale + "em; }\n" +
		"main div, main p, main li, main td, main blockquote, main table { font-size: inherit; }\n" +
		"main .meta, main .sources, main figcaption, main pre, main .toc-meta { font-size: 0.85em; }\n" +
		"main .source-link, main .code-note { font-size: 0.9em; }"
}

// ArticleID produces a valid XML NCName identifier for an article key.
func ArticleID(itemKey string) string {
	sum := sha256.Sum256([]byte(itemKey))
	return "article-" + hex.EncodeToString(sum[:8])
}

func slugify(s string) string {
	sl := strings.Trim(slugRE.ReplaceAllString(strings.ToLower(s), "-"), "-")
	if len(sl) > 60 {
		sl = sl[:60]
	}
	if sl == "" {
		return "issue"
	}
	return sl
}

func storyHref(sectionIndex int, sectionName string, storyIndex int) string {
	base := fmt.Sprintf("section-%03d-%s", sectionIndex, slugify(sectionName))
	if storyIndex == 1 {
		return base + ".xhtml"
	}
	return fmt.Sprintf("%s-%02d.xhtml", base, storyIndex)
}

type sectionGroup struct {
	Name  string
	Items []model.Item
}

func groupSections(items []model.Item) []sectionGroup {
	idxByName := map[string]int{}
	var out []sectionGroup
	for _, it := range items {
		lbl := strings.TrimSpace(it.Section)
		if lbl == "" {
			lbl = it.SourceName
		}
		if lbl == "" {
			lbl = "Edition"
		}
		if idx, ok := idxByName[lbl]; ok {
			out[idx].Items = append(out[idx].Items, it)
		} else {
			idxByName[lbl] = len(out)
			out = append(out, sectionGroup{Name: lbl, Items: []model.Item{it}})
		}
	}
	return out
}

func languageLabel(tag, primary string) string {
	norm, ok := text.NormalizeLanguageTag(tag)
	if !ok {
		return ""
	}
	pNorm, ok := text.NormalizeLanguageTag(primary)
	if !ok {
		pNorm = primary
	}
	base := strings.ToLower(strings.Split(norm, "-")[0])
	pBase := strings.ToLower(strings.Split(pNorm, "-")[0])
	if base == pBase {
		return ""
	}
	if lbl, ok := languageLabels[base]; ok {
		return lbl
	}
	return strings.ToUpper(norm)
}

// BuildEPUB builds, validates, and atomically writes a deterministic EPUB 3.3 archive.
func BuildEPUB(edition model.Edition, ed config.EditionSettings, outputPath string) (string, error) {
	generatedAt := edition.GeneratedAt.UTC()
	items := make([]model.Item, len(edition.Items))
	copy(items, edition.Items)
	if ed.GrayscaleImages {
		for i := range items {
			if items[i].Image != nil && len(items[i].Image.Data) > 0 {
				items[i].Image = images.OptimizeEmbeddedImage(items[i].Image, true, images.EinkMaxDimension)
			}
		}
	}
	edition.Items = items
	sections := groupSections(items)

	primaryLang := ed.Language
	if primaryLang == "" {
		primaryLang = "en"
	}
	primaryNorm, ok := text.NormalizeLanguageTag(primaryLang)
	if !ok {
		primaryNorm = primaryLang
	}
	var extraLangs []string
	seenLang := map[string]bool{strings.ToLower(primaryNorm): true}
	for _, it := range items {
		if norm, ok := text.NormalizeLanguageTag(it.Language); ok && !seenLang[strings.ToLower(norm)] {
			seenLang[strings.ToLower(norm)] = true
			extraLangs = append(extraLangs, norm)
		}
	}

	coverStyle := strings.ToLower(strings.TrimSpace(ed.CoverStyle))
	hasCover := coverStyle == "aperture"

	files := map[string][]byte{
		"META-INF/container.xml": []byte(containerXML()),
		"EPUB/style.css":         []byte(stylesheet(ed.FontScale, hasCover)),
		"EPUB/title.xhtml":       []byte(titlePageXHTML(ed, edition)),
		"EPUB/contents.xhtml":    []byte(contentsPageXHTML(ed, edition, sections)),
		"EPUB/nav.xhtml":         []byte(navXHTML(ed, edition, sections)),
	}
	if hasCover {
		ci := editionCoverInfo(primaryNorm, edition, sections, extraLangs)
		files["EPUB/images/cover.png"] = RenderCoverPNG(ci, coverWidth, coverHeight, coverStyle)
		files["EPUB/cover.xhtml"] = []byte(coverPageXHTML(primaryLang))
	}

	var sectionFiles []string
	for secIdx, grp := range sections {
		for storyIdx, it := range grp.Items {
			href := storyHref(secIdx+1, grp.Name, storyIdx+1)
			name := "EPUB/" + href
			sectionFiles = append(sectionFiles, name)
			files[name] = []byte(sectionPageXHTML(primaryLang, grp.Name, []model.Item{it}))
		}
	}

	imgTypes := map[string]string{}
	var imgHrefs []string
	for _, it := range items {
		if it.Image != nil && len(it.Image.Data) > 0 {
			href := it.Image.Href()
			if _, ok := imgTypes[href]; !ok {
				imgTypes[href] = it.Image.MediaType
				imgHrefs = append(imgHrefs, href)
				files["EPUB/"+href] = it.Image.Data
			}
		}
	}
	sort.Strings(imgHrefs)

	files["EPUB/package.opf"] = []byte(packageOPF(ed, edition.ID, generatedAt, edition.PublicationDate, sectionFiles, imgHrefs, imgTypes, extraLangs, hasCover))

	if err := os.MkdirAll(filepath.Dir(outputPath), 0o755); err != nil {
		return "", err
	}
	tmp, err := os.CreateTemp(filepath.Dir(outputPath), "."+filepath.Base(outputPath)+".*.tmp")
	if err != nil {
		return "", err
	}
	tmpPath := tmp.Name()
	cleanup := true
	defer func() {
		if cleanup {
			_ = os.Remove(tmpPath)
		}
	}()

	ts := zipTimestamp(generatedAt)
	zw := zip.NewWriter(tmp)
	if err := writeZipEntry(zw, "mimetype", []byte("application/epub+zip"), ts, zip.Store); err != nil {
		zw.Close()
		tmp.Close()
		return "", err
	}
	names := make([]string, 0, len(files))
	for name := range files {
		names = append(names, name)
	}
	sort.Strings(names)
	for _, name := range names {
		if err := writeZipEntry(zw, name, files[name], ts, zip.Deflate); err != nil {
			zw.Close()
			tmp.Close()
			return "", err
		}
	}
	if err := zw.Close(); err != nil {
		tmp.Close()
		return "", err
	}
	if err := tmp.Close(); err != nil {
		return "", err
	}
	if err := ValidateEPUB(tmpPath); err != nil {
		return "", err
	}
	if err := os.Rename(tmpPath, outputPath); err != nil {
		// Windows overwrite safety
		_ = os.Remove(outputPath)
		if err2 := os.Rename(tmpPath, outputPath); err2 != nil {
			return "", err2
		}
	}
	cleanup = false
	return outputPath, nil
}

// ValidateEPUB checks OCF container ordering, uncompressed mimetype, safe paths, and XML well-formedness.
func ValidateEPUB(path string) error {
	zr, err := zip.OpenReader(path)
	if err != nil {
		return fmt.Errorf("invalid EPUB archive: %w", err)
	}
	defer zr.Close()
	if len(zr.File) == 0 || zr.File[0].Name != "mimetype" {
		return errors.New("mimetype must be the first archive entry")
	}
	if zr.File[0].Method != zip.Store {
		return errors.New("mimetype must be stored without compression")
	}
	if len(zr.File[0].Extra) != 0 {
		return fmt.Errorf("mimetype must not have ZIP extra fields (got %d bytes)", len(zr.File[0].Extra))
	}
	req := map[string]bool{
		"META-INF/container.xml": false,
		"EPUB/package.opf":       false,
		"EPUB/nav.xhtml":         false,
	}
	for _, f := range zr.File {
		if strings.HasPrefix(f.Name, "/") || strings.Contains(f.Name, "..") {
			return fmt.Errorf("unsafe EPUB archive path: %s", f.Name)
		}
		if _, ok := req[f.Name]; ok {
			req[f.Name] = true
		}
		rc, err := f.Open()
		if err != nil {
			return err
		}
		data, err := io.ReadAll(rc)
		rc.Close()
		if err != nil {
			return err
		}
		if f.Name == "mimetype" && string(data) != "application/epub+zip" {
			return errors.New("incorrect EPUB mimetype")
		}
		if strings.HasSuffix(f.Name, ".xml") || strings.HasSuffix(f.Name, ".xhtml") || strings.HasSuffix(f.Name, ".opf") {
			dec := xml.NewDecoder(bytes.NewReader(data))
			for {
				_, err := dec.Token()
				if err == io.EOF {
					break
				}
				if err != nil {
					return fmt.Errorf("invalid XML in %s: %w", f.Name, err)
				}
			}
		}
	}
	for k, found := range req {
		if !found {
			return fmt.Errorf("required EPUB file missing: %s", k)
		}
	}
	return nil
}

func zipTimestamp(t time.Time) time.Time {
	t = t.UTC()
	if t.Year() < 1980 {
		t = time.Date(1980, 1, 1, 0, 0, 0, 0, time.UTC)
	}
	return time.Date(t.Year(), t.Month(), t.Day(), t.Hour(), t.Minute(), (t.Second()/2)*2, 0, time.UTC)
}

func writeZipEntry(zw *zip.Writer, name string, data []byte, ts time.Time, method uint16) error {
	hdr := &zip.FileHeader{
		Name:   name,
		Method: method,
	}
	if name == "mimetype" {
		// EPUB OCF 3.3 (PKG-005) forbids ZIP extra fields on the first `mimetype` entry;
		// leaving Modified zero prevents archive/zip from adding the 9-byte extended timestamp extra field.
		hdr.ModifiedTime = 0
		hdr.ModifiedDate = (1980-1980)<<9 | 1<<5 | 1
	} else {
		hdr.Modified = ts
		hdr.SetMode(0o644)
	}
	w, err := zw.CreateHeader(hdr)
	if err != nil {
		return err
	}
	_, err = w.Write(data)
	return err
}

func containerXML() string {
	return `<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
`
}

func xhtmlDoc(lang, title, body string) string {
	l := stdhtml.EscapeString(lang)
	return fmt.Sprintf(`<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="%s" xml:lang="%s">
<head><meta charset="UTF-8"/><title>%s</title><link rel="stylesheet" type="text/css" href="style.css"/></head>
<body>%s</body>
</html>
`, l, l, stdhtml.EscapeString(title), body)
}

func titlePageXHTML(ed config.EditionSettings, edition model.Edition) string {
	title := ed.Title
	if title == "" {
		title = publicationTitle
	}
	lang := ed.Language
	if lang == "" {
		lang = "en"
	}
	body := fmt.Sprintf(`<main class="title-page"><div class="title-box"><h1>%s</h1><p class="meta">%s<br/>~%d min</p></div></main>`,
		stdhtml.EscapeString(title), FormatDisplayDate(edition.PublicationDate), edition.EstimatedReadingMinutes())
	return xhtmlDoc(lang, title, body)
}

func contentsPageXHTML(ed config.EditionSettings, edition model.Edition, sections []sectionGroup) string {
	lang := ed.Language
	if lang == "" {
		lang = "en"
	}
	var entries strings.Builder
	for secIdx, grp := range sections {
		var storyItems strings.Builder
		for storyIdx, it := range grp.Items {
			href := storyHref(secIdx+1, grp.Name, storyIdx+1)
			langLbl := languageLabel(it.Language, lang)
			mins := it.EstimatedReadingMinutes
			if mins < 1 {
				mins = 1
			}
			var metaParts []string
			if it.SourceName != "" {
				metaParts = append(metaParts, it.SourceName)
			}
			if langLbl != "" {
				metaParts = append(metaParts, langLbl)
			}
			metaParts = append(metaParts, fmt.Sprintf("~%d min", mins))
			metaHTML := fmt.Sprintf(`<br/><span class="toc-meta">%s</span>`, stdhtml.EscapeString(strings.Join(metaParts, " · ")))

			langAttrs := ""
			if al, ok := text.NormalizeLanguageTag(it.Language); ok {
				esc := stdhtml.EscapeString(al)
				langAttrs = fmt.Sprintf(` lang="%s" xml:lang="%s"`, esc, esc)
			}
			// Kobo KePub footnote-popup guard + black link text override.
			fmt.Fprintf(&storyItems, `<li><a class="toc-link" href="%s#story-top"%s><span class="toc-title">%s</span></a>%s</li>`,
				href, langAttrs, stdhtml.EscapeString(it.Title), metaHTML)
		}
		fmt.Fprintf(&entries, `<li><span class="section-label">%s</span><ol class="contents-items">%s</ol></li>`,
			stdhtml.EscapeString(grp.Name), storyItems.String())
	}
	listHTML := `<p>No articles were published in this issue.</p>`
	if len(sections) > 0 {
		listHTML = `<ol class="contents-sections">` + entries.String() + `</ol>`
	}
	body := fmt.Sprintf(`<main class="contents"><div class="contents-page"><p class="issue-date">%s</p><h1>Contents</h1>%s</div></main>`,
		stdhtml.EscapeString(FormatDisplayDate(edition.PublicationDate)), listHTML)
	return xhtmlDoc(lang, "Contents", body)
}

func shortenTitle(s string, maxLen int) string {
	r := []rune(s)
	if len(r) <= maxLen {
		return s
	}
	cut := string(r[:maxLen-1])
	if idx := strings.LastIndexByte(cut, ' '); idx > 0 {
		cut = cut[:idx]
	}
	return strings.TrimRight(cut, " ,:;") + "…"
}

func navXHTML(ed config.EditionSettings, edition model.Edition, sections []sectionGroup) string {
	lang := ed.Language
	if lang == "" {
		lang = "en"
	}
	var entries strings.Builder
	for secIdx, grp := range sections {
		secHref := storyHref(secIdx+1, grp.Name, 1)
		var arts strings.Builder
		for storyIdx, it := range grp.Items {
			lbl := it.NavigationTitle
			if lbl == "" {
				lbl = shortenTitle(it.Title, 72)
			}
			fmt.Fprintf(&arts, `<li><a href="%s">%s</a></li>`, storyHref(secIdx+1, grp.Name, storyIdx+1), stdhtml.EscapeString(lbl))
		}
		fmt.Fprintf(&entries, `<li><a class="section-label" href="%s">%s</a><ol>%s</ol></li>`,
			secHref, stdhtml.EscapeString(grp.Name), arts.String())
	}
	if len(sections) == 0 {
		entries.WriteString(`<li><span>No articles were published in this issue.</span></li>`)
	}
	body := fmt.Sprintf(`<p class="issue-date">%s</p><nav epub:type="toc" id="toc" role="doc-toc"><h1>Contents</h1><ol>%s</ol></nav>`,
		stdhtml.EscapeString(FormatDisplayDate(edition.PublicationDate)), entries.String())
	return xhtmlDoc(lang, "Contents", body)
}

func sectionPageXHTML(lang, sectionName string, items []model.Item) string {
	var articles strings.Builder
	for _, it := range items {
		var metaParts []string
		if it.SourceName != "" {
			metaParts = append(metaParts, it.SourceName)
		}
		pubDisp := it.PublicationDateDisplay
		if pubDisp == "" && it.PublishedAt != nil {
			pubDisp = FormatDisplayDate(it.PublishedAt.UTC().Format("2006-01-02"))
		}
		if pubDisp != "" {
			metaParts = append(metaParts, pubDisp)
		}
		mins := it.EstimatedReadingMinutes
		if mins < 1 {
			mins = 1
		}
		metaParts = append(metaParts, fmt.Sprintf("~%d min", mins))
		metaHTML := fmt.Sprintf(`<p class="meta">%s</p>`, stdhtml.EscapeString(strings.Join(metaParts, " · ")))

		sourceLink := ""
		if it.CanonicalURL != "" && !strings.Contains(it.BodyXHTML, `<p class="sources">`) {
			sourceLink = fmt.Sprintf(`<p class="source-link"><a href="%s">Read original</a></p>`, stdhtml.EscapeString(it.CanonicalURL))
		}

		figure := ""
		if it.Image != nil && len(it.Image.Data) > 0 {
			img := it.Image
			capText := strings.ReplaceAll(stdhtml.EscapeString(img.Caption), "\n", "<br/>")
			credit := ""
			if img.Credit != "" {
				credit = fmt.Sprintf(`<small>Credit: %s</small>`, stdhtml.EscapeString(img.Credit))
			}
			capHTML := ""
			if capText != "" || credit != "" {
				capHTML = "<figcaption>" + capText + credit + "</figcaption>"
			}
			imgTag := fmt.Sprintf(`<img src="%s" alt="%s" width="%d" height="%d"/>`,
				stdhtml.EscapeString(img.Href()), stdhtml.EscapeString(img.Alt), img.Width, img.Height)
			if img.SourcePageURL != "" {
				imgTag = fmt.Sprintf(`<a href="%s">%s</a>`, stdhtml.EscapeString(img.SourcePageURL), imgTag)
			}
			figure = "<figure>" + imgTag + capHTML + "</figure>"
		}

		langAttrs := ""
		if al, ok := text.NormalizeLanguageTag(it.Language); ok {
			esc := stdhtml.EscapeString(al)
			langAttrs = fmt.Sprintf(` lang="%s" xml:lang="%s"`, esc, esc)
		}
		fmt.Fprintf(&articles, `<article id="%s"%s><h2>%s</h2>%s%s%s%s</article>`,
			ArticleID(it.Key), langAttrs, stdhtml.EscapeString(it.Title), metaHTML, figure, it.BodyXHTML, sourceLink)
	}
	body := fmt.Sprintf(`<div id="story-top"></div><main class="story-page"><h1 class="section-label">%s</h1>%s</main>`,
		stdhtml.EscapeString(sectionName), articles.String())
	return xhtmlDoc(lang, sectionName, body)
}

func coverPageXHTML(lang string) string {
	l := stdhtml.EscapeString(lang)
	return fmt.Sprintf(`<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="%s" xml:lang="%s">
<head><meta charset="UTF-8"/><title>Cover</title><style type="text/css">html, body { margin: 0; padding: 0; width: 100%%; height: 100%%; background: #ffffff; } svg { display: block; width: 100%%; height: 100%%; }</style></head>
<body epub:type="cover"><svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" width="100%%" height="100%%" viewBox="0 0 %d %d" preserveAspectRatio="xMidYMid meet"><image width="%d" height="%d" xlink:href="images/cover.png"/></svg></body>
</html>
`, l, l, coverWidth, coverHeight, coverWidth, coverHeight)
}

func editionCoverInfo(primaryLang string, edition model.Edition, sections []sectionGroup, extraLangs []string) CoverInfo {
	base := strings.ToLower(strings.Split(primaryLang, "-")[0])
	langs := []string{base}
	seen := map[string]bool{base: true}
	for _, l := range extraLangs {
		b := strings.ToLower(strings.Split(l, "-")[0])
		if b != "" && !seen[b] {
			seen[b] = true
			langs = append(langs, b)
		}
	}
	var headlines []string
	for _, it := range edition.Items {
		if t := strings.TrimSpace(it.Title); t != "" {
			headlines = append(headlines, t)
		}
	}
	var secSums []SectionSummary
	for _, g := range sections {
		tot := 0
		for _, it := range g.Items {
			if it.EstimatedReadingMinutes > 0 {
				tot += it.EstimatedReadingMinutes
			} else {
				tot++
			}
		}
		secSums = append(secSums, SectionSummary{Name: g.Name, Minutes: tot})
	}
	lead := ""
	var secH []string
	if len(headlines) > 0 {
		lead = headlines[0]
		if len(headlines) > 1 {
			secH = headlines[1:]
		}
	}
	return CoverInfo{
		IssueDate:          edition.PublicationDate,
		Title:              FormatDisplayDate(edition.PublicationDate),
		ReadingMinutes:     edition.EstimatedReadingMinutes(),
		StoryCount:         len(edition.Items),
		Languages:          langs,
		LeadHeadline:       lead,
		SecondaryHeadlines: secH,
		Sections:           secSums,
	}
}

func packageOPF(
	ed config.EditionSettings,
	issueID string,
	generatedAt time.Time,
	issueDate string,
	sectionFiles []string,
	imgHrefs []string,
	imgTypes map[string]string,
	extraLangs []string,
	hasCover bool,
) string {
	var manifest, spine strings.Builder
	manifest.WriteString(`<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>`)
	manifest.WriteString(`<item id="style" href="style.css" media-type="text/css"/>`)
	if hasCover {
		manifest.WriteString(`<item id="cover-page" href="cover.xhtml" media-type="application/xhtml+xml" properties="svg"/>`)
		manifest.WriteString(`<item id="cover-image" href="images/cover.png" media-type="image/png" properties="cover-image"/>`)
		spine.WriteString(`<itemref idref="cover-page"/>`)
	}
	manifest.WriteString(`<item id="title-page" href="title.xhtml" media-type="application/xhtml+xml"/>`)
	manifest.WriteString(`<item id="contents-page" href="contents.xhtml" media-type="application/xhtml+xml"/>`)
	spine.WriteString(`<itemref idref="title-page"/><itemref idref="contents-page"/>`)

	for i, href := range imgHrefs {
		fmt.Fprintf(&manifest, `<item id="image-%d" href="%s" media-type="%s"/>`, i+1, href, imgTypes[href])
	}
	for i, fn := range sectionFiles {
		id := fmt.Sprintf("section-%03d", i+1)
		fmt.Fprintf(&manifest, `<item id="%s" href="%s" media-type="application/xhtml+xml"/>`, id, strings.TrimPrefix(fn, "EPUB/"))
		fmt.Fprintf(&spine, `<itemref idref="%s"/>`, id)
	}
	lang := ed.Language
	if lang == "" {
		lang = "en"
	}
	pkgTitle := ed.Title
	if pkgTitle == "" {
		pkgTitle = publicationTitle
	}
	if issueDate != "" {
		pkgTitle = pkgTitle + " — " + FormatDisplayDate(issueDate)
	}
	var extraTags strings.Builder
	for _, l := range extraLangs {
		fmt.Fprintf(&extraTags, "\n    <dc:language>%s</dc:language>", stdhtml.EscapeString(l))
	}
	coverMeta := ""
	if hasCover {
		coverMeta = "\n    <meta name=\"cover\" content=\"cover-image\"/>"
	}
	return fmt.Sprintf(`<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id" xml:lang="%s">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="pub-id">%s</dc:identifier>
    <dc:title>%s</dc:title>
    <dc:language>%s</dc:language>%s
    <dc:date>%s</dc:date>
    <meta property="dcterms:modified">%s</meta>%s
  </metadata>
  <manifest>%s</manifest>
  <spine>%s</spine>
</package>
`, stdhtml.EscapeString(lang), stdhtml.EscapeString(issueID), stdhtml.EscapeString(pkgTitle),
		stdhtml.EscapeString(lang), extraTags.String(), stdhtml.EscapeString(issueDate),
		generatedAt.UTC().Format("2006-01-02T15:04:05Z"), coverMeta, manifest.String(), spine.String())
}
