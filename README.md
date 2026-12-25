# Ocea Scraper

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![Vite](https://img.shields.io/badge/Vite-8-646CFF?logo=vite&logoColor=white)
![TailwindCSS](https://img.shields.io/badge/Tailwind_CSS-4-06B6D4?logo=tailwindcss&logoColor=white)

A Telegram channel scraper and AI-assisted news curation platform with a minimalist React dashboard for reviewing, editing, categorizing, and publishing posts to your backend.

---

## Features

- **Telegram Scraping** — Fetches new posts from configured Telegram channels using `Telethon` (`ScraperScript/Scrapper.py`).
- **AI Processing & Translation** — Uses **Google Gemini** (`google-genai`) and **Groq** (`groq`) with language detection (`langdetect`) to analyze, edit, categorize, and translate scraped content.
- **Policy-Driven Scoring** — Configurable `ScraperScript/policy.yaml` rules supporting `review` and `auto` modes, Ethiopia-first relevance scoring, prefilters (min/max length, link-only/emoji-only drops, duplicate window), and retry/backoff limits.
- **Autonomous Worker** — Background worker (`auto_worker.py`) with lock-file protection and status tracking (`auto_worker_status.json`).
- **Review Dashboard** — Clean React 19 + Tailwind CSS v4 interface (`Interface/`) with unprocessed, queue, and processed panels to review, approve, drop, and recategorize posts.
- **Backend Sync & Notifications** — Integrates with **Firebase Admin** and **Supabase** for storing published posts and sends Telegram crash/status reports.

---

## Project Structure

```text
Ocea_Scraper/
├── Interface/                      # React + Vite + Tailwind CSS v4 dashboard
│   ├── src/
│   │   ├── components/             # OpenPanel, QueueCard, ProcessedCard, UnprocessedCard, ProcessedPanel
│   │   ├── pages/Dashboard.jsx     # Main curation dashboard
│   │   └── services/api.js         # API client for FastAPI backend
│   └── package.json
├── ScraperScript/                  # Python scraper, AI pipeline, and FastAPI server
│   ├── main.py                     # FastAPI endpoints (/health, /startScrapping, queue/category APIs)
│   ├── Scrapper.py                 # Telethon Telegram scraper
│   ├── Process.py                  # Content processing pipeline
│   ├── editor.py                   # AI editor workflow and audit logging
│   ├── auto_worker.py              # Scheduled autonomous worker
│   ├── translator.py               # Translation helpers + backfill_translations.py
│   ├── policy.py / policy.yaml     # Configurable scoring & filtering rules
│   ├── firebase_client.py          # Firebase Admin integration
│   ├── groq_client.py              # Groq API client
│   ├── notification.py             # Telegram notifications
│   ├── get_session.py              # Telethon session generator
│   └── requirements.txt
└── docs/
    ├── AUTONOMOUS_PIPELINE.md
    ├── LLM_USAGE.md
    └── autoworker.md
```

---

## Tech Stack

| Layer | Technologies |
|---|---|
| **Backend & API** | Python, FastAPI, Pydantic, AnyIO |
| **Scraping** | Telethon, `langdetect` |
| **AI / LLM** | Google Gemini (`google-genai`), Groq |
| **Storage & Alerts** | Firebase Admin, Supabase, JSON queues, Telegram alerts |
| **Frontend** | React 19, Vite 8, Tailwind CSS v4, Framer Motion, Lucide Icons, Sonner |

---

## Getting Started

### Prerequisites

- Python 3.11+
- Node.js 20+ and npm
- Telegram API credentials (for `Telethon`)
- API keys for Google Gemini / Groq, and credentials for Firebase / Supabase (as configured in your `.env`)

### 1. Clone the repository

```bash
git clone https://github.com/mickeyUI/Ocea_Scraper.git
cd Ocea_Scraper
```

### 2. Run the backend (`ScraperScript/`)

```bash
cd ScraperScript
python -m venv .venv

# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

Configure your environment variables in `.env` (using `python-dotenv`), generate a Telethon session if needed:

```bash
python get_session.py
```

Start the FastAPI server:

```bash
fastapi dev main.py
```

### 3. Run the frontend (`Interface/`)

In a separate terminal:

```bash
cd Interface
npm install
npm run dev
```

Available frontend scripts:

| Command | Description |
|---|---|
| `npm run dev` | Start the Vite development server |
| `npm run build` | Build the production bundle |
| `npm run lint` | Lint source files with ESLint |
| `npm run preview` | Preview the production build locally |

---

## Configuration

Filtering, scoring thresholds, and worker intervals live in [`ScraperScript/policy.yaml`](ScraperScript/policy.yaml):

- `mode`: `review` (analyze/tag only) or `auto` (auto-publish / auto-drop based on thresholds)
- `prefilters`: minimum/maximum character counts, duplicate window, dropped patterns
- `scoring.ethiopia_relevance`: relevance scoring and exceptional non-Ethiopia thresholds
- `limits`: cycle caps, retries, and exponential backoff for editor failures
- `worker.interval_seconds`: polling interval for `auto_worker.py`

---

## Documentation

- [`docs/AUTONOMOUS_PIPELINE.md`](docs/AUTONOMOUS_PIPELINE.md) — Autonomous pipeline overview
- [`docs/LLM_USAGE.md`](docs/LLM_USAGE.md) — LLM usage and provider details
- [`docs/autoworker.md`](docs/autoworker.md) — Background worker setup and operation

---

## License

License not yet specified.
