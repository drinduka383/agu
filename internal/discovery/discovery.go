package discovery

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"encoding/xml"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/mmcdole/gofeed"
	"golang.org/x/net/html"

	"github.com/drinduka383/agu/internal/config"
	"github.com/drinduka383/agu/internal/netguard"
)

type Budgets struct {
	Queries          int `json:"queries"`
	PerQuery         int `json:"per_query"`
	Candidates       int `json:"candidates"`
	ResponseBytes    int `json:"response_bytes"`
	RequestSeconds   int `json:"request_seconds"`
	TotalSeconds     int `json:"total_seconds"`
	Concurrency      int `json:"concurrency"`
	PerTopicProvider int `json:"per_topic_provider"`
	PerTopic         int `json:"per_topic"`
}

func DefaultBudgets() Budgets {
	return Budgets{
		Queries:          24,
		PerQuery:         20,
		Candidates:       240,
		ResponseBytes:    2_000_000,
		RequestSeconds:   15,
		TotalSeconds:     180,
		Concurrency:      3,
		PerTopicProvider: 8,
		PerTopic:         24,
	}
}

type Request struct {
	Backend  string `json:"backend"`
	Source   string `json:"source"`
	URL      string `json:"url"`
	Topic    string `json:"topic"`
	Kind     string `json:"kind"`
	Local    bool   `json:"local"`
	Language string `json:"language"`
}

type DiscoveryPlan struct {
	Version  int               `json:"version"`
	End      string            `json:"end"`
	Start    string            `json:"start"`
	Profile  map[string]any    `json:"profile"`
	Budgets  Budgets           `json:"budgets"`
	Requests []Request         `json:"requests"`
}

type Signal struct {
	Identity      string `json:"identity"`
	Title         string `json:"title"`
	URL           string `json:"url"`
	Source        string `json:"source"`
	Published     string `json:"published,omitempty"`
	Text          string `json:"text"`
	Kind          string `json:"kind"`
	Topic         string `json:"topic"`
	Language      string `json:"language"`
	Local         bool   `json:"local"`
	ImageURL      string `json:"image_url,omitempty"`
	DatePrecision string `json:"date_precision"`
	EventDate     string `json:"event_date,omitempty"`
	Enriched      bool   `json:"enriched"`
	PublisherName string `json:"publisher_name,omitempty"`
	PublisherURL  string `json:"publisher_url,omitempty"`
	Author        string `json:"author,omitempty"`
}

type Enrichment struct {
	Identity string `json:"identity"`
	Text     string `json:"text"`
}

type Observation struct {
	Request         Request      `json:"request"`
	Status          int          `json:"status,omitempty"`
	ContentType     string       `json:"content_type,omitempty"`
	SHA256          string       `json:"sha256,omitempty"`
	Body            string       `json:"body,omitempty"`
	NormalizedCount int          `json:"normalized_count,omitempty"`
	Enrichments     []Enrichment `json:"enrichments,omitempty"`
	Error           string       `json:"error,omitempty"`
}

type Snapshot struct {
	Schema         int           `json:"schema"`
	Plan           DiscoveryPlan `json:"plan"`
	CapturedAt     string        `json:"captured_at"`
	ElapsedSeconds float64       `json:"elapsed_seconds"`
	Observations   []Observation `json:"observations"`
}

var (
	arxivVersionRE = regexp.MustCompile(`v\d+$`)
	year4RE        = regexp.MustCompile(`^\d{4}$`)
	yearMonthRE    = regexp.MustCompile(`^\d{4}-\d{2}$`)
	yearMonthDayRE = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}$`)
	isoDateTimeRE  = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}T.*`)
	anyYearRE      = regexp.MustCompile(`\b(?:19|20)\d{2}\b`)
	prefixYearRE   = regexp.MustCompile(`^(?:19|20)\d{2}`)
	eventDateRE1   = regexp.MustCompile(`\b(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\b`)
	eventDateRE2   = regexp.MustCompile(`\b(\d{1,2})[./-](\d{1,2})[./-](20\d{2})\b`)
)

var academicQueries = map[string]string{
	"biorobotics":           `all:"soft robotics" OR all:biorobotics OR all:"bio-inspired robot" OR all:"robot-assisted rehabilitation"`,
	"prosthetics":           `all:"prosthetic hand" OR all:"prosthetic limb" OR all:neuroprosthetic OR all:"bionic limb" OR all:myoelectric`,
	"biomechanics":          `all:biomechanics OR all:exoskeleton OR all:locomotion OR all:"motion capture" OR all:neuromechanics`,
	"engineering":           `cat:cs.RO`,
	"design":                `all:"bio-inspired" OR all:robotics OR all:design`,
	"education":             `all:education OR all:pedagogy OR all:learning`,
	"biomedical":            `all:biomedical OR all:"medical device" OR all:"health technology" OR all:"rehabilitation engineering" OR all:"medical robotics"`,
	"bioinformatics":        `all:bioinformatics OR all:"computational biology" OR all:genomics`,
	"open_source":           `all:"open source" OR all:opensource OR all:linux`,
	"artificial_intelligence": `all:"artificial intelligence" OR all:"machine learning" OR all:"neural network"`,
	"computer_architecture": `cat:cs.AR`,
	"risc_v":                `all:"RISC-V"`,
	"fpga":                  `all:FPGA`,
	"memory_systems":        `all:"memory architecture" OR all:"processing in memory"`,
	"semiconductors":        `all:semiconductor OR all:chip`,
	"computer_engineering":  `cat:cs.AR`,
	"philosophy":            `all:philosophy OR all:ontology OR all:epistemology OR all:metaphysics`,
	"psychology":            `all:psychology OR all:cognitive OR cat:q-bio.NC`,
	"mysticism":             `all:mysticism OR all:spirituality OR all:contemplative OR all:meditation`,
	"mindfulness":           `all:mindfulness OR all:meditation`,
}

var breadthQueries = map[string]string{
	"science":      "science OR research OR discovery OR experiment",
	"technology":   "technology OR engineering OR computing OR software OR hardware",
	"culture_arts": "culture OR arts OR design OR literature OR books OR poetry OR music OR exhibition",
	"education":    "education OR university OR school OR teaching OR curriculum",
}

var focusedQueries = map[string]string{
	"biorobotics":    `"biorobotics" OR "bio-inspired robotics" OR "soft robotics" OR "robot-assisted rehabilitation" OR "rehabilitation robotics" OR "wearable robot"`,
	"prosthetics":    `"prosthetic limb" OR neuroprosthetic OR bionic OR myoelectric OR "prosthetic socket" OR "sensory feedback"`,
	"biomechanics":   `"gait analysis" OR biomechanics OR locomotion OR "motion capture" OR neuromechanics OR "force plate"`,
	"biomedical":     `"biomedical engineering" OR "medical device" OR "clinical engineering" OR "rehabilitation engineering" OR "medical robotics"`,
	"bioinformatics": `bioinformatics OR genomics OR "computational biology"`,
	"engineering":    `"engineering education" OR "robotics education" OR "computer engineering" OR "rehabilitation engineering"`,
	"design":         `"bio-inspired design" OR "assistive design" OR "human-centered design" OR robotics OR fabrication`,
	"philosophy":     `philosophy OR metaphysics OR epistemology OR ethics OR argument`,
	"mysticism":      `mysticism OR spirituality OR contemplative OR meditation`,
	"mindfulness":    `"mindfulness practice" OR "meditation practice" OR contemplative`,
	"culture_arts":   `books OR literature OR poetry OR exhibition OR museum OR culture`,
}

var repoCatalog = map[string][]string{
	"computer_architecture":   {"llvm/llvm-project", "torvalds/linux"},
	"risc_v":                  {"riscv-software-src/riscv-isa-sim"},
	"fpga":                    {"YosysHQ/yosys", "verilator/verilator"},
	"memory_systems":          {"gem5/gem5"},
	"engineering":             {"ros2/ros2", "google-deepmind/mujoco"},
	"biorobotics":             {"ros2/ros2", "google-deepmind/mujoco"},
	"prosthetics":             {"OpenBionics/oblib"},
	"open_source":             {"python/cpython", "rust-lang/rust", "torvalds/linux"},
	"artificial_intelligence": {"pytorch/pytorch", "huggingface/transformers"},
	"bioinformatics":          {"biopython/biopython", "scverse/scanpy"},
}

type rssEntry struct{ name, url, topic, kind string }

var rssCatalog = map[string]rssEntry{
	"science":               {"ScienceDaily science", "https://www.sciencedaily.com/rss/top/science.xml", "science", "research news"},
	"biorobotics":           {"ScienceDaily robotics", "https://www.sciencedaily.com/rss/computers_math/robotics.xml", "biorobotics", "research news"},
	"prosthetics":           {"ScienceDaily health", "https://www.sciencedaily.com/rss/health_medicine/medical_devices.xml", "prosthetics", "research news"},
	"biomechanics":          {"ScienceDaily biomechanics", "https://www.sciencedaily.com/rss/health_medicine/medical_devices.xml", "biomechanics", "research news"},
	"biomedical":            {"ScienceDaily biomedical", "https://www.sciencedaily.com/rss/health_medicine/medical_devices.xml", "biomedical", "research news"},
	"bioinformatics":        {"ScienceDaily bioinformatics", "https://www.sciencedaily.com/rss/computers_math/bioinformatics.xml", "bioinformatics", "research news"},
	"education":             {"ScienceDaily education", "https://www.sciencedaily.com/rss/education_learning.xml", "education", "research news"},
	"culture_arts":          {"Literary Hub", "https://lithub.com/feed/", "culture_arts", "journalism"},
	"psychology":            {"ScienceDaily psychology", "https://www.sciencedaily.com/rss/mind_brain/psychology.xml", "psychology", "research news"},
	"philosophy":            {"Daily Nous", "https://dailynous.com/feed/", "philosophy", "analysis"},
	"mindfulness":           {"Aeon", "https://aeon.co/feed.rss", "mindfulness", "essay"},
	"mysticism":             {"Aeon", "https://aeon.co/feed.rss", "mysticism", "essay"},
	"computer_architecture": {"IEEE Spectrum", "https://spectrum.ieee.org/feeds/feed.rss", "computer_architecture", "journalism"},
	"fpga":                  {"EE Times", "https://www.eetimes.com/feed/", "fpga", "journalism"},
	"nvidia":                {"NVIDIA Blog", "https://blogs.nvidia.com/feed/", "nvidia", "official statement"},
	"semiconductors":        {"NVIDIA Blog", "https://blogs.nvidia.com/feed/", "semiconductors", "official statement"},
	"engineering":           {"LWN", "https://lwn.net/headlines/newrss", "engineering", "journalism"},
}

var domainRSSCatalog = map[string]rssEntry{
	"biorobotics": {"MIT News Robotics", "https://news.mit.edu/topic/mitrobotics-rss.xml", "biorobotics", "research news"},
	"engineering": {"The Robot Report", "https://www.therobotreport.com/feed/", "engineering", "journalism"},
	"biomedical":  {"eLife", "https://elifesciences.org/rss/recent.xml", "biomedical", "research result"},
}

var eventMarkers = []string{"event", "festival", "concert", "workshop", "exhibition", "lecture", "conference", "opening", "poetry", "book fair"}

// Plain converts an HTML fragment into clean newline-separated plain text.
func Plain(raw string) string {
	if strings.TrimSpace(raw) == "" {
		return ""
	}
	doc, err := html.Parse(strings.NewReader("<div>" + raw + "</div>"))
	if err != nil {
		return strings.Join(strings.Fields(raw), " ")
	}
	var b strings.Builder
	var walk func(*html.Node)
	walk = func(n *html.Node) {
		if n.Type == html.ElementNode && (n.Data == "script" || n.Data == "style") {
			return
		}
		if n.Type == html.TextNode {
			b.WriteString(n.Data)
		}
		for c := n.FirstChild; c != nil; c = c.NextSibling {
			walk(c)
		}
		if n.Type == html.ElementNode {
			switch n.Data {
			case "p", "div", "br", "li", "h2", "h3":
				b.WriteByte('\n')
			}
		}
	}
	walk(doc)
	lines := strings.Split(b.String(), "\n")
	var out []string
	for _, line := range lines {
		clean := strings.Join(strings.Fields(line), " ")
		if clean != "" {
			out = append(out, clean)
		}
	}
	return strings.Join(out, "\n")
}

func datePrecision(val string) string {
	switch {
	case year4RE.MatchString(val):
		return "year"
	case yearMonthRE.MatchString(val):
		return "month"
	case yearMonthDayRE.MatchString(val):
		return "day"
	case isoDateTimeRE.MatchString(val):
		return "second"
	default:
		return "unknown"
	}
}

func parseEventDate(s string) string {
	low := strings.ToLower(s)
	if m := eventDateRE1.FindStringSubmatch(low); len(m) == 4 {
		y, _ := strconv.Atoi(m[1])
		mo, _ := strconv.Atoi(m[2])
		d, _ := strconv.Atoi(m[3])
		if t := time.Date(y, time.Month(mo), d, 0, 0, 0, 0, time.UTC); t.Year() == y && int(t.Month()) == mo && t.Day() == d {
			return t.Format("2006-01-02")
		}
	}
	if m := eventDateRE2.FindStringSubmatch(low); len(m) == 4 {
		d, _ := strconv.Atoi(m[1])
		mo, _ := strconv.Atoi(m[2])
		y, _ := strconv.Atoi(m[3])
		if t := time.Date(y, time.Month(mo), d, 0, 0, 0, 0, time.UTC); t.Year() == y && int(t.Month()) == mo && t.Day() == d {
			return t.Format("2006-01-02")
		}
	}
	return ""
}

// CompilePlan compiles a bounded, profile-shaped discovery plan across independent providers.
func CompilePlan(profile config.ReaderProfile, end time.Time, hours int, budgets Budgets) (DiscoveryPlan, error) {
	if hours < 1 || hours > 720 {
		return DiscoveryPlan{}, errors.New("window of 1-720 hours required")
	}
	if budgets.Queries <= 0 || budgets.PerQuery <= 0 || budgets.Candidates <= 0 || budgets.ResponseBytes <= 0 ||
		budgets.RequestSeconds <= 0 || budgets.TotalSeconds <= 0 || budgets.Concurrency <= 0 ||
		budgets.PerTopicProvider <= 0 || budgets.PerTopic <= 0 {
		return DiscoveryPlan{}, errors.New("budgets must be positive")
	}
	endUTC := end.UTC()
	startUTC := endUTC.Add(-time.Duration(hours) * time.Hour)

	interests := map[string]int{}
	for k, v := range profile.BroadInterests {
		interests[k] = v
	}
	for k, v := range profile.SpecificInterests {
		if v > interests[k] {
			interests[k] = v
		}
	}

	var specificTopics []string
	for k, v := range profile.SpecificInterests {
		if v > 0 {
			specificTopics = append(specificTopics, k)
		}
	}
	sort.Slice(specificTopics, func(i, j int) bool {
		if profile.SpecificInterests[specificTopics[i]] != profile.SpecificInterests[specificTopics[j]] {
			return profile.SpecificInterests[specificTopics[i]] > profile.SpecificInterests[specificTopics[j]]
		}
		return specificTopics[i] < specificTopics[j]
	})

	var broadTopics []string
	for k, v := range profile.BroadInterests {
		if v > 0 {
			broadTopics = append(broadTopics, k)
		}
	}
	sort.Slice(broadTopics, func(i, j int) bool {
		if profile.BroadInterests[broadTopics[i]] != profile.BroadInterests[broadTopics[j]] {
			return profile.BroadInterests[broadTopics[i]] > profile.BroadInterests[broadTopics[j]]
		}
		return broadTopics[i] < broadTopics[j]
	})

	var topics []string
	seenTop := map[string]bool{}
	for _, t := range specificTopics {
		topics = append(topics, t)
		seenTop[t] = true
	}
	for _, t := range broadTopics {
		if !seenTop[t] {
			topics = append(topics, t)
			seenTop[t] = true
		}
	}
	var focusedTopics []string
	for _, t := range specificTopics {
		if !GenericTopics[t] {
			focusedTopics = append(focusedTopics, t)
		}
	}

	var requests []Request
	var academicTopics []string
	for _, t := range focusedTopics {
		if _, ok := academicQueries[t]; ok {
			academicTopics = append(academicTopics, t)
		}
	}
	sort.SliceStable(academicTopics, func(i, j int) bool {
		return (academicTopics[i] == "psychology") != (academicTopics[j] == "psychology") && academicTopics[j] == "psychology"
	})

	for _, topic := range academicTopics {
		qTerms := dedupeSlice(append(firstN(Terms(topic), 4), profile.ContextualInterests[topic]...))
		q := url.Values{
			"search":   {strings.Join(qTerms, " OR ")},
			"filter":   {fmt.Sprintf("from_publication_date:%s,to_publication_date:%s", startUTC.Format("2006-01-02"), endUTC.Format("2006-01-02"))},
			"per-page": {strconv.Itoa(budgets.PerQuery)},
			"sort":     {"publication_date:desc"},
		}
		requests = append(requests, Request{Backend: "openalex", Source: "OpenAlex", URL: "https://api.openalex.org/works?" + q.Encode(), Topic: topic, Kind: "research result", Language: "en"})
	}

	for _, topic := range firstN(academicTopics, 3) {
		ctxTerms := profile.ContextualInterests[topic]
		ctxQ := ""
		if len(ctxTerms) > 0 {
			var parts []string
			for _, ct := range ctxTerms {
				parts = append(parts, fmt.Sprintf(`all:"%s"`, ct))
			}
			ctxQ = " AND (" + strings.Join(parts, " OR ") + ")"
		}
		query := fmt.Sprintf("(%s)%s AND submittedDate:[%s TO %s]", academicQueries[topic], ctxQ, startUTC.Format("200601021504"), endUTC.Format("200601021504"))
		q := url.Values{
			"search_query": {query},
			"start":        {"0"},
			"max_results":  {strconv.Itoa(budgets.PerQuery)},
			"sortBy":       {"submittedDate"},
			"sortOrder":    {"descending"},
		}
		requests = append(requests, Request{Backend: "arxiv", Source: "arXiv", URL: "https://export.arxiv.org/api/query?" + q.Encode(), Topic: topic, Kind: "research preprint", Language: "en"})
	}

	biomedSet := map[string]bool{"biomedical": true, "prosthetics": true, "biomechanics": true, "biorobotics": true, "neuroscience": true, "bioinformatics": true, "health_medicine": true}
	var biomedTopics []string
	for _, t := range focusedTopics {
		if biomedSet[t] {
			biomedTopics = append(biomedTopics, t)
		}
	}
	if len(biomedTopics) > 0 {
		var pmParts []string
		for _, topic := range firstN(biomedTopics, 3) {
			for _, term := range firstN(Terms(topic), 3) {
				pmParts = append(pmParts, fmt.Sprintf(`"%s"[Title/Abstract]`, term))
			}
		}
		q := url.Values{
			"db":       {"pubmed"},
			"term":     {"(" + strings.Join(pmParts, " OR ") + ")"},
			"retmode":  {"json"},
			"retmax":   {strconv.Itoa(budgets.PerQuery)},
			"datetype": {"pdat"},
			"mindate":  {startUTC.Format("2006/01/02")},
			"maxdate":  {endUTC.Format("2006/01/02")},
			"tool":     {"agu"},
		}
		requests = append(requests, Request{Backend: "pubmed", Source: "PubMed", URL: "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?" + q.Encode(), Topic: biomedTopics[0], Kind: "research result", Language: "en"})
	}

	eduSet := map[string]bool{"education": true, "pedagogy": true, "engineering_education": true, "learner_autonomy": true, "critical_thinking": true, "student_agency": true}
	var eduTopics []string
	for _, t := range topics {
		if eduSet[t] {
			eduTopics = append(eduTopics, t)
		}
	}
	if len(eduTopics) > 0 {
		var eduParts []string
		for _, topic := range firstN(eduTopics, 2) {
			for _, term := range firstN(Terms(topic), 3) {
				eduParts = append(eduParts, fmt.Sprintf(`"%s"`, term))
			}
		}
		q := url.Values{
			"search": {fmt.Sprintf("(%s) AND publicationdateyear:[%d TO %d]", strings.Join(eduParts, " OR "), endUTC.Year()-1, endUTC.Year())},
			"format": {"json"},
			"rows":   {strconv.Itoa(budgets.PerQuery)},
			"start":  {"0"},
		}
		requests = append(requests, Request{Backend: "eric", Source: "ERIC", URL: "https://api.ies.ed.gov/eric/?" + q.Encode(), Topic: eduTopics[0], Kind: "research result", Language: "en"})
	}

	for _, pf := range [][3]string{
		{"PLOS ONE", "https://journals.plos.org/plosone/feed/atom", "science"},
		{"PLOS Digital Health", "https://journals.plos.org/digitalhealth/feed/atom", "biomedical"},
	} {
		if interests[pf[2]] > 0 || interests["science"] > 0 {
			requests = append(requests, Request{Backend: "plos", Source: pf[0], URL: pf[1], Topic: pf[2], Kind: "research result", Language: "en"})
		}
	}

	seenRepo := map[string]bool{}
	for _, topic := range focusedTopics {
		for _, repo := range repoCatalog[topic] {
			k := repo + "\x00" + topic
			if seenRepo[k] {
				continue
			}
			seenRepo[k] = true
			requests = append(requests, Request{
				Backend:  "github",
				Source:   repo,
				URL:      fmt.Sprintf("https://api.github.com/repos/%s/releases?per_page=%d", repo, budgets.PerQuery),
				Topic:    topic,
				Kind:     "release notes",
				Language: "en",
			})
		}
	}

	seenRSS := map[string]bool{}
	var rssTopics []string
	for _, t := range focusedTopics {
		if t != "psychology" {
			rssTopics = append(rssTopics, t)
		}
	}
	for _, t := range focusedTopics {
		if t == "psychology" {
			rssTopics = append(rssTopics, t)
		}
	}
	for _, t := range broadTopics {
		if !containsStr(rssTopics, t) {
			rssTopics = append(rssTopics, t)
		}
	}
	for _, topic := range rssTopics {
		if src, ok := rssCatalog[topic]; ok && !seenRSS[src.url] {
			requests = append(requests, Request{Backend: "rss", Source: src.name, URL: src.url, Topic: src.topic, Kind: src.kind, Language: "en"})
			seenRSS[src.url] = true
		}
	}
	for _, topic := range focusedTopics {
		if src, ok := domainRSSCatalog[topic]; ok && !seenRSS[src.url] {
			requests = append(requests, Request{Backend: "rss", Source: src.name, URL: src.url, Topic: src.topic, Kind: src.kind, Language: "en"})
			seenRSS[src.url] = true
		}
	}
	for _, topic := range focusedTopics {
		query, ok := focusedQueries[topic]
		if !ok {
			query = strings.Join(firstN(Terms(topic), 6), " OR ")
		}
		q := url.Values{"q": {"(" + query + ") when:7d"}, "hl": {"en-US"}, "gl": {"US"}, "ceid": {"US:en"}}
		requests = append(requests, Request{Backend: "rss", Source: "Google News · " + topic, URL: "https://news.google.com/rss/search?" + q.Encode(), Topic: topic, Kind: "web search", Language: "en"})
	}
	for _, topic := range broadTopics {
		if query, ok := breadthQueries[topic]; ok {
			q := url.Values{"q": {"(" + query + ") when:7d"}, "hl": {"en-US"}, "gl": {"US"}, "ceid": {"US:en"}}
			requests = append(requests, Request{Backend: "rss", Source: "Google News · breadth · " + topic, URL: "https://news.google.com/rss/search?" + q.Encode(), Topic: topic, Kind: "web search", Language: "en"})
		}
	}

	loc := strings.ToLower(profile.Location)
	if profile.LocalInformation.Policy != "none" && profile.LocalInformation.Appetite > 0 {
		switch {
		case strings.Contains(loc, "mostar"):
			requests = append(requests,
				Request{Backend: "rss", Source: "Google News · Mostar culture", URL: gnewsURL(`Mostar (knjiga OR book OR poetry OR poezija OR exhibition OR izložba OR festival OR event)`, "BA"), Topic: "local", Kind: "web search", Local: true, Language: "en"},
				Request{Backend: "rss", Source: "Google News · Mostar events", URL: gnewsURL(`Mostar (događaj OR event OR izložba OR exhibition OR concert OR workshop)`, "BA"), Topic: "local", Kind: "web search", Local: true, Language: "en"},
				Request{Backend: "rss", Source: "Mostar city", URL: "https://www.mostar.ba/feed/", Topic: "local", Kind: "official statement", Local: true, Language: "hr"},
				Request{Backend: "rss", Source: "Bljesak Mostar", URL: "https://www.bljesak.info/rss", Topic: "local", Kind: "journalism", Local: true, Language: "hr"},
			)
		case strings.Contains(loc, "kosovo"):
			requests = append(requests,
				Request{Backend: "rss", Source: "Google News · Prishtina education and culture", URL: gnewsURL(`Prishtina (education OR university OR science OR research OR culture OR design OR art)`, "XK"), Topic: "local", Kind: "web search", Local: true, Language: "en"},
				Request{Backend: "rss", Source: "Google News · Kosovo technology", URL: gnewsURL(`Kosovo (technology OR open source OR software OR artificial intelligence OR biomedical)`, "XK"), Topic: "local", Kind: "web search", Local: true, Language: "en"},
				Request{Backend: "rss", Source: "Prishtina Insight", URL: "https://prishtinainsight.com/feed/", Topic: "local", Kind: "journalism", Local: true, Language: "en"},
				Request{Backend: "rss", Source: "Kosovo government", URL: "https://kryeministri.rks-gov.net/en/feed/", Topic: "local", Kind: "official statement", Local: true, Language: "en"},
			)
		default:
			place := profile.City
			if place == "" {
				place = profile.CountryRegion
			}
			if place == "" {
				place = profile.Location
			}
			if place != "" {
				var cats []string
				for _, c := range firstN(profile.LocalInformation.UsefulCategories, 6) {
					c = strings.ReplaceAll(c, "_", " ")
					if strings.Contains(c, " ") {
						cats = append(cats, `"`+c+`"`)
					} else {
						cats = append(cats, c)
					}
				}
				if len(cats) == 0 {
					cats = []string{"civic", "education", "science", "technology", "culture", `"public services"`}
				}
				lang := "en"
				if len(profile.Languages) > 0 {
					lang = profile.Languages[0]
				}
				requests = append(requests,
					Request{Backend: "rss", Source: "Google News · " + place + " local", URL: gnewsURL(fmt.Sprintf(`"%s" (%s) when:14d`, place, strings.Join(cats, " OR ")), "US"), Topic: "local", Kind: "web search", Local: true, Language: lang},
					Request{Backend: "rss", Source: "Google News · " + place + " events", URL: gnewsURL(fmt.Sprintf(`"%s" (event OR festival OR exhibition OR lecture OR conference OR public service) when:30d`, place), "US"), Topic: "local", Kind: "web search", Local: true, Language: lang},
				)
			}
		}
	}

	enabled := map[string]bool{}
	if len(profile.EnabledProviders) == 0 {
		for k := range SupportedProviders {
			enabled[k] = true
		}
	} else {
		for _, p := range profile.EnabledProviders {
			if !SupportedProviders[p] {
				return DiscoveryPlan{}, fmt.Errorf("unknown enabled provider: %s", p)
			}
			enabled[p] = true
		}
	}
	var filtered []Request
	for _, r := range requests {
		if enabled[r.Backend] {
			filtered = append(filtered, r)
		}
	}
	return DiscoveryPlan{
		Version:  7,
		End:      endUTC.Format(time.RFC3339),
		Start:    startUTC.Format(time.RFC3339),
		Profile:  map[string]any{"location": profile.Location, "city": profile.City, "country_region": profile.CountryRegion},
		Budgets:  budgets,
		Requests: RoundRobinRequests(filtered, budgets.Queries),
	}, nil
}

func gnewsURL(query, gl string) string {
	q := url.Values{"q": {query}, "hl": {"en-US"}, "gl": {gl}, "ceid": {gl + ":en"}}
	return "https://news.google.com/rss/search?" + q.Encode()
}

func requestPriority(r Request) int {
	if r.Local {
		return -1
	}
	if r.Backend == "rss" && r.Kind != "web search" {
		return 0
	}
	switch r.Backend {
	case "github":
		return 1
	case "openalex":
		return 2
	case "arxiv":
		return 3
	case "pubmed", "eric", "plos":
		return 5
	default:
		return 4
	}
}

// RoundRobinRequests allocates request slots fairly across topics in deterministic passes.
func RoundRobinRequests(requests []Request, limit int) []Request {
	if limit <= 0 {
		return nil
	}
	queues := map[string][]Request{}
	var topicOrder []string
	seenURLs := map[string]bool{}
	for _, r := range requests {
		if seenURLs[r.URL] {
			continue
		}
		seenURLs[r.URL] = true
		if _, ok := queues[r.Topic]; !ok {
			topicOrder = append(topicOrder, r.Topic)
		}
		queues[r.Topic] = append(queues[r.Topic], r)
	}
	for k := range queues {
		q := queues[k]
		sort.SliceStable(q, func(i, j int) bool { return requestPriority(q[i]) < requestPriority(q[j]) })
		queues[k] = q
	}
	var selected []Request
	for len(selected) < limit {
		added := false
		for _, topic := range topicOrder {
			q := queues[topic]
			if len(q) == 0 {
				continue
			}
			selected = append(selected, q[0])
			queues[topic] = q[1:]
			added = true
			if len(selected) >= limit {
				break
			}
		}
		if !added {
			break
		}
	}
	return selected
}

func boundedSignals(signals []Signal, perTopicProvider, perTopic, candidates int) []Signal {
	buckets := map[[2]string][]Signal{}
	for _, s := range signals {
		k := [2]string{s.Topic, s.Source}
		buckets[k] = append(buckets[k], s)
	}
	keys := make([][2]string, 0, len(buckets))
	for k := range buckets {
		keys = append(keys, k)
	}
	sort.Slice(keys, func(i, j int) bool {
		if keys[i][0] != keys[j][0] {
			return keys[i][0] < keys[j][0]
		}
		return keys[i][1] < keys[j][1]
	})
	var selected []Signal
	topicCounts := map[string]int{}
	for offset := 0; offset < perTopicProvider; offset++ {
		for _, k := range keys {
			b := buckets[k]
			if offset >= len(b) || topicCounts[k[0]] >= perTopic {
				continue
			}
			selected = append(selected, b[offset])
			topicCounts[k[0]]++
			if len(selected) >= candidates {
				return selected
			}
		}
	}
	return selected
}

// NormalizeBackend parses raw bytes from one provider response into canonical Signals.
func NormalizeBackend(data []byte, req Request, limit int) ([]Signal, error) {
	switch req.Backend {
	case "arxiv", "rss":
		return normalizeFeed(data, req, limit)
	case "plos":
		rows, err := normalizeFeed(data, req, limit)
		if err != nil {
			return nil, err
		}
		for i := range rows {
			if rows[i].Author != "" {
				byline := "by " + strings.ReplaceAll(rows[i].Author, "; ", ", ")
				if strings.HasPrefix(strings.ToLower(rows[i].Text), strings.ToLower(byline)) {
					rows[i].Text = strings.TrimLeft(rows[i].Text[len(byline):], " .:;\t")
				}
			}
			if rows[i].PublisherName == "" {
				rows[i].PublisherName = req.Source
			}
		}
		return rows, nil
	case "github":
		return normalizeGitHub(data, req, limit)
	case "openalex":
		return normalizeOpenAlex(data, req, limit)
	case "pubmed":
		return normalizePubMed(data, req, limit)
	case "eric":
		return normalizeERIC(data, req, limit)
	default:
		return nil, fmt.Errorf("unsupported discovery backend: %s", req.Backend)
	}
}

func normalizeFeed(data []byte, req Request, limit int) ([]Signal, error) {
	fp := gofeed.NewParser()
	parsed, err := fp.Parse(bytes.NewReader(data))
	if err != nil {
		return nil, fmt.Errorf("response is not RSS/Atom: %w", err)
	}
	var out []Signal
	for idx, entry := range parsed.Items {
		if idx >= limit {
			break
		}
		link := strings.TrimSpace(entry.Link)
		u, err := url.Parse(link)
		if err != nil || (u.Scheme != "http" && u.Scheme != "https") {
			continue
		}
		pub := ""
		if entry.PublishedParsed != nil {
			pub = entry.PublishedParsed.UTC().Format(time.RFC3339)
		} else if entry.UpdatedParsed != nil {
			pub = entry.UpdatedParsed.UTC().Format(time.RFC3339)
		}
		rawContent := entry.Content
		if rawContent == "" {
			rawContent = entry.Description
		}
		title := Plain(entry.Title)
		if title == "" {
			title = "Untitled"
		}
		cleanContent := Plain(rawContent)
		eventDate := ""
		if req.Local {
			comb := strings.ToLower(title + " " + cleanContent)
			for _, m := range eventMarkers {
				if strings.Contains(comb, m) {
					eventDate = parseEventDate(comb)
					break
				}
			}
		}
		imgURL := ""
		if media, ok := entry.Extensions["media"]; ok {
			if th := media["thumbnail"]; len(th) > 0 {
				imgURL = th[0].Attrs["url"]
			} else if ct := media["content"]; len(ct) > 0 {
				imgURL = ct[0].Attrs["url"]
			}
		}
		var authors []string
		for _, a := range entry.Authors {
			if a != nil && strings.TrimSpace(a.Name) != "" {
				authors = append(authors, Plain(a.Name))
			}
		}
		if len(authors) == 0 && entry.Author != nil && strings.TrimSpace(entry.Author.Name) != "" {
			authors = append(authors, Plain(entry.Author.Name))
		}
		identity := strings.TrimRight(strings.Split(link, "?")[0], "/")
		if req.Backend == "arxiv" {
			identity = arxivVersionRE.ReplaceAllString(strings.Replace(identity, "http:", "https:", 1), "")
		}
		lang := req.Language
		if lang == "" {
			lang = "en"
		}
		out = append(out, Signal{
			Identity:      identity,
			Title:         title,
			URL:           link,
			Source:        req.Source,
			Published:     pub,
			Text:          cleanContent,
			Kind:          req.Kind,
			Topic:         req.Topic,
			Language:      lang,
			Local:         req.Local,
			ImageURL:      imgURL,
			DatePrecision: "second",
			EventDate:     eventDate,
			Author:        strings.Join(authors, "; "),
		})
	}
	return out, nil
}

func normalizeGitHub(data []byte, req Request, limit int) ([]Signal, error) {
	var rows []struct {
		HTMLURL     string `json:"html_url"`
		Name        string `json:"name"`
		TagName     string `json:"tag_name"`
		PublishedAt string `json:"published_at"`
		Body        string `json:"body"`
		Draft       bool   `json:"draft"`
		Prerelease  bool   `json:"prerelease"`
	}
	if err := json.Unmarshal(data, &rows); err != nil {
		return nil, errors.New("expected GitHub release list")
	}
	var out []Signal
	for i, row := range rows {
		if i >= limit {
			break
		}
		if row.Draft || row.Prerelease || row.HTMLURL == "" {
			continue
		}
		name := row.Name
		if name == "" {
			name = row.TagName
		}
		out = append(out, Signal{
			Identity:      row.HTMLURL,
			Title:         req.Source + ": " + name,
			URL:           row.HTMLURL,
			Source:        req.Source,
			Published:     row.PublishedAt,
			Text:          Plain(row.Body),
			Kind:          req.Kind,
			Topic:         req.Topic,
			Language:      "en",
			DatePrecision: "second",
		})
	}
	return out, nil
}

func normalizeOpenAlex(data []byte, req Request, limit int) ([]Signal, error) {
	var payload struct {
		Results []struct {
			ID                    string           `json:"id"`
			DOI                   string           `json:"doi"`
			Title                 string           `json:"title"`
			PublicationDate       string           `json:"publication_date"`
			AbstractInvertedIndex map[string][]int `json:"abstract_inverted_index"`
			PrimaryLocation       *struct {
				LandingPageURL string `json:"landing_page_url"`
				Source         *struct {
					DisplayName string `json:"display_name"`
				} `json:"source"`
			} `json:"primary_location"`
			HostVenue *struct {
				DisplayName string `json:"display_name"`
			} `json:"host_venue"`
			Authorships []struct {
				Author *struct {
					DisplayName string `json:"display_name"`
				} `json:"author"`
			} `json:"authorships"`
		} `json:"results"`
	}
	if err := json.Unmarshal(data, &payload); err != nil || payload.Results == nil {
		return nil, errors.New("expected OpenAlex work list")
	}
	var out []Signal
	for i, row := range payload.Results {
		if i >= limit {
			break
		}
		title := Plain(row.Title)
		if title == "" {
			title = "Untitled"
		}
		landing := ""
		pubName := ""
		if row.PrimaryLocation != nil {
			landing = row.PrimaryLocation.LandingPageURL
			if row.PrimaryLocation.Source != nil {
				pubName = row.PrimaryLocation.Source.DisplayName
			}
		}
		if pubName == "" && row.HostVenue != nil {
			pubName = row.HostVenue.DisplayName
		}
		if landing == "" {
			landing = row.DOI
		}
		if landing == "" {
			landing = row.ID
		}
		u, err := url.Parse(landing)
		if err != nil || (u.Scheme != "http" && u.Scheme != "https") {
			continue
		}
		type posWord struct {
			pos  int
			word string
		}
		var pws []posWord
		for word, positions := range row.AbstractInvertedIndex {
			for _, pos := range positions {
				pws = append(pws, posWord{pos: pos, word: word})
			}
		}
		sort.Slice(pws, func(a, b int) bool { return pws[a].pos < pws[b].pos })
		var words []string
		for _, pw := range pws {
			words = append(words, pw.word)
		}
		var authors []string
		for _, a := range row.Authorships {
			if a.Author != nil && strings.TrimSpace(a.Author.DisplayName) != "" {
				authors = append(authors, Plain(a.Author.DisplayName))
			}
		}
		identity := row.DOI
		if identity == "" {
			identity = row.ID
		}
		if identity == "" {
			identity = landing
		}
		out = append(out, Signal{
			Identity:      identity,
			Title:         title,
			URL:           landing,
			Source:        "OpenAlex",
			Published:     row.PublicationDate,
			Text:          Plain(strings.Join(words, " ")),
			Kind:          req.Kind,
			Topic:         req.Topic,
			Language:      req.Language,
			DatePrecision: datePrecision(row.PublicationDate),
			PublisherName: pubName,
			Author:        strings.Join(authors, "; "),
		})
	}
	return out, nil
}

func normalizePubMed(data []byte, req Request, limit int) ([]Signal, error) {
	type pmArticle struct {
		PMID string `xml:"MedlineCitation>PMID"`
		Art  struct {
			Title    string   `xml:"ArticleTitle"`
			Abstract []string `xml:"Abstract>AbstractText"`
			Journal  struct {
				Title       string `xml:"Title"`
				Year        string `xml:"JournalIssue>PubDate>Year"`
				MedlineDate string `xml:"JournalIssue>PubDate>MedlineDate"`
			} `xml:"Journal"`
			Authors []struct {
				Collective string `xml:"CollectiveName"`
				ForeName   string `xml:"ForeName"`
				LastName   string `xml:"LastName"`
			} `xml:"AuthorList>Author"`
		} `xml:"MedlineCitation>Article"`
	}
	var set struct {
		Articles []pmArticle `xml:"PubmedArticle"`
	}
	if err := xml.Unmarshal(data, &set); err != nil {
		return nil, err
	}
	var out []Signal
	for i, a := range set.Articles {
		if i >= limit {
			break
		}
		pmid := Plain(a.PMID)
		title := Plain(a.Art.Title)
		if pmid == "" || title == "" {
			continue
		}
		var absParts []string
		for _, p := range a.Art.Abstract {
			if c := Plain(p); c != "" {
				absParts = append(absParts, c)
			}
		}
		var authors []string
		for _, au := range a.Art.Authors {
			name := Plain(au.Collective)
			if name == "" {
				name = Plain(strings.TrimSpace(au.ForeName + " " + au.LastName))
			}
			if name != "" {
				authors = append(authors, name)
			}
		}
		pubDateSrc := a.Art.Journal.Year
		if pubDateSrc == "" {
			pubDateSrc = a.Art.Journal.MedlineDate
		}
		pub, prec := "", "unknown"
		if y := anyYearRE.FindString(Plain(pubDateSrc)); y != "" {
			pub = y + "-01-01"
			prec = "year"
		}
		journal := Plain(a.Art.Journal.Title)
		if journal == "" {
			journal = "PubMed"
		}
		out = append(out, Signal{
			Identity:      "pmid:" + pmid,
			Title:         title,
			URL:           "https://pubmed.ncbi.nlm.nih.gov/" + pmid + "/",
			Source:        "PubMed",
			Published:     pub,
			Text:          strings.Join(absParts, " "),
			Kind:          req.Kind,
			Topic:         req.Topic,
			Language:      "en",
			DatePrecision: prec,
			PublisherName: journal,
			Author:        strings.Join(authors, "; "),
		})
	}
	return out, nil
}

func normalizeERIC(data []byte, req Request, limit int) ([]Signal, error) {
	var raw map[string]any
	if err := json.Unmarshal(data, &raw); err != nil {
		return nil, err
	}
	respObj := raw
	if r, ok := raw["response"].(map[string]any); ok {
		respObj = r
	}
	docs, ok := respObj["docs"].([]any)
	if !ok {
		docs, ok = respObj["records"].([]any)
	}
	if !ok {
		return nil, errors.New("ERIC response has no records list")
	}
	var out []Signal
	for i, d := range docs {
		if i >= limit {
			break
		}
		m, ok := d.(map[string]any)
		if !ok {
			continue
		}
		rid := Plain(fmt.Sprint(m["id"]))
		title := Plain(fmt.Sprint(m["title"]))
		if m["id"] == nil || m["title"] == nil || rid == "" || title == "" {
			continue
		}
		year := ""
		switch yv := m["publicationdateyear"].(type) {
		case []any:
			for _, y := range yv {
				if s := prefixYearRE.FindString(fmt.Sprint(y)); s != "" {
					year = s
					break
				}
			}
		default:
			if yv != nil {
				year = prefixYearRE.FindString(fmt.Sprint(yv))
			}
		}
		var authors []string
		switch av := m["author"].(type) {
		case []any:
			for _, a := range av {
				if s := Plain(fmt.Sprint(a)); s != "" {
					authors = append(authors, s)
				}
			}
		case string:
			if s := Plain(av); s != "" {
				authors = append(authors, s)
			}
		}
		pub, prec := "", "unknown"
		if year != "" {
			pub = year + "-01-01"
			prec = "year"
		}
		desc := ""
		if m["description"] != nil {
			desc = Plain(fmt.Sprint(m["description"]))
		}
		out = append(out, Signal{
			Identity:      "eric:" + rid,
			Title:         title,
			URL:           "https://eric.ed.gov/?id=" + rid,
			Source:        "ERIC",
			Published:     pub,
			Text:          desc,
			Kind:          req.Kind,
			Topic:         req.Topic,
			Language:      "en",
			DatePrecision: prec,
			PublisherName: "ERIC",
			Author:        strings.Join(authors, "; "),
		})
	}
	return out, nil
}

// NormalizeSnapshot verifies checksums and extracts bounded signals from a saved discovery snapshot.
func NormalizeSnapshot(snap Snapshot) ([]Signal, error) {
	if snap.Schema != 1 {
		return nil, errors.New("unsupported snapshot schema")
	}
	b := snap.Plan.Budgets
	if b.Queries <= 0 {
		b = DefaultBudgets()
	}
	var all []Signal
	for i, obs := range snap.Observations {
		if i >= b.Queries || obs.Body == "" {
			continue
		}
		data, err := base64.StdEncoding.DecodeString(obs.Body)
		if err != nil {
			return nil, err
		}
		sum := sha256.Sum256(data)
		if len(data) > b.ResponseBytes || hex.EncodeToString(sum[:]) != obs.SHA256 {
			return nil, errors.New("snapshot response checksum or size mismatch")
		}
		rows, err := NormalizeBackend(data, obs.Request, b.PerQuery)
		if err != nil {
			continue
		}
		enrichMap := map[string]string{}
		for _, en := range obs.Enrichments {
			enrichMap[en.Identity] = en.Text
		}
		for _, sig := range rows {
			if txt, ok := enrichMap[sig.Identity]; ok {
				sig.Text = txt
				sig.Enriched = true
			}
			all = append(all, sig)
		}
	}
	return boundedSignals(all, b.PerTopicProvider, b.PerTopic, b.Candidates), nil
}

// Capture executes a DiscoveryPlan bounded by timeouts/concurrency and persists the replayable snapshot.
func Capture(ctx context.Context, client *http.Client, plan DiscoveryPlan, outPath string) (Snapshot, error) {
	b := plan.Budgets
	if client == nil {
		client = netguard.NewPublicClient(time.Duration(b.RequestSeconds)*time.Second, time.Duration(b.RequestSeconds)*time.Second, false)
	}
	started := time.Now()
	totalCtx, cancel := context.WithTimeout(ctx, time.Duration(b.TotalSeconds)*time.Second)
	defer cancel()

	observations := make([]Observation, len(plan.Requests))
	conc := b.Concurrency
	if conc <= 0 {
		conc = 3
	}
	sem := make(chan struct{}, conc)
	var wg sync.WaitGroup
	for i, req := range plan.Requests {
		wg.Add(1)
		go func(idx int, r Request) {
			defer wg.Done()
			obs := Observation{Request: r}
			select {
			case sem <- struct{}{}:
				defer func() { <-sem }()
			case <-totalCtx.Done():
				obs.Error = "total deadline"
				observations[idx] = obs
				return
			}
			reqCtx, reqCancel := context.WithTimeout(totalCtx, time.Duration(b.RequestSeconds)*time.Second)
			defer reqCancel()

			data, hdr, status, err := netguard.FetchBytes(reqCtx, client, r.URL, netguard.FetchOptions{
				MaxBytes:        int64(b.ResponseBytes),
				FollowRedirects: true,
				UserAgent:       "agu/0.1 personal morning edition",
			})
			if err != nil {
				obs.Error = netguard.SafeError(err)
				observations[idx] = obs
				return
			}
			if r.Backend == "pubmed" && strings.Contains(r.URL, "esearch.fcgi") {
				var es struct {
					Res struct {
						IDList []string `json:"idlist"`
					} `json:"esearchresult"`
				}
				if err := json.Unmarshal(data, &es); err != nil {
					obs.Error = netguard.SafeError(err)
					observations[idx] = obs
					return
				}
				if len(es.Res.IDList) == 0 {
					obs.Status = status
					observations[idx] = obs
					return
				}
				ids := firstN(es.Res.IDList, b.PerQuery)
				efetchURL := "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?" + url.Values{
					"db":      {"pubmed"},
					"id":      {strings.Join(ids, ",")},
					"retmode": {"xml"},
					"tool":    {"agu"},
				}.Encode()
				data, hdr, status, err = netguard.FetchBytes(reqCtx, client, efetchURL, netguard.FetchOptions{
					MaxBytes:        int64(b.ResponseBytes),
					FollowRedirects: true,
					UserAgent:       "agu/0.1 personal morning edition",
				})
				if err != nil {
					obs.Error = netguard.SafeError(err)
					observations[idx] = obs
					return
				}
			}
			rows, err := NormalizeBackend(data, r, b.PerQuery)
			if err != nil {
				obs.Error = netguard.SafeError(err)
				observations[idx] = obs
				return
			}
			sum := sha256.Sum256(data)
			obs.Status = status
			obs.ContentType = hdr.Get("Content-Type")
			obs.SHA256 = hex.EncodeToString(sum[:])
			obs.Body = base64.StdEncoding.EncodeToString(data)
			obs.NormalizedCount = len(rows)
			observations[idx] = obs
		}(i, req)
	}
	wg.Wait()

	snap := Snapshot{
		Schema:         1,
		Plan:           plan,
		CapturedAt:     time.Now().UTC().Format(time.RFC3339),
		ElapsedSeconds: float64(time.Since(started).Milliseconds()) / 1000.0,
		Observations:   observations,
	}
	if outPath != "" {
		raw, err := json.MarshalIndent(snap, "", "  ")
		if err != nil {
			return snap, err
		}
		raw = append(raw, '\n')
		if err := config.AtomicWriteFile(outPath, raw, 0o644); err != nil {
			return snap, err
		}
	}
	return snap, nil
}

func firstN(s []string, n int) []string {
	if len(s) <= n {
		return s
	}
	return s[:n]
}

func dedupeSlice(s []string) []string {
	seen := map[string]bool{}
	var out []string
	for _, v := range s {
		if !seen[v] {
			seen[v] = true
			out = append(out, v)
		}
	}
	return out
}

func containsStr(s []string, target string) bool {
	for _, v := range s {
		if v == target {
			return true
		}
	}
	return false
}
