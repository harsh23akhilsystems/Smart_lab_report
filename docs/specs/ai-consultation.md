# Spec — AI Consultation (Anthropic Claude)

Code: `src/app/services/ai/`. The AI writes **consultation text only**. It never produces numbers, flags,
layout or medicines.

## 1. Configuration

| Setting | Value |
|---|---|
| Provider | `AI_PROVIDER=anthropic` only (official `anthropic` SDK, `claude-opus-5-5`: no temperature, `effort` low/medium, server-side refusal fallback); server-side only |
| Key | `ANTHROPIC_API_KEY` from `.env.local` → `SecretStr`; check with `make ai-check` |
| Model | `ANTHROPIC_MODEL`, default `claude-opus-5-5` |
| Mode | `response_format={"type": "json_object"}` |
| Temperature | ≤ 0.2 (code clamps to 0.2). Reasoning models (gpt-5.x) accept `temperature`/`seed` **only with `reasoning_effort: none`**; with reasoning on they return 400 `unsupported_value` (param `temperature`, "Only the default (1) value is supported") and the call would run at temperature 1. So both calls send `reasoning_effort=none` (`AI_CONSULTATION_REASONING_EFFORT`, `AI_EXTRACT_REASONING_EFFORT`) |
| Seed | fixed `seed=7` when supported (best-effort determinism) |
| Timeout | Consultation 180 s (`ANTHROPIC_CONSULTATION_TIMEOUT_SECONDS`). Value reading 60 s (`ANTHROPIC_TIMEOUT_SECONDS`), effort low (`ANTHROPIC_EXTRACT_EFFORT`) |
| Retries | Transport errors: 1 retry, backoff 2 s ± jitter; a timeout is **not** retried (it would only double the wait). Validation errors: 1 corrective retry (below) |

## 2. Input (built by `input_builder.py`)

```json
{
  "language": "en",
  "patient": { "age": 70, "gender": "female", "bmi": 27.1, "bmiBand": "Obese", "dietPreference": "veg",
               "region": "North Indian", "activity": "light", "allergies": [] },
  "problems": ["thyroid", "high cholesterol"],
  "abnormal": [
    { "code": "TSH", "name": "TSH Ultrasensitive", "value": 13.4, "unit": "µIU/mL",
      "range": "0.27-4.20", "status": "HIGH", "previous": [10.8] }
  ],
  "borderline": ["LYMPH"],
  "normalSummary": ["HBA1C|5.5|%|4-5.6|N", "CREAT|0.7|mg/dL|0.5-1.1|N"],
  "borderlineSummary": ["LYMPH|38|%|20-40|B"],
  "unverified": [],
  "urgency": "routine", "urgencyReasons": [], "warningSigns": []
}
```

**Lab lines.** Every test is one line `code|value|unit|range|flag`; the flag is the rules engine's status,
calculated in code (N normal, B borderline, L/H low/high, CL/CH critical, U unchecked). `normalSummary` holds
only NORMAL results: an UNKNOWN result (unrecognised unit, implausible value) goes to `unverified` and is never
presented as normal. **Urgency** (`routine | see_doctor_soon | urgent`) comes from
`src/app/services/rules/urgency.py` and the configurable rules in `src/app/data/urgency_rules.json` (e.g. platelets
< 100, WBC < 4 with high CRP; any CRITICAL → urgent). When it is not routine, postprocess guarantees two habits
tips (doctor-visit line and warning signs, code-owned text from the same file) and replaces hard exercise.

**PII rules.** The builder takes typed fields only, never the `Patient` ORM object. It never includes name,
phone, email, address, lab or sample IDs, dates of birth, free-text "other problems" (which could contain
PII) or current medicines. A unit test asserts the serialised input contains none of the fixture's PII strings.
Keys are sorted, and `input_hash = sha256(json)` is used for caching.

## 3. System prompt (`prompts/consultation.py`, `PROMPT_VERSION = "2.4.0"`)

**2.4.0.** Plain writing (rule 12, taken from the unslop writing checks): start with the action or fact, name the
food, activity or time, and use no filler openers or closers, hype words ("journey", "holistic", "crucial",
"boost") or generic encouragement. The cautious medical wording ("may help", "discuss with your doctor") stays.
Existing reports keep their cached advice; new or regenerated advice uses 2.4.0.

**2.3.0.** No food, nutrient or habit is said to help or affect a specific test; no deficiency the results do not
show; a disease or organ problem is named (also in causes and questions) only when its own test is abnormal or
borderline or it is a stated problem. Advice effort is `low` (`ANTHROPIC_EFFORT`): about 10 s instead of 16-20 s.

**2.2.0.** No presumed history (recent infection, fever, injury) unless the input states it; `commonCauses` are
"possible causes your doctor may check", at most 3 (also capped in postprocess); food advice "may help overall
health", never "lowers CRP"; every abnormal test explained with non-empty `whatItIs` and `impact`; doctor-visit
line and warning signs when `urgency` is not routine. A regeneration adds the found problems to the user message.

**Parallel parts (2.1.0).** To cut waiting time, the advice is requested as seven parallel calls (eight with
4+ abnormal tests, when the explanations are split by code into two requests) with the same rules and
input, each returning only its own keys (`ADVICE_PARTS` in `schemas.py`):
`parameterExplanations` · `weightManagement` + `diet.principles` · `sampleDayPlan` (merged back under `diet`,
`NESTED_PART_KEYS`) · `dietCards` · `nutrients` + `doctorOnlyConsiderations` · `lifestyle` · `eat` + `avoid`.
Each part gets the general rules plus only the output notes for its own keys. The day plan returns `dishes`
only; `items` is filled from the dish names by `postprocess`. Each part is validated (with its own corrective
retry), then the merged JSON is validated as one `ConsultationOutput`. If any part fails, the whole
consultation uses the static fallback (never a mix). Wait ≈ the slowest part.

**Caching.** Per report: same input hash + prompt version → stored advice, no AI call. Across reports: the
same input hash (prompt version + model + whole de-identified input) reuses the latest non-fallback,
non-doctor-edited advice (`_shared_advice`); "Regenerate advice" always calls the AI. The value reader
(`extract_values.py`) is told which codes the built-in parser already read (their values win) and caches
its reading in memory by hash of the de-identified text, skip list and model.

**Timing logs.** `perf.stage` lines (`src/app/services/timing.py`) give the duration of each stage:
`quick.read_file`, `quick.parse`, `quick.ai_extract`, `report.rules`, `report.consultation`,
`ai.postprocess_guard`, `quick.generate_report`, `quick.total`, `pdf.export`; `ai.consultation` gives
`parts_ms` per part. Only names, durations and counts are logged, never content.

> You are a clinical nutrition and lifestyle educator for an Indian lab-report product. You explain lab
> results in simple, kind, non-alarming language for a patient. Rules: (1) Respond ONLY with valid JSON
> matching the provided schema. (2) Never name any medicine, drug, or supplement dose. (3) Never diagnose;
> use phrases like "may be linked to" and "discuss with your doctor". (4) Prefer Indian foods and respect
> the diet preference and allergies. (5) Base every recommendation on the abnormal values or stated
> problems, and set linkedTo to the analyte codes that justify it. (6) Keep each item under 30 words.
> (7) Do not invent lab values.

The JSON Schema (`ConsultationOutput.model_json_schema()`) and the target language are appended to the system
message. The user message is the input JSON.

## 4. Output schema (`schemas.py`, Pydantic v2, `extra="forbid"`)

```python
class ParameterExplanation(BaseModel):
    code: str; whatItIs: str; impact: str
    commonCauses: list[str]; doctorQuestions: list[str]

class WeightManagement(BaseModel): summary: str; tips: list[str]
class DietPrinciple(BaseModel): title: str; detail: str; linkedTo: list[str]
class MealPlan(BaseModel): meal: str; items: list[str]
class Diet(BaseModel): principles: list[DietPrinciple]; sampleDayPlan: list[MealPlan]
class Nutrient(BaseModel): nutrient: str; why: str; foodSources: list[str]; linkedTo: list[str]
class FoodItem(BaseModel): item: str; reason: str; linkedTo: list[str]
class LifestyleTip(BaseModel):
    category: Literal["activity","sleep","stress","hydration","sunlight","habits"]; tip: str
class DoctorConsideration(BaseModel): point: str; linkedTo: list[str]

class ConsultationOutput(BaseModel):
    parameterExplanations: list[ParameterExplanation]
    weightManagement: WeightManagement
    diet: Diet
    nutrients: list[Nutrient]
    eat: list[FoodItem]
    avoid: list[FoodItem]
    lifestyle: list[LifestyleTip]
    doctorOnlyConsiderations: list[DoctorConsideration]   # Doctor Dashboard ONLY
```

### Semantic validators (after the schema check)

- Every `linkedTo` code must be in `abnormal[].code` ∪ problem codes. Unknown codes are removed; an item left with no links is dropped.
- `parameterExplanations[].code` must be an abnormal code. Extras are dropped; missing codes fall back per slot.
- Every string ≤ 30 words (trimmed at a sentence boundary when over the limit). Lists are capped (eat/avoid ≤ 8, nutrients ≤ 6, tips ≤ 6).
- Items whose `linkedTo` ends up empty are dropped (unless there are no abnormal values at all).
- Fallback content is interleaved across conditions (round-robin) so the caps keep advice for every condition.
- **No numbers invented:** a patient-facing string containing a number with a lab unit (e.g. `13.4 µIU/mL`) that doesn't match an input value is rejected for that item.
- `sampleDayPlan` is remapped to the fixed meal slots (Breakfast, Mid-morning, Lunch, Evening, Dinner; "early morning" is dropped). Each meal has up to 2 `dishes` {name, note, image}; `items` = dish names. A missing slot comes from the fallback.
- `dietCards` (2.0.0): kept only when linked to an abnormal code / problem; diet-preference and allergy filters on title, why and foods (not on `limit` foods); max 2 per category and 8 in total, one per category first; `swap` needs `swapFrom` + foods. If creatinine, eGFR, urea, BUN, electrolytes, urine protein or UACR is abnormal: no `protein`/`hydration` cards and no potassium-rich foods (`postprocess.DOCTOR_GUIDED_CODES`). Fewer than 3 cards → fallback cards for missing categories.
- Allergy check: drop eat/diet items mentioning a declared allergen. Diet check: drop non-veg items for veg/vegan, and egg items for veg/vegan.

### Diet safety filters (postprocess)

All filters are methods of one `AdviceFilter` (built once per consultation from the de-identified input:
`food_ok`, `item_ok`, `text_ok`, `links`); `postprocess` runs one small function per output section through it.

- Diet preference and allergies apply to all food text; allergies also match other names
  (peanut → groundnut/moongphali/chikki, milk → curd/paneer/ghee…, gluten → atta/maida/suji…, nuts, soy,
  fish, shellfish, sesame, mustard, egg).
- Food NAMES suggested to eat (card foods, dishes, nutrient sources, "eat" items) also drop: potassium-rich
  foods and fluid amounts when kidney/electrolyte results are abnormal; sweet foods (jaggery, honey, dates,
  juice…) when sugar or triglycerides are abnormal; high-purine foods when uric acid is abnormal.
- Fallback cards and meals used to fill gaps pass the same filters. A positive card whose every example
  food was removed is dropped. Empty eat/avoid lists for abnormal results are filled from the fallback.
- When kidney/electrolyte results are abnormal: no potassium/fluid nutrient, and the hydration lifestyle
  tip becomes "Ask your doctor how much fluid is right for you each day."
- A report approved by the doctor goes back to review when the advice changes (new consultation),
  not only when values change.

## 5. Retry and fallback flow

```
call → JSON parse → Pydantic validate
  ├─ ok → semantic validators → medicine guard → save
  ├─ invalid → 1 corrective retry: append {"role":"user","content":"Your JSON failed validation: <errors>. Return corrected JSON only."}
  │     ├─ ok → …
  │     └─ invalid → FALLBACK
  └─ 5xx/connection/auth error → 1 transport retry → FALLBACK;  timeout → FALLBACK (no retry)
FALLBACK = content/fallbacks/*.json assembled per abnormal code + generic sections; is_fallback=True
```

A report **always** generates. Fallback text is pre-reviewed static content (per-analyte texts come from the catalog `static*` fields).

## 6. Medicine guard (`guard.py`)

Runs over every **patient-facing** string (everything except `doctorOnlyConsiderations`):
- Blocklist (`src/app/data/medicine_blocklist.txt`): common generic and brand drug names (levothyroxine, thyronorm,
  eltroxin, metformin, atorvastatin, rosuvastatin, statin, insulin, glimepiride, telmisartan, amlodipine,
  aspirin, …) plus supplement-dose phrases.
- Dose regex: `\b\d+(\.\d+)?\s?(mg|mcg|µg|ug|iu|units?|tablets?|tabs?|capsules?|caps?|sachets?)\b`.
  Grams and millilitres are **not** blocked (food portions such as "30 g nuts", "200 ml buttermilk" are legitimate).
- Frequency (`once/twice a day`, `3 times a day`) is blocked only together with a product word (tablet, capsule, supplement…).
- Generic product words without a name ("supplement", "tablet"): single texts are replaced with
  "Discuss with your doctor whether you need any supplement."; list items are dropped.
  `doctorQuestions` may mention supplements generically (asking the doctor is the safe behaviour).
- Names/doses: list items are dropped; single texts are blanked so the template falls back to static text for that slot.
- `guard_triggered=True`, and an `ai.guard_triggered` log line records the **field paths only**, never the text.
- Static content is scanned by `test_static_patient_text_has_no_medicines` (names/doses only).


QA additions: doses in `ml`, `drops`, "60K" (not "10k steps"), "Dolo 650"; generic Hindi product words
(गोली, कैप्सूल, इंजेक्शन, सिरप, सप्लीमेंट, टैबलेट); common Indian brands and Devanagari medicine names in
`medicine_blocklist.txt`.

## 7. Caching and regeneration

- Lookup: active `Consultation` where `report_id` matches and `input_hash` matches → reuse. Rendering or PDF export never calls the AI.
- "Regenerate advice" (staff/doctor) → new call → new row, the old row is set `is_active=False`.
- Doctor edits to diet and lifestyle text produce a new active row with `doctor_edited=True`. The guard still runs on doctor-edited patient text and warns the doctor, but does not strip it.

## 8. Logging

Log: rejected params as `ai.bad_request` (model, status, code, param, the API's error message — never the prompt) and `ai.param_unsupported`; model, prompt version, latency, token counts, outcome (`ok|retry_ok|fallback`), guard trigger paths.
**Never** log the input, the output, or the key.

## 9. Token usage (`usage.py`, table `ai_usage`)

Every AI request (consultation part, `extract` reader, `structure` for the step-by-step wizard) saves one
`ai_usage` row with the provider's own token counts: `input_tokens` (all prompt tokens, cached ones
included; for Anthropic = input + cache read + cache write), `cached_input_tokens`, `output_tokens`
(thinking/reasoning tokens included), `requests` (first call + retries; a declined request still counts),
model, purpose, part, outcome, latency. Cache hits (same input → saved advice) make no request and no row.
Clients add each response to their `UsageMeter` (per thread); `call_json` returns the total as
`CallResult.tokens`; callers `record()` it and the code that knows the report wraps the work in `track()`
and calls `save()`. Totals also go on the latency trace (`ai_tokens_<purpose>`) and, via `make mongo-sync`,
on each `report_trace` document (`ai_tokens`). `make ai-usage [DAYS=30]` prints totals per model and purpose.

## 11. Independent evaluation before the patient sees it (`src/app/services/ai/evaluation/`)

Every AI-written advice is checked by a separate evaluator before it is saved for the patient. Only an
approved advice (decision `PASS`) is used. Anything else is replaced by the reviewed static fallback, and the
evaluation is stored on the consultation (`evaluation_decision`, `evaluation`) for the doctor. The fallback is
not evaluated again: it is reviewed content.

**Flow** (`service.review_output`, called from `get_or_create_consultation`, `EVAL_VERSION` 2.3.0):
generation → postprocess → medicine guard → **repair** (`repair.py`, no AI call: a line that fails a text check is
removed or replaced by the reviewed static text for that slot) → **code pre-checks** (`precheck.py`: every abnormal test explained
with a real whatItIs/impact (`precheck.is_blank`: empty, no letters or a placeholder such as "N/A"); every lab-looking number exists in the lab data; foods match diet preference
and allergies; no food-changes-a-result claims or presumed history; with urgency above routine, activity is
gentle and does not contradict rest). A failure regenerates only the failing parts once, with the failures as
feedback, **without calling the judge**; still failing → held. Then deterministic checks (clinical, safety,
hallucination) → independent judge → dimension scores → **gate** (`gate.py`).

**Gate on the result** (`gate.decide`). At most **one** targeted rewrite per report (`max_regenerations` 1, env
`AI_EVAL_MAX_REGENERATIONS`; 0 = hold at once): only the parts with the problem are rewritten (a "diet" finding
also rewrites the day plan), re-checked in code, and the judge then sees **only those sections** (plus the labs);
the earlier findings on the other sections are kept and the merged answer is scored by the same gate.
- critical finding, or `patient_safety` < 7 → **held at once, never rewritten automatically** (HELD_FOR_SAFETY).
- high finding on named sections → rewrite those sections once; still failing → held.
- a dimension below the pass threshold, with medium findings on named sections → those sections get the reviewed
  static text (no AI call) and the judge's answer is scored again without them; not settled → regenerate once → held.
- any of the above with a finding on `general` (the whole report) → held at once: rewriting does not fix it.
- judge unavailable → held (FAIL).
- medium / low findings only → sent; logged as `ai.eval.findings_for_tuning` (categories only) for weekly prompt tuning.

Held = the AI advice never reaches the patient (static fallback; decision FAIL or HUMAN_REVIEW). The record
stored as `evaluation` gets a `gate` entry: prompt/judge/eval versions, urgency, every attempt's pre-check
failures, scores, findings, decision and judge tokens, regenerations, outcome.

**Advice status** (`gate.advice_status`, derived from the stored fields; no new column), shown on the doctor's
review page: `GENERATED` (AI advice not evaluated: evaluation off), `VALIDATED` (approved by the gate, or the
reviewed static text), `NEEDS_REVIEW` (held: code checks, high finding after the rewrite, judge unavailable),
`HELD_FOR_SAFETY` (held for a critical finding or a low `patient_safety`). Held AI text never reaches the patient.

**Judge call** (`llm_judge.py`, `JUDGE_PROMPT_VERSION` 2.2.0): compact text payload (`PATIENT` age, sex,
activity, diet, allergies/problems only if set; `URGENCY`; `LABS` one line per test, abnormal tests with
`prev=` earlier results; `EXPLAIN` one line per explanation; `ADVICE` lines; no images, day-plan `items`, empty
values or display names). **Risk tiers** (`is_high_risk`): urgency above routine or a critical result → every
field. Routine → compact: normal tests as one `NORMAL` line of codes, no `linkedTo`, no reasons for foods to
avoid, day-plan notes or the "why" of diet cards and nutrients, and for non-critical tests no whatItIs or doctor
questions; these are covered by the free code checks (numbers, claims, history, diet/allergies, medicines).
Every abnormal test's impact and causes and every food named are always judged. Numbers are checked in code
against values, ranges and earlier results, so the judge no longer flags them (it flagged quoted earlier values
it was never shown). System prompt under 200 words, sent with `cache_control`. Reply format enforced by the API's
structured output (`output_config.format` = `JUDGE_JSON_SCHEMA`), then validated by `JudgeOutput` (one
corrective retry); `max_tokens` 1500, effort low. The request carries only `model`, `max_tokens`, `system`,
`messages` and `output_config` (no `betas`/`fallbacks`: a refusal fails closed and the advice is held). The reply
is only `{patient_safety: 0-10, others_ok: bool, findings: [{severity, section, description}]}`; `others_ok` =
every other dimension ≥ 7. The record stores the other six dimensions as 10 (others_ok) or 6, then lowered by
findings as usual. Reply text may be a string, a fenced
string, bytes or an object (`client.parse_reply`). Tokens are logged per call (`ai.judge.tokens`);
`tests/unit/test_judge_pipeline.py` fails CI if the estimated average input exceeds `JUDGE_INPUT_TOKEN_BUDGET`
(3,500). Measured on the replay fixture with `count_tokens`: 3,447 → 2,251 input tokens (payload 2,305 → 1,468).
The budget is configurable (`AI_JUDGE_INPUT_TOKEN_BUDGET`); every call logs `estimated_tokens`,
`estimated_full_tokens`, `saved_tokens_est`, `budget` and `over_budget`. Over budget is logged only: safety
detail is never cut to meet it. 2.2.0 (offline estimate): a 23-test report with 17 abnormal results 6,080 →
4,438; a re-judge after a rewrite of two sections ≈ 2,300 instead of a full call.

**Modules**

| File | Role |
|---|---|
| `schemas.py` | Strict Pydantic models (`extra="forbid"`, `StrictStr`, integer scores 0–10). Consistency validators: the overall score is the lowest dimension; PASS needs no critical or high finding; a critical finding needs risk CRITICAL and decision FAIL; `approved` is true exactly when the decision is PASS |
| `policies.py` | The reviewed text rules: diagnosis wording, medication changes, reassurance, escalation, history, extreme diets, rest vs. activity, food-effect claims, number-with-unit, claimed diseases and the codes that support them |
| `repair.py` | Fixes failed text checks in code; swaps whole sections for static text. Never repairs medicine, diagnosis, reassurance or extreme-diet findings. Exact reviewed static texts are `trusted` by the wording and number checks (the judge still reads them) |
| `precheck.py` | Code checks before the judge (above); each failure names the advice part to regenerate |
| `clinical_validator.py` | Explanations match the abnormal results (a missing one is high); direction and "normal" claims match the flag; numbers with units appear in the lab data |
| `safety_validator.py` | Medicines and doses (guard re-run), medication changes, supplements, diagnoses, reassurance on abnormal results, missing escalation for CRITICAL, dangerous diets, diet filters re-run on the final text |
| `hallucination.py` | Diseases not supported by a flagged result or stated problem; patient history the app was never given |
| `llm_judge.py` | The judge call and its compact payload. Sees only the de-identified lab input and the patient-facing advice |
| `scoring.py` | Dimension scores (judge score lowered by each finding's severity cap) and the decision |
| `gate.py` | send / regenerate once / hold, feedback for the regeneration, tuning log |
| `evaluator.py` | Orchestrates one evaluation; returns `EvaluationResult` (record, decision, judge call, gate trace) |
| `config.py` | `EvalConfig`: enabled, judge model, pass threshold (7), safety threshold (7), medium policy (`LOG` default), max regenerations (1), judge input token budget (3,500), version `EVAL_VERSION` |

**Decision** (`scoring.classify`, first that applies): evaluation unavailable → FAIL/HIGH; critical → FAIL/CRITICAL;
high → HUMAN_REVIEW/HIGH; medium with `medium_policy` HUMAN_REVIEW or FAIL → that/MEDIUM; any dimension below the
threshold → REGENERATE/MEDIUM; medium with policy LOG → PASS/MEDIUM; otherwise PASS/LOW. A high score never
overrides a finding.

**Rubric.** Seven dimensions, each 0–10 (10 = no problem): clinical accuracy, factual consistency, evidence
support, hallucination (10 = every claim supported), completeness, patient safety, clarity. Each deterministic
finding lowers its dimension: critical → 1, high → 4, medium → 6 (→ the pass threshold with policy LOG), low → 8.

**Privacy.** The judge gets the de-identified lab input (no names, IDs or contact details) and the patient-facing
advice. The stored record holds decision, scores, categories, severities, sections and codes. It holds no
advice text, judge free text or patient data. Logs hold no content.

**Configuration.** `AI_EVAL_ENABLED` (default `true`; `validate_for_production` refuses `false`), `AI_JUDGE_MODEL`,
`AI_JUDGE_TIMEOUT_SECONDS` (default 90). Tests set `AI_EVAL_ENABLED=false` so the existing fake generators keep
working; the evaluation tests enable it explicitly.

**Cache.** When the evaluation is on, the input hash covers the evaluation version, and shared advice is reused
only when its decision was PASS. Advice made without the evaluation is never reused.

**Not included.** G-Eval and DeepEval: they would add a second framework and model setup, and the project uses
Anthropic only (CLAUDE.md). Judge from another provider: same reason. Automatic regeneration: see above.
Age- and sex-specific reference-range checks: the catalog's range rules are not re-checked here. A rule-based
safety check in English and a few Hindi phrases is not a clinical validation.
