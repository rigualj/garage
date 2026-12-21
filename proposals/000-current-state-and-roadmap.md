# Proposal 000: Motoreau Current State, Architecture & Roadmap

- **Status:** Accepted (Living Baseline)
- **Date:** 2026-12-21
- **Live Site:** https://motoreau.com/

## 1. Purpose & Positioning

**Motoreau (`motoreau.com`)** is a small, handpicked showcase board for enthusiast-owned vehicles and automotive parts in the Chippewa Valley and across Wisconsin. *(Rebranded from the original launch name per [Proposal 001](001-rebrand-to-motoreau.md).)*

It exists to solve a common private-party problem: Facebook Marketplace and standard classifieds heavily compress photos, bury mod lists, and attract low-effort noise. Motoreau gives every featured vehicle a fast, mobile-first, shareable showcase page with high-resolution galleries, categorized modifications, maintenance history, plain-English ownership notes, and up-front disclosure of known flaws.

### Service Model & Legal Boundaries (Wisconsin)
Motoreau operates strictly as an **automotive listing, photography, and inquiry-screening service**—**not** a motor vehicle dealer, consignment lot, or broker (see Wis. Stat. § 218.0114 / Wis. Admin. Code Trans 138–139):
- Flat-fee packages paid up front, never contingent on a vehicle selling:
  - **Listing + Inquiry Screening — $399** (listing stays live until sold with periodic availability check-ins and price/status updates; includes 90 days of inquiry screening—spam/lowball filtering, serious buyers forwarded with a summary; extendable after 90 days at **$99 / 30 days** or **$149 / 60 days**, or switch inquiries directly to the seller at no extra charge)
  - **Listing + Photography + Screening — $699** *(Most Popular)* (everything above + on-location Chippewa Valley shoot, 30+ edited photos; travel beyond ~20 miles of Chippewa Falls quoted per job)
  - **Photography Only — $299** (shoot + edited gallery delivered for the seller's own ads)
- Motoreau does **not** negotiate sales, handle payments/deposits, hold titles, or represent itself as a dealer or broker. Buyers and sellers handle price, test drives, payment, and title transfer directly.
- Recommended local detailers and independent PPI shops are independent businesses with no partnership, affiliation, referral fee, discount, warranty, or supervision by Motoreau (currently features **Two Step Detailing** as an unpaid friendly local recommendation with permission).

## 2. Current Live State

### Pages Generated into `docs/` (~54 MB total)
- `/` — Homepage intro (*"Wisconsin enthusiast cars, listed properly."*) + side-by-side 2-column vehicle grid (Retina-sharp 1600px covers).
- `/2014-s4/` — **2014 Audi S4 Premium Plus (B8.5)** (`Available`, `$19,000`, 34 photos, 18 categorized mods, 720p portrait cold-start MP4 video, plain-English E40 tune section, history bar, maintenance, known flaws).
- `/s6/` — **2017 Audi S6 Prestige (C7.5)** (`Open to Offers`, `$24k–$26k` anchor, 23 photos, 5 mods, 720p portrait cold-start MP4 video, IE published rating disclaimer, history bar, known flaws card).
- `/parts/` & `/parts/snow-stage2-wmi/` — Car parts index (with category filter pills) + **Snow Performance Stage 2 WMI Kit** (`$450`, awaiting photos).
- `/list/` — Services & packages page (`Listing + Inquiry Screening`, `Listing + Photography + Screening`, `Photography Only`), live-until-sold + 90-day screening renewal terms, curation standards, 4-step workflow, and Recommended Services section (featuring **Two Step Detailing** + PPI shop referrals).

### Hosting, DNS, Analytics & Email
- **Hosting:** GitHub Pages serving `main` → `/docs` (with `docs/.nojekyll` and `docs/CNAME`). All internal links use relative paths so the exact same `docs/` output can also deploy to Cloudflare Pages with zero code changes if the repo ever needs to become private.
- **Domain & SSL:** `motoreau.com` registered on GoDaddy (`4` apex `A` records pointing to GitHub Pages `185.199.108–111.153` + `www` `CNAME` → `rigualj.github.io`), Let's Encrypt HTTPS certificate enforced once provisioned.
- **Analytics:** Cloudflare Web Analytics (`cloudflare_analytics_token` in `garage.json`) injected across all generated pages—privacy-friendly, no cookie banner, tracks per-listing pageviews and referrers.
- **Email (iCloud+ Custom Email Domain):**
  - `sales@motoreau.com` — Buyer inquiries on vehicles/parts, listing-package inquiries, and detailer/PPI recommendation requests.
  - `info@motoreau.com` — Footer *"for all other inquiries"*.

## 3. Technical Architecture

Zero-framework, zero-runtime-dependency static site built with Python 3 stdlib + macOS `sips`:

```text
.
├── garage.json              # Site title, copy, domain, footer emails
├── build.py                 # Static site generator + photo processor
├── assets/                  # Source CSS, JS (lightbox/filters/copy), SVG favicon
├── cars/<slug>/
│   ├── car.json             # Structured listing data
│   └── mods.csv             # Modifications table (Category,Part,Brand,Notes,Cost)
├── parts/parts.json         # Car parts catalog (auto-enables /parts/ nav when non-empty)
├── inbox/                   # Raw full-res photos (gitignored — NEVER committed)
│   ├── <car-slug>/
│   └── parts/<part-slug>/
├── proposals/               # Architecture & feature proposals (outside docs/)
└── docs/                    # Generated static site deployed by GitHub Pages
```

### Photo & Media Pipeline
- Raw photos (`.jpg`, `.jpeg`, `.png`, `.heic`, `.webp`, `.tiff`) dropped in `inbox/` are processed by `python3 build.py`:
  1. Converted to JPEG and EXIF orientation baked into pixel dimensions via `sips`.
  2. Resized to **1600px** (full/Retina card covers, Q82) and **600px** (gallery thumbnails, Q76).
  3. **All EXIF, GPS, XMP, IPTC, and comment metadata stripped** in pure Python (preserving only JFIF and ICC color profiles so Display P3 photos keep accurate color).
- **Video:** `car.json` `videos` supports both privacy-enhanced **YouTube embeds** (`youtube-nocookie.com`, recommended for walkarounds/4K) and **direct `.mp4`/`.webm`/`.mov`** `<video controls playsinline preload="metadata">` files (including `"orientation": "portrait"` for centered 9:16 phone clips and `#t=0.001` first-frame preview on iOS Safari). Short clips (30–40s) are compressed via macOS built-in `avconvert --preset PresetAppleM4V720pHD` (~14–15 MB 720p HD with fast-start `moov` and privacy/GPS metadata stripped automatically; keep direct repo videos ≤ 20 MB, well under GitHub's 100 MB/file and 1 GB site limits).
- **Social links:** Optional per-listing `facebook_url` (primary CTA when present, with email moving to secondary) and optional `instagram` (`@handle` or URL) rendered with an inline SVG icon.

## 4. Brand, Design & Copy Guardrails

- **Theme:** Modern Motorsport (Eau Claire Clear-Water Palette) — crisp light editorial body (`#f4f4f5` / `#ffffff`), deep carbon header & performance cards (`#101216` with 3px clear-water blue top accent bar), clear-water motorsport blue primary CTAs (`#0275b8`, bright `#38bdf8`), tabular numbers on prices, mobile-first layout with sticky mobile CTA bar and responsive odd-tile centering in `.facts-strip`.
- **Identity:** Inline SVG geometric **Motoreau "M" + clear-water river wave** emblem + **`MOTOREAU`** (`MOTOR` + accented `EAU`) wordmark (`assets/favicon.svg` + header/footer lockup).
- **Voice & Privacy:**
  - Strict **third-person** editorial voice on all listings (*"the seller"*—never `"I"`, `"my"`, `"me"`).
  - Keep listings independent of each other to protect seller privacy.
  - Review every photo before committing (no personal/family photos, no navigation screens showing home streets, no stray EXIF/GPS).
  - Never expose unfinished placeholders (`[full VIN]`, `TBD` boxes) on live pages—omit blank fields cleanly.

## 5. Roadmap & Future Proposal Ideas

Larger features should get their own short proposal (`proposals/NNN-<topic>.md`) before implementation:

1. **Client Listing Intake Workflow:** Standardized checklist/template for onboarding external sellers (photos, records, VIN, flaws, direct seller contact routing vs. screened `sales@motoreau.com` routing).
2. **Sold Showcase / Archive:** Dedicated `Sold` section or subtle archive once vehicles sell, serving as social proof for `/list/` prospective clients.
3. **Interactive Filter / Search (when inventory > 6–8 vehicles):** Lightweight client-side filtering on `/` by status (`Available` / `Open to Offers` / `Sold`) or make/price without adding heavy frameworks.
4. **Automated Video Compression Hook:** Optionally integrate the `avconvert --preset PresetAppleM4V720pHD` workflow directly into `build.py` (or a small helper script) if video volume grows.
5. **Private-Repo Hosting Migration (if ever needed):** Because `docs/` is pure static HTML with relative paths, migrating from GitHub Pages to Cloudflare Pages requires zero site changes if the source repo ever needs to become private.
6. **Non-Car Classifieds (Separate Repo):** Any non-automotive items stay off `motoreau.com` in a separate repository/domain so Motoreau remains strictly automotive.
