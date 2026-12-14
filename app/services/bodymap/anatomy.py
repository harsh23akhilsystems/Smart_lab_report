"""Real human anatomy for the body map styles: BodyParts3D meshes, built by scripts/build_anatomy.py.

Files in assets/body-models/anatomy/ (already in the body map frame: world X = x − 200, Z = −y, Y = depth,
1 unit = 1 frame px, the body faces −Y):
- `<group>.npz`       points + triangles of one body part group (skin, skeleton, brain, heart, liver, …)
- `anchors.json`      where each group is in the frame (px), for the category link lines
- `illustration.svg`  the same groups as 2D outlines (front view), one <path id="<group>"> each

BodyParts3D, © The Database Center for Life Science, licensed under CC Attribution 4.0 International.
The thyroid is a shaped stand-in (BodyParts3D has no thyroid gland).
"""

import json
from functools import lru_cache
from pathlib import Path

import numpy as np

from app.config import BASE_DIR

DIR = BASE_DIR / "assets" / "body-models" / "anatomy"
CREDIT = "Anatomy: BodyParts3D © DBCLS, CC BY 4.0"

# category organ keys (categories.Category.organ) — every one has its own group
ORGANS = (
    "brain", "thyroid", "heart", "aorta", "liver", "pancreas", "kidney_left", "kidney_right", "bladder",
    "vessels_left", "vessels_right", "bones", "joints",
)  # fmt: skip
CONTEXT = ("skin", "skeleton")  # 3D context meshes (the illustration has more context outlines)


def available() -> bool:
    return (DIR / "skin.npz").exists() and (DIR / "anchors.json").exists()


@lru_cache(maxsize=32)
def mesh(group: str) -> tuple[np.ndarray, np.ndarray]:
    """(points float N×3, triangles int M×3) of one group."""
    with np.load(DIR / f"{group}.npz") as f:
        return np.asarray(f["points"], dtype=float), np.asarray(f["faces"], dtype=np.int64)


@lru_cache(maxsize=1)
def anchors() -> dict[str, tuple[float, float]]:
    raw = json.loads((DIR / "anchors.json").read_text())
    return {k: (float(v[0]), float(v[1])) for k, v in raw.items() if k in ORGANS}


def illustration_path() -> Path:
    return DIR / "illustration.svg"
