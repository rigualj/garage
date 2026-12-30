# Repository Guide for AI Agents

Read `proposals/000-current-state-and-roadmap.md` first for full architecture, brand guidelines, and roadmap context.

## Quick Architecture
- Static site generator: `python3 build.py` (Python 3 stdlib + macOS `sips`; zero npm/pip dependencies).
- Output directory: `docs/` (served directly by GitHub Pages at `https://motoreau.com/`). Always use **relative paths** so `docs/` works on both GitHub Pages and Cloudflare Pages.
- Never place internal docs, proposals, or raw photos inside `docs/`.

## Non-Negotiable Rules
1. **Always rebuild and test after edits:** Run `python3 build.py` (or `python3 build.py --sync-photos` after removing raw photos from `inbox/`) and `python3 -m unittest discover -s tests -v` before committing. GitHub Actions CI (`.github/workflows/ci.yml`) runs these checks automatically on every push and PR.
2. **Photo privacy:** Raw photos live only in `inbox/` (gitignored). Never commit raw images or unstripped JPEGs. Verify all processed JPEGs in `docs/` have EXIF/GPS/XMP/IPTC/COM stripped, and visually inspect new photos to exclude personal/unrelated images or visible street maps.
3. **Third-person editorial voice:** All vehicle and part listings must be written in neutral third-person (*"the seller"*). Never use first-person singular (`I`, `I'm`, `I'd`, `my`, `me`) on listings, and never leak seller identity or cross-reference separate listings.
4. **Compliance boundaries:** Motoreau is a listing, photography, and inquiry-screening service—never describe it as a car dealer, consignment lot, or broker. Keep buyers and sellers dealing directly on price, payment, test drives, and titles.
5. **Email routing:**
   - `sales@motoreau.com` — Buyer inquiries, listing-package inquiries, and local shop/detailer recommendation requests (homepage intro, listings, `/list/`, footer sales line).
   - `info@motoreau.com` — Footer *"for all other inquiries"* only.
6. **Public repository hygiene:** This repository is public on GitHub. Never commit private client info, personal addresses, credentials, or unfinished bracketed placeholders (`[full VIN]`, etc.).
7. **Proposals for larger features:** Before implementing major new features or architectural changes, draft a short proposal in `proposals/NNN-<slug>.md` using `proposals/TEMPLATE.md`.
