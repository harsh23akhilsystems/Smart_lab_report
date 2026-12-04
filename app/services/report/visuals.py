"""Choose the right visual for each biomarker / panel, and write the one-line interpretation.

Everything here is deterministic and uses only the rules snapshot (no AI, no invented values).
The zone thresholds come from rules.status.zone_bounds, so visuals always agree with the status.
"""

import re
from collections.abc import Callable

from markupsafe import Markup

from app.config import get_settings
from app.services.report import svg_charts
from app.services.rules.catalog import Analyte
from app.services.rules.models import EvaluatedResult, Status
from app.services.rules.status import zone_bounds

# Nutrient-style markers: shown as a "tank" against the minimum healthy level.
NUTRIENT_CODES = frozenset({"VITD", "B12", "FOLATE", "FERRITIN", "IRON"})
LIPID_ORDER = ("TC", "LDL", "HDL", "TG", "VLDL", "NONHDL")
THYROID_PAIRS = (("TSH", "FT4"), ("TSH", "T4"), ("TSH", "FT3"))


def biomarker_visual(r: EvaluatedResult, a: Analyte) -> Markup:
    if r.value is None:
        return Markup("")
    if (
        r.code in NUTRIENT_CODES
        and r.ref_low is not None
        and r.status in (Status.LOW, Status.BORDERLINE, Status.NORMAL)
    ):
        return svg_charts.nutrient_tank(r.value, r.ref_low, r.ref_high, r.status.value, r.unit)
    bl_lo, bl_hi = zone_bounds(a, r.ref_low, r.ref_high, get_settings().borderline_pct)
    return svg_charts.zone_scale(
        r.value,
        r.ref_low,
        r.ref_high,
        r.status.value,
        r.unit,
        bl_lo=bl_lo,
        bl_hi=bl_hi,
        low_flagged=a.direction != "high_bad",
        high_flagged=a.direction != "low_bad",
    )


def group_visual(group: str, results: list[EvaluatedResult], catalog: dict[str, Analyte]) -> Markup:
    """A panel-level picture chosen by what the panel measures."""
    by = {r.code: r for r in results if r.value is not None}
    if group == "lipid":
        rows: list[dict[str, object]] = []
        for code in LIPID_ORDER:
            r = by.get(code)
            if r is None:
                continue
            a = catalog[code]
            higher_better = a.direction == "low_bad"
            limit = r.ref_low if higher_better else r.ref_high
            if limit:
                rows.append(
                    {
                        "name": r.display_name.replace(" Cholesterol", ""),
                        "value": r.value,
                        "unit": r.unit,
                        "limit": limit,
                        "status": r.status.value,
                        "higher_is_better": higher_better,
                    }
                )
        if rows:
            return svg_charts.lipid_profile(rows)
    if group == "thyroid":
        for a_code, b_code in THYROID_PAIRS:
            if a_code in by and b_code in by:
                ra, rb = by[a_code], by[b_code]
                return (
                    Markup('<div class="flex flex-wrap items-end justify-center gap-6">')
                    + svg_charts.vertical_gauge(
                        "TSH",
                        "signal from the brain",
                        ra.value,
                        ra.ref_low,
                        ra.ref_high,
                        ra.status.value,
                        ra.unit,
                    )
                    + Markup('<div class="pb-24 text-2xl text-slate-400" aria-hidden="true">⇄</div>')
                    + svg_charts.vertical_gauge(
                        rb.display_name,
                        "hormone from the thyroid",
                        rb.value,
                        rb.ref_low,
                        rb.ref_high,
                        rb.status.value,
                        rb.unit,
                    )
                    + Markup("</div>")
                )
    if group == "vitamins":
        tanks = [
            Markup('<figure class="flex flex-col items-center gap-1">')
            + biomarker_visual(r, catalog[r.code])
            + Markup('<figcaption class="text-xs font-semibold text-navy">')
            + short_name(r.display_name)
            + Markup("</figcaption></figure>")
            for r in by.values()
        ]
        if tanks:
            return (
                Markup('<div class="flex flex-wrap items-end justify-center gap-6">')
                + Markup("").join(tanks)
                + Markup("</div>")
            )
    panel: list[dict[str, object]] = [
        {
            "name": short_name(r.display_name),
            "value": r.value,
            "lo": r.ref_low,
            "hi": r.ref_high,
            "status": r.status.value,
        }
        for r in results
        if r.value is not None
    ]
    if panel:
        return svg_charts.panel_dots(panel)
    # Word results only (e.g. urine "Nil", "Trace"): labelled chips, still status-coloured.
    chips = [
        Markup('<li class="pill-{}">').format(r.status.value)
        + short_name(r.display_name)
        + Markup(": <b>")
        + (r.value_text or "—")
        + Markup("</b></li>")
        for r in results
    ]
    return Markup('<ul class="flex flex-wrap gap-2">') + Markup("").join(chips) + Markup("</ul>")


def short_name(name: str, limit: int = 22) -> str:
    """'Mean Corpuscular Haemoglobin Concentration (MCHC)' → 'MCHC'; 'HbA1c (Glycated …)' → 'HbA1c'."""
    if len(name) <= limit:
        return name
    m = re.match(r"^(.*?)\s*\(([^)]+)\)\s*$", name)
    if m:
        head, inner = m.group(1).strip(), m.group(2).strip()
        if len(head) <= limit:
            return head
        if len(inner) <= limit:
            return inner
    return name[: limit - 1].rstrip() + "…"


def first_sentence(text: str) -> str:
    m = re.match(r"(.+?[.!?।])(\s|$)", text.strip())
    return m.group(1) if m else text.strip()


def interpretation(r: EvaluatedResult, t: Callable[..., str]) -> str:
    """One plain sentence from the real status and trend."""
    name = r.display_name
    key = {
        Status.CRITICAL: "interp.critical",
        Status.HIGH: "interp.high",
        Status.LOW: "interp.low",
        Status.BORDERLINE: "interp.borderline",
        Status.NORMAL: "interp.normal",
    }.get(r.status, "interp.unknown")
    trend = ""
    if r.trend.direction in ("up", "down"):
        trend = t(f"interp.trend.{r.trend.direction}")
        if r.trend.meaning in ("improving", "worsening"):
            trend += t(f"interp.meaning.{r.trend.meaning}")
    elif r.trend.direction == "stable":
        trend = t("interp.trend.stable")
    return t(key, name=name, trend=trend)
