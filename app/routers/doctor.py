"""Doctor dashboard: queue, review, prescription, advice edits, approve & sign. doctor-review.md."""

import base64
import io
from datetime import UTC, datetime
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from PIL import Image
from sqlalchemy import select

from app.models import Consultation, Prescription, Report, ReportStatus, Role, User
from app.security import CSRF, DB
from app.security import require_role as _rr
from app.services.ai.guard import has_medicine
from app.services.ai.schemas import DIET_CARD_ORDER, LIFESTYLE_ORDER, MEAL_SLOTS, ConsultationOutput
from app.services.ai.service import active_consultation
from app.services.audit import audit
from app.services.report.generate import current_prescription
from app.services.rules.models import RulesResult
from app.services.storage import get_storage
from app.web import templates

router = APIRouter(prefix="/doctor")
Doctor = Annotated[User, Depends(_rr(Role.DOCTOR))]

FREQUENCIES = [
    "OD (once daily)",
    "BD (twice daily)",
    "TDS (three times)",
    "QID (four times)",
    "HS (at bedtime)",
    "SOS (when needed)",
    "Weekly",
    "Custom",
]
TIMINGS = [
    "Empty stomach",
    "Before food",
    "With food",
    "After food",
    "At bedtime",
    "Not applicable",
]
RX_FIELDS = ("medicine", "dose", "frequency", "duration", "timing_with_food", "instructions")
MAX_SIGNATURE_BYTES = 500 * 1024


def _report(db: DB, report_id: str) -> Report:
    r = db.get(Report, report_id)
    if r is None:
        raise HTTPException(404, "Report not found.")
    return r


def _signature_uri(user: User) -> str | None:
    if not user.signature_path:
        return None
    try:
        return "data:image/png;base64," + base64.b64encode(get_storage().get(user.signature_path)).decode()
    except Exception:
        return None


@router.get("", response_class=HTMLResponse)
def queue(request: Request, user: Doctor, db: DB) -> Response:
    pending = list(
        db.scalars(
            select(Report)
            .where(Report.status == ReportStatus.AWAITING_DOCTOR_REVIEW)
            .order_by(Report.generated_at.asc())
        )
    )
    recent = list(
        db.scalars(
            select(Report)
            .where(Report.status == ReportStatus.DOCTOR_APPROVED)
            .order_by(Report.approved_at.desc())
            .limit(20)
        )
    )
    rows = []
    for r in pending:
        rules = RulesResult.model_validate(r.rules_snapshot) if r.rules_snapshot else None
        rows.append({"r": r, "rules": rules})
    return templates.TemplateResponse(
        request,
        "doctor/queue.html",
        {
            "rows": rows,
            "recent": recent,
            "profile_ok": bool(user.registration_no and user.signature_path),
        },
    )


def _advice_form(out: ConsultationOutput) -> dict[str, Any]:
    return {
        "weight_summary": out.weightManagement.summary,
        "weight_tips": "\n".join(out.weightManagement.tips),
        # One card per line: category :: title :: why :: food, food :: swap-from (older reports: principles)
        "diet_cards": "\n".join(
            [
                " :: ".join([c.category, c.title, c.why, ", ".join(c.foods), c.swapFrom]).rstrip(" :")
                for c in out.dietCards
            ]
            or [f"include :: {p.title} :: {p.detail}" for p in out.diet.principles]
        ),
        "meals": {
            m.meal: "; ".join(f"{d.name} :: {d.note}" if d.note else d.name for d in m.dishes)
            or "; ".join(m.items)
            for m in out.diet.sampleDayPlan
        },
        "eat": "\n".join(f"{e.item} :: {e.reason}" for e in out.eat),
        "avoid": "\n".join(f"{e.item} :: {e.reason}" for e in out.avoid),
        "lifestyle": {c: "\n".join(t.tip for t in out.lifestyle if t.category == c) for c in LIFESTYLE_ORDER},
    }


@router.get("/reports/{report_id}", response_class=HTMLResponse)
def review(request: Request, report_id: str, user: Doctor, db: DB) -> Response:
    report = _report(db, report_id)
    if report.rules_snapshot is None:
        raise HTTPException(409, "This report has not been generated yet.")
    rules = RulesResult.model_validate(report.rules_snapshot)
    cons = active_consultation(db, report.id)
    out = ConsultationOutput.model_validate(cons.output) if cons else None
    rx = current_prescription(db, report.id)
    by = {r.code: r for r in rules.results}
    return templates.TemplateResponse(
        request,
        "doctor/review.html",
        {
            "report": report,
            "patient": report.patient,
            "rules": rules,
            "oor": [by[c] for c in rules.out_of_range],
            "considerations": out.doctorOnlyConsiderations if out else [],
            "cons": cons,
            "advice": _advice_form(out) if out else None,
            "rx_items": (rx.items if rx else []) or [{}],
            "rx": rx,
            "frequencies": FREQUENCIES,
            "timings": TIMINGS,
            "meal_slots": MEAL_SLOTS,
            "lifestyle_order": LIFESTYLE_ORDER,
            "profile_ok": bool(user.registration_no and user.signature_path),
            "msg": request.query_params.get("msg"),
            "warn": request.query_params.getlist("warn"),
        },
    )


def _rx_items_from_form(form: Any) -> list[dict[str, str]]:
    cols = {f: form.getlist(f) for f in RX_FIELDS}
    n = max((len(v) for v in cols.values()), default=0)
    items = []
    for i in range(n):
        item = {f: (str(cols[f][i]).strip()[:200] if i < len(cols[f]) else "") for f in RX_FIELDS}
        if item["medicine"]:
            items.append(item)
    return items


@router.post("/reports/{report_id}/prescription", dependencies=[CSRF])
async def save_prescription(request: Request, report_id: str, user: Doctor, db: DB) -> Response:
    report = _report(db, report_id)
    form = await request.form()
    items = _rx_items_from_form(form)
    caution = str(form.get("drug_food_caution") or "").strip()[:1000] or None
    rx = current_prescription(db, report.id)
    before = {"items": rx.items, "caution": rx.drug_food_caution} if rx else None
    if rx is None:
        rx = Prescription(report_id=report.id, doctor_id=user.id, items=items, drug_food_caution=caution)
        db.add(rx)
        audit(
            db,
            user,
            "prescription.create",
            "prescription",
            report.id,
            {"after": {"items": items, "caution": caution}},
        )
    else:
        changed = rx.items != items or rx.drug_food_caution != caution
        if changed:
            audit(
                db,
                user,
                "prescription.update",
                "prescription",
                rx.id,
                {"before": before, "after": {"items": items, "caution": caution}},
            )
            rx.items, rx.drug_food_caution, rx.doctor_id = items, caution, user.id
            if report.status == ReportStatus.DOCTOR_APPROVED:
                rx.signed_at = None
                report.status = ReportStatus.AWAITING_DOCTOR_REVIEW
                report.approved_at = None
                audit(
                    db,
                    user,
                    "report.reopen",
                    "report",
                    report.id,
                    {"reason": "prescription changed"},
                )
    db.commit()
    return RedirectResponse(f"/doctor/reports/{report.id}?msg=Prescription+saved#rx", status_code=303)


def _pairs(text: str) -> list[tuple[str, str]]:
    out = []
    for line in text.splitlines():
        if not line.strip():
            continue
        a, _, b = line.partition("::")
        out.append((a.strip()[:120], b.strip()[:300]))
    return out


@router.post("/reports/{report_id}/advice", dependencies=[CSRF])
async def save_advice(request: Request, report_id: str, user: Doctor, db: DB) -> Response:
    report = _report(db, report_id)
    cons = active_consultation(db, report.id)
    if cons is None:
        raise HTTPException(409, "No advice to edit yet.")
    old = ConsultationOutput.model_validate(cons.output)
    form = await request.form()
    links_p = {p.title.lower(): p.linkedTo for p in old.diet.principles}
    old_cards = {c.title.lower(): c for c in old.dietCards}
    old_dishes = {d.name.lower(): d for m in old.diet.sampleDayPlan for d in m.dishes}
    links_e = {e.item.lower(): e.linkedTo for e in old.eat}
    links_a = {e.item.lower(): e.linkedTo for e in old.avoid}

    def lines(key: str) -> list[str]:
        return [x.strip() for x in str(form.get(key) or "").splitlines() if x.strip()]

    data = old.model_dump()
    data["weightManagement"] = {
        "summary": str(form.get("weight_summary") or "").strip()[:400],
        "tips": lines("weight_tips"),
    }
    meals = []
    for n, slot in enumerate(MEAL_SLOTS):
        dishes = []
        for part in str(form.get(f"meal_{n}") or "").split(";"):
            name, _, note = (x.strip() for x in part.partition("::"))
            if name:
                prev = old_dishes.get(name.lower())
                image = prev.image if prev else "plate"  # "plate" → picked from the dish name when shown
                dishes.append({"name": name[:80], "note": note[:120], "image": image})
        meals.append({"meal": slot, "items": [d["name"] for d in dishes], "dishes": dishes})
    data["diet"] = {"principles": [], "sampleDayPlan": meals}  # cards replace the old principles
    data["dietCards"] = _diet_cards_from_form(str(form.get("diet_cards") or ""), old_cards, links_p)
    data["eat"] = [
        {"item": a, "reason": b, "linkedTo": links_e.get(a.lower(), [])}
        for a, b in _pairs(str(form.get("eat") or ""))
    ]
    data["avoid"] = [
        {"item": a, "reason": b, "linkedTo": links_a.get(a.lower(), [])}
        for a, b in _pairs(str(form.get("avoid") or ""))
    ]
    data["lifestyle"] = [{"category": c, "tip": x} for c in LIFESTYLE_ORDER for x in lines(f"life_{c}")]
    validated = ConsultationOutput.model_validate(data)

    # Guard still runs on doctor text: warn, don't strip (doctor may override).
    warnings = []
    for text in _all_patient_strings(validated):
        if has_medicine(text):
            warnings.append(text[:80])

    changed = [
        k
        for k in ("weightManagement", "diet", "dietCards", "eat", "avoid", "lifestyle")
        if getattr(old, k) != getattr(validated, k)
    ]
    if changed:
        cons.is_active = False
        db.add(
            Consultation(
                report_id=report.id,
                output=validated.model_dump(mode="json"),
                input_hash=cons.input_hash,
                model=cons.model,
                prompt_version=cons.prompt_version,
                is_fallback=cons.is_fallback,
                guard_triggered=bool(warnings),
                doctor_edited=True,
                is_active=True,
            )
        )
        audit(db, user, "consultation.doctor_edit", "report", report.id, {"fields": changed})
    db.commit()
    q = urlencode([("msg", "Advice saved"), *(("warn", w) for w in warnings[:5])])
    return RedirectResponse(f"/doctor/reports/{report.id}?{q}#advice", status_code=303)


def _diet_cards_from_form(
    text: str, old_cards: dict[str, Any], links_p: dict[str, list[str]]
) -> list[dict[str, Any]]:
    """Doctor-edited cards: 'category :: title :: why :: food, food :: swap-from' per line.

    Unknown categories become "include". Image and linked results are kept from the AI card with the
    same title (doctor edits are not re-filtered: the doctor may override).
    """
    cards = []
    for line in text.splitlines():
        parts = [x.strip() for x in line.split("::")]
        if len(parts) < 3 or not parts[1]:
            continue
        cat = parts[0].lower() if parts[0].lower() in DIET_CARD_ORDER else "include"
        foods = [f.strip()[:60] for f in (parts[3] if len(parts) > 3 else "").split(",") if f.strip()][:6]
        prev = old_cards.get(parts[1].lower())
        cards.append(
            {
                "category": cat,
                "title": parts[1][:120],
                "why": parts[2][:300],
                "foods": foods,
                "swapFrom": (parts[4] if len(parts) > 4 else "")[:80] if cat == "swap" else "",
                "image": prev.image if prev else "plate",
                "linkedTo": prev.linkedTo if prev else links_p.get(parts[1].lower(), []),
            }
        )
    return cards


def _all_patient_strings(o: ConsultationOutput) -> list[str]:
    s = [o.weightManagement.summary, *o.weightManagement.tips]
    s += [p.title + " " + p.detail for p in o.diet.principles]
    s += [i for m in o.diet.sampleDayPlan for i in m.items]
    s += [d.name + " " + d.note for m in o.diet.sampleDayPlan for d in m.dishes]
    s += [" ".join([c.title, c.why, c.swapFrom, *c.foods]) for c in o.dietCards]
    s += [e.item + " " + e.reason for e in [*o.eat, *o.avoid]]
    s += [t.tip for t in o.lifestyle]
    return s


@router.post("/reports/{report_id}/approve", dependencies=[CSRF])
def approve(report_id: str, user: Doctor, db: DB) -> Response:
    report = _report(db, report_id)
    if not (user.registration_no and user.signature_path):
        return RedirectResponse(
            "/doctor/profile?msg=Add+your+registration+number+and+signature+first", status_code=303
        )
    if report.status != ReportStatus.AWAITING_DOCTOR_REVIEW:
        raise HTTPException(409, "This report is not awaiting review.")
    rx = current_prescription(db, report.id)
    if rx is None:
        rx = Prescription(report_id=report.id, doctor_id=user.id, items=[])
        db.add(rx)
    now = datetime.now(UTC)
    rx.doctor_id = user.id
    rx.doctor_name, rx.registration_no = user.name, user.registration_no
    rx.signature_path, rx.signed_at = user.signature_path, now
    report.status, report.approved_at = ReportStatus.DOCTOR_APPROVED, now
    audit(
        db,
        user,
        "report.approve",
        "report",
        report.id,
        {"from": "AWAITING_DOCTOR_REVIEW", "to": "DOCTOR_APPROVED", "items": len(rx.items or [])},
    )
    db.commit()
    return RedirectResponse("/doctor?msg=Report+approved+and+signed", status_code=303)


@router.post("/reports/{report_id}/reopen", dependencies=[CSRF])
def reopen(report_id: str, user: Doctor, db: DB) -> Response:
    report = _report(db, report_id)
    if report.status != ReportStatus.DOCTOR_APPROVED:
        raise HTTPException(409, "Only approved reports can be reopened.")
    rx = current_prescription(db, report.id)
    if rx is not None:
        rx.signed_at = None
    report.status, report.approved_at = ReportStatus.AWAITING_DOCTOR_REVIEW, None
    audit(
        db,
        user,
        "report.reopen",
        "report",
        report.id,
        {"from": "DOCTOR_APPROVED", "to": "AWAITING_DOCTOR_REVIEW"},
    )
    db.commit()
    return RedirectResponse(f"/doctor/reports/{report.id}?msg=Report+reopened", status_code=303)


@router.get("/profile", response_class=HTMLResponse)
def profile(request: Request, user: Doctor) -> Response:
    return templates.TemplateResponse(
        request,
        "doctor/profile.html",
        {"signature": _signature_uri(user), "msg": request.query_params.get("msg")},
    )


@router.post("/profile", dependencies=[CSRF])
async def save_profile(request: Request, user: Doctor, db: DB) -> Response:
    form = await request.form()
    name = str(form.get("name") or "").strip()[:120]
    reg = str(form.get("registration_no") or "").strip()[:64]
    if name:
        user.name = name
    user.registration_no = reg or None
    sig = form.get("signature")
    if isinstance(sig, UploadFile) and sig.filename:
        data = await sig.read(MAX_SIGNATURE_BYTES + 1)
        if len(data) > MAX_SIGNATURE_BYTES:
            return RedirectResponse("/doctor/profile?msg=Signature+must+be+under+500+KB", status_code=303)
        try:
            img = Image.open(io.BytesIO(data))
            img.load()
            img.thumbnail((600, 200))
            buf = io.BytesIO()
            img.convert("RGBA").save(buf, format="PNG")
        except Exception:
            return RedirectResponse("/doctor/profile?msg=Please+upload+a+PNG+or+JPG+image", status_code=303)
        # Old signature files stay: already-signed prescriptions still reference them.
        user.signature_path = get_storage().put(buf.getvalue())
        audit(db, user, "doctor.signature_update", "user", user.id, None)
    db.commit()
    return RedirectResponse("/doctor/profile?msg=Profile+saved", status_code=303)
