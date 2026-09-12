import asyncio
from dataclasses import replace
from io import BytesIO

import httpx
import pytest
from PIL import Image

from ereader_digest import images
from ereader_digest.images import embed_article_images, prepare_image, select_feed_image, select_image
from ereader_digest.models import ArticleImage, FeedConfig
from test_epub import _publication, sample_item


def image_bytes(format='JPEG', size=(640, 480), **options):
    output = BytesIO()
    with Image.new('RGB', size, '#537a91') as image:
        image.save(output, format=format, **options)
    return output.getvalue()


def candidate(url='https://example.test/photo.jpg'):
    return ArticleImage(url, 'A relevant photograph of the device.', 'The device during its test. Credit: Example.')


def test_explicit_feed_image_is_selected_with_caption_and_credit():
    entry = {
        'media_content': [
            {'url': 'https://example.test/logo.png', 'type': 'image/png', 'width': '800', 'height': '600'},
            {'url': 'https://example.test/lead.jpg', 'type': 'image/jpeg', 'width': '1200', 'height': '800'},
        ],
        'media_title': {'value': 'The device during its test'},
        'media_description': {'value': 'A relevant photograph of the device.'},
        'media_credit': [{'content': 'Example Photographer'}],
    }
    selected = select_feed_image(entry, 'https://example.test/story', 'https://example.test/feed')
    assert selected.source_url == 'https://example.test/lead.jpg'
    assert selected.alt == 'The device during its test'
    assert selected.caption == 'A relevant photograph of the device.\nCredit: Example Photographer'


def test_page_metadata_precedes_card_and_content_images_with_deterministic_fallback():
    raw = '''<head>
    <meta property="og:image" content="https://example.test/og.jpg"/>
    <meta property="og:image:alt" content="Open Graph photograph"/>
    <meta name="twitter:image" content="https://example.test/card.jpg"/>
    </head><article><figure><img src="/lead.jpg"/><figcaption>A meaningful lead photograph of the device.</figcaption></figure></article>'''
    selected = select_image(raw, 'https://example.test/story', 'https://example.test/feed')
    assert selected.source_url == 'https://example.test/og.jpg'
    assert selected.alt == selected.caption == 'Open Graph photograph'

    tiny_og = raw.replace(
        '<meta property="og:image:alt" content="Open Graph photograph"/>',
        '<meta property="og:image:width" content="32"/><meta property="og:image:height" content="32"/>',
    )
    assert select_image(tiny_og, 'https://example.test/story', 'https://example.test/feed').source_url == 'https://example.test/card.jpg'


def test_selects_one_captioned_lead_and_repairs_sibling_caption_association():
    raw = '<figure><img src="/logo.png" width="600" height="400" alt="The logo of the organisation"/></figure>'
    raw += '<div><figure><a href="/photo.jpg"><img src="/photo.jpg" width="1024" height="768" alt=""/></a></figure>'
    raw += '<figcaption><div>The device during its test.</div><div>Credit: Example.</div></figcaption></div>'
    raw += '<figure><img src="/another.jpg"/><figcaption>A second photograph of the device.</figcaption></figure>'
    selected = select_image(raw, 'https://www.example.test/story', 'https://www.example.test/feed')
    assert selected.source_url == 'https://www.example.test/photo.jpg'
    assert selected.alt == 'The device during its test.'
    assert selected.caption == 'The device during its test.\nCredit: Example.'

def test_accepts_sibling_publisher_image_host_and_rejects_unrelated_host():
    article = "https://www.example.test/story"
    feed = "https://feeds.example.test/rss"

    good = """
    <meta property="og:image"
          content="https://images.example.test/photo.jpg">
    """
    selected = select_image(good, article, feed)
    assert selected is not None
    assert selected.source_url == "https://images.example.test/photo.jpg"

    bad = """
    <meta property="og:image"
          content="https://cdn.unrelated.test/photo.jpg">
    """
    assert select_image(bad, article, feed) is None


def test_explicitly_trusted_external_image_host_is_narrowly_accepted():
    article = "https://openai.com/story"
    feed = "https://openai.com/feed"
    trusted = ("images.ctfassets.net",)

    allowed = '<meta property="og:image" content="https://images.ctfassets.net/photo.jpg">'
    selected = select_image(allowed, article, feed, trusted)
    assert selected is not None
    assert selected.source_url == "https://images.ctfassets.net/photo.jpg"

    subdomain = '<meta property="og:image" content="https://resize.images.ctfassets.net/photo.jpg">'
    assert select_image(subdomain, article, feed, trusted) is not None

    attacker = '<meta property="og:image" content="https://images.ctfassets.net.attacker.example/photo.jpg">'
    assert select_image(attacker, article, feed, trusted) is None

@pytest.mark.parametrize('raw', [
    '<figure><img src="https://outside.test/photo.jpg"/><figcaption>A relevant photograph of the device.</figcaption></figure>',
    '<figure><img src="http://example.test/photo.jpg"/><figcaption>A relevant photograph of the device.</figcaption></figure>',
    '<figure><img src="https://example.test:8443/photo.jpg"/><figcaption>A relevant photograph of the device.</figcaption></figure>',
    '<figure><img src="https://user:pass@example.test/photo.jpg"/><figcaption>A relevant photograph of the device.</figcaption></figure>',
    '<figure><img src="https://example.test.evil.test/photo.jpg"/><figcaption>A relevant photograph of the device.</figcaption></figure>',
    '<figure><img src="data:image/png;base64,AAAA"/><figcaption>A relevant photograph of the device.</figcaption></figure>',
    '<figure><img src="/pixel.png" width="1" height="1"/><figcaption>A relevant photograph of the device.</figcaption></figure>',
    '<nav><figure><img src="/photo.jpg"/><figcaption>A relevant photograph of the device.</figcaption></figure></nav>',
    '<div style="display: none"><figure><img src="/photo.jpg"/><figcaption>A relevant photograph of the device.</figcaption></figure></div>',
    '<figure><img src="/photo.jpg"/><figcaption>Photo</figcaption></figure>',
    '<figure><img src="/photo.jpg"/><img src="/second.jpg"/><figcaption>A gallery with an ambiguous caption.</figcaption></figure>',
    ('<p>' + 'Substantive prose ' * 20 + '</p>') * 4 + '<figure><img src="/photo.jpg"/><figcaption>A late photograph in the article.</figcaption></figure>',
])
def test_rejects_decorative_ambiguous_late_or_unapproved_images(raw):
    assert select_image(raw, 'https://example.test/story', 'https://example.test/feed') is None


def test_decode_resize_orientation_and_metadata_removal():
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = 'Synthetic metadata that must not ship'
    result = prepare_image(candidate(), image_bytes(size=(2400, 1600), exif=exif), 'image/jpeg')
    assert (result.width, result.height) == (800, 1200)
    assert len(result.data) <= images.MAX_PACKAGED_BYTES
    with Image.open(BytesIO(result.data)) as image:
        assert image.format == 'JPEG' and not image.getexif()
    assert 'Synthetic metadata' not in result.data.decode('latin1')


@pytest.mark.parametrize('data,mime', [
    (b'not an image', 'image/jpeg'),
    (image_bytes()[:300], 'image/jpeg'),
    (image_bytes(), 'text/html'),
    (image_bytes(), 'image/png'),
    (image_bytes(size=(100, 100)), 'image/jpeg'),
    (image_bytes(size=(1200, 240)), 'image/jpeg'),
])
def test_rejects_corrupt_mismatched_small_or_banner_images(data, mime):
    with pytest.raises((ValueError, OSError)):
        prepare_image(candidate(), data, mime)


def test_pixel_download_and_packaged_byte_caps(monkeypatch):
    data = image_bytes()
    monkeypatch.setattr(images, 'MAX_PIXELS', 100_000)
    with pytest.raises(ValueError, match='dimensions'):
        prepare_image(candidate(), data, 'image/jpeg')
    monkeypatch.setattr(images, 'MAX_PIXELS', 8_000_000)
    monkeypatch.setattr(images, 'MAX_DOWNLOAD_BYTES', 1)
    with pytest.raises(ValueError, match='download size'):
        prepare_image(candidate(), data, 'image/jpeg')
    monkeypatch.setattr(images, 'MAX_DOWNLOAD_BYTES', 2_000_000)
    monkeypatch.setattr(images, 'MAX_PACKAGED_BYTES', 1)
    with pytest.raises(ValueError, match='package size'):
        prepare_image(candidate(), data, 'image/jpeg')


def test_png_alpha_is_preserved_and_animation_is_rejected():
    output = BytesIO()
    with Image.new('RGBA', (640, 480), (20, 30, 40, 0)) as image:
        image.save(output, format='PNG')
    result = prepare_image(candidate(), output.getvalue(), 'image/png')
    with Image.open(BytesIO(result.data)) as image:
        assert image.getpixel((0, 0))[3] == 0
    output = BytesIO()
    with Image.new('RGB', (640, 480), 'red') as first, Image.new('RGB', (640, 480), 'blue') as second:
        first.save(output, format='PNG', save_all=True, append_images=[second])
    with pytest.raises(ValueError):
        prepare_image(candidate(), output.getvalue(), 'image/png')


def test_fetch_failure_redirects_and_duplicates_do_not_break_the_edition(tmp_path, monkeypatch):
    requests = []
    def response(request):
        requests.append(request.url.path)
        if request.url.path == '/redirect.jpg':
            return httpx.Response(302, headers={'location': 'https://outside.test/image.jpg'})
        if request.url.path == '/huge.jpg':
            return httpx.Response(200, headers={'content-type':'image/jpeg', 'content-length':'999999999'})
        if request.url.path == '/corrupt.jpg':
            return httpx.Response(200, content=b'not an image', headers={'content-type':'image/jpeg'})
        if request.url.path == '/timeout.jpg':
            raise httpx.ReadTimeout('synthetic timeout')
        return httpx.Response(200, content=image_bytes(), headers={'content-type':'image/jpeg'})
    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kwargs: real_client(transport=httpx.MockTransport(response), **kwargs))
    items = tuple(replace(sample_item(), key=str(i)*64, image=candidate('https://example.test/'+name))
                  for i,name in enumerate(['photo.jpg','photo.jpg','same-bytes.jpg','redirect.jpg','huge.jpg','corrupt.jpg','timeout.jpg']))
    feeds = {'source':FeedConfig('source','Source','https://example.test/feed')}
    result = asyncio.run(embed_article_images(items, feeds, _publication(tmp_path)))
    assert result[0].image.data
    assert all(item.image is None for item in result[1:])
    assert all(item.body_xhtml == items[i].body_xhtml for i,item in enumerate(result))
    assert requests == ['/photo.jpg','/same-bytes.jpg','/redirect.jpg','/huge.jpg','/corrupt.jpg','/timeout.jpg']
