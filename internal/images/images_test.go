package images

import (
	"bytes"
	"image"
	"image/color"
	"image/png"
	"testing"

	"github.com/drinduka383/agu/internal/model"
)

func TestTrustedImageURL(t *testing.T) {
	if got := TrustedImageURL("https://cdn.example.org/pic.jpg#top", "https://www.example.org/story", "https://example.org/feed", nil); got != "https://cdn.example.org/pic.jpg" {
		t.Fatalf("expected subdomain trusted, got %q", got)
	}
	if got := TrustedImageURL("http://example.org/pic.jpg", "https://example.org/story", "", nil); got != "" {
		t.Fatalf("expected http rejected, got %q", got)
	}
	if got := TrustedImageURL("https://evil.org/pic.jpg", "https://example.org/story", "", nil); got != "" {
		t.Fatalf("expected untrusted host rejected, got %q", got)
	}
	if got := TrustedImageURL("https://img.cdn.net/a.png", "https://example.org/story", "", []string{"cdn.net"}); got != "https://img.cdn.net/a.png" {
		t.Fatalf("expected explicit trusted host accepted, got %q", got)
	}
}

func TestSelectAndPrepareImage(t *testing.T) {
	htmlDoc := `<html><head><meta property="og:image" content="https://example.org/lead.png"><meta property="og:image:alt" content="Observatory dome at dawn in Prishtina"></head><body><p>Story</p></body></html>`
	cand := SelectImage(htmlDoc, "https://example.org/article", "", nil)
	if cand == nil || cand.SourceURL != "https://example.org/lead.png" {
		t.Fatalf("expected og:image selected, got %+v", cand)
	}

	// Build a valid 600x400 PNG and prepare it both color and grayscale.
	src := image.NewRGBA(image.Rect(0, 0, 600, 400))
	for y := 0; y < 400; y++ {
		for x := 0; x < 600; x++ {
			src.Set(x, y, color.RGBA{R: uint8(x % 255), G: uint8(y % 255), B: 120, A: 255})
		}
	}
	var buf bytes.Buffer
	if err := png.Encode(&buf, src); err != nil {
		t.Fatal(err)
	}
	prepared, err := PrepareImage(*cand, buf.Bytes(), "image/png", 400, true, false)
	if err != nil {
		t.Fatalf("PrepareImage failed: %v", err)
	}
	if prepared.MediaType != "image/jpeg" || prepared.Width != 400 || len(prepared.Data) == 0 || len(prepared.Data) > MaxPackagedBytes {
		t.Fatalf("unexpected prepared image: type=%s %dx%d bytes=%d", prepared.MediaType, prepared.Width, prepared.Height, len(prepared.Data))
	}
	if prepared.Href() == "" {
		t.Fatal("expected non-empty Href")
	}

	// Reject tiny icon images
	tiny := image.NewRGBA(image.Rect(0, 0, 32, 32))
	buf.Reset()
	_ = png.Encode(&buf, tiny)
	if _, err := PrepareImage(model.ArticleImage{SourceURL: "https://example.org/i.png"}, buf.Bytes(), "image/png", 400, false, false); err == nil {
		t.Fatal("expected tiny 32x32 image to be rejected")
	}
}
