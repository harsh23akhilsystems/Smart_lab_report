"""Build the real-anatomy assets for the body map styles from BodyParts3D (CC BY 4.0).

    uv run python scripts/build_anatomy.py [--source DIR]

Downloads BodyParts3D 4.0 ("part-of" OBJ set, ~65 MB) into DIR (default ~/.cache/bodyparts3d) when it is not
there yet, then writes to assets/body-models/anatomy/:

- <group>.npz      one simplified mesh (points, faces) for the line drawing (skin, skeleton, organs) per body part group, already in the body map frame
                   (world X = x − 200, Z = −y, Y = depth; 1 unit = 1 frame px; the body faces −Y)
- anchors.json     where each organ is in the frame (px), for the category link lines
- illustration.svg layered 2D medical illustration: each group's real outline seen from the front
                   (trimesh projection + shapely), one <path> per group, styled at runtime with lxml

BodyParts3D, © The Database Center for Life Science, licensed under CC Attribution 4.0 International.
BodyParts3D has no thyroid gland; a two-lobed thyroid is shaped here and placed on the trachea.
Run once; the output is committed, so the app never downloads anything.
"""

import argparse
import collections
import json
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
import trimesh
import vedo
from shapely.geometry import MultiPolygon, Polygon
from trimesh.path.polygons import projected

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets" / "body-models" / "anatomy"
URL = "https://dbarchive.biosciencedbc.jp/data/bodyparts3d/LATEST/"
FILES = ("partof_BP3D_4.0_obj_99.zip", "partof_element_parts.txt")
CREDIT = (
    "BodyParts3D, © The Database Center for Life Science, licensed under CC Attribution 4.0 International"
)

FRAME_W, HEAD_TOP, FEET = 400.0, 19.0, 684.0  # same frame as the hologram (app/services/bodymap/mesh3d.py)

_LIMBS = [
    f"{s} {b}"
    for s in ("left", "right")
    for b in ("tibia", "fibula", "humerus", "radius", "ulna", "hip bone")
]
# group → (BodyParts3D concept names to include, names to leave out, max points after simplifying)
GROUPS: dict[str, tuple[list[str], list[str], int]] = {
    "skin": (["skin"], [], 60000),
    "skeleton": (["skeletal system", *_LIMBS], [], 50000),
    "bones": (["left femur", "right femur"], [], 6000),  # Vitamin D
    "joints": (["left patella", "right patella"], [], 2000),  # ESR (inflammation): the knees
    "brain": (["brain"], [], 15000),
    "heart": (["heart"], [], 8000),
    "aorta": (["aorta"], [], 5000),
    "liver": (["liver"], [], 8000),
    "pancreas": (["pancreas"], [], 4000),
    "kidney_left": (["right kidney"], [], 2000),  # viewer's left = the patient's right (front view)
    "kidney_right": (["left kidney"], [], 2000),
    "bladder": (["urinary bladder"], [], 1000),
    "stomach": (["stomach"], [], 2000),
    "lungs": (["left lung", "right lung"], [], 15000),
    "trachea": (["trachea"], [], 2500),
    # blood: the arm arteries, where the hologram draws its two vessels (CBC left, Iron right)
    "vessels_left": (["right subclavian artery"], ["aorta"], 12000),
    "vessels_right": (["left subclavian artery"], ["aorta"], 12000),
    "arteries": (
        ["systemic arterial system"],
        ["right subclavian artery", "left subclavian artery", "aorta"],
        25000,
    ),
    "veins": (["systemic venous system"], [], 12000),
}
# Context drawn only in the illustration (no 3D mesh file needed at runtime).
OUTLINE_ONLY = {"arteries", "veins", "lungs", "trachea", "stomach"}
# Where a category line ends when the organ's centre is not the best point (frame px).
ANCHOR_AT = {  # (fraction across, fraction down) of the group's box; default the centre
    "vessels_left": (0.25, 0.55),  # along the arm
    "vessels_right": (0.75, 0.55),
    "bones": (0.2, 0.45),  # the femur on the viewer's left (like the hologram)
    "joints": (0.12, 0.5),  # that knee
    "liver": (0.38, 0.5),
}


def download(src: Path) -> None:
    src.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        if not (src / name).exists():
            print("downloading", name)
            urllib.request.urlretrieve(URL + name, src / name)  # noqa: S310 - fixed https URL
    obj_dir = src / "partof_BP3D_4.0_obj_99"
    if not obj_dir.exists():
        with zipfile.ZipFile(src / FILES[0]) as z:
            z.extractall(src)


def parts(src: Path) -> dict[str, set[str]]:
    by: dict[str, set[str]] = collections.defaultdict(set)
    for line in (src / "partof_element_parts.txt").read_text().splitlines()[1:]:
        _, name, file_id = line.split("\t")
        by[name].add(file_id)
    return by


class Frame:
    """BodyParts3D millimetres → body map frame px (from the skin's height)."""

    def __init__(self, skin: vedo.Mesh) -> None:
        x0, x1, _, _, z0, z1 = skin.bounds()
        self.s = (FEET - HEAD_TOP) / (z1 - z0)
        self.cx = (x0 + x1) / 2
        self.top = z1

    def __call__(self, p: np.ndarray) -> np.ndarray:
        out = np.empty_like(p)
        out[:, 0] = (p[:, 0] - self.cx) * self.s
        out[:, 1] = p[:, 1] * self.s
        out[:, 2] = -(HEAD_TOP + (self.top - p[:, 2]) * self.s)
        return out


def thyroid(trachea: vedo.Mesh) -> vedo.Mesh:
    """Two lobes and an isthmus on the front of the upper trachea (BodyParts3D has no thyroid gland)."""
    x0, x1, y0, _, z0, z1 = trachea.bounds()
    cx, front, z = (x0 + x1) / 2, y0, z1 - (z1 - z0) * 0.25
    w = x1 - x0
    lobes = [
        vedo.Ellipsoid(
            pos=(cx + sx * w * 0.62, front + w * 0.18, z),
            axis1=(w * 0.32, 0, 0),
            axis2=(0, w * 0.34, 0),
            axis3=(0, 0, w * 0.95),
            res=40,
        )
        for sx in (-1, 1)
    ]
    isthmus = vedo.Ellipsoid(
        pos=(cx, front - w * 0.05, z - w * 0.35),
        axis1=(w * 0.5, 0, 0),
        axis2=(0, w * 0.12, 0),
        axis3=(0, 0, w * 0.22),
        res=30,
    )
    return vedo.merge(*lobes, isthmus).triangulate().clean()


def load_group(src: Path, by: dict[str, set[str]], names: list[str], without: list[str]) -> vedo.Mesh:
    files = set().union(*(by[n] for n in names)) - set().union(*(by[n] for n in without), set())
    if not files:
        raise SystemExit(f"no BodyParts3D parts for {names}")
    meshes = [vedo.load(str(src / "partof_BP3D_4.0_obj_99" / f"{f}.obj")) for f in sorted(files)]
    return vedo.merge(*meshes).triangulate().clean()


def outline(mesh: vedo.Mesh) -> Polygon | MultiPolygon:
    """The group's shape seen from the front (trimesh projection), in frame px (x right, y down)."""
    pts = np.asarray(mesh.vertices)
    xy = np.column_stack([pts[:, 0] + FRAME_W / 2, -pts[:, 2]])  # frame x, y
    tm = trimesh.Trimesh(
        vertices=np.column_stack([xy, pts[:, 1]]), faces=np.asarray(mesh.cells), process=False
    )
    poly = projected(tm, normal=[0, 0, 1], ignore_sign=True, apad=0.01, rpad=1e-6, precise=True)
    if poly is None or poly.is_empty:
        raise SystemExit("empty projection")
    (x0, y0), (x1, y1) = xy.min(axis=0), xy.max(axis=0)
    if not np.allclose(poly.bounds, (x0, y0, x1, y1), atol=1.0):  # normal +Z keeps x / y as they are
        raise SystemExit(f"projection moved: {poly.bounds} vs {(x0, y0, x1, y1)}")
    return poly.simplify(0.35)


def svg_path(geom: Polygon | MultiPolygon) -> str:
    polys = geom.geoms if isinstance(geom, MultiPolygon) else [geom]
    d = []
    for p in polys:
        for ring in (p.exterior, *p.interiors):
            xs, ys = ring.xy
            d.append("M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys, strict=True)) + " Z")
    return " ".join(d)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source", type=Path, default=Path.home() / ".cache" / "bodyparts3d")
    args = ap.parse_args()
    download(args.source)
    by = parts(args.source)
    OUT.mkdir(parents=True, exist_ok=True)

    raw = {g: load_group(args.source, by, names, without) for g, (names, without, _) in GROUPS.items()}
    raw["thyroid"] = thyroid(raw["trachea"])
    frame = Frame(raw["skin"])
    anchors: dict[str, list[float]] = {}
    paths: dict[str, tuple[str, float]] = {}
    for g, m in raw.items():
        limit = GROUPS[g][2] if g in GROUPS else 3000
        if m.npoints > limit:
            m = m.decimate(fraction=limit / m.npoints)
        m.vertices = frame(np.asarray(m.vertices, dtype=float))
        if g not in OUTLINE_ONLY:  # 3D mesh for the line drawing
            np.savez_compressed(
                OUT / f"{g}.npz",
                points=np.asarray(m.vertices, dtype=np.float32),
                faces=np.asarray(m.cells, dtype=np.int32),
            )
        x0, x1, y0, y1, z0, z1 = m.bounds()
        fx, fz = ANCHOR_AT.get(g, (0.5, 0.5))
        anchors[g] = [
            round(float(x0 + (x1 - x0) * fx + FRAME_W / 2), 1),
            round(float(-(z1 - (z1 - z0) * fz)), 1),
        ]
        paths[g] = (svg_path(outline(m)), float(np.mean(np.asarray(m.vertices)[:, 1])))
        print(f"{g:14s} {m.npoints:6d} points")
    (OUT / "anchors.json").write_text(json.dumps(anchors, indent=1, sort_keys=True) + "\n")

    # layered illustration: skin, skeleton and context first, then organs from back to front
    first = ["skin", "veins", "arteries", "skeleton", "lungs", "trachea"]
    organs = sorted((g for g in paths if g not in first), key=lambda g: -paths[g][1])
    body = "\n".join(f'  <path id="{g}" d="{paths[g][0]}"/>' for g in [*first, *organs])
    (OUT / "illustration.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 700">\n'
        f"  <!-- {CREDIT}. Outlines projected from the 3D parts (scripts/build_anatomy.py). -->\n"
        f"{body}\n</svg>\n"
    )
    print("written to", OUT.relative_to(ROOT))


if __name__ == "__main__":
    main()
