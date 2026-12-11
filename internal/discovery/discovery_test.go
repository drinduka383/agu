package discovery

import (
	"testing"
	"time"

	"github.com/drinduka383/agu/internal/config"
)

func TestProfileTopicDisambiguation(t *testing.T) {
	if !ProfileTopicMatches("Soft robotics hand with tendon actuator for rehabilitation robotics", "biorobotics", "Bio-inspired soft robotics hand", nil, nil) {
		t.Fatal("expected biorobotics story to match")
	}
	if ProfileTopicMatches("Total knee arthroplasty prosthetic joint replacement orthopedic reconstruction", "prosthetics", "Prosthetic joint implant study", nil, nil) {
		t.Fatal("expected orthopedic joint implant lure to be rejected for prosthetics")
	}
	if ProfileTopicMatches("NVIDIA launches GeForce Now cloud gaming update for gamers", "nvidia", "NVIDIA GeForce Now gaming update", nil, nil) {
		t.Fatal("expected consumer gaming lure to be rejected for nvidia")
	}
	if !ProfileTopicMatches("NVIDIA NVLink rack-scale CUDA inference accelerator details", "nvidia", "NVIDIA NVLink accelerator architecture", nil, nil) {
		t.Fatal("expected specialist hardware story to match nvidia")
	}
}

func TestCompilePlanAndBackends(t *testing.T) {
	profile := config.ReaderProfile{
		Location:          "Prishtina, Kosovo",
		City:              "Prishtina",
		CountryRegion:     "Kosovo",
		SpecificInterests: map[string]int{"biorobotics": 5, "education": 4},
		BroadInterests:    map[string]int{"science": 3},
		EnabledProviders:  []string{"arxiv", "openalex", "pubmed", "eric", "plos", "github"},
	}
	plan, err := CompilePlan(profile, time.Date(2026, 12, 10, 6, 0, 0, 0, time.UTC), 168, DefaultBudgets())
	if err != nil {
		t.Fatalf("CompilePlan failed: %v", err)
	}
	if len(plan.Requests) == 0 {
		t.Fatal("expected non-empty discovery plan")
	}
	seenBackends := map[string]bool{}
	for _, r := range plan.Requests {
		seenBackends[r.Backend] = true
	}
	for _, want := range []string{"arxiv", "openalex", "pubmed", "eric", "plos", "github"} {
		if !seenBackends[want] {
			t.Fatalf("expected backend %s in plan, got %v", want, seenBackends)
		}
	}

	// Verify OpenAlex inverted abstract reconstruction
	oaJSON := []byte(`{"results":[{"id":"https://openalex.org/W1","doi":"https://doi.org/10.1000/test","title":"Soft Hand","publication_date":"2026-12-09","abstract_inverted_index":{"Tendon":[0],"control":[1],"works.":[2]}}]}`)
	sigs, err := NormalizeBackend(oaJSON, Request{Backend: "openalex", Source: "OpenAlex", Topic: "biorobotics", Kind: "research result", Language: "en"}, 5)
	if err != nil || len(sigs) != 1 || sigs[0].Text != "Tendon control works." {
		t.Fatalf("unexpected OpenAlex normalization: %+v err=%v", sigs, err)
	}

	// Verify PubMed XML parsing
	pmXML := []byte(`<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>12345</PMID><Article><Journal><Title>BioMed Eng</Title><JournalIssue><PubDate><Year>2026</Year></PubDate></JournalIssue></Journal><ArticleTitle>Myoelectric Socket</ArticleTitle><Abstract><AbstractText>Clinical trial details.</AbstractText></Abstract></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>`)
	pmSigs, err := NormalizeBackend(pmXML, Request{Backend: "pubmed", Source: "PubMed", Topic: "prosthetics", Kind: "research result", Language: "en"}, 5)
	if err != nil || len(pmSigs) != 1 || pmSigs[0].Identity != "pmid:12345" {
		t.Fatalf("unexpected PubMed normalization: %+v err=%v", pmSigs, err)
	}
}
