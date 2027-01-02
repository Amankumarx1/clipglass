import json
import re
import xml.etree.ElementTree as ET
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def _extract_json_ld(html: str) -> list[dict]:
    blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    return [json.loads(b) for b in blocks]


def test_robots_txt_and_sitemap_xml():
    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    assert "text/plain" in robots.headers.get("content-type", "")
    assert "s-maxage=86400" in robots.headers.get("cache-control", "")
    assert "Disallow: /api/" in robots.text
    assert "Disallow: /jobs/" in robots.text
    assert "Disallow: /auto-clip/edit/" in robots.text
    assert "Sitemap:" in robots.text and "/sitemap.xml" in robots.text

    sitemap = client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert "application/xml" in sitemap.headers.get("content-type", "")
    assert "s-maxage=86400" in sitemap.headers.get("cache-control", "")
    root = ET.fromstring(sitemap.text)
    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    locs = [el.text for el in root.findall("sm:url/sm:loc", ns)]
    assert len(locs) == 10
    assert all(not u.endswith(("/studio", "/trimmer", "/jobs", "/recent", "/settings", "/design")) for u in locs)
    assert any(u.endswith("/audio-studio") for u in locs)
    assert any(u.endswith("/video-trimmer") for u in locs)


def test_indexable_pages_have_complete_seo_tags():
    routes = [
        ("/", "/"),
        ("/downloader", "/downloader"),
        ("/audio-studio", "/audio-studio"),
        ("/studio", "/audio-studio"),
        ("/video-trimmer", "/video-trimmer"),
        ("/trimmer", "/video-trimmer"),
        ("/auto-clip", "/auto-clip"),
        ("/how-it-works", "/how-it-works"),
        ("/faq", "/faq"),
        ("/terms", "/terms"),
        ("/privacy", "/privacy"),
        ("/copyright", "/copyright"),
    ]
    for route, canonical_suffix in routes:
        res = client.get(route)
        assert res.status_code == 200, f"{route} returned {res.status_code}"
        html = res.text
        assert '<meta name="description"' in html, f"missing description on {route}"
        assert 'property="og:title"' in html, f"missing og:title on {route}"
        assert 'property="og:image"' in html and "/static/img/og-image.png" in html
        assert 'name="twitter:card" content="summary_large_image"' in html
        assert 'rel="manifest" href="/static/site.webmanifest"' in html
        m = re.search(r'<link rel="canonical" href="([^"]+)"', html)
        assert m, f"missing canonical on {route}"
        assert m.group(1).endswith(canonical_suffix), f"{route} canonical {m.group(1)} != *{canonical_suffix}"
        title_m = re.search(r"<title>(.*?)</title>", html, re.S)
        og_title_m = re.search(r'property="og:title" content="([^"]+)"', html)
        assert title_m and og_title_m
        assert title_m.group(1).strip() == og_title_m.group(1).strip() or "&amp;" in title_m.group(1) or "&amp;" in og_title_m.group(1)
        schemas = _extract_json_ld(html)
        assert len(schemas) >= 1, f"missing JSON-LD on {route}"

    faq_schemas = _extract_json_ld(client.get("/faq").text)
    assert any(s.get("@type") == "FAQPage" for s in faq_schemas)

    how_schemas = _extract_json_ld(client.get("/how-it-works").text)
    assert any(s.get("@type") == "HowTo" for s in how_schemas)


def test_utility_pages_are_noindex():
    for route in ("/jobs", "/jobs/CLG-1234", "/recent", "/settings", "/design", "/auto-clip/editor"):
        res = client.get(route)
        assert res.status_code == 200
        assert 'name="robots" content="noindex' in res.text, f"{route} missing noindex"
        assert 'application/ld+json' not in res.text, f"{route} should not emit JSON-LD"

    res_404 = client.get("/404")
    assert res_404.status_code == 404
    assert 'name="robots" content="noindex, nofollow"' in res_404.text


def test_og_image_and_manifest_served():
    img = client.get("/static/img/og-image.png")
    assert img.status_code == 200
    assert "image/png" in img.headers.get("content-type", "")
    assert len(img.content) < 300_000

    manifest = client.get("/static/site.webmanifest")
    assert manifest.status_code == 200
    data = json.loads(manifest.text)
    assert data["short_name"] == "ClipGlass"


def test_mobile_first_landing_does_not_block_paint():
    html = client.get("/").text
    assert "<noscript><style>#intro" in html
    assert "isMobileViewport = matchMedia('(max-width:1023px)').matches" in html
    assert '<script defer src="https://cdnjs.cloudflare.com/ajax/libs/three.js' not in html
    assert "href: '/audio-studio'" in html
    assert "href: '/studio'" not in html
