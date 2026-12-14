"""Browser end-to-end: upload → smart report → PDF, then doctor approval.  Run: make e2e

Starts a real uvicorn server on a free port with a throwaway database and seeded demo users.
Screenshots are written to test-results/ for visual review.
"""

import io
import os
import re
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import Page, expect, sync_playwright
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "tests" / "fixtures" / "reports"
OUT = ROOT / "test-results"
PW = "Augastam@123"

pytestmark = pytest.mark.e2e


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def server() -> Iterator[str]:
    port = _free_port()
    env = {
        **os.environ,
        "APP_ENV": "development",
        "MONGODB_DB": f"slr_e2e_{uuid.uuid4().hex[:10]}",  # throwaway database, dropped below
        "LATENCY_TRACE": "false",
        "ANTHROPIC_API_KEY": "",  # e2e never calls the real AI
        "APP_BASE_URL": f"http://127.0.0.1:{port}",
    }
    py = sys.executable
    subprocess.run([py, "-m", "app.cli.seed"], cwd=ROOT, env=env, check=True, capture_output=True)
    proc = subprocess.Popen(
        [py, "-m", "uvicorn", "app.main:app", "--port", str(port)],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(f"{base}/healthz").status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.2)
    else:
        proc.kill()
        pytest.fail("server did not start")
    yield base
    proc.terminate()
    proc.wait(10)
    from pymongo import MongoClient

    MongoClient(env.get("MONGODB_URL", "mongodb://localhost:27017/")).drop_database(env["MONGODB_DB"])


def _login(page: Page, base: str, email: str) -> None:
    page.goto(f"{base}/login")
    page.fill("#email", email)
    page.fill("#password", PW)
    page.click("button:has-text('Sign in')")
    page.wait_for_load_state("networkidle")


def _logout(page: Page) -> None:
    page.click("button:has-text('Sign out')")
    page.wait_for_url(re.compile(r".*/login"))


def test_upload_to_pdf_and_doctor_approval(server: str) -> None:
    OUT.mkdir(exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1280, "height": 900}, accept_downloads=True)
        page = ctx.new_page()
        page.on("dialog", lambda d: d.accept())
        errors: list[str] = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        # ── patient: wizard ──
        _login(page, server, "patient@augastam.local")
        page.fill("#name", "E2E Sample Patient")
        page.fill("#age", "70")
        page.select_option("#gender", "female")
        page.fill("#height_cm", "152")
        page.fill("#weight_kg", "62.6")
        page.fill("#waist_cm", "92")
        page.select_option("#diet_preference", "veg")
        page.fill("#region", "North Indian")
        page.check("#consent")
        page.screenshot(path=str(OUT / "01-wizard-step1.png"), full_page=True)
        page.click("#btn-next")
        page.click("[data-problem=thyroid]")
        page.click("[data-problem=high_cholesterol]")
        page.fill("#current_medicines", "E2E-MED thyroid tablet")
        page.check("input[name=activity][value=light]")
        page.click("#btn-next")

        page.set_input_files(
            "#file-input",
            [str(REPORTS / "sample-lab.pdf"), str(REPORTS / "sample-lab-previous.pdf")],
        )
        items = page.locator("#file-list li")
        expect(items).to_have_count(2)
        items.nth(1).locator("select").select_option("0")
        items.nth(1).locator("input[type=date]").fill("2026-05-18")
        page.screenshot(path=str(OUT / "02-wizard-upload.png"), full_page=True)
        page.click("#btn-next")

        expect(page.locator("#rows-body tr")).to_have_count(22, timeout=60000)
        page.screenshot(path=str(OUT / "03-wizard-review.png"), full_page=True)
        page.click("#btn-next")
        page.wait_for_url(re.compile(r".*/report/[0-9a-f]+$"), timeout=60000)
        report_url = page.url

        # ── patient: smart report ──
        keys = page.eval_on_selector_all("[data-section]", "els => els.map(e => e.dataset.section)")
        assert len(keys) == 17 and keys[0] == "cover" and keys[-1] == "back_cover"
        assert "prescription" not in keys  # removed from the report
        assert page.locator(".hb-cat[data-cat]").count() == 14  # every test category is clickable
        page.locator('.hb-cat[data-cat="thyroid"]').focus()  # keyboard access
        page.keyboard.press("Enter")
        expect(page.locator("#bm-panel-thyroid")).to_be_visible()
        expect(page.locator("#bm-panel-thyroid")).to_contain_text("TSH")
        assert page.locator(".hb-panel:not(.hidden)").count() == 1
        assert "is-active" in (page.locator('.hb-hl[data-hl="thyroid"]').get_attribute("class") or "")
        assert "E2E-MED" not in page.content()
        page.screenshot(path=str(OUT / "04-report-web.png"), full_page=True)

        # body view switch (web only): every style keeps the clickable categories; the PDF keeps the hologram
        bm = page.locator("#bodymap")
        for style in ("illustration", "linedrawing"):
            page.click(f'[data-bm-style="{style}"]')
            expect(page.locator(f'[data-bm-style="{style}"]')).to_have_attribute("aria-checked", "true")
            expect(bm).not_to_have_attribute("aria-busy", "true", timeout=60000)
            assert page.locator(".hb-cat[data-cat]").count() == 14
            bm.screenshot(path=str(OUT / f"04-bodymap-{style}.png"))
        page.locator('.hb-cat[data-cat="liver"]').click()  # delegated handlers work on the new figure
        expect(page.locator("#bm-panel-liver")).to_be_visible()
        assert "is-active" in (page.locator('.hb-hl[data-hl="liver"]').get_attribute("class") or "")
        page.reload()  # the choice is remembered
        expect(page.locator('[data-bm-style="linedrawing"]')).to_have_attribute("aria-checked", "true")
        page.click('[data-bm-style="hologram"]')
        expect(page.locator(".hb-figure, .hb-svg").first).to_be_visible()

        with page.expect_download(timeout=120000) as dl:
            page.click("text=Download PDF")
        pdf = Path(dl.value.path()).read_bytes()
        (OUT / "05-report.pdf").write_bytes(pdf)
        reader = PdfReader(io.BytesIO(pdf))
        n = len(reader.pages)
        assert pdf.startswith(b"%PDF") and n >= 15
        assert "Downloaded" in (reader.pages[0].extract_text() or "")  # the downloaded file says so
        assert f"Page 2 of {n}" in (reader.pages[1].extract_text() or "")
        assert f"Page {n - 1} of {n}" in (reader.pages[n - 2].extract_text() or "")
        _logout(page)

        # ── doctor: review and approve ──
        _login(page, server, "doctor@augastam.local")
        page.click("main table a:has-text('Review')")
        expect(page.locator("text=AI-generated, for clinician review only")).to_be_visible()
        expect(page.locator("text=E2E-MED thyroid tablet")).to_be_visible()
        page.screenshot(path=str(OUT / "06-doctor-review.png"), full_page=True)
        page.click("button:has-text('Approve')")
        expect(page.locator("text=Report approved")).to_be_visible()
        _logout(page)

        # ── patient report: "Consultation: yes" after approval, and no medicine list ──
        _login(page, server, "patient@augastam.local")
        page.goto(report_url)
        expect(page.locator("body")).to_contain_text("Consultation")
        expect(page.locator("body")).not_to_contain_text("E2E-MED")

        # mobile layout: no horizontal scroll
        page.set_viewport_size({"width": 390, "height": 844})
        page.reload()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        page.screenshot(path=str(OUT / "08-report-mobile.png"))
        assert not [e for e in errors if "Content Security Policy" in e], errors
        browser.close()
