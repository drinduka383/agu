// Package discovery implements bounded, credential-free research and news discovery
// across OpenAlex, arXiv, GitHub Releases, PubMed, ERIC, PLOS, and RSS, plus
// inspectable topic vocabulary matching.
package discovery

import (
	"strings"
	"unicode"
	"unicode/utf8"
)

// TERMS is the explicit, inspectable topic vocabulary shared across discovery and relevance scoring.
var TERMS = map[string][]string{
	"computer_architecture":     {"computer architecture", "microarchitecture", "instruction set", "cache", "memory hierarchy", "chip design", "hardware architecture", "eda", "asic", "formal verification", "hardware verification"},
	"risc_v":                    {"risc-v", "risc v"},
	"fpga":                      {"fpga", "field programmable", "logic synthesis", "rtl synthesis", "verilog", "vhdl", "place and route"},
	"memory_systems":            {"memory system", "dram", "hbm", "cache", "memory hierarchy"},
	"computer_engineering":      {"computer architecture", "processor", "cpu", "gpu", "embedded", "accelerator", "system-on-chip", "chip design", "hardware design", "asic", "eda", "formal verification", "hardware verification", "silicon"},
	"semiconductors":            {"semiconductor", "chip", "transistor", "silicon", "foundry", "chip design", "asic", "eda", "lithography", "wafer", "euv", "photomask", "tsmc"},
	"nvidia":                    {"nvidia", "nvlink", "cuda"},
	"arm":                       {"arm architecture", "arm cpu", "cortex", "neoverse"},
	"intel":                     {"intel", "x86", "xeon", "intel foundry", "high-na euv"},
	"apple_silicon":             {"apple silicon", "m-series", "neural engine"},
	"3d_technology":             {"3d technology", "3d printing", "additive manufacturing"},
	"biorobotics":               {"biorobotic", "bio-robot", "bio-inspired robot", "bio-inspired robotic", "biomimetic robot", "biomimetic", "soft robotics", "robot-assisted rehabilitation", "rehabilitation robotics", "assistive robotics", "wearable robot", "biohybrid robot"},
	"robotics":                  {"robotics", "robotic", "humanoid robot", "soft robotics", "robot locomotion", "robot manipulation", "bio-inspired robot", "robot prototype", "autonomous robot", "assistive robotics", "quadruped", "robot dog", "robot dogs", "legged robot", "mobile robot", "field robot"},
	"prosthetics":               {"prosthetic limb", "prosthetic hand", "prosthetic arm", "prosthetic leg", "artificial limb", "bionic limb", "neuroprosthetic", "myoelectric", "myoelectric prosthesis", "amputee", "transfemoral", "transtibial", "prosthetic socket", "upper-limb prosthesis", "lower-limb prosthesis", "osseointegration"},
	"rehabilitation_engineering": {"rehabilitation engineering", "motor rehabilitation", "neurorehabilitation", "assistive robotics", "assistive technology", "wearable robotics", "rehabilitation robotics", "gait training"},
	"human_machine_interfaces":  {"human-machine interface", "brain-computer interface", "neural interface", "myoelectric", "electromyography", "haptic", "wearable interface"},
	"wearable_assistive_systems": {"exoskeleton", "finger exoskeleton", "wearable robotics", "wearable robot", "assistive device", "assistive robotics", "soft exosuit"},
	"tendon_driven_mechanisms":  {"tendon-driven", "tendon driven", "cable-driven", "series-elastic actuator", "compliant mechanism", "soft actuator"},
	"mechatronics":              {"mechatronics", "mechatronic", "mechanical design", "robot mechanism", "electric drive", "embedded control", "linkage", "kinematics", "dynamics", "experimental hardware"},
	"actuators":                 {"actuator", "actuation", "series-elastic actuator", "soft actuator", "electric drive", "servo", "torque control", "brushless motor"},
	"control_systems":           {"control system", "adaptive control", "embedded control", "closed-loop", "feedback control", "motor control", "state estimation"},
	"emg":                       {"electromyography", "semg", "emg", "myoelectric", "surface emg"},
	"biosignals":                {"biosignal", "electromyography", "eeg", "electroencephalography", "neural signal", "brain-computer interface", "biomedical sensor"},
	"haptics":                   {"haptics", "haptic", "tactile feedback", "force feedback", "tactile interface", "sensory feedback"},
	"biomechanics":              {"biomechanic", "locomotion", "gait", "musculoskeletal", "exoskeleton", "kinematic", "kinetic", "motion capture", "force plate", "neuromechanics", "motor control", "joint angle", "plantar pressure", "human movement"},
	"engineering":               {"mechanical engineering", "engineering design", "mechanism", "robotics", "rehabilitation engineering", "assistive technology", "experimental hardware"},
	"design":                    {"industrial design", "product design", "human-centered design", "interaction design", "material design", "fabrication", "prototype", "bio-inspired design", "assistive design"},
	"architecture":              {"architecture", "architectural", "urban design", "built environment", "structural design", "islamic architecture", "civic architecture"},
	"interfaces":                {"human-computer interaction", "hci", "interface design", "interaction design", "tangible computing", "physical computing", "tactile interface", "experimental interface", "typography"},
	"tactile_computing":         {"tangible computing", "tactile interface", "physical computing", "haptic interface", "tactile feedback"},
	"physical_computing":        {"physical computing", "interactive installation", "creative electronics", "microcontroller", "tangible computing", "experimental hardware"},
	"technical_art":             {"technical art", "creative technology", "generative art", "interactive installation", "digital art", "creative coding", "artistic engineering"},
	"craftsmanship":             {"craftsmanship", "handmade", "artisan", "experimental fabrication", "maker project", "creative electronics", "weaving", "loom", "knitting", "textile", "beadwork", "restoration", "right to repair", "watchmaking", "woodworking", "metalworking", "machining", "ceramics", "bookbinding", "handcrafted", "mechanical invention"},
	"culture_arts":              {"culture", "cultural", "arts", "visual art", "fine art", "literature", "book", "books", "poetry", "poem", "music", "film", "theater", "theatre", "exhibition", "museum", "cultural heritage"},
	"education":                 {"education", "educational", "teaching", "learning", "school", "university", "curriculum", "pedagogy", "learning science"},
	"pedagogy":                  {"pedagogy", "learning science", "evidence-based education", "experiential education", "inquiry-based learning", "project-based learning", "hands-on learning", "educational intervention", "teaching method", "university teaching"},
	"engineering_education":     {"engineering education", "stem education", "engineering curriculum", "engineering laboratory", "robotics education", "medical education"},
	"student_agency":            {"student autonomy", "learner agency", "student agency", "self-directed learning", "independent learning", "curiosity-driven learning", "intrinsic motivation", "critical thinking"},
	"child_development":         {"child development", "children and technology", "screen exposure", "screen time", "physical-world learning", "early learning"},
	"biomedical":                {"biomedical", "biomedicine", "medical device", "health technology", "medical engineering", "clinical research", "rehabilitation engineering", "assistive technology", "medical robotics", "biomaterials", "physiology", "human anatomy"},
	"neuroscience":              {"neuroscience", "neural engineering", "neurorehabilitation", "motor control", "brain-computer interface", "neural interface"},
	"bioinformatics":            {"bioinformatics", "computational biology", "genomics", "genome", "proteomics", "sequence analysis", "computational medicine", "transcriptomics", "single-cell", "aging biology"},
	"unusual_science":           {"materials science", "complex systems", "unexpected finding", "scientific instrument", "natural phenomenon", "astronomy", "astrophysics", "exoplanet", "black hole", "solar system", "space science", "quantum", "entanglement", "entangle", "superconductor", "condensed matter", "evolutionary biology", "archaeology", "paleontology", "fossil", "pure mathematics", "mathematical proof", "physics", "laboratory experiment"},
	"open_source":               {"open source", "open-source", "opensource", "linux", "kernel", "free software", "public repository", "github", "self-hosted", "freebsd", "nixos", "alpine linux", "package manager", "gnu/linux", "open-source implementation"},
	"software_projects":         {"systems programming", "programming language", "reverse engineering", "developer tools", "cli tool", "creative coding", "software architecture", "compiler", "independent developer", "self-hosted"},
	"philosophy":                {"philosophy", "philosophical", "ontology", "epistemology", "metaphysics", "phenomenology", "ethics", "philosophy of mind", "philosophy of science", "intellectual history"},
	"psychology":                {"psychology", "psychological", "cognitive", "perception", "behavior", "mental model", "human motivation", "decision-making", "imagination"},
	"cognitive_science":         {"cognitive science", "consciousness", "human cognition", "philosophy of mind", "mental model", "working memory", "cognitive load", "metacognition", "cognitive psychology", "embodied cognition", "cognitive neuroscience"},
	"religious_philosophy":      {"philosophy of religion", "islamic philosophy", "islamic intellectual history", "sufi", "sufism", "metaphysics", "religious thought", "religious scholarship", "islamic art", "cultural history"},
	"mysticism":                 {"mysticism", "mystical", "spirituality", "spiritual", "contemplative", "meditation", "esoteric", "gnostic", "transcendence", "sufi"},
	"mindfulness":               {"mindfulness", "meditation", "contemplative"},
	"science":                   {"research", "researchers", "experiment", "scientific", "physics", "quantum", "astronomy", "mathematics", "biology", "chemistry", "materials science", "geology", "archaeology"},
	"artificial_intelligence":   {"artificial intelligence", "machine learning", "neural network", "deep learning", "open-weight", "open weight", "reasoning model", "ai agent", "agentic", "embodied ai", "robot learning", "interpretability", "inference"},
}

var (
	GenericTopics = map[string]bool{"science": true, "technology": true}
	SupportedProviders = map[string]bool{
		"openalex": true, "arxiv": true, "github": true, "rss": true,
		"pubmed": true, "eric": true, "mit_news": true, "plos": true,
	}
	BrandedTopics = map[string]bool{"nvidia": true, "arm": true, "intel": true, "apple_silicon": true}
	BrandContext  = map[string][]string{
		"nvidia":        {"nvlink", "cuda", "xpu", "gpu accelerator", "tensor", "hbm", "rack-scale", "data center", "inference"},
		"arm":           {"arm architecture", "arm cpu", "cortex", "neoverse", "instruction set", "processor", "chip", "silicon"},
		"intel":         {"x86", "processor", "cpu", "gpu", "chip", "silicon", "semiconductor", "foundry", "accelerator", "high-na euv", "euv", "lithography", "wafer", "photomask", "semiconductor manufacturing"},
		"apple_silicon": {"apple silicon", "m-series", "neural engine", "processor", "gpu", "chip", "architecture"},
	}
	ConsumerLureTerms            = []string{"gaming", "video game", "video games", "gamescom", "geforce now", "game launch", "gamers", "play games", "battle royale", "esports", "steam deck", "anti-cheat"}
	SpecialistHardware           = []string{"nvlink", "xpu", "cuda", "tensor", "hbm", "rack-scale", "data center", "inference", "accelerator", "semiconductor", "microarchitecture", "instruction set"}
	BiomechanicsCoreContext      = []string{"biomechanic", "gait", "gait training", "locomotion", "kinematic", "kinetic", "motion capture", "force plate", "neuromechanics", "motor control", "joint angle", "joint kinematics", "plantar pressure", "movement analysis", "walking function", "walking speed", "stride length", "cadence", "neuromuscular control", "range of motion", "balance", "musculoskeletal", "exoskeleton"}
	BioroboticsContext           = []string{"soft robotics", "bio-inspired", "biohybrid", "biomimetic", "robot-assisted rehabilitation", "rehabilitation robotics", "assistive robotics", "wearable robot", "prosthetic", "exoskeleton", "human-robot interaction"}
	ProstheticsContext           = []string{"prosthetic limb", "prosthetic hand", "prosthetic arm", "prosthetic leg", "artificial limb", "bionic limb", "neuroprosthetic", "myoelectric", "myoelectric prosthesis", "prosthetic socket", "upper-limb prosthesis", "lower-limb prosthesis", "osseointegration", "amputee", "transfemoral", "transtibial"}
	EngineeringContext           = []string{"mechanical engineering", "engineering design", "mechanism", "actuator", "automation", "control system", "controller", "motion control", "manipulator", "end effector", "robot arm", "sensor", "navigation", "localization", "motor", "torque", "force", "prototype", "fabrication", "manufacturing", "construction", "assembly", "industrial robot", "robot deployment", "robot setup", "software-defined", "hardware-enabled", "system integration", "embedded system", "engine", "simulation", "performance test", "rehabilitation engineering", "assistive technology"}
	BiomedicalEngineeringContext = []string{"biomedical engineering", "medical engineering", "medical device", "clinical engineering", "diagnostic device", "biosensor", "implant", "prosthetic", "rehabilitation engineering", "assistive technology", "medical robotics", "patient-specific device"}
	PsychologyClinicalLures      = []string{"clinical", "forensic", "sleep apnea", "prevalence", "patient", "disease", "driving", "assessment"}
	PsychologyConceptTerms       = []string{"psychology", "psychological", "cognitive", "behavior", "perception", "emotion", "memory", "attention", "identity", "social"}
	CompanyExplainerLures        = []string{"explained", "what the company does", "why it matters", "company history", "company overview"}
	DesignContext                = []string{"fabrication", "manufactur", "prototype", "3d print", "mechanical", "structural", "robot", "robotics", "material", "topological", "adhesive", "actuat"}
	PhilosophyConcepts           = []string{"philosophy", "philosophical", "metaphysics", "epistemology", "phenomenology", "ethics", "meaning", "existence", "consciousness", "mind", "value", "normative", "moral", "argument"}
	TechnicalOntologyLures       = []string{"domain ontology", "biomedical ontology", "gene ontology", "gene ontology enrichment", "ontology enrichment", "ontology annotation", "ontology-based", "ontology normalization", "retrieval", "data catalog", "magnetic materials"}
	SemiconductorContext         = []string{"chip architecture", "processor", "cpu", "gpu", "accelerator", "integrated circuit", "microelectronics", "fabrication", "foundry", "process node", "lithography", "wafer", "packaging", "memory device"}
	HardwareDesignContext        = []string{"chip design", "hardware design", "asic", "fpga", "eda", "electronic design automation", "design automation", "rtl", "verilog", "vhdl", "synthesis", "place and route", "verification", "formal verification", "silicon", "tsmc", "wafer", "mask set", "lithography", "high-na euv", "euv", "photomask", "process node", "packaging", "microarchitecture"}
	EducationContext             = []string{"engineering education", "science education", "technology education", "computer science education", "robotics education", "medical education", "biomedical education", "design education", "stem education", "engineering student", "science student", "technical curriculum", "student agency", "learner autonomy", "self-directed learning", "project-based learning", "hands-on learning", "curiosity-driven learning", "intrinsic motivation", "academic model", "academic models", "academic opportunity", "academic opportunities", "curriculum design", "pedagogy", "teaching method", "learning system", "instructional design", "course design", "classroom teaching", "student learning", "educational program", "degree program", "coursework"}
	MindfulnessContext           = []string{"mindfulness practice", "mindfulness intervention", "mindfulness training", "meditation practice", "meditation intervention", "meditation training", "present-moment awareness", "contemplative practice"}
	MindfulnessLures             = []string{"mediating role", "mediator", "work engagement", "job crafting", "employee engagement"}
	PhilosophyHousekeeping       = []string{"placement & aos", "mini-heap", "weekly update", "open thread", "job market", "appointments", "site update", "resources update"}
	AutomotiveLures              = []string{"car", "vehicle", "automotive", "prototype drive", "suv", "sedan"}
	OrthopedicImplantLures       = []string{"prosthetic joint", "joint replacement", "knee arthroplasty", "hip replacement", "tibial", "bone defect", "orthopedic reconstruction", "orthopaedic reconstruction", "implant"}
	ArchContext                  = []string{"building", "architect", "architects", "architectural", "pavilion", "museum", "urban", "facade", "timber", "concrete", "masonry", "housing", "courtyard", "mosque", "civic", "bridge", "bathhouse", "campus", "built environment", "urban design"}
	OSSContext                   = []string{"kernel", "compiler", "open source", "open-source", "source code", "free software", "gnu", "bsd", "nixos", "package manager"}
	HardwareTopics               = map[string]bool{"nvidia": true, "arm": true, "intel": true, "apple_silicon": true, "computer_engineering": true, "computer_architecture": true, "semiconductors": true}
	SemiHWContext                = append(append([]string(nil), SemiconductorContext...), HardwareDesignContext...)
)

// Terms returns the explicit keyword list for a topic.
func Terms(topic string) []string {
	if v, ok := TERMS[topic]; ok {
		return v
	}
	return []string{strings.ReplaceAll(topic, "_", " ")}
}

// TextIndex stores lowercased text and its maximal Unicode word token set for O(1) boundary matching.
type TextIndex struct {
	Folded string
	Words  map[string]struct{}
}

func isWordRune(r rune) bool {
	return unicode.IsLetter(r) || unicode.IsDigit(r) || r == '_'
}

// NewTextIndex builds a TextIndex from arbitrary text.
func NewTextIndex(s string) TextIndex {
	if s == "" {
		return TextIndex{}
	}
	folded := strings.ToLower(s)
	words := map[string]struct{}{}
	start := -1
	for i, r := range folded {
		if isWordRune(r) {
			if start < 0 {
				start = i
			}
		} else if start >= 0 {
			words[folded[start:i]] = struct{}{}
			start = -1
		}
	}
	if start >= 0 {
		words[folded[start:]] = struct{}{}
	}
	return TextIndex{Folded: folded, Words: words}
}

func isPureWord(s string) bool {
	if s == "" {
		return false
	}
	for _, r := range s {
		if !isWordRune(r) {
			return false
		}
	}
	return true
}

func matchMultiWord(haystack, term string) bool {
	if !strings.Contains(haystack, term) {
		return false
	}
	// Check word boundary without lookbehind (RE2-safe): verify char before/after every occurrence.
	tLen := len(term)
	for offset := 0; offset <= len(haystack)-tLen; {
		idx := strings.Index(haystack[offset:], term)
		if idx < 0 {
			return false
		}
		pos := offset + idx
		leftOK := true
		if pos > 0 {
			r := lastRune(haystack[:pos])
			if isWordRune(r) {
				leftOK = false
			}
		}
		rightOK := true
		end := pos + tLen
		if end < len(haystack) {
			r := firstRune(haystack[end:])
			if isWordRune(r) {
				rightOK = false
			}
		}
		if leftOK && rightOK {
			return true
		}
		offset = pos + 1
	}
	return false
}

func firstRune(s string) rune {
	r, _ := utf8.DecodeRuneInString(s)
	return r
}

func lastRune(s string) rune {
	r, _ := utf8.DecodeLastRuneInString(s)
	return r
}

func foldTermFast(s string) string {
	for i := 0; i < len(s); i++ {
		c := s[i]
		if c >= 0x80 || (c >= 'A' && c <= 'Z') {
			return strings.ToLower(s)
		}
	}
	return s
}

// HasTermIndexed checks if any term in vocabulary appears with exact word boundaries.
func HasTermIndexed(idx TextIndex, vocabulary []string) bool {
	if idx.Folded == "" || len(vocabulary) == 0 {
		return false
	}
	for _, raw := range vocabulary {
		if raw == "" {
			continue
		}
		f := foldTermFast(raw)
		if isPureWord(f) {
			if _, ok := idx.Words[f]; ok {
				return true
			}
		} else if matchMultiWord(idx.Folded, f) {
			return true
		}
	}
	return false
}

// CountTermsIndexed counts distinct vocabulary terms matching idx up to limit.
func CountTermsIndexed(idx TextIndex, vocabulary []string, limit int) int {
	if idx.Folded == "" || len(vocabulary) == 0 || limit <= 0 {
		return 0
	}
	hits := 0
	seen := map[string]bool{}
	for _, raw := range vocabulary {
		if raw == "" {
			continue
		}
		f := foldTermFast(raw)
		if seen[f] {
			continue
		}
		seen[f] = true
		matched := false
		if isPureWord(f) {
			_, matched = idx.Words[f]
		} else {
			matched = matchMultiWord(idx.Folded, f)
		}
		if matched {
			hits++
			if hits >= limit {
				return limit
			}
		}
	}
	return hits
}

// HasTerm checks if any vocabulary term matches raw text.
func HasTerm(s string, vocabulary []string) bool {
	if s == "" || len(vocabulary) == 0 {
		return false
	}
	return HasTermIndexed(NewTextIndex(s), vocabulary)
}

func topicMatchesIndexed(idx TextIndex, topic string) bool {
	if !HasTermIndexed(idx, Terms(topic)) {
		return false
	}
	if topic == "prosthetics" && HasTermIndexed(idx, OrthopedicImplantLures) {
		return false
	}
	if BrandedTopics[topic] {
		return HasTermIndexed(idx, BrandContext[topic])
	}
	return true
}

// ProfileTopicMatches enforces semantic topic disambiguation beyond raw keyword hits.
func ProfileTopicMatches(textStr, topic, title string, textIdx, titleIdx *TextIndex) bool {
	var tIdx TextIndex
	if textIdx != nil {
		tIdx = *textIdx
	} else {
		tIdx = NewTextIndex(textStr)
	}
	hasTitle := titleIdx != nil || title != ""
	var hIdx TextIndex
	if titleIdx != nil {
		hIdx = *titleIdx
	} else if title != "" {
		hIdx = NewTextIndex(title)
	} else {
		hIdx = tIdx
	}

	if !topicMatchesIndexed(tIdx, topic) {
		return false
	}
	if hasTitle && HasTermIndexed(hIdx, PhilosophyHousekeeping) {
		return false
	}
	titleMatches := topicMatchesIndexed(hIdx, topic)
	if hasTitle && !titleMatches {
		if CountTermsIndexed(tIdx, Terms(topic), 2) < 2 {
			return false
		}
	}
	switch topic {
	case "education":
		return HasTermIndexed(tIdx, EducationContext)
	case "biomedical":
		if !HasTermIndexed(tIdx, BiomedicalEngineeringContext) {
			return false
		}
	case "biorobotics":
		if !HasTermIndexed(tIdx, BioroboticsContext) {
			return false
		}
	case "prosthetics":
		if !HasTermIndexed(tIdx, ProstheticsContext) {
			return false
		}
	case "engineering":
		if !HasTermIndexed(tIdx, EngineeringContext) {
			return false
		}
	case "psychology":
		if !HasTermIndexed(tIdx, PsychologyConceptTerms) {
			return false
		}
		if HasTermIndexed(tIdx, PsychologyClinicalLures) && !HasTermIndexed(hIdx, []string{"psychology", "psychological"}) {
			return false
		}
	case "semiconductors", "computer_architecture", "computer_engineering", "fpga":
		if !HasTermIndexed(hIdx, SemiHWContext) && CountTermsIndexed(tIdx, SemiHWContext, 2) < 2 {
			return false
		}
	case "mindfulness":
		if HasTermIndexed(hIdx, PhilosophyHousekeeping) {
			return false
		}
		if HasTermIndexed(tIdx, MindfulnessLures) && !HasTermIndexed(tIdx, MindfulnessContext) {
			return false
		}
		if !HasTermIndexed(tIdx, MindfulnessContext) {
			return false
		}
	case "philosophy":
		if HasTermIndexed(hIdx, PhilosophyHousekeeping) {
			return false
		}
		if HasTermIndexed(tIdx, TechnicalOntologyLures) && !HasTermIndexed(tIdx, PhilosophyConcepts) {
			return false
		}
	case "biomechanics":
		if !HasTermIndexed(hIdx, BiomechanicsCoreContext) && CountTermsIndexed(tIdx, BiomechanicsCoreContext, 2) < 2 {
			return false
		}
	case "design":
		if !HasTermIndexed(hIdx, DesignContext) && CountTermsIndexed(tIdx, DesignContext, 2) < 2 {
			return false
		}
	case "architecture":
		if !HasTermIndexed(tIdx, ArchContext) {
			return false
		}
	case "open_source":
		if HasTermIndexed(hIdx, ConsumerLureTerms) {
			return false
		}
		if HasTermIndexed(tIdx, ConsumerLureTerms) && !HasTermIndexed(tIdx, OSSContext) {
			return false
		}
	}
	if HasTermIndexed(tIdx, AutomotiveLures) && !HasTermIndexed(tIdx, HardwareDesignContext) {
		return false
	}
	if HardwareTopics[topic] {
		hasHW := HasTermIndexed(tIdx, SpecialistHardware) || HasTermIndexed(tIdx, HardwareDesignContext)
		if HasTermIndexed(tIdx, CompanyExplainerLures) && !hasHW {
			return false
		}
		if HasTermIndexed(tIdx, ConsumerLureTerms) && !hasHW {
			return false
		}
	}
	return true
}
