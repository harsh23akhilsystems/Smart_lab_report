---
name: ai-provider
description: Use when switching the AI provider or model (AI_PROVIDER = anthropic / openai / groq, ANTHROPIC_MODEL, OPENAI_MODEL, GROQ_MODEL), adding a new provider, changing AI keys, timeouts or effort/reasoning settings, or when `make ai-check` fails. Keeps keys server-side and every provider behind the same ChatClient interface.
---

# Switch or add an AI provider

Every provider implements `ChatClient.complete(messages) -> str` and returns JSON text; `call_json`
(`app/services/ai/client.py`) does parsing, validation, the one corrective retry and the fallback for all of them.

| Provider | `AI_PROVIDER` | Client | Key / model settings |
|---|---|---|---|
| Anthropic Claude | `anthropic` | `app/services/ai/anthropic_chat.py` (`AnthropicChat`) | `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` (default `claude-opus-5-5`), `ANTHROPIC_EFFORT`, `ANTHROPIC_EXTRACT_EFFORT` |
| OpenAI | `openai` | `OpenAIChat` in `client.py` | `OPENAI_API_KEY`, `OPENAI_MODEL` |
| Groq | `groq` | `GroqChat` in `client.py` | `GROQ_API_KEY`, `GROQ_MODEL` |

Selection: the `PROVIDERS` table in `app/services/ai/providers.py` (one `Provider` row per provider: its key
variable and how to build its client for `extract` vs `consultation`). `default_client()` (service.py) and
`make ai-check` both build from it. Key + model: `Settings._provider_key_and_model()` (`ai_enabled`, `ai_model`).
`AI_PROVIDER` is a `Literal` in `app/config.py`: any other value stops the app at start-up with a clear error.

## Switch provider (no code change)

1. The owner puts the key in `.env.local` themselves; never ask them to paste it into the chat, never print it
   (to check a key, print only its length / prefix category).
   - Claude needs a **Claude Console API key** (`sk-ant-api…`); a Claude Code / claude.ai subscription login is
     not usable by the app.
2. Set `AI_PROVIDER=…` (and the model if not the default).
3. `make ai-check` → must print `provider`, `model`, `result : OK`.
4. Restart the app (Ctrl+Shift+B). Existing reports get new advice once (the cache key includes the model).

## Add a provider

1. New `app/services/ai/<name>_chat.py` with a class whose `complete()` takes the role/content messages
   (system messages may need joining), returns bare JSON text (strip ``` fences), raises on refusal/errors,
   uses the provider's official SDK with its own retries off (`max_retries=0`), and never logs prompts or output.
2. Settings in `app/config.py` (`SecretStr` key, model, timeouts) + `<name>_enabled`; extend `ai_enabled` and
   `ai_model`.
3. Add it to `AIProvider` and `_provider_key_and_model()` in `app/config.py` and one `Provider` row in
   `app/services/ai/providers.py` (nothing else to wire); add the env vars to `.env.example` and the README table.
4. Tests in `tests/unit/test_ai_provider.py`: selection per purpose, request shape (no unsupported params),
   JSON unwrap, refusal/error → exception (→ fallback). No network.
5. Docs: `docs/specs/ai-consultation.md` provider row, `CLAUDE.md` Rule 3 line.

## Checklist

- [ ] Key only in `.env.local`, read as `SecretStr`, never logged, rendered or sent to the browser
- [ ] Only de-identified input reaches the provider (`input_builder.py`, `deidentify.py`)
- [ ] Temperature ≤ 0.2 when the model accepts it; otherwise determinism comes from the cache (say so in the spec)
- [ ] `make ai-check` OK and `make lint typecheck test` passes
- [ ] Owner told about cost and that existing advice regenerates once
