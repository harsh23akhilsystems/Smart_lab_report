# Lifestyle photo library: sources and licences

Real photographs for the Lifestyle Recommendations cards (section 13). One photo per category,
reused for every report. What each photo should show: `SHOWS` in
`src/app/services/report/lifestyle_photos.py`. Build: `uv run python scripts/build_diet_photos.py --set lifestyle`.

## Photo brief (all photos)

- Real, natural photography (no illustration, 3D or clipart); calm, everyday and friendly.
- Suits adults of every age, including older adults; Indian people and settings preferred.
- Gentle activity only (walking, yoga, stretching); no gym extremes, no weight-loss imagery.
- No medicines, supplements, alcohol, cigarettes, brands or text in the picture.
- Light, even lighting and a consistent style across the set; subject centred (cropped to a circle).
- At least 800×800 px. Licence must allow commercial use (Unsplash/Pexels licence, CC0 or purchased
  stock). Keep the licence proof.

## Sources

Save the original as `assets/lifestyle-photos/<category>.jpg` and add one row. Rows without a URL are
skipped. Optional `focus=x,y` (0–1) moves the crop centre.

| Category | Source URL | Licence | Notes |
|---|---|---|---|
