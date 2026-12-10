// Package model defines the canonical source-neutral domain structs shared across
// feeds, Kagi, research discovery, rendering, EPUB packaging, and persistence.
package model

import (
	"crypto/sha256"
	"encoding/hex"
	"time"
)

type ArticleImage struct {
	SourceURL     string
	Alt           string
	Caption       string
	Data          []byte
	MediaType     string // "image/jpeg" or "image/png"
	Width         int
	Height        int
	Credit         string
	SourcePageURL  string
	ProvenanceType string
}

// Href returns the deterministic EPUB asset path for an embedded image.
func (img *ArticleImage) Href() string {
	if img == nil || len(img.Data) == 0 {
		return ""
	}
	ext := "jpg"
	if img.MediaType == "image/png" {
		ext = "png"
	}
	sum := sha256.Sum256(img.Data)
	return "images/img-" + hex.EncodeToString(sum[:8]) + "." + ext
}

type Item struct {
	Key                     string
	SourceID                string
	SourceName              string
	SourcePriority          int
	SourceItemID            string
	CanonicalURL            string
	Title                   string
	Author                  string
	PublishedAt             *time.Time
	FirstSeenAt             time.Time
	BodyXHTML               string
	HasFullFeedContent      bool
	EstimatedReadingMinutes int
	Image                   *ArticleImage
	Section                 string
	NavigationTitle         string
	PublicationDateDisplay  string
	Language                string
}

type Edition struct {
	ID                   string
	ProfileName          string
	GeneratedAt          time.Time
	PublicationDate      string // YYYY-MM-DD
	TargetReadingMinutes int
	Items                []Item
	ReadingTimeSeconds   int
}

func (e Edition) EstimatedReadingMinutes() int {
	if e.ReadingTimeSeconds > 0 {
		m := (e.ReadingTimeSeconds + 30) / 60
		if m < 1 {
			return 1
		}
		return m
	}
	total := 0
	for _, it := range e.Items {
		if it.EstimatedReadingMinutes > 0 {
			total += it.EstimatedReadingMinutes
		} else {
			total++
		}
	}
	if total < 1 {
		return 1
	}
	return total
}

type StoryCitation struct {
	SourceItemKey string
	CharOffset    int
	AnchorText    string
}

type StoryContentBlock struct {
	Kind        string // summary, talking_point, technical_detail, scientific_detail, quote, timeline, perspective, background, context, sources
	Text        string
	Heading     string
	Citations   []StoryCitation
	DisplayDate string
	ISODate     string
}

type StoryProvenance struct {
	SourceSystem   string
	RecordID       string
	GroupID        string
	GroupLabel     string
	ProviderURL    string
	ProviderRank   int // 0 if unset
	CapturedAt     *time.Time
	RecordType     string
	RecordMetadata map[string]string
}

type Story struct {
	ID               string
	Title            string
	SourceItems      []Item
	Topics           []string
	Locations        []string
	Scope            string // "global", "local", etc.
	PublicImportance int
	Confidence       int
	ContentBlocks    []StoryContentBlock
	Provenance       []StoryProvenance
	ImageCandidates  []ArticleImage
	Language         string
}

func (s Story) PublishedAt() *time.Time {
	var latest *time.Time
	for _, it := range s.SourceItems {
		if it.PublishedAt != nil {
			if latest == nil || it.PublishedAt.After(*latest) {
				t := *it.PublishedAt
				latest = &t
			}
		}
	}
	return latest
}
