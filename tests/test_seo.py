"""The website tells search engines what they need."""

from __future__ import annotations

import json
from pathlib import Path
import re
from xml.etree import ElementTree

SITE = Path(__file__).parent.parent / "custom_components" / "gastpagina" / "site"
BASE = "https://hetzeemonster.be/"


def test_sitemap_lists_each_page_by_its_canonical() -> None:
    """robots.txt names the sitemap; the sitemap names every page."""
    assert f"Sitemap: {BASE}sitemap.xml" in (SITE / "robots.txt").read_text()
    root = ElementTree.parse(SITE / "sitemap.xml").getroot()  # noqa: S314 - our own file
    listed = {el.text for el in root.iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")}
    canonical = set()
    for page in SITE.glob("*.html"):
        found = re.findall(r'<link rel="canonical" href="([^"]+)">', page.read_text("utf-8"))
        assert len(found) == 1, page.name
        canonical.add(found[0])
    assert listed == canonical


def test_structured_data_is_valid_json() -> None:
    """The JSON-LD block parses and describes the apartment."""
    html = (SITE / "index.html").read_text("utf-8")
    blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    assert len(blocks) == 1
    assert json.loads(blocks[0])["@type"] == "LodgingBusiness"
