from dataclasses import dataclass, field
from groq import Groq, APIConnectionError, APITimeoutError, RateLimitError
import json
import logging
import os
import re
import threading
import time
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

MODEL_ID = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
EDITOR_MODEL_ID = os.getenv("GROQ_EDITOR_MODEL") or MODEL_ID
EDITOR_REASONING_EFFORT = os.getenv("GROQ_EDITOR_REASONING_EFFORT", "medium").strip().lower() or "medium"
EDITOR_TIMEOUT_SECONDS = max(10.0, float(os.getenv("GROQ_EDITOR_TIMEOUT_SECONDS", "90")))
LIGHT_REASONING_EFFORT = os.getenv("GROQ_LIGHT_REASONING_EFFORT", "low").strip().lower() or "low"
MAX_ATTEMPTS = max(1, int(os.getenv("GROQ_MAX_ATTEMPTS", "2")))
REQUEST_TIMEOUT_SECONDS = max(10.0, float(os.getenv("GROQ_TIMEOUT_SECONDS", "30")))
SUMMARIZATION_MAX_CHARS = max(200, int(os.getenv("GROQ_SUMMARIZATION_MAX_CHARS", "1500")))
CLASSIFY_MAX_CHARS = max(200, int(os.getenv("GROQ_CLASSIFY_MAX_CHARS", "2000")))
DEFAULT_COOLDOWN_SECONDS = 60.0
MAX_COOLDOWN_SECONDS = 24 * 60 * 60
RETRYABLE_STATUS_CODES = {408, 500, 502, 503, 504}

VALID_CATEGORIES = [
    "Politics",
    "Business",
    "Sports",
    "Healthcare",
    "Entertainment",
    "International",
    "Neutral",
    "Technology",
    "Religion",
    "Geopolitics",
    "Military",
    "Regional",
    "Jobs",
    "Collage",
    "Lifestyle",
]


@dataclass
class _KeyEntry:
    label: str
    api_key: str
    cooldown_until: float = 0.0
    client: object = field(default=None, repr=False)


_lock = threading.RLock()
_key_entries: list[_KeyEntry] | None = None
_next_key_index = 0


def _discover_api_keys() -> list[_KeyEntry]:
    entries: list[_KeyEntry] = []
    seen: set[str] = set()

    def add_value(label: str, value: str) -> None:
        parts = [part.strip().strip('"').strip("'") for part in re.split(r"[,\s]+", value or "")]
        parts = [part for part in parts if part]
        for index, part in enumerate(parts, start=1):
            if part in seen:
                continue
            seen.add(part)
            entry_label = label if len(parts) == 1 else f"{label}[{index}]"
            entries.append(_KeyEntry(label=entry_label, api_key=part))

    add_value("GROQ_API_KEY", os.getenv("GROQ_API_KEY", ""))
    add_value("GROQ_API_KEYS", os.getenv("GROQ_API_KEYS", ""))

    for name in sorted(os.environ):
        upper = name.upper()
        if upper in ("GROQ_API_KEY", "GROQ_API_KEYS"):
            continue
        if upper.startswith("GROQ_API_KEY_"):
            add_value(name, os.getenv(name, ""))

    return entries


def _get_key_entries() -> list[_KeyEntry]:
    global _key_entries
    if _key_entries is None:
        with _lock:
            if _key_entries is None:
                discovered = _discover_api_keys()
                if not discovered:
                    raise EnvironmentError(
                        "Missing GROQ_API_KEY (or GROQ_API_KEYS / GROQ_API_KEY_*) environment variables"
                    )
                _key_entries = discovered
                logger.info(
                    "Loaded %s Groq API key(s): %s",
                    len(_key_entries),
                    ", ".join(entry.label for entry in _key_entries),
                )
    return _key_entries


def _get_client(entry: _KeyEntry) -> Groq:
    if entry.client is None:
        with _lock:
            if entry.client is None:
                # Disable SDK-level retries so key rotation/retry policy is controlled in one place.
                entry.client = Groq(
                    api_key=entry.api_key,
                    max_retries=0,
                    timeout=REQUEST_TIMEOUT_SECONDS,
                )
    return entry.client


def get_client():
    """Backward-compatible accessor for the first available configured key."""
    return _get_client(_get_key_entries()[0])


def reset_client():
    global _key_entries, _next_key_index
    with _lock:
        _key_entries = None
        _next_key_index = 0


def _next_available_entry(excluded: set[int]) -> _KeyEntry | None:
    global _next_key_index
    entries = _get_key_entries()
    now = time.monotonic()
    with _lock:
        count = len(entries)
        for offset in range(count):
            index = (_next_key_index + offset) % count
            entry = entries[index]
            if id(entry) in excluded:
                continue
            if entry.cooldown_until > now:
                continue
            _next_key_index = (index + 1) % count
            return entry
    return None


def _mark_cooldown(entry: _KeyEntry, seconds: float) -> None:
    with _lock:
        entry.cooldown_until = time.monotonic() + seconds


def _safe_text(value):
    return value.strip() if isinstance(value, str) else ""


def _status_code(exc) -> int | None:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None)
    if isinstance(code, int):
        return code
    return None


def _is_rate_limit(exc) -> bool:
    message = str(exc).lower()
    return (
        _status_code(exc) == 429
        or isinstance(exc, RateLimitError)
        or "rate limit" in message
        or "rate_limit" in message
        or "too many requests" in message
        or "quota" in message
    )


def _is_retryable(exc) -> bool:
    if _is_rate_limit(exc):
        return False
    status = _status_code(exc)
    if status in RETRYABLE_STATUS_CODES:
        return True
    if isinstance(exc, (APIConnectionError, APITimeoutError)):
        return True
    message = str(exc).lower()
    return any(
        marker in message
        for marker in (
            "timeout",
            "timed out",
            "temporarily unavailable",
            "service unavailable",
            "connection reset",
            "connection error",
        )
    )


def _parse_cooldown_seconds(exc) -> float:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is not None:
        try:
            retry_after = headers.get("retry-after")
            if retry_after is not None:
                seconds = float(retry_after)
                if seconds > 0:
                    return min(seconds, MAX_COOLDOWN_SECONDS)
        except (TypeError, ValueError):
            pass

    message = str(exc)
    match = re.search(
        r"retry(?:\s+in|\s+after)?\s+((?:\d+(?:\.\d+)?\s*(?:h|m|s)\s*)+)",
        message,
        flags=re.IGNORECASE,
    )
    if match:
        total = 0.0
        for value, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(h|m|s)", match.group(1), flags=re.IGNORECASE):
            amount = float(value)
            unit = unit.lower()
            if unit == "h":
                total += amount * 3600
            elif unit == "m":
                total += amount * 60
            else:
                total += amount
        if total > 0:
            return min(total, MAX_COOLDOWN_SECONDS)

    return DEFAULT_COOLDOWN_SECONDS


def _generate_text(
    system_instruction: str,
    user_text: str,
    *,
    response_format: dict | None = None,
    temperature: float = 0.2,
    reasoning_effort: str | None = None,
    timeout: float | None = None,
    model: str | None = None,
) -> str:
    entries = _get_key_entries()
    excluded: set[int] = set()
    transient_attempts = 0
    last_error: Exception | None = None

    while transient_attempts < MAX_ATTEMPTS:
        entry = _next_available_entry(excluded)
        if entry is None:
            if last_error is not None:
                raise last_error
            next_available = min(
                (item.cooldown_until for item in entries),
                default=0.0,
            )
            wait_seconds = max(0.0, next_available - time.monotonic())
            raise RuntimeError(
                f"All Groq API keys are rate-limited; next key available in {wait_seconds:.1f}s"
            )

        try:
            kwargs = {
                "model": model or MODEL_ID,
                "messages": [
                    {"role": "system", "content": system_instruction},
                    {"role": "user", "content": user_text},
                ],
                "temperature": temperature,
            }
            if response_format is not None:
                kwargs["response_format"] = response_format
            if reasoning_effort:
                kwargs["reasoning_effort"] = reasoning_effort
            if timeout is not None:
                kwargs["timeout"] = timeout

            completion = _get_client(entry).chat.completions.create(**kwargs)
            choices = getattr(completion, "choices", None) or []
            content = (
                _safe_text(getattr(choices[0].message, "content", None))
                if choices
                else ""
            )
            if content:
                return content
            last_error = RuntimeError("Groq returned an empty response")
        except Exception as exc:
            last_error = exc
            if _is_rate_limit(exc):
                cooldown = _parse_cooldown_seconds(exc)
                _mark_cooldown(entry, cooldown)
                excluded.add(id(entry))
                logger.warning(
                    "Groq key %s hit rate limit/quota; cooling down for %.1fs and rotating to next key: %s",
                    entry.label,
                    cooldown,
                    exc,
                )
                continue
            if not _is_retryable(exc):
                raise

        transient_attempts += 1
        if transient_attempts >= MAX_ATTEMPTS:
            raise last_error if last_error is not None else RuntimeError("Groq request failed")

        # Rotate to another key on timeout/transport failures when possible.
        if len(entries) > 1:
            excluded.add(id(entry))
        delay = 1.5 * transient_attempts
        logger.warning(
            "Groq request retryable failure on key %s (attempt %s/%s, status=%s, timeout=%ss); retrying in %.2fs: %s",
            entry.label,
            transient_attempts,
            MAX_ATTEMPTS,
            _status_code(last_error) if last_error is not None else "unknown",
            timeout if timeout is not None else REQUEST_TIMEOUT_SECONDS,
            delay,
            last_error,
        )
        time.sleep(delay)

    raise last_error if last_error is not None else RuntimeError("Groq request failed")


def generate_text(
    system_instruction: str,
    user_text: str,
    *,
    response_format: dict | None = None,
    temperature: float = 0.2,
    reasoning_effort: str | None = None,
    timeout: float | None = None,
    model: str | None = None,
) -> str:
    """Public wrapper around the multi-key Groq helper."""
    return _generate_text(
        system_instruction,
        user_text,
        response_format=response_format,
        temperature=temperature,
        reasoning_effort=reasoning_effort,
        timeout=timeout,
        model=model,
    )


def _truncate_text(text: str, limit: int) -> str:
    if not limit or len(text) <= limit:
        return text
    cut = text[:limit]
    boundary = max(cut.rfind(" "), cut.rfind("\n"))
    if boundary >= int(limit * 0.6):
        cut = cut[:boundary]
    return cut.rstrip()


def summarization(txt: str) -> str:
    text = (txt or "").strip()
    if not text:
        return ""

    text = _truncate_text(text, SUMMARIZATION_MAX_CHARS)
    system_instruction = (
        "You are an ultra-concise news editor. Your ONLY job is to write a punchy headline "
        "based on the text. Your output must be an absolute maximum of 10 words. "
        "Fewer words (5-8 words) is preferred. Do not use punctuation, quotes, or pre-text."
    )
    prompt = f'Text to summarize:\n"""\n{text}\n"""'

    headline = _generate_text(
        system_instruction,
        prompt,
        temperature=0.2,
        reasoning_effort=LIGHT_REASONING_EFFORT,
    )
    headline = headline.replace('"', "").strip()
    words = headline.split()
    if not words:
        raise RuntimeError("Groq returned an empty summary")
    if len(words) > 10:
        logger.info("Groq summary exceeded 10 words (%s); truncating", len(words))
    return " ".join(words[:10])


def classify_post(text: str) -> dict:
    text = (text or "").strip()
    if not text:
        return {"category": "Neutral", "importance": 2, "isBreaking": False}

    text = _truncate_text(text, CLASSIFY_MAX_CHARS)
    system_instruction = """You are a news classification assistant. Given a news article, return ONLY a valid JSON object with exactly these fields:
{
  "category": one of ["Politics", "Business", "Sports", "Healthcare", "Entertainment", "International", "Neutral", "Technology", "Religion", "Geopolitics", "Military", "Regional", "Jobs", "Collage", "Lifestyle"],
  "importance": one of [1, 2, 3] where 1=minor, 2=normal, 3=major story,
  "isBreaking": true or false
}
Return nothing else. No explanation, no markdown, just the JSON object."""

    raw = _generate_text(
        system_instruction,
        text,
        response_format={"type": "json_object"},
        temperature=0.1,
        reasoning_effort=LIGHT_REASONING_EFFORT,
    )

    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)

    try:
        result = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Groq returned invalid classification JSON: {exc}") from exc
    if not isinstance(result, dict):
        raise RuntimeError("Groq returned a non-object classification payload")

    category = result.get("category")
    importance = result.get("importance")
    is_breaking = result.get("isBreaking")

    return {
        "category": category if category in VALID_CATEGORIES else "Neutral",
        "importance": importance if importance in (1, 2, 3) else 2,
        "isBreaking": is_breaking if isinstance(is_breaking, bool) else False,
    }
