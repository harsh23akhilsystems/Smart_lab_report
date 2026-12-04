"""Server-rendered SVG visualisations. Pure functions → Markup, so web and PDF markup are identical.

Honesty rules (CLAUDE.md, docs/DESIGN_SYSTEM.md):
- Zones use the SAME thresholds as the status logic (rules.status.zone_bounds), so a visual can never
  show an abnormal value as normal.
- Scales are linear in the value domain; the domain always includes the patient's value.
- Every visual carries an aria-label with the exact value; exact numbers stay in the card details.
Colours come from design tokens (CSS variables); all interpolated text is escaped.
"""

import hashlib
import math
from datetime import date

from markupsafe import Markup, escape

STATUS_VAR = {
    "CRITICAL": "var(--color-critical)",
    "HIGH": "var(--color-alert)",
    "LOW": "var(--color-alert)",
    "BORDERLINE": "var(--color-amber)",
    "NORMAL": "var(--color-success)",
    "UNKNOWN": "var(--color-slate-400)",
}


def _uid(prefix: str, *args: object) -> str:
    """Deterministic SVG id (same inputs → same markup; identical charts share identical defs)."""
    return prefix + hashlib.sha1(repr(args).encode(), usedforsecurity=False).hexdigest()[:10]


def _fmt(v: float) -> str:
    if float(v).is_integer():
        return str(int(v))
    return f"{v:.2f}".rstrip("0").rstrip(".")


def _domain(value: float, lo: float | None, hi: float | None) -> tuple[float, float]:
    if lo is not None and hi is not None:
        pad = (hi - lo) * 0.6
        a, b = lo - pad, hi + pad
    elif hi is not None:
        a, b = 0.0, hi * 1.6
    elif lo is not None:
        a, b = 0.0, lo * 2.0
    else:
        a, b = 0.0, abs(value) * 2 or 1.0
    if lo is not None and lo >= 0 and a < 0:
        a = 0.0
    a = min(a, value - (b - a) * 0.06)
    b = max(b, value + (b - a) * 0.1)
    return a, b


def _M(s: str) -> Markup:
    return Markup(s)  # noqa: S704 — callers escape every dynamic text


def _range_txt(lo: float | None, hi: float | None) -> str:
    if lo is None and hi is None:
        return "not available"
    if lo is None:
        return f"below {_fmt(hi or 0)}"
    if hi is None:
        return f"above {_fmt(lo)}"
    return f"{_fmt(lo)} to {_fmt(hi)}"


# ───────────────────────── zone scale (3D track) ─────────────────────────


def _zones(
    a: float,
    b: float,
    lo: float | None,
    hi: float | None,
    bl_lo: float | None,
    bl_hi: float | None,
    low_flagged: bool,
    high_flagged: bool,
) -> list[tuple[float, float, str]]:
    """Left→right zones that mirror the status thresholds exactly.

    When a borderline threshold equals the range limit (e.g. HbA1c: 5.6 is both the upper limit and
    the borderline value), a thin amber band is centred on the limit so that value never appears red.
    """
    ok, warn, bad = "var(--color-success)", "var(--color-amber)", "var(--color-alert)"
    eps = (b - a) * 0.01
    edges: list[tuple[float, str]] = []  # (zone start, colour)
    edges.append((a, bad if (lo is not None and low_flagged) else ok))
    if lo is not None:
        if low_flagged and bl_lo is not None and bl_lo > lo:
            edges += [(lo, warn), (bl_lo, ok)]
        elif low_flagged and bl_lo is not None and bl_lo <= lo:
            edges += [(lo - eps, warn), (lo + eps, ok)]
        else:
            edges.append((lo, ok))
    if hi is not None:
        if high_flagged and bl_hi is not None and bl_hi < hi:
            edges += [(bl_hi, warn), (hi, bad)]
        elif high_flagged and bl_hi is not None and bl_hi >= hi:
            edges += [(hi - eps, warn), (hi + eps, bad)]
        else:
            edges.append((hi, bad if high_flagged else ok))
    zones = []
    for i, (start, col) in enumerate(edges):
        end = edges[i + 1][0] if i + 1 < len(edges) else b
        if end > start:
            zones.append((max(start, a), min(end, b), col))
    return zones


def zone_scale(
    value: float | None,
    lo: float | None,
    hi: float | None,
    status: str,
    unit: str = "",
    bl_lo: float | None = None,
    bl_hi: float | None = None,
    low_flagged: bool = True,
    high_flagged: bool = True,
) -> Markup:
    """Coloured zones (low · borderline · normal · borderline · high) with a 3D pin at the value."""
    if value is None:
        return _M("")
    w, h, pad, ty, th = 340.0, 74.0, 14.0, 36.0, 14.0
    a, b = _domain(value, lo, hi)

    def x(v: float) -> float:
        return pad + (min(max(v, a), b) - a) / (b - a) * (w - 2 * pad)

    gid = _uid("zs", value, lo, hi, status, bl_lo, bl_hi, low_flagged, high_flagged)
    col = STATUS_VAR.get(status, STATUS_VAR["UNKNOWN"])
    mx = x(value)
    out = [
        f'<svg viewBox="0 0 {w:.0f} {h:.0f}" class="w-full max-w-md" role="img" '
        f'aria-label="Your value {escape(_fmt(value))} {escape(unit)}, normal range {escape(_range_txt(lo, hi))}">',
        f'<defs><linearGradient id="{gid}g" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="#fff" stop-opacity=".55"/><stop offset=".5" stop-color="#fff" stop-opacity="0"/>'
        f'<stop offset="1" stop-color="#000" stop-opacity=".12"/></linearGradient>'
        f'<radialGradient id="{gid}p" cx=".35" cy=".3" r=".75"><stop offset="0" stop-color="#fff" stop-opacity=".9"/>'
        f'<stop offset=".35" stop-color="#fff" stop-opacity=".15"/><stop offset="1" stop-color="#000" stop-opacity=".15"/></radialGradient>'
        f'<clipPath id="{gid}c"><rect x="{pad}" y="{ty}" width="{w - 2 * pad}" height="{th}" rx="{th / 2}"/></clipPath></defs>',
        f'<rect x="{pad}" y="{ty + 3}" width="{w - 2 * pad}" height="{th}" rx="{th / 2}" style="fill:var(--color-navy);opacity:.10"/>',
        f'<g clip-path="url(#{gid}c)">',
    ]
    for z0, z1, zc in _zones(a, b, lo, hi, bl_lo, bl_hi, low_flagged, high_flagged):
        out.append(
            f'<rect class="anim-bar" x="{x(z0):.1f}" y="{ty}" width="{max(x(z1) - x(z0), 0):.1f}" height="{th}" '
            f'style="fill:{zc};opacity:.85"/>'
        )
    out.append(f'<rect x="{pad}" y="{ty}" width="{w - 2 * pad}" height="{th}" fill="url(#{gid}g)"/></g>')
    for lim in (lo, hi):
        if lim is not None:
            out.append(
                f'<text x="{x(lim):.1f}" y="{ty + th + 15}" text-anchor="middle" font-size="10" font-weight="600" '
                f'style="fill:var(--color-slate-500)">{escape(_fmt(lim))}</text>'
            )
    lx = min(max(mx, 26), w - 26)
    out += [
        '<g class="anim-marker">',
        f'<line x1="{mx:.1f}" y1="{ty - 6}" x2="{mx:.1f}" y2="{ty + th + 2}" stroke-width="2.5" style="stroke:var(--color-navy)"/>',
        f'<circle cx="{mx:.1f}" cy="{ty - 10}" r="8" style="fill:{col}"/>',
        f'<circle cx="{mx:.1f}" cy="{ty - 10}" r="8" fill="url(#{gid}p)"/>',
        f'<circle cx="{mx:.1f}" cy="{ty - 10}" r="8" fill="none" stroke="#fff" stroke-width="2"/>',
        f'<rect x="{lx - 26:.1f}" y="0" width="52" height="16" rx="8" style="fill:var(--color-navy)"/>',
        f'<text x="{lx:.1f}" y="11.5" text-anchor="middle" font-size="10.5" font-weight="700" fill="#fff">{escape(_fmt(value))}</text>',
        "</g></svg>",
    ]
    return _M("".join(out))


def range_bar(value: float | None, lo: float | None, hi: float | None, status: str, unit: str = "") -> Markup:
    """Backwards-compatible alias (zones without borderline bands)."""
    return zone_scale(value, lo, hi, status, unit)


# ───────────────────────── nutrient tank (vitamins) ─────────────────────────


def nutrient_tank(
    value: float | None, lo: float | None, hi: float | None, status: str, unit: str = ""
) -> Markup:
    """Vertical tank filled to the value; dashed line = minimum healthy level (range low).

    Linear scale 0 → max(hi, value·1.1); never exaggerates or hides a low value.
    """
    if value is None or lo is None:
        return zone_scale(value, lo, hi, status, unit)
    top = max(hi if hi is not None else lo * 2, value * 1.1)
    w, h, x0, y0, tw, th = 130.0, 170.0, 40.0, 12.0, 52.0, 146.0

    def y(v: float) -> float:
        return y0 + th - min(max(v, 0), top) / top * th

    gid = _uid("nt", value, lo, hi, status)
    col = STATUS_VAR.get(status, STATUS_VAR["UNKNOWN"])
    out = [
        f'<svg viewBox="0 0 {w:.0f} {h:.0f}" class="h-40 w-auto" role="img" '
        f'aria-label="Level {escape(_fmt(value))} {escape(unit)}; minimum healthy level {escape(_fmt(lo))}">',
        f'<defs><linearGradient id="{gid}f" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#000" stop-opacity=".14"/>'
        f'<stop offset=".35" stop-color="#fff" stop-opacity=".5"/><stop offset="1" stop-color="#000" stop-opacity=".2"/></linearGradient>'
        f'<clipPath id="{gid}c"><rect x="{x0}" y="{y0}" width="{tw}" height="{th}" rx="18"/></clipPath></defs>',
        f'<rect x="{x0 + 5}" y="{y0 + 5}" width="{tw}" height="{th}" rx="18" style="fill:var(--color-navy);opacity:.10"/>',
        f'<rect x="{x0}" y="{y0}" width="{tw}" height="{th}" rx="18" style="fill:var(--color-slate-100)"/>',
        f'<g clip-path="url(#{gid}c)"><rect x="{x0}" y="{y(value):.1f}" width="{tw}" height="{y0 + th - y(value):.1f}" style="fill:{col}"/>',
        f'<rect x="{x0}" y="{y0}" width="{tw}" height="{th}" fill="url(#{gid}f)"/></g>',
        f'<rect x="{x0}" y="{y0}" width="{tw}" height="{th}" rx="18" fill="none" stroke-width="2" style="stroke:var(--color-slate-300)"/>',
        f'<line x1="{x0 - 6}" x2="{x0 + tw + 6}" y1="{y(lo):.1f}" y2="{y(lo):.1f}" stroke-dasharray="4 3" stroke-width="2" style="stroke:var(--color-success)"/>',
        f'<text x="{x0 + tw + 9}" y="{y(lo) + 4:.1f}" font-size="10" font-weight="700" style="fill:var(--color-success)">min</text>',
        f'<text x="{x0 - 8}" y="{y(value) + 4:.1f}" text-anchor="end" font-size="11" font-weight="800" style="fill:var(--color-navy)">{escape(_fmt(value))}</text>',
        "</svg>",
    ]
    return _M("".join(out))


# ───────────────────────── in-range ring ─────────────────────────


def range_ring(normal: int, borderline: int, abnormal: int, *, label: str = "in range") -> Markup:
    """Donut of tested values: in range · borderline · outside range (counts, not a score)."""
    total = max(normal + borderline + abnormal, 1)
    r, cx, cy, sw = 64.0, 90.0, 90.0, 18.0
    circ = 2 * math.pi * r
    segs = [
        (normal, "var(--color-success)"),
        (borderline, "var(--color-amber)"),
        (abnormal, "var(--color-alert)"),
    ]
    out = [
        '<svg viewBox="0 0 180 180" class="h-44 w-44" role="img" '
        f'aria-label="{normal} of {total} values within range, {borderline} borderline, {abnormal} outside range">',
        f'<circle cx="{cx}" cy="{cy + 5}" r="{r}" fill="none" stroke-width="{sw}" style="stroke:var(--color-navy);opacity:.08"/>',
        f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke-width="{sw}" style="stroke:var(--color-slate-200)"/>',
    ]
    offset = 0.0
    for n, col in segs:
        if n <= 0:
            continue
        length = circ * n / total
        gap = 3 if (length > 6 and n < total) else 0
        out.append(
            f'<circle class="anim-ring" cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke-width="{sw}" '
            f'stroke-dasharray="{max(length - gap, 0.1):.2f} {circ:.2f}" stroke-dashoffset="{-offset:.2f}" '
            f'transform="rotate(-90 {cx} {cy})" style="stroke:{col};--len:{length:.2f}"/>'
        )
        offset += length
    out += [
        f'<circle cx="{cx}" cy="{cy}" r="{r - sw / 2 - 1}" fill="#fff" opacity=".6"/>',
        f'<text x="{cx}" y="{cy + 6}" text-anchor="middle" font-size="42" font-weight="800" font-family="Montserrat, sans-serif" '
        f'style="fill:var(--color-navy)">{normal}</text>',
        f'<text x="{cx}" y="{cy + 27}" text-anchor="middle" font-size="12" style="fill:var(--color-slate-500)">'
        f"of {total} {escape(label)}</text>",
        "</svg>",
    ]
    return _M("".join(out))


# ───────────────────────── lipid profile ─────────────────────────


def _responsive(wide: str, compact: str) -> Markup:
    """Wide chart for desktop and print; a stacked phone layout shown only on narrow screens (CSS)."""
    return _M(f'<div class="chart-wide">{wide}</div><div class="chart-compact">{compact}</div>')


def lipid_profile(rows: list[dict[str, object]]) -> Markup:
    """Each lipid relative to its own limit (dashed line). rows: name, value, unit, limit, status, higher_is_better."""
    rows = [r for r in rows if r.get("value") is not None and r.get("limit")]
    if not rows:
        return _M("")
    return _responsive(_lipid_wide(rows), _lipid_compact(rows))


def _lipid_label(r: dict[str, object]) -> str:
    hint = f" (min {_fmt(float(str(r['limit'])))})" if r.get("higher_is_better") else ""
    return f"{_fmt(float(str(r['value'])))} {r['unit']}{hint}"


def _lipid_compact(rows: list[dict[str, object]]) -> str:
    """Phone layout: name and value on one line, a full-width bar under it."""
    ratios = [float(str(r["value"])) / float(str(r["limit"])) for r in rows]
    top = max(2.0, max(ratios) * 1.12)
    w, pad, rh = 320.0, 2.0, 44.0
    h = rh * len(rows) + 22

    def x(ratio: float) -> float:
        return pad + ratio / top * (w - 2 * pad)

    out = [
        f'<svg viewBox="0 0 {w:.0f} {h:.0f}" class="w-full" role="img" aria-label="Lipid profile: each value compared with its limit">'
    ]
    for i, (r, ratio) in enumerate(zip(rows, ratios, strict=True)):
        y = 4 + i * rh
        col = STATUS_VAR.get(str(r["status"]), STATUS_VAR["UNKNOWN"])
        bw = max(x(ratio) - pad, 3)
        out += [
            f'<text x="{pad}" y="{y + 14}" font-size="13" font-weight="600" style="fill:var(--color-slate-700)">'
            f"{escape(str(r['name'])[:24])}</text>",
            f'<text x="{w - pad}" y="{y + 14}" text-anchor="end" font-size="13" font-weight="700" style="fill:var(--color-navy)">'
            f"{escape(_lipid_label(r))}</text>",
            f'<rect x="{pad}" y="{y + 21}" width="{w - 2 * pad}" height="14" rx="7" style="fill:var(--color-slate-100)"/>',
            f'<rect class="anim-bar" x="{pad}" y="{y + 21}" width="{bw:.1f}" height="14" rx="7" style="fill:{col}"/>',
        ]
    out += [
        f'<line x1="{x(1):.1f}" x2="{x(1):.1f}" y1="22" y2="{h - 18:.0f}" stroke-dasharray="4 3" stroke-width="1.5" style="stroke:var(--color-navy);opacity:.55"/>',
        f'<text x="{x(1):.1f}" y="{h - 4:.0f}" text-anchor="middle" font-size="12" font-weight="700" style="fill:var(--color-navy)">limit</text>',
        "</svg>",
    ]
    return "".join(out)


def _lipid_wide(rows: list[dict[str, object]]) -> str:
    ratios = [float(str(r["value"])) / float(str(r["limit"])) for r in rows]
    top = max(2.0, max(ratios) * 1.12)
    left, w, rh = 110.0, 460.0, 30.0
    right = 130.0
    h = rh * len(rows) + 30

    def x(ratio: float) -> float:
        return left + ratio / top * (w - left - right)

    out = [
        f'<svg viewBox="0 0 {w:.0f} {h:.0f}" class="w-full max-w-2xl" role="img" aria-label="Lipid profile: each value compared with its limit">',
        f'<line x1="{x(1):.1f}" x2="{x(1):.1f}" y1="4" y2="{h - 20:.0f}" stroke-dasharray="4 3" stroke-width="1.5" style="stroke:var(--color-navy);opacity:.55"/>',
        f'<text x="{x(1):.1f}" y="{h - 6:.0f}" text-anchor="middle" font-size="10" font-weight="700" style="fill:var(--color-navy)">limit</text>',
    ]
    for i, (r, ratio) in enumerate(zip(rows, ratios, strict=True)):
        y = 6 + i * rh
        col = STATUS_VAR.get(str(r["status"]), STATUS_VAR["UNKNOWN"])
        bw = max(x(ratio) - left, 3)
        out += [
            f'<text x="{left - 8}" y="{y + 15}" text-anchor="end" font-size="11" font-weight="600" style="fill:var(--color-slate-700)">'
            f"{escape(str(r['name']))}</text>",
            f'<rect x="{left}" y="{y + 4}" width="{w - left - right}" height="15" rx="7.5" style="fill:var(--color-slate-100)"/>',
            f'<rect class="anim-bar" x="{left}" y="{y + 4}" width="{bw:.1f}" height="15" rx="7.5" style="fill:{col}"/>',
            f'<rect x="{left + 3}" y="{y + 6}" width="{max(bw - 6, 1):.1f}" height="5" rx="2.5" fill="#fff" opacity=".35"/>',
            f'<text x="{w - right + 8}" y="{y + 15}" font-size="10.5" font-weight="700" style="fill:var(--color-navy)">'
            f"{escape(_lipid_label(r))}</text>",
        ]
    out.append("</svg>")
    return "".join(out)


# ───────────────────────── vertical gauge (thyroid axis) ─────────────────────────


def vertical_gauge(
    label: str, sub: str, value: float | None, lo: float | None, hi: float | None, status: str, unit: str
) -> Markup:
    if value is None:
        return _M("")
    a, b = _domain(value, lo, hi)
    w, h, gx, gy, gw, gh = 150.0, 214.0, 50.0, 26.0, 38.0, 154.0

    def y(v: float) -> float:
        return gy + gh - (min(max(v, a), b) - a) / (b - a) * gh

    col = STATUS_VAR.get(status, STATUS_VAR["UNKNOWN"])
    gid = _uid("vg", label, value, lo, hi, status)
    band_top = y(hi) if hi is not None else gy
    band_bot = y(lo) if lo is not None else gy + gh
    out = [
        f'<svg viewBox="0 0 {w:.0f} {h:.0f}" class="h-52 w-auto" role="img" '
        f'aria-label="{escape(label)} {escape(_fmt(value))} {escape(unit)}, normal {escape(_range_txt(lo, hi))}">',
        f'<defs><linearGradient id="{gid}" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#000" stop-opacity=".12"/>'
        f'<stop offset=".4" stop-color="#fff" stop-opacity=".5"/><stop offset="1" stop-color="#000" stop-opacity=".15"/></linearGradient></defs>',
        f'<text x="{w / 2}" y="14" text-anchor="middle" font-size="12" font-weight="800" style="fill:var(--color-navy)">{escape(label)}</text>',
        f'<rect x="{gx + 5}" y="{gy + 5}" width="{gw}" height="{gh}" rx="19" style="fill:var(--color-navy);opacity:.08"/>',
        f'<rect x="{gx}" y="{gy}" width="{gw}" height="{gh}" rx="19" style="fill:var(--color-slate-100)"/>',
        f'<rect x="{gx}" y="{band_top:.1f}" width="{gw}" height="{max(band_bot - band_top, 2):.1f}" style="fill:var(--color-success);opacity:.4"/>',
        f'<rect x="{gx}" y="{gy}" width="{gw}" height="{gh}" rx="19" fill="url(#{gid})"/>',
        f'<g class="anim-marker"><rect x="{gx - 8}" y="{y(value) - 3.5:.1f}" width="{gw + 16}" height="7" rx="3.5" stroke="#fff" stroke-width="1.5" style="fill:{col}"/>',
        f'<text x="{gx + gw + 14}" y="{y(value) + 4:.1f}" font-size="12.5" font-weight="800" style="fill:{col}">{escape(_fmt(value))}</text></g>',
        f'<text x="{w / 2}" y="{h - 4}" text-anchor="middle" font-size="9.5" style="fill:var(--color-slate-500)">{escape(sub)}</text>',
        "</svg>",
    ]
    return _M("".join(out))


# ───────────────────────── organ-panel dot plot ─────────────────────────


def panel_dots(rows: list[dict[str, object]]) -> Markup:
    """One row per marker; the green band is each marker's own normal range.

    Positions are linear within each marker's range; values beyond the plotted span are pinned to the
    edge with an arrow, and the exact value is printed beside every dot.
    """
    rows = [r for r in rows if r.get("value") is not None]
    if not rows:
        return _M("")
    return _responsive(_dots(rows, compact=False), _dots(rows, compact=True))


def _dots(rows: list[dict[str, object]], *, compact: bool) -> str:
    """Wide: name | track | value on one row. Compact (phones): name and value above a full-width track."""
    if compact:
        left, w, rh = 2.0, 320.0, 42.0
        tl, tr = 8.0, w - 8
        fs = 13.0
    else:
        left, w, rh = 160.0, 420.0, 26.0
        tl, tr = left, w - 70
        fs = 10.5
    span = tr - tl
    h = rh * len(rows) + 8

    def pos(v: float, lo: float | None, hi: float | None) -> tuple[float, str]:
        b0, b1 = tl + span * 0.3, tl + span * 0.7
        if lo is not None and hi is not None and hi > lo:
            xv = b0 + (v - lo) / (hi - lo) * (b1 - b0)
        elif hi is not None and hi:
            xv = tl + v / hi * (b1 - tl)
        elif lo is not None and lo:
            xv = b0 + (v - lo) / lo * (b1 - b0)
        else:
            return (tl + tr) / 2, ""
        if xv > tr:
            return tr, "▶ "
        if xv < tl:
            return tl, "◀ "
        return xv, ""

    out = [
        f'<svg viewBox="0 0 {w:.0f} {h:.0f}" class="w-full{"" if compact else " max-w-2xl"}" role="img" '
        'aria-label="Panel results compared with their normal ranges">'
    ]
    for i, r in enumerate(rows):
        y = 6 + i * rh
        lo = r.get("lo")
        hi = r.get("hi")
        lo_f = float(str(lo)) if lo is not None else None
        hi_f = float(str(hi)) if hi is not None else None
        b0 = tl + span * 0.3 if lo_f is not None else tl
        b1 = tl + span * 0.7
        col = STATUS_VAR.get(str(r["status"]), STATUS_VAR["UNKNOWN"])
        val = float(str(r["value"]))
        xv, arrow = pos(val, lo_f, hi_f)
        if compact:
            ty = y + 22  # track centre
            out += [
                f'<text x="{left}" y="{y + 10}" font-size="{fs}" font-weight="600" style="fill:var(--color-slate-700)">'
                f"{escape(str(r['name'])[:28])}</text>",
                f'<text x="{w - left}" y="{y + 10}" text-anchor="end" font-size="{fs}" font-weight="700" style="fill:{col}">'
                f"{escape(arrow)}{escape(_fmt(val))}</text>",
                f'<rect x="{tl}" y="{ty - 3}" width="{span}" height="6" rx="3" style="fill:var(--color-slate-200)"/>',
                f'<rect x="{b0:.1f}" y="{ty - 4.5}" width="{b1 - b0:.1f}" height="9" rx="4.5" style="fill:var(--color-success);opacity:.45"/>',
                f'<circle class="anim-marker" cx="{xv:.1f}" cy="{ty}" r="7" stroke="#fff" stroke-width="2" style="fill:{col}"/>',
            ]
            continue
        out += [
            f'<text x="{left - 8}" y="{y + 13}" text-anchor="end" font-size="10.5" font-weight="600" style="fill:var(--color-slate-700)">'
            f"{escape(str(r['name'])[:26])}</text>",
            f'<rect x="{tl}" y="{y + 6}" width="{span}" height="6" rx="3" style="fill:var(--color-slate-200)"/>',
            f'<rect x="{b0:.1f}" y="{y + 4.5}" width="{b1 - b0:.1f}" height="9" rx="4.5" style="fill:var(--color-success);opacity:.45"/>',
            f'<circle class="anim-marker" cx="{xv:.1f}" cy="{y + 9}" r="6.5" stroke="#fff" stroke-width="2" style="fill:{col}"/>',
            f'<text x="{tr + 10}" y="{y + 13}" font-size="10.5" font-weight="700" style="fill:{col}">{escape(arrow)}{escape(_fmt(val))}</text>',
        ]
    out.append("</svg>")
    return "".join(out)


# ───────────────────────── trend ─────────────────────────


def trend_line(
    points: list[tuple[date | None, float]], lo: float | None, hi: float | None, status: str
) -> Markup:
    if len(points) < 2:
        return _M("")
    w, h = 340.0, 130.0
    left, right, top, bottom = 34.0, 16.0, 20.0, 24.0
    vals = [v for _, v in points]
    ys = vals + [v for v in (lo, hi) if v is not None]
    a, b = min(ys), max(ys)
    span = (b - a) or abs(b) or 1.0
    a, b = a - span * 0.15, b + span * 0.2
    if min(vals) >= 0 and a < 0:
        a = 0.0

    def X(i: int) -> float:
        return left + i * (w - left - right) / (len(points) - 1)

    def Y(v: float) -> float:
        return top + (b - v) / (b - a) * (h - top - bottom)

    gid = _uid("tl", tuple(points), lo, hi, status)
    col = STATUS_VAR.get(status, STATUS_VAR["UNKNOWN"])
    pts = [(X(i), Y(v)) for i, (_, v) in enumerate(points)]
    line = " ".join(f"{px:.1f},{py:.1f}" for px, py in pts)
    area = f"{pts[0][0]:.1f},{h - bottom} " + line + f" {pts[-1][0]:.1f},{h - bottom}"
    band_top = Y(hi) if hi is not None else top
    band_bot = Y(lo) if lo is not None else h - bottom
    out = [
        f'<svg viewBox="0 0 {w:.0f} {h:.0f}" class="w-full max-w-md" role="img" aria-label="Trend of your results over time">',
        f'<defs><linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#1456A8" stop-opacity=".28"/>'
        f'<stop offset="1" stop-color="#1456A8" stop-opacity="0"/></linearGradient></defs>',
        f'<rect x="{left}" y="{band_top:.1f}" width="{w - left - right}" height="{max(band_bot - band_top, 0):.1f}" rx="4" '
        f'style="fill:var(--color-success);opacity:.13"/>',
    ]
    for lim in (lo, hi):
        if lim is not None:
            out.append(
                f'<text x="{left - 5}" y="{Y(lim) + 3:.1f}" text-anchor="end" font-size="9" style="fill:var(--color-slate-500)">{escape(_fmt(lim))}</text>'
            )
    out += [
        f'<polygon points="{area}" fill="url(#{gid})"/>',
        f'<polyline points="{line}" fill="none" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" style="stroke:var(--color-royal)"/>',
    ]
    for i, ((d, v), (px, py)) in enumerate(zip(points, pts, strict=True)):
        last = i == len(points) - 1
        out.append(
            f'<circle cx="{px:.1f}" cy="{py:.1f}" r="{6 if last else 4.5}" stroke="#fff" stroke-width="2" '
            f'style="fill:{col if last else "var(--color-royal)"}"/>'
            f'<text x="{px:.1f}" y="{py - 10:.1f}" text-anchor="middle" font-size="10" font-weight="700" style="fill:var(--color-navy)">{escape(_fmt(v))}</text>'
            f'<text x="{px:.1f}" y="{h - 7}" text-anchor="middle" font-size="9" style="fill:var(--color-slate-500)">{escape(d.strftime("%b %y") if d else "—")}</text>'
        )
    out.append("</svg>")
    return _M("".join(out))


# ───────────────────────── BMI gauge (semicircle) ─────────────────────────

BMI_BANDS = (
    (15.0, 18.5, "var(--color-sky)", "Under"),
    (18.5, 23.0, "var(--color-success)", "Normal"),
    (23.0, 25.0, "var(--color-amber)", "Over"),
    (25.0, 35.0, "var(--color-alert)", "Obese"),
)


def bmi_gauge(bmi: float) -> Markup:
    lo, hi, cx, cy, r = 15.0, 35.0, 130.0, 122.0, 92.0

    def pt(v: float, rr: float) -> tuple[float, float]:
        t = math.pi * (1 - (min(max(v, lo), hi) - lo) / (hi - lo))
        return cx + rr * math.cos(t), cy - rr * math.sin(t)

    out = [
        f'<svg viewBox="0 0 260 156" class="w-full max-w-xs" role="img" aria-label="BMI {escape(_fmt(bmi))}">'
    ]
    for a0, a1, col, label in BMI_BANDS:
        (x0, y0), (x1, y1) = pt(a0, r), pt(a1, r)
        out.append(
            f'<path d="M{x0:.1f},{y0:.1f} A{r},{r} 0 0 1 {x1:.1f},{y1:.1f}" fill="none" stroke-width="22" style="stroke:{col}"/>'
        )
        mx, my = pt((a0 + a1) / 2, r + 22)
        out.append(
            f'<text x="{mx:.1f}" y="{my:.1f}" text-anchor="middle" font-size="9.5" font-weight="600" style="fill:var(--color-slate-600)">{label}</text>'
        )
    out.append(
        f'<path d="M{cx - r + 8},{cy} A{r - 8},{r - 8} 0 0 1 {cx + r - 8},{cy}" fill="none" stroke="#fff" stroke-opacity=".35" stroke-width="5"/>'
    )
    nx, ny = pt(bmi, r - 18)
    out += [
        f'<line class="anim-marker" x1="{cx}" y1="{cy}" x2="{nx:.1f}" y2="{ny:.1f}" stroke-width="5" stroke-linecap="round" style="stroke:var(--color-navy)"/>',
        f'<circle cx="{cx}" cy="{cy}" r="10" style="fill:var(--color-navy)"/>',
        "</svg>",
    ]
    return _M("".join(out))


# ───────────────────────── compare up to 3 results ─────────────────────────


def compare_bars(
    points: list[tuple[date | None, float]],
    lo: float | None,
    hi: float | None,
    unit: str = "",
    *,
    dark: bool = False,
) -> Markup:
    """Side-by-side bars for the latest results (max 3, oldest → newest) against the normal band.

    Bars share one linear scale starting at 0, so their heights compare honestly. Each bar is coloured
    by whether it lies inside the current normal range; exact values and dates are printed.
    """
    pts = points[-3:]
    if len(pts) < 2:
        return _M("")
    w, h, base, top = 260.0, 150.0, 118.0, 22.0
    vmax = max([v for _, v in pts] + [x for x in (hi, lo) if x is not None]) * 1.15 or 1.0

    def y(v: float) -> float:
        return base - max(v, 0) / vmax * (base - top)

    text = "#E2E8F0" if dark else "var(--color-navy)"
    sub = "#94A3B8" if dark else "var(--color-slate-500)"
    track = "#1E3A6E" if dark else "var(--color-slate-100)"
    out = [
        f'<svg viewBox="0 0 {w:.0f} {h:.0f}" class="w-full max-w-[16rem]" role="img" '
        f'aria-label="Last {len(pts)} results: {escape(", ".join(_fmt(v) for _, v in pts))} {escape(unit)}">'
    ]
    if lo is not None or hi is not None:
        y_hi = y(hi) if hi is not None else top
        y_lo = y(lo) if lo is not None else base
        out.append(
            f'<rect x="14" y="{y_hi:.1f}" width="{w - 28:.0f}" height="{max(y_lo - y_hi, 2):.1f}" rx="4" '
            f'fill="#34D399" fill-opacity="{0.16 if dark else 0.14}"/>'
        )
    slot = (w - 28) / len(pts)
    for i, (d, v) in enumerate(pts):
        inside = (lo is None or v >= lo) and (hi is None or v <= hi)
        col = "#34D399" if inside else "#F87171"
        bx = 14 + i * slot + slot * 0.25
        bw = slot * 0.5
        last = i == len(pts) - 1
        out += [
            f'<rect x="{bx:.1f}" y="{top:.1f}" width="{bw:.1f}" height="{base - top:.1f}" rx="8" fill="{track}"/>',
            f'<rect class="anim-bar" x="{bx:.1f}" y="{y(v):.1f}" width="{bw:.1f}" height="{base - y(v):.1f}" rx="8" fill="{col}" '
            f'fill-opacity="{1 if last else 0.6}"/>',
            f'<text x="{bx + bw / 2:.1f}" y="{y(v) - 6:.1f}" text-anchor="middle" font-size="12" font-weight="800" fill="{text}">'
            f"{escape(_fmt(v))}</text>",
            f'<text x="{bx + bw / 2:.1f}" y="{base + 15:.0f}" text-anchor="middle" font-size="10" fill="{sub}">'
            f"{escape(d.strftime('%b %y') if d else '—')}</text>",
            f'<text x="{bx + bw / 2:.1f}" y="{base + 28:.0f}" text-anchor="middle" font-size="9" font-weight="700" fill="{sub}">'
            f"{'LATEST' if last else ''}</text>",
        ]
    out.append("</svg>")
    return _M("".join(out))
