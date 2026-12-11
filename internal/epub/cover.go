// Package epub builds deterministic, standards-compliant EPUB 3.3 morning editions,
// renders 300 PPI monochrome e-ink aperture covers using bundled Inter TTF fonts
// and NASA SRTM Prishtina topography, and converts EPUBs to Kobo KePub in memory.
package epub

import (
	"archive/zip"
	"bytes"
	"encoding/json"
	"encoding/xml"
	"fmt"
	"image"
	"image/color"
	"image/jpeg"
	"image/png"
	"io"
	"math"
	"os"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"

	"golang.org/x/image/font"
	"golang.org/x/image/font/opentype"
	"golang.org/x/image/math/fixed"

	"github.com/drinduka383/agu/internal/assets"
)

var (
	monthsFull = [12]string{
		"January", "February", "March", "April", "May", "June",
		"July", "August", "September", "October", "November", "December",
	}
	monthsShort = [12]string{
		"Jan", "Feb", "Mar", "Apr", "May", "Jun",
		"Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
	}
	minutesCoverRE = regexp.MustCompile(`(?i)~?\s*(\d+)\s*min\b`)
	langShortRE    = regexp.MustCompile(`^[a-z]{2,3}$`)
)

// SectionSummary pairs a section heading with its total reading minutes.
type SectionSummary struct {
	Name    string
	Minutes int
}

// CoverInfo holds edition metadata displayed on the monochrome e-ink poster cover.
type CoverInfo struct {
	IssueDate          string
	Title              string
	ReadingMinutes     int
	StoryCount         int
	Languages          []string
	LeadHeadline       string
	SecondaryHeadlines []string
	Sections           []SectionSummary
}

func parseISODate(iso string) (time.Time, bool) {
	t, err := time.Parse("2006-01-02", strings.TrimSpace(iso))
	if err != nil {
		return time.Time{}, false
	}
	return t, true
}

// FormatDisplayDate formats YYYY-MM-DD as "10 December 2026".
func FormatDisplayDate(iso string) string {
	t, ok := parseISODate(iso)
	if !ok {
		return iso
	}
	return fmt.Sprintf("%d %s %d", t.Day(), monthsFull[t.Month()-1], t.Year())
}

// FormatDescription builds concise Kobo book metadata description text.
func FormatDescription(info CoverInfo) string {
	parts := []string{FormatDisplayDate(info.IssueDate)}
	if info.ReadingMinutes > 0 {
		parts = append(parts, fmt.Sprintf("~%d min", info.ReadingMinutes))
	}
	if info.StoryCount > 0 {
		noun := "stories"
		if info.StoryCount == 1 {
			noun = "story"
		}
		parts = append(parts, fmt.Sprintf("%d %s", info.StoryCount, noun))
	}
	if len(info.Languages) > 1 {
		var ls []string
		for i := 0; i < len(info.Languages) && i < 3; i++ {
			ls = append(ls, strings.ToUpper(info.Languages[i]))
		}
		parts = append(parts, strings.Join(ls, " / "))
	}
	header := strings.Join(parts, " · ")
	if info.LeadHeadline != "" {
		return fmt.Sprintf("agu morning edition — %s. Lead: %s", header, info.LeadHeadline)
	}
	return fmt.Sprintf("agu morning edition — %s.", header)
}

// ExtractCoverInfo inspects an agu EPUB on disk to pull real headlines, languages, and reading time.
func ExtractCoverInfo(epubPath, issueDate, title, language string) CoverInfo {
	baseLang := strings.ToLower(strings.Split(language, "-")[0])
	if baseLang == "" {
		baseLang = "en"
	}
	fallback := CoverInfo{IssueDate: issueDate, Title: title, Languages: []string{baseLang}}
	if epubPath == "" {
		return fallback
	}
	if st, err := os.Stat(epubPath); err != nil || st.IsDir() {
		return fallback
	}
	zr, err := zip.OpenReader(epubPath)
	if err != nil {
		return fallback
	}
	defer zr.Close()

	readEntry := func(name string) ([]byte, bool) {
		for _, f := range zr.File {
			if f.Name == name {
				rc, err := f.Open()
				if err != nil {
					return nil, false
				}
				b, err := io.ReadAll(rc)
				rc.Close()
				return b, err == nil
			}
		}
		return nil, false
	}

	var langs []string
	seenLang := map[string]bool{}
	if raw, ok := readEntry("EPUB/package.opf"); ok {
		dec := xml.NewDecoder(bytes.NewReader(raw))
		for {
			tok, err := dec.Token()
			if err != nil {
				break
			}
			if se, ok := tok.(xml.StartElement); ok && se.Name.Local == "language" {
				var txt string
				if err := dec.DecodeElement(&txt, &se); err == nil {
					base := strings.ToLower(strings.Split(strings.TrimSpace(txt), "-")[0])
					if langShortRE.MatchString(base) && !seenLang[base] {
						seenLang[base] = true
						langs = append(langs, base)
					}
				}
			}
		}
	}

	readingMins := 0
	if raw, ok := readEntry("EPUB/title.xhtml"); ok {
		if m := minutesCoverRE.FindStringSubmatch(xmlPlainText(raw)); len(m) == 2 {
			if v, err := strconv.Atoi(m[1]); err == nil && v >= 1 {
				readingMins = v
			}
		}
	}

	var headlines []string
	var sections []SectionSummary
	if raw, ok := readEntry("EPUB/contents.xhtml"); ok {
		secIdx := map[string]int{}
		curSec := ""
		dec := xml.NewDecoder(bytes.NewReader(raw))
		for {
			tok, err := dec.Token()
			if err != nil {
				break
			}
			se, ok := tok.(xml.StartElement)
			if !ok {
				continue
			}
			cls := xmlAttr(se, "class")
			switch {
			case (se.Name.Local == "h2" && strings.Contains(cls, "contents-section")) ||
				((se.Name.Local == "a" || se.Name.Local == "span") && strings.Contains(cls, "section-label")):
				name := strings.Join(strings.Fields(decodeInnerText(dec, se.Name.Local)), " ")
				if name != "" {
					curSec = name
					if _, exists := secIdx[name]; !exists {
						secIdx[name] = len(sections)
						sections = append(sections, SectionSummary{Name: name, Minutes: 0})
					}
				}
			case se.Name.Local == "a" && strings.Contains(cls, "toc-link"):
				hl := strings.Join(strings.Fields(decodeInnerText(dec, se.Name.Local)), " ")
				if hl != "" {
					headlines = append(headlines, hl)
				}
			case se.Name.Local == "span" && strings.Contains(cls, "toc-meta") && curSec != "":
				meta := strings.Join(strings.Fields(decodeInnerText(dec, se.Name.Local)), " ")
				mins := 1
				if m := minutesCoverRE.FindStringSubmatch(meta); len(m) == 2 {
					if v, err := strconv.Atoi(m[1]); err == nil && v > 0 {
						mins = v
					}
				}
				sections[secIdx[curSec]].Minutes += mins
			}
		}
		for i := range sections {
			if sections[i].Minutes <= 0 {
				sections[i].Minutes = 1
			}
		}
	}
	if len(langs) == 0 {
		langs = []string{baseLang}
	}
	lead := ""
	var secondary []string
	if len(headlines) > 0 {
		lead = headlines[0]
		if len(headlines) > 1 {
			secondary = headlines[1:]
		}
	}
	return CoverInfo{
		IssueDate:          issueDate,
		Title:              title,
		ReadingMinutes:     readingMins,
		StoryCount:         len(headlines),
		Languages:          langs,
		LeadHeadline:       lead,
		SecondaryHeadlines: secondary,
		Sections:           sections,
	}
}

func xmlAttr(se xml.StartElement, name string) string {
	for _, a := range se.Attr {
		if a.Name.Local == name {
			return a.Value
		}
	}
	return ""
}

func decodeInnerText(dec *xml.Decoder, endLocal string) string {
	var b strings.Builder
	depth := 1
	for depth > 0 {
		tok, err := dec.Token()
		if err != nil {
			break
		}
		switch t := tok.(type) {
		case xml.StartElement:
			depth++
		case xml.EndElement:
			depth--
			if depth == 0 && t.Name.Local == endLocal {
				return b.String()
			}
		case xml.CharData:
			b.Write(t)
		}
	}
	return b.String()
}

func xmlPlainText(raw []byte) string {
	var b strings.Builder
	dec := xml.NewDecoder(bytes.NewReader(raw))
	for {
		tok, err := dec.Token()
		if err != nil {
			break
		}
		if cd, ok := tok.(xml.CharData); ok {
			b.Write(cd)
			b.WriteByte(' ')
		}
	}
	return b.String()
}

// --- Bundled Inter TTF fonts ---

type fontSet struct {
	displayBold *opentype.Font
	bold        *opentype.Font
	medium      *opentype.Font
	regular     *opentype.Font
}

var (
	fontsOnce sync.Once
	fontsData fontSet
)

func loadEmbeddedFonts() fontSet {
	fontsOnce.Do(func() {
		parse := func(name string) *opentype.Font {
			raw, err := assets.FontsFS.ReadFile("fonts/" + name)
			if err != nil {
				return nil
			}
			f, err := opentype.Parse(raw)
			if err != nil {
				return nil
			}
			return f
		}
		fontsData = fontSet{
			displayBold: parse("InterDisplay-Bold.ttf"),
			bold:        parse("Inter-Bold.ttf"),
			medium:      parse("Inter-Medium.ttf"),
			regular:     parse("Inter-Regular.ttf"),
		}
	})
	return fontsData
}

func makeFace(f *opentype.Font, px float64) font.Face {
	if px < 8 {
		px = 8
	}
	face, err := opentype.NewFace(f, &opentype.FaceOptions{
		Size:    px,
		DPI:     72,
		Hinting: font.HintingFull,
	})
	if err != nil {
		return nil
	}
	return face
}

// --- NASA SRTM Prishtina contours & 4x BOX-averaged relief cache ---

type contourLine struct {
	index bool
	pts   [][2]float64
}

var (
	contoursOnce sync.Once
	contoursData []contourLine
	reliefMu     sync.Mutex
	reliefCache  = map[[4]int]*image.Gray{}
)

func chaikinSmooth(pts [][2]float64) [][2]float64 {
	if len(pts) < 3 {
		return pts
	}
	closed := math.Abs(pts[0][0]-pts[len(pts)-1][0]) < 1e-6 && math.Abs(pts[0][1]-pts[len(pts)-1][1]) < 1e-6
	out := make([][2]float64, 0, len(pts)*2)
	if !closed {
		out = append(out, pts[0])
	}
	for i := 0; i < len(pts)-1; i++ {
		x0, y0 := pts[i][0], pts[i][1]
		x1, y1 := pts[i+1][0], pts[i+1][1]
		out = append(out, [2]float64{0.75*x0 + 0.25*x1, 0.75*y0 + 0.25*y1})
		out = append(out, [2]float64{0.25*x0 + 0.75*x1, 0.25*y0 + 0.75*y1})
	}
	if closed {
		out = append(out, out[0])
	} else {
		out = append(out, pts[len(pts)-1])
	}
	return out
}

func loadSmoothedContours() []contourLine {
	contoursOnce.Do(func() {
		var payload struct {
			Contours []struct {
				Index bool           `json:"index"`
				Lines [][][2]float64 `json:"lines"`
			} `json:"contours"`
		}
		if err := json.Unmarshal(assets.PrishtinaContoursJSON, &payload); err != nil {
			return
		}
		for _, grp := range payload.Contours {
			for _, ln := range grp.Lines {
				if len(ln) >= 2 {
					contoursData = append(contoursData, contourLine{
						index: grp.Index,
						pts:   chaikinSmooth(ln),
					})
				}
			}
		}
	})
	return contoursData
}

func drawThickPolyline(img *image.Gray, pts [][2]float64, ox, oy, side, width float64, fill uint8) {
	w := img.Bounds().Dx()
	h := img.Bounds().Dy()
	r := width / 2.0
	if r < 0.5 {
		r = 0.5
	}
	r2 := r * r
	pix := img.Pix
	stride := img.Stride

	for i := 0; i < len(pts)-1; i++ {
		x0 := ox + pts[i][0]*side
		y0 := oy + pts[i][1]*side
		x1 := ox + pts[i+1][0]*side
		y1 := oy + pts[i+1][1]*side

		minX := int(math.Floor(math.Min(x0, x1) - r))
		maxX := int(math.Ceil(math.Max(x0, x1) + r))
		minY := int(math.Floor(math.Min(y0, y1) - r))
		maxY := int(math.Ceil(math.Max(y0, y1) + r))
		if maxX < 0 || maxY < 0 || minX >= w || minY >= h {
			continue
		}
		if minX < 0 {
			minX = 0
		}
		if minY < 0 {
			minY = 0
		}
		if maxX >= w {
			maxX = w - 1
		}
		if maxY >= h {
			maxY = h - 1
		}
		dx := x1 - x0
		dy := y1 - y0
		len2 := dx*dx + dy*dy
		invLen2 := 0.0
		if len2 >= 1e-9 {
			invLen2 = 1.0 / len2
		}

		for py := minY; py <= maxY; py++ {
			cy := float64(py) + 0.5
			dy0 := cy - y0
			dy0Mul := dy0 * dy
			rowOff := py * stride
			for px := minX; px <= maxX; px++ {
				cx := float64(px) + 0.5
				dx0 := cx - x0
				var d2 float64
				if invLen2 == 0 {
					d2 = dx0*dx0 + dy0*dy0
				} else {
					t := (dx0*dx + dy0Mul) * invLen2
					if t < 0 {
						t = 0
					} else if t > 1 {
						t = 1
					}
					ex := dx0 - t*dx
					ey := dy0 - t*dy
					d2 = ex*ex + ey*ey
				}
				if d2 <= r2 {
					pix[rowOff+px] = fill
				}
			}
		}
	}
}

func renderPrishtinaField(w, hy, uInt int, small bool) *image.Gray {
	smallInt := 0
	if small {
		smallInt = 1
	}
	key := [4]int{w, hy, uInt, smallInt}
	reliefMu.Lock()
	if cached, ok := reliefCache[key]; ok {
		reliefMu.Unlock()
		return cached
	}
	reliefMu.Unlock()

	const ss = 4
	hi := image.NewGray(image.Rect(0, 0, w*ss, hy*ss))
	side := math.Max(float64(w), float64(hy)) * 1.10 * ss
	ox := (float64(w*ss) - side) / 2.0
	oy := (float64(hy*ss)-side)/2.0 + float64(hy*ss)*0.04
	u := float64(uInt)

	var majW, minW float64
	var majFill, minFill uint8
	if small {
		majW = math.Max(4, math.Round(u*0.0022*2.0*ss))
		minW = math.Max(2, math.Round(u*0.0011*1.6*ss))
		majFill = 96
		minFill = 44
	} else {
		majW = math.Max(4, math.Round(u*0.0023*ss))
		minW = math.Max(4, math.Round(u*0.0014*ss))
		majFill = 119
		minFill = 51
	}
	contours := loadSmoothedContours()
	for _, c := range contours {
		if !c.index {
			drawThickPolyline(hi, c.pts, ox, oy, side, minW, minFill)
		}
	}
	for _, c := range contours {
		if c.index {
			drawThickPolyline(hi, c.pts, ox, oy, side, majW, majFill)
		}
	}

	// Exact 4x4 BOX average downsample
	dst := image.NewGray(image.Rect(0, 0, w, hy))
	hiPix := hi.Pix
	hiStride := hi.Stride
	for y := 0; y < hy; y++ {
		baseY := y * ss
		dstOff := y * dst.Stride
		for x := 0; x < w; x++ {
			baseX := x * ss
			sum := 0
			for dy := 0; dy < ss; dy++ {
				rOff := (baseY+dy)*hiStride + baseX
				sum += int(hiPix[rOff]) + int(hiPix[rOff+1]) + int(hiPix[rOff+2]) + int(hiPix[rOff+3])
			}
			dst.Pix[dstOff+x] = uint8((sum + 8) / 16)
		}
	}

	reliefMu.Lock()
	if len(reliefCache) > 8 {
		reliefCache = map[[4]int]*image.Gray{}
	}
	reliefCache[key] = dst
	reliefMu.Unlock()
	return dst
}

// --- Typography helpers ---

func measureWidth(face font.Face, s string, tracking float64) float64 {
	if s == "" || face == nil {
		return 0
	}
	adv := float64(font.MeasureString(face, s)) / 64.0
	runes := len([]rune(s))
	if runes > 1 {
		adv += tracking * float64(runes-1)
	}
	return adv
}

func inkBox(face font.Face, s string, tracking float64) (float64, float64, float64, float64) {
	if s == "" || face == nil {
		return 0, -10, 10, 0
	}
	if tracking == 0 {
		b, _ := font.BoundString(face, s)
		return float64(b.Min.X) / 64.0, float64(b.Min.Y) / 64.0, float64(b.Max.X) / 64.0, float64(b.Max.Y) / 64.0
	}
	x0, y0 := 1e9, 1e9
	x1, y1 := -1e9, -1e9
	runes := []rune(s)
	var prev rune
	ox := 0.0
	for i, r := range runes {
		if i > 0 {
			ox += float64(face.Kern(prev, r))/64.0 + tracking
		}
		b, adv, ok := face.GlyphBounds(r)
		if ok {
			x0 = math.Min(x0, ox+float64(b.Min.X)/64.0)
			y0 = math.Min(y0, float64(b.Min.Y)/64.0)
			x1 = math.Max(x1, ox+float64(b.Max.X)/64.0)
			y1 = math.Max(y1, float64(b.Max.Y)/64.0)
			ox += float64(adv) / 64.0
		}
		prev = r
	}
	if x0 > x1 {
		return 0, -10, 10, 0
	}
	return x0, y0, x1, y1
}

func capHeight(face font.Face) float64 {
	if face == nil {
		return 10
	}
	_, y0, _, _ := inkBox(face, "H", 0)
	if -y0 < 6 {
		return 6
	}
	return -y0
}

func drawBaselineText(dst *image.Gray, x, y float64, s string, face font.Face, fill uint8, tracking float64, align string) float64 {
	if s == "" || face == nil {
		return 0
	}
	w := measureWidth(face, s, tracking)
	switch align {
	case "m":
		x -= w / 2.0
	case "r":
		x -= w
	}
	d := &font.Drawer{
		Dst:  dst,
		Src:  image.NewUniform(color.Gray{Y: fill}),
		Face: face,
	}
	if tracking == 0 {
		d.Dot = fixed.P(int(math.Round(x)), int(math.Round(y)))
		d.DrawString(s)
		return w
	}
	runes := []rune(s)
	var prev rune
	ox := x
	for i, r := range runes {
		if i > 0 {
			ox += float64(face.Kern(prev, r))/64.0 + tracking
		}
		d.Dot = fixed.P(int(math.Round(ox)), int(math.Round(y)))
		d.DrawString(string(r))
		if adv, ok := face.GlyphAdvance(r); ok {
			ox += float64(adv) / 64.0
		}
		prev = r
	}
	return w
}

func fillRect(dst *image.Gray, x0, y0, x1, y1 int, fill uint8) {
	b := dst.Bounds()
	if x0 < b.Min.X {
		x0 = b.Min.X
	}
	if y0 < b.Min.Y {
		y0 = b.Min.Y
	}
	if x1 > b.Max.X {
		x1 = b.Max.X
	}
	if y1 > b.Max.Y {
		y1 = b.Max.Y
	}
	for y := y0; y < y1; y++ {
		off := y * dst.Stride
		for x := x0; x < x1; x++ {
			dst.Pix[off+x] = fill
		}
	}
}

func drawHRule(dst *image.Gray, x0, y, x1 float64, width int, fill uint8) {
	if width < 1 {
		width = 1
	}
	top := int(math.Round(y - float64(width)/2.0))
	fillRect(dst, int(math.Round(x0)), top, int(math.Round(x1)), top+width, fill)
}

func drawVRule(dst *image.Gray, x, y0, y1 float64, width int, fill uint8) {
	if width < 1 {
		width = 1
	}
	left := int(math.Round(x - float64(width)/2.0))
	fillRect(dst, left, int(math.Round(y0)), left+width, int(math.Round(y1))+1, fill)
}

func wrapLines(s string, face font.Face, maxWidth float64, maxLines int) []string {
	clean := strings.Join(strings.Fields(s), " ")
	if clean == "" || maxLines <= 0 {
		return nil
	}
	words := strings.Split(clean, " ")
	var lines []string
	cur := ""
	idx := 0
	for idx < len(words) {
		word := words[idx]
		cand := word
		if cur != "" {
			cand = cur + " " + word
		}
		if measureWidth(face, cand, 0) <= maxWidth {
			cur = cand
			idx++
			continue
		}
		if cur == "" {
			r := []rune(word)
			for len(r) > 1 && measureWidth(face, string(r)+"…", 0) > maxWidth {
				r = r[:len(r)-1]
			}
			lines = append(lines, string(r)+"…")
			idx++
		} else {
			lines = append(lines, cur)
			cur = ""
		}
		if len(lines) == maxLines {
			if idx < len(words) {
				last := strings.TrimRight(lines[len(lines)-1], " .,;:-·")
				r := []rune(last)
				for len(r) > 1 && measureWidth(face, string(r)+"…", 0) > maxWidth {
					r = []rune(strings.TrimRight(string(r[:len(r)-1]), " .,;:-·"))
				}
				lines[len(lines)-1] = string(r) + "…"
			}
			return lines
		}
	}
	if cur != "" && len(lines) < maxLines {
		lines = append(lines, cur)
	}
	return lines
}

func balancedWrap(s string, face font.Face, maxWidth float64, maxLines int) []string {
	base := wrapLines(s, face, maxWidth, maxLines)
	if len(base) == 0 {
		return base
	}
	for _, l := range base {
		if strings.HasSuffix(l, "…") {
			return base
		}
	}
	lo, hi := maxWidth*0.4, maxWidth
	best := base
	for i := 0; i < 16; i++ {
		mid := (lo + hi) / 2.0
		trial := wrapLines(s, face, mid, maxLines)
		ell := false
		for _, l := range trial {
			if strings.HasSuffix(l, "…") {
				ell = true
				break
			}
		}
		if len(trial) == len(base) && !ell {
			best = trial
			hi = mid
		} else {
			lo = mid
		}
	}
	return best
}

func balancedSectionLines(sections []string, face font.Face, maxWidth float64, maxLines int) []string {
	if len(sections) == 0 {
		return nil
	}
	greedy := func(limit float64) []string {
		var out []string
		cur := ""
		for _, item := range sections {
			cand := item
			if cur != "" {
				cand = cur + " · " + item
			}
			if cur != "" && measureWidth(face, cand, 0) > limit {
				out = append(out, cur)
				cur = item
			} else {
				cur = cand
			}
		}
		if cur != "" {
			out = append(out, cur)
		}
		return out
	}
	base := greedy(maxWidth)
	if len(base) > maxLines {
		return base[:maxLines]
	}
	best := base
	lo, hi := maxWidth*0.4, maxWidth
	for i := 0; i < 16; i++ {
		mid := (lo + hi) / 2.0
		trial := greedy(mid)
		ok := len(trial) == len(base)
		if ok {
			for _, l := range trial {
				if measureWidth(face, l, 0) > maxWidth {
					ok = false
					break
				}
			}
		}
		if ok {
			best = trial
			hi = mid
		} else {
			lo = mid
		}
	}
	return best
}

func renderAperture(info CoverInfo, w, h int) *image.Gray {
	const ink uint8 = 0
	const paper uint8 = 255
	fonts := loadEmbeddedFonts()
	u := math.Min(float64(w), float64(h)*0.75)
	small := u < 520.0
	hy := int(math.Round(float64(h)*0.705/8.0)) * 8
	if hy < 8 {
		hy = 8
	}
	if hy > h-24 {
		hy = h - 24
	}
	pad := int(math.Round(float64(w) * 0.07))
	if pad < 8 {
		pad = 8
	}

	canvas := image.NewGray(image.Rect(0, 0, w, h))
	for i := range canvas.Pix {
		canvas.Pix[i] = paper
	}
	relief := renderPrishtinaField(w, hy, int(math.Round(u)), small)
	for y := 0; y < hy; y++ {
		copy(canvas.Pix[y*canvas.Stride:y*canvas.Stride+w], relief.Pix[y*relief.Stride:y*relief.Stride+w])
	}

	// 2. Full-width oversized 'agu' poster wordmark
	targetW := math.Max(24.0, float64(w-2*pad))
	wordSize := math.Max(16.0, u*0.50)
	var wordFace font.Face
	var wordTrack float64
	for i := 0; i < 3; i++ {
		wordFace = makeFace(fonts.displayBold, math.Round(wordSize))
		wordTrack = -wordSize * 0.045
		bx0, _, bx1, _ := inkBox(wordFace, "agu", wordTrack)
		span := math.Max(1.0, bx1-bx0)
		wordSize *= targetW / span
	}
	wordFace = makeFace(fonts.displayBold, math.Round(wordSize))
	wordTrack = -wordSize * 0.045
	bx0, by0, _, by1 := inkBox(wordFace, "agu", wordTrack)
	wordBase := float64(h)*0.055 - by0
	drawBaselineText(canvas, float64(pad)-bx0, wordBase, "agu", wordFace, paper, wordTrack, "l")

	// 3. 'Morning Edition' + '—— No. XXX ——' optically centered between agu and obi
	aguOpticalBottom := wordBase + by1*0.35
	mfSize := math.Max(9.0, math.Round(u*0.034))
	mf := makeFace(fonts.medium, mfSize)
	mfCap := capHeight(mf)
	spaceCenter := (aguOpticalBottom + float64(hy)) / 2.0

	parsedDate, hasDate := parseISODate(info.IssueDate)
	issueLabel := ""
	if hasDate {
		issueLabel = fmt.Sprintf("No. %03d", parsedDate.YearDay())
	}
	if !small && issueLabel != "" {
		subGap := u * 0.058
		markBase := spaceCenter + (mfCap-subGap)/2.0
		drawBaselineText(canvas, float64(w)/2.0, markBase, "Morning Edition", mf, paper, mfSize*0.03, "m")
		subF := makeFace(fonts.regular, math.Max(8.0, math.Round(u*0.0235)))
		subY := markBase + subGap
		subW := measureWidth(subF, issueLabel, 0)
		drawBaselineText(canvas, float64(w)/2.0, subY, issueLabel, subF, paper, 0, "m")
		ry := subY - capHeight(subF)*0.42
		ruleLen := u * 0.062
		ruleW := int(math.Max(1, math.Round(u*0.0019)))
		gap := u * 0.022
		drawHRule(canvas, float64(w)/2.0-subW/2.0-gap-ruleLen, ry, float64(w)/2.0-subW/2.0-gap, ruleW, paper)
		drawHRule(canvas, float64(w)/2.0+subW/2.0+gap, ry, float64(w)/2.0+subW/2.0+gap+ruleLen, ruleW, paper)
	} else {
		markBase := spaceCenter + mfCap/2.0
		drawBaselineText(canvas, float64(w)/2.0, markBase, "Morning Edition", mf, paper, mfSize*0.03, "m")
	}

	// 4. Crisp pure-white obi band
	dayNum, monthFull, monthShort, yearStr, weekdayStr := "—", "", "", "", ""
	if hasDate {
		dayNum = fmt.Sprintf("%02d", parsedDate.Day())
		monthFull = monthsFull[parsedDate.Month()-1]
		monthShort = monthsShort[parsedDate.Month()-1]
		yearStr = strconv.Itoa(parsedDate.Year())
		weekdayStr = parsedDate.Weekday().String()
	}
	topFactor, botFactor := 0.052, 0.050
	if small {
		topFactor, botFactor = 0.045, 0.045
	}
	top := float64(hy) + float64(h)*topFactor
	bottom := float64(h) - float64(h)*botFactor
	rx := float64(w - pad)

	numScale, monScale := 0.150, 0.032
	monFontSrc := fonts.medium
	if small {
		numScale, monScale = 0.20, 0.068
		monFontSrc = fonts.bold
	}
	numF := makeFace(fonts.displayBold, math.Max(14.0, math.Round(u*numScale)))
	monSize := math.Max(8.0, math.Round(u*monScale))
	monF := makeFace(monFontSrc, monSize)
	yrF := makeFace(fonts.regular, math.Max(8.0, math.Round(u*0.0245)))
	nbx0, nby0, nbx1, nby1 := inkBox(numF, dayNum, 0)
	leadText := info.LeadHeadline
	if leadText == "" {
		leadText = FormatDisplayDate(info.IssueDate)
	}

	if small {
		rightW := math.Max(nbx1-nbx0, measureWidth(monF, monthShort, 0))
		colX := rx - rightW
		drawBaselineText(canvas, colX-nbx0, top-nby0, dayNum, numF, ink, 0, "l")
		if monthShort != "" {
			drawBaselineText(canvas, colX, bottom, monthShort, monF, ink, 0, "l")
		}
		divX := colX - u*0.048
		drawVRule(canvas, divX, top, bottom, int(math.Max(1, math.Round(u*0.004))), ink)

		leftW := math.Max(24.0, divX-u*0.048-float64(pad))
		smMetaF := makeFace(fonts.medium, math.Max(8.0, math.Round(u*0.040)))
		var smParts []string
		if info.ReadingMinutes > 0 {
			smParts = append(smParts, fmt.Sprintf("~%d min", info.ReadingMinutes))
		}
		if info.StoryCount > 0 && w >= 220 {
			noun := "stories"
			if info.StoryCount == 1 {
				noun = "story"
			}
			smParts = append(smParts, fmt.Sprintf("%d %s", info.StoryCount, noun))
		} else if len(info.Languages) > 0 && w >= 220 {
			var ls []string
			for i := 0; i < len(info.Languages) && i < 2; i++ {
				ls = append(ls, strings.ToUpper(info.Languages[i]))
			}
			smParts = append(smParts, strings.Join(ls, " · "))
		}
		smMeta := strings.Join(smParts, " · ")
		if smMeta != "" && measureWidth(smMetaF, smMeta, 0) > leftW && info.ReadingMinutes > 0 {
			smMeta = fmt.Sprintf("~%d min", info.ReadingMinutes)
		}
		metaTop := bottom
		if smMeta != "" {
			metaTop = bottom - capHeight(smMetaF)
		}
		var hf font.Face
		var hfSize, lineStep float64
		var lines []string
		for _, sc := range []float64{0.056, 0.052, 0.048} {
			candSz := math.Max(8.0, math.Round(u*sc))
			candF := makeFace(fonts.bold, candSz)
			candStep := candSz * 1.15
			availH := bottom - top
			if smMeta != "" {
				availH = metaTop - top - candSz*0.45
			}
			maxHL := int(math.Floor((availH-capHeight(candF))/candStep)) + 1
			if maxHL < 1 {
				maxHL = 1
			}
			if maxHL > 3 {
				maxHL = 3
			}
			candLines := wrapLines(leadText, candF, leftW, maxHL)
			hf, hfSize, lineStep, lines = candF, candSz, candStep, candLines
			if len(candLines) > 0 && !strings.HasSuffix(candLines[len(candLines)-1], "…") {
				break
			}
		}
		y := top + capHeight(hf)
		limitY := bottom + 2
		if smMeta != "" {
			limitY = metaTop - 2
		}
		for _, line := range lines {
			if y > limitY {
				break
			}
			drawBaselineText(canvas, float64(pad), y, line, hf, ink, -hfSize*0.01, "l")
			y += lineStep
		}
		if smMeta != "" {
			drawBaselineText(canvas, float64(pad), bottom, smMeta, smMetaF, ink, 0, "l")
		}
		return canvas
	}

	// Full-size upright date block on the right
	colW := math.Max(nbx1-nbx0, math.Max(measureWidth(monF, monthFull, 0), measureWidth(yrF, weekdayStr, 0)))
	colX := rx - colW
	drawBaselineText(canvas, colX-nbx0, top-nby0, dayNum, numF, ink, 0, "l")
	y := top + (nby1 - nby0) + u*0.040 + capHeight(monF)
	if monthFull != "" {
		drawBaselineText(canvas, colX, y, monthFull, monF, ink, 0, "l")
		y += monSize * 1.30
	}
	if yearStr != "" {
		drawBaselineText(canvas, colX, y, yearStr, yrF, ink, 0, "l")
	}
	if weekdayStr != "" {
		drawBaselineText(canvas, colX, bottom, weekdayStr, yrF, ink, 0, "l")
	}

	divX := colX - u*0.045
	drawVRule(canvas, divX, top, bottom, int(math.Max(1, math.Round(u*0.0019))), ink)

	// Full-size left editorial column
	leftW := math.Max(60.0, divX-u*0.045-float64(pad))
	hfSize := math.Max(10.0, math.Round(u*0.0375))
	hf := makeFace(fonts.bold, hfSize)
	y = top + capHeight(hf)
	for _, line := range balancedWrap(leadText, hf, leftW, 3) {
		drawBaselineText(canvas, float64(pad), y, line, hf, ink, -hfSize*0.01, "l")
		y += hfSize * 1.16
	}

	metaF := makeFace(fonts.medium, math.Max(8.0, math.Round(u*0.0245)))
	var metaParts []string
	if info.ReadingMinutes > 0 {
		metaParts = append(metaParts, fmt.Sprintf("~%d min", info.ReadingMinutes))
	}
	if info.StoryCount > 0 {
		noun := "stories"
		if info.StoryCount == 1 {
			noun = "story"
		}
		metaParts = append(metaParts, fmt.Sprintf("%d %s", info.StoryCount, noun))
	}
	if len(info.Languages) > 0 {
		var ls []string
		for i := 0; i < len(info.Languages) && i < 3; i++ {
			ls = append(ls, strings.ToUpper(info.Languages[i]))
		}
		metaParts = append(metaParts, strings.Join(ls, " · "))
	}
	metaLine := strings.Join(metaParts, "  ·  ")
	if metaLine != "" {
		drawBaselineText(canvas, float64(pad), bottom, metaLine, metaF, ink, 0, "l")
	}

	var secNames []string
	for i := 0; i < len(info.Sections) && i < 7; i++ {
		secNames = append(secNames, info.Sections[i].Name)
	}
	if len(secNames) > 0 {
		var sf font.Face
		var sfSize float64
		var secLines []string
		for _, sc := range []float64{0.0245, 0.0225, 0.0205} {
			sfSize = math.Max(8.0, math.Round(u*sc))
			sf = makeFace(fonts.regular, sfSize)
			trial := balancedSectionLines(secNames, sf, leftW, 2)
			joinedCount := 0
			for _, l := range trial {
				joinedCount += strings.Count(l, " · ") + 1
			}
			secLines = trial
			if joinedCount >= len(secNames) {
				break
			}
		}
		lh := sfSize * 1.45
		if len(secLines) > 0 {
			extra := -0.4
			if metaLine != "" {
				extra = 0.6
			}
			sy := bottom - lh*(float64(len(secLines))+extra)
			if sy > y+sfSize*0.4 {
				for _, line := range secLines {
					drawBaselineText(canvas, float64(pad), sy, line, sf, ink, 0, "l")
					sy += lh
				}
			}
		}
	}
	return canvas
}

func clampDims(width, height int) (int, int) {
	if width < 80 {
		width = 80
	}
	if width > 1600 {
		width = 1600
	}
	if height < 100 {
		height = 100
	}
	if height > 2000 {
		height = 2000
	}
	return width, height
}

// RenderCoverPNG renders a lossless 300 PPI monochrome e-ink cover as PNG bytes.
func RenderCoverPNG(info CoverInfo, width, height int, style string) []byte {
	w, h := clampDims(width, height)
	img := renderAperture(info, w, h)
	var buf bytes.Buffer
	enc := png.Encoder{CompressionLevel: png.DefaultCompression}
	_ = enc.Encode(&buf, img)
	return buf.Bytes()
}

// RenderCoverJPEG renders a high-quality monochrome e-ink cover as JPEG bytes (for Kobo Sync).
func RenderCoverJPEG(info CoverInfo, width, height int, style string) []byte {
	w, h := clampDims(width, height)
	img := renderAperture(info, w, h)
	var buf bytes.Buffer
	_ = jpeg.Encode(&buf, img, &jpeg.Options{Quality: 95})
	return buf.Bytes()
}
