# LLM Usage & Token Estimates

This document lists every place in the pipeline that calls an LLM, which provider it uses (OpenRouter/Gemini or Groq), when the call fires, and the estimated token usage per call.

> Estimates are approximate and based on the code as of December 2026. Update this file if prompts, models, or thresholds change.
>
> **Current split:** Groq handles the **editorial pass**, headline generation, and fallback classification. OpenRouter (`google/gemma-4-31b-it`) handles **translations**, with Gemini as the fallback translation provider.

---

## 1. Assumptions

- **Typical article:** 750 characters. Current `unprocessed.json` stats: median 512, mean 735, p90 1,762, max 3,662.
- **English:** ~4 characters per token.
- **Amharic:** ~0.7–1.5 tokens per character. This document uses **1 char ≈ 1 token** as a conservative estimate; Ethiopic script tokenizes poorly, so real usage can be higher.
- Counts are **per successful call** and exclude retries.
- **Reasoning tokens:** editor uses Groq `reasoning_effort: medium`; translations and light Groq tasks use `low`. Reasoning tokens add to output usage.
- **No artificial output-token cap** is set on the editor.

---

## 2. Groq jobs

| # | Job | Code | Trigger | Input / call | Output / call | Typical total |
|---|---|---|---|---|---|---|
| 1 | **AI editorial pass** (`analyze_and_edit`) | `editor.py` → `groq_client.generate_text()` | Every new/changed scraped item that passes prefilters and duplicate checks | ~750 tokens system+schema **+ article**: ~940 (En) / ~1,500 (Amh) | Edited article + JSON (~260 tokens metadata) + reasoning: ~450 (En) / ~1,010 (Amh) + medium reasoning | **~1.4k–2.5k (En)** / **~2.5k–4k (Amh)** |
| 2 | **Headline generation** (`summarization`) | `groq_client.py` → `summarization()` | Only when an item has **no title** (scraper title and deterministic fallback both empty) | 236 chars system (~59 tokens) + article truncated to `GROQ_SUMMARIZATION_MAX_CHARS` (1500): **~247 (En) / ~809 (Amh)** typical | ≤10 words (~15 tokens) + low reasoning | **~260 (En)** / **~825 (Amh)** |
| 3 | **Classification fallback** (`classify_post`) | `groq_client.py` → `classify_post()` | Only when `editorCategory` is missing/invalid (manual publishes, old items) | 513 chars system (~128 tokens) + title/lead truncated to `GROQ_CLASSIFY_MAX_CHARS` (2000): **~316** typical | JSON (~40 tokens) + low reasoning | **~356** |

Notes:

- Editor system prompt is 2,995 characters ≈ **750 tokens**.
- Editor model: `GROQ_EDITOR_MODEL` or `GROQ_MODEL` (default `openai/gpt-oss-120b`), JSON mode, temperature `0.1`, `reasoning_effort` default `medium`.
- Multi-key rotation via `GROQ_API_KEY`, `GROQ_API_KEYS`, `GROQ_API_KEY_*`; 429/quota puts that key on cooldown and immediately rotates to the next key. Transient failures retry up to `GROQ_MAX_ATTEMPTS` (default 2), rotating keys when multiple exist.
- Light Groq calls (headline, classification) use `reasoning_effort: low` and a 30s timeout; editor uses `GROQ_EDITOR_TIMEOUT_SECONDS` (default 90s).

---

## 3. Translation jobs (OpenRouter primary, Gemini fallback)

| # | Job | Code | Trigger | Input / call | Output / call | Typical total |
|---|---|---|---|---|---|---|
| 1 | **Translate Amharic → English** | `Process.translate_to_english()` | Publishing an item detected as `Amh` | ~35 tokens system + article: ~785 | English text ~115 | **~900** |
| 2 | **Translate English → Amharic** | `Process.translate_to_amharic()` | Publishing an item detected as `En` | ~35 system + English article: ~223 | Amharic text ~750–900 | **~1.0k** |
| 3 | **Backfill translations** | `backfill_translations.py` → `translate_text()` → `translator.generate_text_with_metadata()` | Manual utility only (one direction per post) | Same as #1/#2 per post | Same as #1/#2 | **~0.9k–1.0k per post** |

Notes:

- **Exactly one translation per publish.** `Process` normalizes/detects language locally (Ethiopic vs Latin script) before translating; unknown/missing language no longer triggers both directions.
- All translation calls go through `translator.py` (`translate_to_english`, `translate_to_amharic`, `generate_text`, `generate_text_with_metadata`), which handles provider selection, key rotation, per-key cooldowns, retries, and usage metadata.
- **Provider selection (`TRANSLATION_PROVIDER`, default `auto`):** `auto` tries OpenRouter when an `OPENROUTER_API_KEY*` key is configured, otherwise Gemini. Explicit `openrouter` or `gemini` chooses the primary provider. With `TRANSLATION_FALLBACK` enabled (default `1`), the other configured provider is tried if the primary fails; a failing provider is then skipped for `TRANSLATION_PROVIDER_FAILURE_COOLDOWN_SECONDS` (default 60s).
- **OpenRouter:** `OPENROUTER_MODEL` (default `google/gemma-4-31b-it`), `OPENROUTER_BASE_URL` (default `https://openrouter.ai/api/v1`), `OPENROUTER_TIMEOUT_MS` (default `120000` = 2 min), `OPENROUTER_MAX_ATTEMPTS` (default 3), multi-key rotation via `OPENROUTER_API_KEY`, `OPENROUTER_API_KEYS`, `OPENROUTER_API_KEY_*` (legacy `OPEN_ROUTER_*` names also accepted). OpenRouter error logs include the upstream provider name from the error payload. Observed cost for `google/gemma-4-31b-it` translation calls is ~$0.00001–0.00003 per call (the `:free` variant is frequently rate-limited upstream and is not used by default).
- **Gemini fallback:** `GEMINI_MODEL` (default `gemini-3.8-flash`), `GEMINI_TIMEOUT_MS` (default `600000` = 10 min), `GEMINI_MAX_ATTEMPTS` (default 3), `GEMINI_RETRY_BASE_BACKOFF_SECONDS` (default 5s, doubling), `GEMINI_TRANSLATION_THINKING_LEVEL` (default `low`), key rotation via `GEMINI_API_KEY*`.
- Transient failures (503 high demand, timeouts, connection errors) retry up to the provider's max attempts across keys via round-robin instead of excluding keys after one failure. Rate-limit/quota errors cool the key down and rotate immediately.
- Shared backoff base: `GEMINI_RETRY_BASE_BACKOFF_SECONDS` (default 5s, doubling per attempt) is used for both providers.

---

## 4. Calls per article

| Path | Translation calls | Groq calls |
|---|---|---|
| **Auto worker analysis** (per new item) | 0 | 1 editor |
| **Duplicate / prefiltered item** | 0 | 0 |
| **Auto-publish, extracted title exists** | 1 translation | 0 |
| **Auto-publish, no title** | 1 translation | 1 summarization |
| **Auto-publish, item lacks editor category** | 1 translation | +1 classification |
| **Manual publish of un-analyzed item** | 1 translation | 0–1 summarization + 1 classification |
| **Unknown/missing language** | still only 1 translation (detected locally) | same as above |
| **Already-published `sourceKey`** | 0 (skipped by `post_exists`) | 0 |
| **Backfill utility** | 1 translation per post | 0 |

So a normal fully-analyzed English article is roughly **~1k translation tokens + ~1.7k–2.8k Groq tokens** (editor + translation). An Amharic article is roughly **~1k translation (Amh→En) + editor Groq tokens**.

---

## 5. Rough volume estimate

Per **100 typical English articles** (assuming ~60% have an extracted title):

| Job | Provider | Calls | Tokens |
|---|---|---|---|
| Editor pass | Groq | 100 | ~190k |
| Translation | OpenRouter (`google/gemma-4-31b-it`; Gemini fallback) | 100 | ~100k (~$0.002 total) |
| Summarization | Groq | ~40 | ~10k |
| Classification | Groq | 0 (auto path) | 0 |
| **Total** | | | **~300k tokens** |

Per **100 Amharic articles**, expect higher editor token usage (Amharic output is token-heavy); translation to English is the cheaper direction.

---

## 6. Usage-saving behaviors now active

- **Duplicate check before the editor LLM call** — recent duplicates are dropped without any AI call.
- **Firestore `post_exists(sourceKey)` before `Process` LLM calls** — republishing/retrying an already-published post does not re-translate or re-summarize.
- **Per-`sourceKey` process lock** — prevents the API and auto worker from doing duplicate translation work for the same post concurrently.
- **Single translation after local language detection** — removed the old unknown-language double translation.
- **Deterministic title fallback at publish time** — `extract_title(originalContent, content)` is tried before Groq summarization.
- **Truncated light-task inputs** — headline uses first 1,500 chars, classification first 2,000 chars.
- **Editor failure backoff/exhaustion** — failed editor items retry with exponential backoff (`editor_retry_backoff_seconds`, default 3600s) and stop after `max_editor_attempts` (default 3), avoiding endless repeated calls.
- **Multi-key rotation on 429/quota** — Groq, OpenRouter, and Gemini keys cool down independently instead of hammering a limited key.

---

## 7. Multipliers and caveats

- **Retries:** OpenRouter/Gemini translation transient failures can multiply a call by up to **3×** (`OPENROUTER_MAX_ATTEMPTS` / `GEMINI_MAX_ATTEMPTS`), and a failing provider can additionally fall back to the other provider once; Groq by up to **2×**.
- **Thinking budget:** editor uses `reasoning_effort: medium`, which can add significant output tokens per article; override with `GROQ_EDITOR_REASONING_EFFORT` if you want to trade quality for cost.
- **Extracted titles:** `extract_title()` in `Scrapper.py` fills `title` for many posts (10 of 17 in the current sample), and the publish-time fallback recovers more, skipping Groq summarization.
- **Category reuse:** auto-published items carry `editorCategory`, so Groq classification is normally skipped.
- **Token accounting:** `Process.py` still does not log token usage. `translator.generate_text_with_metadata()` returns `{provider, model, usage}` (OpenRouter returns token counts plus actual `cost`), and `backfill_translations.py` stores that under `retranslationUsage`. Add usage logging to `groq_client`/`translator` if you want exact per-call reporting.
