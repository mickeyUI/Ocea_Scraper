# Auto Worker

`auto_worker.py` is the orchestration worker for the scraping and publishing pipeline. It coordinates Telegram scraping, editorial analysis, policy decisions, publishing, retries, and worker status/audit records.

## How to start the auto worker

### 1. Prerequisites

From the repository root, install the Python dependencies (skip if already installed):

```powershell
cd ScraperScript
pip install -r requirements.txt
```

Make sure `ScraperScript/.env` is configured before starting the worker:

- **Telegram scraping:** `TELEGRAM_API_ID`, `TELEGRAM_API_HASH`, `TELEGRAM_PHONE`, `SESSION_STRING`
- **Editorial pass / classification (Groq):** `GROQ_API_KEY` (or `GROQ_API_KEYS` / `GROQ_API_KEY_*`)
- **Translations:** `OPENROUTER_API_KEY` (default provider, `google/gemma-4-31b-it`); `GEMINI_API_KEY` is optional and used as fallback
- **Storage:** `FIREBASE_CREDENTIALS_PATH`, `SUPABASE_URL`, `SUPABASE_KEY`

The worker reads `ScraperScript/policy.yaml` by default. Note that `mode: review` (the default in `policy.yaml`) analyzes and records decisions without auto-publishing; set `mode: auto` to let the worker publish/drop automatically.

### 2. Start the worker

Run the worker from `ScraperScript/` in a dedicated terminal:

```powershell
cd ScraperScript
python auto_worker.py --loop
```

The script changes its own working directory to `ScraperScript/`, so running it from the repository root works too:

```powershell
python ScraperScript\auto_worker.py --loop
```

Expected startup output:

```text
[start] loop mode=review interval=600s policy=policy.yaml
```

### 3. Verify it is running

- The terminal prints cycle output and `[wait] sleeping <interval>s` between cycles.
- `ScraperScript/auto_worker_status.json` is updated after each cycle (`running`, `pid`, `lastCycle`).
- If the API is running (`uvicorn main:app --reload --port 8000` in `ScraperScript/`), check `GET /auto/status` or the dashboard.

### 4. Stop the worker

Press `Ctrl+C` in the worker terminal. The worker releases `ScraperScript/auto_worker.lock` on shutdown. If a previous run crashed and left the lock behind, delete `ScraperScript/auto_worker.lock` **only after confirming no worker process is still running**.

### Command-line options

| Command | Behavior |
|---|---|
| `python auto_worker.py` | Run one cycle and exit |
| `python auto_worker.py --loop` | Run continuously, sleeping for the policy interval (default `600`s) between cycles |
| `python auto_worker.py --loop --interval 300` | Loop with a custom interval in seconds |
| `python auto_worker.py --skip-scrape` | Analyze/process existing items in `unprocessed.json` without calling Telegram |
| `python auto_worker.py --loop --policy path\to\policy.yaml` | Use a custom policy file |

The policy file is loaded once at startup — restart the worker after editing `policy.yaml`.

## High-level flow

```mermaid
flowchart TD
    A["Start auto_worker"] --> B["Load policy"]
    B --> C["Acquire worker lock"]
    C --> D{"Single cycle or loop?"}

    D -->|Single cycle| E["Run one cycle"]
    D -->|Loop| F["Run cycles on interval"]

    E --> G["Optional scrape"]
    F --> G

    G["Scrape Telegram sources<br/>unless --skip-scrape"] --> H["Read unprocessed.json"]
    H --> I["Stage 1: Editorial analysis"]

    I --> J{"Already analyzed and unchanged?"}
    J -->|Yes| K["Skip item"]
    J -->|No| L{"Prefilter rule matches?"}

    L -->|Yes| M["Use fallback result"]
    L -->|No| N["Call AI editor"]
    N --> O["Check recent duplicates"]
    M --> O

    O --> P["Apply policy: publish / review / drop"]
    P --> Q["Save editorial fields and audit entry"]
    Q --> R{"Policy mode = auto?"}

    R -->|No - review| S["Keep items for human review"]
    R -->|Yes| T{"Decision?"}

    T -->|Drop| U["Move item to dropped.json"]
    T -->|Publish| V["Call Process"]
    T -->|Review| W["Keep item in unprocessed.json"]

    V --> X{"Process succeeded?"}
    X -->|Yes| Y["Remove item from queue"]
    X -->|No| Z["Increment attempts; retry later"]

    U --> AA["Update unprocessed.json"]
    W --> AA
    Z --> AA
    Y --> AA
    S --> AA
    AA --> AB["Write worker status"]
    AB --> AC{"Loop?"}
    AC -->|Yes| AD["Wait interval, then next cycle"]
    AC -->|No| AE["Exit"]
```

## Startup and lock

The worker:

- Loads environment variables and the policy file.
- Changes the working directory to `ScraperScript`.
- Determines whether to run one cycle or continuously.
- Uses a lock file to prevent two workers from running simultaneously.

The lock and entry-point logic are in `main_async()` in `ScraperScript/auto_worker.py`.

## Scraping

Unless `--skip-scrape` is supplied, each cycle calls `scraper()` from `Scrapper.py`.

The scraper:

- Reads configured Telegram channels.
- Checks what was last scraped.
- Adds new text and optional media to `unprocessed.json`.
- Updates its last-scraped positions.

Scrape failures are recorded in cycle statistics and reported through Telegram when possible.

## Stage 1: Editorial analysis

For each item in `unprocessed.json`, the worker:

1. Skips empty items or duplicate entries in the same cycle.
2. Skips items already analyzed successfully for the same content and editor schema.
3. Applies fast prefilters, such as length, link-only, emoji-only, or configured patterns.
4. Calls the AI editor for items that pass prefilters.
5. Checks for recently seen duplicate content using fingerprints.
6. Applies the policy to produce `publish`, `review`, or `drop`.
7. Stores editor scores, classifications, reasons, and timestamps on the item.
8. Writes an audit entry.

If AI editing fails, the item is not marked as successfully processed so it can be retried on a later cycle. This stage is implemented in `run_cycle()` in `ScraperScript/auto_worker.py`.

## Stage 2: Dispatching

Stage 2 only performs queue actions when the policy mode is `auto`.

- **Drop:** moves the item to `dropped.json` and removes it from `unprocessed.json`.
- **Publish:** sends the item to `Process()`, subject to publish-count limits and retry cooldown.
- **Successful publish:** removes the item from `unprocessed.json`.
- **Failed publish:** leaves it queued and records attempts/error time for retrying.
- **Review:** leaves the item for human/manual handling.

In `review` mode, Stage 2 does not automatically drop or publish items. Editorial decisions are recorded, but items remain for later review.

## Publishing

`Process()` performs the publishing pipeline:

- Uploads the image, if present.
- Produces or uses a title.
- Creates Amharic/English versions as needed.
- Applies the editor's category, importance, and breaking-news classification or falls back to classification logic.
- Builds the final post record.
- Saves it to Firebase/storage.
- Removes the temporary downloaded image on success.

## Operating modes

- **Single-cycle mode:** run once and exit.
- **Loop mode:** run continuously, write status after each cycle, and sleep for the configured interval.
- **Review mode:** analyze and record decisions but do not automatically dispatch.
- **Auto mode:** also apply drop/publish actions automatically.

## Policy-controlled limits

The policy controls:

- Maximum items analyzed per cycle.
- Maximum automatic publications per cycle.
- Retry cooldown.
- Duplicate detection window.
- Worker interval.
- Editorial thresholds and mode.

## State and output files

The worker maintains:

- `unprocessed.json`: items still in the queue.
- `dropped.json`: dropped items.
- `editor_audit.jsonl`: analysis/audit history.
- `auto_worker_status.json`: latest cycle status.
- `auto_worker.lock`: active-worker guard.

At a high level, `auto_worker` is:

**Scrape Telegram -> normalize/filter/analyze -> decide according to policy -> in auto mode publish or drop -> retry failures -> update state/status**.
