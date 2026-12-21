# Proposal 002: WillAIm Machine-Readable Listing Spec & Unlisted Personal Items Hub

- **Status:** Accepted
- **Date:** 2026-12-21

## 1. Context & Problem
1. **Facebook Marketplace automation (WillAIm):** Creating and syncing Facebook Marketplace listings manually from Motoreau car pages requires copying specs, photos, flaws, and pricing by hand. Embedding machine-readable structured data (`schema.org/Car` JSON-LD + custom `#motoreau-listing` JSON) directly on each listing page lets WillAIm read every field deterministically with zero prose scraping and zero visual changes to the site.
2. **Personal parts & household items:** Motoreau's public navigation (`Cars` and `List a Car`) stays strictly focused on curated enthusiast vehicles. However, Jonathan also wants a single, easy-to-manage place to list personal car parts and household/general items (baby gear, electronics, tools, etc.) with high-res photos and WillAIm-ready JSON—without cluttering Motoreau's public brand or managing everything solely inside Facebook Marketplace.

## 2. Goals
- Embed valid `<script type="application/ld+json">` (`schema.org/Car`) and `<script type="application/json" id="motoreau-listing">` blocks on every Motoreau car listing page with **zero visual or layout changes** to public pages.
- Add an unlisted personal items & parts hub built from `items/items.json` + `inbox/items/<slug>/` into `docs/items/` and `docs/items/<slug>/`:
  - Protected from search indexing via `<meta name="robots" content="noindex, nofollow">`.
  - Completely unlinked from Motoreau's homepage, header nav, footer, car pages, and `/list/`.
  - Supports both auto parts (`category: "auto-parts"`) and general/household/baby gear items (`family`, `home`, `electronics`, etc.) with category filtering on `/items/`.
  - Embeds WillAIm's `<script type="application/json" id="motoreau-listing">` (plus `schema.org/Product` JSON-LD) on every item page, and an index JSON block (`#motoreau-items-index`) on `/items/` so WillAIm can detect updates or sold statuses across all items.
- Reuse the exact same `python3 build.py` image pipeline (orientation baking, 1600px/600px resizing, 100% EXIF/GPS/XMP/IPTC/COM stripping).

## 3. Non-Goals
- Changing any visible layout, copy, or styling on `/`, `/2014-s4/`, `/s6/`, or `/list/`.
- Adding public navigation links to `/items/` from Motoreau.
- Storing street addresses, phone numbers, or seller personal info on unlisted pages (unlisted != private).
- Guessing owner-confirmed Marketplace enums (e.g., `condition`, `priceType`); values must be explicitly set in JSON.

## 4. Proposed Design
- **Car Data (`cars/<slug>/car.json`):**
  - Optional `marketplace` object: `listing_id`, `price_type` (`firm | obo | open-to-offers`), `condition` (`new | used_like_new | used_good | used_fair | used | refurbished` or `null`), `category` (`vehicles`), `delivery` (`["public_meetup"]`), `seller_type` (`owner | client`), `body_type`, `latitude`, `longitude` (city-level only), `owners`, `included_extras`, `not_included`, `marketplace_title`, `marketplace_description` (plain text ≤ 1,000 chars), `cross_post`, `last_updated`.
  - `build.py` emits `<script type="application/ld+json">` (`schema.org/Car`) and `<script type="application/json" id="motoreau-listing">` on every car page without altering visible DOM elements.
- **Unlisted Items Data (`items/items.json` & `inbox/items/<slug>/`):**
  - Array of item records supporting both `item_type: "part"` (with `fitment`, `brand`, `details`) and `item_type: "general"` (with `brand`, `model`, `age_range`, `dimensions`, `weight_limit`, `features`, `included`, `missing_or_flaws`, `cleaned`, `smoke_free_home`, `pet_free_home`, `manufacture_date`, `expiration_date`).
  - Generates `docs/items/index.html` (unlisted personal catalog with category filter pills + `#motoreau-items-index` JSON) and `docs/items/<slug>/index.html` (direct-link item showcase with static `<img>` photo tags, lightbox, visible specs/flaws, and `#motoreau-listing` JSON + `schema.org/Product` JSON-LD).
  - Clean neutral header (*"Personal Items"*) on `/items/` pages so direct Marketplace links don't confuse general-item buyers with Motoreau's automotive showcase.

## 5. Verification Plan
1. Run `python3 build.py` and verify zero errors.
2. Parse every generated HTML file in `docs/` (`index.html`, `2014-s4`, `s6`, `list`, `items`, `items/snow-stage2-wmi`).
3. Extract and `json.loads()` every `application/ld+json`, `#motoreau-listing`, and `#motoreau-items-index` script tag across `docs/` to verify schema compliance, absolute `https://motoreau.com/...` photo URLs, numeric prices, `<= 1000` char Marketplace descriptions, and zero first-person pronouns.
4. Confirm zero links to `/items/` appear on `/`, `/2014-s4/`, `/s6/`, or `/list/`, and confirm `<meta name="robots" content="noindex, nofollow">` appears on all `/items/` pages.
5. Diff visible HTML on `/`, `/2014-s4/`, `/s6/`, and `/list/` to confirm zero visible changes.

## 6. Open Questions
- Photos for `snow-stage2-wmi` (drop into `inbox/items/snow-stage2-wmi/` whenever ready).
- Whether/when S6 should ever be enabled for Marketplace cross-posting (currently `crossPost: false` / `condition: null` since it's `open-to-offers`).
