// Package images selects, validates, fetches, resizes, and compresses images
// for e-ink EPUB packaging with strict host-trust and size bounds.
package images

import (
	"bytes"
	"context"
	"errors"
	"image"
	"image/color"
	"image/jpeg"
	"image/png"
	"math"
	"net/http"
	"net/url"
	"regexp"
	"strconv"
	"strings"

	"golang.org/x/image/draw"
	_ "golang.org/x/image/webp"
	"golang.org/x/net/html"

	"github.com/drinduka383/agu/internal/config"
	"github.com/drinduka383/agu/internal/model"
	"github.com/drinduka383/agu/internal/netguard"
)

const (
	MaxDownloadBytes = 2_000_000
	MaxPixels        = 8_000_000
	MaxDimension     = 1200
	EinkMaxDimension = 900
	MaxPackagedBytes = 180_000
)

var (
	decorationRE = regexp.MustCompile(`(?i)(?:^|[-_\s/])(?:logo|avatar|favicon|icon|sprite|banner|advertisement|advert|promo|tracking|pixel|share|social)(?:[-_\s/.]|$)`)
	hiddenStyRE  = regexp.MustCompile(`(?i)display\s*:\s*none|visibility\s*:\s*hidden`)
	ctrlCharRE   = regexp.MustCompile(`[\x00-\x20\x7f]`)
)

func TrustedImageURL(raw, articleURL, feedURL string, trustedHosts []string) string {
	if raw == "" || ctrlCharRE.MatchString(raw) {
		return ""
	}
	baseU, err := url.Parse(articleURL)
	if err != nil {
		return ""
	}
	u, err := baseU.Parse(raw)
	if err != nil {
		return ""
	}
	if strings.ToLower(u.Scheme) != "https" || u.User != nil {
		return ""
	}
	port := u.Port()
	if port != "" && port != "443" {
		return ""
	}
	host := strings.TrimPrefix(strings.TrimRight(strings.ToLower(u.Hostname()), "."), "www.")
	if host == "" {
		return ""
	}
	allowed := map[string]struct{}{}
	if ah := strings.TrimPrefix(strings.TrimRight(strings.ToLower(baseU.Hostname()), "."), "www."); ah != "" {
		allowed[ah] = struct{}{}
	}
	if fu, err := url.Parse(feedURL); err == nil {
		if fh := strings.TrimPrefix(strings.TrimRight(strings.ToLower(fu.Hostname()), "."), "www."); fh != "" {
			allowed[fh] = struct{}{}
		}
	}
	for _, h := range trustedHosts {
		if ch := strings.TrimRight(strings.ToLower(strings.TrimSpace(h)), "."); ch != "" {
			allowed[ch] = struct{}{}
		}
	}
	trusted := false
	for a := range allowed {
		if host == a || strings.HasSuffix(host, "."+a) {
			trusted = true
			break
		}
	}
	if !trusted {
		return ""
	}
	u.Fragment = ""
	return u.String()
}

func usefulSize(w, h int) bool {
	if w <= 0 || h <= 0 {
		return false
	}
	mn, mx := w, h
	if h < mn {
		mn, mx = h, w
	}
	return mn >= 240 && float64(mx)/float64(mn) <= 3.5
}

// SelectImage inspects an HTML fragment or document for og:image, twitter:image,
// or an early editorial <figure><img> from a trusted publisher host.
func SelectImage(rawHTML, articleURL, feedURL string, trustedHosts []string) *model.ArticleImage {
	if strings.TrimSpace(rawHTML) == "" || articleURL == "" {
		return nil
	}
	doc, err := html.Parse(strings.NewReader(rawHTML))
	if err != nil {
		return nil
	}
	// 1. Page meta tags (og:image, twitter:image)
	metas := map[string]string{}
	var walkMeta func(*html.Node)
	walkMeta = func(n *html.Node) {
		if n.Type == html.ElementNode && n.Data == "meta" {
			var key, content string
			for _, a := range n.Attr {
				switch strings.ToLower(a.Key) {
				case "property", "name":
					if key == "" {
						key = strings.ToLower(strings.TrimSpace(a.Val))
					}
				case "content":
					content = strings.Join(strings.Fields(a.Val), " ")
				}
			}
			if key != "" && content != "" {
				if _, exists := metas[key]; !exists {
					metas[key] = content
				}
			}
		}
		for c := n.FirstChild; c != nil; c = c.NextSibling {
			walkMeta(c)
		}
	}
	walkMeta(doc)
	for _, spec := range [][4]string{
		{"og:image", "og:image:alt", "og:image:width", "og:image:height"},
		{"twitter:image", "twitter:image:alt", "twitter:image:width", "twitter:image:height"},
		{"twitter:image:src", "twitter:image:alt", "twitter:image:width", "twitter:image:height"},
	} {
		src := metas[spec[0]]
		alt := metas[spec[1]]
		if src == "" {
			continue
		}
		u := TrustedImageURL(src, articleURL, feedURL, trustedHosts)
		if u == "" || decorationRE.MatchString(src+" "+alt) {
			continue
		}
		w, errW := strconv.Atoi(metas[spec[2]])
		h, errH := strconv.Atoi(metas[spec[3]])
		if errW == nil && errH == nil && !usefulSize(w, h) {
			continue
		}
		return &model.ArticleImage{SourceURL: u, Alt: alt, Caption: alt}
	}

	// 2. Early editorial <figure> inside <article> or <main> (or doc)
	scope := findFirstElement(doc, "article", "main")
	if scope == nil {
		scope = doc
	}
	paragraphsSeen := 0
	var found *model.ArticleImage
	var walkFig func(*html.Node)
	walkFig = func(n *html.Node) {
		if found != nil || paragraphsSeen > 3 {
			return
		}
		if n.Type == html.ElementNode {
			if n.Data == "p" {
				if len(strings.Fields(nodeText(n))) >= 20 {
					paragraphsSeen++
				}
			} else if n.Data == "figure" {
				if img := figureImage(n, articleURL, feedURL, trustedHosts); img != nil {
					found = img
					return
				}
			}
		}
		for c := n.FirstChild; c != nil; c = c.NextSibling {
			walkFig(c)
		}
	}
	walkFig(scope)
	return found
}

func findFirstElement(n *html.Node, tags ...string) *html.Node {
	if n.Type == html.ElementNode {
		for _, t := range tags {
			if n.Data == t {
				return n
			}
		}
	}
	for c := n.FirstChild; c != nil; c = c.NextSibling {
		if got := findFirstElement(c, tags...); got != nil {
			return got
		}
	}
	return nil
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

func nodeText(n *html.Node) string {
	var b strings.Builder
	var walk func(*html.Node)
	walk = func(cur *html.Node) {
		if cur.Type == html.ElementNode && (cur.Data == "script" || cur.Data == "style") {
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
	return strings.Join(strings.Fields(b.String()), " ")
}

func isHiddenOrDecor(n *html.Node) bool {
	for cur := n; cur != nil; cur = cur.Parent {
		if cur.Type != html.ElementNode {
			continue
		}
		switch cur.Data {
		case "nav", "aside", "footer", "header", "form":
			return true
		}
		if hasAttr(cur, "hidden") || strings.EqualFold(attrVal(cur, "aria-hidden"), "true") {
			return true
		}
		if hiddenStyRE.MatchString(attrVal(cur, "style")) {
			return true
		}
		role := strings.ToLower(attrVal(cur, "role"))
		if role == "navigation" || role == "button" {
			return true
		}
		if decorationRE.MatchString(attrVal(cur, "class") + " " + attrVal(cur, "id")) {
			return true
		}
	}
	return false
}

func figureImage(fig *html.Node, articleURL, feedURL string, trustedHosts []string) *model.ArticleImage {
	var imgs []*html.Node
	var findImgs func(*html.Node)
	findImgs = func(n *html.Node) {
		if n.Type == html.ElementNode && n.Data == "img" {
			imgs = append(imgs, n)
		}
		for c := n.FirstChild; c != nil; c = c.NextSibling {
			findImgs(c)
		}
	}
	findImgs(fig)
	if len(imgs) != 1 || isHiddenOrDecor(imgs[0]) {
		return nil
	}
	img := imgs[0]
	src := attrVal(img, "src")
	alt := strings.Join(strings.Fields(attrVal(img, "alt")), " ")
	caption := ""
	if fc := findFirstElement(fig, "figcaption"); fc != nil {
		caption = nodeText(fc)
	}
	u := TrustedImageURL(src, articleURL, feedURL, trustedHosts)
	desc := caption
	if desc == "" {
		desc = alt
	}
	if src == "" || u == "" || decorationRE.MatchString(src+" "+alt) || len(strings.Fields(desc)) < 4 {
		return nil
	}
	w, errW := strconv.Atoi(attrVal(img, "width"))
	h, errH := strconv.Atoi(attrVal(img, "height"))
	if errW == nil && errH == nil && !usefulSize(w, h) {
		return nil
	}
	if alt == "" {
		alt = caption
	}
	return &model.ArticleImage{SourceURL: u, Alt: alt, Caption: caption}
}

func resizeIfNeeded(src image.Image, maxDim int) image.Image {
	b := src.Bounds()
	w, h := b.Dx(), b.Dy()
	if w <= maxDim && h <= maxDim {
		return src
	}
	var nw, nh int
	if w >= h {
		nw = maxDim
		nh = int(math.Max(1, math.Round(float64(h)*float64(maxDim)/float64(w))))
	} else {
		nh = maxDim
		nw = int(math.Max(1, math.Round(float64(w)*float64(maxDim)/float64(h))))
	}
	dst := image.NewRGBA(image.Rect(0, 0, nw, nh))
	draw.CatmullRom.Scale(dst, dst.Bounds(), src, b, draw.Over, nil)
	return dst
}

func hasTransparency(img image.Image) bool {
	switch img.(type) {
	case *image.YCbCr, *image.Gray, *image.Gray16, *image.CMYK:
		return false
	}
	b := img.Bounds()
	for y := b.Min.Y; y < b.Max.Y; y += 2 {
		for x := b.Min.X; x < b.Max.X; x += 2 {
			_, _, _, a := img.At(x, y).RGBA()
			if a < 0xffff {
				return true
			}
		}
	}
	return false
}

func flattenWhite(img image.Image) *image.RGBA {
	b := img.Bounds()
	dst := image.NewRGBA(image.Rect(0, 0, b.Dx(), b.Dy()))
	draw.Draw(dst, dst.Bounds(), &image.Uniform{color.White}, image.Point{}, draw.Src)
	draw.Draw(dst, dst.Bounds(), img, b.Min, draw.Over)
	return dst
}

func toGrayscale(img image.Image) *image.Gray {
	flat := flattenWhite(img)
	b := flat.Bounds()
	g := image.NewGray(b)
	draw.Draw(g, b, flat, b.Min, draw.Src)
	return g
}

func encodeJPEGBounded(img image.Image) []byte {
	var out bytes.Buffer
	for _, q := range []int{72, 60, 50} {
		out.Reset()
		_ = jpeg.Encode(&out, img, &jpeg.Options{Quality: q})
		if out.Len() <= MaxPackagedBytes {
			break
		}
	}
	return append([]byte(nil), out.Bytes()...)
}

func encodeWork(img image.Image, format string, grayscale bool) ([]byte, string) {
	alpha := hasTransparency(img)
	if grayscale {
		return encodeJPEGBounded(toGrayscale(img)), "image/jpeg"
	}
	if format == "png" || (format == "webp" && alpha) {
		var out bytes.Buffer
		enc := png.Encoder{CompressionLevel: png.BestCompression}
		_ = enc.Encode(&out, img)
		if out.Len() <= MaxPackagedBytes || (format == "png" && alpha) {
			return append([]byte(nil), out.Bytes()...), "image/png"
		}
		return encodeJPEGBounded(flattenWhite(img)), "image/jpeg"
	}
	return encodeJPEGBounded(flattenWhite(img)), "image/jpeg"
}

// PrepareImage decodes, validates, resizes, and compresses downloaded image bytes.
func PrepareImage(cand model.ArticleImage, raw []byte, contentType string, maxDim int, grayscale, allowDownscaleRetry bool) (*model.ArticleImage, error) {
	if maxDim <= 0 {
		maxDim = MaxDimension
	}
	if len(raw) == 0 || len(raw) > MaxDownloadBytes {
		return nil, errors.New("unsupported image download size")
	}
	mime := strings.ToLower(strings.TrimSpace(strings.Split(contentType, ";")[0]))
	expectedFmt := ""
	switch mime {
	case "image/jpeg", "image/jpg":
		expectedFmt = "jpeg"
	case "image/png":
		expectedFmt = "png"
	case "image/webp":
		expectedFmt = "webp"
	default:
		return nil, errors.New("unsupported image content type")
	}
	cfg, fmtName, err := image.DecodeConfig(bytes.NewReader(raw))
	if err != nil || fmtName != expectedFmt {
		return nil, errors.New("image format mismatch or decode error")
	}
	if cfg.Width*cfg.Height > MaxPixels || !usefulSize(cfg.Width, cfg.Height) {
		return nil, errors.New("image dimensions are unsuitable")
	}
	decoded, _, err := image.Decode(bytes.NewReader(raw))
	if err != nil {
		return nil, err
	}
	scales := []float64{1.0}
	if allowDownscaleRetry {
		scales = []float64{1.0, 0.85, 0.7, 0.6}
	}
	for _, scale := range scales {
		capDim := int(math.Max(240, math.Round(float64(maxDim)*scale)))
		work := resizeIfNeeded(decoded, capDim)
		data, mediaType := encodeWork(work, expectedFmt, grayscale)
		if len(data) <= MaxPackagedBytes {
			out := cand
			out.Data = data
			out.MediaType = mediaType
			out.Width = work.Bounds().Dx()
			out.Height = work.Bounds().Dy()
			return &out, nil
		}
	}
	return nil, errors.New("resized image exceeded package size cap")
}

// OptimizeEmbeddedImage re-encodes an already embedded image for e-ink grayscale/size.
func OptimizeEmbeddedImage(img *model.ArticleImage, grayscale bool, maxDim int) *model.ArticleImage {
	if img == nil || len(img.Data) == 0 {
		return img
	}
	if maxDim <= 0 {
		maxDim = EinkMaxDimension
	}
	decoded, _, err := image.Decode(bytes.NewReader(img.Data))
	if err != nil {
		return img
	}
	work := resizeIfNeeded(decoded, maxDim)
	if !grayscale && hasTransparency(work) {
		return img
	}
	data, mediaType := encodeWork(work, "jpeg", grayscale)
	if len(data) > MaxPackagedBytes || (!grayscale && len(data) >= len(img.Data)) {
		return img
	}
	out := *img
	out.Data = data
	out.MediaType = mediaType
	out.Width = work.Bounds().Dx()
	out.Height = work.Bounds().Dy()
	return &out
}

// FetchPreparedImage downloads and prepares one candidate image from a trusted publisher host.
func FetchPreparedImage(
	ctx context.Context,
	client *http.Client,
	cand model.ArticleImage,
	articleURL, feedURL string,
	trustedHosts []string,
	maxRespBytes int64,
	grayscale bool,
	seenAssets map[string]struct{},
) (*model.ArticleImage, error) {
	u := TrustedImageURL(cand.SourceURL, articleURL, feedURL, trustedHosts)
	if u == "" {
		return nil, errors.New("image URL is outside its publisher host")
	}
	limit := int64(MaxDownloadBytes)
	if maxRespBytes > 0 && maxRespBytes < limit {
		limit = maxRespBytes
	}
	body, hdr, _, err := netguard.FetchBytes(ctx, client, u, netguard.FetchOptions{
		MaxBytes:        limit,
		FollowRedirects: false,
		Headers: map[string]string{
			"User-Agent": "agu/0.1 (+local personal reader)",
			"Accept":     "image/jpeg, image/png, image/webp",
		},
	})
	if err != nil {
		return nil, err
	}
	dim := MaxDimension
	if grayscale {
		dim = EinkMaxDimension
	}
	img, err := PrepareImage(cand, body, hdr.Get("Content-Type"), dim, grayscale, false)
	if err != nil {
		return nil, err
	}
	href := img.Href()
	if _, dup := seenAssets[href]; dup {
		return nil, nil
	}
	seenAssets[href] = struct{}{}
	return img, nil
}

// EmbedArticleImages fetches and embeds candidate images on direct-feed items.
func EmbedArticleImages(ctx context.Context, client *http.Client, items []model.Item, feeds map[string]config.FeedConfig, ed config.EditionSettings) []model.Item {
	seenURLs := map[string]struct{}{}
	seenAssets := map[string]struct{}{}
	out := make([]model.Item, len(items))
	for i, it := range items {
		out[i] = it
		out[i].Image = nil
		if it.Image == nil {
			continue
		}
		if _, dup := seenURLs[it.Image.SourceURL]; dup {
			continue
		}
		seenURLs[it.Image.SourceURL] = struct{}{}
		feed, ok := feeds[it.SourceID]
		if !ok {
			continue
		}
		if img, err := FetchPreparedImage(ctx, client, *it.Image, it.CanonicalURL, feed.URL, feed.TrustedImageHosts, ed.MaxResponseBytes, ed.GrayscaleImages, seenAssets); err == nil && img != nil {
			out[i].Image = img
		}
	}
	return out
}

// EmbedSelectedFeedImages fetches og:image / lead photos only for selected feed items missing an image.
func EmbedSelectedFeedImages(
	ctx context.Context,
	client *http.Client,
	items []model.Item,
	feeds map[string]config.FeedConfig,
	ed config.EditionSettings,
	existingHrefs map[string]struct{},
) map[string]*model.ArticleImage {
	seenURLs := map[string]struct{}{}
	seenAssets := make(map[string]struct{}, len(existingHrefs))
	for h := range existingHrefs {
		seenAssets[h] = struct{}{}
	}
	embedded := map[string]*model.ArticleImage{}
	for _, it := range items {
		if (it.Image != nil && len(it.Image.Data) > 0) || it.CanonicalURL == "" {
			continue
		}
		feed, ok := feeds[it.SourceID]
		if !ok {
			continue
		}
		pageBytes, _, _, err := netguard.FetchBytes(ctx, client, it.CanonicalURL, netguard.FetchOptions{
			MaxBytes:        ed.MaxResponseBytes,
			FollowRedirects: true,
			UserAgent:       "agu/0.1 (+local personal reader)",
		})
		if err != nil {
			continue
		}
		cand := SelectImage(string(pageBytes), it.CanonicalURL, feed.URL, feed.TrustedImageHosts)
		if cand == nil {
			continue
		}
		if _, dup := seenURLs[cand.SourceURL]; dup {
			continue
		}
		seenURLs[cand.SourceURL] = struct{}{}
		if img, err := FetchPreparedImage(ctx, client, *cand, it.CanonicalURL, feed.URL, feed.TrustedImageHosts, ed.MaxResponseBytes, ed.GrayscaleImages, seenAssets); err == nil && img != nil {
			embedded[it.Key] = img
		}
	}
	return embedded
}
