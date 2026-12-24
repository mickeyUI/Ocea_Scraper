from dataclasses import dataclass, field
from google import genai
from google.genai import types
import httpx
import logging
import os
import re
import threading
import time
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

logger = logging.getLogger(__name__)

MODEL_ID = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
MAX_ATTEMPTS = max(1, int(os.getenv("GEMINI_MAX_ATTEMPTS", "3")))
REQUEST_TIMEOUT_MS = max(10_000, int(os.getenv("GEMINI_TIMEOUT_MS", "600000")))
RETRY_BASE_BACKOFF_SECONDS = max(1.0, float(os.getenv("GEMINI_RETRY_BASE_BACKOFF_SECONDS", "5")))
TRANSLATION_THINKING_LEVEL = os.getenv("GEMINI_TRANSLATION_THINKING_LEVEL", "low")
DEFAULT_COOLDOWN_SECONDS = 60.0
MAX_COOLDOWN_SECONDS = 24 * 60 * 60
RETRYABLE_STATUS_CODES = {408, 500, 502, 503, 504}
RETRYABLE_ERROR_CLASS_NAMES = {
    "apitimeouterror",
    "apiconnectionerror",
    "apiwebsocketerror",
    "internalservererror",
    "serviceunavailableerror",
    "timeouterror",
    "connecterror",
    "readtimeout",
    "connecttimeout",
}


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

    add_value("GEMINI_API_KEY", os.getenv("GEMINI_API_KEY", ""))
    add_value("GEMINI_API_KEYS", os.getenv("GEMINI_API_KEYS", ""))

    for name in sorted(os.environ):
        upper = name.upper()
        if upper in ("GEMINI_API_KEY", "GEMINI_API_KEYS"):
            continue
        if upper.startswith("GEMINI_API_KEY_"):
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
                        "Missing GEMINI_API_KEY (or GEMINI_API_KEY_* / GEMINI_API_KEYS) environment variables"
                    )
                _key_entries = discovered
                logger.info(
                    "Loaded %s Gemini API key(s): %s",
                    len(_key_entries),
                    ", ".join(entry.label for entry in _key_entries),
                )
    return _key_entries


def _get_client(entry: _KeyEntry) -> genai.Client:
    if entry.client is None:
        with _lock:
            if entry.client is None:
                entry.client = genai.Client(
                    api_key=entry.api_key,
                    http_options=types.HttpOptions(
                        timeout=REQUEST_TIMEOUT_MS,
                        # Disable SDK-level retries so retry/rotation policy is controlled in one place.
                        retry_options=types.HttpRetryOptions(attempts=1),
                    ),
                )
    return entry.client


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
    for attr in ("status_code", "code"):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None)
    if isinstance(code, int):
        return code
    return None


def _is_rate_limit(exc) -> bool:
    message = str(exc).lower()
    class_names = {cls.__name__.lower() for cls in type(exc).__mro__}
    return (
        _status_code(exc) == 429
        or "ratelimiterror" in class_names
        or "too many requests" in message
        or "rate limit" in message
        or "rate_limit" in message
        or "resource exhausted" in message
        or "resource_exhausted" in message
        or "quota" in message
    )


def _is_retryable(exc) -> bool:
    if _is_rate_limit(exc):
        return False
    status = _status_code(exc)
    if status in RETRYABLE_STATUS_CODES:
        return True
    class_names = {cls.__name__.lower() for cls in type(exc).__mro__}
    if class_names & RETRYABLE_ERROR_CLASS_NAMES:
        return True
    if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
        return True
    message = str(exc).lower()
    return any(
        marker in message
        for marker in (
            "timeout",
            "timed out",
            "temporarily unavailable",
            "service unavailable",
            "service_unavailable",
            "high demand",
            "overloaded",
            "try again later",
            "connection reset",
            "connection error",
            "deadline exceeded",
            "internal server error",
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
    thinking_level: str = "medium",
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
                f"All Gemini API keys are rate-limited; next key available in {wait_seconds:.1f}s"
            )

        try:
            interaction = _get_client(entry).interactions.create(
                model=MODEL_ID,
                system_instruction=system_instruction,
                input=user_text,
                generation_config={"thinking_level": thinking_level},
            )
            translated = _safe_text(getattr(interaction, "output_text", None))
            if translated:
                return translated
            last_error = RuntimeError("Gemini returned an empty translation")
        except Exception as exc:
            last_error = exc
            if _is_rate_limit(exc):
                cooldown = _parse_cooldown_seconds(exc)
                _mark_cooldown(entry, cooldown)
                excluded.add(id(entry))
                logger.warning(
                    "Gemini key %s hit rate limit/quota; cooling down for %.1fs and rotating to next key: %s",
                    entry.label,
                    cooldown,
                    exc,
                )
                continue
            if not _is_retryable(exc):
                raise

        transient_attempts += 1
        if transient_attempts >= MAX_ATTEMPTS:
            raise last_error if last_error is not None else RuntimeError("Gemini request failed")

        # Keys with transient errors stay eligible: global rate limits are handled by
        # cooldowns above, and model-level errors like 503 high demand affect all keys.
        # _next_available_entry round-robins, so the retry rotates keys when multiple
        # keys are configured and still uses up to MAX_ATTEMPTS even with only one key.
        delay = RETRY_BASE_BACKOFF_SECONDS * (2 ** (transient_attempts - 1))
        logger.warning(
            "Gemini request retryable failure on key %s (attempt %s/%s, status=%s, timeout=%sms, chars=%s); retrying in %.2fs: %s",
            entry.label,
            transient_attempts,
            MAX_ATTEMPTS,
            _status_code(last_error) if last_error is not None else "unknown",
            REQUEST_TIMEOUT_MS,
            len(user_text or ""),
            delay,
            last_error,
        )
        time.sleep(delay)

    raise last_error if last_error is not None else RuntimeError("Gemini request failed")


def translate_to_english(amharic_text: str) -> str:
    text = _safe_text(amharic_text)
    if not text:
        return ""
    return _generate_text(
        (
            "You are a professional translator. Translate the following Amharic news text to English. "
            "Preserve meaning and formatting. Return only the translated text."
        ),
        text,
        thinking_level=TRANSLATION_THINKING_LEVEL,
    )


def translate_to_amharic(english_text: str) -> str:
    text = _safe_text(english_text)
    if not text:
        return ""
    return _generate_text(
        (
            "You are a professional translator. Translate the following English news text to Amharic. "
            "Preserve meaning and formatting. Return only the translated text."
        ),
        text,
        thinking_level=TRANSLATION_THINKING_LEVEL,
    )


def generate_text(
    system_instruction: str,
    user_text: str,
    *,
    thinking_level: str = "medium",
) -> str:
    """Public wrapper around the shared Gemini client/key-rotation helper."""
    return _generate_text(
        system_instruction,
        user_text,
        thinking_level=thinking_level,
    )
