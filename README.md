# Personal Garage — Car For Sale Site

Simple, static, zero-dependency website for listing 1–4 personal vehicles for sale. Builds into `docs/` using relative links so it deploys cleanly to **both** GitHub Pages and Cloudflare Pages.

## Project Layout

- `garage.json` — Garage name, subtitle, optional `site_url` (for social preview images), and footer note.
- `cars/<slug>/car.json` — Listing details, specs, performance stats, highlights, known flaws, maintenance, videos, and Facebook Marketplace URL.
- `cars/<slug>/mods.csv` — Modifications list (`Category,Part,Brand,Notes,Cost`). Open in Excel, Numbers, or Google Sheets (export as CSV).
- `parts/parts.json` — Optional list of car parts for sale (generates `/parts/` and `/parts/<slug>/` + `Cars | Parts` nav automatically once at least 1 published part exists).
- `inbox/<slug>/` & `inbox/parts/<slug>/` — Drop raw photos here (`.heic`, `.jpg`, `.png`, etc.). **Ignored by git** so raw files and GPS metadata are never committed.
- `assets/` — Shared CSS and JS copied into `docs/assets/` during build.
- `build.py` — Resizes photos, fixes orientation, strips EXIF/GPS metadata, and generates `docs/`.
- `docs/` — Finished static site ready to deploy.

## Common Tasks

### Build & resize photos
```bash
python3 build.py
```
- Photos are resized to max 1600px (full) and 600px (thumbnail) JPEGs.
- All EXIF/GPS/XMP/IPTC metadata is stripped (ICC color profile is preserved).
- Use `python3 build.py --sync-photos` to also delete processed photos removed from `inbox/<slug>/`.
- Use `python3 build.py --force-photos` to re-process every photo.

### Preview locally
```bash
python3 -m http.server --directory docs 8000
```
Open `http://localhost:8000` in your browser.

### Add another car
1. Copy `cars/2014-s4/` to `cars/<short-slug>/` and update `car.json` and `mods.csv`.
2. Create `inbox/<short-slug>/` and drop raw photos inside.
3. Run `python3 build.py`.

Set `"published": false` inside a car's `car.json` to keep it hidden while drafting.

## Hosting

- **GitHub Pages:** Push this repo to GitHub → **Settings → Pages** → Source: **Deploy from a branch** → `main` / `/docs`.
- **Cloudflare Pages:** Connect the repo (or deploy directly) with **Build output directory** set to `docs` and an empty build command.
