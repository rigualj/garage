# Unlisted Personal Items (`items/items.json`)

Items defined in `items/items.json` are published to **`https://motoreau.com/items/`** and **`https://motoreau.com/items/<slug>/`** as **unlisted direct-link pages**:

- Marked `<meta name="robots" content="noindex, nofollow">` so search engines do not index them.
- **Not linked** from Motoreau's homepage, header navigation, footer, car pages, or `/list/`.
- Every item page embeds WillAIm's `<script type="application/json" id="motoreau-listing">` data block (plus `schema.org/Product` JSON-LD) and direct static photo URLs so WillAIm can read the page and create/sync a Facebook Marketplace ad.
- Raw photos go in `inbox/items/<slug>/` (gitignored) and are resized + EXIF/GPS-stripped automatically by `python3 build.py`.

## Allowed Marketplace Condition Enums
Always set `condition` explicitly (never guessed):
- `new`
- `used_like_new`
- `used_good`
- `used_fair`
- `used`
- `refurbished`

## Allowed Marketplace Categories
- Auto parts: `auto-parts`
- General items: `family`, `furniture`, `home`, `electronics`, `clothing`, `entertainment`, `hobbies`, `sports`, `outdoor`, `toys`, `games`, `garden`, `pet`, `office`, `music`, `bikes`, `miscellaneous`, `free`

## General / Baby Gear Example Entry
```json
{
  "slug": "baby-swing-graco",
  "published": true,
  "item_type": "general",
  "status": "Available",
  "order": 10,
  "title": "Graco Baby Swing — Like New",
  "brand": "Graco",
  "model": "Simple Sway",
  "category": "family",
  "category_label": "Family & Baby",
  "condition": "used_like_new",
  "condition_label": "Used — Like New",
  "price": 60,
  "price_type": "obo",
  "age_range": "0–6 months",
  "dimensions": "30 x 24 x 36 in",
  "weight_limit": "25 lb",
  "features": ["6 speeds", "Music & nature sounds", "AC adapter + batteries"],
  "included": ["Power cord", "Manual"],
  "missing_or_flaws": [],
  "cleaned": true,
  "smoke_free_home": true,
  "pet_free_home": false,
  "delivery": ["door_pickup", "public_meetup"],
  "location": "Chippewa Falls, WI",
  "latitude": 44.9366,
  "longitude": -91.3929,
  "contact_email": "sales@motoreau.com",
  "description": [
    "Graco Simple Sway baby swing in like-new condition from a smoke-free home."
  ],
  "marketplace_description": "Graco Simple Sway Baby Swing — Used (Like New), Chippewa Falls, WI\n$60 OBO. Porch pickup or local meetup.\n\nClean and gently used from a smoke-free home. 6 speeds, music, AC adapter or batteries. Includes power cord and manual. No flaws.\n\nCash/Venmo, pickup in Chippewa Falls.",
  "last_updated": "2026-12-21"
}
```
