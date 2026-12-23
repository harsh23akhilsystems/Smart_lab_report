"""Builds the template context for the PATIENT report from an allow-list.

Doctor-only data (doctorOnlyConsiderations, current medicines) is never read here.
Numbers come only from the rules snapshot; AI text only from the guarded PatientAdvice.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from markupsafe import Markup

from app.i18n import translator
from app.models import Consultation, Patient, Report, ReportStatus
from app.services.ai.advice.fallback import fallback_explanation
from app.services.ai.advice.schemas import LIFESTYLE_ORDER, ConsultationOutput, PatientAdvice
from app.services.ai.safety.postprocess import DOCTOR_GUIDED_CODES
from app.services.bodymap.categories import CategoryState, category_states
from app.services.bodymap.illustrated import render_body_map
from app.services.hospitals.print_template import PLAIN, Layout, PrintTemplate, layout
from app.services.hospitals.service import Brand
from app.services.report import diet_photos, food_art, icons, lifestyle_photos, svg_charts
from app.services.report.icons import group_badge
from app.services.report.sections import BODY_SECTIONS, GUIDANCE_SECTIONS, SECTIONS, body_of, sections_for
from app.services.report.visuals import (
    biomarker_visual,
    first_sentence,
    group_visual,
    interpretation,
    short_name,
)
from app.services.rules.catalog import Analyte, load_catalog
from app.services.rules.models import OUT_OF_RANGE, EvaluatedResult, RulesResult, Status
from app.services.rules.severity import group_key, sort_results

GROUP_DISPLAY_ORDER = (
    "cbc",
    "diabetes",
    "lipid",
    "liver",
    "kidney",
    "electrolytes",
    "thyroid",
    "vitamins",
    "iron",
    "inflammation",
    "cardiac_risk",
    "urine",
    "other",
)

Translator = Callable[..., str]
Mode = Literal["web", "print"]


@dataclass
class OorCard:
    result: EvaluatedResult
    what_it_is: str
    impact: str
    causes: list[str]
    questions: list[str]
    range_svg: Markup
    trend_svg: Markup
    interp: str = ""
    why: str = ""
    badge: Markup = Markup("")


@dataclass
class Overview:
    total: int
    normal: int
    borderline: int
    abnormal: int
    unknown: int
    ring: Markup
    summary: str
    findings: list[OorCard]
    attention_groups: list[str]


@dataclass
class ReportView:
    report_id: str
    public_ref: str
    status: str
    patient_name: str
    age: int | None
    gender: str
    report_date: date | None
    sample_date: date | None
    package_name: str | None
    lang: str
    mode: Mode
    rules: RulesResult
    advice: PatientAdvice
    ai_assisted: bool
    doctor_reviewed: bool
    notice: str | None
    oor_cards: list[OorCard]
    oor_rows: list[EvaluatedResult]
    groups: list[tuple[str, list[EvaluatedResult]]]
    group_visuals: dict[str, Markup]
    overview: Overview
    eat_groups: list[tuple[str, list[Any], list[Any]]]
    lifestyle_groups: list[tuple[str, list[str]]]
    lifestyle_photos: dict[str, dict[str, str | int] | None]  # section 13 card photo per category
    nutrient_links: dict[int, list[str]]
    body_map_svg: Markup
    bm_states: list[CategoryState]
    bm_compare: dict[str, Markup]
    bm_active: str | None
    bmi_svg: Markup
    toc: list[dict[str, Any]]
    sections: tuple[Any, ...] = SECTIONS
    body_sections: tuple[Any, ...] = BODY_SECTIONS
    guidance_sections: frozenset[str] = GUIDANCE_SECTIONS
    names: dict[str, str] = field(default_factory=dict)
    diet: dict[str, Any] = field(default_factory=dict)  # section 10 (see _diet_view)
    downloaded: bool = False  # cover: the PDF was downloaded at least once
    consulted: bool = False  # cover: a doctor reviewed and approved the report
    # Hospital branding (None = standard Smart Lab branding) and the PDF printing format.
    brand: Brand | None = None
    tpl: PrintTemplate = field(default_factory=lambda: PLAIN)
    layout: Layout | None = None


def _diet_view(
    advice: PatientAdvice,
    rules: RulesResult,
    names: Mapping[str, str],
    *,
    mode: str = "web",
    diet: str = "veg",
) -> dict[str, Any]:
    """Section 10 data: visual cards + dish-based meal plan, with an illustration for each.

    Older reports (and doctor-edited ones) may have no dietCards / dishes: principles and plain meal
    items are shown in the same card layout, with the illustration picked from the text.
    """
    cards: list[dict[str, Any]] = []
    for c in advice.dietCards:
        # Names only (food chips + title): advice text such as "avoid added butter" must not put
        # butter on the picture.
        art_keys = food_art.platter_keys(c.image, c.foods, c.title, category=c.category)
        theme = diet_photos.theme_for(c.category, c.title, c.foods)
        cards.append(
            {
                "category": c.category,
                "title": c.title,
                "why": c.why,
                "foods": c.foods,
                "swap_from": c.swapFrom,
                "art": food_art.platter_svg(art_keys),
                # Real photo when the curated library has one; else the drawing above is shown.
                "photo": diet_photos.photo(theme, embed=mode == "print", diet=diet),
                "links": [names.get(x, x) for x in c.linkedTo],
            }
        )
    if not cards:  # legacy: principles → simple "eat more" style cards
        for pr in advice.diet.principles:
            cards.append(
                {
                    "category": "include",
                    "title": pr.title,
                    "why": pr.detail,
                    "foods": [],
                    "swap_from": "",
                    "art": food_art.platter_svg(
                        food_art.platter_keys(None, [], pr.title, category="include")
                    ),
                    "photo": diet_photos.photo(
                        diet_photos.theme_for("include", pr.title, []),
                        embed=mode == "print",
                        diet=diet,
                    ),
                    "links": [names.get(x, x) for x in pr.linkedTo],
                }
            )
    meals = []
    for m in advice.diet.sampleDayPlan:
        dishes: list[dict[str, Any]] = [
            {"name": d.name, "note": d.note, "image": d.image} for d in m.dishes
        ] or [{"name": it, "note": "", "image": None} for it in m.items[:3]]
        if not dishes:
            continue
        meal_keys: list[str] = []
        for d in dishes:
            for k in food_art.pick_all(d["image"], d["name"]):  # dish name only, not the note
                if k not in meal_keys:
                    meal_keys.append(k)
        meals.append(
            {
                "slot": m.meal,
                "dishes": dishes,
                "art": food_art.platter_svg(meal_keys[:4] or ["plate"]),
            }
        )
    abnormal = {r.code for r in rules.results if r.status in OUT_OF_RANGE}
    return {
        "cards": cards,
        "meals": meals,
        "doctor_guided": bool(abnormal & DOCTOR_GUIDED_CODES),
    }


def _advice(consultation: Consultation | None, rules: RulesResult) -> PatientAdvice:
    if consultation is None:
        return PatientAdvice.model_validate({"weightManagement": {"summary": "", "tips": []}, "diet": {}})
    return ConsultationOutput.model_validate(consultation.output).patient_view()


def _group_of(code: str, cat_groups: Mapping[str, str]) -> str:
    return cat_groups.get(code.upper(), "general")


def _build_toc(
    t: Any,
    rules: RulesResult,
    groups: list[tuple[str, list[EvaluatedResult]]],
    cards: list[OorCard],
    pages: dict[str, int],
    sections: tuple[Any, ...] = SECTIONS,
) -> list[dict[str, Any]]:
    """Table of contents for THIS report: fixed section list + per-report notes and sub-entries.

    Page numbers come from hidden print markers ([[Snn]], [[B:CODE]], [[G:group]]); web uses anchors.
    """
    # Results without a normal range (status UNKNOWN) can't be "in range"; leave them out of the
    # count so this note matches the overview ring ("35 of 47 in range").
    n_total = sum(r.status != Status.UNKNOWN for r in rules.results)
    n_oor = len(rules.out_of_range)
    n_ok = sum(r.status == Status.NORMAL for r in rules.results)
    areas = sum(1 for c in rules.organ_systems if c.abnormal)
    notes: dict[str, str] = {
        "overview": t("toc.note.overview", n=n_ok, total=n_total),
        "body_map": t("toc.note.body_map", n=areas) if areas else t("toc.note.body_map_ok"),
        "oor_summary": t("toc.note.oor", n=n_oor) if n_oor else t("toc.note.all_in_range"),
        "oor_details": t("toc.note.oor", n=n_oor) if n_oor else t("toc.note.all_in_range"),
        "detailed_results": t("toc.note.panels", n=len(groups)),
        "weight": (
            t(
                "toc.note.weight",
                bmi=f"{rules.weight.bmi:.1f}",
                band=t(f"weight.band.{rules.weight.bmi_band}"),
            )
            if rules.weight
            else t("toc.note.weight_missing")
        ),
        "followups": t("toc.note.followups", n=len(rules.followups))
        if rules.followups
        else t("toc.note.none"),
    }
    children: dict[str, list[dict[str, Any]]] = {
        "oor_details": [
            {
                "title": c.result.display_name,
                "status": c.result.status.value,
                "anchor": f"oor-{c.result.code}",
                "page": pages.get(f"b:{c.result.code}"),
            }
            for c in cards
        ],
        "detailed_results": [
            {
                "title": t(f"group.{g}"),
                "status": "HIGH" if any(r.status in OUT_OF_RANGE for r in rs) else "NORMAL",
                "anchor": f"grp-{g}",
                "page": pages.get(f"g:{g}"),
            }
            for g, rs in groups
        ],
    }
    return [
        {
            "number": s.number,
            "key": s.key,
            "title": t(f"section.{s.key}"),
            "page": pages.get(s.key),
            "note": notes.get(s.key, ""),
            "children": children.get(s.key, []),
        }
        for s in sections
        if s.key not in ("cover", "contents", "back_cover")
    ]


def _most_serious_first(rules: RulesResult) -> RulesResult:
    """Render-time copy ordered most serious first (the stored snapshot is not changed).

    out_of_range → sections 4, 6, 7; organ_systems → body-system cards in section 4.
    """
    by_code = {r.code: r for r in rules.results}
    oor = [r.code for r in sort_results(by_code[c] for c in rules.out_of_range)]
    by_group: dict[str, list[EvaluatedResult]] = {}
    for r in rules.results:
        by_group.setdefault(r.group, []).append(r)
    systems = sorted(
        rules.organ_systems,
        key=lambda c: (c.status == "not_tested", group_key(by_group.get(c.key, []))),
    )
    return rules.model_copy(update={"out_of_range": oor, "organ_systems": systems})


def _trim_causes(causes: list[str]) -> list[str]:
    """Show one point fewer under "Possible common causes" (owner request); keep at least one."""
    return causes[:-1] if len(causes) > 1 else list(causes)


def _oor_cards(
    rules: RulesResult, advice: PatientAdvice, cat: dict[str, Analyte], t: Translator
) -> list[OorCard]:
    """One card per out-of-range result, most serious first; AI text where valid, else fallback text."""
    by_code = {r.code: r for r in rules.results}
    expl = {pe.code: pe for pe in advice.parameterExplanations}
    cards = []
    for code in rules.out_of_range:  # already most serious first
        r = by_code[code]
        fb = fallback_explanation(code, r.status.value, r.value)
        ai = expl.get(code)
        impact = ai.impact if ai and ai.impact else fb.impact
        cards.append(
            OorCard(
                result=r,
                what_it_is=(ai.whatItIs if ai and ai.whatItIs else fb.whatItIs),
                impact=impact,
                causes=_trim_causes(ai.commonCauses if ai and ai.commonCauses else fb.commonCauses),
                questions=(ai.doctorQuestions if ai and ai.doctorQuestions else fb.doctorQuestions),
                range_svg=biomarker_visual(r, cat[code]),
                trend_svg=svg_charts.trend_line(
                    [(p.date, p.value) for p in r.trend.history],
                    r.ref_low,
                    r.ref_high,
                    r.status.value,
                ),
                interp=interpretation(r, t),
                why=first_sentence(impact),
                badge=group_badge(r.group),
            )
        )
    return cards


def _result_groups(rules: RulesResult) -> list[tuple[str, list[EvaluatedResult]]]:
    """Result panels, most serious panel first; rows inside a panel keep the usual lab order."""
    groups = []
    for g in GROUP_DISPLAY_ORDER:
        rs = [r for r in rules.results if r.group == g]
        if rs:
            groups.append((g, rs))
    # Stable sort keeps GROUP_DISPLAY_ORDER for panels that are equally serious.
    groups.sort(key=lambda item: group_key(item[1]))
    return groups


def _overview(rules: RulesResult, cards: list[OorCard], t: Translator) -> Overview:
    n_abn = sum(r.status in OUT_OF_RANGE for r in rules.results)
    n_bl = sum(r.status == Status.BORDERLINE for r in rules.results)
    n_unk = sum(r.status == Status.UNKNOWN for r in rules.results)
    n_ok = len(rules.results) - n_abn - n_bl - n_unk
    n_rated = len(rules.results) - n_unk  # same total as the ring and the contents note
    if n_abn:
        top = sorted((c for c in rules.organ_systems if c.abnormal), key=lambda c: -c.abnormal)[:3]
        summary = t(
            "overview.summary_critical"
            if any(r.status == Status.CRITICAL for r in rules.results)
            else ("overview.summary_all" if n_abn == n_rated else "overview.summary_some"),
            n=n_abn,
            total=n_rated,
            areas=", ".join(t(f"organ.{c.key}") for c in top),
        )
    elif n_bl:
        summary = t("overview.summary_borderline", n=n_bl, total=n_rated)
    elif n_rated:
        summary = t("overview.summary_none", total=n_rated)
    else:  # no result has a normal range: never claim they are "within the healthy range"
        summary = t("overview.summary_unrated", total=len(rules.results))
    return Overview(
        total=len(rules.results),
        normal=n_ok,
        borderline=n_bl,
        abnormal=n_abn,
        unknown=n_unk,
        ring=svg_charts.range_ring(n_ok, n_bl, n_abn, label=t("overview.in_range")),
        summary=summary,
        findings=cards[:4],
        attention_groups=[c.key for c in rules.organ_systems if c.abnormal],
    )


def _eat_groups(
    advice: PatientAdvice, groups: list[tuple[str, list[EvaluatedResult]]], cat_groups: dict[str, str]
) -> list[tuple[str, list[Any], list[Any]]]:
    """Eat / avoid items grouped by the panel of their first linked result, general advice last."""
    eat_by: dict[str, tuple[list[Any], list[Any]]] = {}
    for column, items in ((0, advice.eat), (1, advice.avoid)):
        for item in items:
            key = _group_of(item.linkedTo[0], cat_groups) if item.linkedTo else "general"
            eat_by.setdefault(key, ([], []))[column].append(item)
    # Same order as the result panels (most serious first), general advice last.
    shown = dict(groups)
    order = [g for g, _ in groups] + [g for g in GROUP_DISPLAY_ORDER if g not in shown] + ["general"]
    return [(k, *eat_by[k]) for k in sorted(eat_by, key=lambda k: order.index(k) if k in order else 99)]


def _notice(patient: Patient, t: Translator) -> str | None:
    if patient.is_pregnant:
        return t("notice.pregnant")
    if patient.age is not None and patient.age < 18:
        return t("notice.minor")
    return None


def _body_map(rules: RulesResult) -> tuple[list[Any], dict[str, Markup], str | None]:
    """(category states, compare charts for results with history, the category to open first)."""
    states = category_states(rules.results)
    compare = {
        r.code: svg_charts.compare_bars(
            [(pt.date, pt.value) for pt in r.trend.history], r.ref_low, r.ref_high, r.unit, dark=True
        )
        for s_ in states
        for r in s_.results
        if len(r.trend.history) >= 2
    }
    active = next(
        (s_.key for s_ in states if s_.state in ("critical", "abnormal")),
        next((s_.key for s_ in states if s_.state != "not_tested"), None),
    )
    return states, compare, active


def build_patient_context(
    report: Report,
    rules: RulesResult,
    consultation: Consultation | None,
    *,
    patient: Patient | None = None,
    lang: str = "en",
    mode: Mode = "web",
    page_map: dict[str, int] | None = None,
    brand: Brand | None = None,
    template: PrintTemplate | None = None,
) -> dict[str, Any]:
    """Everything the patient report templates need (an allow-list: no doctor-only data).

    `brand`: this report's own hospital branding (hospitals.service.brand_for). `template`: the PDF
    printing format; the web page always shows the full branding.

    `patient`: give it when `report` is a copy not attached to a session; else `report.patient`."""
    t = translator(lang)
    cat = load_catalog().by_code()
    rules = _most_serious_first(rules)
    advice = _advice(consultation, rules)
    by_code = {r.code: r for r in rules.results}
    names = {r.code: short_name(r.display_name, 28) for r in rules.results}
    p = patient if patient is not None else report.patient
    tpl = template if (template is not None and mode == "print") else PLAIN

    cards = _oor_cards(rules, advice, cat, t)
    groups = _result_groups(rules)
    sample_dates = [r.sample_date for r in rules.results if r.sample_date]
    shown = sections_for(has_height_weight=bool(p.height_cm and p.weight_kg))
    bm_states, bm_compare, bm_active = _body_map(rules)

    view = ReportView(
        report_id=report.id,
        public_ref=report.public_ref,
        status=report.status.value,
        patient_name=p.name,
        age=p.age,
        gender=p.gender,
        report_date=(report.generated_at.date() if report.generated_at else None),
        sample_date=max(sample_dates) if sample_dates else None,
        package_name=report.package_name,
        lang=lang,
        mode=mode,
        rules=rules,
        advice=advice,
        ai_assisted=bool(consultation and not consultation.is_fallback),
        doctor_reviewed=bool(
            (consultation and consultation.doctor_edited) or report.status == ReportStatus.DOCTOR_APPROVED
        ),
        notice=_notice(p, t),
        oor_cards=cards,
        oor_rows=[by_code[c] for c in rules.out_of_range],
        groups=groups,
        group_visuals={g: group_visual(g, rs, cat) for g, rs in groups},
        overview=_overview(rules, cards, t),
        eat_groups=_eat_groups(advice, groups, {c: a.group for c, a in cat.items()}),
        lifestyle_groups=[(c, [x.tip for x in advice.lifestyle if x.category == c]) for c in LIFESTYLE_ORDER],
        lifestyle_photos={c: lifestyle_photos.photo(c, embed=mode == "print") for c in LIFESTYLE_ORDER},
        nutrient_links={
            i: [names.get(c.upper(), c) for c in n.linkedTo] for i, n in enumerate(advice.nutrients)
        },
        sections=shown,
        body_sections=body_of(shown),
        # The medical illustration everywhere: clickable on the web, static in the PDF.
        body_map_svg=render_body_map(bm_states, p.gender, interactive=mode == "web"),
        bm_states=bm_states,
        bm_compare=bm_compare,
        bm_active=bm_active,
        bmi_svg=svg_charts.bmi_gauge(rules.weight.bmi) if rules.weight else Markup(""),
        toc=_build_toc(t, rules, groups, cards, page_map or {}, shown),
        names=names,
        diet=_diet_view(advice, rules, names, mode=mode, diet=p.diet_preference or "veg"),
        downloaded=report.downloaded_at is not None,
        consulted=report.status == ReportStatus.DOCTOR_APPROVED,
        brand=brand,
        tpl=tpl,
        layout=layout(
            tpl, has_brand=brand is not None, has_accreditation=bool(brand and brand.accreditations)
        ),
    )
    return {
        "v": view,
        "t": t,
        "lang": lang,
        "Status": Status,
        "OUT_OF_RANGE": OUT_OF_RANGE,
        "icon": icons.icon,
        "group_badge": icons.group_badge,
        "section_badge": icons.section_badge,
        "lifestyle_badge": icons.lifestyle_badge,
    }
