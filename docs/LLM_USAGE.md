# LLM Usage & Token Estimates

This document lists every place in the pipeline that calls an LLM, which provider it uses (Gemini or Groq), when the call fires, and the estimated token usage per call.

> Estimates are approximate and based on the code as of December 2026. Update this file if prompts, models, or thresholds change.
>
> **Current split:** Groq handles the **editorial pass**, headline generation, and fallback classification. Gemini handles **translations only**.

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

## 3. Gemini jobs (translations only)

| # | Job | Code | Trigger | Input / call | Output / call | Typical total |
|---|---|---|---|---|---|---|
| 1 | **Translate Amharic → English** | `Process.translate_to_english()` | Publishing an item detected as `Amh` | ~35 tokens system + article: ~785 | English text ~115 | **~900** |
| 2 | **Translate English → Amharic** | `Process.translate_to_amharic()` | Publishing an item detected as `En` | ~35 system + English article: ~223 | Amharic text ~750–900 | **~1.0k** |
| 3 | **Backfill translations** | `backfill_translations.py` → `_call_gemini_with_retry()` | Manual utility only (one direction per post) | Same as #1/#2 per post | Same as #1/#2 | **~0.9k–1.0k per post** |

Notes:

- **Exactly one translation per publish.** `Process` normalizes/detects language locally (Ethiopic vs Latin script) before translating; unknown/missing language no longer triggers both directions.
- All Gemini calls use the shared client in `translator.py`, key rotation (`GEMINI_API_KEY*`), per-key cooldowns, and `gemini-4-hydrogen` by default (`GEMINI_MODEL`).
- Translations use `thinking_level: low`, `GEMINI_TIMEOUT_MS` (default `600000` = 10 min), and up to `GEMINI_MAX_ATTEMPTS` (default 3) with `GEMINI_RETRY_BASE_BACKOFF_SECONDS` (default 5s, doubling). Transient 503/timeouts rotate keys across all attempts instead of excluding keys after a failure.
- Backfill retries up to **4 attempts** and now uses the translation thinking level (default `low`).

---

## 4. Calls per article

| Path | Gemini calls | Groq calls |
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

So a normal fully-analyzed English article is roughly **~1k Gemini tokens + ~1.7k–2.8k Groq tokens** (editor + translation). An Amharic article is roughly **~1k Gemini (Amh→En) + editor Groq tokens**.

---

## 5. Rough volume estimate

Per **100 typical English articles** (assuming ~60% have an extracted title):

| Job | Provider | Calls | Tokens |
|---|---|---|---|
| Editor pass | Groq | 100 | ~190k |
| Translation | Gemini | 100 | ~100k |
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
- **Multi-key rotation on 429/quota** — Groq and Gemini keys cool down independently instead of hammering a limited key.

---

## 7. Multipliers and caveats

- **Retries:** Gemini transient failures can multiply a call by up to **3×**; Groq by up to **2×**; backfill by up to **4×**.
- **Thinking budget:** editor uses `reasoning_effort: medium`, which can add significant output tokens per article; override with `GROQ_EDITOR_REASONING_EFFORT` if you want to trade quality for cost.
- **Extracted titles:** `extract_title()` in `Scrapper.py` fills `title` for many posts (10 of 17 in the current sample), and the publish-time fallback recovers more, skipping Groq summarization.
- **Category reuse:** auto-published items carry `editorCategory`, so Groq classification is normally skipped.
- **Token accounting:** `Process.py` still does not log token usage. `backfill_translations.py` captures Gemini `usage` metadata and can calibrate real translation counts. Add usage logging to `groq_client`/`translator` if you want exact per-call reporting.
