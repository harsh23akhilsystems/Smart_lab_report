"""Line drawing of the real anatomy for the body map, rendered on the server (vedo, VTK off-screen).

The figure is drawn in the body map's own frame (400 × 700 px, the same coordinates as the hologram), so
the category icons and their lines point at the right organs:
world X = x − 200, world Z = −y (up), world Y = depth (the body faces −Y, toward the camera), units = px.
The camera is orthographic, so a world point lands exactly on its frame pixel.

Anatomy: real organs, skeleton and skin from BodyParts3D (`anatomy.py`, CC BY 4.0). Your own skin
model can replace the BodyParts3D skin: assets/body-models/`female.*` / `male.*` / `body.*` (obj, stl, ply,
vtk, vtp), scaled head-to-feet into the same frame.

Colour rule (visual honesty): an organ is in its status colour only when its category was tested; untested
organs stay neutral, so nothing looks "red" by accident.
Images are cached per (model, organ colours), so a report re-renders instantly after the first view.
"""

import io
import threading
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from app.config import BASE_DIR
from app.services.bodymap import anatomy

MODEL_DIR = BASE_DIR / "assets" / "body-models"
MODEL_SUFFIXES = (".obj", ".stl", ".ply", ".vtk", ".vtp")
FRAME_W, FRAME_H = 400, 700
HEAD_TOP, FEET = 19.0, 684.0  # where the hologram's head and feet are (frame px)
SCALE = 2  # render at 2× for sharp edges

NEUTRAL = "#A3AEBE"  # organs of categories not in this report


def anchors() -> dict[str, tuple[float, float]]:
    return anatomy.anchors()


def organ_colour(organ: str, organ_state: dict[str, str], colours: dict[str, str]) -> tuple[str, bool]:
    """(colour, measured) for one organ."""
    st = organ_state.get(organ, "not_tested")
    return (colours[st], True) if st != "not_tested" else (NEUTRAL, False)


# ── body model ──────────────────────────────────────────────────────────────────────────────────────────
def model_path(gender: str) -> Path | None:
    """Your skin model for this gender, else your one-for-all model, else None (BodyParts3D skin)."""
    for stem in (gender, "body"):
        for suffix in MODEL_SUFFIXES:
            p = MODEL_DIR / f"{stem}{suffix}"
            if p.exists():
                return p
    return None


def model_key(gender: str) -> str:
    p = model_path(gender)
    return f"{p.name}:{p.stat().st_mtime_ns}" if p else "bodyparts3d"


def _upright_points(points: np.ndarray) -> np.ndarray:
    """Any standing model → frame coordinates: longest side up, shallowest side = depth, feet at FEET."""
    ext = points.max(axis=0) - points.min(axis=0)
    up = int(np.argmax(ext))
    depth = int(np.argmin(ext))
    side = 3 - up - depth
    flip = -1.0 if up == 1 else 1.0  # Y-up files (OBJ convention) face +Z; ours face −Y
    p = np.column_stack([points[:, side], flip * points[:, depth], points[:, up]])
    lo, hi = p.min(axis=0), p.max(axis=0)
    s = (FEET - HEAD_TOP) / (hi[2] - lo[2])
    centre = (lo + hi) / 2
    out = (p - centre) * s
    out[:, 2] += -HEAD_TOP - (hi[2] - centre[2]) * s  # top of the head at y = HEAD_TOP
    return np.asarray(out, dtype=float)


@lru_cache(maxsize=4)
def _body_points_and_faces(key: str, path: str) -> tuple[np.ndarray, np.ndarray]:
    import vedo

    m = vedo.load(path)
    if not isinstance(m, vedo.Mesh):
        raise ValueError(f"not a surface mesh: {Path(path).name}")
    m = m.triangulate().clean()
    return _upright_points(np.asarray(m.vertices, dtype=float)), np.asarray(m.cells, dtype=np.int64)


def body_mesh_data(gender: str) -> tuple[np.ndarray, np.ndarray]:
    """The skin: your model if there is one, else the BodyParts3D skin."""
    p = model_path(gender)
    if p is None:
        return anatomy.mesh("skin")
    return _body_points_and_faces(model_key(gender), str(p))


# ── rendering ───────────────────────────────────────────────────────────────────────────────────────────
_render_lock = threading.Lock()  # VTK rendering is not thread-safe


def _to_png(rgba: np.ndarray) -> bytes:
    img = Image.fromarray(np.asarray(rgba, dtype=np.uint8))
    if img.size != (FRAME_W * SCALE, FRAME_H * SCALE):
        img = img.resize((FRAME_W * SCALE, FRAME_H * SCALE))
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _vedo_mesh(group: str) -> Any:
    import vedo

    pts, faces = anatomy.mesh(group)
    return vedo.Mesh([pts, faces]).compute_normals()


def _vedo_render(actors: list[Any]) -> bytes:
    import vedo

    vedo.settings.default_backend = "vtk"
    vedo.settings.use_parallel_projection = True
    vedo.settings.use_depth_peeling = True  # correct see-through body over the organs
    vedo.settings.screenshot_transparent_background = True
    plt = vedo.Plotter(offscreen=True, size=(FRAME_W * SCALE, FRAME_H * SCALE), bg="black")
    try:
        plt.show(*actors, interactive=False, resetcam=False)
        cam = plt.camera
        cam.SetFocalPoint(0, 0, -FRAME_H / 2)
        cam.SetPosition(0, -3000, -FRAME_H / 2)
        cam.SetViewUp(0, 0, 1)
        cam.SetParallelScale(FRAME_H / 2)
        plt.renderer.ResetCameraClippingRange()
        plt.render()
        return _to_png(plt.screenshot(asarray=True))
    finally:
        plt.close()


def render_line_drawing(gender: str, organ_state: dict[str, str], colours: dict[str, str]) -> bytes:
    """vedo: clinical line art traced from the real anatomy (skin, skeleton, organs), organs filled flat."""
    import vedo

    pts, faces = body_mesh_data(gender)
    body = vedo.Mesh([pts, faces]).compute_normals()
    front = (0, -1, 0)
    actors: list[Any] = [
        body.clone().c("#0F2A5C").alpha(0.18).lighting("off"),
        body.silhouette(direction=front, border_edges=True, feature_angle=False).c("#E2E8F0").lw(2.4),
        _vedo_mesh("skeleton").silhouette(direction=front, feature_angle=False).c("#94A3B8").lw(1),
    ]
    for organ in anatomy.ORGANS:
        colour, measured = organ_colour(organ, organ_state, colours)
        m = _vedo_mesh(organ)
        actors.append(m.clone().c(colour).alpha(0.9 if measured else 0.35).lighting("off"))
        actors.append(
            m.silhouette(direction=front, feature_angle=False).c("#E2E8F0" if measured else "#64748B").lw(1.4)
        )
    return _vedo_render(actors)


Renderer = Callable[[str, dict[str, str], dict[str, str]], bytes]
RENDERERS: dict[str, Renderer] = {"linedrawing": render_line_drawing}


@lru_cache(maxsize=128)
def _cached(
    style: str,
    gender: str,
    states: tuple[tuple[str, str], ...],
    colours: tuple[tuple[str, str], ...],
    key: str,
) -> bytes:
    with _render_lock:
        return RENDERERS[style](gender, dict(states), dict(colours))


def render_png(style: str, gender: str, organ_state: dict[str, str], colours: dict[str, str]) -> bytes:
    return _cached(
        style, gender, tuple(sorted(organ_state.items())), tuple(sorted(colours.items())), model_key(gender)
    )
