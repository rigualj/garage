#!/usr/bin/env python3
"""
Zero-dependency static site generator for a personal garage for-sale page.

- Reads garage.json and cars/<slug>/car.json (+ optional mods.csv)
- Processes raw photos from inbox/<slug>/ using macOS `sips` (supports HEIC/JPG/PNG/etc.)
  * Applies EXIF orientation so portrait photos stay upright
  * Resizes to web-friendly full (1600px) and thumbnail (600px) JPEGs
  * Strips ALL EXIF, GPS, XMP, IPTC, and comment metadata (preserving ICC color profile)
- Outputs a pure static site to docs/ with relative paths (works on both
  GitHub Pages and Cloudflare Pages).

Usage:
  python3 build.py                # Build site and process new/updated photos
  python3 build.py --sync-photos  # Also remove docs photos deleted from inbox/<slug>/
  python3 build.py --force-photos # Re-process all photos in inbox/
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

ROOT = Path(__file__).resolve().parent
CARS_DIR = ROOT / "cars"
PARTS_JSON = ROOT / "parts" / "parts.json"
ITEMS_JSON = ROOT / "items" / "items.json"
INBOX_DIR = ROOT / "inbox"
DOCS_DIR = ROOT / "docs"
ASSETS_SRC_DIR = ROOT / "assets"
GARAGE_JSON = ROOT / "garage.json"

DEFAULT_CITY = "Chippewa Falls"
DEFAULT_STATE = "WI"
DEFAULT_LAT = 44.9366
DEFAULT_LON = -91.3929

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".tif", ".tiff"}
FULL_MAX_PX = 1600
FULL_QUALITY = 82
THUMB_MAX_PX = 600
THUMB_QUALITY = 76

STATUS_CLASSES = {
    "available": "status-available",
    "pending": "status-pending",
    "sold": "status-sold",
    "open to offers": "status-inquire",
    "inquire only": "status-inquire",
    "inquire": "status-inquire",
    "feeler": "status-inquire",
}


def e(val: object) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def safe_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme in ("http", "https"):
        return url
    return ""


def natural_key(text: str) -> list[object]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


def slugify_stem(stem: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", stem.strip()).strip("-").lower()
    return cleaned or "photo"


def format_price(price: object) -> str:
    if price is None or price == "":
        return ""
    try:
        num = float(str(price).replace("$", "").replace(",", "").strip())
        if num.is_integer():
            return f"${int(num):,}"
        return f"${num:,.2f}"
    except ValueError:
        return str(price)


def format_mileage(mileage: object) -> str:
    if mileage is None or mileage == "":
        return ""
    try:
        num = int(str(mileage).replace(",", "").strip())
        return f"{num:,} mi"
    except ValueError:
        return str(mileage)


def extract_youtube_id(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", url):
        return url
    parsed = urlparse(url)
    host = parsed.netloc.lower().replace("www.", "")
    if host == "youtu.be":
        vid = parsed.path.lstrip("/").split("/")[0]
        return vid if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) else ""
    if host in ("youtube.com", "m.youtube.com", "youtube-nocookie.com"):
        if parsed.path == "/watch":
            vid = parse_qs(parsed.query).get("v", [""])[0]
            return vid if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) else ""
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] in ("embed", "shorts", "v"):
            vid = parts[1]
            return vid if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) else ""
    return ""


# ---------------------------------------------------------------------------
# JPEG EXIF orientation reader, metadata stripper, and dimension reader
# ---------------------------------------------------------------------------

def read_jpeg_exif_orientation(data: bytes) -> int:
    """Return EXIF orientation (1..8) from JPEG bytes, or 1 if absent."""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return 1
    pos = 2
    n = len(data)
    while pos + 4 <= n:
        if data[pos] != 0xFF:
            break
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        if marker == 0xDA:  # SOS
            break
        if pos + 2 > n:
            break
        seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
        seg_start = pos + 2
        seg_end = pos + seg_len
        if seg_end > n:
            break
        if marker == 0xE1 and data[seg_start : seg_start + 6] == b"Exif\x00\x00":
            tiff = data[seg_start + 6 : seg_end]
            if len(tiff) < 8:
                return 1
            if tiff[:2] == b"II":
                endian = "<"
            elif tiff[:2] == b"MM":
                endian = ">"
            else:
                return 1
            ifd_offset = struct.unpack(endian + "I", tiff[4:8])[0]
            if ifd_offset + 2 > len(tiff):
                return 1
            count = struct.unpack(endian + "H", tiff[ifd_offset : ifd_offset + 2])[0]
            entry_pos = ifd_offset + 2
            for _ in range(count):
                if entry_pos + 12 > len(tiff):
                    break
                tag, typ, cnt = struct.unpack(endian + "HHI", tiff[entry_pos : entry_pos + 8])
                if tag == 0x0112 and typ == 3 and cnt == 1:
                    val = struct.unpack(endian + "H", tiff[entry_pos + 8 : entry_pos + 10])[0]
                    return val if 1 <= val <= 8 else 1
                entry_pos += 12
        pos = seg_end
    return 1


def strip_jpeg_metadata(data: bytes) -> bytes:
    """
    Strip all EXIF/GPS/XMP/IPTC/comment metadata from JPEG bytes.
    Preserves JFIF (APP0), ICC color profile (APP2), and all image-coding segments.
    """
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return data
    out = bytearray(b"\xff\xd8")
    pos = 2
    n = len(data)
    while pos < n:
        if data[pos] != 0xFF:
            out.extend(data[pos:])
            break
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker == 0xD9:  # EOI
            out.extend(b"\xff\xd9")
            break
        if marker == 0xDA:  # SOS — copy marker and rest of entropy-coded stream verbatim
            out.extend(b"\xff\xda")
            out.extend(data[pos:])
            break
        if marker in (0xD8, 0x01) or (0xD0 <= marker <= 0xD7):
            out.extend(bytes((0xFF, marker)))
            continue
        if pos + 2 > n:
            break
        seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
        seg_end = pos + seg_len
        if seg_len < 2 or seg_end > n:
            break
        # Drop APP1 (EXIF/GPS/XMP), APP3..APP15 (IPTC/etc.), and COM (0xFE)
        if marker == 0xFE or (0xE0 <= marker <= 0xEF and marker not in (0xE0, 0xE2)):
            pos = seg_end
            continue
        out.extend(bytes((0xFF, marker)))
        out.extend(data[pos:seg_end])
        pos = seg_end
    return bytes(out)


def read_jpeg_size(path: Path) -> tuple[int, int]:
    """Return (width, height) from JPEG SOF marker, or (0, 0) on failure."""
    try:
        data = path.read_bytes()
    except OSError:
        return (0, 0)
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return (0, 0)
    pos = 2
    n = len(data)
    sof_markers = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
    while pos + 4 <= n:
        if data[pos] != 0xFF:
            break
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        if marker == 0xDA:
            break
        if pos + 2 > n:
            break
        seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
        if marker in sof_markers and pos + 7 <= n:
            height, width = struct.unpack(">HH", data[pos + 3 : pos + 7])
            return (width, height)
        pos += seg_len
    return (0, 0)


def run_sips(args: list[str]) -> None:
    res = subprocess.run(["sips", *args], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"sips failed ({' '.join(args)}): {res.stderr.strip()}")


def bake_orientation_and_resize(
    src: Path, full_out: Path, thumb_out: Path, tmp_dir: Path
) -> None:
    """Convert to JPEG, apply EXIF orientation to pixels, resize, and strip all metadata."""
    stage = tmp_dir / "stage.jpg"
    run_sips(["-s", "format", "jpeg", "-s", "formatOptions", "95", str(src), "--out", str(stage)])

    orientation = read_jpeg_exif_orientation(stage.read_bytes())
    orient_ops = {
        2: ["-f", "horizontal"],
        3: ["-r", "180"],
        4: ["-f", "vertical"],
        5: ["-r", "90", "-f", "horizontal"],
        6: ["-r", "90"],
        7: ["-r", "270", "-f", "horizontal"],
        8: ["-r", "270"],
    }
    if orientation in orient_ops:
        run_sips([*orient_ops[orientation], str(stage)])

    # Check current dimensions so we don't upscale tiny images
    w, h = read_jpeg_size(stage)
    longest = max(w, h)

    full_tmp = tmp_dir / "full.jpg"
    full_args = ["-s", "format", "jpeg", "-s", "formatOptions", str(FULL_QUALITY)]
    if longest > FULL_MAX_PX or longest == 0:
        full_args += ["-Z", str(FULL_MAX_PX)]
    full_args += [str(stage), "--out", str(full_tmp)]
    run_sips(full_args)

    thumb_tmp = tmp_dir / "thumb.jpg"
    thumb_args = ["-s", "format", "jpeg", "-s", "formatOptions", str(THUMB_QUALITY)]
    if longest > THUMB_MAX_PX or longest == 0:
        thumb_args += ["-Z", str(THUMB_MAX_PX)]
    thumb_args += [str(full_tmp), "--out", str(thumb_tmp)]
    run_sips(thumb_args)

    full_out.write_bytes(strip_jpeg_metadata(full_tmp.read_bytes()))
    thumb_out.write_bytes(strip_jpeg_metadata(thumb_tmp.read_bytes()))


def process_photos(
    slug: str,
    item: dict,
    sync_photos: bool = False,
    force_photos: bool = False,
    inbox_dir: Path | None = None,
    photos_dir: Path | None = None,
) -> list[dict]:
    inbox = inbox_dir if inbox_dir is not None else (INBOX_DIR / slug)
    photos_dir = photos_dir if photos_dir is not None else (DOCS_DIR / slug / "photos")
    thumbs_dir = photos_dir / "thumbs"

    raw_files: list[Path] = []
    if inbox.is_dir():
        raw_files = sorted(
            [p for p in inbox.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS and not p.name.startswith(".")],
            key=lambda p: natural_key(p.name),
        )

    expected_names: set[str] = set()
    used_stems: dict[str, int] = {}

    if raw_files:
        photos_dir.mkdir(parents=True, exist_ok=True)
        thumbs_dir.mkdir(parents=True, exist_ok=True)

        if shutil.which("sips") is None:
            raise RuntimeError("macOS `sips` tool not found; cannot resize photos from inbox/.")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            for src in raw_files:
                base = slugify_stem(src.stem)
                count = used_stems.get(base, 0) + 1
                used_stems[base] = count
                out_name = f"{base}.jpg" if count == 1 else f"{base}-{count}.jpg"
                expected_names.add(out_name)

                full_out = photos_dir / out_name
                thumb_out = thumbs_dir / out_name
                needs_work = (
                    force_photos
                    or not full_out.exists()
                    or not thumb_out.exists()
                    or full_out.stat().st_mtime < src.stat().st_mtime
                )
                if needs_work:
                    print(f"  [photo] {slug}/{src.name} -> {out_name}")
                    bake_orientation_and_resize(src, full_out, thumb_out, tmp_dir)

    if sync_photos and inbox.is_dir() and photos_dir.is_dir():
        for existing in list(photos_dir.iterdir()):
            if existing.is_file() and existing.name not in expected_names:
                print(f"  [remove] {slug}/photos/{existing.name}")
                existing.unlink()
                t = thumbs_dir / existing.name
                if t.exists():
                    t.unlink()

    if not photos_dir.is_dir():
        return []

    captions = item.get("photo_captions") or {}
    # Also support caption lookup by original sanitized stem
    caption_by_lower = {k.lower(): v for k, v in captions.items()}

    existing_files = [
        p
        for p in photos_dir.iterdir()
        if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"} and not p.name.startswith(".")
    ]
    existing_files.sort(key=lambda p: natural_key(p.name))

    photo_order = [n.lower() for n in (item.get("photo_order") or [])]
    if photo_order:
        order_map = {name: i for i, name in enumerate(photo_order)}
        existing_files.sort(
            key=lambda p: (
                0 if p.name.lower() in order_map else 1,
                order_map.get(p.name.lower(), 0),
                natural_key(p.name),
            )
        )

    cover = (item.get("cover_photo") or "").strip().lower()
    if cover:
        existing_files.sort(key=lambda p: (0 if p.name.lower() == cover or p.stem.lower() == cover else 1))

    photos: list[dict] = []
    for p in existing_files:
        thumb_path = thumbs_dir / p.name
        w, h = read_jpeg_size(p) if p.suffix.lower() in {".jpg", ".jpeg"} else (0, 0)
        cap = (
            caption_by_lower.get(p.name.lower())
            or caption_by_lower.get(p.stem.lower())
            or ""
        )
        photos.append(
            {
                "file": p.name,
                "full": f"photos/{p.name}",
                "thumb": f"photos/thumbs/{p.name}" if thumb_path.exists() else f"photos/{p.name}",
                "caption": cap,
                "width": w,
                "height": h,
            }
        )
    return photos


# ---------------------------------------------------------------------------
# Modifications CSV loader
# ---------------------------------------------------------------------------

def load_mods(slug: str) -> list[dict]:
    csv_path = CARS_DIR / slug / "mods.csv"
    if not csv_path.is_file():
        return []
    mods: list[dict] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            return []
        for row in reader:
            norm = {
                k.strip().lower(): (v or "").strip()
                for k, v in row.items()
                if k is not None and isinstance(v, (str, type(None)))
            }
            part = norm.get("part") or norm.get("modification") or norm.get("item") or ""
            if not part:
                continue
            category = norm.get("category") or "General"
            brand = norm.get("brand") or norm.get("manufacturer") or ""
            notes = norm.get("notes") or norm.get("details") or ""
            cost_raw = norm.get("cost") or norm.get("price") or ""
            cost_num = None
            if cost_raw:
                try:
                    cost_num = float(cost_raw.replace("$", "").replace(",", "").strip())
                except ValueError:
                    cost_num = None
            mods.append(
                {
                    "category": category,
                    "part": part,
                    "brand": brand,
                    "notes": notes,
                    "cost_raw": cost_raw,
                    "cost_num": cost_num,
                }
            )
    return mods


# ---------------------------------------------------------------------------
# HTML rendering
# ---------------------------------------------------------------------------

def car_title(car: dict) -> str:
    parts = [str(car.get("year") or "").strip(), (car.get("make") or "").strip(), (car.get("model") or "").strip()]
    return " ".join(p for p in parts if p)


def status_badge(status: str) -> str:
    s = (status or "Available").strip()
    cls = STATUS_CLASSES.get(s.lower(), "status-available")
    return f'<span class="badge {cls}">{e(s)}</span>'


BRAND_MARK_SVG = """<svg class="brand-mark" viewBox="0 0 64 64" width="32" height="32" aria-hidden="true">
  <defs>
    <linearGradient id="hdr-bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#222631"/>
      <stop offset="100%" stop-color="#111318"/>
    </linearGradient>
    <linearGradient id="hdr-metal" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#ffffff"/>
      <stop offset="100%" stop-color="#d4d4d8"/>
    </linearGradient>
    <linearGradient id="hdr-blue" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#7dd3fc"/>
      <stop offset="48%" stop-color="#0ea5e9"/>
      <stop offset="100%" stop-color="#0369a1"/>
    </linearGradient>
  </defs>
  <rect width="64" height="64" rx="14" fill="url(#hdr-bg)"/>
  <rect x="1.5" y="1.5" width="61" height="61" rx="12.5" fill="none" stroke="#303543" stroke-width="2"/>
  <polygon points="12.5,41 16,15 23.2,15 32.6,30.2 29.1,35.8 27.2,35.8 21.3,25.2 19.2,41" fill="url(#hdr-metal)"/>
  <polygon points="31.8,35.8 44.6,15 51.8,15 48.3,41 41.6,41 43.8,25.2 37.2,35.8" fill="url(#hdr-blue)"/>
  <path d="M 12 49 Q 22 45.5 32 48.5 T 51.5 47.5" fill="none" stroke="url(#hdr-blue)" stroke-width="3.2" stroke-linecap="round"/>
</svg>"""


IG_ICON_SVG = (
    '<svg class="btn-icon" viewBox="0 0 24 24" width="16" height="16" fill="none" '
    'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<rect x="2" y="2" width="20" height="20" rx="5" ry="5"/>'
    '<path d="M16 11.37A4 4 0 1 1 12.63 8 4 4 0 0 1 16 11.37z"/>'
    '<line x1="17.5" y1="6.5" x2="17.51" y2="6.5"/>'
    "</svg>"
)

FB_ICON_SVG = (
    '<svg class="social-icon" viewBox="0 0 24 24" width="15" height="15" fill="currentColor" aria-hidden="true">'
    '<path d="M22 12a10 10 0 1 0-11.56 9.88v-6.99H7.9V12h2.54V9.8c0-2.5 1.49-3.89 3.77-3.89 '
    '1.09 0 2.24.2 2.24.2v2.46h-1.26c-1.24 0-1.63.77-1.63 1.56V12h2.78l-.44 2.89h-2.34v6.99A10 10 0 0 0 22 12z"/>'
    "</svg>"
)


def parse_instagram(raw: str) -> tuple[str, str]:
    """Accept '@handle', 'handle', or full Instagram URL; return (https_url, display_label)."""
    val = (raw or "").strip()
    if not val:
        return ("", "")
    if val.startswith(("http://", "https://")):
        url = safe_url(val)
        if not url:
            return ("", "")
        parts = [p for p in urlparse(url).path.split("/") if p]
        handle = parts[0].lstrip("@") if parts else ""
        return (url, f"@{handle}" if handle else "Instagram")
    handle = val.lstrip("@").strip("/")
    if not handle or not re.fullmatch(r"[A-Za-z0-9._]+", handle):
        return ("", "")
    return (f"https://instagram.com/{handle}", f"@{handle}")


# ---------------------------------------------------------------------------
# Machine-readable structured data (schema.org JSON-LD + WillAIm listing spec)
# ---------------------------------------------------------------------------

def safe_json_script(data: object) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False).replace("</", "<\\/")


def numeric_price(price: object) -> int | float | None:
    if price is None or price == "":
        return None
    try:
        num = float(str(price).replace("$", "").replace(",", "").strip())
        return int(num) if num.is_integer() else round(num, 2)
    except ValueError:
        return None


def parse_city_state(location: str) -> tuple[str, str]:
    loc = (location or "").strip()
    if "," in loc:
        city, state = [p.strip() for p in loc.split(",", 1)]
        return (city or DEFAULT_CITY, state or DEFAULT_STATE)
    return (loc or DEFAULT_CITY, DEFAULT_STATE)


def normalize_status(status: str) -> str:
    s = (status or "Available").strip().lower()
    if s == "sold":
        return "sold"
    if s == "pending":
        return "pending"
    if s in ("open to offers", "open-to-offers", "inquire only", "inquire", "feeler"):
        return "open-to-offers"
    return "available"


def schema_availability(status: str) -> str:
    norm = normalize_status(status)
    if norm == "sold":
        return "https://schema.org/SoldOut"
    if norm == "pending":
        return "https://schema.org/LimitedAvailability"
    return "https://schema.org/InStock"


def schema_condition(condition: str | None) -> str:
    c = (condition or "").strip().lower()
    if c == "new":
        return "https://schema.org/NewCondition"
    if c == "refurbished":
        return "https://schema.org/RefurbishedCondition"
    return "https://schema.org/UsedCondition"


def valid_vin(raw: object) -> str:
    val = str(raw or "").strip().upper()
    if re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", val):
        return val
    return ""


def build_car_structured_data(
    garage: dict,
    slug: str,
    car: dict,
    photos: list[dict],
    mods: list[dict],
) -> str:
    site_url = (garage.get("site_url") or "https://motoreau.com").rstrip("/")
    page_url = f"{site_url}/{slug}/"
    photo_urls = [f"{site_url}/{slug}/{p['full']}" for p in photos]

    title = car_title(car)
    trim = (car.get("trim") or "").strip()
    full_title = f"{title} {trim}".strip()
    specs = car.get("specs") or {}
    mp = car.get("marketplace") or {}
    status_norm = normalize_status(car.get("status") or "Available")
    price_num = numeric_price(car.get("price"))

    mileage_val = None
    if car.get("mileage") not in (None, ""):
        try:
            mileage_val = int(str(car["mileage"]).replace(",", "").strip())
        except ValueError:
            mileage_val = None

    overview_paras = [str(p).strip() for p in (car.get("overview") or []) if str(p).strip()]
    summary_desc = overview_paras[0] if overview_paras else (car.get("subtitle") or full_title)

    # 1. schema.org/Car JSON-LD
    offer: dict[str, object] = {
        "@type": "Offer",
        "priceCurrency": "USD",
        "availability": schema_availability(car.get("status") or "Available"),
        "itemCondition": schema_condition(mp.get("condition")),
    }
    if price_num is not None:
        offer["price"] = price_num

    ld: dict[str, object] = {
        "@context": "https://schema.org",
        "@type": "Car",
        "name": full_title,
        "brand": {"@type": "Brand", "name": (car.get("make") or "").strip()},
        "model": (car.get("model") or "").strip(),
        "vehicleModelDate": str(car.get("year") or ""),
    }
    vin = valid_vin(specs.get("VIN"))
    if vin:
        ld["vehicleIdentificationNumber"] = vin
    if mileage_val is not None:
        ld["mileageFromOdometer"] = {
            "@type": "QuantitativeValue",
            "value": mileage_val,
            "unitCode": "SMI",
        }
    if specs.get("Transmission"):
        ld["vehicleTransmission"] = str(specs["Transmission"]).strip()
    if specs.get("Drivetrain"):
        ld["driveWheelConfiguration"] = str(specs["Drivetrain"]).strip()
    if specs.get("Fuel Type"):
        ld["fuelType"] = str(specs["Fuel Type"]).strip()
    if specs.get("Exterior Color"):
        ld["color"] = str(specs["Exterior Color"]).strip()
    if specs.get("Interior Color"):
        ld["vehicleInteriorColor"] = str(specs["Interior Color"]).strip()
    body_type = (mp.get("body_type") or specs.get("Body Type") or "").strip()
    if body_type:
        ld["bodyType"] = body_type
    if specs.get("Engine"):
        ld["vehicleEngine"] = {"@type": "EngineSpecification", "name": str(specs["Engine"]).strip()}
    ld["offers"] = offer
    if photo_urls:
        ld["image"] = photo_urls
    ld["url"] = page_url
    ld["description"] = summary_desc

    # 2. Custom WillAIm / Motoreau listing block
    city, state = parse_city_state(car.get("location") or "")
    mod_list: list[str] = []
    for m in mods:
        bits = [b for b in (m.get("brand"), m.get("part")) if b]
        label = " ".join(bits)
        if m.get("notes"):
            label = f"{label} ({m['notes']})"
        if label:
            mod_list.append(label)

    maint_list: list[dict[str, object]] = []
    for entry in car.get("maintenance") or []:
        if isinstance(entry, str) and entry.strip():
            maint_list.append({"item": entry.strip()})
        elif isinstance(entry, dict) and (entry.get("item") or entry.get("work") or entry.get("description")):
            rec: dict[str, object] = {
                "item": str(entry.get("item") or entry.get("work") or entry.get("description")).strip()
            }
            if entry.get("date"):
                rec["date"] = str(entry["date"]).strip()
            if entry.get("mileage"):
                rec["mileage"] = str(entry["mileage"]).strip()
            maint_list.append(rec)

    price_type = (mp.get("price_type") or ("open-to-offers" if status_norm == "open-to-offers" else "obo")).strip()
    listing_data: dict[str, object] = {
        "listingId": (mp.get("listing_id") or slug).strip(),
        "itemType": "vehicle",
        "url": page_url,
        "status": status_norm,
        "price": price_num,
        "priceType": price_type,
        "titleStatus": str(specs.get("Title Status") or "").strip(),
        "owners": mp.get("owners") if "owners" in mp else str(specs.get("Owners") or "").strip(),
        "accidentHistory": str(specs.get("Accidents") or "").strip(),
        "locationCity": city,
        "locationState": state,
        "latitude": mp.get("latitude", DEFAULT_LAT),
        "longitude": mp.get("longitude", DEFAULT_LON),
        "condition": mp.get("condition"),
        "category": (mp.get("category") or "vehicles").strip(),
        "delivery": mp.get("delivery") or ["public_meetup"],
        "sellerType": (mp.get("seller_type") or "owner").strip(),
        "crossPost": bool(mp.get("cross_post", price_num is not None and bool(mp.get("condition")))),
        "contactEmail": (car.get("contact_email") or garage.get("footer_sales_email") or "sales@motoreau.com").strip(),
        "marketplaceTitle": (mp.get("marketplace_title") or full_title).strip(),
        "marketplaceDescription": (mp.get("marketplace_description") or "").strip(),
        "photos": photo_urls,
        "photoOrder": photo_urls,
        "knownFlaws": [str(x).strip() for x in (car.get("known_flaws") or []) if str(x).strip()],
        "modifications": mod_list,
        "maintenance": maint_list,
        "includedExtras": [str(x).strip() for x in (mp.get("included_extras") or []) if str(x).strip()],
        "notIncluded": [str(x).strip() for x in (mp.get("not_included") or []) if str(x).strip()],
        "lastUpdated": str(mp.get("last_updated") or car.get("last_updated") or "").strip(),
    }

    return (
        f'  <script type="application/ld+json">\n{safe_json_script(ld)}\n  </script>\n'
        f'  <script type="application/json" id="motoreau-listing">\n{safe_json_script(listing_data)}\n  </script>'
    )


def build_item_structured_data(
    garage: dict,
    slug: str,
    item: dict,
    photos: list[dict],
) -> str:
    site_url = (garage.get("site_url") or "https://motoreau.com").rstrip("/")
    page_url = f"{site_url}/items/{slug}/"
    photo_urls = [f"{site_url}/items/{slug}/{p['full']}" for p in photos]

    title = (item.get("title") or slug).strip()
    price_num = numeric_price(item.get("price"))
    status_norm = normalize_status(item.get("status") or "Available")
    city, state = parse_city_state(item.get("location") or "")
    item_type = (item.get("item_type") or "general").strip().lower()
    desc_raw = item.get("description") or []
    desc_paras = [desc_raw.strip()] if isinstance(desc_raw, str) and desc_raw.strip() else [str(p).strip() for p in desc_raw if str(p).strip()]
    mp_desc = (item.get("marketplace_description") or "\n\n".join(desc_paras)).strip()

    offer: dict[str, object] = {
        "@type": "Offer",
        "priceCurrency": "USD",
        "availability": schema_availability(item.get("status") or "Available"),
        "itemCondition": schema_condition(item.get("condition")),
    }
    if price_num is not None:
        offer["price"] = price_num

    ld: dict[str, object] = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": title,
        "offers": offer,
        "url": page_url,
        "description": desc_paras[0] if desc_paras else title,
    }
    if item.get("brand"):
        ld["brand"] = {"@type": "Brand", "name": str(item["brand"]).strip()}
    if item.get("model"):
        ld["model"] = str(item["model"]).strip()
    if photo_urls:
        ld["image"] = photo_urls

    listing_data: dict[str, object] = {
        "listingId": (item.get("listing_id") or slug).strip(),
        "itemType": item_type,
        "url": page_url,
        "title": title,
        "price": price_num,
        "priceType": (item.get("price_type") or ("free" if price_num == 0 else "obo")).strip(),
        "condition": item.get("condition"),
        "category": (item.get("category") or ("auto-parts" if item_type == "part" else "miscellaneous")).strip(),
        "brand": str(item.get("brand") or "").strip(),
        "model": str(item.get("model") or "").strip(),
        "locationCity": city,
        "locationState": state,
        "latitude": item.get("latitude", DEFAULT_LAT),
        "longitude": item.get("longitude", DEFAULT_LON),
        "delivery": item.get("delivery") or ["public_meetup"],
        "photos": photo_urls,
        "photoOrder": photo_urls,
        "description": mp_desc,
        "status": status_norm,
        "contactEmail": (item.get("contact_email") or garage.get("footer_sales_email") or "sales@motoreau.com").strip(),
        "lastUpdated": str(item.get("last_updated") or "").strip(),
    }

    optional_fields = [
        ("fitment", "fitment"),
        ("shipping", "shipping"),
        ("age_range", "ageRange"),
        ("dimensions", "dimensions"),
        ("weight_limit", "weightLimit"),
        ("features", "features"),
        ("included", "included"),
        ("missing_or_flaws", "missingOrFlaws"),
        ("cleaned", "cleaned"),
        ("smoke_free_home", "smokeFreeHome"),
        ("pet_free_home", "petFreeHome"),
        ("manufacture_date", "manufactureDate"),
        ("expiration_date", "expirationDate"),
    ]
    for src_key, dst_key in optional_fields:
        if src_key in item and item[src_key] not in (None, ""):
            listing_data[dst_key] = item[src_key]

    video_urls: list[str] = []
    for v in item.get("videos") or []:
        raw_v = v.strip() if isinstance(v, str) else (v.get("url") or "").strip()
        if not raw_v:
            continue
        if raw_v.startswith(("http://", "https://")):
            video_urls.append(raw_v)
        else:
            video_urls.append(f"{site_url}/items/{slug}/{raw_v.lstrip('./')}")
    if video_urls:
        listing_data["videos"] = video_urls

    return (
        f'  <script type="application/ld+json">\n{safe_json_script(ld)}\n  </script>\n'
        f'  <script type="application/json" id="motoreau-listing">\n{safe_json_script(listing_data)}\n  </script>'
    )


def render_brand_wordmark(title: str) -> str:
    if title.strip().lower() in ("motoreau", "motoreau.com"):
        return '<span class="brand-wordmark">MOTOR<span class="brand-tld">EAU</span></span>'
    return f'<span class="brand-wordmark">{e(title)}</span>'


def render_page_shell(
    *,
    title: str,
    description: str,
    asset_prefix: str,
    home_href: str,
    garage: dict,
    body_html: str,
    og_image: str = "",
    og_url: str = "",
    extra_head: str = "",
    extra_body_end: str = "",
    has_parts: bool = False,
    active_nav: str = "cars",
    unlisted: bool = False,
) -> str:
    og_tags = [
        f'<meta property="og:title" content="{e(title)}">',
        f'<meta property="og:description" content="{e(description)}">',
        '<meta property="og:type" content="website">',
        f'<meta property="og:site_name" content="{e(garage.get("title") or "Motoreau")}">',
        f'<meta name="twitter:card" content="{"summary_large_image" if og_image else "summary"}">',
        f'<meta name="twitter:title" content="{e(title)}">',
        f'<meta name="twitter:description" content="{e(description)}">',
    ]
    if og_image:
        og_tags.append(f'<meta property="og:image" content="{e(og_image)}">')
        og_tags.append(f'<meta name="twitter:image" content="{e(og_image)}">')
    if og_url:
        og_tags.append(f'<meta property="og:url" content="{e(og_url)}">')

    canonical_tag = f'\n  <link rel="canonical" href="{e(og_url)}">' if (og_url and not unlisted) else ""
    robots_tag = '\n  <meta name="robots" content="noindex, nofollow">' if unlisted else ""
    referrer_val = "no-referrer" if unlisted else "strict-origin-when-cross-origin"
    cf_token = (garage.get("cloudflare_analytics_token") or "").strip()
    csp_script = "'self' https://static.cloudflareinsights.com" if cf_token else "'self'"
    csp_connect = "'self' https://cloudflareinsights.com" if cf_token else "'self'"
    csp_val = (
        f"default-src 'self'; "
        f"script-src {csp_script}; "
        f"style-src 'self' 'unsafe-inline'; "
        f"img-src 'self' data:; "
        f"media-src 'self'; "
        f"frame-src https://www.youtube-nocookie.com; "
        f"connect-src {csp_connect}; "
        f"base-uri 'self'; "
        f"form-action 'self'; "
        f"object-src 'none'"
    )
    security_meta = (
        f'\n  <meta name="referrer" content="{referrer_val}">'
        f'\n  <meta http-equiv="Content-Security-Policy" content="{e(csp_val)}">'
    )
    extra_head_block = f"\n{extra_head}" if extra_head else ""

    footer_note = garage.get("footer_note") or ""
    footer_sales_email = (garage.get("footer_sales_email") or "").strip()
    footer_listing_note = garage.get("footer_listing_note") or ""
    footer_listing_email = (garage.get("footer_listing_email") or "").strip()
    garage_title = garage.get("title") or "Motoreau"

    if unlisted:
        header_html = f"""  <header class="site-header">
    <div class="container header-inner">
      <a class="brand" href="{e(home_href)}" aria-label="Personal Items"><span class="brand-wordmark">PERSONAL <span class="brand-tld">ITEMS</span></span></a>
      <span class="header-sub">Chippewa Falls, WI</span>
    </div>
  </header>"""
        s_href = f"mailto:{footer_sales_email}?subject={quote('Item Inquiry')}" if footer_sales_email else ""
        s_link = (
            f' Inquiries: <a class="footer-link" href="{e(s_href)}">{e(footer_sales_email)}</a>'
            if footer_sales_email
            else ""
        )
        footer_html = f"""  <footer class="site-footer">
    <div class="container">
      <p class="footer-note">Private-party personal items, sold as-is.{s_link}</p>
    </div>
  </footer>"""
    else:
        sales_note_html = ""
        if footer_note or footer_sales_email:
            s_href = f"mailto:{footer_sales_email}?subject={quote('Motoreau Sales Inquiry')}"
            s_link = (
                f' <a class="footer-link" href="{e(s_href)}">{e(footer_sales_email)}</a>'
                if footer_sales_email
                else ""
            )
            sales_note_html = f'<p class="footer-note">{e(footer_note)}{s_link}</p>'

        listing_html = ""
        if footer_listing_note or footer_listing_email:
            l_href = f"mailto:{footer_listing_email}?subject={quote('Motoreau Inquiry')}"
            pkg_link = f'<a class="footer-link" href="{e(asset_prefix)}list/">View listing packages</a>'
            email_part = (
                f' &middot; For all other inquiries, contact <a class="footer-link" href="{e(l_href)}">{e(footer_listing_email)}</a>.'
                if footer_listing_email
                else "."
            )
            listing_html = f'<p class="footer-listing">{e(footer_listing_note)} {pkg_link}{email_part}</p>'

        cars_cls = ' class="nav-link is-active"' if active_nav == "cars" else ' class="nav-link"'
        parts_cls = ' class="nav-link is-active"' if active_nav == "parts" else ' class="nav-link"'
        list_cls = ' class="nav-link is-active"' if active_nav == "list" else ' class="nav-link"'
        fb_site_url = safe_url(garage.get("facebook_url") or "")
        nav_items = [f'<a href="{e(home_href)}"{cars_cls}>Cars</a>']
        if has_parts:
            nav_items.append(f'<a href="{e(asset_prefix)}parts/"{parts_cls}>Parts</a>')
        nav_items.append(f'<a href="{e(asset_prefix)}list/"{list_cls}>List a Car</a>')
        if fb_site_url:
            nav_items.append(
                f'<a href="{e(fb_site_url)}" class="nav-link nav-icon-link" target="_blank" '
                f'rel="noopener noreferrer" aria-label="Motoreau on Facebook" title="Motoreau on Facebook">{FB_ICON_SVG}</a>'
            )
        header_right = f'<nav class="header-nav" aria-label="Primary">{"".join(nav_items)}</nav>'

        footer_fb_html = (
            f'<a class="footer-social-link" href="{e(fb_site_url)}" target="_blank" '
            f'rel="noopener noreferrer" aria-label="Motoreau on Facebook">{FB_ICON_SVG}<span>Facebook</span></a>'
            if fb_site_url
            else ""
        )

        header_html = f"""  <header class="site-header">
    <div class="container header-inner">
      <a class="brand" href="{e(home_href)}" aria-label="{e(garage_title)}">{BRAND_MARK_SVG}{render_brand_wordmark(garage_title)}</a>
      {header_right}
    </div>
  </header>"""
        footer_html = f"""  <footer class="site-footer">
    <div class="container">
      <div class="footer-brand-row">
        <div class="footer-brand">{render_brand_wordmark(garage_title)}</div>
        {footer_fb_html}
      </div>
      {sales_note_html}
      {listing_html}
    </div>
  </footer>"""

    cf_beacon_html = (
        f'<!-- Cloudflare Web Analytics --><script type="module" '
        f'src="https://static.cloudflareinsights.com/beacon.min.js" '
        f'data-cf-beacon=\'{{"token": "{e(cf_token)}"}}\'></script><!-- End Cloudflare Web Analytics -->'
        if cf_token
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{e(title)}</title>
  <meta name="description" content="{e(description)}">{robots_tag}{canonical_tag}{security_meta}
  {"".join(og_tags)}
  <meta name="theme-color" content="#101216">
  <link rel="icon" type="image/svg+xml" href="{e(asset_prefix)}assets/favicon.svg">
  <link rel="stylesheet" href="{e(asset_prefix)}assets/style.css">{extra_head_block}
</head>
<body>
{header_html}

  <main>
{body_html}
  </main>

{footer_html}
  {extra_body_end}
  <script src="{e(asset_prefix)}assets/app.js" defer></script>
  {cf_beacon_html}
</body>
</html>
"""


def render_garage_index(garage: dict, entries: list[dict], has_parts: bool = False) -> str:
    def build_card(item: dict) -> str:
        car = item["car"]
        slug = item["slug"]
        photos = item["photos"]
        title = car_title(car)
        trim = (car.get("trim") or "").strip()
        price_str = format_price(car.get("price"))
        price_text = (car.get("price_text") or "").strip()
        mileage_str = format_mileage(car.get("mileage"))
        location = (car.get("location") or "").strip()
        subtitle = (car.get("subtitle") or "").strip()

        if photos:
            cover = photos[0]
            media_html = (
                f'<img src="{e(slug)}/{e(cover["full"])}" '
                f'alt="{e(title)}" loading="eager">'
                f'<span class="photo-count-pill">{len(photos)} photo{"s" if len(photos) != 1 else ""}</span>'
            )
        else:
            media_html = '<div class="card-placeholder"><span>Photos coming soon</span></div>'

        meta_bits = [b for b in [mileage_str, location] if b]
        if price_str:
            price_html = f'<span class="card-price">{e(price_str)}</span>'
        elif price_text:
            price_html = f'<span class="card-price price-inquire">{e(price_text)}</span>'
        else:
            price_html = '<span class="card-price price-tbd">Price TBD</span>'

        trim_html = f' <span class="card-trim">{e(trim)}</span>' if trim else ""
        sub_html = f'<p class="card-sub">{e(subtitle)}</p>' if subtitle else ""
        meta_html = f'<p class="card-meta">{e(" • ".join(meta_bits))}</p>' if meta_bits else ""

        return (
            f"""      <a class="car-card" href="./{e(slug)}/">
        <div class="card-media">
          {media_html}
          {status_badge(car.get("status") or "Available")}
        </div>
        <div class="card-body">
          <div class="card-top">
            <h2 class="card-title">{e(title)}{trim_html}</h2>
            {price_html}
          </div>
          {sub_html}
          {meta_html}
        </div>
      </a>"""
        )

    home_headline = (garage.get("home_headline") or "Vehicles").strip()
    home_subhead = (garage.get("home_subhead") or "").strip()
    sales_email = (garage.get("footer_sales_email") or "sales@motoreau.com").strip()
    list_mailto = f"mailto:{sales_email}?subject={quote('Motoreau Listing Inquiry')}"

    intro_html = f"""      <div class="home-hero">
        <h1>{e(home_headline)}</h1>
        {f'<p class="home-subhead">{e(home_subhead)} Want your car listed? <a class="inline-link" href="./list/">See packages</a> or email <a class="inline-link" href="{e(list_mailto)}">{e(sales_email)}</a>.</p>' if home_subhead else ''}
      </div>"""

    if entries:
        cards = [build_card(x) for x in entries]
        single_cls = " car-grid-single" if len(cards) == 1 else ""
        grid_html = f"""    <section class="container garage-section">
{intro_html}
      <div class="car-grid{single_cls}">
{chr(10).join(cards)}
      </div>
    </section>"""
    else:
        grid_html = f"""    <section class="container garage-section">
{intro_html}
      <div class="empty-state">
        <h2>No vehicles listed right now</h2>
        <p class="muted">Check back soon.</p>
      </div>
    </section>"""

    site_url = (garage.get("site_url") or "").rstrip("/")
    og_image = ""
    if site_url and entries and entries[0]["photos"]:
        og_image = f'{site_url}/{entries[0]["slug"]}/{entries[0]["photos"][0]["full"]}'

    org_ld = {
        "@context": "https://schema.org",
        "@type": "ProfessionalService",
        "name": garage.get("title") or "Motoreau",
        "url": f"{site_url}/" if site_url else "https://motoreau.com/",
        "description": garage.get("home_subhead") or garage.get("subtitle") or "Curated enthusiast vehicle showcase and photography in Wisconsin.",
        "email": (garage.get("footer_sales_email") or "sales@motoreau.com").strip(),
        "areaServed": ["Chippewa Falls, WI", "Eau Claire, WI", "Chippewa Valley", "Wisconsin"],
        "address": {
            "@type": "PostalAddress",
            "addressLocality": "Chippewa Falls",
            "addressRegion": "WI",
            "addressCountry": "US",
        },
    }
    if og_image:
        org_ld["image"] = og_image
    fb_site_url = safe_url(garage.get("facebook_url") or "")
    if fb_site_url:
        org_ld["sameAs"] = [fb_site_url]
    extra_head = f'  <script type="application/ld+json">\n{safe_json_script(org_ld)}\n  </script>'

    return render_page_shell(
        title=f"{garage.get('title') or 'Motoreau'} — Wisconsin Enthusiast Cars & Private-Party Showcase",
        description=garage.get("subtitle") or "Curated enthusiast vehicles in Wisconsin.",
        asset_prefix="",
        home_href="./",
        garage=garage,
        body_html=grid_html,
        og_image=og_image,
        og_url=f"{site_url}/" if site_url else "",
        extra_head=extra_head,
        has_parts=has_parts,
        active_nav="cars",
    )


def render_car_page(
    garage: dict,
    slug: str,
    car: dict,
    photos: list[dict],
    mods: list[dict],
    has_parts: bool = False,
) -> str:
    title = car_title(car)
    trim = (car.get("trim") or "").strip()
    full_title = f"{title} {trim}".strip()
    subtitle = (car.get("subtitle") or "").strip()
    price_str = format_price(car.get("price"))
    price_text = (car.get("price_text") or "").strip()
    price_note = (car.get("price_note") or "").strip()
    listing_note = (car.get("listing_note") or "").strip()
    cta_empty_label = (car.get("cta_empty_label") or "Facebook Ad Coming Soon").strip()
    contact_hint = (
        car.get("contact_hint")
        or "Questions or want to schedule a time to see it? Send a message directly through the Facebook Marketplace ad."
    ).strip()
    mileage_str = format_mileage(car.get("mileage"))
    mileage_note = (car.get("mileage_note") or "").strip()
    location = (car.get("location") or "").strip()
    fb_url = safe_url(car.get("facebook_url") or "")
    ig_url, ig_label = parse_instagram(car.get("instagram") or car.get("instagram_url") or "")
    contact_email = (car.get("contact_email") or "").strip()
    email_subject = (car.get("email_subject") or f"{full_title} Inquiry").strip()
    mailto_href = f"mailto:{contact_email}?subject={quote(email_subject)}" if contact_email else ""
    email_cta_label = (car.get("email_cta_label") or f"Email {contact_email}").strip() if contact_email else ""

    # CTA button helper
    def cta_button(label: str = "Message on Facebook", extra_cls: str = "", mobile: bool = False) -> str:
        if fb_url:
            return (
                f'<a class="btn btn-primary {extra_cls}" href="{e(fb_url)}" '
                f'target="_blank" rel="noopener noreferrer">{e(label)}</a>'
            )
        if mailto_href:
            btn_text = "Email Seller" if mobile else email_cta_label
            return f'<a class="btn btn-primary {extra_cls}" href="{e(mailto_href)}">{e(btn_text)}</a>'
        return f'<span class="btn btn-disabled {extra_cls}" aria-disabled="true">{e(cta_empty_label)}</span>'

    secondary_email_btn = (
        f'<a class="btn btn-secondary btn-block" href="{e(mailto_href)}">Email {e(contact_email)}</a>'
        if (fb_url and mailto_href)
        else ""
    )

    ig_header_btn = (
        f'<a class="btn btn-secondary" href="{e(ig_url)}" target="_blank" rel="noopener noreferrer">'
        f"{IG_ICON_SVG}<span>{e(ig_label)}</span></a>"
        if ig_url
        else ""
    )
    ig_sidebar_btn = (
        f'<a class="btn btn-secondary btn-block" href="{e(ig_url)}" target="_blank" rel="noopener noreferrer">'
        f"{IG_ICON_SVG}<span>Instagram ({e(ig_label)})</span></a>"
        if ig_url
        else ""
    )

    # Gallery / hero
    if photos:
        hero = photos[0]
        w_attr = f' width="{hero["width"]}"' if hero["width"] else ""
        h_attr = f' height="{hero["height"]}"' if hero["height"] else ""
        preview_thumbs = []
        for idx, ph in enumerate(photos[1:5], start=1):
            is_last_more = idx == 4 and len(photos) > 5
            overlay = (
                f'<span class="more-overlay">+{len(photos) - 5} more</span>'
                if is_last_more
                else ""
            )
            preview_thumbs.append(
                f'<button type="button" class="hero-thumb" data-lightbox-index="{idx}" aria-label="View photo {idx + 1}">'
                f'<img src="{e(ph["thumb"])}" alt="{e(ph["caption"] or f"{title} photo {idx + 1}")}" loading="eager">'
                f"{overlay}</button>"
            )
        side_grid = (
            f'<div class="hero-side">{"".join(preview_thumbs)}</div>'
            if preview_thumbs
            else ""
        )
        hero_html = f"""    <section class="gallery-hero-wrap container">
      <div class="gallery-hero{' gallery-hero-solo' if not preview_thumbs else ''}">
        <button type="button" class="hero-main" data-lightbox-index="0" aria-label="View main photo">
          <img src="{e(hero["full"])}" alt="{e(hero["caption"] or title)}"{w_attr}{h_attr}>
          <span class="view-all-pill">View all {len(photos)} photo{'s' if len(photos) != 1 else ''}</span>
        </button>
        {side_grid}
      </div>
    </section>"""
    else:
        hero_html = """    <section class="gallery-hero-wrap container">
      <div class="hero-placeholder">
        <p class="hero-placeholder-title">Photos coming soon</p>
        <p class="muted">Full photo gallery will be posted here shortly.</p>
      </div>
    </section>"""

    # Top key facts strip
    key_facts: list[tuple[str, str]] = []
    if mileage_str:
        key_facts.append(("Mileage", f"{mileage_str} ({mileage_note})" if mileage_note else mileage_str))
    if location:
        key_facts.append(("Location", location))
    specs = car.get("specs") or {}
    for k in ("Transmission", "Drivetrain", "Title Status"):
        if specs.get(k):
            key_facts.append((k, str(specs[k])))

    facts_html = ""
    if key_facts:
        items = "".join(
            f'<div class="fact"><span class="fact-label">{e(k)}</span><span class="fact-val">{e(v)}</span></div>'
            for k, v in key_facts
        )
        facts_html = f'<div class="facts-strip">{items}</div>'

    # Overview section
    overview_paras = [p.strip() for p in (car.get("overview") or []) if str(p).strip()]
    overview_html = ""
    if overview_paras:
        p_tags = "".join(f"<p>{e(p)}</p>" for p in overview_paras)
        overview_html = f"""      <section class="card section-card" id="overview">
        <h2>Overview</h2>
        <div class="prose">{p_tags}</div>
      </section>"""

    # Performance section
    perf = car.get("performance") or {}
    perf_stats = [s for s in (perf.get("stats") or []) if (s.get("value") or "").strip()]
    perf_summary = (perf.get("summary") or "").strip()
    dyno_photo = (perf.get("dyno_photo") or "").strip()
    dyno_html = ""
    if dyno_photo:
        dyno_idx = next((i for i, ph in enumerate(photos) if ph["file"].lower() == dyno_photo.lower()), None)
        if dyno_idx is not None:
            dyno_html = (
                f'<button type="button" class="dyno-link" data-lightbox-index="{dyno_idx}">'
                f'<img src="{e(photos[dyno_idx]["thumb"])}" alt="Dyno chart" loading="lazy">'
                f'<span>View dyno sheet</span></button>'
            )

    perf_html = ""
    if perf_stats or perf_summary or dyno_html:
        tile_parts: list[str] = []
        for s in perf_stats:
            note_html = f'<span class="perf-note">{e(s.get("note"))}</span>' if s.get("note") else ""
            tile_parts.append(
                f'<div class="perf-tile">'
                f'<span class="perf-label">{e(s.get("label") or "")}</span>'
                f'<span class="perf-val">{e(s.get("value") or "")}</span>'
                f"{note_html}</div>"
            )
        tiles = "".join(tile_parts)
        perf_html = f"""      <section class="card perf-card" id="performance">
        <div class="section-head">
          <h2>Performance &amp; Drivetrain</h2>
        </div>
        {f'<div class="perf-grid">{tiles}</div>' if tiles else ''}
        {f'<p class="perf-summary">{e(perf_summary)}</p>' if perf_summary else ''}
        {dyno_html}
      </section>"""

    # Ownership / plain-English notes (e.g., living with the tune)
    own = car.get("ownership_notes") or {}
    own_paras = [str(p).strip() for p in (own.get("paragraphs") or []) if str(p).strip()]
    ownership_html = ""
    if own_paras:
        own_title = (own.get("title") or "Ownership Notes").strip()
        p_tags = "".join(f"<p>{e(p)}</p>" for p in own_paras)
        ownership_html = f"""      <section class="card section-card note-card" id="ownership-notes">
        <h2>{e(own_title)}</h2>
        <div class="prose">{p_tags}</div>
      </section>"""

    # Specs table (+ concise history strip for VIN/Title/Accidents/Owners/Keys)
    history_keys = ["VIN", "Title Status", "Accidents", "Owners", "Keys"]
    history_bits = [f"{k}: {str(specs[k]).strip()}" for k in history_keys if str(specs.get(k) or "").strip()]
    history_bar = (
        f'<div class="history-line">{e(" · ".join(history_bits))}</div>'
        if history_bits
        else ""
    )

    spec_rows = [(k, str(v).strip()) for k, v in specs.items() if str(v or "").strip()]
    specs_html = ""
    if spec_rows:
        rows = "".join(
            f'<div class="spec-row"><dt>{e(k)}</dt><dd>{e(v)}</dd></div>'
            for k, v in spec_rows
        )
        specs_html = f"""      <section class="card section-card" id="specs">
        <h2>Vehicle Specs &amp; History</h2>
        {history_bar}
        <dl class="specs-grid">{rows}</dl>
      </section>"""

    # Highlights & Known Flaws
    highlights = [str(x).strip() for x in (car.get("highlights") or []) if str(x).strip()]
    flaws = [str(x).strip() for x in (car.get("known_flaws") or []) if str(x).strip()]
    lists_html = ""
    if highlights or flaws:
        cols: list[str] = []
        if highlights:
            lis = "".join(f"<li>{e(x)}</li>" for x in highlights)
            cols.append(f'<div class="card section-card"><h2>Highlights</h2><ul class="bullet-list list-good">{lis}</ul></div>')
        if flaws:
            lis = "".join(f"<li>{e(x)}</li>" for x in flaws)
            cols.append(f'<div class="card section-card"><h2>Known Flaws</h2><ul class="bullet-list list-flaw">{lis}</ul></div>')
        lists_html = f'<div class="two-col{" single-col" if len(cols) == 1 else ""}">{"".join(cols)}</div>'

    # Modifications section
    mods_html = ""
    if mods:
        show_costs = bool(car.get("show_mod_costs")) and any(m["cost_raw"] for m in mods)
        grouped: dict[str, list[dict]] = {}
        for m in mods:
            grouped.setdefault(m["category"], []).append(m)

        pills = [f'<button type="button" class="filter-pill is-active" data-mod-filter="all">All ({len(mods)})</button>']
        for cat, items in grouped.items():
            pills.append(f'<button type="button" class="filter-pill" data-mod-filter="{e(cat)}">{e(cat)} ({len(items)})</button>')

        rows_html: list[str] = []
        for cat, items in grouped.items():
            for m in items:
                cost_cell = ""
                if show_costs:
                    c_disp = format_price(m["cost_num"]) if m["cost_num"] is not None else m["cost_raw"]
                    cost_cell = f'<td class="col-cost">{e(c_disp)}</td>'
                brand_html = f'<span class="mod-brand"> &bull; {e(m["brand"])}</span>' if m["brand"] else ""
                notes_html = f'<div class="mod-notes">{e(m["notes"])}</div>' if m["notes"] else ""
                rows_html.append(
                    f'<tr data-mod-cat="{e(cat)}">'
                    f'<td class="col-cat"><span class="cat-tag">{e(cat)}</span></td>'
                    f'<td class="col-part"><strong>{e(m["part"])}</strong>{brand_html}{notes_html}</td>'
                    f"{cost_cell}"
                    f"</tr>"
                )

        total_html = ""
        if show_costs:
            total = sum(m["cost_num"] for m in mods if m["cost_num"] is not None)
            if total > 0:
                total_html = f'<span class="mods-total">Documented total: {e(format_price(total))}</span>'

        cost_th = '<th class="col-cost">Cost</th>' if show_costs else ""
        filter_bar = f'<div class="filter-bar">{"".join(pills)}</div>' if len(grouped) > 1 else ""
        mods_html = f"""      <section class="card section-card" id="modifications">
        <div class="section-head">
          <h2>Modifications <span class="count-muted">({len(mods)})</span></h2>
          {total_html}
        </div>
        {filter_bar}
        <div class="table-wrap">
          <table class="mods-table">
            <thead>
              <tr><th>Category</th><th>Part / Details</th>{cost_th}</tr>
            </thead>
            <tbody>
              {"".join(rows_html)}
            </tbody>
          </table>
        </div>
      </section>"""

    # Maintenance log
    maintenance = car.get("maintenance") or []
    maint_items: list[str] = []
    for entry in maintenance:
        if isinstance(entry, str) and entry.strip():
            maint_items.append(f"<li><span>{e(entry.strip())}</span></li>")
        elif isinstance(entry, dict) and (entry.get("item") or entry.get("work") or entry.get("description")):
            text = entry.get("item") or entry.get("work") or entry.get("description")
            meta = " • ".join(str(x).strip() for x in (entry.get("date"), entry.get("mileage")) if str(x or "").strip())
            meta_html = f'<span class="maint-meta">{e(meta)}</span>' if meta else ""
            maint_items.append(f"<li>{meta_html}<span>{e(text)}</span></li>")
    maint_html = ""
    if maint_items:
        maint_html = f"""      <section class="card section-card" id="maintenance">
        <h2>Maintenance History</h2>
        <ul class="maint-list">{"".join(maint_items)}</ul>
      </section>"""

    # Videos section (supports YouTube links AND local .mp4/.webm files)
    video_cards: list[str] = []
    for v in car.get("videos") or []:
        if isinstance(v, str):
            v_url, v_title, v_poster, v_orient = v.strip(), "Walkaround Video", "", ""
        else:
            v_url = (v.get("url") or "").strip()
            v_title = (v.get("title") or "Video").strip()
            v_poster = (v.get("poster") or "").strip()
            v_orient = (v.get("orientation") or "").strip().lower()
        if not v_url:
            continue
        vid = extract_youtube_id(v_url)
        if vid:
            video_cards.append(
                f'<div class="video-item">'
                f'<div class="video-frame">'
                f'<iframe src="https://www.youtube-nocookie.com/embed/{e(vid)}?rel=0" '
                f'title="{e(v_title)}" loading="lazy" '
                f'allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" '
                f'allowfullscreen></iframe>'
                f"</div>"
                f'<p class="video-title">{e(v_title)}</p>'
                f"</div>"
            )
        elif Path(urlparse(v_url).path).suffix.lower() in {".mp4", ".webm", ".mov"} and not v_url.startswith(("javascript:", "data:")):
            poster_attr = f' poster="{e(v_poster)}"' if v_poster else ""
            src_url = v_url if ("#" in v_url or v_poster) else f"{v_url}#t=0.001"
            frame_cls = "video-frame video-native video-portrait" if v_orient == "portrait" else "video-frame video-native"
            item_cls = "video-item video-item-portrait" if v_orient == "portrait" else "video-item"
            mime = "video/webm" if Path(urlparse(v_url).path).suffix.lower() == ".webm" else "video/mp4"
            video_cards.append(
                f'<div class="{item_cls}">'
                f'<div class="{frame_cls}">'
                f'<video controls playsinline preload="metadata"{poster_attr}>'
                f'<source src="{e(src_url)}" type="{mime}">'
                f"</video>"
                f"</div>"
                f'<p class="video-title">{e(v_title)}</p>'
                f"</div>"
            )
    videos_html = ""
    if video_cards:
        videos_html = f"""      <section class="card section-card" id="videos">
        <h2>Video{'s' if len(video_cards) != 1 else ''}</h2>
        <div class="video-grid">{"".join(video_cards)}</div>
      </section>"""

    # Full photo gallery grid (shown whenever there are 2+ photos)
    gallery_html = ""
    if photos:
        thumb_parts: list[str] = []
        for i, ph in enumerate(photos):
            cap_html = f'<span class="gallery-cap">{e(ph["caption"])}</span>' if ph["caption"] else ""
            thumb_parts.append(
                f'<button type="button" class="gallery-item" data-lightbox-index="{i}" aria-label="View photo {i + 1}">'
                f'<img src="{e(ph["thumb"])}" alt="{e(ph["caption"] or f"{title} photo {i + 1}")}" loading="lazy">'
                f"{cap_html}</button>"
            )
        thumbs = "".join(thumb_parts)
        gallery_html = f"""      <section class="card section-card" id="photos">
        <div class="section-head">
          <h2>All Photos <span class="count-muted">({len(photos)})</span></h2>
        </div>
        <div class="photo-grid">{thumbs}</div>
      </section>"""

    # Quick jump nav links
    nav_links: list[str] = []
    if perf_html:
        nav_links.append('<a href="#performance">Performance</a>')
    if mods_html:
        nav_links.append('<a href="#modifications">Mods</a>')
    if specs_html:
        nav_links.append('<a href="#specs">Specs</a>')
    if maint_html:
        nav_links.append('<a href="#maintenance">Maintenance</a>')
    if videos_html:
        nav_links.append('<a href="#videos">Video</a>')
    if gallery_html:
        nav_links.append(f'<a href="#photos">Photos ({len(photos)})</a>')
    jump_nav = f'<nav class="jump-nav" aria-label="Listing sections">{"".join(nav_links)}</nav>' if nav_links else ""

    if price_str:
        price_block = f'<div class="price-val">{e(price_str)}</div>'
    elif price_text:
        price_block = f'<div class="price-val price-inquire">{e(price_text)}</div>'
    else:
        price_block = '<div class="price-val price-tbd">Price TBD</div>'
    if price_note:
        price_block += f'<div class="price-note">{e(price_note)}</div>'

    notice_html = (
        f'<div class="container"><div class="listing-notice">{e(listing_note)}</div></div>'
        if listing_note
        else ""
    )

    body_html = f"""    <div class="container breadcrumb-row">
      <a class="back-link" href="../">&larr; Back to vehicles</a>
      <button type="button" class="btn-ghost" data-copy-link>Copy link</button>
    </div>

    <section class="container title-bar">
      <div class="title-left">
        <div class="title-badges">
          {status_badge(car.get("status") or "Available")}
          {f'<span class="loc-pill">{e(location)}</span>' if location else ''}
        </div>
        <h1>{e(title)}{f' <span class="title-trim">{e(trim)}</span>' if trim else ''}</h1>
        {f'<p class="title-sub">{e(subtitle)}</p>' if subtitle else ''}
      </div>
      <div class="title-right">
        <div class="price-box">{price_block}</div>
        <div class="title-actions">
          {cta_button()}
          {ig_header_btn}
        </div>
      </div>
    </section>

{notice_html}

{hero_html}

    <div class="container listing-body">
      {facts_html}
      {jump_nav}
      <div class="listing-layout">
        <div class="listing-main">
{overview_html}
{perf_html}
{ownership_html}
{mods_html}
{lists_html}
{specs_html}
{maint_html}
{videos_html}
{gallery_html}
        </div>
        <aside class="listing-aside">
          <div class="card contact-card">
            <div class="contact-price">{price_block}</div>
            <p class="contact-title">{e(full_title)}</p>
            {f'<p class="muted contact-meta">{e(" • ".join(b for b in [mileage_str, location] if b))}</p>' if (mileage_str or location) else ''}
            {cta_button("View on Facebook Marketplace", "btn-block")}
            {secondary_email_btn}
            {ig_sidebar_btn}
            <button type="button" class="btn btn-secondary btn-block" data-copy-link>Copy listing link</button>
            <p class="contact-hint">{e(contact_hint)}</p>
          </div>
        </aside>
      </div>
    </div>

    <div class="mobile-bar">
      <div class="mobile-bar-price">
        <strong>{e(price_str or price_text or "Price TBD")}</strong>
        {f'<span>{e(mileage_str)}</span>' if mileage_str else ''}
      </div>
      {cta_button("Message on FB", "btn-sm", mobile=True)}
    </div>"""

    gallery_json = json.dumps(
        [{"src": p["full"], "caption": p["caption"], "alt": p["caption"] or f"{title} photo {i + 1}"} for i, p in enumerate(photos)],
        ensure_ascii=False,
    ).replace("<", "\\u003c")

    lightbox_html = f"""  <script type="application/json" id="gallery-data">{gallery_json}</script>
  <div class="lightbox" id="lightbox" hidden aria-modal="true" role="dialog" aria-label="Photo viewer">
    <button type="button" class="lb-close" id="lb-close" aria-label="Close">&times;</button>
    <button type="button" class="lb-nav lb-prev" id="lb-prev" aria-label="Previous photo">&#8249;</button>
    <figure class="lb-stage">
      <img id="lb-img" src="" alt="">
      <figcaption class="lb-caption-bar">
        <span id="lb-counter"></span>
        <span id="lb-caption"></span>
      </figcaption>
    </figure>
    <button type="button" class="lb-nav lb-next" id="lb-next" aria-label="Next photo">&#8250;</button>
  </div>"""

    site_url = (garage.get("site_url") or "").rstrip("/")
    og_image = f"{site_url}/{slug}/{photos[0]['full']}" if (site_url and photos) else ""
    og_url = f"{site_url}/{slug}/" if site_url else ""
    desc_bits = [b for b in [full_title, price_str or price_text, mileage_str, location] if b]

    car_structured_data = build_car_structured_data(garage, slug, car, photos, mods)

    return render_page_shell(
        title=f"{full_title} — {garage.get('title') or 'Motoreau'}",
        description=" • ".join(desc_bits),
        asset_prefix="../",
        home_href="../",
        garage=garage,
        body_html=body_html,
        og_image=og_image,
        og_url=og_url,
        extra_head=car_structured_data,
        extra_body_end=lightbox_html,
        has_parts=has_parts,
        active_nav="cars",
    )


# ---------------------------------------------------------------------------
# Car Parts pages (/parts/ and /parts/<slug>/)
# ---------------------------------------------------------------------------

def render_parts_index(garage: dict, part_entries: list[dict]) -> str:
    categories: list[str] = []
    cat_counts: dict[str, int] = {}
    cards: list[str] = []

    for item in part_entries:
        part = item["part"]
        slug = item["slug"]
        photos = item["photos"]
        title = (part.get("title") or slug).strip()
        brand = (part.get("brand") or "").strip()
        category = (part.get("category") or "Parts").strip()
        fitment = (part.get("fitment") or "").strip()
        condition = (part.get("condition") or "").strip()
        price_str = format_price(part.get("price"))
        price_text = (part.get("price_text") or "").strip()

        if category not in cat_counts:
            categories.append(category)
            cat_counts[category] = 0
        cat_counts[category] += 1

        if photos:
            cover = photos[0]
            media_html = (
                f'<img src="{e(slug)}/{e(cover["full"])}" alt="{e(title)}" loading="eager">'
                f'<span class="photo-count-pill">{len(photos)} photo{"s" if len(photos) != 1 else ""}</span>'
            )
        else:
            media_html = '<div class="card-placeholder"><span>Photos coming soon</span></div>'

        if price_str:
            price_html = f'<span class="card-price">{e(price_str)}</span>'
        elif price_text:
            price_html = f'<span class="card-price price-inquire">{e(price_text)}</span>'
        else:
            price_html = '<span class="card-price price-tbd">Price TBD</span>'

        meta_bits = [b for b in [brand, condition, category] if b]
        fit_html = f'<p class="card-sub">{e(fitment)}</p>' if fitment else ""
        meta_html = f'<p class="card-meta">{e(" • ".join(meta_bits))}</p>' if meta_bits else ""

        cards.append(
            f"""      <a class="car-card part-card" href="./{e(slug)}/" data-part-cat="{e(category)}">
        <div class="card-media">
          {media_html}
          {status_badge(part.get("status") or "Available")}
        </div>
        <div class="card-body">
          <div class="card-top">
            <h2 class="card-title">{e(title)}</h2>
            {price_html}
          </div>
          {fit_html}
          {meta_html}
        </div>
      </a>"""
        )

    filter_html = ""
    if len(categories) > 1:
        pills = [f'<button type="button" class="filter-pill is-active" data-part-filter="all">All ({len(part_entries)})</button>']
        for cat in categories:
            pills.append(
                f'<button type="button" class="filter-pill" data-part-filter="{e(cat)}">{e(cat)} ({cat_counts[cat]})</button>'
            )
        filter_html = f'<div class="filter-bar parts-filter">{"".join(pills)}</div>'

    grid_html = f"""    <section class="container garage-section">
      <div class="garage-intro">
        <h1>Car Parts</h1>
      </div>
      {filter_html}
      <div class="parts-grid">
{chr(10).join(cards)}
      </div>
    </section>"""

    site_url = (garage.get("site_url") or "").rstrip("/")
    og_image = ""
    if site_url and part_entries and part_entries[0]["photos"]:
        og_image = f'{site_url}/parts/{part_entries[0]["slug"]}/{part_entries[0]["photos"][0]["full"]}'

    return render_page_shell(
        title=f"Car Parts — {garage.get('title') or 'Motoreau'}",
        description=f"Car parts for sale — {garage.get('subtitle') or ''}".strip(" —"),
        asset_prefix="../",
        home_href="../",
        garage=garage,
        body_html=grid_html,
        og_image=og_image,
        og_url=f"{site_url}/parts/" if site_url else "",
        has_parts=True,
        active_nav="parts",
    )


def render_part_page(garage: dict, slug: str, part: dict, photos: list[dict]) -> str:
    title = (part.get("title") or slug).strip()
    brand = (part.get("brand") or "").strip()
    fitment = (part.get("fitment") or "").strip()
    condition = (part.get("condition") or "").strip()
    category = (part.get("category") or "").strip()
    shipping = (part.get("shipping") or "").strip()
    location = (part.get("location") or "Chippewa Falls, WI").strip()
    price_str = format_price(part.get("price"))
    price_text = (part.get("price_text") or "").strip()
    price_note = (part.get("price_note") or "").strip()
    fb_url = safe_url(part.get("facebook_url") or "")
    contact_email = (part.get("contact_email") or "sales@motoreau.com").strip()
    email_subject = (part.get("email_subject") or f"{title} Inquiry").strip()
    mailto_href = f"mailto:{contact_email}?subject={quote(email_subject)}" if contact_email else ""
    email_cta_label = (part.get("email_cta_label") or f"Email {contact_email}").strip() if contact_email else ""
    contact_hint = (
        part.get("contact_hint")
        or f"Interested or have fitment questions? Email {contact_email} or reach out via the Facebook Marketplace listing."
    ).strip()

    def cta_button(label: str = "Message on Facebook", extra_cls: str = "", mobile: bool = False) -> str:
        if fb_url:
            return (
                f'<a class="btn btn-primary {extra_cls}" href="{e(fb_url)}" '
                f'target="_blank" rel="noopener noreferrer">{e(label)}</a>'
            )
        if mailto_href:
            btn_text = "Email Seller" if mobile else email_cta_label
            return f'<a class="btn btn-primary {extra_cls}" href="{e(mailto_href)}">{e(btn_text)}</a>'
        return f'<span class="btn btn-disabled {extra_cls}" aria-disabled="true">Contact Coming Soon</span>'

    secondary_email_btn = (
        f'<a class="btn btn-secondary btn-block" href="{e(mailto_href)}">Email {e(contact_email)}</a>'
        if (fb_url and mailto_href)
        else ""
    )
    ig_url, ig_label = parse_instagram(part.get("instagram") or part.get("instagram_url") or "")
    ig_header_btn = (
        f'<a class="btn btn-secondary" href="{e(ig_url)}" target="_blank" rel="noopener noreferrer">'
        f"{IG_ICON_SVG}<span>{e(ig_label)}</span></a>"
        if ig_url
        else ""
    )
    ig_sidebar_btn = (
        f'<a class="btn btn-secondary btn-block" href="{e(ig_url)}" target="_blank" rel="noopener noreferrer">'
        f"{IG_ICON_SVG}<span>Instagram ({e(ig_label)})</span></a>"
        if ig_url
        else ""
    )

    if photos:
        hero = photos[0]
        w_attr = f' width="{hero["width"]}"' if hero["width"] else ""
        h_attr = f' height="{hero["height"]}"' if hero["height"] else ""
        preview_thumbs = []
        for idx, ph in enumerate(photos[1:5], start=1):
            is_last_more = idx == 4 and len(photos) > 5
            overlay = f'<span class="more-overlay">+{len(photos) - 5} more</span>' if is_last_more else ""
            preview_thumbs.append(
                f'<button type="button" class="hero-thumb" data-lightbox-index="{idx}" aria-label="View photo {idx + 1}">'
                f'<img src="{e(ph["thumb"])}" alt="{e(ph["caption"] or f"{title} photo {idx + 1}")}" loading="eager">'
                f"{overlay}</button>"
            )
        side_grid = f'<div class="hero-side">{"".join(preview_thumbs)}</div>' if preview_thumbs else ""
        hero_html = f"""    <section class="gallery-hero-wrap container">
      <div class="gallery-hero{' gallery-hero-solo' if not preview_thumbs else ''}">
        <button type="button" class="hero-main" data-lightbox-index="0" aria-label="View main photo">
          <img src="{e(hero["full"])}" alt="{e(hero["caption"] or title)}"{w_attr}{h_attr}>
          <span class="view-all-pill">View all {len(photos)} photo{'s' if len(photos) != 1 else ''}</span>
        </button>
        {side_grid}
      </div>
    </section>"""
    else:
        hero_html = """    <section class="gallery-hero-wrap container">
      <div class="hero-placeholder">
        <p class="hero-placeholder-title">Photos coming soon</p>
        <p class="muted">Part photos will be posted here shortly.</p>
      </div>
    </section>"""

    facts: list[tuple[str, str]] = []
    if fitment:
        facts.append(("Fitment", fitment))
    if condition:
        facts.append(("Condition", condition))
    if brand:
        facts.append(("Brand", brand))
    if category:
        facts.append(("Category", category))
    if shipping:
        facts.append(("Pickup / Shipping", shipping))
    elif location:
        facts.append(("Location", location))

    facts_html = ""
    if facts:
        items = "".join(
            f'<div class="fact"><span class="fact-label">{e(k)}</span><span class="fact-val">{e(v)}</span></div>'
            for k, v in facts
        )
        facts_html = f'<div class="facts-strip">{items}</div>'

    desc_raw = part.get("description") or []
    desc_paras = [desc_raw.strip()] if isinstance(desc_raw, str) and desc_raw.strip() else [str(p).strip() for p in desc_raw if str(p).strip()]
    desc_html = ""
    if desc_paras:
        p_tags = "".join(f"<p>{e(p)}</p>" for p in desc_paras)
        desc_html = f"""      <section class="card section-card">
        <h2>Details</h2>
        <div class="prose">{p_tags}</div>
      </section>"""

    details = part.get("details") or {}
    detail_rows = [(k, str(v).strip()) for k, v in details.items() if str(v or "").strip()]
    details_html = ""
    if detail_rows:
        rows = "".join(f'<div class="spec-row"><dt>{e(k)}</dt><dd>{e(v)}</dd></div>' for k, v in detail_rows)
        details_html = f"""      <section class="card section-card">
        <h2>Part Info</h2>
        <dl class="specs-grid">{rows}</dl>
      </section>"""

    gallery_html = ""
    if len(photos) > 1:
        thumb_parts: list[str] = []
        for i, ph in enumerate(photos):
            cap_html = f'<span class="gallery-cap">{e(ph["caption"])}</span>' if ph["caption"] else ""
            thumb_parts.append(
                f'<button type="button" class="gallery-item" data-lightbox-index="{i}" aria-label="View photo {i + 1}">'
                f'<img src="{e(ph["thumb"])}" alt="{e(ph["caption"] or f"{title} photo {i + 1}")}" loading="lazy">'
                f"{cap_html}</button>"
            )
        gallery_html = f"""      <section class="card section-card" id="photos">
        <div class="section-head">
          <h2>All Photos <span class="count-muted">({len(photos)})</span></h2>
        </div>
        <div class="photo-grid">{"".join(thumb_parts)}</div>
      </section>"""

    # Videos section (YouTube or direct local .mp4/.webm)
    video_cards: list[str] = []
    for v in part.get("videos") or []:
        if isinstance(v, str):
            v_url, v_title, v_poster, v_orient = v.strip(), "Demo Video", "", ""
        else:
            v_url = (v.get("url") or "").strip()
            v_title = (v.get("title") or "Video").strip()
            v_poster = (v.get("poster") or "").strip()
            v_orient = (v.get("orientation") or "").strip().lower()
        if not v_url:
            continue
        vid = extract_youtube_id(v_url)
        if vid:
            video_cards.append(
                f'<div class="video-item">'
                f'<div class="video-frame">'
                f'<iframe src="https://www.youtube-nocookie.com/embed/{e(vid)}?rel=0" '
                f'title="{e(v_title)}" loading="lazy" '
                f'allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" '
                f'allowfullscreen></iframe>'
                f"</div>"
                f'<p class="video-title">{e(v_title)}</p>'
                f"</div>"
            )
        elif Path(urlparse(v_url).path).suffix.lower() in {".mp4", ".webm", ".mov"} and not v_url.startswith(("javascript:", "data:")):
            poster_attr = f' poster="{e(v_poster)}"' if v_poster else ""
            src_url = v_url if ("#" in v_url or v_poster) else f"{v_url}#t=0.001"
            frame_cls = "video-frame video-native video-portrait" if v_orient == "portrait" else "video-frame video-native"
            item_cls = "video-item video-item-portrait" if v_orient == "portrait" else "video-item"
            mime = "video/webm" if Path(urlparse(v_url).path).suffix.lower() == ".webm" else "video/mp4"
            video_cards.append(
                f'<div class="{item_cls}">'
                f'<div class="{frame_cls}">'
                f'<video controls playsinline preload="metadata"{poster_attr}>'
                f'<source src="{e(src_url)}" type="{mime}">'
                f"</video>"
                f"</div>"
                f'<p class="video-title">{e(v_title)}</p>'
                f"</div>"
            )
    videos_html = ""
    if video_cards:
        videos_html = f"""      <section class="card section-card" id="videos">
        <h2>Video{'s' if len(video_cards) != 1 else ''}</h2>
        <div class="video-grid">{"".join(video_cards)}</div>
      </section>"""

    if price_str:
        price_block = f'<div class="price-val">{e(price_str)}</div>'
    elif price_text:
        price_block = f'<div class="price-val price-inquire">{e(price_text)}</div>'
    else:
        price_block = '<div class="price-val price-tbd">Price TBD</div>'
    if price_note:
        price_block += f'<div class="price-note">{e(price_note)}</div>'

    subtitle_bits = [b for b in [brand, fitment] if b]
    subtitle_line = " • ".join(subtitle_bits)

    body_html = f"""    <div class="container breadcrumb-row">
      <a class="back-link" href="../">&larr; Back to parts</a>
      <button type="button" class="btn-ghost" data-copy-link>Copy link</button>
    </div>

    <section class="container title-bar">
      <div class="title-left">
        <div class="title-badges">
          {status_badge(part.get("status") or "Available")}
          {f'<span class="loc-pill">{e(location)}</span>' if location else ''}
        </div>
        <h1>{e(title)}</h1>
        {f'<p class="title-sub">{e(subtitle_line)}</p>' if subtitle_line else ''}
      </div>
      <div class="title-right">
        <div class="price-box">{price_block}</div>
        <div class="title-actions">
          {cta_button()}
          {ig_header_btn}
        </div>
      </div>
    </section>

{hero_html}

    <div class="container listing-body">
      {facts_html}
      <div class="listing-layout">
        <div class="listing-main">
{desc_html}
{details_html}
{gallery_html}
        </div>
        <aside class="listing-aside">
          <div class="card contact-card">
            <div class="contact-price">{price_block}</div>
            <p class="contact-title">{e(title)}</p>
            {f'<p class="muted contact-meta">{e(" • ".join(b for b in [condition, location] if b))}</p>' if (condition or location) else ''}
            {cta_button("View on Facebook Marketplace", "btn-block")}
            {secondary_email_btn}
            {ig_sidebar_btn}
            <button type="button" class="btn btn-secondary btn-block" data-copy-link>Copy listing link</button>
            <p class="contact-hint">{e(contact_hint)}</p>
          </div>
        </aside>
      </div>
    </div>

    <div class="mobile-bar">
      <div class="mobile-bar-price">
        <strong>{e(price_str or price_text or "Price TBD")}</strong>
        {f'<span>{e(condition or location)}</span>' if (condition or location) else ''}
      </div>
      {cta_button("Message on FB", "btn-sm", mobile=True)}
    </div>"""

    gallery_json = json.dumps(
        [{"src": p["full"], "caption": p["caption"], "alt": p["caption"] or f"{title} photo {i + 1}"} for i, p in enumerate(photos)],
        ensure_ascii=False,
    ).replace("<", "\\u003c")

    lightbox_html = f"""  <script type="application/json" id="gallery-data">{gallery_json}</script>
  <div class="lightbox" id="lightbox" hidden aria-modal="true" role="dialog" aria-label="Photo viewer">
    <button type="button" class="lb-close" id="lb-close" aria-label="Close">&times;</button>
    <button type="button" class="lb-nav lb-prev" id="lb-prev" aria-label="Previous photo">&#8249;</button>
    <figure class="lb-stage">
      <img id="lb-img" src="" alt="">
      <figcaption class="lb-caption-bar">
        <span id="lb-counter"></span>
        <span id="lb-caption"></span>
      </figcaption>
    </figure>
    <button type="button" class="lb-nav lb-next" id="lb-next" aria-label="Next photo">&#8250;</button>
  </div>"""

    site_url = (garage.get("site_url") or "").rstrip("/")
    og_image = f"{site_url}/parts/{slug}/{photos[0]['full']}" if (site_url and photos) else ""
    og_url = f"{site_url}/parts/{slug}/" if site_url else ""
    desc_bits = [b for b in [title, price_str or price_text, fitment, location] if b]

    return render_page_shell(
        title=f"{title} — {garage.get('title') or 'Motoreau'}",
        description=" • ".join(desc_bits),
        asset_prefix="../../",
        home_href="../../",
        garage=garage,
        body_html=body_html,
        og_image=og_image,
        og_url=og_url,
        extra_body_end=lightbox_html,
        has_parts=True,
        active_nav="parts",
    )


# ---------------------------------------------------------------------------
# Unlisted Personal Parts & Items pages (/items/ and /items/<slug>/)
# ---------------------------------------------------------------------------

CONDITION_LABELS = {
    "new": "New",
    "used_like_new": "Used — Like New",
    "used_good": "Used — Good",
    "used_fair": "Used — Fair",
    "used": "Used",
    "refurbished": "Refurbished",
}

CATEGORY_LABELS = {
    "auto-parts": "Auto Parts",
    "family": "Family & Baby",
    "furniture": "Furniture",
    "home": "Home",
    "electronics": "Electronics",
    "clothing": "Clothing & Apparel",
    "entertainment": "Entertainment",
    "hobbies": "Hobbies",
    "sports": "Sports",
    "outdoor": "Outdoor",
    "toys": "Toys",
    "games": "Games",
    "garden": "Garden",
    "pet": "Pet Supplies",
    "office": "Office",
    "music": "Music & Instruments",
    "bikes": "Bikes",
    "miscellaneous": "Miscellaneous",
    "free": "Free",
}


def item_category_label(item: dict) -> str:
    explicit = (item.get("category_label") or "").strip()
    if explicit:
        return explicit
    raw = (item.get("category") or "miscellaneous").strip().lower()
    return CATEGORY_LABELS.get(raw, raw.replace("-", " ").title())


def item_condition_label(item: dict) -> str:
    explicit = (item.get("condition_label") or "").strip()
    if explicit:
        return explicit
    raw = (item.get("condition") or "").strip().lower()
    return CONDITION_LABELS.get(raw, raw.replace("_", " ").title())


def render_items_index(garage: dict, item_entries: list[dict]) -> str:
    categories: list[str] = []
    cat_counts: dict[str, int] = {}
    cards: list[str] = []
    index_payload: list[dict[str, object]] = []
    site_url = (garage.get("site_url") or "https://motoreau.com").rstrip("/")

    for entry in item_entries:
        item = entry["item"]
        slug = entry["slug"]
        photos = entry["photos"]
        title = (item.get("title") or slug).strip()
        brand = (item.get("brand") or "").strip()
        cat_label = item_category_label(item)
        cond_label = item_condition_label(item)
        fitment = (item.get("fitment") or "").strip()
        price_num = numeric_price(item.get("price"))
        price_str = "Free" if price_num == 0 else format_price(item.get("price"))
        price_text = (item.get("price_text") or "").strip()

        if cat_label not in cat_counts:
            categories.append(cat_label)
            cat_counts[cat_label] = 0
        cat_counts[cat_label] += 1

        if photos:
            cover = photos[0]
            media_html = (
                f'<img src="{e(slug)}/{e(cover["full"])}" alt="{e(title)}" loading="eager">'
                f'<span class="photo-count-pill">{len(photos)} photo{"s" if len(photos) != 1 else ""}</span>'
            )
        else:
            media_html = '<div class="card-placeholder"><span>Photos coming soon</span></div>'

        if price_str:
            price_html = f'<span class="card-price">{e(price_str)}</span>'
        elif price_text:
            price_html = f'<span class="card-price price-inquire">{e(price_text)}</span>'
        else:
            price_html = '<span class="card-price price-tbd">Price TBD</span>'

        sub_line = fitment or " ".join(b for b in (brand, str(item.get("model") or "").strip()) if b)
        meta_bits = [b for b in [cond_label, cat_label] if b]
        sub_html = f'<p class="card-sub">{e(sub_line)}</p>' if sub_line else ""
        meta_html = f'<p class="card-meta">{e(" • ".join(meta_bits))}</p>' if meta_bits else ""

        cards.append(
            f"""      <a class="car-card part-card" href="./{e(slug)}/" data-part-cat="{e(cat_label)}">
        <div class="card-media">
          {media_html}
          {status_badge(item.get("status") or "Available")}
        </div>
        <div class="card-body">
          <div class="card-top">
            <h2 class="card-title">{e(title)}</h2>
            {price_html}
          </div>
          {sub_html}
          {meta_html}
        </div>
      </a>"""
        )

        index_payload.append(
            {
                "listingId": (item.get("listing_id") or slug).strip(),
                "slug": slug,
                "itemType": (item.get("item_type") or "general").strip().lower(),
                "title": title,
                "url": f"{site_url}/items/{slug}/",
                "price": price_num,
                "priceType": (item.get("price_type") or ("free" if price_num == 0 else "obo")).strip(),
                "status": normalize_status(item.get("status") or "Available"),
                "category": (item.get("category") or "miscellaneous").strip(),
                "condition": item.get("condition"),
                "photosCount": len(photos),
                "lastUpdated": str(item.get("last_updated") or "").strip(),
            }
        )

    filter_html = ""
    if len(categories) > 1:
        pills = [f'<button type="button" class="filter-pill is-active" data-part-filter="all">All ({len(item_entries)})</button>']
        for cat in categories:
            pills.append(
                f'<button type="button" class="filter-pill" data-part-filter="{e(cat)}">{e(cat)} ({cat_counts[cat]})</button>'
            )
        filter_html = f'<div class="filter-bar parts-filter">{"".join(pills)}</div>'

    if cards:
        content_html = f"""      {filter_html}
      <div class="parts-grid">
{chr(10).join(cards)}
      </div>"""
    else:
        content_html = """      <div class="empty-state">
        <h2>No items listed right now</h2>
        <p class="muted">Check back soon.</p>
      </div>"""

    grid_html = f"""    <section class="container garage-section">
      <div class="home-hero">
        <h1>Personal Parts &amp; Items for Sale</h1>
        <p class="home-subhead">Local private-party items in Chippewa Falls, WI. Click any listing for full photos, specs, and pickup details.</p>
      </div>
{content_html}
    </section>"""

    extra_head = f'  <script type="application/json" id="motoreau-items-index">\n{safe_json_script({"items": index_payload})}\n  </script>'

    return render_page_shell(
        title="Personal Parts & Items — Chippewa Falls, WI",
        description="Private-party personal parts and items for sale in Chippewa Falls, WI.",
        asset_prefix="../",
        home_href="./",
        garage=garage,
        body_html=grid_html,
        og_url=f"{site_url}/items/",
        extra_head=extra_head,
        unlisted=True,
    )


def render_item_page(garage: dict, slug: str, item: dict, photos: list[dict]) -> str:
    title = (item.get("title") or slug).strip()
    brand = (item.get("brand") or "").strip()
    model = (item.get("model") or "").strip()
    fitment = (item.get("fitment") or "").strip()
    cond_label = item_condition_label(item)
    cat_label = item_category_label(item)
    shipping = (item.get("shipping") or "").strip()
    location = (item.get("location") or f"{DEFAULT_CITY}, {DEFAULT_STATE}").strip()
    price_num = numeric_price(item.get("price"))
    price_str = "Free" if price_num == 0 else format_price(item.get("price"))
    price_text = (item.get("price_text") or "").strip()
    price_type_raw = (item.get("price_type") or "").strip().lower()
    price_type_disp = {"firm": "Firm", "obo": "OBO", "free": "Free"}.get(price_type_raw, "")
    price_note = (item.get("price_note") or (price_type_disp if price_num and price_type_disp else "")).strip()

    fb_url = safe_url(item.get("facebook_url") or "")
    contact_email = (item.get("contact_email") or garage.get("footer_sales_email") or "sales@motoreau.com").strip()
    email_subject = (item.get("email_subject") or f"{title} Inquiry").strip()
    mailto_href = f"mailto:{contact_email}?subject={quote(email_subject)}" if contact_email else ""
    email_cta_label = (item.get("email_cta_label") or f"Email {contact_email}").strip() if contact_email else ""
    contact_hint = (
        item.get("contact_hint")
        or f"Questions or want to arrange pickup? Email {contact_email} or message on Facebook Marketplace."
    ).strip()

    def cta_button(label: str = "Message on Facebook", extra_cls: str = "", mobile: bool = False) -> str:
        if fb_url:
            return (
                f'<a class="btn btn-primary {extra_cls}" href="{e(fb_url)}" '
                f'target="_blank" rel="noopener noreferrer">{e(label)}</a>'
            )
        if mailto_href:
            btn_text = "Email Seller" if mobile else email_cta_label
            return f'<a class="btn btn-primary {extra_cls}" href="{e(mailto_href)}">{e(btn_text)}</a>'
        return f'<span class="btn btn-disabled {extra_cls}" aria-disabled="true">Contact Coming Soon</span>'

    secondary_email_btn = (
        f'<a class="btn btn-secondary btn-block" href="{e(mailto_href)}">Email {e(contact_email)}</a>'
        if (fb_url and mailto_href)
        else ""
    )

    if photos:
        hero = photos[0]
        w_attr = f' width="{hero["width"]}"' if hero["width"] else ""
        h_attr = f' height="{hero["height"]}"' if hero["height"] else ""
        preview_thumbs = []
        for idx, ph in enumerate(photos[1:5], start=1):
            is_last_more = idx == 4 and len(photos) > 5
            overlay = f'<span class="more-overlay">+{len(photos) - 5} more</span>' if is_last_more else ""
            preview_thumbs.append(
                f'<button type="button" class="hero-thumb" data-lightbox-index="{idx}" aria-label="View photo {idx + 1}">'
                f'<img src="{e(ph["thumb"])}" alt="{e(ph["caption"] or f"{title} photo {idx + 1}")}" loading="eager">'
                f"{overlay}</button>"
            )
        side_grid = f'<div class="hero-side">{"".join(preview_thumbs)}</div>' if preview_thumbs else ""
        hero_html = f"""    <section class="gallery-hero-wrap container">
      <div class="gallery-hero{' gallery-hero-solo' if not preview_thumbs else ''}">
        <button type="button" class="hero-main" data-lightbox-index="0" aria-label="View main photo">
          <img src="{e(hero["full"])}" alt="{e(hero["caption"] or title)}"{w_attr}{h_attr}>
          <span class="view-all-pill">View all {len(photos)} photo{'s' if len(photos) != 1 else ''}</span>
        </button>
        {side_grid}
      </div>
    </section>"""
    else:
        hero_html = """    <section class="gallery-hero-wrap container">
      <div class="hero-placeholder">
        <p class="hero-placeholder-title">Photos coming soon</p>
        <p class="muted">Item photos will be posted here shortly.</p>
      </div>
    </section>"""

    facts: list[tuple[str, str]] = []
    if cond_label:
        facts.append(("Condition", cond_label))
    if cat_label:
        facts.append(("Category", cat_label))
    if fitment:
        facts.append(("Fitment", fitment))
    elif brand:
        facts.append(("Brand", f"{brand} {model}".strip() if model else brand))
    if shipping:
        facts.append(("Pickup / Shipping", shipping))
    elif location:
        facts.append(("Location", location))

    facts_html = ""
    if facts:
        items_html = "".join(
            f'<div class="fact"><span class="fact-label">{e(k)}</span><span class="fact-val">{e(v)}</span></div>'
            for k, v in facts
        )
        facts_html = f'<div class="facts-strip">{items_html}</div>'

    desc_raw = item.get("description") or []
    desc_paras = [desc_raw.strip()] if isinstance(desc_raw, str) and desc_raw.strip() else [str(p).strip() for p in desc_raw if str(p).strip()]
    desc_html = ""
    if desc_paras:
        p_tags = "".join(f"<p>{e(p)}</p>" for p in desc_paras)
        desc_html = f"""      <section class="card section-card">
        <h2>Details</h2>
        <div class="prose">{p_tags}</div>
      </section>"""

    # Features / Included / Flaws cards
    good_items = [str(x).strip() for x in (item.get("features") or []) if str(x).strip()]
    inc_items = [str(x).strip() for x in (item.get("included") or []) if str(x).strip()]
    flaw_items = [str(x).strip() for x in (item.get("missing_or_flaws") or []) if str(x).strip()]
    list_cols: list[str] = []
    if good_items or inc_items:
        combined = good_items + [f"Includes: {x}" for x in inc_items]
        lis = "".join(f"<li>{e(x)}</li>" for x in combined)
        heading = "Features &amp; Included" if (good_items and inc_items) else ("Features" if good_items else "What's Included")
        list_cols.append(f'<div class="card section-card"><h2>{heading}</h2><ul class="bullet-list list-good">{lis}</ul></div>')
    if flaw_items:
        lis = "".join(f"<li>{e(x)}</li>" for x in flaw_items)
        list_cols.append(f'<div class="card section-card"><h2>Known Flaws / Notes</h2><ul class="bullet-list list-flaw">{lis}</ul></div>')
    lists_html = (
        f'<div class="two-col{" single-col" if len(list_cols) == 1 else ""}">{"".join(list_cols)}</div>'
        if list_cols
        else ""
    )

    # Structured specs / item info table
    detail_rows: list[tuple[str, str]] = []
    if brand:
        detail_rows.append(("Brand", brand))
    if model:
        detail_rows.append(("Model", model))
    if item.get("age_range"):
        detail_rows.append(("Age Range", str(item["age_range"]).strip()))
    if item.get("weight_limit"):
        detail_rows.append(("Weight Limit", str(item["weight_limit"]).strip()))
    if item.get("dimensions"):
        detail_rows.append(("Dimensions", str(item["dimensions"]).strip()))
    if item.get("manufacture_date"):
        detail_rows.append(("Manufacture Date", str(item["manufacture_date"]).strip()))
    if item.get("expiration_date"):
        detail_rows.append(("Expiration Date", str(item["expiration_date"]).strip()))
    if "cleaned" in item and item["cleaned"] is not None:
        detail_rows.append(("Cleaned", "Yes" if item["cleaned"] else "No"))
    if "smoke_free_home" in item and item["smoke_free_home"] is not None:
        detail_rows.append(("Smoke-Free Home", "Yes" if item["smoke_free_home"] else "No"))
    if "pet_free_home" in item and item["pet_free_home"] is not None:
        detail_rows.append(("Pet-Free Home", "Yes" if item["pet_free_home"] else "No"))
    seen_keys = {k.lower() for k, _ in detail_rows}
    for k, v in (item.get("details") or {}).items():
        if str(v or "").strip() and k.lower() not in seen_keys:
            detail_rows.append((k, str(v).strip()))
            seen_keys.add(k.lower())

    details_html = ""
    if detail_rows:
        rows = "".join(f'<div class="spec-row"><dt>{e(k)}</dt><dd>{e(v)}</dd></div>' for k, v in detail_rows)
        details_html = f"""      <section class="card section-card">
        <h2>Item Info</h2>
        <dl class="specs-grid">{rows}</dl>
      </section>"""

    gallery_html = ""
    if len(photos) > 1:
        thumb_parts: list[str] = []
        for i, ph in enumerate(photos):
            cap_html = f'<span class="gallery-cap">{e(ph["caption"])}</span>' if ph["caption"] else ""
            thumb_parts.append(
                f'<button type="button" class="gallery-item" data-lightbox-index="{i}" aria-label="View photo {i + 1}">'
                f'<img src="{e(ph["thumb"])}" alt="{e(ph["caption"] or f"{title} photo {i + 1}")}" loading="lazy">'
                f"{cap_html}</button>"
            )
        gallery_html = f"""      <section class="card section-card" id="photos">
        <div class="section-head">
          <h2>All Photos <span class="count-muted">({len(photos)})</span></h2>
        </div>
        <div class="photo-grid">{"".join(thumb_parts)}</div>
      </section>"""

    # Videos section (YouTube or direct local .mp4/.webm)
    video_cards: list[str] = []
    for v in item.get("videos") or []:
        if isinstance(v, str):
            v_url, v_title, v_poster, v_orient = v.strip(), "Demo Video", "", ""
        else:
            v_url = (v.get("url") or "").strip()
            v_title = (v.get("title") or "Video").strip()
            v_poster = (v.get("poster") or "").strip()
            v_orient = (v.get("orientation") or "").strip().lower()
        if not v_url:
            continue
        vid = extract_youtube_id(v_url)
        if vid:
            video_cards.append(
                f'<div class="video-item">'
                f'<div class="video-frame">'
                f'<iframe src="https://www.youtube-nocookie.com/embed/{e(vid)}?rel=0" '
                f'title="{e(v_title)}" loading="lazy" '
                f'allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" '
                f'allowfullscreen></iframe>'
                f"</div>"
                f'<p class="video-title">{e(v_title)}</p>'
                f"</div>"
            )
        elif Path(urlparse(v_url).path).suffix.lower() in {".mp4", ".webm", ".mov"} and not v_url.startswith(("javascript:", "data:")):
            poster_attr = f' poster="{e(v_poster)}"' if v_poster else ""
            src_url = v_url if ("#" in v_url or v_poster) else f"{v_url}#t=0.001"
            frame_cls = "video-frame video-native video-portrait" if v_orient == "portrait" else "video-frame video-native"
            item_cls = "video-item video-item-portrait" if v_orient == "portrait" else "video-item"
            mime = "video/webm" if Path(urlparse(v_url).path).suffix.lower() == ".webm" else "video/mp4"
            video_cards.append(
                f'<div class="{item_cls}">'
                f'<div class="{frame_cls}">'
                f'<video controls playsinline preload="metadata"{poster_attr}>'
                f'<source src="{e(src_url)}" type="{mime}">'
                f"</video>"
                f"</div>"
                f'<p class="video-title">{e(v_title)}</p>'
                f"</div>"
            )
    videos_html = ""
    if video_cards:
        videos_html = f"""      <section class="card section-card" id="videos">
        <h2>Video{'s' if len(video_cards) != 1 else ''}</h2>
        <div class="video-grid">{"".join(video_cards)}</div>
      </section>"""

    if price_str:
        price_block = f'<div class="price-val">{e(price_str)}</div>'
    elif price_text:
        price_block = f'<div class="price-val price-inquire">{e(price_text)}</div>'
    else:
        price_block = '<div class="price-val price-tbd">Price TBD</div>'
    if price_note:
        price_block += f'<div class="price-note">{e(price_note)}</div>'

    subtitle_bits = [b for b in [brand, model, fitment] if b]
    subtitle_line = " • ".join(subtitle_bits)

    body_html = f"""    <div class="container breadcrumb-row">
      <a class="back-link" href="../">&larr; All personal items</a>
      <button type="button" class="btn-ghost" data-copy-link>Copy link</button>
    </div>

    <section class="container title-bar">
      <div class="title-left">
        <div class="title-badges">
          {status_badge(item.get("status") or "Available")}
          {f'<span class="loc-pill">{e(location)}</span>' if location else ''}
        </div>
        <h1>{e(title)}</h1>
        {f'<p class="title-sub">{e(subtitle_line)}</p>' if subtitle_line else ''}
      </div>
      <div class="title-right">
        <div class="price-box">{price_block}</div>
        <div class="title-actions">
          {cta_button()}
        </div>
      </div>
    </section>

{hero_html}

    <div class="container listing-body">
      {facts_html}
      <div class="listing-layout">
        <div class="listing-main">
{desc_html}
{lists_html}
{details_html}
{videos_html}
{gallery_html}
        </div>
        <aside class="listing-aside">
          <div class="card contact-card">
            <div class="contact-price">{price_block}</div>
            <p class="contact-title">{e(title)}</p>
            {f'<p class="muted contact-meta">{e(" • ".join(b for b in [cond_label, location] if b))}</p>' if (cond_label or location) else ''}
            {cta_button("View on Facebook Marketplace", "btn-block")}
            {secondary_email_btn}
            <button type="button" class="btn btn-secondary btn-block" data-copy-link>Copy listing link</button>
            <p class="contact-hint">{e(contact_hint)}</p>
          </div>
        </aside>
      </div>
    </div>

    <div class="mobile-bar">
      <div class="mobile-bar-price">
        <strong>{e(price_str or price_text or "Price TBD")}</strong>
        {f'<span>{e(cond_label or location)}</span>' if (cond_label or location) else ''}
      </div>
      {cta_button("Message on FB", "btn-sm", mobile=True)}
    </div>"""

    gallery_json = json.dumps(
        [{"src": p["full"], "caption": p["caption"], "alt": p["caption"] or f"{title} photo {i + 1}"} for i, p in enumerate(photos)],
        ensure_ascii=False,
    ).replace("<", "\\u003c")

    lightbox_html = f"""  <script type="application/json" id="gallery-data">{gallery_json}</script>
  <div class="lightbox" id="lightbox" hidden aria-modal="true" role="dialog" aria-label="Photo viewer">
    <button type="button" class="lb-close" id="lb-close" aria-label="Close">&times;</button>
    <button type="button" class="lb-nav lb-prev" id="lb-prev" aria-label="Previous photo">&#8249;</button>
    <figure class="lb-stage">
      <img id="lb-img" src="" alt="">
      <figcaption class="lb-caption-bar">
        <span id="lb-counter"></span>
        <span id="lb-caption"></span>
      </figcaption>
    </figure>
    <button type="button" class="lb-nav lb-next" id="lb-next" aria-label="Next photo">&#8250;</button>
  </div>"""

    site_url = (garage.get("site_url") or "https://motoreau.com").rstrip("/")
    og_image = f"{site_url}/items/{slug}/{photos[0]['full']}" if photos else ""
    og_url = f"{site_url}/items/{slug}/"
    desc_bits = [b for b in [title, price_str or price_text, cond_label, location] if b]
    extra_head = build_item_structured_data(garage, slug, item, photos)

    return render_page_shell(
        title=f"{title} — Personal Items",
        description=" • ".join(desc_bits),
        asset_prefix="../../",
        home_href="../",
        garage=garage,
        body_html=body_html,
        og_image=og_image,
        og_url=og_url,
        extra_head=extra_head,
        extra_body_end=lightbox_html,
        unlisted=True,
    )


# ---------------------------------------------------------------------------
# List With Us page (/list/)
# ---------------------------------------------------------------------------

def render_list_page(garage: dict, has_parts: bool = False) -> str:
    list_email = (garage.get("footer_sales_email") or "sales@motoreau.com").strip()
    site_url = (garage.get("site_url") or "").rstrip("/")

    def pkg_mailto(subject: str) -> str:
        return f"mailto:{list_email}?subject={quote(subject)}"

    body_html = f"""    <section class="container list-page">
      <div class="list-hero">
        <h1>Sell it like an enthusiast, not a classified ad.</h1>
        <p class="list-lead">
          Motoreau is a handpicked showcase for enthusiast cars in Wisconsin. Every listing gets the treatment most private-party ads skip: a full photo gallery, categorized modifications, maintenance history, honest known-flaws disclosure, and specs a real buyer actually wants. Buyers deal directly with the seller &mdash; no dealer games, no pressure.
        </p>
      </div>

      <section class="list-section" id="packages">
        <h2 class="list-section-title">Packages</h2>
        <div class="pkg-grid">
          <div class="card pkg-card">
            <div class="pkg-head">
              <h3>Listing + Inquiry Screening</h3>
              <div class="pkg-price">$399</div>
            </div>
            <ul class="bullet-list list-good pkg-list">
              <li>Full motoreau.com listing page (gallery, specs, mods, maintenance, flaws)</li>
              <li>Written from your notes and records &mdash; you approve it before it goes live</li>
              <li>Listing stays live until it sells, with price/status updates and periodic availability check-ins included</li>
              <li>90 days of inquiry screening included: spam and lowball noise filtered out, questions already covered in the listing answered, serious buyers forwarded to you with a summary. You handle price, offers, test drives, and the sale itself.</li>
              <li>After 90 days: extend inquiry screening ($99 / 30 days or $149 / 60 days), or switch inquiries directly to you at no extra charge</li>
              <li>Share-ready link for Marketplace, forums, and groups</li>
            </ul>
            <a class="btn btn-secondary btn-block pkg-cta" href="{e(pkg_mailto('Motoreau Listing + Inquiry Screening ($399)'))}">Start with Listing + Screening</a>
          </div>

          <div class="card pkg-card pkg-featured">
            <span class="pkg-pop-badge">Most Popular</span>
            <div class="pkg-head">
              <h3>Listing + Photography + Screening</h3>
              <div class="pkg-price">$699</div>
            </div>
            <ul class="bullet-list list-good pkg-list">
              <li>Everything in Listing + Inquiry Screening</li>
              <li>On-location photo shoot in the Chippewa Valley (30+ edited photos: exterior, interior, engine bay, details, flaws)</li>
              <li>Same photographer standard as the cars on this site</li>
            </ul>
            <a class="btn btn-primary btn-block pkg-cta" href="{e(pkg_mailto('Motoreau Listing + Photography + Screening ($699)'))}">Book Full Package</a>
          </div>

          <div class="card pkg-card">
            <div class="pkg-head">
              <h3>Photography Only</h3>
              <div class="pkg-price">$299</div>
            </div>
            <ul class="bullet-list list-good pkg-list">
              <li>On-location shoot in the Chippewa Valley (30+ edited photos)</li>
              <li>Delivered for your own ads anywhere</li>
              <li>Same detail-focused standard as the cars on this site</li>
            </ul>
            <a class="btn btn-secondary btn-block pkg-cta" href="{e(pkg_mailto('Motoreau Photography Only ($299)'))}">Book Photography Only</a>
          </div>
        </div>

        <div class="card section-card terms-card">
          <p>
            Travel beyond ~20 miles of Chippewa Falls is quoted per job. Fees are for listing and photography services and are due before work begins; they are not contingent on the vehicle selling. <strong>Motoreau is not a dealer</strong> and does not negotiate sales or handle payment or titles &mdash; buyers and sellers deal directly with each other.
          </p>
        </div>
      </section>

      <section class="list-section">
        <div class="card perf-card curated-card">
          <div class="section-head">
            <h2>Not every car gets listed.</h2>
          </div>
          <p class="perf-summary">
            Handpicked means clean title (or honestly disclosed otherwise), real maintenance records, and a seller willing to disclose flaws up front. If it's not a fit, we'll say so before taking your money.
          </p>
        </div>
      </section>

      <section class="list-section" id="how-it-works">
        <h2 class="list-section-title">How it works</h2>
        <div class="steps-grid">
          <div class="card step-card">
            <span class="step-num">01</span>
            <h3>Send your car details</h3>
            <p>Email <a class="inline-link" href="{e(pkg_mailto('Motoreau Listing Inquiry'))}">{e(list_email)}</a> with the car, photos if you have them, and records.</p>
          </div>
          <div class="card step-card">
            <span class="step-num">02</span>
            <h3>Confirm package &amp; schedule</h3>
            <p>We agree on the package and shoot/listing date; fee paid up front.</p>
          </div>
          <div class="card step-card">
            <span class="step-num">03</span>
            <h3>Review &amp; approve</h3>
            <p>You approve the listing before it goes live.</p>
          </div>
          <div class="card step-card">
            <span class="step-num">04</span>
            <h3>Screened buyers, direct sale</h3>
            <p>We screen the inquiries and forward the serious buyers. You set the price and close the deal directly.</p>
          </div>
        </div>
      </section>

      <section class="list-section" id="recommended-services">
        <div class="card section-card services-card">
          <h2>Need it detailed or inspected first?</h2>
          <p class="services-lead">
            A clean car photographs better and sells faster, and a pre-purchase inspection protects buyers and sellers alike. Below is a local Chippewa Valley detailer that enthusiasts here use &mdash; and if you're looking for an independent shop for a pre-purchase inspection, just ask when you book your listing or email <a class="inline-link" href="{e(pkg_mailto('Local Shop Recommendation'))}">{e(list_email)}</a>.
          </p>

          <a class="rec-card" href="https://www.facebook.com/TwoStepDetailing" target="_blank" rel="noopener noreferrer">
            <div class="rec-media">
              <img src="../assets/two-step-detailing.jpg" alt="Two Step Detailing — Paint Correction, Ceramic Coatings, Wheel &amp; Glass Coatings" width="1024" height="576" loading="lazy">
            </div>
            <div class="rec-body">
              <span class="rec-kicker">Friendly Local Recommendation</span>
              <h3>Two Step Detailing</h3>
              <p class="rec-services">Detailing &middot; Paint Correction &middot; Ceramic, Wheel &amp; Glass Coatings</p>
              <p class="rec-desc">A trusted local shop in the Chippewa Valley worth checking out if you want your car looking its best before a photo shoot or sale.</p>
              <span class="rec-cta">Visit on Facebook &rarr;</span>
            </div>
          </a>

          <p class="services-disclaimer">
            Recommended providers are independent businesses shared strictly as a friendly local recommendation &mdash; Motoreau has no partnership, affiliation, or referral arrangement with them and does not offer discounts on their services. Any detailing or inspection work is contracted and paid directly between you and the provider; Motoreau does not perform, supervise, or guarantee their work, pricing, or findings, and an inspection report is the inspector's opinion at that time, not a warranty on the vehicle.
          </p>
        </div>
      </section>

      <section class="list-cta-box card section-card">
        <div>
          <h2>Ready to list your car?</h2>
          <p class="muted">Send a quick note with year, make, model, mileage, and what makes it special.</p>
        </div>
        <a class="btn btn-primary" href="{e(pkg_mailto('Motoreau Listing Inquiry'))}">Email {e(list_email)}</a>
      </section>
    </section>"""

    return render_page_shell(
        title=f"List a Car — {garage.get('title') or 'Motoreau'}",
        description="Sell your enthusiast car properly on Motoreau. Listing packages, photography, and transparent private-party showcases in Wisconsin.",
        asset_prefix="../",
        home_href="../",
        garage=garage,
        body_html=body_html,
        og_url=f"{site_url}/list/" if site_url else "",
        has_parts=has_parts,
        active_nav="list",
    )


# ---------------------------------------------------------------------------
# Main build
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="Build the static garage site into docs/.")
    parser.add_argument("--sync-photos", action="store_true", help="Remove processed photos deleted from inbox/<slug>/.")
    parser.add_argument("--force-photos", action="store_true", help="Re-process all photos in inbox/.")
    args = parser.parse_args()

    if not GARAGE_JSON.is_file():
        print(f"Error: missing {GARAGE_JSON}", file=sys.stderr)
        return 1

    garage = json.loads(GARAGE_JSON.read_text(encoding="utf-8"))
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    (DOCS_DIR / ".nojekyll").write_text("", encoding="utf-8")

    custom_domain = (garage.get("custom_domain") or "").strip()
    cname_path = DOCS_DIR / "CNAME"
    if custom_domain:
        cname_path.write_text(custom_domain, encoding="utf-8")
    elif cname_path.exists():
        cname_path.unlink()

    # Copy shared assets into docs/assets/
    assets_out = DOCS_DIR / "assets"
    if ASSETS_SRC_DIR.is_dir():
        assets_out.mkdir(parents=True, exist_ok=True)
        for f in ASSETS_SRC_DIR.iterdir():
            if f.is_file() and not f.name.startswith("."):
                shutil.copy2(f, assets_out / f.name)

    entries: list[dict] = []
    if CARS_DIR.is_dir():
        for car_dir in sorted(CARS_DIR.iterdir()):
            car_file = car_dir / "car.json"
            if not car_dir.is_dir() or not car_file.is_file():
                continue
            car = json.loads(car_file.read_text(encoding="utf-8"))
            if car.get("published") is False:
                print(f"[skip] {car_dir.name} (published: false)")
                continue
            slug = (car.get("slug") or car_dir.name).strip()
            print(f"[car] {slug}: {car_title(car)}")
            photos = process_photos(slug, car, sync_photos=args.sync_photos, force_photos=args.force_photos)
            mods = load_mods(car_dir.name)
            entries.append({"slug": slug, "car": car, "photos": photos, "mods": mods})

    entries.sort(key=lambda x: (x["car"].get("order", 999), -(x["car"].get("year") or 0), x["slug"]))

    part_entries: list[dict] = []
    if PARTS_JSON.is_file():
        raw_parts = json.loads(PARTS_JSON.read_text(encoding="utf-8"))
        for part in raw_parts:
            if not isinstance(part, dict) or part.get("published") is False:
                continue
            p_slug = (part.get("slug") or slugify_stem(part.get("title") or "part")).strip()
            print(f"[part] {p_slug}: {part.get('title') or p_slug}")
            p_photos = process_photos(
                p_slug,
                part,
                sync_photos=args.sync_photos,
                force_photos=args.force_photos,
                inbox_dir=INBOX_DIR / "parts" / p_slug,
                photos_dir=DOCS_DIR / "parts" / p_slug / "photos",
            )
            part_entries.append({"slug": p_slug, "part": part, "photos": p_photos})

    part_entries.sort(key=lambda x: (x["part"].get("order", 999), (x["part"].get("title") or x["slug"]).lower()))
    has_parts = len(part_entries) > 0

    for item in entries:
        out_dir = DOCS_DIR / item["slug"]
        out_dir.mkdir(parents=True, exist_ok=True)
        page_html = render_car_page(garage, item["slug"], item["car"], item["photos"], item["mods"], has_parts=has_parts)
        (out_dir / "index.html").write_text(page_html, encoding="utf-8")
        print(f"  -> docs/{item['slug']}/index.html ({len(item['photos'])} photos, {len(item['mods'])} mods)")

    if has_parts:
        parts_out_root = DOCS_DIR / "parts"
        parts_out_root.mkdir(parents=True, exist_ok=True)
        for item in part_entries:
            out_dir = parts_out_root / item["slug"]
            out_dir.mkdir(parents=True, exist_ok=True)
            part_html = render_part_page(garage, item["slug"], item["part"], item["photos"])
            (out_dir / "index.html").write_text(part_html, encoding="utf-8")
            print(f"  -> docs/parts/{item['slug']}/index.html ({len(item['photos'])} photos)")
        (parts_out_root / "index.html").write_text(render_parts_index(garage, part_entries), encoding="utf-8")
    elif (DOCS_DIR / "parts").exists():
        shutil.rmtree(DOCS_DIR / "parts")

    item_entries: list[dict] = []
    if ITEMS_JSON.is_file():
        raw_items = json.loads(ITEMS_JSON.read_text(encoding="utf-8"))
        for item in raw_items:
            if not isinstance(item, dict) or item.get("published") is False:
                continue
            i_slug = (item.get("slug") or slugify_stem(item.get("title") or "item")).strip()
            print(f"[item] {i_slug}: {item.get('title') or i_slug}")
            i_photos = process_photos(
                i_slug,
                item,
                sync_photos=args.sync_photos,
                force_photos=args.force_photos,
                inbox_dir=INBOX_DIR / "items" / i_slug,
                photos_dir=DOCS_DIR / "items" / i_slug / "photos",
            )
            item_entries.append({"slug": i_slug, "item": item, "photos": i_photos})

    item_entries.sort(key=lambda x: (x["item"].get("order", 999), (x["item"].get("title") or x["slug"]).lower()))

    if item_entries:
        items_out_root = DOCS_DIR / "items"
        items_out_root.mkdir(parents=True, exist_ok=True)
        active_item_slugs = {entry["slug"] for entry in item_entries}
        for existing in list(items_out_root.iterdir()):
            if existing.is_dir() and existing.name not in active_item_slugs:
                shutil.rmtree(existing)
        for entry in item_entries:
            out_dir = items_out_root / entry["slug"]
            out_dir.mkdir(parents=True, exist_ok=True)
            item_html = render_item_page(garage, entry["slug"], entry["item"], entry["photos"])
            (out_dir / "index.html").write_text(item_html, encoding="utf-8")
            print(f"  -> docs/items/{entry['slug']}/index.html ({len(entry['photos'])} photos)")
        (items_out_root / "index.html").write_text(render_items_index(garage, item_entries), encoding="utf-8")
    elif (DOCS_DIR / "items").exists():
        shutil.rmtree(DOCS_DIR / "items")

    list_out = DOCS_DIR / "list"
    list_out.mkdir(parents=True, exist_ok=True)
    (list_out / "index.html").write_text(render_list_page(garage, has_parts=has_parts), encoding="utf-8")

    index_html = render_garage_index(garage, entries, has_parts=has_parts)
    (DOCS_DIR / "index.html").write_text(index_html, encoding="utf-8")

    # SEO: robots.txt & sitemap.xml (strictly excludes unlisted /items/)
    site_url = (garage.get("site_url") or "https://motoreau.com").rstrip("/")
    today = date.today().isoformat()
    robots_txt = f"User-agent: *\nAllow: /\nDisallow: /items/\n\nSitemap: {site_url}/sitemap.xml\n"
    (DOCS_DIR / "robots.txt").write_text(robots_txt, encoding="utf-8")

    sitemap_urls: list[tuple[str, str, str]] = [
        (f"{site_url}/", "1.0", "weekly"),
        (f"{site_url}/list/", "0.8", "monthly"),
    ]
    for item in entries:
        sitemap_urls.append((f"{site_url}/{item['slug']}/", "0.9", "weekly"))
    if has_parts:
        sitemap_urls.append((f"{site_url}/parts/", "0.6", "weekly"))
        for item in part_entries:
            sitemap_urls.append((f"{site_url}/parts/{item['slug']}/", "0.6", "weekly"))

    url_entries = "\n".join(
        f"  <url>\n    <loc>{e(loc)}</loc>\n    <lastmod>{today}</lastmod>\n    <changefreq>{freq}</changefreq>\n    <priority>{prio}</priority>\n  </url>"
        for loc, prio, freq in sitemap_urls
    )
    sitemap_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{url_entries}\n"
        "</urlset>\n"
    )
    (DOCS_DIR / "sitemap.xml").write_text(sitemap_xml, encoding="utf-8")

    print(f"[done] Built {len(entries)} car(s), {len(part_entries)} part(s), {len(item_entries)} unlisted item(s), /list/, robots.txt, and sitemap.xml into docs/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
