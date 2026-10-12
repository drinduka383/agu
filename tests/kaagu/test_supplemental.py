from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import zipfile
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from ereader_digest.kaagu import adapter as kagi
from ereader_digest.kaagu import supplemental
from ereader_digest.kaagu.composition import compose_corpus, editorial_information_value, render_story_xhtml
from ereader_digest.kaagu.cli import main as kaagu_main
from ereader_digest.models import LocalInformationPreferences, ReaderProfile


def _kagi_transport(monkeypatch, *, technical_details=()):
    batch = "batch-supplemental"
    category_uuid = "33333333-3333-4333-8333-333333333333"
    responses = {
        "/api/batches/latest/categories": {"batchId": batch, "createdAt": "2026-09-26T08:00:00Z"},
        f"/api/batches/{batch}/categories": {"batchId": batch, "createdAt": "2026-09-26T08:00:00Z",
            "categories": [{"id": category_uuid, "categoryId": "tech", "categoryName": "Technology"}]},
        f"/api/batches/{batch}/categories/{category_uuid}/stories": {"stories": [{
            "id": "11111111-1111-4111-8111-111111111111", "title": "Kagi robotics update",
            "short_summary": "Researchers report a new robotics mechanism.",
            "technical_details": list(technical_details),
            "articles": [{"link": "https://one.example/a", "title": "Report A"},
                         {"link": "https://two.example/b", "title": "Report B"}],
        }]},
    }
    def handler(request):
        return httpx.Response(200, json=responses[request.url.path], request=request)
    real_client = httpx.Client
    monkeypatch.setattr(kagi.httpx, "Client",
                        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    return batch


def _mock_supplemental_capture(monkeypatch, captured_at):
    arxiv = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>https://arxiv.org/abs/2609.54321v1</id>
      <title>Robotics mechanisms improve rehabilitation</title><summary>Researchers test an actuator for rehabilitation robotics.</summary>
      <published>2026-09-25T00:00:00Z</published><updated>2026-09-25T00:00:00Z</updated>
      <category term="cs.RO"/></entry></feed>'''
    pubmed_search = {"esearchresult": {"idlist": ["123456"]}}
    pubmed_fetch = b'''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123456</PMID><Article>
      <Journal><Title>Rehabilitation Engineering</Title><JournalIssue><PubDate><Year>2026</Year></PubDate></JournalIssue></Journal>
      <ArticleTitle>Prosthetic hand interface tested</ArticleTitle><Abstract><AbstractText>A prosthetic interface was evaluated.</AbstractText></Abstract>
      <PublicationTypeList><PublicationType>Clinical Trial</PublicationType></PublicationTypeList>
      </Article></MedlineCitation></PubmedArticle></PubmedArticleSet>'''
    eric = {"response": {"docs": [{"id": "EJ123", "title": "Critical thinking intervention tested",
        "description": "Researchers evaluated a classroom intervention.", "subject": ["Critical Thinking"],
        "publicationdateyear": "2025", "peerreviewed": "T", "publicationtype": "Journal Articles",
        "abstractor": "As Provided", "copyright": "© Example Publisher"}]}}
    mit = b'''<rss version="2.0"><channel><item><title>MIT researchers build a rehabilitation robot</title>
      <link>https://news.mit.edu/2026/rehab-robot</link><guid>mit-robot-1</guid>
      <pubDate>Sat, 26 Sep 2026 08:00:00 GMT</pubDate>
      <description>Engineers describe a new rehabilitation robot.</description><category>Robotics</category>
      </item></channel></rss>'''
    plos = b'''<feed xmlns="http://www.w3.org/2005/Atom">
      <entry><id>info:doi/10.1371/journal.pbio.3001234</id>
      <title>Implicit sensorimotor adaptation uses two mechanisms</title>
      <link rel="alternate" href="https://journals.plos.org/plosbiology/article?id=10.1371/journal.pbio.3001234"/>
      <link rel="license" href="https://creativecommons.org/licenses/by/4.0/"/>
      <published>2026-09-25T00:00:00Z</published><updated>2026-09-26T00:00:00Z</updated>
      <author><name>Ada One</name></author><author><name>Bea Two</name></author>
      <category term="Research Article"/><rights>Creative Commons Attribution 4.0 International</rights>
      <summary type="html">&lt;p&gt;Implicit sensorimotor adaptation comprises distinct mechanisms for action selection and execution.&lt;/p&gt;</summary>
      </entry></feed>'''

    def handler(request):
        if request.url.host == "export.arxiv.org":
            return httpx.Response(200, content=arxiv, headers={"content-type": "application/atom+xml"}, request=request)
        if request.url.host == "eutils.ncbi.nlm.nih.gov":
            if request.url.path.endswith("esearch.fcgi"):
                return httpx.Response(200, json=pubmed_search, request=request)
            return httpx.Response(200, content=pubmed_fetch, headers={"content-type": "application/xml"}, request=request)
        if request.url.host == "api.ies.ed.gov":
            return httpx.Response(200, json=eric, request=request)
        if request.url.host == "news.mit.edu":
            return httpx.Response(200, content=mit, headers={"content-type": "application/rss+xml"}, request=request)
        if request.url.host == "journals.plos.org":
            return httpx.Response(200, content=plos, headers={"content-type": "application/atom+xml"}, request=request)
        return httpx.Response(404, request=request)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(supplemental.httpx, "AsyncClient",
                        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))


def test_arxiv_record_maps_abstract_and_preprint_provenance():
    captured_at = datetime(2026, 9, 26, 8, tzinfo=UTC)
    raw = b'''<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
      <entry><id>http://arxiv.org/abs/2609.12345v2</id><title> A tendon-driven robot </title>
      <summary>We test a new actuator for rehabilitation devices.</summary><published>2026-09-20T00:00:00Z</published>
      <updated>2026-09-24T00:00:00Z</updated><author><name>Researcher One</name></author>
      <category term="cs.RO"/><category term="cs.HC"/></entry></feed>'''
    story = supplemental.normalize_arxiv_records(raw, "robotics", captured_at)[0]

    assert story.id.startswith("kaagu:arxiv:")
    assert story.title == "A tendon-driven robot"
    assert story.content_blocks[0].kind == "summary"
    assert story.content_blocks[0].text == "We test a new actuator for rehabilitation devices."
    assert story.source_items[0].author == "Researcher One"
    assert story.provenance[0].source_system == "arxiv"
    assert story.provenance[0].record_id == "2609.12345"
    assert story.provenance[0].provider_rank is None
    assert story.provenance[0].record_type == "preprint"


def test_pubmed_maps_abstract_authors_journal_and_publication_type():
    captured_at = datetime(2026, 9, 26, 8, tzinfo=UTC)
    raw = b'''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123456</PMID>
      <Article><Journal><Title>Journal of Rehabilitation Engineering</Title><ISOAbbreviation>J Rehabil Eng</ISOAbbreviation>
      <JournalIssue><PubDate><Year>2026</Year><Month>Sep</Month><Day>20</Day></PubDate></JournalIssue></Journal>
      <ArticleTitle>EMG control for an assistive hand</ArticleTitle><AuthorList><Author><ForeName>Ada</ForeName><LastName>One</LastName></Author></AuthorList>
      <Abstract><AbstractText Label="METHODS">We evaluated the interface in a small study.</AbstractText>
      <AbstractText Label="RESULTS">The classifier improved grasp selection.</AbstractText></Abstract>
      <PublicationTypeList><PublicationType>Clinical Trial</PublicationType><PublicationType>Journal Article</PublicationType></PublicationTypeList>
      </Article></MedlineCitation></PubmedArticle></PubmedArticleSet>'''
    story = supplemental.normalize_pubmed_records(raw, captured_at)[0]

    assert story.id.startswith("kaagu:pubmed:")
    assert story.provenance[0].record_id == "123456"
    assert [(block.heading, block.text) for block in story.content_blocks] == [
        ("METHODS", "We evaluated the interface in a small study."),
        ("RESULTS", "The classifier improved grasp selection."),
    ]
    body = render_story_xhtml(story)
    assert '<strong>METHODS:</strong> We evaluated the interface in a small study.' in body
    assert '<strong>RESULTS:</strong> The classifier improved grasp selection.' in body
    assert story.source_items[0].author == "Ada One"
    assert story.source_items[0].published_at == datetime(2026, 9, 20, tzinfo=UTC)
    assert story.provenance[0].record_type == "Clinical Trial; Journal Article"
    assert dict(story.provenance[0].record_metadata)["journal"] == "Journal of Rehabilitation Engineering"


def test_pubmed_publication_display_preserves_source_date_precision():
    captured_at = datetime(2026, 10, 9, 8, tzinfo=UTC)
    raw = b'''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>42846074</PMID><Article>
      <Journal><JournalIssue><PubDate><Year>2026</Year></PubDate></JournalIssue></Journal>
      <ArticleDate DateType="Electronic"><Year>2026</Year><Month>09</Month><Day>23</Day></ArticleDate>
      <ArticleTitle>Knee prosthesis mechanics</ArticleTitle><Abstract><AbstractText>We compare two prosthesis designs.</AbstractText></Abstract>
      </Article></MedlineCitation></PubmedArticle></PubmedArticleSet>'''
    story = supplemental.normalize_pubmed_records(raw, captured_at)[0]

    assert dict(story.provenance[0].record_metadata)["publication_date_display"] == "23 September 2026"
    # The display date is separate so this presentation fix cannot rewrite continuity timestamps.
    assert story.source_items[0].published_at == datetime(2026, 1, 1, tzinfo=UTC)

    year_only = raw.replace(
        b'<ArticleDate DateType="Electronic"><Year>2026</Year><Month>09</Month><Day>23</Day></ArticleDate>',
        b"",
    ).replace(b"42846074", b"42846075")
    older = supplemental.normalize_pubmed_records(year_only, captured_at)[0]
    assert dict(older.provenance[0].record_metadata)["publication_date_display"] == "2026"


def test_pubmed_preserves_inline_abstract_labels_but_not_unstructured_abstracts():
    captured_at = datetime(2026, 9, 26, 8, tzinfo=UTC)
    raw = b'''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>111</PMID><Article>
      <ArticleTitle>Neural interface review</ArticleTitle><Abstract><AbstractText>
      Background: Sensory feedback can improve prosthetic function. Methods: The authors reviewed clinical studies.
      Results: Small trials showed improved recognition. Conclusions: Long-term outcomes remain uncertain.
      </AbstractText></Abstract></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>'''
    structured = supplemental.normalize_pubmed_records(raw, captured_at)[0]
    assert [(block.heading, block.text) for block in structured.content_blocks] == [
        ("Background", "Sensory feedback can improve prosthetic function."),
        ("Methods", "The authors reviewed clinical studies."),
        ("Results", "Small trials showed improved recognition."),
        ("Conclusions", "Long-term outcomes remain uncertain."),
    ]
    body = render_story_xhtml(structured)
    assert body.count('class="summary"') == 4
    assert body.count("<strong>") == 4

    unstructured = supplemental.normalize_pubmed_records(
        b'''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>112</PMID><Article>
        <ArticleTitle>EEG-EMG rehabilitation review</ArticleTitle><Abstract><AbstractText>
        This review studies wearable EEG and EMG fusion for stroke rehabilitation.
        </AbstractText></Abstract></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>''',
        captured_at,
    )[0]
    assert len(unstructured.content_blocks) == 1
    assert unstructured.content_blocks[0].heading is None
    assert "<strong>" not in render_story_xhtml(unstructured)


def test_eric_and_mit_records_map_supplied_metadata_without_scraping():
    captured_at = datetime(2026, 9, 26, 8, tzinfo=UTC)
    eric = supplemental.normalize_eric_records(json.dumps({"response": {"docs": [{
        "id": "EJ123", "title": "Teaching critical thinking through projects",
        "author": ["Ada One", "Bea Two"], "description": "A classroom intervention was evaluated.",
        "subject": ["Critical Thinking", "Project Based Learning"], "peerreviewed": "T",
        "publicationtype": "Journal Articles", "publicationdateyear": "2025",
        "datecreated": "2025-04-08", "dateadded": "2025-04-09", "abstractor": "As Provided",
        "copyright": "© Example Publisher",
    }]}}).encode(), "critical-thinking", captured_at)[0]
    assert eric.source_items[0].canonical_url == "https://eric.ed.gov/?id=EJ123"
    assert eric.source_items[0].published_at is None
    assert eric.provenance[0].record_type == "Journal Articles"
    assert dict(eric.provenance[0].record_metadata)["peerreviewed"] == "T"
    assert dict(eric.provenance[0].record_metadata)["publication_date_display"] == "2025"
    assert dict(eric.provenance[0].record_metadata)["publication_date_precision"] == "year"
    assert dict(eric.provenance[0].record_metadata)["indexing_date"] == "2025-04-09"
    assert dict(eric.provenance[0].record_metadata)["record_created_date"] == "2025-04-08"
    assert dict(eric.provenance[0].record_metadata)["abstractor"] == "As Provided"
    assert dict(eric.provenance[0].record_metadata)["record_copyright_notice"] == "© Example Publisher"
    assert dict(eric.provenance[0].record_metadata)["abstract_reuse_status"] == "not_established"
    assert "Critical Thinking" in eric.topics

    rss = b'''<rss version="2.0"><channel><title>MIT News Robotics</title><item>
      <title>MIT engineers build an unusual robot</title><link>https://news.mit.edu/2026/robot</link>
      <guid>mit-robot-1</guid><pubDate>Sat, 26 Sep 2026 08:00:00 GMT</pubDate>
      <description>Engineers built a robot with a new mechanical system.</description>
      <category>Robotics</category><dc:creator xmlns:dc="http://purl.org/dc/elements/1.1/">Ada One</dc:creator>
      </item></channel></rss>'''
    mit = supplemental.normalize_mit_rss(rss, captured_at)[0]
    assert mit.source_items[0].canonical_url == "https://news.mit.edu/2026/robot"
    assert mit.source_items[0].author == "Ada One"
    assert mit.content_blocks[0].text == "Engineers built a robot with a new mechanical system."
    assert mit.provenance[0].record_type == "institutional_news"


def test_plos_atom_preserves_article_identity_authors_abstract_date_and_license():
    captured_at = datetime(2026, 9, 26, 8, tzinfo=UTC)
    raw = b'''<feed xmlns="http://www.w3.org/2005/Atom">
      <entry><id>info:doi/10.1371/journal.pbio.3001234</id>
      <title>Implicit sensorimotor adaptation uses two mechanisms</title>
      <link rel="alternate" href="https://journals.plos.org/plosbiology/article?id=10.1371/journal.pbio.3001234"/>
      <link rel="license" href="https://creativecommons.org/licenses/by/4.0/"/>
      <published>2026-09-25T00:00:00Z</published><updated>2026-09-26T00:00:00Z</updated>
      <author><name>Ada One</name></author><author><name>Bea Two</name></author>
      <category term="Research Article"/><rights>Creative Commons Attribution 4.0 International</rights>
      <summary type="html">&lt;p&gt;Implicit sensorimotor adaptation comprises distinct mechanisms for action selection and execution.&lt;/p&gt;</summary>
      </entry></feed>'''

    story = supplemental.normalize_plos_records(raw, "biology", "PLOS Biology", captured_at, 30)[0]
    metadata = dict(story.provenance[0].record_metadata)

    assert story.provenance[0].record_id == "10.1371/journal.pbio.3001234"
    assert story.source_items[0].canonical_url == (
        "https://journals.plos.org/plosbiology/article?id=10.1371/journal.pbio.3001234"
    )
    assert story.source_items[0].author == "Ada One; Bea Two"
    assert story.source_items[0].published_at == datetime(2026, 9, 25, tzinfo=UTC)
    assert story.content_blocks[0].text == (
        "Implicit sensorimotor adaptation comprises distinct mechanisms for action selection and execution."
    )
    assert metadata["doi"] == "10.1371/journal.pbio.3001234"
    assert metadata["publication_date_precision"] == "second"
    assert metadata["updated_at"] == "2026-09-26T00:00:00+00:00"
    assert metadata["license_identity"] == "Creative Commons Attribution 4.0 International"
    assert metadata["license_url"] == "https://creativecommons.org/licenses/by/4.0/"
    assert story.provenance[0].record_type == "Research Article"
    assert story.source_items[0].image is None
    rendered = render_story_xhtml(story)
    assert "Ada One; Bea Two." in rendered
    assert "PLOS Biology." in rendered
    assert "DOI: <a href=\"https://doi.org/10.1371/journal.pbio.3001234\">10.1371/journal.pbio.3001234</a>" in rendered
    assert "CC BY 4.0" in rendered


def test_plos_feed_byline_is_not_mistaken_for_abstract_text():
    captured_at = datetime(2026, 9, 26, 8, tzinfo=UTC)
    raw = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
      <id>info:doi/10.1371/journal.pbio.3001234</id><title>Mechanistic finding</title>
      <link rel="alternate" href="https://journals.plos.org/plosbiology/article?id=10.1371/journal.pbio.3001234"/>
      <author><name>Ada One</name></author><author><name>Bea Two</name></author>
      <summary type="html">&lt;p&gt;by Ada One, Bea Two&lt;/p&gt;&lt;p&gt;The supplied abstract remains intact.&lt;/p&gt;</summary>
      </entry></feed>'''

    story = supplemental.normalize_plos_records(raw, "biology", "PLOS Biology", captured_at, 30)[0]

    assert story.source_items[0].author == "Ada One; Bea Two"
    assert story.content_blocks[0].text == "The supplied abstract remains intact."


def test_plos_atom_missing_license_and_date_are_not_invented():
    captured_at = datetime(2026, 9, 26, 8, tzinfo=UTC)
    raw = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
      <id>https://journals.plos.org/plosbiology/article?id=10.1371/journal.pbio.3004321</id>
      <title>A biological mechanism</title>
      <link rel="alternate" href="https://journals.plos.org/plosbiology/article?id=10.1371/journal.pbio.3004321"/>
      <summary>We measured a biological response.</summary></entry></feed>'''
    story = supplemental.normalize_plos_records(raw, "biology", "PLOS Biology", captured_at, 30)[0]
    metadata = dict(story.provenance[0].record_metadata)

    assert story.source_items[0].published_at is None
    assert metadata["license_status"] == "publisher_default_record_exception_unchecked"
    assert "publication_date_display" not in metadata
    assert story.content_blocks[0].text == "We measured a biological response."
    assert "record-specific exceptions not checked" in render_story_xhtml(story)


def test_research_provider_identity_alone_does_not_raise_information_value():
    captured_at = datetime(2026, 9, 26, 8, tzinfo=UTC)
    eric = supplemental.normalize_eric_records(json.dumps({"response": {"docs": [{
        "id": "EJ123", "title": "A record about learning", "description": "A record about learning.",
        "publicationdateyear": "2025", "peerreviewed": "T",
    }]}}).encode(), "test", captured_at)[0]
    plos = supplemental.normalize_plos_records(
        b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <id>info:doi/10.1371/journal.pbio.3001234</id><title>A record about learning</title>
        <link rel="alternate" href="https://journals.plos.org/plosbiology/article?id=10.1371/journal.pbio.3001234"/>
        <summary>A record about learning.</summary></entry></feed>''',
        "biology", "PLOS Biology", captured_at, 30,
    )[0]

    eric_value = editorial_information_value(eric)
    plos_value = editorial_information_value(plos)

    assert eric_value["level"] == plos_value["level"] == "limited"
    assert not eric_value["direct_research_records"]
    assert not plos_value["direct_research_records"]


def test_exact_doi_cross_provider_duplicate_keeps_one_abstract_and_both_provenances():
    captured_at = datetime(2026, 9, 26, 8, tzinfo=UTC)
    plos = supplemental.normalize_plos_records(
        b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <id>info:doi/10.1371/journal.pbio.3001234</id><title>Published paper title</title>
        <link rel="alternate" href="https://journals.plos.org/plosbiology/article?id=10.1371/journal.pbio.3001234"/>
        <link rel="license" href="https://creativecommons.org/licenses/by/4.0/"/>
        <rights>CC BY 4.0</rights><published>2026-09-25T00:00:00Z</published>
        <summary>Published source abstract wording.</summary></entry></feed>''',
        "biology", "PLOS Biology", captured_at, 30,
    )[0]
    pubmed = supplemental.normalize_pubmed_records(
        b'''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>12345</PMID><Article>
        <ArticleTitle>Published paper title</ArticleTitle><Journal><Title>PLOS Biology</Title>
        <JournalIssue><PubDate><Year>2026</Year><Month>Sep</Month><Day>25</Day></PubDate></JournalIssue></Journal>
        <ELocationID EIdType="doi">10.1371/journal.pbio.3001234</ELocationID>
        <Abstract><AbstractText>Different PubMed abstract copy.</AbstractText></Abstract>
        </Article></MedlineCitation></PubmedArticle></PubmedArticleSet>''', captured_at,
    )[0]

    merged, decisions = supplemental._merge_exact_doi_duplicates((pubmed, plos))

    assert len(merged) == 1
    assert merged[0].id == plos.id
    assert merged[0].content_blocks[0].text == "Published source abstract wording."
    assert {item.source_id for item in merged[0].source_items} == {"plos", "pubmed"}
    assert {row.source_system for row in merged[0].provenance} == {"plos", "pubmed"}
    assert decisions[0]["doi"] == "10.1371/journal.pbio.3001234"
    assert decisions[0]["abstract_provider"] == "plos"


def test_different_dois_with_similar_titles_are_not_merged():
    captured_at = datetime(2026, 9, 26, 8, tzinfo=UTC)
    first = supplemental.normalize_plos_records(
        b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <id>info:doi/10.1371/journal.pbio.3001234</id><title>Similar study title</title>
        <link rel="alternate" href="https://journals.plos.org/plosbiology/article?id=10.1371/journal.pbio.3001234"/>
        <summary>First abstract.</summary></entry></feed>''', "biology", "PLOS Biology", captured_at, 30,
    )[0]
    second = supplemental.normalize_plos_records(
        b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <id>info:doi/10.1371/journal.pbio.3004321</id><title>Similar study title</title>
        <link rel="alternate" href="https://journals.plos.org/plosbiology/article?id=10.1371/journal.pbio.3004321"/>
        <summary>Second abstract.</summary></entry></feed>''', "biology", "PLOS Biology", captured_at, 30,
    )[0]

    merged, decisions = supplemental._merge_exact_doi_duplicates((first, second))

    assert len(merged) == 2
    assert decisions == []


def test_direct_provider_has_no_fabricated_kagi_rank_and_kagi_rank_stays_native():
    captured_at = datetime(2026, 9, 26, 8, tzinfo=UTC)
    direct = supplemental.normalize_arxiv_records(
        b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>https://arxiv.org/abs/2609.54321</id>
        <title>Robotics mechanisms improve rehabilitation</title><summary>We test a new actuator in rehabilitation robotics.</summary>
        <published>2026-09-25T00:00:00Z</published></entry></feed>''', "robotics", captured_at,
    )[0]
    kagi_story = kagi.normalize_story({
        "id": "11111111-1111-4111-8111-111111111111", "title": "Kagi robotics update",
        "short_summary": "Researchers report a new robotics mechanism.",
        "articles": [{"link": "https://one.example/a", "title": "Report A"},
                     {"link": "https://two.example/b", "title": "Report B"}],
    }, "tech", "Technology", captured_at)
    profile = ReaderProfile(
        target_reading_minutes=11, location="Prishtina", interests={},
        specific_interests={"robotics": 3}, maximum_reading_minutes=12,
        local_information=LocalInformationPreferences(),
    )
    mixed = replace(kagi.KagiCorpus("batch", captured_at, (("tech", "Technology"),),
                                    (kagi_story, direct), Path("snapshot")))
    result = compose_corpus(mixed, profile, "test", now=captured_at)
    by_title = {row["title"]: row for row in result.decisions}

    assert by_title[direct.title]["provider"] == "arxiv"
    assert by_title[direct.title]["provider_rank"] is None
    assert by_title[direct.title]["original_kagi_rank"] is None
    assert by_title[kagi_story.title]["provider"] == "kagi-news"
    assert by_title[kagi_story.title]["provider_rank"] == 1
    assert by_title[kagi_story.title]["original_kagi_rank"] == 1


def test_probable_cross_provider_duplicate_is_reported_without_weakening_merge():
    captured_at = datetime(2026, 9, 26, 8, tzinfo=UTC)
    direct = supplemental.normalize_arxiv_records(
        b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>https://arxiv.org/abs/2609.12345</id>
        <title>Robot actuator study</title><summary>Researchers test a new robotic actuator.</summary></entry></feed>''',
        "robotics", captured_at,
    )[0]
    kagi_story = kagi.normalize_story({
        "id": "11111111-1111-4111-8111-111111111111", "title": "Robot actuator study reported",
        "short_summary": "Researchers test a new robotic actuator.",
        "articles": [{"link": "https://arxiv.org/abs/2609.12345", "title": "Original preprint"},
                     {"link": "https://news.example/robot", "title": "News report"}],
    }, "tech", "Technology", captured_at)

    assert len(kagi.merge_category_duplicates((kagi_story, direct))) == 2
    probable = supplemental._possible_duplicates((kagi_story, direct))
    assert len(probable) == 1
    assert probable[0]["merged"] is False
    assert probable[0]["shared_source_urls"] == ["https://arxiv.org/abs/2609.12345"]


def test_supplemental_query_configuration_is_small_and_explicit():
    config = supplemental._load_config(supplemental.DEFAULT_CONFIG)

    assert len(config["arxiv"]["queries"]) == 4
    assert len(config["eric"]["queries"]) == 2
    assert all("peerreviewed:T" in query["search"] and "peerreviewed:true" not in query["search"]
               for query in config["eric"]["queries"])
    assert {source["id"] for source in config["plos"]["sources"]} == {"biology", "computational-biology"}
    assert all(source["feed_url"].startswith("https://journals.plos.org/")
               for source in config["plos"]["sources"])
    assert 1 <= config["plos"]["max_entries_per_source"] <= 50
    assert config["arxiv"]["max_results_per_query"] <= 50
    assert config["pubmed"]["max_results"] <= 100


def test_supplemental_snapshot_replays_offline_with_checksums(tmp_path, monkeypatch):
    captured_at = datetime(2026, 9, 26, 8, tzinfo=UTC)
    _kagi_transport(monkeypatch)
    snapshot = tmp_path / "snapshot"
    kagi.capture_snapshot(("tech",), snapshot, history={"schema": 1, "stories": {}})
    _mock_supplemental_capture(monkeypatch, captured_at)
    supplemental.capture_supplemental_snapshot(snapshot, captured_at=captured_at, request_delay=0)
    corpus, source_report = supplemental.load_combined_snapshot(snapshot)
    assert {p.source_system for story in corpus.stories for p in story.provenance} >= {
        "kagi-news", "arxiv", "pubmed", "eric", "mit_news",
        "plos",
    }
    assert set(source_report["providers"]) == {"arxiv", "pubmed", "eric", "mit_news", "plos"}
    manifest = json.loads((snapshot / "combined_manifest.json").read_text())
    assert len(manifest["supplemental_manifest_sha256"]) == 64
    assert all(len(row["sha256"]) == 64 for row in json.loads(
        (snapshot / "supplemental/manifest.json").read_text())["responses"] if row.get("path"))

    def no_network(*args, **kwargs):
        raise AssertionError("offline replay attempted a provider or image network call")

    monkeypatch.setattr(supplemental.httpx, "AsyncClient", no_network)
    monkeypatch.setattr(kagi.httpx, "Client", no_network)
    reloaded, replay_report = supplemental.load_combined_snapshot(snapshot)
    assert [story.id for story in corpus.stories] == [story.id for story in reloaded.stories]
    assert source_report == replay_report
    assert source_report["providers"]["arxiv"]["raw_records"] == 4
    assert source_report["providers"]["arxiv"]["records_after_provider_dedupe"] == 1
    assert source_report["providers"]["plos"]["records_after_provider_dedupe"] == 1
    assert source_report["captured_at"] == captured_at.isoformat()
    assert source_report["kagi_batch_created_at"] == "2026-09-26T08:00:00+00:00"
    assert source_report["kagi_captured_at"] is not None
    eric_requests = [row for row in source_report["requests"] if row["provider"] == "eric"]
    assert all("peerreviewed:T" in parse_qs(urlsplit(row["url"]).query)["search"][0]
               for row in eric_requests)
    assert all("publicationdateyear:[2025 TO 2026]" in
               parse_qs(urlsplit(row["url"]).query)["search"][0] for row in eric_requests)

    raw_row = json.loads((snapshot / "supplemental/manifest.json").read_text())["responses"][0]
    raw_path = snapshot / "supplemental" / raw_row["path"]
    raw_path.write_bytes(raw_path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="checksum mismatch"):
        supplemental.load_combined_snapshot(snapshot)


@pytest.mark.parametrize(("failure", "expected"), [
    ("rate_limit", "HTTP 429"), ("timeout", "ReadTimeout"),
])
def test_supplemental_capture_records_rate_limit_and_timeout(failure, expected, tmp_path):
    def handler(request):
        if failure == "rate_limit":
            return httpx.Response(429, request=request)
        raise httpx.ReadTimeout("timed out", request=request)

    async def fetch():
        responses = []
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            raw = await supplemental._fetch(
                client, asyncio.Semaphore(1), tmp_path, responses, "plos", "biology", "feed",
                "https://journals.plos.org/plosbiology/feed/atom", {}, 4096,
            )
        return raw, responses

    raw, responses = asyncio.run(fetch())

    assert raw is None
    assert responses[0]["error"] == expected
    assert responses[0]["raw_record_count"] == 0


def test_cli_offline_replay_uses_combined_sources_without_network(tmp_path, monkeypatch, capsys):
    captured_at = datetime(2026, 9, 26, 8, tzinfo=UTC)
    _kagi_transport(monkeypatch)
    snapshot = tmp_path / "snapshot"
    kagi.capture_snapshot(("tech",), snapshot, history={"schema": 1, "stories": {}})
    _mock_supplemental_capture(monkeypatch, captured_at)
    supplemental.capture_supplemental_snapshot(snapshot, captured_at=captured_at, request_delay=0)
    profile = tmp_path / "profile.toml"
    profile.write_text('target_reading_minutes=1\nlocation="test"\n\n[interests]\nrobotics=3\n')

    def no_network(*args, **kwargs):
        raise AssertionError("offline replay attempted a network call")

    monkeypatch.setattr(supplemental.httpx, "AsyncClient", no_network)
    monkeypatch.setattr(kagi.httpx, "Client", no_network)
    first = tmp_path / "first.epub"
    assert kaagu_main(["replay", "--snapshot", str(snapshot), "--profile", str(profile),
                       "--output", str(first)]) == 0
    first_report = json.loads(capsys.readouterr().out)
    replay = tmp_path / "again.epub"
    assert kaagu_main(["replay", "--snapshot", str(snapshot), "--profile", str(profile),
                       "--output", str(replay)]) == 0
    replay_report = json.loads(capsys.readouterr().out)
    assert first.is_file() and replay.is_file()
    assert first_report["edition_titles"] == replay_report["edition_titles"]
    assert first_report["reading_seconds"] == replay_report["reading_seconds"]
    assert first.read_bytes() == replay.read_bytes()
    with zipfile.ZipFile(first) as archive:
        assert archive.testzip() is None


def test_replay_issue_date_uses_capture_date_and_reports_kagi_batch_date(tmp_path, monkeypatch, capsys):
    captured_at = datetime(2026, 9, 27, 8, tzinfo=UTC)
    _kagi_transport(monkeypatch)
    class SnapshotDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 9, 27, 7, 59, tzinfo=UTC)
    monkeypatch.setattr(kagi, "datetime", SnapshotDateTime)
    snapshot = tmp_path / "snapshot"
    kagi.capture_snapshot(("tech",), snapshot, history={"schema": 1, "stories": {}})
    _mock_supplemental_capture(monkeypatch, captured_at)
    supplemental.capture_supplemental_snapshot(snapshot, captured_at=captured_at, request_delay=0)
    profile = tmp_path / "profile.toml"
    profile.write_text('target_reading_minutes=1\nlocation="test"\n\n[interests]\nrobotics=3\n')

    output = tmp_path / "kaagu.epub"
    assert kaagu_main(["replay", "--snapshot", str(snapshot), "--profile", str(profile),
                       "--output", str(output)]) == 0
    report = json.loads(capsys.readouterr().out)

    assert report["freshness"]["edition_date"] == "2026-09-27"
    assert report["freshness"]["generation_mode"] == "offline_replay"
    assert report["freshness"]["generated_at"] is None
    assert report["freshness"]["edition_metadata_timestamp"] == captured_at.isoformat()
    assert report["freshness"]["kagi_batch_created_at"] == "2026-09-26T08:00:00+00:00"
    assert report["freshness"]["supplemental_captured_at"] == captured_at.isoformat()


def test_collection_health_marks_kagi_only_as_degraded(tmp_path, monkeypatch, capsys):
    _kagi_transport(monkeypatch)
    snapshot = tmp_path / "snapshot"
    kagi.capture_snapshot(("tech",), snapshot, history={"schema": 1, "stories": {}})
    profile = tmp_path / "profile.toml"
    profile.write_text('target_reading_minutes=1\nlocation="test"\n\n[interests]\ntechnology=1\n')
    output = tmp_path / "kaagu.epub"
    assert kaagu_main(["replay", "--snapshot", str(snapshot), "--profile", str(profile),
                       "--output", str(output)]) == 0
    result = json.loads(capsys.readouterr().out)

    health = result.get("collection_health")
    assert health is not None
    assert health["mode"] == "kagi_only"
    assert health["status"] == "degraded"
    assert health["missing_providers"] == ["arxiv", "pubmed", "eric", "mit_news", "plos"]


def test_collection_health_exposes_provider_failure_and_empty_provider(tmp_path, monkeypatch, capsys):
    captured_at = datetime(2026, 9, 27, 8, tzinfo=UTC)
    _kagi_transport(monkeypatch)
    snapshot = tmp_path / "snapshot"
    kagi.capture_snapshot(("tech",), snapshot, history={"schema": 1, "stories": {}})
    _mock_supplemental_capture(monkeypatch, captured_at)
    supplemental.capture_supplemental_snapshot(snapshot, captured_at=captured_at, request_delay=0)
    manifest_path = snapshot / "supplemental" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["providers"]["arxiv"].update(
        failed_requests=1, request_errors=["HTTP 503"],
    )
    manifest["providers"]["eric"].update(
        raw_records=0, records_after_provider_dedupe=0,
    )
    manifest_path.write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n")
    combined_path = snapshot / "combined_manifest.json"
    combined = json.loads(combined_path.read_text())
    combined["supplemental_manifest_sha256"] = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    combined_path.write_text(json.dumps(combined, sort_keys=True, indent=2) + "\n")
    profile = tmp_path / "profile.toml"
    profile.write_text('target_reading_minutes=1\nlocation="test"\n\n[interests]\nrobotics=3\n')
    output = tmp_path / "kaagu.epub"
    assert kaagu_main(["replay", "--snapshot", str(snapshot), "--profile", str(profile),
                       "--output", str(output)]) == 0
    result = json.loads(capsys.readouterr().out)

    health = result.get("collection_health")
    assert health is not None
    assert health["status"] == "degraded"
    assert health["providers"]["arxiv"]["status"] == "failed"
    assert health["providers"]["arxiv"]["request_errors"] == ["HTTP 503"]
    assert health["providers"]["eric"]["status"] == "empty"
    assert "eric returned no records" in health["warnings"]


def test_live_build_fails_before_fetch_when_snapshot_path_already_exists(
    tmp_path, monkeypatch, capsys,
):
    _kagi_transport(monkeypatch)
    snapshot = tmp_path / "snapshot"
    kagi.capture_snapshot(("tech",), snapshot, history={"schema": 1, "stories": {}})
    manifest_before = (snapshot / "manifest.json").read_bytes()

    def no_network(*args, **kwargs):
        raise AssertionError("existing snapshot must be rejected before another collection")

    monkeypatch.setattr(kagi.httpx, "Client", no_network)
    profile = tmp_path / "profile.toml"
    profile.write_text('target_reading_minutes=1\nlocation="test"\n\n[interests]\ntechnology=1\n')
    output = tmp_path / "current" / "kaagu.epub"

    assert kaagu_main([
        "build", "--profile", str(profile), "--category", "tech",
        "--snapshot", str(snapshot), "--output", str(output),
    ]) == 1
    assert "snapshot destination already exists" in capsys.readouterr().err
    assert (snapshot / "manifest.json").read_bytes() == manifest_before
    assert not output.exists()


def test_live_build_reads_and_writes_explicit_history(tmp_path, monkeypatch, capsys):
    _kagi_transport(monkeypatch)
    prior = tmp_path / "prior" / "history.json"
    prior.parent.mkdir()
    prior.write_text('{"schema": 1, "stories": {}}\n', encoding="utf-8")
    original = prior.read_bytes()
    profile = tmp_path / "profile.toml"
    profile.write_text('target_reading_minutes=1\nlocation="Prishtina"\n\n[interests]\nrobotics=3\n')
    output = tmp_path / "current" / "kaagu.epub"

    assert kaagu_main([
        "build", "--profile", str(profile), "--category", "tech", "--history", str(prior),
        "--output", str(output),
    ]) == 0
    report = json.loads(capsys.readouterr().out)

    assert prior.read_bytes() != original
    assert Path(report["history_path"]) == prior
    assert not (output.parent / "history.json").exists()
    assert Path(report["history_path"]).is_file()


@pytest.fixture
def delivered_edition(tmp_path, monkeypatch, capsys):
    """Synthetic captured publication; no Kagi or publisher text in fixtures."""
    _kagi_transport(monkeypatch, technical_details=(
        "The robotic controller was tested in 20 trials and reduced tracking error by 15 percent.",
    ))
    _mock_supplemental_capture(monkeypatch, datetime(2026, 10, 9, 8, tzinfo=UTC))
    from ereader_digest.kaagu import cli
    capture = supplemental.capture_supplemental_snapshot
    monkeypatch.setattr(cli, "capture_supplemental_snapshot",
                        lambda path, **kwargs: capture(path, request_delay=0, **kwargs))
    profile = tmp_path / "profile.toml"
    profile.write_text('target_reading_minutes=11\nlocation="Prishtina"\n\n[interests]\nrobotics=3\nprosthetic=3\n')
    epub = tmp_path / "day" / "kaagu.epub"
    assert kaagu_main(["build", "--profile", str(profile), "--category", "tech",
                       "--supplemental", "--output", str(epub)]) == 0
    capsys.readouterr()
    return epub, profile


@pytest.mark.parametrize("relative", [False, True])
def test_explicit_history_is_reused_following_day(tmp_path, monkeypatch, capsys, relative):
    _kagi_transport(monkeypatch, technical_details=(
        "The robotics actuator uses a closed-loop torque controller running at 500 Hz.",
        "In 20 experiments, the mechanism reduced energy consumption by 15 percent.",
    ))
    monkeypatch.chdir(tmp_path)
    profile = tmp_path / "profile.toml"
    profile.write_text('target_reading_minutes=1\nlocation="Prishtina"\n\n[interests]\nrobotics=3\n')
    shared = Path("shared/history.json") if relative else tmp_path / "shared/history.json"
    from ereader_digest.kaagu import cli
    compose = cli.compose_corpus
    for day_index, day in enumerate(["one", "two"], start=9):
        monkeypatch.setattr(cli, "compose_corpus", lambda *args, **kwargs: compose(
            *args, now=datetime(2026, 10, day_index, 8, tzinfo=UTC)))
        output = tmp_path / day / "kaagu.epub"
        assert kaagu_main(["build", "--profile", str(profile), "--category", "tech",
                           "--history", str(shared), "--output", str(output)]) == 0
        capsys.readouterr()
    first = json.loads((tmp_path / "one/snapshot/history-input.json").read_text())
    second = json.loads((tmp_path / "two/snapshot/history-input.json").read_text())
    assert not first["stories"]
    assert second["stories"]
    assert not (tmp_path / "two/history.json").exists()
    diagnostics = json.loads((tmp_path / "two/diagnostics.json").read_text())
    assert any(d["continuity"] == "unchanged" for d in diagnostics["decisions"])
    assert len(json.loads(shared.read_text())["publications"]) == 2


def test_failed_publication_does_not_advance_history(tmp_path, monkeypatch, capsys):
    from ereader_digest.kaagu import cli
    _kagi_transport(monkeypatch)
    profile = tmp_path / "profile.toml"
    profile.write_text('target_reading_minutes=1\nlocation="Prishtina"\n\n[interests]\nrobotics=3\n')
    history = tmp_path / "shared.json"
    history.write_text('{"schema":1,"stories":{}}')
    before = history.read_bytes()
    def fail(*args, **kwargs):
        raise ValueError("EPUB validation failed")
    monkeypatch.setattr(cli, "build_epub", fail)
    assert kaagu_main(["build", "--profile", str(profile), "--category", "tech",
                       "--history", str(history), "--output", str(tmp_path / "day/kaagu.epub")]) == 1
    assert history.read_bytes() == before
    assert not list(tmp_path.glob("shared.json.bak-*"))


def test_replay_is_not_registration(delivered_edition, tmp_path, capsys):
    epub, profile = delivered_edition
    history = epub.parent / "history.json"
    before = history.read_bytes()
    assert kaagu_main(["replay", "--snapshot", str(epub.parent / "snapshot"),
                       "--profile", str(profile), "--output", str(tmp_path / "review/kaagu.epub")]) == 0
    capsys.readouterr()
    assert history.read_bytes() == before
    assert not (tmp_path / "review/history.json").exists()


def test_explicit_registration_preview_and_idempotence(delivered_edition, tmp_path, capsys):
    epub, _ = delivered_edition
    history = tmp_path / "shared/history.json"
    date = json.loads((epub.parent / "diagnostics.json").read_text())["freshness"]["edition_date"]
    args = ["register-publication", "--edition", str(epub), "--date", date, "--history", str(history)]
    original_epub = epub.read_bytes()
    assert kaagu_main(args + ["--dry-run"]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["status"] == "preview"
    assert not history.exists()
    assert kaagu_main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "registered"
    assert Path(result["history_path"]) == history
    registered = history.read_bytes()
    assert kaagu_main(args) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "already_registered"
    assert history.read_bytes() == registered
    assert epub.read_bytes() == original_epub
    state = json.loads(registered)
    assert len(state["publications"]) == 1
    assert state["stories"]


@pytest.mark.parametrize("problem", ["wrong_date", "missing_reports", "unknown_story", "corrupt_history", "unrelated_history"])
def test_registration_refuses_invalid_evidence(delivered_edition, tmp_path, capsys, problem):
    epub, _ = delivered_edition
    history = tmp_path / "shared.json"
    diagnostics = epub.parent / "diagnostics.json"
    d = json.loads(diagnostics.read_text())
    date = d["freshness"]["edition_date"]
    if problem == "wrong_date":
        date = "2000-01-01"
    elif problem == "missing_reports":
        diagnostics.unlink()
    elif problem == "unknown_story":
        d["selected"][0]["story_id"] = "fabricated"
        diagnostics.write_text(json.dumps(d))
    elif problem == "corrupt_history":
        history.write_text("broken JSON")
    else:
        history.write_text('{"some_other_application":true}')
    before = history.read_bytes() if history.exists() else None
    assert kaagu_main(["register-publication", "--edition", str(epub), "--date", date,
                       "--history", str(history)]) == 1
    assert (history.read_bytes() if history.exists() else None) == before


def test_registration_detects_conflicting_receipt(delivered_edition, tmp_path):
    from ereader_digest.kaagu.publication_history import register_publication
    epub, _ = delivered_edition
    history = tmp_path / "shared.json"
    date = json.loads((epub.parent / "diagnostics.json").read_text())["freshness"]["edition_date"]
    register_publication(epub, history, date)
    report = epub.parent / "presentation.json"
    report.write_text(report.read_text() + "\n")
    before = history.read_bytes()
    with pytest.raises(ValueError, match="conflict"):
        register_publication(epub, history, date)
    assert history.read_bytes() == before


def test_missing_history_warning_distinguishes_existing_workflow(tmp_path):
    from ereader_digest.kaagu.publication_history import history_warning
    history = tmp_path / "history.json"
    output = tmp_path / "2026-10-11/kaagu.epub"
    assert "first" in history_warning(history, output).lower()
    old = tmp_path / "2026-10-10"
    old.mkdir()
    (old / "diagnostics.json").write_text('{}')
    assert "existing publication" in history_warning(history, output).lower()
    history.write_text('{"schema":1,"stories":{}}')
    assert "empty" in history_warning(history, output).lower()
    history.write_text('{"schema":1,"stories":{"invalid":{}}}')
    with pytest.raises(ValueError):
        history_warning(history, output)


def test_atomic_history_write_preserves_backup_and_rejects_stale_state(tmp_path):
    from ereader_digest.kaagu.publication_history import read_history, save_history
    path = tmp_path / "history.json"
    empty = {"schema": 1, "stories": {}}
    save_history(path, empty, expected=empty)
    initial = path.read_bytes()
    next_state = {**empty, "publications": {}}
    save_history(path, next_state, expected=empty)
    assert any(p.read_bytes() == initial for p in tmp_path.glob("history.json.bak-*"))
    with pytest.raises(ValueError, match="changed"):
        save_history(path, empty, expected=empty)
    assert read_history(path) == next_state


def test_three_unchanged_preprints_are_suppressed_after_recording_publication(tmp_path):
    from ereader_digest.kaagu.publication_history import save_history, read_history
    from ereader_digest.kaagu.adapter import KagiCorpus
    at = datetime(2026, 10, 9, 8, tzinfo=UTC)
    raw = '<feed xmlns="http://www.w3.org/2005/Atom">' + ''.join(
        f'<entry><id>https://arxiv.org/abs/2610.0000{i}</id><title>Robot control experiment {i}</title>'
        f'<summary>We evaluate robotics control mechanism {i} in 20 experiments. '
        'The actuator controller reduces collisions by 15 percent.</summary>'
        '<published>2026-10-05T00:00:00Z</published><updated>2026-10-05T00:00:00Z</updated>'
        '<category term="cs.RO"/></entry>' for i in range(3)) + '</feed>'
    stories = supplemental.normalize_arxiv_records(raw.encode(), "robotics", at)
    corpus = KagiCorpus("synthetic-day", at, (("robotics", "Robotics"),), stories, tmp_path)
    profile = ReaderProfile(target_reading_minutes=11, maximum_reading_minutes=12,
                            location="test", interests={"robotics": 3})
    first = compose_corpus(corpus, profile, "test", now=at)
    assert len(first.edition.items) == 3
    path = tmp_path / "history.json"
    save_history(path, first.history, expected={"schema": 1, "stories": {}})
    later = replace(corpus, stories=supplemental.normalize_arxiv_records(
        raw.encode(), "robotics", datetime(2026, 10, 10, 8, tzinfo=UTC)))
    second = compose_corpus(later, profile, "test", read_history(path),
                            now=datetime(2026, 10, 10, 8, tzinfo=UTC))
    assert not second.edition.items
    assert {d["continuity"] for d in second.decisions} == {"unchanged"}
    assert {d["status"] for d in second.decisions} == {"suppressed"}


def test_legacy_history_import_preserves_existing_records(delivered_edition, tmp_path):
    from ereader_digest.kaagu.publication_history import register_publication, read_history
    epub, _ = delivered_edition
    legacy = epub.parent / "history.json"
    current = read_history(legacy)
    old_row = next(iter(current["stories"].values()))
    extra = {**old_row, "title": "Earlier known publication", "published_in": "2026-09-01T08:00:00+00:00"}
    seed = tmp_path / "legacy.json"
    seed.write_text(json.dumps({"schema": 1, "stories": {"prior-known": extra}}))
    date = json.loads((epub.parent / "diagnostics.json").read_text())["freshness"]["edition_date"]
    canonical = tmp_path / "shared.json"
    register_publication(epub, canonical, date, prior_history=seed)
    assert read_history(canonical)["stories"]["prior-known"] == extra
    assert seed.read_text() == json.dumps({"schema": 1, "stories": {"prior-known": extra}})


def test_reference_lock_checksum_is_required_when_supplied(delivered_edition, tmp_path):
    from ereader_digest.kaagu.publication_history import register_publication
    epub, _ = delivered_edition
    d = json.loads((epub.parent / "diagnostics.json").read_text())
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps({"edition_id": d["edition_id"],
        "issue_date": d["freshness"]["edition_date"],
        "reference_artifacts": {"epub": {"sha256": "wrong"}}}))
    canonical = tmp_path / "shared.json"
    with pytest.raises(ValueError, match="checksum"):
        register_publication(epub, canonical, d["freshness"]["edition_date"], reference_lock=lock)
    assert not canonical.exists()


def test_corrupt_live_history_is_rejected_before_capture(tmp_path, monkeypatch, capsys):
    from ereader_digest.kaagu import cli
    history = tmp_path / "history.json"
    history.write_text('{"not":"history"}')
    def must_not_capture(*args, **kwargs):
        raise AssertionError("must validate history before acquisition")
    monkeypatch.setattr(cli, "capture_snapshot", must_not_capture)
    assert kaagu_main(["build", "--profile", "unused.toml", "--category", "tech",
                       "--history", str(history), "--output", str(tmp_path / "day/kaagu.epub")]) == 1
    assert "invalid Ka’agu history" in capsys.readouterr().err
    assert history.read_text() == '{"not":"history"}'


def test_registration_rejects_undelivered_component_identity(delivered_edition, tmp_path):
    from ereader_digest.kaagu.publication_history import register_publication
    epub, _ = delivered_edition
    diagnostic_path, report_path = epub.parent / "diagnostics.json", epub.parent / "presentation.json"
    diagnostic, report = json.loads(diagnostic_path.read_text()), json.loads(report_path.read_text())
    assert len(diagnostic["selected"]) >= 2
    wrong = diagnostic["selected"][1]["story_id"]
    diagnostic["selected"][0]["constituent_story_ids"] = [wrong]
    report["selected_stories"][0]["constituent_story_ids"] = [wrong]
    diagnostic_path.write_text(json.dumps(diagnostic))
    report_path.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="component"):
        register_publication(epub, tmp_path / "shared.json", diagnostic["freshness"]["edition_date"])
    assert not (tmp_path / "shared.json").exists()


@pytest.mark.parametrize("different_content", [False, True])
def test_registration_never_regresses_newer_same_day_state(delivered_edition, tmp_path, different_content):
    from datetime import timedelta
    from ereader_digest.kaagu.publication_history import register_publication, read_history
    epub, _ = delivered_edition
    existing = read_history(epub.parent / "history.json")
    story_id, row = next(iter(existing["stories"].items()))
    later = {**row, "published_in": (datetime.fromisoformat(row["published_in"]) + timedelta(hours=1)).isoformat()}
    if different_content:
        later["block_signatures"] = ["different-material-version"]
    canonical = tmp_path / "shared.json"
    canonical.write_text(json.dumps({"schema": 1, "stories": {story_id: later}}))
    before = canonical.read_bytes()
    date = json.loads((epub.parent / "diagnostics.json").read_text())["freshness"]["edition_date"]
    if different_content:
        with pytest.raises(ValueError, match="newer"):
            register_publication(epub, canonical, date)
        assert canonical.read_bytes() == before
    else:
        register_publication(epub, canonical, date)
        assert read_history(canonical)["stories"][story_id] == later
