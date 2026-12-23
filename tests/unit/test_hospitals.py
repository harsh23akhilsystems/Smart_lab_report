"""Multi-hospital branding: selection, custom hospitals, logos, accreditation, isolation, printing formats.

Synthetic data only; every hospital here is fictional. The AI is never called (no key in tests).
"""

import asyncio
import io
import json
import re
from datetime import date, timedelta
from html import escape
from typing import Any

import pdfplumber
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader

from app.core.db import SessionLocal
from app.core.security import hash_password
from app.models import (
    AccreditationKind,
    AccreditationStatus,
    Hospital,
    HospitalAccreditation,
    HospitalAsset,
    Report,
    Role,
    User,
)
from app.routers.api.envelope import ErrorCode
from app.services.hospitals import printing
from app.services.hospitals import service as hs
from app.services.hospitals.assets import AssetError, make_logo
from app.services.hospitals.demo import DEMO_HOSPITALS, logo_png, seed_demo_hospitals
from app.services.hospitals.print_template import LETTERHEAD, PLAIN, layout, resolve
from app.services.quick import build_quick_report
from app.services.report.generate import render_context
from tests.unit.test_api_contract import assert_no_leak, failure, success
from tests.unit.test_api_flow import DETAILS

PW = "test-password-123"
V1 = "/api/v1"
TYPED = "TSH 13.4\nTotal cholesterol 302\nLDL 184 mg/dL\nVitamin D 18 ng/mL\nHbA1c 5.5"


def _png(w: int = 120, h: int = 60, color: str = "#1456A8") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def _user(email: str, role: Role, hospital_ids: list[str] | None = None) -> User:
    with SessionLocal() as db:
        u = db.first(User, email=email)
        if u is None:
            u = User(email=email, name=email.split("@")[0], role=role, password_hash=hash_password(PW))
            db.add(u)
        if hospital_ids is not None:
            u.hospital_ids = hospital_ids
        db.commit()
        return u


def _client(email: str) -> tuple[TestClient, dict[str, str]]:
    c = TestClient(app_())
    page = c.get("/login").text
    tok = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)  # type: ignore[union-attr]
    r = c.post("/login", data={"email": email, "password": PW, "csrf_token": tok}, follow_redirects=False)
    assert r.status_code == 303, r.text
    page = c.get("/reports").text
    tok = re.search(r'name="csrf-token" content="([^"]+)"', page).group(1)  # type: ignore[union-attr]
    return c, {"X-CSRF-Token": tok}


def app_() -> Any:
    from app.main import app

    return app


@pytest.fixture(scope="module")
def demo() -> list[str]:
    """The ten demo hospitals; staff A and doctor A are members of the first two only."""
    with SessionLocal() as db:
        hospitals = seed_demo_hospitals(db)
        ids = [h.id for h in hospitals]
    _user("h-staff-a@test.local", Role.STAFF, ids[:2])
    _user("h-staff-b@test.local", Role.STAFF, ids[2:3])
    _user("h-doc-a@test.local", Role.DOCTOR, ids[:2])
    _user("h-admin@test.local", Role.ADMIN)
    _user("h-patient@test.local", Role.PATIENT)
    return ids


def _quick(c: TestClient, h: dict[str, str], hospital_id: str = "") -> Any:
    return c.post(
        f"{V1}/quick-report",
        data={
            "text": TYPED,
            "name": "Test Patient",
            "age": "40",
            "gender": "female",
            "hospitalId": hospital_id,
        },
        headers=h,
    )


def _report_id(body: dict[str, Any]) -> str:
    return str(body["url"]).rsplit("/", 1)[1]


# ───────────── demo data ─────────────


def test_demo_hospitals_are_fictional_and_unverified(demo: list[str]) -> None:
    assert len(demo) == 10 == len(DEMO_HOSPITALS)
    with SessionLocal() as db:
        again = seed_demo_hospitals(db)  # idempotent
        assert [h.id for h in again] == demo
        for hid in demo:
            h = db.get(Hospital, hid)
            assert h is not None and h.is_demo
            assert h.email.endswith(".example") and (h.website or "").endswith(".example")
            assert " 0000 " in h.phone
            lab = hs.primary_lab(db, hid)
            assert lab is not None and lab.name
            assert hs.branding(db, hid).logo_asset_id is not None
            for a in hs.accreditations(db, hid):
                assert a.status == AccreditationStatus.SELF_DECLARED and a.certificate_no.startswith("DEMO-")
            assert hs.printable_accreditations(db, hid) == []  # nothing is printed until an admin verifies
    assert len({h.name for h in DEMO_HOSPITALS}) == 10
    assert logo_png("Aranya Heights Hospital", "#0B5D4B") == logo_png("Aranya Heights Hospital", "#0B5D4B")


# ───────────── selection and isolation ─────────────


def test_each_demo_hospital_brands_its_own_report(demo: list[str]) -> None:
    """Admin may use all ten; every report carries only its own hospital's details."""
    c, h = _client("h-admin@test.local")
    with SessionLocal() as db:
        names = {hid: db.get(Hospital, hid).name for hid in demo}  # type: ignore[union-attr]
    for hid in demo:
        body = success(_quick(c, h, hid))
        rid = _report_id(body)
        with SessionLocal() as db:
            rep = db.get(Report, rid)
            assert rep is not None and rep.hospital_id == hid
            assert rep.branding_snapshot and rep.branding_snapshot["name"] == names[hid]
        page = c.get(f"/report/{rid}").text
        assert escape(names[hid]) in page
        others = [escape(n) for k, n in names.items() if k != hid]
        assert not any(n in page for n in others)  # no other hospital's name leaks in


def test_staff_can_only_use_their_own_hospitals(demo: list[str]) -> None:
    c, h = _client("h-staff-a@test.local")
    listed = success(c.get(f"{V1}/hospitals"))
    assert {x["id"] for x in listed["hospitals"]} == set(demo[:2]) and listed["canAdd"] is True
    failure(_quick(c, h, demo[5]), ErrorCode.NOT_FOUND)  # someone else's hospital
    failure(_quick(c, h, "0" * 32), ErrorCode.NOT_FOUND)  # unknown
    failure(_quick(c, h, "../../etc"), ErrorCode.NOT_FOUND)  # malformed
    failure(c.get(f"{V1}/hospitals/{demo[5]}"), ErrorCode.NOT_FOUND)
    body = success(_quick(c, h))  # no choice and two hospitals → no hospital, standard branding
    with SessionLocal() as db:
        assert db.get(Report, _report_id(body)).hospital_id is None  # type: ignore[union-attr]


def test_single_hospital_staff_get_it_by_default(demo: list[str]) -> None:
    c, h = _client("h-staff-b@test.local")
    body = success(_quick(c, h))
    with SessionLocal() as db:
        assert db.get(Report, _report_id(body)).hospital_id == demo[2]  # type: ignore[union-attr]


def test_reports_are_isolated_between_hospitals(demo: list[str]) -> None:
    ca, ha = _client("h-staff-a@test.local")
    cb, hb = _client("h-staff-b@test.local")
    rid_a = _report_id(success(_quick(ca, ha, demo[0])))
    rid_b = _report_id(success(_quick(cb, hb, demo[2])))
    assert cb.get(f"/report/{rid_a}").status_code == 404
    assert ca.get(f"/report/{rid_b}").status_code == 404
    failure(cb.get(f"{V1}/reports/{rid_a}"), ErrorCode.NOT_FOUND)
    failure(
        cb.post(f"{V1}/reports/{rid_a}/print-link", json={"kind": "plain"}, headers=hb), ErrorCode.NOT_FOUND
    )
    assert cb.get(f"/report/{rid_a}/download", follow_redirects=False).status_code == 404
    listing = cb.get("/reports").text
    assert rid_b in listing and rid_a not in listing
    # Doctor of hospitals A sees A's report in the queue and can open it, not B's.
    cd, _ = _client("h-doc-a@test.local")
    assert cd.get(f"/doctor/reports/{rid_b}").status_code == 404
    # Admin sees both.
    cadm, _ = _client("h-admin@test.local")
    assert cadm.get(f"/report/{rid_a}").status_code == 200 and cadm.get(f"/report/{rid_b}").status_code == 200


def test_patients_never_choose_a_hospital(demo: list[str]) -> None:
    _user("h-patient@test.local", Role.PATIENT)
    c, h = _client("h-patient@test.local")
    assert success(c.get(f"{V1}/hospitals")) == {"hospitals": [], "canAdd": False}
    failure(_quick(c, h, demo[0]), ErrorCode.NOT_FOUND)
    failure(c.post(f"{V1}/hospitals", data={"name": "X"}, headers=h), ErrorCode.FORBIDDEN)


def test_legacy_reports_keep_the_standard_branding(demo: list[str]) -> None:
    with SessionLocal() as db:
        u = db.first(User, email="h-patient@test.local")
        res = build_quick_report(db, u, details={}, file=None, text=TYPED, client=None)  # type: ignore[arg-type]
        db.commit()
        rep = res.report
        assert rep.hospital_id is None and rep.branding_snapshot is None
        ctx = render_context(db, rep, lang="en", mode="print")
        v = ctx["v"]
        assert v.brand is None and v.tpl == PLAIN
        assert (v.layout.margin_top, v.layout.margin_bottom) == (22, 18)  # unchanged standard margins


def test_wizard_hospital_cannot_change_after_generation(demo: list[str]) -> None:
    c, h = _client("h-staff-a@test.local")
    details = {**DETAILS, "hospitalId": demo[1]}
    rid = success(c.post(f"{V1}/reports", json=details, headers=h))["id"]
    with SessionLocal() as db:
        assert db.get(Report, rid).hospital_id == demo[1]  # type: ignore[union-attr]
    success(c.put(f"{V1}/reports/{rid}", json={**details, "hospitalId": demo[0]}, headers=h))
    with SessionLocal() as db:
        assert db.get(Report, rid).hospital_id == demo[0]  # type: ignore[union-attr]
    failure(
        c.put(f"{V1}/reports/{rid}", json={**details, "hospitalId": demo[7]}, headers=h), ErrorCode.NOT_FOUND
    )
    generated = _report_id(success(_quick(c, h, demo[0])))
    with SessionLocal() as db:
        rep = db.get(Report, generated)
        staff = db.first(User, email="h-staff-a@test.local")
        assert rep is not None and staff is not None and rep.rules_snapshot is not None
        with pytest.raises(hs.HospitalError, match="after the report is generated"):
            hs.change_report_hospital(db, staff, rep, demo[1])


# ───────────── adding a hospital ─────────────


def _form(**kw: Any) -> dict[str, str]:
    base = {
        "name": "Test Riverside Hospital",
        "address": "1 Test Road, Pune 411001",
        "phone": "+91 20 0000 9999",
        "email": "care@riverside.example",
        "website": "www.riverside.example",
        "labName": "Riverside Test Lab",
        "labPhone": "+91 20 0000 9998",
    }
    return {**base, **{k: str(v) for k, v in kw.items()}}


def test_add_hospital_with_logos_and_self_declared_accreditation(demo: list[str]) -> None:
    c, h = _client("h-staff-b@test.local")
    acc = [
        {
            "kind": "NABL",
            "certificateNo": "TC-1234",
            "validUntil": "2030-01-01",
            "certificateFile": "certificate0",
        },
        {"kind": "OTHER", "name": "State lab licence", "certificateNo": "LIC/55"},
    ]
    r = c.post(
        f"{V1}/hospitals",
        data=_form(accreditations=json.dumps(acc)),
        files={
            "hospitalLogo": ("logo.png", _png(), "image/png"),
            "labLogo": ("lab.png", _png(color="#16A34A"), "image/png"),
            "certificate0": ("cert.pdf", b"%PDF-1.4\n%test\n", "application/pdf"),
        },
        headers=h,
    )
    data = success(r, 201)
    assert_no_leak(r)
    assert data["logoUrl"] and data["lab"]["logoUrl"] and data["canEdit"]
    assert [a["status"] for a in data["accreditations"]] == ["SELF_DECLARED", "SELF_DECLARED"]
    assert not any(a["printed"] for a in data["accreditations"])
    assert (
        data["accreditations"][0]["name"] == "NABL Accredited" and data["accreditations"][0]["hasCertificate"]
    )
    hid = data["id"]
    # The creator now works for it; nobody else does.
    listed = success(c.get(f"{V1}/hospitals"))
    assert hid in {x["id"] for x in listed["hospitals"]}
    other, _ = _client("h-staff-a@test.local")
    failure(other.get(f"{V1}/hospitals/{hid}"), ErrorCode.NOT_FOUND)
    assert other.get(data["logoUrl"]).status_code == 404  # another hospital's logo
    logo = c.get(data["logoUrl"])
    assert logo.status_code == 200 and logo.headers["content-type"] == "image/png"
    assert logo.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    ("form", "field"),
    [
        ({"name": ""}, "name"),
        ({"phone": "call me"}, "phone"),
        ({"email": "not-an-email"}, "email"),
        ({"website": "javascript:alert(1)"}, "website"),
        ({"brandColor": "red"}, "brandColor"),
        (
            {"accreditations": json.dumps([{"kind": "NABL", "certificateNo": ""}])},
            "accreditations[0].certificateNo",
        ),
        ({"accreditations": json.dumps([{"kind": "OTHER", "certificateNo": "X1"}])}, "accreditations[0]"),
        ({"accreditations": json.dumps([{"kind": "FAKE", "certificateNo": "X1"}])}, "accreditations[0].kind"),
        (
            {
                "noAccreditation": "true",
                "accreditations": json.dumps([{"kind": "ISO", "certificateNo": "X1"}]),
            },
            "",
        ),
    ],
)
def test_add_hospital_validation(demo: list[str], form: dict[str, str], field: str) -> None:
    c, h = _client("h-staff-b@test.local")
    err = failure(c.post(f"{V1}/hospitals", data=_form(**form), headers=h), ErrorCode.VALIDATION_ERROR)
    if field:
        assert any(d["field"] == field for d in err["details"]), err


def test_bad_logo_files_are_refused(demo: list[str]) -> None:
    c, h = _client("h-staff-b@test.local")
    for name, raw, field in (
        ("x.svg", b"<svg xmlns='http://www.w3.org/2000/svg'><script>1</script></svg>", "hospitalLogo"),
        ("x.png", b"\x89PNG\r\n\x1a\nnot really", "hospitalLogo"),
        ("x.pdf", b"%PDF-1.4", "hospitalLogo"),
    ):
        err = failure(
            c.post(f"{V1}/hospitals", data=_form(), files={field: (name, raw, "image/png")}, headers=h),
            ErrorCode.VALIDATION_ERROR,
        )
        assert err["details"][0]["field"] == field
    big = b"\x89PNG" + b"0" * (2 * 1024 * 1024 + 10)
    failure(
        c.post(
            f"{V1}/hospitals", data=_form(), files={"hospitalLogo": ("b.png", big, "image/png")}, headers=h
        ),
        ErrorCode.VALIDATION_ERROR,
    )
    with pytest.raises(AssetError):
        make_logo("x" * 32, hs.AssetKind.HOSPITAL_LOGO, b"GIF89a....")
    # Logos are re-encoded: metadata and trailing data are dropped.
    a = make_logo("x" * 32, hs.AssetKind.HOSPITAL_LOGO, _png() + b"TRAILING-SECRET")
    assert b"TRAILING-SECRET" not in a.data and a.content_type == "image/png"


def test_unknown_form_fields_are_refused(demo: list[str]) -> None:
    c, h = _client("h-staff-b@test.local")
    err = failure(
        c.post(f"{V1}/hospitals", data=_form(isVerified="true"), headers=h), ErrorCode.VALIDATION_ERROR
    )
    assert err["details"][0]["field"] == "isVerified"


# ───────────── accreditation ─────────────


def test_only_admin_verifies_and_only_verified_unexpired_prints(demo: list[str]) -> None:
    hid = demo[0]
    with SessionLocal() as db:
        acc = hs.accreditations(db, hid)[0]
        acc_id, acc_name, acc_no = acc.id, acc.name, acc.certificate_no
    staff, sh = _client("h-staff-a@test.local")
    url = f"{V1}/hospitals/{hid}/accreditations/{acc_id}/status"
    failure(staff.post(url, json={"status": "VERIFIED"}, headers=sh), ErrorCode.FORBIDDEN)
    adm, ah = _client("h-admin@test.local")
    data = success(adm.post(url, json={"status": "VERIFIED"}, headers=ah))
    got = next(a for a in data["accreditations"] if a["id"] == acc_id)
    assert got["status"] == "VERIFIED" and got["printed"]
    with SessionLocal() as db:
        row = db.get(HospitalAccreditation, acc_id)
        assert row is not None and row.verified_by and row.verified_at
    # A report made now shows it under the hospital name.
    rid = _report_id(success(_quick(staff, sh, hid)))
    page = staff.get(f"/report/{rid}").text
    assert f"{acc_name} | Certificate No: {acc_no}" in page
    # Expired: no longer printed, even on reports made before.
    with SessionLocal() as db:
        db.get(HospitalAccreditation, acc_id).valid_until = date.today() - timedelta(days=1)  # type: ignore[union-attr]
        db.commit()
    assert acc_no not in staff.get(f"/report/{rid}").text
    # Rejected: never printed, verification cleared.
    with SessionLocal() as db:
        db.get(HospitalAccreditation, acc_id).valid_until = None  # type: ignore[union-attr]
        db.commit()
    success(adm.post(url, json={"status": "REJECTED"}, headers=ah))
    assert acc_no not in staff.get(f"/report/{rid}").text
    with SessionLocal() as db:
        assert db.get(HospitalAccreditation, acc_id).verified_by is None  # type: ignore[union-attr]
    # Staff adding a certification can never mark it verified.
    data = success(
        staff.post(
            f"{V1}/hospitals/{hid}/accreditations",
            data={"kind": "ISO", "certificateNo": "ISO-9"},
            headers=sh,
        ),
        201,
    )
    assert (
        next(a for a in data["accreditations"] if a["certificateNo"] == "ISO-9")["status"] == "SELF_DECLARED"
    )


def test_a_report_cannot_borrow_another_hospitals_assets(demo: list[str]) -> None:
    with SessionLocal() as db:
        u = db.first(User, email="h-admin@test.local")
        res = build_quick_report(
            db,
            u,
            details={"hospital_id": demo[3]},
            file=None,
            text=TYPED,
            client=None,  # type: ignore[arg-type]
        )
        db.commit()
        rep = res.report
        foreign_logo = hs.branding(db, demo[4]).logo_asset_id
        assert rep.branding_snapshot is not None
        rep.branding_snapshot = {**rep.branding_snapshot, "logoAssetId": foreign_logo}
        brand = hs.brand_for(db, rep)
        assert brand is not None and brand.logo is None  # another hospital's asset ID gives nothing
        rep.branding_snapshot = {**rep.branding_snapshot, "hospitalId": demo[4]}
        assert hs.brand_for(db, rep) is None  # a snapshot of another hospital is ignored


def test_missing_logo_and_deleted_hospital_are_safe(demo: list[str]) -> None:
    c, h = _client("h-staff-b@test.local")
    data = success(c.post(f"{V1}/hospitals", data=_form(name="No Logo Test Hospital"), headers=h), 201)
    rid = _report_id(success(_quick(c, h, data["id"])))
    page = c.get(f"/report/{rid}")
    assert page.status_code == 200 and "No Logo Test Hospital" in page.text
    with SessionLocal() as db:
        rep = db.get(Report, rid)
        assert rep is not None
        rep.branding_snapshot = {"hospitalId": rep.hospital_id}  # damaged snapshot
        ctx = render_context(
            db, rep, lang="en", mode="print", template=resolve("custom", {"logoAlign": "right"})
        )
        assert ctx["v"].brand is not None and ctx["v"].brand.logo is None


# ───────────── printing formats ─────────────


def test_template_rules() -> None:
    lh = resolve("letterhead", {"showHospitalName": True, "topMm": 50, "coverStyle": "brand"})
    assert (
        not lh.show_hospital_name and lh.top_mm == 50 and lh.cover_style == "white"
    )  # branding never prints
    pl = resolve("plain", {"showHospitalLogo": False, "sideMm": 20})
    assert pl.show_hospital_logo and pl.side_mm == 20  # plain paper always carries the branding
    cu = resolve("custom", {"show_hospital_logo": False, "logoAlign": "center"})
    assert not cu.show_hospital_logo and cu.logo_align == "center"
    with pytest.raises(ValueError, match="less than or equal"):
        resolve("custom", {"topMm": 500})
    with pytest.raises(ValueError, match="most"):
        resolve("letterhead", {"headerNote": "x" * 500})
    lay = layout(LETTERHEAD, has_brand=True)
    assert lay.margin_top >= LETTERHEAD.top_mm + lay.header_h and not lay.branded_header
    assert lay.margin_bottom >= LETTERHEAD.bottom_mm + lay.footer_h


def test_preferred_format_is_saved_per_hospital(demo: list[str]) -> None:
    c, h = _client("h-staff-a@test.local")
    body = {"kind": "letterhead", "settings": {"topMm": 52, "bottomMm": 30}}
    t = success(c.put(f"{V1}/hospitals/{demo[1]}/print-template", json=body, headers=h))
    assert t["kind"] == "letterhead" and t["topMm"] == 52
    assert success(c.get(f"{V1}/hospitals/{demo[1]}/print-template"))["topMm"] == 52
    assert success(c.get(f"{V1}/hospitals/{demo[0]}/print-template"))["kind"] == "plain"  # not shared
    failure(c.put(f"{V1}/hospitals/{demo[6]}/print-template", json=body, headers=h), ErrorCode.NOT_FOUND)
    doc, dh = _client("h-doc-a@test.local")
    failure(doc.put(f"{V1}/hospitals/{demo[1]}/print-template", json=body, headers=dh), ErrorCode.FORBIDDEN)
    bad = {"kind": "custom", "settings": {"topMm": 999}}
    err = failure(
        c.put(f"{V1}/hospitals/{demo[1]}/print-template", json=bad, headers=h), ErrorCode.VALIDATION_ERROR
    )
    assert err["details"][0]["field"].startswith("settings")


def _pdf(rep_id: str, kind: str, settings: dict[str, Any] | None = None) -> bytes:
    with SessionLocal() as db:
        rep = db.get(Report, rep_id)
        assert rep is not None
        t = resolve(kind, settings)
        return asyncio.run(printing.build_pdf(db, rep, "test-user", "en", t))


def _texts(pdf: bytes) -> list[str]:
    return [p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf)).pages]


@pytest.fixture(scope="module")
def branded(demo: list[str]) -> dict[str, str]:
    """A report for demo hospital 1 with one verified accreditation."""
    hid = demo[1]
    with SessionLocal() as db:
        acc = hs.accreditations(db, hid)[0]
        admin = db.first(User, email="h-admin@test.local")
        hs.set_accreditation_status(db, admin, acc, AccreditationStatus.VERIFIED)  # type: ignore[arg-type]
        db.commit()
        h = db.get(Hospital, hid)
        lab = hs.primary_lab(db, hid)
        info = {"hospital": h.name, "lab": lab.name, "cert": acc.certificate_no, "email": h.email}  # type: ignore[union-attr]
        u = db.first(User, email="h-admin@test.local")
        res = build_quick_report(
            db,
            u,
            details={"hospital_id": hid, "name": "Print Patient"},
            file=None,
            text=TYPED,
            client=None,  # type: ignore[arg-type]
        )
        db.commit()
        info["id"] = res.report.id
    return info


@pytest.mark.pdf
def test_plain_paper_prints_full_branding(branded: dict[str, str]) -> None:
    pdf = _pdf(branded["id"], "plain")
    texts = _texts(pdf)
    joined = " ".join(texts)
    assert branded["hospital"].upper() in joined.upper() and branded["lab"] in joined
    assert branded["cert"] in joined and branded["email"] in joined
    assert branded["hospital"] in texts[2]  # running header on body pages
    assert "Augastam Smart Lab" not in texts[2]  # the hospital's header replaces the standard one


@pytest.mark.pdf
def test_letterhead_prints_no_branding_and_keeps_the_margins_blank(branded: dict[str, str]) -> None:
    top, bottom = 50, 30
    pdf = _pdf(branded["id"], "letterhead", {"topMm": top, "bottomMm": bottom})
    joined = " ".join(_texts(pdf)).upper()
    for s in (
        branded["hospital"].upper(),
        branded["lab"].upper(),
        branded["cert"].upper(),
        branded["email"].upper(),
    ):
        assert s not in joined
    mm = 72 / 25.4
    with pdfplumber.open(io.BytesIO(pdf)) as doc:
        assert len(doc.pages) > 3
        for page in doc.pages:
            assert abs(page.width - 595.3) < 1 and abs(page.height - 841.9) < 1  # A4
            for ch in page.chars:
                assert ch["top"] >= top * mm - 1, ("text in the pre-printed header", page.page_number)
                assert ch["bottom"] <= page.height - bottom * mm + 1, ("text in the footer", page.page_number)
            for im in page.images:
                assert im["top"] >= top * mm - 1


@pytest.mark.pdf
def test_custom_format_follows_each_switch(branded: dict[str, str]) -> None:
    pdf = _pdf(
        branded["id"],
        "custom",
        {
            "showHospitalLogo": False,
            "showAccreditation": False,
            "showContact": False,
            "showLabName": False,
            "coverStyle": "none",
            "sideMm": 20,
            "footerNote": "Custom footer test line",
        },
    )
    texts = _texts(pdf)
    joined = " ".join(texts)
    assert branded["hospital"] in texts[0]  # no cover: page 1 is the contents with the running header
    assert branded["cert"] not in joined and branded["email"] not in joined and branded["lab"] not in joined
    assert "Custom footer test line" in texts[0]
    assert "Page 1 of" in texts[0]
    with pdfplumber.open(io.BytesIO(pdf)) as doc:
        assert not doc.pages[1].images or all(i["x0"] >= 20 * 72 / 25.4 - 2 for i in doc.pages[1].images)


@pytest.mark.pdf
def test_preview_and_download_use_the_same_pdf(branded: dict[str, str]) -> None:
    c, h = _client("h-admin@test.local")
    rid = branded["id"]
    body = {"kind": "custom", "settings": {"showLabName": False}}
    prev = success(c.post(f"{V1}/reports/{rid}/print-preview", json=body, headers=h))
    assert 1 <= len(prev["pages"]) <= 4 and prev["pageCount"] > 4
    img = c.get(prev["pages"][0])
    assert img.status_code == 200 and img.content.startswith(b"\x89PNG")
    link = success(c.post(f"{V1}/reports/{rid}/print-link", json=body, headers=h))["url"]
    r = c.get(link)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert len(PdfReader(io.BytesIO(r.content)).pages) == prev["pageCount"]
    with SessionLocal() as db:
        rep = db.get(Report, rid)
        assert rep is not None and rep.print_template and rep.print_template["kind"] == "custom"
        assert rep.print_template["show_lab_name"] is False
    other, _ = _client("h-staff-b@test.local")
    assert other.get(link).status_code == 404  # the link belongs to one user
    assert other.get(prev["pages"][0]).status_code == 404  # and so do the preview images


def test_assets_never_reach_other_hospitals_through_the_api(demo: list[str]) -> None:
    with SessionLocal() as db:
        asset = db.first(HospitalAsset, hospital_id=demo[5])
        assert asset is not None
        aid = asset.id
    c, _ = _client("h-staff-a@test.local")
    assert c.get(f"/hospital-assets/{aid}").status_code == 404
    assert c.get("/hospital-assets/../../etc/passwd").status_code == 404


def test_accreditation_kinds() -> None:
    assert {k.value for k in AccreditationKind} == {"NABL", "NABH", "ISO", "OTHER"}


# ───────────── pages ─────────────


def test_hospitals_page_and_admin_actions(demo: list[str]) -> None:
    staff, sh = _client("h-staff-a@test.local")
    page = staff.get("/hospitals")
    assert page.status_code == 200
    with SessionLocal() as db:
        names = [db.get(Hospital, i).name for i in demo]  # type: ignore[union-attr]
    assert escape(names[0]) in page.text and escape(names[5]) not in page.text  # only their hospitals
    assert "Mark verified" not in page.text  # staff never verify
    tok = sh["X-CSRF-Token"]
    with SessionLocal() as db:
        acc_id = hs.accreditations(db, demo[0])[0].id
    r = staff.post(
        f"/hospitals/{demo[0]}/accreditations/{acc_id}",
        data={"status": "VERIFIED", "csrf_token": tok},
        follow_redirects=False,
    )
    assert r.status_code in (403, 404)
    # Staff edit their own hospital, not another's.
    form = {
        "csrf_token": tok,
        "name": names[0],
        "address": "1 Changed Road, Pune 411001",
        "phone": "+91 20 0000 1111",
        "email": "care@changed.example",
        "labName": "Changed Lab",
    }
    assert staff.post(f"/hospitals/{demo[0]}/edit", data=form, follow_redirects=False).status_code == 303
    assert staff.post(f"/hospitals/{demo[5]}/edit", data=form, follow_redirects=False).status_code == 404
    with SessionLocal() as db:
        assert db.get(Hospital, demo[0]).address.startswith("1 Changed Road")  # type: ignore[union-attr]
    # Patients and doctors have no hospitals page.
    doc, _ = _client("h-doc-a@test.local")
    assert doc.get("/hospitals").status_code in (403, 404)
    # Admin adds a doctor to a hospital.
    adm, ah = _client("h-admin@test.local")
    assert "Mark verified" in adm.get("/hospitals").text or "Reject" in adm.get("/hospitals").text
    r = adm.post(
        f"/hospitals/{demo[4]}/members",
        data={"email": "h-doc-a@test.local", "csrf_token": ah["X-CSRF-Token"]},
        follow_redirects=False,
    )
    assert r.status_code == 303
    with SessionLocal() as db:
        assert demo[4] in db.first(User, email="h-doc-a@test.local").hospital_ids  # type: ignore[union-attr]


def test_report_page_offers_the_format_dialog(branded: dict[str, str]) -> None:
    c, _ = _client("h-admin@test.local")
    page = c.get(f"/report/{branded['id']}").text
    assert 'id="print-dialog"' in page and "Choose your report printing format" in page
    assert "Pre-printed letterhead" in page and "Plain white paper" in page and "Custom" in page
    assert "print_dialog.js" in page and "data-print-dialog" in page
