#!/usr/bin/env python3
"""
Zero-dependency unit and integration test suite for motoreau.com.

Enforces the architecture, privacy, structured-data, SEO, and editorial
standards documented in AGENTS.md using Python 3 stdlib only.

Run:
    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import re
import struct
import sys
import unittest
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
CARS_DIR = ROOT / "cars"
ITEMS_JSON = ROOT / "items" / "items.json"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import build  # noqa: E402

VALID_CONDITIONS = {
    "new",
    "used_like_new",
    "used_good",
    "used_fair",
    "used",
    "refurbished",
}
VALID_CAR_STATUSES = {"available", "open-to-offers", "pending", "sold"}
VALID_PRICE_TYPES = {"firm", "obo", "open-to-offers", "free"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
VIN_RE = re.compile(r"\b[A-HJ-NPR-Z0-9]{17}\b")
PLACEHOLDER_RE = re.compile(
    r"\[(?:full\s+vin|tbd|todo|insert[^\]]*|price|mileage|placeholder[^\]]*)\]",
    re.IGNORECASE,
)
# Neutral third-person check on listing prose (avoid matching Roman numeral "I" after Stage/Mark/Tier)
FIRST_PERSON_RE = re.compile(
    r"(?:(?<!Stage )(?<!Mark )(?<!Tier )(?<!Gen )\bI\b|\b(?:I'm|I'd|I've|I'll|my|me|mine)\b)",
)
FIRST_PERSON_CI_RE = re.compile(r"\b(?:i'm|i'd|i've|i'll|my|me|mine)\b", re.IGNORECASE)


class LinkAndMetaCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.in_title = False
        self.titles: list[str] = []
        self.metas: list[dict[str, str]] = []
        self.links: list[dict[str, str]] = []
        self.local_refs: list[tuple[str, str]] = []
        self.a_hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        t = tag.lower()
        if t == "title":
            self.in_title = True
        elif t == "meta":
            self.metas.append(attr_map)
        elif t == "link":
            self.links.append(attr_map)
            if attr_map.get("href"):
                self.local_refs.append(("link", attr_map["href"]))
        elif t == "a" and attr_map.get("href"):
            self.a_hrefs.append(attr_map["href"])
            self.local_refs.append(("a", attr_map["href"]))
        elif t in ("img", "script", "source", "video") and attr_map.get("src"):
            self.local_refs.append((t, attr_map["src"]))
        if t == "video" and attr_map.get("poster"):
            self.local_refs.append(("poster", attr_map["poster"]))

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self.in_title = False

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.titles.append(data)


def find_forbidden_jpeg_markers(data: bytes) -> list[str]:
    """Return hex marker names for any EXIF/XMP/IPTC/APPn(non-JFIF/ICC)/COM segments."""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return ["not-jpeg"]
    pos = 2
    n = len(data)
    bad: list[str] = []
    while pos + 4 <= n:
        if data[pos] != 0xFF:
            break
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker in (0xDA, 0xD9):
            break
        if marker in (0xD8, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        if pos + 2 > n:
            break
        seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > n:
            break
        if marker == 0xFE or (0xE0 <= marker <= 0xEF and marker not in (0xE0, 0xE2)):
            bad.append(f"0x{marker:02X}")
        pos += seg_len
    return bad


def extract_json_blocks(html_text: str, script_type: str, script_id: str | None = None) -> list[object]:
    if script_id is not None:
        pattern = rf'<script\s+type="{re.escape(script_type)}"\s+id="{re.escape(script_id)}">(.*?)</script>'
    else:
        pattern = rf'<script\s+type="{re.escape(script_type)}">(.*?)</script>'
    blocks = re.findall(pattern, html_text, re.DOTALL)
    return [json.loads(b) for b in blocks]


class TestBuildHelpers(unittest.TestCase):
    def test_strip_jpeg_metadata_removes_exif_iptc_com_preserves_jfif_icc(self) -> None:
        def seg(marker: int, payload: bytes) -> bytes:
            return bytes((0xFF, marker)) + struct.pack(">H", len(payload) + 2) + payload

        synthetic = (
            b"\xff\xd8"
            + seg(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")  # APP0 JFIF (keep)
            + seg(0xE1, b"Exif\x00\x00FAKE_GPS_DATA")  # APP1 EXIF (strip)
            + seg(0xE2, b"ICC_PROFILE\x00\x01\x01FAKE_ICC")  # APP2 ICC (keep)
            + seg(0xED, b"Photoshop 3.0\x00FAKE_IPTC")  # APP13 IPTC (strip)
            + seg(0xFE, b"Secret camera comment")  # COM (strip)
            + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00PIXELDATA\xff\xd9"
        )
        cleaned = build.strip_jpeg_metadata(synthetic)
        self.assertEqual(find_forbidden_jpeg_markers(cleaned), [])
        self.assertIn(b"JFIF", cleaned)
        self.assertIn(b"ICC_PROFILE", cleaned)
        self.assertIn(b"PIXELDATA", cleaned)
        self.assertNotIn(b"FAKE_GPS_DATA", cleaned)
        self.assertNotIn(b"FAKE_IPTC", cleaned)
        self.assertNotIn(b"Secret camera comment", cleaned)

    def test_format_price_and_mileage(self) -> None:
        self.assertEqual(build.format_price(25000), "$25,000")
        self.assertEqual(build.format_price("19,000"), "$19,000")
        self.assertEqual(build.format_price(None), "")
        self.assertEqual(build.format_mileage(105000), "105,000 mi")
        self.assertEqual(build.format_mileage(""), "")

    def test_status_and_availability(self) -> None:
        self.assertEqual(build.normalize_status("Available"), "available")
        self.assertEqual(build.normalize_status("Open to Offers"), "open-to-offers")
        self.assertEqual(build.normalize_status("Sold"), "sold")
        self.assertEqual(build.schema_availability("Available"), "https://schema.org/InStock")
        self.assertEqual(build.schema_availability("Sold"), "https://schema.org/SoldOut")
        self.assertEqual(build.schema_availability("Pending"), "https://schema.org/LimitedAvailability")

    def test_valid_vin(self) -> None:
        self.assertEqual(build.valid_vin("wauhfbFC7HN052171"), "WAUHFBFC7HN052171")
        self.assertEqual(build.valid_vin("Available upon request"), "")
        self.assertEqual(build.valid_vin("INVALIDVIN123"), "")
        # Letters I, O, Q are illegal in ISO 3779 VINs
        self.assertEqual(build.valid_vin("WAUHFBFC7IO052171"), "")

    def test_safe_url_blocks_javascript_and_data(self) -> None:
        self.assertEqual(build.safe_url("https://motoreau.com/s6/"), "https://motoreau.com/s6/")
        self.assertEqual(build.safe_url("javascript:alert(1)"), "")
        self.assertEqual(build.safe_url("data:text/html,hi"), "")
        self.assertEqual(build.safe_url(""), "")

    def test_safe_json_script_escapes_closing_tag(self) -> None:
        rendered = build.safe_json_script({"note": "</script><script>alert(1)</script>"})
        self.assertNotIn("</script>", rendered)
        self.assertEqual(json.loads(rendered)["note"], "</script><script>alert(1)</script>")

    def test_extract_youtube_id(self) -> None:
        self.assertEqual(build.extract_youtube_id("https://youtu.be/dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertEqual(
            build.extract_youtube_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=5s"),
            "dQw4w9WgXcQ",
        )
        self.assertEqual(build.extract_youtube_id("videos/cold-start.mp4"), "")


class TestGeneratedHtmlAndAssets(unittest.TestCase):
    def setUp(self) -> None:
        self.html_files = sorted(DOCS.rglob("*.html"))
        self.assertGreater(len(self.html_files), 0, "docs/ contains no HTML files")

    def test_all_html_parses_with_required_head_tags(self) -> None:
        for html_path in self.html_files:
            rel = html_path.relative_to(DOCS)
            text = html_path.read_text(encoding="utf-8")
            self.assertTrue(text.lstrip().startswith("<!DOCTYPE html>"), f"Missing doctype in {rel}")
            parser = LinkAndMetaCollector()
            parser.feed(text)
            title = "".join(parser.titles).strip()
            self.assertTrue(title, f"Empty <title> in {rel}")
            has_desc = any(m.get("name", "").lower() == "description" and m.get("content", "").strip() for m in parser.metas)
            self.assertTrue(has_desc, f"Missing meta description in {rel}")
            has_csp = any(m.get("http-equiv", "").lower() == "content-security-policy" and "script-src" in m.get("content", "") for m in parser.metas)
            self.assertTrue(has_csp, f"Missing Content-Security-Policy meta in {rel}")
            expected_ref = "no-referrer" if "items" in rel.parts else "strict-origin-when-cross-origin"
            has_ref = any(m.get("name", "").lower() == "referrer" and m.get("content", "").strip() == expected_ref for m in parser.metas)
            self.assertTrue(has_ref, f"Missing referrer={expected_ref} meta in {rel}")
            self.assertIsNone(
                PLACEHOLDER_RE.search(text),
                f"Unfinished bracketed placeholder found in {rel}",
            )

    def test_all_local_links_and_assets_resolve(self) -> None:
        skip_prefixes = ("http://", "https://", "mailto:", "tel:", "#", "data:", "javascript:")
        for html_path in self.html_files:
            rel = html_path.relative_to(DOCS)
            parser = LinkAndMetaCollector()
            parser.feed(html_path.read_text(encoding="utf-8"))
            for tag, raw_ref in parser.local_refs:
                ref = raw_ref.strip()
                if not ref or ref.startswith(skip_prefixes):
                    continue
                clean = urlparse(ref).path
                if not clean:
                    continue
                target = (html_path.parent / clean).resolve()
                if target.is_dir():
                    target = target / "index.html"
                self.assertTrue(
                    target.exists(),
                    f"Broken {tag} reference '{raw_ref}' in {rel} (resolved to {target})",
                )
                self.assertTrue(
                    DOCS.resolve() in target.parents or target == DOCS.resolve(),
                    f"Reference '{raw_ref}' in {rel} escapes docs/",
                )


class TestPhotoPrivacy(unittest.TestCase):
    def test_every_jpeg_in_docs_is_metadata_free(self) -> None:
        jpegs = sorted(list(DOCS.rglob("*.jpg")) + list(DOCS.rglob("*.jpeg")))
        self.assertGreater(len(jpegs), 0, "Expected processed JPEGs in docs/")
        leaks: list[str] = []
        for jpg in jpegs:
            bad = find_forbidden_jpeg_markers(jpg.read_bytes())
            if bad:
                leaks.append(f"{jpg.relative_to(DOCS)}: {', '.join(bad)}")
        self.assertEqual(leaks, [], f"Unstripped JPEG metadata found:\n" + "\n".join(leaks))

    def test_no_internal_files_inside_docs(self) -> None:
        for forbidden in ("AGENTS.md", "proposals", "inbox", "brand", "tests", "build.py"):
            self.assertFalse((DOCS / forbidden).exists(), f"Internal path docs/{forbidden} must not exist")


class TestStructuredDataAndWillAIm(unittest.TestCase):
    def test_all_json_scripts_parse_cleanly(self) -> None:
        for html_path in sorted(DOCS.rglob("*.html")):
            text = html_path.read_text(encoding="utf-8")
            extract_json_blocks(text, "application/ld+json")
            for block in re.findall(
                r'<script\s+type="application/json"\s+id="[^"]+">(.*?)</script>',
                text,
                re.DOTALL,
            ):
                json.loads(block)

    def test_car_pages_satisfy_willaim_spec(self) -> None:
        for car_json in sorted(CARS_DIR.glob("*/car.json")):
            car = json.loads(car_json.read_text(encoding="utf-8"))
            if car.get("published") is False:
                continue
            slug = car.get("slug") or car_json.parent.name
            page = DOCS / slug / "index.html"
            self.assertTrue(page.is_file(), f"Missing generated page for car '{slug}'")
            text = page.read_text(encoding="utf-8")

            lds = extract_json_blocks(text, "application/ld+json")
            self.assertEqual(len(lds), 1, f"Expected 1 JSON-LD block on {slug}")
            ld = lds[0]
            self.assertIsInstance(ld, dict)
            self.assertEqual(ld["@type"], "Car")
            self.assertTrue(ld["url"].startswith("https://motoreau.com/"))

            mls = extract_json_blocks(text, "application/json", "motoreau-listing")
            self.assertEqual(len(mls), 1, f"Expected 1 motoreau-listing JSON block on {slug}")
            ml = mls[0]
            self.assertIsInstance(ml, dict)
            self.assertIn(ml["status"], VALID_CAR_STATUSES)
            self.assertIn(ml["priceType"], VALID_PRICE_TYPES)
            self.assertEqual(ml["contactEmail"], "sales@motoreau.com")
            self.assertTrue(DATE_RE.match(ml["lastUpdated"]), f"Bad lastUpdated on {slug}: {ml['lastUpdated']}")
            self.assertIsInstance(ml["latitude"], (int, float))
            self.assertIsInstance(ml["longitude"], (int, float))
            if ml.get("condition") is not None:
                self.assertIn(ml["condition"], VALID_CONDITIONS)
            for photo_url in ml.get("photos", []):
                self.assertTrue(photo_url.startswith("https://motoreau.com/"), f"Non-absolute photo URL: {photo_url}")
            # Per WillAIm spec: never place a 17-char VIN inside marketplaceDescription
            mp_desc = ml.get("marketplaceDescription") or ""
            self.assertIsNone(
                VIN_RE.search(mp_desc),
                f"Full VIN should not appear inside marketplaceDescription on {slug}",
            )

    def test_item_pages_satisfy_willaim_spec(self) -> None:
        if not ITEMS_JSON.is_file():
            return
        items = json.loads(ITEMS_JSON.read_text(encoding="utf-8"))
        for item in items:
            if item.get("published") is False:
                continue
            slug = item["slug"]
            page = DOCS / "items" / slug / "index.html"
            self.assertTrue(page.is_file(), f"Missing generated item page for '{slug}'")
            text = page.read_text(encoding="utf-8")
            mls = extract_json_blocks(text, "application/json", "motoreau-listing")
            self.assertEqual(len(mls), 1, f"Expected 1 motoreau-listing JSON on items/{slug}")
            ml = mls[0]
            self.assertIn(ml["status"], VALID_CAR_STATUSES)
            self.assertIn(ml["priceType"], VALID_PRICE_TYPES)
            if ml.get("condition") is not None:
                self.assertIn(ml["condition"], VALID_CONDITIONS)
            self.assertTrue(DATE_RE.match(ml["lastUpdated"]), f"Bad lastUpdated on items/{slug}")
            for photo_url in ml.get("photos", []):
                self.assertTrue(photo_url.startswith("https://motoreau.com/items/"))


class TestSeoAndUnlistedIsolation(unittest.TestCase):
    def test_github_pages_files(self) -> None:
        self.assertTrue((DOCS / ".nojekyll").is_file())
        self.assertEqual((DOCS / "CNAME").read_text(encoding="utf-8").strip(), "motoreau.com")

    def test_robots_and_sitemap(self) -> None:
        robots = (DOCS / "robots.txt").read_text(encoding="utf-8")
        self.assertIn("Disallow: /items/", robots)
        self.assertIn("Sitemap: https://motoreau.com/sitemap.xml", robots)

        root = ET.fromstring((DOCS / "sitemap.xml").read_text(encoding="utf-8"))
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        locs = [el.text or "" for el in root.findall("s:url/s:loc", ns)]
        self.assertIn("https://motoreau.com/", locs)
        self.assertIn("https://motoreau.com/list/", locs)
        for loc in locs:
            self.assertNotIn("/items/", loc, f"Unlisted item URL leaked into sitemap.xml: {loc}")

    def test_unlisted_items_are_noindex_and_unlinked_from_main_site(self) -> None:
        # Public pages must not link to /items/
        for html_path in sorted(DOCS.rglob("*.html")):
            if "items" in html_path.relative_to(DOCS).parts:
                continue
            text = html_path.read_text(encoding="utf-8")
            self.assertNotIn("/items/", text, f"Public page {html_path.relative_to(DOCS)} links to /items/")

        # Every page under docs/items/ must be noindex, nofollow and unbranded
        items_dir = DOCS / "items"
        if items_dir.is_dir():
            for html_path in sorted(items_dir.rglob("*.html")):
                rel = html_path.relative_to(DOCS)
                text = html_path.read_text(encoding="utf-8")
                parser = LinkAndMetaCollector()
                parser.feed(text)
                has_noindex = any(
                    m.get("name", "").lower() == "robots"
                    and "noindex" in m.get("content", "").lower()
                    and "nofollow" in m.get("content", "").lower()
                    for m in parser.metas
                )
                self.assertTrue(has_noindex, f"Missing noindex, nofollow meta tag in {rel}")
                has_canonical = any(lk.get("rel", "").lower() == "canonical" for lk in parser.links)
                self.assertFalse(has_canonical, f"Unlisted page {rel} should not emit a canonical tag")
                self.assertNotIn("facebook.com/motoreau", text, f"Unlisted page {rel} should stay unbranded")


class TestEditorialAndCompliance(unittest.TestCase):
    def _collect_strings(self, obj: object) -> list[str]:
        out: list[str] = []
        if isinstance(obj, str):
            out.append(obj)
        elif isinstance(obj, list):
            for x in obj:
                out.extend(self._collect_strings(x))
        elif isinstance(obj, dict):
            for x in obj.values():
                out.extend(self._collect_strings(x))
        return out

    def test_third_person_editorial_voice_on_listings(self) -> None:
        prose_keys = (
            "overview",
            "highlights",
            "known_flaws",
            "listing_note",
            "contact_hint",
            "ownership_notes",
            "description",
            "marketplace_description",
        )
        violations: list[str] = []

        for car_json in sorted(CARS_DIR.glob("*/car.json")):
            data = json.loads(car_json.read_text(encoding="utf-8"))
            for key in prose_keys:
                for text in self._collect_strings(data.get(key)):
                    if FIRST_PERSON_RE.search(text) or FIRST_PERSON_CI_RE.search(text):
                        violations.append(f"{car_json.relative_to(ROOT)}[{key}]: {text[:100]}")

        if ITEMS_JSON.is_file():
            for item in json.loads(ITEMS_JSON.read_text(encoding="utf-8")):
                slug = item.get("slug", "item")
                brand = str(item.get("brand") or "").strip()
                for key in prose_keys:
                    for text in self._collect_strings(item.get(key)):
                        scrubbed = re.sub(r"https?://\S+", "", text)
                        if brand:
                            scrubbed = scrubbed.replace(brand, "")
                        if FIRST_PERSON_RE.search(scrubbed) or FIRST_PERSON_CI_RE.search(scrubbed):
                            violations.append(f"items/{slug}[{key}]: {text[:100]}")

        self.assertEqual(violations, [], "First-person prose found on listings:\n" + "\n".join(violations))

    def test_email_routing_rules(self) -> None:
        # info@motoreau.com must not appear in car or item data files
        for path in list(CARS_DIR.glob("*/car.json")) + ([ITEMS_JSON] if ITEMS_JSON.is_file() else []):
            self.assertNotIn("info@motoreau.com", path.read_text(encoding="utf-8").lower())

        # On generated public pages, info@motoreau.com may only appear in the footer
        for html_path in sorted(DOCS.rglob("*.html")):
            text = html_path.read_text(encoding="utf-8")
            main_part = text.split("<footer", 1)[0]
            self.assertNotIn(
                "info@motoreau.com",
                main_part.lower(),
                f"info@motoreau.com appeared outside <footer> in {html_path.relative_to(DOCS)}",
            )

    def test_compliance_disclaimer_present_on_list_page(self) -> None:
        list_html = (DOCS / "list" / "index.html").read_text(encoding="utf-8").lower()
        self.assertIn("not a dealer", list_html)
        self.assertIn("sales@motoreau.com", list_html)


if __name__ == "__main__":
    unittest.main()
