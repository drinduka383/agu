package text

import "testing"

func TestReadingTimeMultilingual(t *testing.T) {
	en := "One two three four five six seven eight nine ten"
	if got := EffectiveWordCount(en); got != 10 {
		t.Fatalf("expected 10 English words, got %d", got)
	}
	zh := "今天北京发布新的量子芯片测试结果并公布性能数据" // 23 CJK chars
	words, cjk := ScriptCounts(zh)
	if words != 0 || cjk != 23 {
		t.Fatalf("expected (0, 23), got (%d, %d)", words, cjk)
	}
	if secs := EstimateReadingSeconds(zh, 200, 450); secs != 4 {
		t.Fatalf("expected 4s for 23 CJK chars, got %d", secs)
	}
	if lang := DetectScriptLanguage(zh, "en"); lang != "zh" {
		t.Fatalf("expected zh, got %s", lang)
	}
	sq := "Qeveria e Kosovës njoftoi për projektin e ri në Prishtinë dhe universiteti hapi laboratorin."
	if lang := DetectScriptLanguage(sq, "en"); lang != "sq" {
		t.Fatalf("expected sq, got %s", lang)
	}
	if tag, ok := NormalizeLanguageTag("zh_hans_cn"); !ok || tag != "zh-Hans-CN" {
		t.Fatalf("unexpected tag normalization: %q %v", tag, ok)
	}
}

func TestExclusionWordBoundaries(t *testing.T) {
	if MatchesExclusionTerm("sport", "Public transport expanded today.") {
		t.Fatal("sport must not match transport")
	}
	if !MatchesExclusionTerm("sport", "Local sports team won.") {
		t.Fatal("sport should match plural sports")
	}
	if !MatchesExclusionTerm("足球", "今晚有足球比赛。") {
		t.Fatal("CJK exclusion should match substring")
	}
}

func TestContinuityAndURLDedupe(t *testing.T) {
	u1 := DedupeURLKey("https://www.Example.org/news/story/?utm_source=x&fbclid=1&id=42#top")
	u2 := DedupeURLKey("http://example.org/news/story?id=42")
	if u1 != u2 || u1 != "https://example.org/news/story?id=42" {
		t.Fatalf("URL dedupe mismatch: %q vs %q", u1, u2)
	}
	prev := MultilingualUpdateClaims("RISC-V group approved vector spec 1.0 in 2025.", "en")
	same := MultilingualUpdateClaims("RISC-V group approved vector spec 1.0 in 2025.", "en")
	if got := NewUpdateClaims(same, prev); len(got) != 0 {
		t.Fatalf("expected no new claims for identical statement, got %v", got)
	}
	updated := MultilingualUpdateClaims("RISC-V group released vector spec 2.0 in 2026 with 40% faster throughput.", "en")
	if got := NewUpdateClaims(updated, prev); len(got) == 0 {
		t.Fatal("expected material update claim for new version/numbers")
	}
}
