# Motoreau (`motoreau.com`)

Zero-dependency static website for curated enthusiast vehicles and automotive parts in the Chippewa Valley and across Wisconsin. Builds into `docs/` using relative links for GitHub Pages (and portable to Cloudflare Pages with zero changes).

See [proposals/000-current-state-and-roadmap.md](proposals/000-current-state-and-roadmap.md) for the full architecture, brand/compliance guardrails, and roadmap, and [AGENTS.md](AGENTS.md) for AI coding agent conventions.

## Project Layout

- `garage.json` — Site title, homepage headline/subhead, custom domain (`motoreau.com`), and footer email settings.
- `cars/<slug>/car.json` — Vehicle listing details, specs, history, performance, plain-English notes, highlights, known flaws, maintenance, videos, Instagram, and Facebook Marketplace URL.
- `cars/<slug>/mods.csv` — Modifications table (`Category,Part,Brand,Notes,Cost`).
- `items/items.json` — Unlisted personal parts & general items catalog (generates `noindex` pages at `/items/` and `/items/<slug>/` with WillAIm Marketplace JSON, unlinked from Motoreau nav).
- `inbox/<slug>/` & `inbox/items/<slug>/` — Raw source photos (`.heic`, `.jpg`, `.png`, etc.). **Ignored by git** so originals and GPS metadata are never committed.
- `assets/` — Shared CSS, JS (lightbox, filters, copy-link), and SVG favicon copied into `docs/assets/`.
- `proposals/` — Architecture records and feature proposals (kept outside `docs/` so they are not published to `motoreau.com`).
- `build.py` — Resizes photos, fixes orientation, strips EXIF/GPS metadata, and generates `docs/`.
- `docs/` — Generated static site published to `https://motoreau.com/`.

## Common Commands

### Build site & process new photos
```bash
python3 build.py
```
- Resizes photos to max 1600px (full / card covers) and 600px (gallery thumbnails) JPEGs.
- Strips all EXIF/GPS/XMP/IPTC/comment metadata while preserving ICC color profiles.
- Use `python3 build.py --sync-photos` to delete processed photos removed from `inbox/`.
- Use `python3 build.py --force-photos` to re-process all photos in `inbox/`.

### Preview locally
```bash
python3 -m http.server --directory docs 8000
```
Open `http://localhost:8000` in your browser.
