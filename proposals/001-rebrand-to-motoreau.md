# Proposal 001: Rebrand from Wiscarsin (`wiscars.in`) to Motoreau (`motoreau.com`)

- **Status:** Accepted
- **Date:** 2026-12-21

## 1. Context & Problem
During trademark and business-name due diligence prior to Wisconsin DFI filing, an existing active Wisconsin licensed used car dealership (**Wiscarsin Auto Sales LLC**, Sauk City, WI, with public reviews going back to 2021) was identified. Continuing under `Wiscarsin` creates both a Wisconsin prior-use/trademark conflict and direct brand confusion with Motoreau's strict non-dealer private-party showcase positioning.

The replacement name **Motoreau** (*Motor* + *Eau* Claire) was cleared against public USPTO/Justia, WI DFI, and business registry searches, and **`motoreau.com`** has been registered.

## 2. Goals
- Rebrand the entire site, metadata, emails, copy, and repository documentation from **Wiscarsin (`wiscars.in`)** to **Motoreau (`motoreau.com`)**.
- Introduce a clean **Motoreau** brand identity that preserves the existing Modern Motorsport layout while adopting an **Eau Claire clear-water blue** accent palette (`#0284c7` / `#38bdf8` / `#0369a1`) and a geometric **M + twin-river motorsport stripe** SVG emblem + **`MOTOR` / `EAU`** split wordmark.
- Switch GitHub Pages custom domain (`docs/CNAME`) to `motoreau.com` with **no redirect from `wiscars.in`** so there is zero ongoing brand overlap with Wiscarsin Auto Sales LLC.
- Keep all non-negotiable rules intact: relative links in `docs/`, stripped JPEG metadata, strict third-person listing voice, WisDOT non-dealer compliance boundaries, and `sales@motoreau.com` / `info@motoreau.com` email routing.

## 3. Non-Goals
- Changing listing layouts, package pricing/terms, photo/video pipeline, or hosting architecture (stays zero-dependency Python + GitHub Pages, portable to Cloudflare Pages).
- Redirecting `wiscars.in` traffic to `motoreau.com` (intentionally disconnected to avoid trademark collision).

## 4. Proposed Design
- **Brand Identity & Theme (`assets/favicon.svg`, `assets/style.css`, `build.py`):**
  - Keep the crisp light editorial body (`#f4f4f5` / `#ffffff`) and deep carbon header/performance cards (`#101216`).
  - Repurpose accent tokens to an Eau Claire clear-water motorsport blue (`--accent: #0284c7`, `--accent-bright: #38bdf8`, `--accent-hover: #0369a1`) plus matching top header bar gradient, focus/hover tints, and featured-package border glow.
  - Replace the Wisconsin silhouette SVG with a custom geometric **Motoreau "M" emblem** featuring a twin-wave / confluence speed stripe (nodding to the Chippewa & Eau Claire rivers) in `assets/favicon.svg` and inline `BRAND_MARK_SVG`.
  - Render the header/footer wordmark as **`MOTOR` + `EAU`** (`MOTOREAU`) with `EAU` accented in clear-water blue so the regional tie reads immediately.
- **Data & Config (`garage.json`, `cars/*/car.json`, `parts/parts.json`):**
  - Update `title` (`Motoreau`), `site_url` (`https://motoreau.com`), `custom_domain` (`motoreau.com`), `home_subhead`, footer notes, and emails (`sales@motoreau.com`, `info@motoreau.com`).
  - Update `contact_email`, `email_cta_label`, and `contact_hint` in `cars/2014-s4/car.json`, `cars/s6/car.json`, and `parts/parts.json` to `sales@motoreau.com`.
- **Generator & Docs (`build.py`, `AGENTS.md`, `README.md`, `proposals/000-current-state-and-roadmap.md`):**
  - Replace all hardcoded `Wiscarsin` / `wiscars.in` strings and `mailto:` subjects/fallbacks with `Motoreau` / `motoreau.com`.
  - Update `AGENTS.md`, `README.md`, and `proposals/000-current-state-and-roadmap.md` so repository docs stay accurate.
- **DNS, SSL, Email & Analytics (External Setup):**
  - GoDaddy DNS for `motoreau.com`: 4 GitHub Pages apex `A` records (`185.199.108.153`–`111.153`) + `www` `CNAME` → `rigualj.github.io`, plus iCloud+ Custom Email Domain MX/TXT/DKIM records for `sales@motoreau.com` and `info@motoreau.com`.
  - Disconnect `wiscars.in` DNS from GitHub Pages (do not redirect).
  - Add `motoreau.com` in Cloudflare Web Analytics and update `cloudflare_analytics_token` in `garage.json` once issued.

## 5. Verification Plan
1. Run `python3 build.py` and verify zero errors.
2. Parse every generated HTML file in `docs/` with Python `html.parser` to confirm valid markup.
3. Grep the entire repo (excluding historical context in `proposals/001-rebrand-to-motoreau.md`) for any leftover `wiscars` references (`docs/`, `cars/`, `parts/`, `assets/`, `build.py`, `garage.json`, `AGENTS.md`, `README.md`).
4. Verify `docs/CNAME` contains `motoreau.com` (no trailing newline) and all JPEGs in `docs/` remain 100% metadata-stripped.
5. Verify the SVG logo geometry visually/mathematically and test locally before pushing and updating GitHub Pages custom domain.

## 6. Open Questions
- Cloudflare Web Analytics token for `motoreau.com` (kept blank or updated once Jon adds `motoreau.com` in Cloudflare Web Analytics dashboard).
- Whether Jon prefers keeping Eau Claire clear-water blue or reverting to crimson red after previewing (trivial 3-variable swap if desired).
