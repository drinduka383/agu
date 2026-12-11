package epub

import (
	"archive/zip"
	"bytes"
	"image"
	"image/color"
	"image/jpeg"
	"image/png"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/drinduka383/agu/internal/config"
	"github.com/drinduka383/agu/internal/model"
)

func TestBuildEPUBCoverAndKePub(t *testing.T) {
	ed := config.EditionSettings{
		Title:        "agu",
		Timezone:     "Europe/Belgrade",
		Language:     "en",
		CoverStyle:   "aperture",
		FontScale:    1.0,
		OutputDir:    t.TempDir(),
	}
	pubTime := time.Date(2026, 12, 10, 6, 0, 0, 0, time.UTC)
	edition := model.Edition{
		ID:                   "urn:uuid:test-edition-1",
		GeneratedAt:          pubTime,
		PublicationDate:      "2026-12-10",
		TargetReadingMinutes: 15,
		ReadingTimeSeconds:   480,
		Items: []model.Item{
			{
				Key:                     "item-en-1",
				SourceID:                "feed-en",
				SourceName:              "IEEE Spectrum",
				CanonicalURL:            "https://spectrum.ieee.org/story-1",
				Title:                   "European Grid Storage Expands Ahead of Winter",
				PublishedAt:             &pubTime,
				FirstSeenAt:             pubTime,
				BodyXHTML:               "<p>Utility batteries doubled capacity across Europe. Grid stability improved sharply.</p>",
				EstimatedReadingMinutes: 4,
				Section:                 "Technology",
				Language:                "en",
			},
			{
				Key:                     "item-sq-1",
				SourceID:                "feed-sq",
				SourceName:              "Prishtina Insight",
				CanonicalURL:            "https://prishtinainsight.com/story-2",
				Title:                   "Prishtina hap qendrën e re të kërkimit",
				PublishedAt:             &pubTime,
				FirstSeenAt:             pubTime,
				BodyXHTML:               "<p>Universiteti i Prishtinës hapi sot laboratorin e ri të robotikës.</p>",
				EstimatedReadingMinutes: 4,
				Section:                 "Local",
				Language:                "sq",
			},
		},
	}

	outPath := filepath.Join(t.TempDir(), "agu-2026-12-10.epub")
	if _, err := BuildEPUB(edition, ed, outPath); err != nil {
		t.Fatalf("BuildEPUB failed: %v", err)
	}
	if err := ValidateEPUB(outPath); err != nil {
		t.Fatalf("ValidateEPUB failed: %v", err)
	}

	// Inspect extracted cover metadata
	info := ExtractCoverInfo(outPath, "2026-12-10", "agu", "en")
	if info.StoryCount != 2 || info.ReadingMinutes != 8 || len(info.Languages) != 2 {
		t.Fatalf("unexpected ExtractCoverInfo: %+v", info)
	}
	if desc := FormatDescription(info); !strings.Contains(desc, "10 December 2026") || !strings.Contains(desc, "EN / SQ") {
		t.Fatalf("unexpected description: %q", desc)
	}

	// Render both full PNG and thumbnail JPEG covers cleanly
	pngBytes := RenderCoverPNG(info, 600, 810, "aperture")
	if _, err := png.Decode(bytes.NewReader(pngBytes)); err != nil {
		t.Fatalf("RenderCoverPNG produced invalid PNG: %v", err)
	}
	jpgBytes := RenderCoverJPEG(info, 355, 530, "aperture")
	if _, err := jpeg.Decode(bytes.NewReader(jpgBytes)); err != nil {
		t.Fatalf("RenderCoverJPEG produced invalid JPEG: %v", err)
	}

	// Convert to KePub and verify structural markers + XML validity
	rawEPUB, err := os.ReadFile(outPath)
	if err != nil {
		t.Fatal(err)
	}
	kepubBytes, err := EPUBToKePubBytes(rawEPUB)
	if err != nil {
		t.Fatalf("EPUBToKePubBytes failed: %v", err)
	}
	zr, err := zip.NewReader(bytes.NewReader(kepubBytes), int64(len(kepubBytes)))
	if err != nil {
		t.Fatal(err)
	}
	foundKoboSpan := false
	foundStoryTop := false
	for _, f := range zr.File {
		if strings.HasPrefix(f.Name, "EPUB/section-") {
			rc, _ := f.Open()
			var buf bytes.Buffer
			_, _ = buf.ReadFrom(rc)
			rc.Close()
			s := buf.String()
			if strings.Contains(s, `id="book-columns"`) && strings.Contains(s, `class="koboSpan"`) {
				foundKoboSpan = true
			}
			if strings.Contains(s, `id="story-top"`) {
				foundStoryTop = true
			}
		}
	}
	if !foundKoboSpan || !foundStoryTop {
		t.Fatalf("expected KePub wrappers and #story-top anchor, got span=%v top=%v", foundKoboSpan, foundStoryTop)
	}
}

func TestEPUBCheck(t *testing.T) {
	// Always build a comprehensive multilingual + image + aperture cover EPUB
	// and validate structurally; also run external W3C EPUBCheck when EPUBCHECK_JAR is set.
	img := image.NewRGBA(image.Rect(0, 0, 400, 300))
	for y := 0; y < 300; y++ {
		for x := 0; x < 400; x++ {
			img.Set(x, y, color.RGBA{R: 40, G: 80, B: 120, A: 255})
		}
	}
	var imgBuf bytes.Buffer
	_ = png.Encode(&imgBuf, img)

	now := time.Date(2026, 12, 10, 6, 30, 0, 0, time.UTC)
	ed := config.EditionSettings{
		Title:           "agu",
		Timezone:        "Europe/Belgrade",
		Language:        "en",
		CoverStyle:      "aperture",
		GrayscaleImages: true,
		FontScale:       1.0,
	}
	edition := model.Edition{
		ID:                 "urn:uuid:11111111-2222-4333-8444-555555555555",
		GeneratedAt:        now,
		PublicationDate:    "2026-12-10",
		ReadingTimeSeconds: 540,
		Items: []model.Item{
			{
				Key:                     "k-en",
				SourceID:                "s-en",
				SourceName:              "IEEE Spectrum",
				CanonicalURL:            "https://spectrum.ieee.org/grid",
				Title:                   "European Grid Batteries Scale Up",
				PublishedAt:             &now,
				FirstSeenAt:             now,
				BodyXHTML:               `<p class="summary">Storage doubled in 2026.</p><section><h3 class="editorial-label">Technical details</h3><ul><li><strong>Efficiency:</strong> η<sub>1</sub> ≥ 92%</li></ul></section>`,
				EstimatedReadingMinutes: 3,
				Section:                 "Technology",
				Language:                "en",
				Image: &model.ArticleImage{
					SourceURL: "https://spectrum.ieee.org/grid.png",
					Alt:       "Battery yard",
					Caption:   "Grid-scale lithium storage.",
					Credit:    "IEEE",
					Data:      imgBuf.Bytes(),
					MediaType: "image/png",
					Width:     400,
					Height:    300,
				},
			},
			{
				Key:                     "k-sq",
				SourceID:                "s-sq",
				SourceName:              "Prishtina Insight",
				CanonicalURL:            "https://prishtinainsight.com/lab",
				Title:                   "Prishtina hap laboratorin e ri të robotikës",
				PublishedAt:             &now,
				FirstSeenAt:             now,
				BodyXHTML:               `<p>Universiteti i Prishtinës hapi sot laboratorin e ri për inxhinieri biomjekësore.</p>`,
				EstimatedReadingMinutes: 3,
				Section:                 "Local",
				Language:                "sq",
			},
			{
				Key:                     "k-zh",
				SourceID:                "s-zh",
				SourceName:              "Science News",
				CanonicalURL:            "https://example.org/zh-story",
				Title:                   "新型柔性机械手实现高精度抓取",
				PublishedAt:             &now,
				FirstSeenAt:             now,
				BodyXHTML:               `<p>研究团队发布了基于肌腱驱动的柔性机械手测试结果，在日常物品抓取中表现稳定。</p>`,
				EstimatedReadingMinutes: 3,
				Section:                 "Science",
				Language:                "zh-Hans",
			},
		},
	}

	outPath := filepath.Join(t.TempDir(), "epubcheck-multilingual.epub")
	if _, err := BuildEPUB(edition, ed, outPath); err != nil {
		t.Fatalf("BuildEPUB failed: %v", err)
	}
	if err := ValidateEPUB(outPath); err != nil {
		t.Fatalf("ValidateEPUB failed: %v", err)
	}

	jar := os.Getenv("EPUBCHECK_JAR")
	if jar == "" {
		return
	}
	cmd := exec.Command("java", "-jar", jar, outPath)
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("EPUBCheck failed: %v\n%s", err, string(out))
	}
}
