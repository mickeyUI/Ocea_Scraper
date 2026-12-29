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

# --- Shared translation settings ---
RETRY_BASE_BACKOFF_SECONDS = max(1.0, float(os.getenv("GEMINI_RETRY_BASE_BACKOFF_SECONDS", "5")))
TRANSLATION_THINKING_LEVEL = os.getenv("GEMINI_TRANSLATION_THINKING_LEVEL", "low")
# Provider selection:
#   auto (default) -> OpenRouter when an OpenRouter key is configured, otherwise Gemini
#   openrouter     -> OpenRouter first, Gemini as fallback (when a Gemini key exists)
#   gemini         -> Gemini first, OpenRouter as fallback (when an OpenRouter key exists)
# Set TRANSLATION_FALLBACK=0 to disable the fallback provider entirely.
TRANSLATION_PROVIDER = os.getenv("TRANSLATION_PROVIDER", "auto").strip().lower() or "auto"
TRANSLATION_FALLBACK = os.getenv("TRANSLATION_FALLBACK", "1").strip().lower() not in ("0", "false", "no", "off")
PROVIDER_FAILURE_COOLDOWN_SECONDS = max(0.0, float(os.getenv("TRANSLATION_PROVIDER_FAILURE_COOLDOWN_SECONDS", "60")))

# --- Gemini settings ---
MODEL_ID = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
MAX_ATTEMPTS = max(1, int(os.getenv("GEMINI_MAX_ATTEMPTS", "3")))
REQUEST_TIMEOUT_MS = max(10_000, int(os.getenv("GEMINI_TIMEOUT_MS", "600000")))

# --- OpenRouter settings ---
OPENROUTER_MODEL_ID = os.getenv("OPENROUTER_MODEL", "google/gemma-4-31b-it")
OPENROUTER_BASE_URL = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
OPENROUTER_TIMEOUT_MS = max(10_000, int(os.getenv("OPENROUTER_TIMEOUT_MS", "120000")))
OPENROUTER_MAX_ATTEMPTS = max(1, int(os.getenv("OPENROUTER_MAX_ATTEMPTS", str(MAX_ATTEMPTS))))
OPENROUTER_APP_TITLE = os.getenv("OPENROUTER_APP_TITLE", "Ocea Scraper")
OPENROUTER_SITE_URL = os.getenv("OPENROUTER_SITE_URL", "")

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

PROVIDER_LABELS = {"gemini": "Gemini", "openrouter": "OpenRouter"}
SUPPORTED_PROVIDERS = tuple(PROVIDER_LABELS)


class RateLimitExhaustedError(RuntimeError):
    """Raised when every configured key for the active provider is cooling down."""


class _OpenRouterError(RuntimeError):
    def __init__(self, message: str, *, status_code=None, response=None, provider_name=None):
        super().__init__(message)
        self.status_code = status_code
        self.response = response
        self.provider_name = provider_name


@dataclass
class _KeyEntry:
    label: str
    api_key: str
    cooldown_until: float = 0.0
    client: object = field(default=None, repr=False)


_lock = threading.RLock()
_key_entries: dict[str, list[_KeyEntry]] = {}
_next_key_index: dict[str, int] = {}
_provider_cooldown_until: dict[str, float] = {}


def _key_env_values(provider: str) -> list[tuple[str, str]]:
    """Return (label, raw_value) pairs for the given provider's env vars."""
    if provider == "gemini":
        exact_names = ("GEMINI_API_KEY", "GEMINI_API_KEYS")
        prefix = "GEMINI_API_KEY_"
    elif provider == "openrouter":
        exact_names = (
            "OPENROUTER_API_KEY",
            "OPENROUTER_API_KEYS",
            "OPEN_ROUTER_API_KEY",
            "OPEN_ROUTER_API_KEYS",
        )
        prefix = "OPENROUTER_API_KEY_"
        legacy_prefix = "OPEN_ROUTER_API_KEY_"
    else:
        raise ValueError(f"Unsupported translation provider: {provider!r}")

    values: list[tuple[str, str]] = []
    for name in exact_names:
        value = os.getenv(name, "")
        if value:
            values.append((name, value))

    for name in sorted(os.environ):
        upper = name.upper()
        if upper in exact_names:
            continue
        if upper.startswith(prefix) or (provider == "openrouter" and upper.startswith(legacy_prefix)):
            value = os.getenv(name, "")
            if value:
                values.append((name, value))
    return values


def _discover_api_keys(provider: str) -> list[_KeyEntry]:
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

    for label, value in _key_env_values(provider):
        add_value(label, value)

    return entries


def _get_key_entries(provider: str) -> list[_KeyEntry]:
    if provider not in _key_entries:
        with _lock:
            if provider not in _key_entries:
                discovered = _discover_api_keys(provider)
                if not discovered:
                    if provider == "gemini":
                        missing = "Missing GEMINI_API_KEY (or GEMINI_API_KEY_* / GEMINI_API_KEYS) environment variables"
                    else:
                        missing = (
                            "Missing OPENROUTER_API_KEY (or OPENROUTER_API_KEY_* / OPENROUTER_API_KEYS) "
                            "environment variables"
                        )
                    raise EnvironmentError(missing)
                _key_entries[provider] = discovered
                _next_key_index.setdefault(provider, 0)
                logger.info(
                    "Loaded %s %s API key(s): %s",
                    len(discovered),
                    PROVIDER_LABELS[provider],
                    ", ".join(entry.label for entry in discovered),
                )
    return _key_entries[provider]


def _has_key_entries(provider: str) -> bool:
    try:
        return bool(_get_key_entries(provider))
    except EnvironmentError:
        return False


def _get_client(provider: str, entry: _KeyEntry):
    if entry.client is None:
        with _lock:
            if entry.client is None:
                if provider == "gemini":
                    entry.client = genai.Client(
                        api_key=entry.api_key,
                        http_options=types.HttpOptions(
                            timeout=REQUEST_TIMEOUT_MS,
                            # Disable SDK-level retries so retry/rotation policy is controlled in one place.
                            retry_options=types.HttpRetryOptions(attempts=1),
                        ),
                    )
                else:
                    entry.client = httpx.Client(timeout=OPENROUTER_TIMEOUT_MS / 1000.0)
    return entry.client


def reset_client():
    with _lock:
        _key_entries.clear()
        _next_key_index.clear()
        _provider_cooldown_until.clear()


def _next_available_entry(provider: str, excluded: set[int]) -> _KeyEntry | None:
    entries = _get_key_entries(provider)
    now = time.monotonic()
    with _lock:
        count = len(entries)
        start = _next_key_index.get(provider, 0) % count
        for offset in range(count):
            index = (start + offset) % count
            entry = entries[index]
            if id(entry) in excluded:
                continue
            if entry.cooldown_until > now:
                continue
            _next_key_index[provider] = (index + 1) % count
            return entry
    return None


def _mark_cooldown(entry: _KeyEntry, seconds: float) -> None:
    with _lock:
        entry.cooldown_until = time.monotonic() + seconds


def _safe_text(value):
    return value.strip() if isinstance(value, str) else ""


def _extract_usage(usage) -> dict | None:
    if usage is None:
        return None

    result: dict = {}
    for key in (
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "prompt_token_count",
        "candidates_token_count",
        "total_token_count",
    ):
        value = getattr(usage, key, None)
        if value is not None:
            result[key] = value
    if result:
        return result

    if isinstance(usage, dict):
        return usage

    try:
        raw = usage.__dict__
        if isinstance(raw, dict) and raw:
            return {k: v for k, v in raw.items() if not k.startswith("_")}
    except Exception:
        pass
    return None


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
        or "rate-limited" in message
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


def _gemini_generate_once(
    entry: _KeyEntry,
    system_instruction: str,
    user_text: str,
    *,
    thinking_level: str,
    timeout_seconds: float | None = None,
) -> tuple[str, dict | None]:
    kwargs = {
        "model": MODEL_ID,
        "system_instruction": system_instruction,
        "input": user_text,
        "generation_config": {"thinking_level": thinking_level},
    }
    if timeout_seconds:
        kwargs["timeout"] = timeout_seconds
    interaction = _get_client("gemini", entry).interactions.create(**kwargs)
    translated = _safe_text(getattr(interaction, "output_text", None))
    usage = _extract_usage(getattr(interaction, "usage", None))
    return translated, usage


def _openrouter_error_message(payload) -> tuple[str, str]:
    message = ""
    provider_name = ""
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            message = str(error.get("message") or error.get("code") or "")
            metadata = error.get("metadata")
            if isinstance(metadata, dict):
                provider_name = str(metadata.get("provider_name") or "")
                raw = metadata.get("raw")
                if raw and str(raw) not in message:
                    message = f"{message} ({raw})" if message else str(raw)
        elif error:
            message = str(error)
    return message, provider_name


def _build_openrouter_error(
    status_code: int,
    payload,
    *,
    response=None,
    fallback_text: str = "",
) -> _OpenRouterError:
    message, provider_name = _openrouter_error_message(payload)
    if not message:
        message = (fallback_text or "").strip()[:500]
    if len(message) > 600:
        message = message[:600] + "..."
    prefix = f"OpenRouter HTTP {status_code}"
    if provider_name:
        prefix += f" [upstream provider: {provider_name}]"
    return _OpenRouterError(
        f"{prefix}: {message}" if message else prefix,
        status_code=status_code,
        response=response,
        provider_name=provider_name or None,
    )


def _openrouter_extract_content(data: dict) -> str:
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0] if isinstance(choices[0], dict) else {}
    message = first.get("message") if isinstance(first.get("message"), dict) else {}
    content = message.get("content")
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
            elif isinstance(item, str):
                parts.append(item)
        content = "".join(parts)
    return _safe_text(content)


def _openrouter_generate_once(
    entry: _KeyEntry,
    system_instruction: str,
    user_text: str,
    *,
    timeout_seconds: float | None = None,
) -> tuple[str, dict | None]:
    headers = {
        "Authorization": f"Bearer {entry.api_key}",
        "Content-Type": "application/json",
        "X-Title": OPENROUTER_APP_TITLE,
    }
    if OPENROUTER_SITE_URL:
        headers["HTTP-Referer"] = OPENROUTER_SITE_URL
    payload = {
        "model": OPENROUTER_MODEL_ID,
        "messages": [
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": user_text},
        ],
        "temperature": 0.2,
    }
    client = _get_client("openrouter", entry)
    post_kwargs = {"headers": headers, "json": payload}
    if timeout_seconds:
        post_kwargs["timeout"] = timeout_seconds
    response = client.post(f"{OPENROUTER_BASE_URL}/chat/completions", **post_kwargs)
    if response.status_code >= 400:
        try:
            error_payload = response.json()
        except Exception:
            error_payload = None
        raise _build_openrouter_error(
            response.status_code,
            error_payload,
            response=response,
            fallback_text=response.text,
        )

    try:
        data = response.json()
    except Exception as exc:
        raise _OpenRouterError(
            f"OpenRouter returned invalid JSON: {exc}",
            status_code=response.status_code,
            response=response,
        ) from exc

    if isinstance(data, dict) and data.get("error"):
        # Some upstream failures come back as HTTP 200 with an error payload.
        raise _build_openrouter_error(
            response.status_code,
            data,
            response=response,
            fallback_text=response.text,
        )

    translated = _openrouter_extract_content(data if isinstance(data, dict) else {})
    usage = data.get("usage") if isinstance(data, dict) and isinstance(data.get("usage"), dict) else None
    if usage is not None:
        provider_name = data.get("provider")
        if provider_name:
            usage = {**usage, "provider": provider_name}
    return translated, usage


def _generate_with_provider(
    provider: str,
    system_instruction: str,
    user_text: str,
    *,
    thinking_level: str = "medium",
    timeout_seconds: float | None = None,
) -> tuple[str, dict | None]:
    entries = _get_key_entries(provider)
    max_attempts = MAX_ATTEMPTS if provider == "gemini" else OPENROUTER_MAX_ATTEMPTS
    label = PROVIDER_LABELS[provider]
    excluded: set[int] = set()
    transient_attempts = 0
    last_error: Exception | None = None

    while transient_attempts < max_attempts:
        entry = _next_available_entry(provider, excluded)
        if entry is None:
            if last_error is not None:
                raise last_error
            next_available = min(
                (item.cooldown_until for item in entries),
                default=0.0,
            )
            wait_seconds = max(0.0, next_available - time.monotonic())
            raise RateLimitExhaustedError(
                f"All {label} API keys are rate-limited; next key available in {wait_seconds:.1f}s"
            )

        try:
            if provider == "gemini":
                translated, usage = _gemini_generate_once(
                    entry,
                    system_instruction,
                    user_text,
                    thinking_level=thinking_level,
                    timeout_seconds=timeout_seconds,
                )
            else:
                translated, usage = _openrouter_generate_once(
                    entry,
                    system_instruction,
                    user_text,
                    timeout_seconds=timeout_seconds,
                )
            if translated:
                return translated, usage
            last_error = RuntimeError(f"{label} returned an empty translation")
        except Exception as exc:
            last_error = exc
            if _is_rate_limit(exc):
                cooldown = _parse_cooldown_seconds(exc)
                _mark_cooldown(entry, cooldown)
                excluded.add(id(entry))
                logger.warning(
                    "%s key %s hit rate limit/quota; cooling down for %.1fs and rotating to next key: %s",
                    label,
                    entry.label,
                    cooldown,
                    exc,
                )
                continue
            if not _is_retryable(exc):
                raise

        transient_attempts += 1
        if transient_attempts >= max_attempts:
            raise last_error if last_error is not None else RuntimeError(f"{label} request failed")

        # Keys with transient errors stay eligible: global rate limits are handled by
        # cooldowns above, and model-level errors like 503 high demand affect all keys.
        # _next_available_entry round-robins, so the retry rotates keys when multiple
        # keys are configured and still uses up to max_attempts even with only one key.
        delay = RETRY_BASE_BACKOFF_SECONDS * (2 ** (transient_attempts - 1))
        logger.warning(
            "%s request retryable failure on key %s (attempt %s/%s, status=%s, chars=%s); retrying in %.2fs: %s",
            label,
            entry.label,
            transient_attempts,
            max_attempts,
            _status_code(last_error) if last_error is not None else "unknown",
            len(user_text or ""),
            delay,
            last_error,
        )
        time.sleep(delay)

    raise last_error if last_error is not None else RuntimeError(f"{label} request failed")


def _resolve_provider_chain() -> list[str]:
    configured = (TRANSLATION_PROVIDER or "auto").strip().lower()
    if configured not in ("auto", *SUPPORTED_PROVIDERS):
        raise ValueError(
            f"Unknown TRANSLATION_PROVIDER={configured!r}; expected 'auto', 'openrouter', or 'gemini'"
        )
    if configured == "auto":
        preferred = ["openrouter", "gemini"]
    else:
        preferred = [configured]

    available = [provider for provider in preferred if _has_key_entries(provider)]
    if TRANSLATION_FALLBACK:
        for provider in SUPPORTED_PROVIDERS:
            if provider not in available and _has_key_entries(provider):
                available.append(provider)
    if not available:
        raise EnvironmentError(
            "Missing translation API keys: set OPENROUTER_API_KEY (default provider) "
            "or GEMINI_API_KEY / GEMINI_API_KEYS"
        )
    return available


def _active_provider_chain() -> list[str]:
    chain = _resolve_provider_chain()
    now = time.monotonic()
    fresh = [provider for provider in chain if _provider_cooldown_until.get(provider, 0.0) <= now]
    return fresh or chain


def get_provider_chain() -> list[str]:
    """Return the providers that will be tried (in order) for the next translation call."""
    return _active_provider_chain()


def _generate_text_details(
    system_instruction: str,
    user_text: str,
    *,
    thinking_level: str = "medium",
    timeout_seconds: float | None = None,
) -> tuple[str, dict]:
    chain = _active_provider_chain()
    last_error: Exception | None = None

    for index, provider in enumerate(chain):
        try:
            translated, usage = _generate_with_provider(
                provider,
                system_instruction,
                user_text,
                thinking_level=thinking_level,
                timeout_seconds=timeout_seconds,
            )
        except Exception as exc:
            last_error = exc
            if index == len(chain) - 1:
                raise
            if PROVIDER_FAILURE_COOLDOWN_SECONDS > 0:
                with _lock:
                    _provider_cooldown_until[provider] = time.monotonic() + PROVIDER_FAILURE_COOLDOWN_SECONDS
            next_provider = chain[index + 1]
            logger.warning(
                "Translation provider %s failed; falling back to %s (skipping %s for %.0fs): %s",
                PROVIDER_LABELS[provider],
                PROVIDER_LABELS[next_provider],
                PROVIDER_LABELS[provider],
                PROVIDER_FAILURE_COOLDOWN_SECONDS,
                exc,
            )
            continue

        with _lock:
            _provider_cooldown_until.pop(provider, None)
        model = MODEL_ID if provider == "gemini" else OPENROUTER_MODEL_ID
        return translated, {"provider": provider, "model": model, "usage": usage}

    raise last_error if last_error is not None else RuntimeError("Translation failed")


def _generate_text(
    system_instruction: str,
    user_text: str,
    *,
    thinking_level: str = "medium",
) -> str:
    translated, _info = _generate_text_details(
        system_instruction,
        user_text,
        thinking_level=thinking_level,
    )
    return translated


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
    """Public wrapper around the shared translation client/key-rotation helper."""
    return _generate_text(
        system_instruction,
        user_text,
        thinking_level=thinking_level,
    )


def generate_text_with_metadata(
    system_instruction: str,
    user_text: str,
    *,
    thinking_level: str = "medium",
    timeout_seconds: float | None = None,
) -> tuple[str, dict]:
    """Like generate_text, but also returns {"provider", "model", "usage"}."""
    return _generate_text_details(
        system_instruction,
        user_text,
        thinking_level=thinking_level,
        timeout_seconds=timeout_seconds,
    )
