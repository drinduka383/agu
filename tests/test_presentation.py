from dataclasses import replace
from pathlib import Path

from lxml import html

from ereader_digest.extract import clean_to_xhtml
from ereader_digest.presentation import morning_item
from test_epub import sample_item


def present(raw: str):
    item = replace(sample_item(), body_xhtml=clean_to_xhtml(raw, "https://example.test/story"))
    return item, html.fragment_fromstring(morning_item(item).body_xhtml, create_parent="div")


def test_long_and_dense_emphasis_is_normalized_without_erasing_short_emphasis():
    long = " ".join(f"word{i}" for i in range(30))
    dense = " ".join(f"<em>word{i}</em>" for i in range(30))
    original, body = present(f'<h2><strong>{long}</strong></h2><p><strong><em>{long}</em></strong></p>'
                             f'<p>{dense} normal prose</p><p>This must <em>not</em> remove <strong>meaningful emphasis</strong>.</p>')
    assert body.find("h3/strong") is not None
    assert body.findall("p")[0].text == long
    assert not body.findall("p")[1].findall("em")
    assert body.findall("p")[2].find("em").text == "not"
    assert body.findall("p")[2].find("strong").text == "meaningful emphasis"
    assert " ".join(body.text_content().split()) == " ".join(html.fromstring('<div>'+original.body_xhtml+'</div>').text_content().split())


def test_real_intro_is_plain_but_heading_and_small_emphasis_survive():
    long = " ".join(["Earlier this year a small computer needed a faster boot screen."] * 4)
    _, body = present(f'<p><strong><em>{long}</em></strong></p><h2>The little language</h2><p>Configure <strong>config.txt</strong> carefully.</p>')
    assert body.findall("p")[0].find("strong") is None and body.findall("p")[0].find("em") is None
    assert body.find("h3").text == "The little language"
    assert body.findall("p")[1].find("strong").text == "config.txt"


def test_code_omission_keeps_one_note_and_does_not_mutate_extracted_content():
    raw = (Path(__file__).parent/'fixtures/raspberry-pi.html').read_text(encoding="utf-8")
    original, body = present(raw + '<figure><pre><code>first()</code></pre><pre><code>second()</code></pre><figcaption>Listing</figcaption></figure>')
    assert '<pre><code>' in original.body_xhtml
    assert not body.findall('.//pre') and not body.findall('.//figure')
    assert len(body.findall('.//p[@class="code-note"]')) == 1
    assert 'This article includes a code example in the original source.' in body.text_content()
    assert 'The following code' not in body.text_content() and 'mled' not in body.text_content()
    assert [n.text for n in body.findall('.//p/code')] == ['sudo raspi-config', 'sudo apt update', 'sudo apt full-upgrade']
    _, mixed = present('<figure><p>Keep this explanation with the quotation.</p><pre><code>details()</code></pre><figcaption>Discussion excerpt</figcaption></figure>')
    assert 'Keep this explanation with the quotation.' in mixed.text_content()
    assert not mixed.findall('.//pre')


def test_prose_links_are_quiet_and_useful_registration_and_contact_links_remain():
    _, body = present('<h2><a href="/language">The little language</a><a href="#language">¶</a></h2>'
                      '<p>Use <a href="/reference">the named reference</a> and find details <a href="/docs">here</a>.</p>'
                      '<p>The <a href="/previous">previous</a> result still matters.</p>'
                      '<p><a href="#top">Back to top</a></p>'
                      '<p>RSVP using <a href="/register">this form</a>; contact <a href="mailto:editor@example.test">editor@example.test</a>.</p>')
    assert body.find('h3').text == 'The little language' and body.find('h3/a') is None
    assert 'the named reference' in body.text_content() and 'in the original source' in body.text_content()
    assert 'previous result' in body.text_content() and 'Back to top' not in body.text_content()
    assert [a.get('href') for a in body.findall('.//a')] == ['https://example.test/register', 'mailto:editor@example.test']


def test_trailing_website_invitation_is_removed_without_deleting_article_prose():
    _, body = present('<p>The programme will explore the Moon. For additional information on the missions, visit:</p>'
                      '<p><a href="https://example.test/mission">https://example.test/mission</a></p>')
    assert body.text_content().strip() == 'The programme will explore the Moon.'


def test_lists_flatten_into_newspaper_prose_while_preserving_bold():
    raw = (
        '<p>Key developments:</p>'
        '<ul>'
        '<li><strong>Open labs:</strong> Hardware for robotics and EMG sensors.</li>'
        '<li><strong>Grants:</strong> Additional funding for applied engineering.</li>'
        '</ul>'
        '<ol>'
        '<li>First panelist</li><li>Second panelist</li><li>Third panelist</li>'
        '</ol>'
    )
    _, body = present(raw)
    assert not body.findall('.//ul')
    assert not body.findall('.//ol')
    assert [el.text for el in body.findall('.//strong')] == ['Open labs:', 'Grants:']
    paragraphs = [p.text_content().strip() for p in body.findall('p')]
    assert 'First panelist; Second panelist; Third panelist.' in paragraphs


def test_leading_and_trailing_br_tags_are_stripped():
    _, body = present('<br/><br/><p>Clean newspaper opening paragraph.</p><br/>')
    assert [child.tag for child in body] == ['p']
    assert body[0].text == 'Clean newspaper opening paragraph.'


def test_prose_typography_normalizes_spacing_spans_nested_emphasis_and_punctuation():
    raw = (
        '<p>KEDS ka njoftuar më 01.12.2026\xa0 se konsumi u rrit për 24 % krahasuar me vitin paraprak. </p>'
        '<p><span>“ Ndërkaq , në kohë piku ( 1348MW ) arriti nivel të lartë . ” </span></p>'
        '<p>William Gibson’s novel <em><em>Neuromancer </em></em>gave us cyberspace.</p>'
        '<p><strong>“</strong>Somewhere around junior year, <code>a  +  b</code> worked.</p>'
        '<p>„Hallo“ und guten Morgen.</p>'
    )
    _, body = present(raw)
    assert not body.findall('.//span')
    paragraphs = body.findall('p')
    assert paragraphs[0].text == 'KEDS ka njoftuar më 01.12.2026 se konsumi u rrit për 24% krahasuar me vitin paraprak.'
    assert paragraphs[1].text == '“Ndërkaq, në kohë piku (1348MW) arriti nivel të lartë.”'
    ems = paragraphs[2].findall('.//em')
    assert len(ems) == 1 and ems[0].text == 'Neuromancer'
    assert paragraphs[2].text_content() == 'William Gibson’s novel Neuromancer gave us cyberspace.'
    assert not paragraphs[3].findall('.//strong')
    assert paragraphs[3].text.startswith('“Somewhere')
    assert paragraphs[3].find('code').text == 'a  +  b'
    assert paragraphs[4].text == '„Hallo“ und guten Morgen.'


def test_duplicate_leading_headline_from_extracted_page_is_removed():
    item = replace(
        sample_item(),
        title="Parents’ DNA Helps Detect Disease in Embryos",
        body_xhtml="<h3>Parents’ DNA Helps Detect Disease in Embryos</h3><p>First paragraph.</p>",
    )
    presented = morning_item(item)
    assert "<h3>" not in presented.body_xhtml
    assert "<p>First paragraph.</p>" in presented.body_xhtml
