package render

import (
	"encoding/xml"
	"strings"
	"testing"
	"time"

	"github.com/drinduka383/agu/internal/config"
	"github.com/drinduka383/agu/internal/model"
)

func TestLatexAndStoryRendering(t *testing.T) {
	got := LatexInlineXHTML(`Efficiency reaches $\alpha_1 + 2^n \leq 95\%$ for $5-$10 devices.`)
	if !strings.Contains(got, "α<sub>1</sub> + 2<sup>n</sup> ≤ 95%") {
		t.Fatalf("expected LaTeX math converted, got %q", got)
	}
	if !strings.Contains(got, "$5-$10") {
		t.Fatalf("expected currency span preserved, got %q", got)
	}

	story := model.Story{
		ID:    "s1",
		Title: "Soft Robotics Tendon Hand Achieves 94% Grasp Reliability",
		SourceItems: []model.Item{
			{Key: "k1", SourceName: "Reuters", CanonicalURL: "https://reuters.com/robotics/hand"},
			{Key: "k2", SourceName: "IEEE", CanonicalURL: "https://spectrum.ieee.org/hand"},
		},
		ContentBlocks: []model.StoryContentBlock{
			{Kind: "summary", Text: "Researchers demonstrated a 94% grasp success rate [reuters.com#1]."},
			{Kind: "technical_detail", Text: "Actuation: Tendon-driven cable pull at $\\tau \\leq 12$ ms."},
			{Kind: "talking_point", Text: "Lightweight compliant fingers reduce peak force by 40%."},
		},
		Provenance: []model.StoryProvenance{{SourceSystem: "kagi-news"}},
	}
	secs, body, err := RenderedStoryCost(story, "Kagi brief · Reuters (+1)")
	if err != nil {
		t.Fatalf("RenderedStoryCost failed: %v", err)
	}
	if secs <= 0 {
		t.Fatalf("expected positive reading seconds, got %d", secs)
	}
	if strings.Contains(body, "[reuters.com#1]") {
		t.Fatalf("expected dangling citation stripped: %s", body)
	}
	if !strings.Contains(body, "<strong>Actuation:</strong>") || !strings.Contains(body, "τ ≤ 12") {
		t.Fatalf("expected structured point + math rendering: %s", body)
	}
	if err := xml.Unmarshal([]byte("<div>"+body+"</div>"), new(any)); err != nil {
		t.Fatalf("rendered XHTML is not valid XML: %v\n%s", err, body)
	}

	profile := config.ReaderProfile{
		City:              "Prishtina",
		SpecificInterests: map[string]int{"biorobotics": 5},
	}
	rel := ProfileRelevance(story, profile)
	if !rel.Passed || rel.Score <= 0 {
		t.Fatalf("expected story to match biorobotics profile, got %+v", rel)
	}
}

func TestMorningItemAndNavigationTitle(t *testing.T) {
	nav := NavigationTitle("A Very Long Morning Newspaper Headline About European Energy Grids and Winter Storage Capacity")
	if len([]rune(nav)) > 58 || !strings.HasSuffix(nav, "…") {
		t.Fatalf("unexpected NavigationTitle: %q", nav)
	}

	it := model.Item{
		Title:     "Clean Reading",
		BodyXHTML: `<h3>Clean Reading</h3><p>Here is a code example:</p><pre><code>fmt.Println("hi")</code></pre><p>Click <a href="https://example.org">here</a> for details.</p>`,
		FirstSeenAt: time.Now().UTC(),
	}
	cleaned := MorningItem(it)
	if strings.Contains(cleaned.BodyXHTML, "<pre>") || strings.Contains(cleaned.BodyXHTML, "<h3>Clean Reading</h3>") {
		t.Fatalf("expected code block and duplicate heading stripped, got %s", cleaned.BodyXHTML)
	}
	if !strings.Contains(cleaned.BodyXHTML, codeNoteText) || !strings.Contains(cleaned.BodyXHTML, "in the original source") {
		t.Fatalf("expected calm morning substitutions, got %s", cleaned.BodyXHTML)
	}
}
