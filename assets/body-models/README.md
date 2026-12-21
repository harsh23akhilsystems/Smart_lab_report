# Body models for the body map (the medical illustration, on the web report and in the PDF)

| Folder / file | Used by | Source and licence |
|---|---|---|
| `anatomy/*.npz`, `anatomy/anchors.json`, `anatomy/illustration.svg` | Medical illustration (`illustration.svg`, `anchors.json`); the `.npz` meshes are build inputs | **BodyParts3D**, © The Database Center for Life Science, licensed under CC Attribution 4.0 International (https://dbarchive.biosciencedbc.jp/en/bodyparts3d/). Converted by `scripts/build_anatomy.py`. The thyroid is a shaped stand-in (BodyParts3D has none). |

The body map draws a credit line inside the figure; keep it (CC BY 4.0 requires attribution).

## Rebuilding

```bash
uv run python scripts/build_anatomy.py   # downloads BodyParts3D (~65 MB) to ~/.cache/bodyparts3d, ~2 min
```
