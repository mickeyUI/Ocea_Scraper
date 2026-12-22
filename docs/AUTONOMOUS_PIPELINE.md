# Autonomous News Pipeline — System Guide

> **What this is:** the current architecture for the Telegram scraper, deterministic text cleanup, title extraction, AI editorial pass, YAML policy decisions, review/auto publishing modes, Firestore publishing, and the three-column React dashboard.
>
> **Location:** `docs/AUTONOMOUS_PIPELINE.md`.

---

## 1. TL;DR

The pipeline now runs like this:

```text
Telegram channels
   ↓  Scrapper.py
Scrape + deterministic cleanup + title extraction
   ↓
unprocessed.json
   ↓  auto_worker.py --loop
Deterministic prefilter (policy.py)
   ├─ fails → decision = drop (no AI call)
   ↓ passes
Gemini editorial pass (editor.py)
   ↓ structured JSON
Policy decision (policy.py)
   ├─ publish → review mode: appears in UI Queue; auto mode: Process() runs automatically
   ├─ review  → stays for manual review
   └─ drop    → review mode: stays in All Scraped; auto mode: moved to dropped.json
   ↓
Process.py
   ├─ image → Supabase
   ├─ translation → Gemini (translator.py)
   ├─ title → extracted title, or Groq summarization only when no title exists
   ├─ category/importance/breaking → AI editor values, or Groq classification
   └─ Firestore (idempotent by sourceKey)
```

Key idea: **the worker edits and classifies, the YAML policy decides, and the dashboard shows the result.** The Queue is no longer a manual staging list; it is a live view of items the AI marked `publish`.

---

## 2. Architecture at a glance

```text
┌────────────────────┐
│ Telegram channels  │
└─────────┬──────────┘
          │ Telethon
          ▼
┌─────────────────────────────┐
│ Scrapper.py                 │
│ • scrape up to 5/channel    │
│ • clean_text()              │
│ • extract_title()           │
│ • download images           │
└─────────┬───────────────────┘
          │
          ▼
┌─────────────────────────────┐        ┌──────────────────────────┐
│ unprocessed.json            │◄──────►│ FastAPI (main.py)        │
│ • scraped item fields       │        │ • /getUnprocessed        │
│ • editor metadata           │        │ • /editUnprocessed       │
│ • queue/manual overrides    │        │ • /queue/decision        │
│ • process retry fields      │        │ • /process               │
└─────────┬───────────────────┘        │ • /getProcessed          │
          │                            │ • /auto/status           │
          │                            └────────────┬─────────────┘
          │                                         │
          ▼                                         ▼
┌─────────────────────────────┐        ┌──────────────────────────┐
│ auto_worker.py --loop       │        │ React Dashboard          │
│ • prefilter                 │        │ • All Scraped            │
│ • Gemini editor             │        │ • Queue (AI publish)     │
│ • policy.decide()           │        │ • Published              │
│ • review/auto actions       │        └──────────────────────────┘
└─────────┬───────────────────┘
          │ Process()
          ▼
┌─────────────────────────────┐
│ Process.py                  │
│ • Supabase image upload     │
│ • Gemini translation        │
│ • title + classification    │
│ • Firestore save            │
└─────────────────────────────┘
```

---

## 3. Stage-by-stage

### 3.1 Scraping — `ScraperScript/Scrapper.py`

- Reads `unprocessed.json` and `lastScraped.json`.
- For each channel in `TARGET_CHANNELS`:
  - fetches up to **5 new messages** (`limit=5`) with `min_id` from `lastScraped.json`;
  - skips empty messages and duplicates already in `unprocessed.json` by `(source, id)`;
  - detects language with `langdetect`, using `deep_clean()` for detection;
  - cleans the text with `clean_text(message.text, language)`;
  - extracts an explicit title with `extract_title(message.text)`;
  - downloads photos to the temp folder `ocea_media`;
  - appends the item to `unprocessed.json`;
  - updates `lastScraped.json` with the highest message ID per channel.

Scraped item shape:

```json
{
  "id": 62276,
  "content": "Cleaned article text...",
  "title": "Extracted headline if one was found",
  "language": "En",
  "image": "C:\\...\\ocea_media\\...jpg",
  "source": "AddisstandardEng",
  "postedAt": "2026-12-22T08:00:00+00:00",
  "scrapedAt": "2026-12-22T08:01:00+00:00"
}
```

`title` is an empty string when no reliable title was found.

---

### 3.2 Deterministic cleanup — `clean_text()`

Runs before any AI involvement. It does **not** use Gemini.

Order of operations:

1. Trim.
2. Remove `read more…` and everything after it.
3. Remove **Addis Standard links**:
   ```python
   ADDIS_STANDARD_LINK_RE = re.compile(
       r"(?:https?://)?(?:www\.)?addisstandard\.com/\S*",
       flags=re.IGNORECASE,
   )
   ```
   This removes `https://addisstandard.com/?p=62276` and any other path/query after `.com/`, with or without protocol/`www`.
4. Remove `***` and remaining `*`.
5. Remove `@mentions`.
6. Collapse whitespace.
7. Strip `Analysis:` / `Daily Brief:` **only when it starts the post** (not mid-text).
8. Language-specific handling:
   - **English:** remove `#` symbols; insert paragraph breaks.
   - **Amharic:** remove hashtags entirely; insert paragraph breaks.

#### Paragraph breaks

Old behavior: break every 2 sentences.

New behavior: break at the **first sentence end at or after a character threshold**.

```python
PARAGRAPH_MIN_CHARS = 200
```

- English sentence end: `.` followed by whitespace or end (so decimals/URLs are not split).
- Amharic sentence end: `።`.
- The break consumes following whitespace and inserts `\n\n`.
- No trailing blank paragraph is added at the end.

Change `PARAGRAPH_MIN_CHARS` at the top of `Scrapper.py` to tune paragraph length.

---

### 3.3 Title extraction — `extract_title()`

Also deterministic and runs before the AI. It returns a title already present in the post, or `""`.

Priority order:

1. **Section label prefix**
   - Post starts with `Analysis:` or `Daily Brief:` (case-insensitive).
   - Remove the prefix.
   - Use the rest of the **first line up to the newline** as the title.
   - If the post is single-line, use the first sentence after the prefix.

2. **Short first line**
   - First line length is between `TITLE_MIN_CHARS` and `TITLE_MAX_CHARS`.
   - More content follows after the newline.
   - Use the first line as the title.

3. **Short first sentence**
   - First sentence ends in `.`, `።`, `!`, or `?`.
   - Sentence length is ≤ `TITLE_MAX_CHARS`.
   - More content follows.
   - Use the first sentence as the title.

4. Otherwise return `""` so publishing can generate a headline.

Constants in `Scrapper.py`:

```python
TITLE_MIN_CHARS = 10
TITLE_MAX_CHARS = 100
```

Titles are cleaned with `_clean_title()`:

- removes Addis Standard links
- removes `read more…`
- removes `*`, `@mentions`, and `#` markers
- collapses whitespace
- strips trailing `.` and `።`

#### How the title becomes `summarizedText`

In `Process.py`:

```python
provided_title = str(getattr(prePost, "title", "") or "").strip()
if provided_title:
    summrization_text = provided_title
else:
    summrization_text = timed_stage(
        "summarization", article_id, summarization, content
    )
```

So:

- **title present** → used directly as Firestore `summarizedText`; no Groq headline call.
- **title absent** → Groq `summarization()` produces a headline (max 10 words).

Existing items scraped before this feature have no `title`, so they still use AI summarization.

---

### 3.4 Deterministic prefilter — `policy.prefilter()`

This stage only **classifies**, never edits text. It avoids spending Gemini calls on junk.

Checks:

- `min_chars` (`60`) and `max_chars` (`8000`)
- link-only posts
- posts with no real text (emoji-only)
- `drop_patterns` such as `follow us`, `join our channel`, `subscribe`, `read more`, `advertisement`, `sponsored`, `click here`

If any reason fires:

- AI editor is **not called**
- decision becomes `drop`
- reasons are stored like `prefilter:too_short(23<60)`

#### Duplicates

- Content is normalized and fingerprinted (`policy.fingerprint`).
- The worker reads `editor_audit.jsonl` for the last `duplicate_window_hours` (48h).
- If another item has the same fingerprint, the item is marked duplicate.
- The same item is excluded from matching itself.

---

### 3.5 AI editorial pass — `editor.py`

Runs only for new/changed items that pass prefilters.

The worker skips items that already have:

```text
editorInputHash == sha256(current content)
editorProcessedAt set
```

Gemini is called through `translator.generate_text()`:

- model: `GEMINI_MODEL` (default `gemini-4-hydrogen`)
- multi-key rotation via `GEMINI_API_KEY`, `GEMINI_API_KEYS`, `GEMINI_API_KEY_*`
- per-key cooldowns on quota/rate-limit errors
- retries on transient failures

The editor instruction is intentionally conservative:

- fix spacing, line breaks, punctuation, repeated words, obvious typos
- remove clear promos/boilerplate
- preserve all facts, names, numbers, dates, places, quotes, meaning
- keep the original language

Structured output fields:

| Field | Meaning |
|---|---|
| `editedText` | cleaned article text |
| `language` | `En` or `Amh` |
| `contentType` | `news_report`, `breaking_news`, `analysis`, `opinion`, `press_release`, `sports_result`, `job_listing`, `market_price`, `advertisement`, `promotion`, `channel_notice`, `greeting`, `link_only`, `other` |
| `category` | one of the Firestore categories |
| `importance` | 1, 2, or 3 |
| `isBreaking` | boolean |
| `isNews` | boolean |
| `newsworthiness` | 0–100 |
| `confidence` | 0.0–1.0 |
| `sensitive` | boolean |
| `incompleteText` | boolean |
| `requiresReview` | boolean |
| `factsChanged` | boolean |
| `reasons` | short reason strings |
| `editSummary` | short description of edits |

Worker behavior:

- On success: `item.content = editedText`, `originalContent` is preserved once, `language` may be updated.
- On failure: original content is kept, decision falls back to `review`, `editorProcessedAt` is cleared, and the item retries next cycle.
- Every successful analysis appends a line to `editor_audit.jsonl`.

---

### 3.6 Policy decision — `policy.decide()`

Decision order:

1. Prefilter reasons → `drop`
2. Duplicate → `drop`
3. Editor error → fallback (`review` by default)
4. Blocked content types → `drop`
5. Always-review content types → `review`
6. Score thresholds

Blocked content types:

```yaml
advertisement
promotion
channel_notice
greeting
link_only
```

Always review:

```yaml
job_listing
market_price
```

Thresholds:

```yaml
auto_publish:
  min_newsworthiness: 70
  min_confidence: 0.75
  require_is_news: true
review:
  min_newsworthiness: 45
drop_below_newsworthiness: 45
```

Review flags that prevent auto-publish:

- `requiresReview`
- `factsChanged`
- `incompleteText`
- `not isNews` (when `require_is_news` is true)
- low confidence

Deliberately **not** review triggers:

- sensitive topics
- breaking news

That is because the posts come from formal news sources. Both settings are configured in `policy.yaml` under `review_rules`.

Categories are **not** used for routing. They are still stored for Firestore.

---

### 3.7 Modes — review vs auto

The mode is read from `policy.yaml`:

```yaml
mode: review
```

`auto_worker.py` loads the policy **once at startup**. Restart the worker after editing `policy.yaml`.

| | `review` | `auto` |
|---|---|---|
| AI edit + classify | Yes | Yes |
| Items stay in `unprocessed.json` | Yes | Only `review` items stay |
| `publish` items | Appear in UI Queue; user publishes | Processed automatically |
| `drop` items | Stay in All Scraped with `AI: drop` | Moved to `dropped.json` |
| Max publishes per cycle | N/A (manual) | `max_auto_publishes_per_cycle` (5) |
| Process retry | N/A | After `retry_failed_process_after_seconds` (300s) |

Review mode is the safe observation mode. Switch to auto by changing:

```yaml
mode: auto
```

and restarting `auto_worker.py --loop`.

---

### 3.8 Publishing — `Process.py`

Inputs from the item:

- `content`
- `title`
- `language`
- `image`
- `source`
- `scrapedAt`
- `editorCategory`
- `editorImportance`
- `editorIsBreaking`

Steps:

1. Upload image to Supabase (`ETNewsImages`) if an image path exists.
2. Translate:
   - `Amh` → `textAm = content`, `textEn = Gemini`
   - `En` → `textEn = content`, `textAm = Gemini`
   - unknown → translate both, infer language
3. Title:
   - provided `title` → `summarizedText`
   - otherwise Groq `summarization()` (max 10 words)
4. Classification:
   - reuse `editorCategory` / `editorImportance` / `editorIsBreaking` when the category is valid
   - otherwise Groq `classify_post()`
5. Build `post_data` and save to Firestore.
6. Delete the local image after success.

Firestore `posts` document fields:

```text
summarizedText
headerImage
originalText
originalLanguage
textAm
textEn
category
importance
isBreaking
channelSource
sourceKey
postedAt
scrapedAt
views
read
published
postId
```

#### Idempotency

`firebase_client.save_post()`:

```text
sourceKey = "{source}:{message_id}"
doc_id    = sha256(sourceKey)
```

- If the document already exists, it returns the existing ID and does **not** create a duplicate.
- `postId` is stored on the document.
- Breaking-news notification runs only when a new document is saved.
- If `sourceKey` is missing (older items), a random document is created.

This protects against duplicate publishing when a process retries.

---

## 4. Worker runtime — `auto_worker.py --loop`

Each cycle:

1. Scrape new Telegram messages (unless `--skip-scrape`).
2. Read `unprocessed.json`.
3. Load recent audit fingerprints.
4. Run the AI editorial pass for new/changed items (max `max_items_per_cycle`, default 10).
5. Apply mode-dependent actions.
6. Write `unprocessed.json` if anything changed.
7. Write `auto_worker_status.json`.
8. Sleep for `interval_seconds` (default 600s).

### Locking

- Uses `auto_worker.lock` containing the PID.
- If another worker is running, the new one exits.
- Remove the lock only if you are sure no worker is running.

### Runtime files

| File | Purpose |
|---|---|
| `unprocessed.json` | All scraped items + editor metadata |
| `dropped.json` | Items dropped in auto mode |
| `editor_audit.jsonl` | One JSON line per successful AI analysis and decision |
| `auto_worker_status.json` | Status consumed by `GET /auto/status` |
| `auto_worker.lock` | Prevents overlapping workers |
| `lastScraped.json` | Last Telegram message ID per channel |

### Status shape

```json
{
  "updatedAt": "...",
  "running": true,
  "pid": 10744,
  "mode": "review",
  "lastCycle": {
    "startedAt": "...",
    "finishedAt": "...",
    "mode": "review",
    "scraped": true,
    "scrapeError": null,
    "analyzed": 1,
    "decisions": { "publish": 1, "review": 0, "drop": 0 },
    "published": 0,
    "dropped": 0,
    "publishedIds": [],
    "errors": [],
    "remaining": 18
  }
}
```

### Audit entry shape

```json
{
  "time": "...",
  "time_epoch": 1766400000.0,
  "source": "AddisstandardEng",
  "id": 62276,
  "mode": "review",
  "decision": "publish",
  "reasons": ["auto_publish(score=85,confidence=0.90)"],
  "score": 85,
  "confidence": 0.9,
  "contentType": "news_report",
  "category": "Politics",
  "factsChanged": false,
  "fingerprint": "...",
  "preview": "Original text preview...",
  "editedPreview": "Edited text preview..."
}
```

---

## 5. `unprocessed.json` field reference

| Field | Written by | Meaning |
|---|---|---|
| `id` | scraper | Telegram message ID |
| `content` | scraper / editor | current text (AI-edited when available) |
| `title` | scraper | deterministic title, or `""` |
| `language` | scraper / editor | `En` or `Amh` |
| `image` | scraper | local image path |
| `source` | scraper | Telegram channel username |
| `postedAt` | scraper | original post time |
| `scrapedAt` | scraper | scrape time |
| `originalContent` | worker | first pre-AI content |
| `editorOriginalHash` | worker | hash of original content |
| `editorInputHash` | worker / edit API | hash used to skip unchanged items |
| `editorDecision` | worker / queue API | `publish`, `review`, `drop` |
| `editorReasons` | worker | reason strings |
| `editorScore` | worker | newsworthiness 0–100 |
| `editorConfidence` | worker | 0.0–1.0 |
| `editorContentType` | worker | content type |
| `editorCategory` | worker | Firestore category |
| `editorImportance` | worker | 1–3 |
| `editorIsBreaking` | worker | boolean |
| `editorSummary` | worker | edit summary |
| `editorProcessedAt` | worker | successful AI pass time |
| `editorMode` | worker | mode at analysis time |
| `editorModel` | worker | model name |
| `editorError` | worker | last editor error, if any |
| `editorLastErrorAt` | worker | last editor failure time |
| `manualOverride` | queue API | set when a user changes the decision |
| `queueUpdatedAt` | queue API | last queue decision change |
| `manualEditedAt` | edit API | last manual content edit |
| `processAttempts` | worker | failed auto-publish count |
| `lastProcessAttemptAt` | worker | last publish attempt |
| `lastProcessError` | worker | last publish error |

---

## 6. File map

| File | Responsibility |
|---|---|
| `ScraperScript/Scrapper.py` | Telegram scraping, deterministic cleanup, title extraction, language detection |
| `ScraperScript/policy.yaml` | Human-editable mode, prefilters, thresholds, limits |
| `ScraperScript/policy.py` | Policy loading, prefilter, fingerprints, decision engine |
| `ScraperScript/editor.py` | Gemini editorial pass and structured result normalization |
| `ScraperScript/auto_worker.py` | Autonomous scrape → edit → decide → publish loop, audit, status, lock |
| `ScraperScript/Process.py` | Translation, title fallback, classification, Firestore payload |
| `ScraperScript/translator.py` | Gemini client, key rotation, cooldowns, translate helpers |
| `ScraperScript/groq_client.py` | Groq headline generation and fallback classification |
| `ScraperScript/firebase_client.py` | Firestore reads and idempotent publish |
| `ScraperScript/main.py` | FastAPI endpoints used by the dashboard |
| `ScraperScript/backfill_translations.py` | Separate utility for backfilling translations on older posts |
| `Interface/src/pages/Dashboard.jsx` | Three-column dashboard, polling, actions |
| `Interface/src/components/UnprocessedCard.jsx` | All Scraped card |
| `Interface/src/components/QueueCard.jsx` | AI Queue card |
| `Interface/src/components/ProcessedCard.jsx` | Published card |
| `Interface/src/components/OpenPanel.jsx` | Edit modal for scraped/queued items |
| `Interface/src/components/ProcessedPanel.jsx` | Published item detail + category editing |
| `Interface/src/services/api.js` | API client |

---

## 7. Backend API

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/health` | health check |
| `PUT` | `/startScrapping` | run one scrape |
| `GET` | `/getUnprocessed` | all scraped items with editor metadata |
| `PUT` | `/editUnprocessed` | save manual edits; updates `editorInputHash` + `manualEditedAt` |
| `PUT` | `/queue/decision` | set `publish` / `review` / `drop`, sets `manualOverride` |
| `DELETE` | `/clearUnprocessed` | clear `unprocessed.json` |
| `POST` | `/process` | publish a list of items |
| `GET` | `/getProcessed` | today’s Firestore posts |
| `GET` | `/auto/status` | worker status file |
| `PUT` | `/updateProcessedCategory/{post_id}` | change a published post’s category |

---

## 8. Dashboard behavior

Three columns:

| Column | Source | Contents |
|---|---|---|
| **All Scraped** | `GET /getUnprocessed` | every item **except** `editorDecision === "publish"` |
| **Queue** | derived from the same list | items with `editorDecision === "publish"`, sorted by AI score then newest |
| **Published** | `GET /getProcessed` | today’s Firestore posts |

### All Scraped

- Filter chips: **All / New / Review / Dropped**.
- `New` means no review/drop decision yet.
- Card shows AI decision, score, content type, and `AI edited` when the text changed.
- **Publish** publishes that single item immediately (with confirmation). This is the manual override for review/drop items.
- **Edit** opens `OpenPanel`.

### Queue

- Represents AI-approved, already-edited items.
- Shows `AI ready`, score, confidence, content type, `AI edited`, and editor summary.
- **Publish** publishes one item.
- **Publish All** publishes the whole queue.
- **Send back** calls `/queue/decision` with `review`, returns the item to All Scraped, and marks `manualOverride`.
- **Edit** opens the panel.

### Published

- EN/AM toggle.
- **Open Article** opens `ProcessedPanel`.
- Category can be changed after publishing.

### Refresh behavior

- Manual **Refresh** button.
- Automatic polling every **30 seconds** while the tab is visible.
- Worker status pill shows `running/idle` and `review/auto`.
- This is necessary because `auto_worker.py` edits `unprocessed.json` directly; the UI must re-fetch to see new AI decisions.

### React keys

Unprocessed items use `source::id`; published items fall back to `postId`/`sourceKey`. This avoids collisions when different Telegram channels reuse the same message ID.

---

## 9. Configuration

### `policy.yaml` (current defaults)

```yaml
version: 1
mode: review

prefilters:
  min_chars: 60
  max_chars: 8000
  drop_if_only_links: true
  drop_if_only_emoji: true
  duplicate_window_hours: 48
  drop_patterns:
    - "follow us"
    - "join our channel"
    - "join channel"
    - "subscribe"
    - "read more"
    - "advertisement"
    - "sponsored"
    - "click here"

blocked_content_types:
  - advertisement
  - promotion
  - channel_notice
  - greeting
  - link_only

always_review_content_types:
  - job_listing
  - market_price

thresholds:
  auto_publish:
    min_newsworthiness: 70
    min_confidence: 0.75
    require_is_news: true
  review:
    min_newsworthiness: 45
  drop_below_newsworthiness: 45

review_rules:
  sensitive: false
  requires_review_flag: true
  facts_changed: true
  incomplete_text: true

fallback:
  on_gemini_error: review

limits:
  max_items_per_cycle: 10
  max_auto_publishes_per_cycle: 5
  retry_failed_process_after_seconds: 300

worker:
  interval_seconds: 600
```

### Environment variables

| Variable | Used by |
|---|---|
| `TELEGRAM_API_ID` | Telethon |
| `TELEGRAM_API_HASH` | Telethon |
| `TELEGRAM_PHONE` | Telethon |
| `SESSION_STRING` | Telethon |
| `GEMINI_API_KEY` | translation + AI editor |
| `GEMINI_API_KEYS` | comma/space-separated Gemini keys |
| `GEMINI_API_KEY_*` | additional numbered Gemini keys |
| `GEMINI_MODEL` | Gemini model override (default `gemini-4-hydrogen`) |
| `GROQ_API_KEY` | headline fallback + classification fallback |
| `GROQ_MODEL` | Groq model override (default `openai/gpt-oss-120b`) |
| `SUPABASE_URL` | image upload |
| `SUPABASE_KEY` | image upload |
| `FIREBASE_CREDENTIALS_PATH` | Firebase service account JSON |

Keys are loaded from `ScraperScript/.env` and then the process environment.

---

## 10. Running the system

### Install

```powershell
cd ScraperScript
pip install -r requirements.txt
```

### Run the API

```powershell
cd ScraperScript
uvicorn main:app --reload --port 8000
```

### Run the worker

```powershell
cd ScraperScript
python auto_worker.py --loop
```

Other useful commands:

```powershell
# one cycle only
python auto_worker.py

# edit existing unprocessed items without scraping
python auto_worker.py --skip-scrape

# custom interval (seconds)
python auto_worker.py --loop --interval 300

# custom policy file
python auto_worker.py --loop --policy policy.yaml
```

### Run the dashboard

```powershell
cd Interface
npm install
npm run dev
```

The API base URL is currently hard-coded in `Interface/src/services/api.js`:

```js
const BASE_URL = "http://127.0.0.1:8000";
```

### Switching to auto mode

1. Edit `ScraperScript/policy.yaml`:
   ```yaml
   mode: auto
   ```
2. Restart `python auto_worker.py --loop` (policy is loaded once at startup).
3. Watch `GET /auto/status` and the dashboard for a few cycles.

---

## 11. Operating procedures

### Daily review-mode workflow

1. Worker scrapes and AI-edits new posts.
2. Open the dashboard (it refreshes every 30s).
3. **All Scraped** shows new/review/dropped items.
4. **Queue** shows AI-publish candidates.
5. Review text in Queue cards; edit if needed.
6. Click **Publish All**, or publish individual items.
7. Use **Send back** if an item should not be published yet.
8. **Published** confirms what is live in Firestore.

### Manual override

- Publishing an item from **All Scraped** publishes it regardless of AI decision.
- **Send back** changes the decision to `review` and sets `manualOverride: true`.

### Manual edit

`/editUnprocessed` updates the content and sets:

- `editorInputHash` = hash of the new content
- `manualEditedAt` = current time

This prevents the worker from overwriting the manual edit with an older AI result. The item keeps its current `editorDecision`.

---

## 12. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Queue is empty | No items reached `publish` threshold, or worker has not run | Check `GET /auto/status`, run one worker cycle, inspect `editor_audit.jsonl` |
| Worker says “idle” | Status file missing/stale, or worker stopped | Start `auto_worker.py --loop`; check `auto_worker_status.json` |
| Worker exits immediately | `auto_worker.lock` exists | Confirm no worker is running, then delete the lock |
| AI edits never appear | Policy changed but worker not restarted | Restart the worker |
| Items stay `New` | Prefilter/editor not reached, or max items per cycle reached | Check `auto_worker_status.json` and audit log |
| Gemini errors | Missing keys, quota, or cooldown | Check `.env`, key rotation logs, wait for cooldown |
| Duplicate publishes | Older items without `sourceKey` | Idempotency only works when `sourceKey` is present |
| Title is wrong | Heuristic picked a short opening line | Tune `TITLE_MIN_CHARS` / `TITLE_MAX_CHARS` in `Scrapper.py` |
| Paragraphs too short/long | Character threshold | Tune `PARAGRAPH_MIN_CHARS` in `Scrapper.py` |
| Published list empty | `postedAt` is before today (UTC) | `getTodaysPosts()` only returns today’s posts |

---

## 13. Validation performed

- `python -m py_compile` on:
  - `Scrapper.py`
  - `Process.py`
  - `main.py`
  - `auto_worker.py`
  - `editor.py`
  - `policy.py`
  - `firebase_client.py`
  - `translator.py`
- `npm run build` in `Interface/`.
- Title extraction tested against:
  - `Analysis:` prefix
  - `Daily Brief:` prefix
  - short first line + body
  - short first sentence + body
  - long first sentence (no title)
  - single-sentence post (no title)
  - Amharic `።` sentence boundary
- Deterministic cleanup tested for Addis Standard link removal and label handling.

No live end-to-end publish was run during development because it would call Telegram, Gemini, Supabase, and Firestore and modify production data.

---

## 14. Known caveats

- **Policy is loaded once.** Restart the worker after editing `policy.yaml`.
- **Worker write window.** The worker reads `unprocessed.json` at the start of a cycle and writes it at the end. A manual edit or queue change made during that window can be overwritten by the cycle’s write. Avoid editing while a cycle is actively processing.
- **Existing items lack `title`.** Only newly scraped items get deterministic titles; older items still use AI headline generation.
- **Review mode keeps drops.** `drop` items remain in `unprocessed.json` and appear in All Scraped under the Dropped filter until auto mode moves them.
- **Title heuristics are heuristics.** Tune `TITLE_MIN_CHARS` / `TITLE_MAX_CHARS` if short opening sentences are being mistaken for titles.
- **`summarizedText` language.** It uses the extracted title as-is (original language) or the Groq headline when no title exists.
- **`backfill_translations.py`** is a separate utility and should be tested independently before running against production Firestore.

---

## 15. Quick mental model

```text
Scrapper cleans and extracts a title.
Worker decides what the post is and whether it is worth publishing.
policy.yaml decides the mode and thresholds.
The Queue is the AI-approved subset, not a manual staging list.
Process publishes once per sourceKey.
The dashboard is a live view of the worker's output.
```
