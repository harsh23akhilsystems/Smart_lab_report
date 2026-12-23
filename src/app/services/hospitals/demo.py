"""Ten fictional demo hospitals for development and demos (`make seed`, or on start-up with DEMO_MODE).

Every name, address, phone number and certificate number here is invented: phone numbers use an unused
0000 exchange, web and email addresses use the reserved `.example` domain, and certificate numbers start
with DEMO-. Their accreditations are SELF_DECLARED, like anything a hospital types in: they print on a report
only after an admin verifies them on /admin/hospitals. Logos are simple monograms drawn here, not real marks.
"""

import io
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageFont

from app.core.db import Session
from app.models import AccreditationKind, Hospital, Role, User
from app.services.hospitals import service
from app.services.hospitals.service import AccreditationIn, HospitalIn


@dataclass(frozen=True)
class DemoHospital:
    name: str
    lab: str
    city: str
    street: str
    pin: str
    std: str
    color: str
    accreditation: tuple[AccreditationKind, ...]


DEMO_HOSPITALS: tuple[DemoHospital, ...] = (
    DemoHospital(
        "Aranya Heights Hospital",
        "Aranya Diagnostics Laboratory",
        "Pune",
        "Plot 14, Demo Lane, Sector 7",
        "411001",
        "20",
        "#0B5D4B",
        (AccreditationKind.NABL, AccreditationKind.NABH),
    ),
    DemoHospital(
        "Kesarvan Multispeciality Hospital",
        "Kesarvan Pathology Centre",
        "Jaipur",
        "22 Sample Marg, Block C",
        "302001",
        "141",
        "#9A3412",
        (AccreditationKind.NABL,),
    ),
    DemoHospital(
        "Tarangini City Hospital",
        "Tarangini Clinical Lab",
        "Kochi",
        "5 Example Road, Ward 3",
        "682001",
        "484",
        "#1D4ED8",
        (AccreditationKind.ISO,),
    ),
    DemoHospital(
        "Meghdoot Care Institute",
        "Meghdoot Lab Services",
        "Bhopal",
        "Unit 9, Test Avenue",
        "462001",
        "755",
        "#6D28D9",
        (),
    ),
    DemoHospital(
        "Saptavarna Health Centre",
        "Saptavarna Diagnostics",
        "Nagpur",
        "41 Placeholder Street",
        "440001",
        "712",
        "#B45309",
        (AccreditationKind.NABL, AccreditationKind.ISO),
    ),
    DemoHospital(
        "Indraneel Hospital & Research Centre",
        "Indraneel Reference Laboratory",
        "Lucknow",
        "3 Fictional Park Road",
        "226001",
        "522",
        "#0E7490",
        (AccreditationKind.NABH,),
    ),
    DemoHospital(
        "Chandrabhaga Valley Hospital",
        "Chandrabhaga Path Lab",
        "Nashik",
        "18 Mock Colony, Phase 2",
        "422001",
        "253",
        "#BE123C",
        (),
    ),
    DemoHospital(
        "Amaltas General Hospital",
        "Amaltas Laboratory Medicine",
        "Indore",
        "60 Sample Bazaar Road",
        "452001",
        "731",
        "#A16207",
        (AccreditationKind.NABL,),
    ),
    DemoHospital(
        "Shailashikhar Crest Hospital",
        "Shailashikhar Diagnostics",
        "Dehradun",
        "7 Demo Hill Road",
        "248001",
        "135",
        "#15803D",
        (AccreditationKind.ISO,),
    ),
    DemoHospital(
        "Nirmayam Lakeside Hospital",
        "Nirmayam Lab & Imaging",
        "Udaipur",
        "12 Example Lake Road",
        "313001",
        "294",
        "#334155",
        (AccreditationKind.NABL, AccreditationKind.NABH),
    ),
)


def _initials(name: str) -> str:
    words = [w for w in name.replace("&", " ").split() if w[:1].isalpha() and w.lower() not in ("and",)]
    return "".join(w[0] for w in words[:2]).upper()


def logo_png(name: str, color: str, size: int = 256) -> bytes:
    """A plain monogram: the initials in a rounded square with a small cross. Deterministic."""
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=size // 5, fill=color)
    c, arm, w = size * 0.80, size * 0.08, size * 0.035
    d.rectangle((c - w, c - arm, c + w, c + arm), fill="white")
    d.rectangle((c - arm, c - w, c + arm, c + w), fill="white")
    font = ImageFont.load_default(size=int(size * 0.42))
    text = _initials(name)
    box = d.textbbox((0, 0), text, font=font)
    x = (size - (box[2] - box[0])) / 2 - box[0]
    y = (size - (box[3] - box[1])) / 2 - box[1] - size * 0.04
    d.text((x, y), text, font=font, fill="white")
    out = io.BytesIO()
    im.save(out, format="PNG")
    return out.getvalue()


def demo_input(h: DemoHospital, n: int) -> HospitalIn:
    domain = h.name.split()[0].lower() + "-hospital.example"
    return HospitalIn(
        name=h.name,
        address=f"{h.street}, {h.city} {h.pin}, India",
        phone=f"+91 {h.std} 0000 {100 + n:04d}",
        email=f"care@{domain}",
        website=f"www.{domain}",
        lab_name=h.lab,
        lab_phone=f"+91 {h.std} 0000 {200 + n:04d}",
        lab_email=f"lab@{domain}",
        brand_color=h.color,
        no_accreditation=not h.accreditation,
        accreditations=[
            AccreditationIn(kind=k, certificate_no=f"DEMO-{k.value}-{1000 + n * 10 + i}")
            for i, k in enumerate(h.accreditation)
        ],
    )


def seed_demo_hospitals(db: Session, *, members: list[User] | None = None) -> list[Hospital]:
    """Create the demo hospitals that are missing (by name) and give `members` access to all of them."""
    owner = (
        members[0]
        if members
        else User(email="seed@demo.local", name="seed", password_hash="", role=Role.ADMIN)
    )
    out: list[Hospital] = []
    for n, h in enumerate(DEMO_HOSPITALS, start=1):
        existing = db.first(Hospital, name=h.name, is_demo=True)
        if existing is None:
            existing = service.create_hospital(
                db, owner, demo_input(h, n), logo=logo_png(h.name, h.color), is_demo=True
            )
        out.append(existing)
    for u in members or []:
        if u.role in (Role.STAFF, Role.DOCTOR):
            u.hospital_ids = list(dict.fromkeys([*(u.hospital_ids or []), *(x.id for x in out)]))
    db.commit()
    return out
