---
description: Generate a Smart Report from the test fixture, export the PDF and open it
argument-hint: [--ai] (default uses fallback text; --ai calls the configured AI provider (AI_PROVIDER in .env.local; costs money))
---

Generate a Smart Report from `tests/fixtures/sample-report.json` and produce its PDF.

1. Make sure MongoDB is running and CSS is built (`make css`).
2. Start the server in the background if it isn't running: `uv run uvicorn app.main:app --app-dir src --port 8000`, then wait for `GET /healthz`.
3. Run `PYTHONPATH=src uv run python -m app.cli.test_report --fixture tests/fixtures/sample-report.json $ARGUMENTS`.
   This seeds a test patient and report from the fixture, confirms the results, runs the rules engine and the
   consultation (fallback unless `--ai`), then exports `generated_pdfs/<public_ref>.pdf`.
4. Report back:
   - the out-of-range codes and the health score (check them against `docs/specs/rules-engine.md` §8 and `health-score.md`)
   - whether the fallback was used and whether the guard triggered
   - page count, and whether all 17 section markers were found in order
   - the PDF path
5. Open the PDF (`xdg-open <path>`) and show me a screenshot of pages 1, 4 and 5 (render with Playwright `page.screenshot` from the print route).
6. Leave the server running only if I ask. Otherwise stop it.
