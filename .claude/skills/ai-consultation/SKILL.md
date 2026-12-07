---
name: ai-consultation
description: Use when changing the AI consultation (the advice the AI writes; works the same for Anthropic Claude - the current provider - OpenAI or Groq) - the system prompt, the ConsultationOutput schema or its parallel parts, the input builder, retries/fallbacks, caching or the medicine guard (app/services/ai/). Ensures PII rules, determinism, caching and re-validation stay correct.
---

# Change the AI consultation safely

The same rules apply to every provider (`AI_PROVIDER=anthropic | openai | groq`; this project uses Claude).
Spec: `docs/specs/ai-consultation.md`. Code: `app/services/ai/`. Switching or adding a provider → `ai-provider` skill.

## How it works now (read before changing)

- `service.py` writes the advice as **parallel parts** (`ADVICE_PARTS` in `schemas.py`): explanations (split in two
  by code when 4+ abnormal), weight + diet principles, day plan (`NESTED_PART_KEYS` merges it back under `diet`),
  diet cards, nutrients + doctor-only notes, lifestyle, eat/avoid. Wait ≈ the slowest part. Each part is
  validated with its own corrective retry; **any failed part → the whole consultation uses the static fallback**.
- `prompts/consultation.py` gives each part the general rules (`SYSTEM_PROMPT` + `_notes()` general line:
  linkedTo rule, kidney/potassium rule) plus only the notes for its own keys (`_NOTES`).
- Caching: per report (input hash + `PROMPT_VERSION`), then shared across reports with the same hash
  (`_shared_advice`, never fallback or doctor-edited advice). Only "Regenerate advice" (`force=True`) skips it.
- The value reader (`extract_values.py`) is told the codes the built-in parser already read (they win) and
  caches its reading in memory.
- Timing: `note(...)` / `stage(...)` feed the MongoDB latency traces (`mongodb-tracing` skill).

## Steps

1. **Decide what changes:** prompt only, schema, parts, input or guard. Schema changes ripple into templates
   (`report/sections/07, 09–13`), `content/fallbacks/consultation.json` and `postprocess.py`.
2. **Prompt** (`prompts/consultation.py`): edit the text and **bump `PROMPT_VERSION`** (wording = patch,
   new rule = minor, schema change = major). Bumping it regenerates every report's advice once.
   A rule that applies to every part goes in the general line of `_notes()`, not in one key's note.
3. **Schema / parts** (`schemas.py`):
   - Keep `extra="forbid"`. Every top-level key appears in exactly one part (nested keys via `NESTED_PART_KEYS`);
     `test_advice_parts_cover_every_key_once` checks it.
   - Balance parts by measured latency (`parts_ms` in the `ai.consultation` log / `report_trace.latency` in MongoDB), not by guess.
   - Update the fallback JSON so every field has static content, and the template slots + `report-template.md`.
4. **Input** (`input_builder.py`): only typed, de-identified fields. Never names, contacts, IDs, ORM objects,
   free text or current medicines. The PII test in `tests/unit/test_ai.py` must pass.
5. **Guard** (`guard.py`, `app/data/medicine_blocklist.txt`): lower-case terms, one per line. Add a test that
   strips a medicine/dose **and** keeps a safe food word (e.g. "dal", "methi").
6. **Offline tests** (no network, clients are faked):
   ```bash
   uv run pytest tests/unit/test_ai.py tests/unit/test_ai_provider.py tests/unit/test_quick.py
   ```
7. **Live check (costs money, needs a key in `.env.local`):**
   `make ai-check` (one tiny call), then `uv run python -m app.cli.test_report --ai` (full report; prints the
   model used, fallback yes/no, guard hits, PDF path). Never print the advice text into logs.

## Checklist

- [ ] `PROMPT_VERSION` bumped (and the spec's version line updated)
- [ ] Temperature ≤ 0.2 where the provider accepts it (Claude Opus 5.5 takes none: determinism = cache); JSON
      only; one corrective retry; static fallback
- [ ] `extra="forbid"`; every field validated, merged correctly and has fallback content
- [ ] Input has no PII, no current medicines, no free text
- [ ] Guard runs on all patient-facing fields; `doctorOnlyConsiderations` never reaches patient templates
- [ ] No logging of prompts, outputs or keys (error types and timings only)
- [ ] `medical-safety-review` run on new wording and fallbacks
- [ ] `make lint typecheck test` passes
