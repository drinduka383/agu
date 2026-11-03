from ereader_digest.discovery import Signal
from ereader_digest.treatment import treat_signal


def _signal(kind: str, topic: str, text: str, *, local: bool = False,
            title: str = "Treatment subject") -> Signal:
    return Signal("treatment-id", title, "https://source.test/story", "Source",
                  "2026-09-12T00:00:00+00:00", text, kind, topic, "en", local)


def _long(*paragraphs: str) -> str:
    return "\n".join((*paragraphs, "filler " * 1401))


def test_source_text_filters_podcast_navigation_and_promotion():
    result = treat_signal(_signal(
        "journalism", "biorobotics", """Treatment subject
Salar al Khafaji, founder and CEO of Monumental.

In Episode 261, we learn about Walls as a Service and the construction opportunity for robotics.

Our guest is Salar al Khafaji, founder and CEO of Monumental. He is focused on bringing scalable automation to construction.

Be sure to catch our prior coverage this week of Monumental.

Show timeline
7:05 – News of the week
Agility Robotics reports $1.8M revenue ahead of a humanoid SPAC
Sponsors
Thanks to our sponsors who make this content possible.
""", title="Treatment subject"))

    assert result.publication_ready
    assert "Walls as a Service" in result.body
    assert "Agility Robotics" not in result.body
    assert "Sponsors" not in result.body


def test_source_text_filters_repeated_headline_with_source_suffix():
    title = "Researchers build a wearable robot for safer rehabilitation after spinal injury"
    result = treat_signal(_signal(
        "journalism", "biorobotics", f"""{title}
{title} - Source

The prototype uses force sensors to adapt assistance during walking trials.""",
        title=title))

    assert f"{title} - Source" not in result.body
    assert "force sensors" in result.body


def test_headline_only_source_is_not_publication_ready():
    result = treat_signal(_signal(
        "web search", "psychology", "Treatment subject", title="Treatment subject"))

    assert not result.publication_ready
    assert result.publication_reason == "source text contains no substantive article content"


def test_research_treatment_keeps_method_result_and_limitation():
    result = treat_signal(_signal(
        "research news", "engineering", _long(
            "Researchers tested a mathematical framework in computer simulations.",
            "The method uses optimized magnetic pulses to switch memory states.",
            "The simulations reduced switching energy by several orders of magnitude.",
            "The result is theoretical and will need experimental testing.",
        )))

    assert result.treatment_type == "extractive-research"
    assert result.minutes == 1
    assert "optimized magnetic pulses" in result.body
    assert "several orders of magnitude" in result.body
    assert "experimental testing" in result.body
    assert 'href="https://source.test/story"' in result.body


def test_technical_treatment_keeps_architecture_mechanism_state_and_specs():
    result = treat_signal(_signal(
        "journalism", "semiconductors", _long(
            "Architect Labs built a Redwood prototype chip on an FPGA.",
            "The platform uses an AI system to design and verify the chip and test its firmware stack.",
            "The first A0 silicon used TSMC's wafer shuttle service and shared a mask set.",
            "The company says the flow could reduce lead time while improving development quality.",
        )))

    assert result.treatment_type == "extractive-technical"
    assert "FPGA" in result.body
    assert "firmware stack" in result.body
    assert "A0 silicon" in result.body
    assert "TSMC" in result.body


def test_argument_treatment_preserves_the_subject_sample_and_concrete_findings():
    result = treat_signal(_signal(
        "analysis", "philosophy", _long(
            "The study asks whether philosophers think differently from non-philosophers.",
            "Researchers surveyed 1,254 participants, including 632 people with formal philosophy training.",
            "Philosophers exhibited higher ADHD-related traits and lower visual imagery.",
            "The authors argue that the findings describe a cognitive profile, not a generic category.",
        )))

    assert result.treatment_type == "extractive-argument"
    assert "1,254 participants" in result.body
    assert "higher ADHD-related traits" in result.body
    assert "lower visual imagery" in result.body


def test_statement_treatment_separates_direct_words_from_attributed_claims():
    result = treat_signal(_signal(
        "official statement", "nvidia", _long(
            'The company announced that it launched the platform today.',
            'The spokesperson said, "The system is ready for customers."',
            "The statement claims that the platform will improve performance.",
        )))

    assert result.treatment_type == "extractive-statement"
    assert "Directly stated or done" in result.body
    assert "Attributed claims and context" in result.body


def test_local_event_treatment_keeps_what_when_and_access_details():
    result = treat_signal(_signal(
        "web search", "local", _long(
            "The workshop takes place at the Mostar Cultural Center on Saturday.",
            "Registration is required and admission is free.",
            "The program is about practical bookbinding for beginners.",
        ), local=True))

    assert result.treatment_type == "extractive-event"
    assert "Mostar Cultural Center" in result.body
    assert "Saturday" in result.body
    assert "Registration is required" in result.body
