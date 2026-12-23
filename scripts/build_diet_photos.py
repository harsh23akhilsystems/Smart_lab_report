"""Build the curated diet photo library: assets/diet-photos/<theme>.(jpg|png|webp) → src/app/static/img/diet/<theme>.webp.

Each source must be a licensed real-food photograph (overhead or slightly angled, several ingredients,
light neutral background) and must have a line in assets/diet-photos/CREDITS.md naming the theme,
the source URL and the licence. Sources without a credit line are skipped.

Output: square centre crop (or the crop centre given in CREDITS.md as `focus=x,y`, 0–1), 480×480,
WebP quality 80, metadata stripped.

Run: uv run python scripts/build_diet_photos.py        (themes: src/app/services/report/diet_photos.py)
     uv run python scripts/build_diet_photos.py --set lifestyle
        (assets/lifestyle-photos/<category>.jpg → src/app/static/img/lifestyle/; categories in
         src/app/services/report/lifestyle_photos.py)
"""

import re
import sys
from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from app.services.report import lifestyle_photos  # noqa: E402
from app.services.report.diet_photos import PHOTO_DIR, SIZE, THEMES  # noqa: E402

SRC = ROOT / "assets" / "diet-photos"
CREDITS = SRC / "CREDITS.md"
OUT = PHOTO_DIR
EXTS = (".jpg", ".jpeg", ".png", ".webp")
_ROW = re.compile(r"^\|\s*`?(?P<key>[a-z0-9_]+)`?\s*\|(?P<rest>.*)$")
_FOCUS = re.compile(r"focus=(?P<x>[01](?:\.\d+)?),(?P<y>[01](?:\.\d+)?)")


def credits() -> dict[str, str]:
    if not CREDITS.is_file():
        return {}
    out = {}
    for line in CREDITS.read_text(encoding="utf-8").splitlines():
        m = _ROW.match(line)
        if m and "http" in m.group("rest"):
            out[m.group("key")] = m.group("rest")
    return out


def build_one(src: Path, dst: Path, focus: tuple[float, float] = (0.5, 0.5)) -> int:
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        img = ImageOps.fit(im, (SIZE, SIZE), Image.Resampling.LANCZOS, centering=focus)
        img.save(dst, "WEBP", quality=80, method=6)
    return dst.stat().st_size


def main() -> int:
    global SRC, CREDITS, OUT
    if sys.argv[1:] == ["--set", "lifestyle"]:
        SRC = ROOT / "assets" / "lifestyle-photos"
        CREDITS = SRC / "CREDITS.md"
        OUT = lifestyle_photos.PHOTO_DIR
        keys = list(lifestyle_photos.SHOWS)
    else:
        keys = [t.key for t in THEMES] + [f"{t.key}_vegan" for t in THEMES if t.dairy]
    OUT.mkdir(parents=True, exist_ok=True)
    cred = credits()
    built, missing = 0, []
    for key in keys:
        src = next((SRC / f"{key}{e}" for e in EXTS if (SRC / f"{key}{e}").is_file()), None)
        if src is None:
            missing.append(key)
            continue
        if key not in cred:
            print(f"skip {key}: no source/licence line in {CREDITS.relative_to(ROOT)}")
            continue
        fm = _FOCUS.search(cred[key])
        focus = (float(fm.group("x")), float(fm.group("y"))) if fm else (0.5, 0.5)
        size = build_one(src, OUT / f"{key}.webp", focus)
        built += 1
        print(f"built {key}.webp  {size // 1024} KB")
    print(f"{built} photo(s) built; no source yet for: {', '.join(missing) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
