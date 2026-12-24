import argparse
import json
import os
import random
import sys
import time
from datetime import datetime, timezone
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import types
from google.api_core.exceptions import DeadlineExceeded
import firebase_admin
from firebase_admin import credentials, firestore

script_dir = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(script_dir, ".env"))
MODEL_ID = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen")
REQUEST_TIMEOUT_MS = max(10_000, int(os.getenv("GEMINI_TIMEOUT_MS", "600000")))
REQUEST_TIMEOUT_SECONDS = REQUEST_TIMEOUT_MS / 1000.0
TRANSLATION_THINKING_LEVEL = os.getenv("GEMINI_TRANSLATION_THINKING_LEVEL", "low")
DEFAULT_PROGRESS_FILE = "translation_progress.json"
POSTS_COLLECTION = "posts"


class QuotaExhaustedError(RuntimeError):
    """Raised when Gemini quota/rate limit is exhausted and the run should stop."""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_progress(path: str) -> dict[str, Any]:
    if not os.path.exists(path):
        return {
            "processed_ids": [],
            "last_successful_id": None,
            "updated_at": None,
            "stats": {"processed": 0, "skipped": 0, "failed": 0},
        }
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        data = {}
    data.setdefault("processed_ids", [])
    data.setdefault("last_successful_id", None)
    data.setdefault("updated_at", None)
    data.setdefault("stats", {"processed": 0, "skipped": 0, "failed": 0})
    # de-dupe while preserving order
    if isinstance(data["processed_ids"], list):
        seen = set()
        deduped = []
        for item in data["processed_ids"]:
            if isinstance(item, str) and item not in seen:
                seen.add(item)
                deduped.append(item)
        data["processed_ids"] = deduped
    else:
        data["processed_ids"] = []
    return data


def save_progress(path: str, progress: dict[str, Any]) -> None:
    progress["updated_at"] = utc_now_iso()
    tmp_path = f"{path}.tmp"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(progress, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def is_quota_error(exc: Exception) -> bool:
    """Return True for Gemini quota/rate/token exhaustion errors."""
    if isinstance(exc, QuotaExhaustedError):
        return True

    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        name = cur.__class__.__name__.lower()
        msg = str(cur).lower()
        status = getattr(cur, "code", None) or getattr(cur, "status_code", None)

        # HTTP status codes / gRPC-like codes
        if status in (429, "429", "RESOURCE_EXHAUSTED"):
            return True
        if isinstance(status, str) and status.lower() in {"resource_exhausted", "too_many_requests"}:
            return True

        if any(marker in name for marker in ["resourceexhausted", "ratelimit", "toomanyrequests", "quota"]):
            return True

        quota_markers = [
            "resource exhausted",
            "resource_exhausted",
            "rate limit",
            "ratelimit",
            "too many requests",
            "quota exceeded",
            "quota exhausted",
            "insufficient_quota",
            "insufficient quota",
            "token quota",
            "tokens per minute",
            "requests per minute",
            "out of tokens",
            "exceeded your current quota",
        ]
        if any(marker in msg for marker in quota_markers):
            return True

        # Some SDK errors expose response/json payloads.
        resp = getattr(cur, "response", None)
        if resp is not None:
            resp_code = getattr(resp, "status_code", None)
            if resp_code == 429:
                return True
            try:
                resp_text = str(getattr(resp, "text", "") or "").lower()
                if any(marker in resp_text for marker in ["resource_exhausted", "quota", "rate limit", "too many requests"]):
                    return True
            except Exception:
                pass

        cur = cur.__cause__ or cur.__context__

    return False


def get_genai_client() -> genai.Client:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise EnvironmentError("Missing GEMINI_API_KEY environment variable")
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=REQUEST_TIMEOUT_MS,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )


def init_firestore():
    if not firebase_admin._apps:
        cred_path = os.getenv("FIREBASE_CREDENTIALS_PATH")
        if not cred_path:
            raise EnvironmentError("Missing FIREBASE_CREDENTIALS_PATH environment variable")
        # Resolve relative paths from script directory for convenience.
        if not os.path.isabs(cred_path):
            script_dir = os.path.dirname(os.path.abspath(__file__))
            candidate = os.path.join(script_dir, cred_path)
            if os.path.exists(candidate):
                cred_path = candidate
        cred = credentials.Certificate(cred_path)
        firebase_admin.initialize_app(cred)
    return firestore.client()


def safe_text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def detect_language(text: str) -> str:
    # Simple local heuristic to avoid extra API calls.
    eth_count = sum(1 for ch in text if "\u1200" <= ch <= "\u137F")
    latin_count = sum(1 for ch in text if ("A" <= ch <= "Z") or ("a" <= ch <= "z"))
    if eth_count > 0 and eth_count >= latin_count:
        return "Amh"
    return "En"


def extract_usage(interaction: Any) -> dict[str, Any] | None:
    usage = getattr(interaction, "usage", None)
    if usage is None:
        return None

    result: dict[str, Any] = {}
    for key in [
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "prompt_token_count",
        "candidates_token_count",
        "total_token_count",
    ]:
        val = getattr(usage, key, None)
        if val is not None:
            result[key] = val

    if result:
        return result

    # Try dict-like usage payloads
    if isinstance(usage, dict):
        return usage

    try:
        raw = usage.__dict__
        if isinstance(raw, dict) and raw:
            return {k: v for k, v in raw.items() if not k.startswith("_")}
    except Exception:
        pass
    return None


def _call_gemini_with_retry(
    client: genai.Client,
    *,
    system_instruction: str,
    user_text: str,
    max_retries: int = 4,
    timeout: float = REQUEST_TIMEOUT_SECONDS,
) -> Any:
    last_exc: Exception | None = None
    for attempt in range(1, max_retries + 1):
        try:
            return client.interactions.create(
                model=MODEL_ID,
                system_instruction=system_instruction,
                input=user_text,
                generation_config={"thinking_level": TRANSLATION_THINKING_LEVEL},
                timeout=timeout,
            )
        except Exception as e:
            last_exc = e
            if is_quota_error(e):
                raise QuotaExhaustedError(str(e)) from e

            status = getattr(e, "code", None) or getattr(e, "status_code", None)
            msg = str(e).lower()
            transient = (
                status in {500, 502, 503, 504, "500", "502", "503", "504"}
                or "timeout" in msg
                or "temporarily unavailable" in msg
                or "connection" in msg
                or "internal" in msg
                or "deadline exceeded" in msg
                or "unavailable" in msg
            )
            if transient and attempt < max_retries:
                sleep_s = min((2 ** attempt) + random.random(), 20)
                print(f"  [retry] transient error (attempt {attempt}/{max_retries}): {e}. sleeping {sleep_s:.1f}s")
                time.sleep(sleep_s)
                continue
            raise

    if last_exc:
        raise last_exc
    raise RuntimeError("Gemini call failed without exception")


def translate_text(
    client: genai.Client,
    text: str,
    target_lang: str,
    timeout: float = REQUEST_TIMEOUT_SECONDS,
) -> tuple[str, dict[str, Any] | None]:
    text = safe_text(text)
    if not text:
        return "", None

    if target_lang == "En":
        system_instruction = (
            "You are a professional translator. Translate the following Amharic news text to English. "
            "Preserve meaning and formatting. Return only the translated text."
        )
    elif target_lang == "Amh":
        system_instruction = (
            "You are a professional translator. Translate the following English news text to Amharic. "
            "Preserve meaning and formatting. Return only the translated text."
        )
    else:
        raise ValueError(f"Unsupported target language: {target_lang}")

    interaction = _call_gemini_with_retry(
        client,
        system_instruction=system_instruction,
        user_text=text,
        timeout=timeout,
    )
    translated = safe_text(getattr(interaction, "output_text", None))
    usage = extract_usage(interaction)
    if not translated:
        raise RuntimeError("Gemini returned empty translation")
    return translated, usage


def pick_source_text(data: dict[str, Any], lang_hint: str = "") -> str:
    # Prefer explicit originalText, then language-specific field, then fallbacks.
    original = safe_text(data.get("originalText"))
    if original:
        return original

    if lang_hint == "Amh":
        return safe_text(data.get("textAm")) or safe_text(data.get("textEn"))
    if lang_hint == "En":
        return safe_text(data.get("textEn")) or safe_text(data.get("textAm"))

    return safe_text(data.get("textAm")) or safe_text(data.get("textEn"))


def determine_language(data: dict[str, Any], source_text: str) -> str:
    lang = safe_text(data.get("originalLanguage"))
    if lang in {"Amh", "En"}:
        return lang
    return detect_language(source_text)


def has_required_firestore_fields(data: dict[str, Any]) -> bool:
    # We still process docs missing some fields (as requested: translate all), but skip empty docs.
    return bool(pick_source_text(data, safe_text(data.get("originalLanguage"))))


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill/retranslate Firestore posts using Gemini.")
    parser.add_argument("--progress-file", default=DEFAULT_PROGRESS_FILE, help="Path to progress JSON file.")
    parser.add_argument("--limit", type=int, default=0, help="Optional max number of posts to process this run (0 = no limit).")
    parser.add_argument(
        "--start-after",
        default="",
        help="Optional Firestore document ID to start after (overrides saved last_successful_id for this run only).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Translate but do not write Firestore/progress file.")
    parser.add_argument(
        "--collection",
        default=POSTS_COLLECTION,
        help="Firestore collection name (default: posts).",
    )
    parser.add_argument(
        "--gemini-timeout",
        type=float,
        default=REQUEST_TIMEOUT_SECONDS,
        help="Timeout in seconds for each Gemini request.",
    )
    parser.add_argument(
        "--firestore-timeout",
        type=float,
        default=60.0,
        help="Timeout in seconds for Firestore reads/writes.",
    )
    args = parser.parse_args()

    progress_path = args.progress_file
    if not os.path.isabs(progress_path):
        # Keep progress next to script by default for predictable resume behavior.
        progress_path = os.path.join(script_dir, progress_path)

    progress = load_progress(progress_path)
    processed_ids = set(progress.get("processed_ids", []))

    print(f"[init] progress_file={progress_path}")
    print(f"[init] already_processed={len(processed_ids)} last_successful_id={progress.get('last_successful_id')}")

    client = get_genai_client()
    db = init_firestore()

    posts_ref = db.collection(args.collection)
    query = posts_ref.order_by("__name__")

    # Resume is based on processed_ids (safe even if some previous runs had non-quota failures).
    # --start-after is available as an optional manual optimization.
    start_after_id = safe_text(args.start_after)
    if start_after_id:
        print(f"[init] starting after document id (manual): {start_after_id}")
        query = query.start_after(start_after_id)
    elif progress.get("last_successful_id"):
        print(
            f"[init] last_successful_id={progress.get('last_successful_id')} (not used as cursor; "
            "processed_ids will be skipped)"
        )

    attempted = 0
    translated_ok = 0
    skipped = 0
    failed = 0

    try:
        docs = query.get(timeout=args.firestore_timeout)
        for doc in docs:
            doc_id = doc.id
            if doc_id in processed_ids:
                skipped += 1
                continue

            data = doc.to_dict() or {}
            if not has_required_firestore_fields(data):
                print(f"[skip] {doc_id}: no source text (originalText/textAm/textEn missing)")
                # Mark empty docs as processed so we don't get stuck on them.
                progress["processed_ids"].append(doc_id)
                processed_ids.add(doc_id)
                progress["last_successful_id"] = doc_id
                skipped += 1
                progress["stats"] = {"processed": translated_ok, "skipped": skipped, "failed": failed}
                if not args.dry_run:
                    save_progress(progress_path, progress)
                continue

            lang_hint = safe_text(data.get("originalLanguage"))
            source_text = pick_source_text(data, lang_hint)
            lang = determine_language(data, source_text)

            attempted += 1
            print(f"[work] {doc_id}: lang={lang} chars={len(source_text)}", flush=True)

            try:
                updates: dict[str, Any] = {
                    "originalText": source_text,
                    "originalLanguage": lang,
                }
                usage_info: dict[str, Any] = {}

                if lang == "Amh":
                    # Amharic source -> regenerate English.
                    am_text = source_text
                    print("  [calling Gemini] Amh->En", flush=True)
                    en_text, usage_en = translate_text(
                        client, am_text, "En", timeout=args.gemini_timeout
                    )
                    updates["textAm"] = am_text
                    updates["textEn"] = en_text
                    if usage_en:
                        usage_info["translate_to_english"] = usage_en
                    print(f"  [ok] translated Amh->En (en_chars={len(en_text)})")
                else:
                    # English source (or unknown treated as English by heuristic) -> regenerate Amharic.
                    en_text = source_text
                    print("  [calling Gemini] En->Amh", flush=True)
                    am_text, usage_am = translate_text(
                        client, en_text, "Amh", timeout=args.gemini_timeout
                    )
                    updates["textEn"] = en_text
                    updates["textAm"] = am_text
                    if usage_am:
                        usage_info["translate_to_amharic"] = usage_am
                    print(f"  [ok] translated En->Amh (am_chars={len(am_text)})")

                updates["retranslatedAt"] = utc_now_iso()
                updates["retranslationModel"] = MODEL_ID
                if usage_info:
                    updates["retranslationUsage"] = usage_info

                if args.dry_run:
                    print(f"  [dry-run] would update {doc_id} fields={sorted(updates.keys())}")
                else:
                    print(f"  [saving] {doc_id}", flush=True)
                    db.collection(args.collection).document(doc_id).update(
                        updates, timeout=args.firestore_timeout
                    )
                    print(f"  [saved] {doc_id}")

                # Record success ONLY after a successful Firestore write (or dry-run simulation).
                progress["processed_ids"].append(doc_id)
                processed_ids.add(doc_id)
                progress["last_successful_id"] = doc_id
                translated_ok += 1
                progress["stats"] = {"processed": translated_ok, "skipped": skipped, "failed": failed}
                if not args.dry_run:
                    save_progress(progress_path, progress)

                if args.limit and attempted >= args.limit:
                    print(f"[stop] reached --limit={args.limit}")
                    break

                # Small pacing delay to reduce bursty requests.
                time.sleep(0.2)

            except QuotaExhaustedError as e:
                # Do NOT mark this post as processed; leave it for next run.
                print(f"[stop] quota/rate limit reached on {doc_id}: {e}")
                print("        Post was NOT recorded as processed. Progress saved; rerun later to retry this same post.")
                progress["stats"] = {"processed": translated_ok, "skipped": skipped, "failed": failed}
                if not args.dry_run:
                    save_progress(progress_path, progress)
                return 2
            except Exception as e:
                failed += 1
                progress["stats"] = {"processed": translated_ok, "skipped": skipped, "failed": failed}
                # Do NOT mark failed post as processed (so it can be retried), but save progress file.
                if not args.dry_run:
                    save_progress(progress_path, progress)
                print(f"[error] {doc_id}: {e}")
                print("        Post was NOT recorded as processed; it will be retried on next run.")
                continue

    except DeadlineExceeded as e:
        print(f"[stop] Firestore read deadline exceeded: {e}")
        progress["stats"] = {"processed": translated_ok, "skipped": skipped, "failed": failed}
        if not args.dry_run:
            save_progress(progress_path, progress)
        return 1
    except QuotaExhaustedError as e:
        print(f"[stop] quota/rate limit reached: {e}")
        if not args.dry_run:
            save_progress(progress_path, progress)
        return 2
    except KeyboardInterrupt:
        print("\n[stop] interrupted by user. Progress saved; safe to rerun.")
        if not args.dry_run:
            save_progress(progress_path, progress)
        return 130

    print(
        "[done] "
        f"attempted={attempted} translated={translated_ok} skipped={skipped} failed={failed} "
        f"last_successful_id={progress.get('last_successful_id')}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
