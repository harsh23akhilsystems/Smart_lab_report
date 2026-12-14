# Body models for the body map views (web report only; the PDF always uses the hologram)

| Folder / file | Used by | Source and licence |
|---|---|---|
| `anatomy/*.npz`, `anatomy/anchors.json`, `anatomy/illustration.svg` | Medical illustration, Line drawing | **BodyParts3D**, © The Database Center for Life Science, licensed under CC Attribution 4.0 International (https://dbarchive.biosciencedbc.jp/en/bodyparts3d/). Converted by `scripts/build_anatomy.py`. The thyroid is a shaped stand-in (BodyParts3D has none). |

The views draw a credit line inside the figure; keep it (CC BY 4.0 requires attribution).

## Rebuilding

```bash
uv run python scripts/build_anatomy.py   # downloads BodyParts3D (~65 MB) to ~/.cache/bodyparts3d, ~2 min
```

## Your own skin model (optional)

BodyParts3D is one male body. To use your own skin outline for the line drawing, put one standing, front-facing model here:

| File name | Used for |
|---|---|
| `male.obj` / `.stl` / `.ply` / `.vtk` / `.vtp` | male patients |
| `female.obj` / `.stl` / `.ply` / `.vtk` / `.vtp` | female patients |
| `body.obj` / … | anyone without a matching file above |

It replaces only the skin; the organs and skeleton stay BodyParts3D. (The illustration always uses BodyParts3D.) The model is scaled so the head is at the top
of the frame and the feet at the bottom (longest side = up; Y-up files are turned upright), so a model in a
similar pose lines up with the organs. Restart the app after adding a file (rendered images are cached in memory).
