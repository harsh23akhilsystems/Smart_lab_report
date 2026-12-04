"""Generate an anonymised, synthetic lab report (PDF + PNG) for extraction tests.

  uv run python scripts/make_sample_lab_report.py
Output: tests/fixtures/reports/sample-lab.pdf, sample-lab.png, sample-lab-previous.pdf
No real patient data — all values are from tests/fixtures/sample-report.json.
"""

import asyncio
from pathlib import Path

from playwright.async_api import async_playwright

OUT = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "reports"

ROWS_CURRENT = [
    ("HAEMATOLOGY", None),
    ("Haemoglobin (Hb)", ("12.6", "g/dL", "12.0 - 15.0")),
    ("MCHC", ("29.9", "g/dL", "31.5 - 34.5")),
    ("Platelet Count", ("2,45,000", "/cumm", "150000 - 410000")),
    ("BIOCHEMISTRY", None),
    ("HbA1c", ("5.5", "%", "4.0 - 5.6")),
    ("Creatinine, Serum", ("0.70", "mg/dL", "0.51 - 0.95")),
    ("Cholesterol Total", ("302", "mg/dL", "< 200")),
    ("Triglycerides", ("531", "mg/dL", "< 150")),
    ("HDL Cholesterol Direct", ("67", "mg/dL", "> 50")),
    ("LDL Cholesterol", ("184", "mg/dL", "< 100")),
    ("VLDL Cholesterol", ("106", "mg/dL", "< 30")),
    ("Non-HDL Cholesterol", ("235", "mg/dL", "< 130")),
    ("SGOT/SGPT Ratio", ("1.54", "", "< 1.0")),
    ("THYROID PROFILE", None),
    ("TSH Ultrasensitive", ("13.4", "µIU/mL", "0.27 - 4.20")),
    ("Free T4", ("0.90", "ng/dL", "0.93 - 1.70")),
    ("VITAMINS", None),
    ("Vitamin D Total (25-OH)", ("50.7", "nmol/L", "75 - 250")),
    ("Vitamin B12", ("408", "pg/mL", "197 - 771")),
    ("URINE ROUTINE", None),
    ("Urine Protein", ("Nil", "", "Nil")),
]
ROWS_PREVIOUS = [
    ("Cholesterol Total", ("292", "mg/dL", "< 200")),
    ("Triglycerides", ("323", "mg/dL", "< 150")),
    ("LDL Cholesterol", ("169", "mg/dL", "< 100")),
    ("TSH Ultrasensitive", ("10.8", "µIU/mL", "0.27 - 4.20")),
    ("Free T4", ("1.01", "ng/dL", "0.93 - 1.70")),
]


def html(rows: list, collected: str) -> str:
    body = []
    for name, v in rows:
        if v is None:
            body.append(f'<tr><td colspan="4" style="padding-top:10px;font-weight:bold">{name}</td></tr>')
        else:
            body.append(f"<tr><td>{name}</td><td>{v[0]}</td><td>{v[1]}</td><td>{v[2]}</td></tr>")
    return f"""<!doctype html><html><body style="font-family:Arial,sans-serif;font-size:13px;margin:32px">
<h2 style="margin:0">SAMPLE DIAGNOSTICS LAB (synthetic)</h2>
<p>Patient Name: Sample Patient A &nbsp; Age/Sex: 70 Y / F &nbsp; Mobile: 9000000000</p>
<p>Lab ID: LAB1234567 &nbsp; Ref. By: Dr. Example</p>
<p>Sample Collected On: {collected} 09:15</p>
<table style="width:100%;border-collapse:collapse" cellpadding="3">
<tr style="border-bottom:1px solid #000"><th align=left>Test Name</th><th align=left>Result</th><th align=left>Unit</th><th align=left>Bio. Ref. Interval</th></tr>
{"".join(body)}</table><p>*** End of Report ***</p></body></html>"""


async def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        b = await pw.chromium.launch()
        p = await b.new_page(viewport={"width": 900, "height": 1200})
        await p.set_content(html(ROWS_CURRENT, "20/11/2026"))
        await p.pdf(path=str(OUT / "sample-lab.pdf"), format="A4")
        await p.screenshot(path=str(OUT / "sample-lab.png"), full_page=True)
        await p.set_content(html(ROWS_PREVIOUS, "18/05/2026"))
        await p.pdf(path=str(OUT / "sample-lab-previous.pdf"), format="A4")
        await b.close()
    print("written to", OUT)


if __name__ == "__main__":
    asyncio.run(main())
