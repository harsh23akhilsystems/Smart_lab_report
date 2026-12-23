# Diet photo library: sources and licences

Real food photographs for the Diet Recommendations cards (section 10). One photo per theme, reused
for every report. Themes and what each photo should show: `src/app/services/report/diet_photos.py`
(`THEMES`). Build: `uv run python scripts/build_diet_photos.py`.

## Photo brief (all photos)

- Real, professional food photography, overhead or slightly angled; no illustration, 3D or clipart.
- Several real ingredients together in ONE photo, all clearly visible, arranged within a circle.
- White, cream or light neutral background; soft, even natural light; same style across the set.
- Vegetarian only (no meat, fish or egg). Themes marked dairy also need a `<theme>_vegan` photo.
- At least 800×800 px, the food centred (it is cropped to a circle).
- Licence must allow commercial use without restriction (e.g. Unsplash/Pexels licence, CC0, or a
  purchased stock licence). Keep the licence proof.

## Sources

Save the original as `assets/diet-photos/<theme>.jpg` and add one row. Rows without a URL are skipped.
Optional `focus=x,y` (0–1) moves the crop centre.

| Theme | Source URL | Licence | Notes |
|---|---|---|---|
